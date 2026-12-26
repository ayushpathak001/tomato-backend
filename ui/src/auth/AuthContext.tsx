import { createContext, useContext, useEffect, useMemo, useState, type ReactNode } from 'react'
import {
  api,
  storeAuthToken,
  type RegisterRole,
  type UserResponse,
  type UserRole,
} from '../api/client'

interface AuthContextValue {
  token: string | null
  role: UserRole | null
  user: UserResponse | null
  checking: boolean
  authError: string | null
  login: (email: string, password: string) => Promise<void>
  register: (input: {
    email: string
    password: string
    full_name: string
    role: RegisterRole
  }) => Promise<void>
  pasteToken: (token: string) => void
  logout: () => void
  refreshProfile: () => Promise<UserResponse>
}

const AuthContext = createContext<AuthContextValue | null>(null)

function roleFromToken(token: string): UserRole | null {
  try {
    const payloadPart = token.split('.')[1]
    if (!payloadPart) return null
    const normalized = payloadPart.replace(/-/g, '+').replace(/_/g, '/')
    const decoded = JSON.parse(
      atob(normalized.padEnd(Math.ceil(normalized.length / 4) * 4, '=')),
    ) as { role?: unknown }
    return ['customer', 'restaurant', 'rider', 'admin'].includes(String(decoded.role))
      ? (decoded.role as UserRole)
      : null
  } catch {
    return null
  }
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [token, setToken] = useState<string | null>(() =>
    typeof localStorage === 'undefined' ? null : localStorage.getItem('tomato-live.access-token'),
  )
  const [role, setRole] = useState<UserRole | null>(() => {
    const saved =
      typeof localStorage === 'undefined' ? null : localStorage.getItem('tomato-live.access-token')
    return saved ? roleFromToken(saved) : null
  })
  const [user, setUser] = useState<UserResponse | null>(null)
  const [checking, setChecking] = useState(false)
  const [authError, setAuthError] = useState<string | null>(null)

  useEffect(() => {
    if (!token) {
      setUser(null)
      setChecking(false)
      return
    }
    let current = true
    setChecking(true)
    api.auth
      .me()
      .then((profile) => {
        if (current) {
          setUser(profile)
          setRole(profile.role)
          setAuthError(null)
        }
      })
      .catch((error: unknown) => {
        if (current) {
          setUser(null)
          setAuthError(error instanceof Error ? error.message : 'Could not verify this token.')
        }
      })
      .finally(() => {
        if (current) setChecking(false)
      })
    return () => {
      current = false
    }
  }, [token])

  const acceptToken = (value: string) => {
    const normalized = value.replace(/^Bearer\s+/i, '').trim()
    if (!normalized) throw new Error('Paste a JWT token to continue.')
    storeAuthToken(normalized)
    setToken(normalized)
    setRole(roleFromToken(normalized))
    setUser(null)
    setAuthError(null)
  }

  const login = async (email: string, password: string) => {
    const response = await api.auth.login({ email, password })
    acceptToken(response.access_token)
    setRole(response.role)
  }

  const register = async (input: {
    email: string
    password: string
    full_name: string
    role: RegisterRole
  }) => {
    await api.auth.register(input)
    await login(input.email, input.password)
  }

  const pasteToken = (value: string) => acceptToken(value)
  const logout = () => {
    storeAuthToken(null)
    setToken(null)
    setRole(null)
    setUser(null)
    setAuthError(null)
  }
  const refreshProfile = async () => {
    const profile = await api.auth.me()
    setUser(profile)
    setRole(profile.role)
    return profile
  }

  const value = useMemo(
    () => ({
      token,
      role,
      user,
      checking,
      authError,
      login,
      register,
      pasteToken,
      logout,
      refreshProfile,
    }),
    [token, role, user, checking, authError],
  )

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
}

export function useAuth(): AuthContextValue {
  const context = useContext(AuthContext)
  if (!context) throw new Error('useAuth must be used inside AuthProvider.')
  return context
}
