import { useEffect, useState, type FormEvent } from 'react'
import {
  ArrowUpRight,
  ChefHat,
  CircleUserRound,
  ClipboardList,
  LogOut,
  ShieldCheck,
  ShoppingBag,
  Truck,
} from 'lucide-react'
import { api, getApiBaseUrl, type UserRole } from './api/client'
import { ApiInspectorDrawer } from './components/ApiInspectorDrawer'
import { ErrorBanner } from './components/ErrorBanner'
import { AuthProvider, useAuth } from './auth/AuthContext'
import { AuthPanel } from './pages/AuthPanel'
import { CustomerView } from './pages/CustomerView'
import { OpsDrawer } from './pages/OpsDrawer'
import { RestaurantView } from './pages/RestaurantView'
import { RiderView } from './pages/RiderView'
import { SupportChat } from './components/SupportChat'

const roleInfo: Record<UserRole, { label: string; icon: typeof ShoppingBag }> = {
  customer: { label: 'Customer', icon: ShoppingBag },
  restaurant: { label: 'Restaurant', icon: ChefHat },
  rider: { label: 'Rider', icon: Truck },
  admin: { label: 'Operations', icon: ShieldCheck },
}

function AppShell() {
  const { token, role, user, checking, authError, pasteToken, logout } = useAuth()
  const [switchOpen, setSwitchOpen] = useState(false)
  const [switchToken, setSwitchToken] = useState('')
  const [switchError, setSwitchError] = useState<unknown>(null)
  const [apiOnline, setApiOnline] = useState<boolean | null>(null)
  const [apiGreeting, setApiGreeting] = useState('Delivery operations')

  useEffect(() => {
    void api.root().then((response) => setApiGreeting(response.message)).catch(() => setApiGreeting('Delivery operations'))
    const check = () => void api.health().then(() => setApiOnline(true)).catch(() => setApiOnline(false))
    check()
    const timer = window.setInterval(check, 60_000)
    return () => window.clearInterval(timer)
  }, [])

  const switchRole = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    setSwitchError(null)
    try {
      pasteToken(switchToken)
      setSwitchToken('')
      setSwitchOpen(false)
    } catch (error) {
      setSwitchError(error)
    }
  }

  if (!token) {
    return (
      <>
        <AuthPanel />
        <ApiInspectorDrawer />
        <SupportChat />
      </>
    )
  }

  const identity = role ? roleInfo[role] : null
  const IdentityIcon = identity?.icon ?? CircleUserRound

  return (
    <div className="app-shell">
      <header className="topbar">
        <a className="brand-lockup" href="/" onClick={(event) => event.preventDefault()}>
          <span className="brand-mark"><span>t</span></span>
          <span className="brand-copy"><strong>tomato<span>live</span></strong><small>{apiGreeting}</small></span>
        </a>

        <div className="topbar-center">
          <span className={`api-indicator ${apiOnline ? 'online' : apiOnline === false ? 'offline' : ''}`} />
          <span>{apiOnline ? 'API connected' : apiOnline === false ? 'API unreachable' : 'Checking API'}</span>
          <code>{getApiBaseUrl()}</code>
        </div>

        <div className="topbar-user">
          {checking && <span className="checking-label">Verifying token…</span>}
          <div className="identity-chip">
            <span className="identity-icon"><IdentityIcon size={15} /></span>
            <span><strong>{user?.full_name || identity?.label || 'Token role pending'}</strong><small>{user?.email || role || 'unverified'}</small></span>
          </div>
          <button className="button button-quiet button-small switch-token-button" onClick={() => setSwitchOpen((value) => !value)} type="button">Switch role token</button>
          <button aria-label="Sign out" className="icon-button logout-button" onClick={logout} title="Sign out" type="button"><LogOut size={16} /></button>
        </div>
        {switchOpen && (
          <form className="token-switch-popover" onSubmit={switchRole}>
            <strong>Switch testing identity</strong>
            <span>Paste the next role’s JWT. The app verifies it with <code>/auth/me</code>.</span>
            <textarea autoComplete="off" onChange={(event) => setSwitchToken(event.target.value)} placeholder="JWT bearer token" rows={3} value={switchToken} />
            <div className="button-row">
              <button className="button button-primary button-small" type="submit">Apply token</button>
              <button className="button button-quiet button-small" onClick={() => setSwitchOpen(false)} type="button">Cancel</button>
            </div>
          </form>
        )}
      </header>

      <main className="app-main">
        {Boolean(authError || switchError) && <ErrorBanner error={switchError || authError} onDismiss={() => setSwitchError(null)} />}
        {!role ? (
          <div className="surface token-invalid-state">
            <ShieldCheck size={24} />
            <h2>Token role could not be verified</h2>
            <p>Use a valid Tomato Live JWT or sign out and authenticate again.</p>
          </div>
        ) : (
          <>
            <nav className="workspace-nav" aria-label="Current workspace">
              <div className="workspace-nav-title"><span className="eyebrow">WORKSPACE</span><strong>{identity?.label}</strong></div>
              <span className="nav-divider" />
              <span className="workspace-nav-active">
                {role === 'customer' && <><ShoppingBag size={15} />Customer journey</>}
                {role === 'restaurant' && <><ChefHat size={15} />Restaurant desk</>}
                {role === 'rider' && <><Truck size={15} />Rider shift</>}
                {role === 'admin' && <><ClipboardList size={15} />Operations console</>}
              </span>
              <span className="nav-spacer" />
              <a className="docs-link" href={`${getApiBaseUrl()}/docs`} rel="noreferrer" target="_blank">API docs <ArrowUpRight size={13} /></a>
            </nav>

            {role === 'customer' && <CustomerView />}
            {role === 'restaurant' && <RestaurantView />}
            {role === 'rider' && <RiderView />}
            {role === 'admin' && <OpsDrawer />}
          </>
        )}
      </main>
      <footer className="app-footer">
        <span>Tomato Live <span className="footer-dot">·</span> Round 2</span>
        <span>Role-aware API workspace <span className="footer-dot">·</span> JWT secured</span>
      </footer>
      <ApiInspectorDrawer />
      <SupportChat />
    </div>
  )
}

export default function App() {
  return (
    <AuthProvider>
      <AppShell />
    </AuthProvider>
  )
}
