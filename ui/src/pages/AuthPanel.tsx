import { ArrowRight, Eye, EyeOff, KeyRound, LogIn, UserPlus } from 'lucide-react'
import { useState, type FormEvent } from 'react'
import type { RegisterRole } from '../api/client'
import { useAuth } from '../auth/AuthContext'
import { ErrorBanner } from '../components/ErrorBanner'

export function AuthPanel() {
  const { login, register, pasteToken, authError, checking } = useAuth()
  const [mode, setMode] = useState<'login' | 'register'>('login')
  const [fullName, setFullName] = useState('')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [newRole, setNewRole] = useState<RegisterRole>('customer')
  const [tokenInput, setTokenInput] = useState('')
  const [showPassword, setShowPassword] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const [busy, setBusy] = useState(false)
  const [tokenMessage, setTokenMessage] = useState('')

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    setBusy(true)
    setError(null)
    try {
      if (mode === 'register') {
        await register({ email, password, full_name: fullName, role: newRole })
      } else {
        await login(email, password)
      }
    } catch (requestError) {
      setError(requestError)
    } finally {
      setBusy(false)
    }
  }

  const applyToken = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    setError(null)
    try {
      pasteToken(tokenInput)
      setTokenInput('')
      setTokenMessage('Token saved. Checking identity and role…')
    } catch (tokenError) {
      setError(tokenError)
      setTokenMessage('')
    }
  }

  return (
    <main className="auth-screen">
      <div className="auth-hero">
        <span className="hero-sparkle">✳</span>
        <span className="eyebrow">TOMATO LIVE · DELIVERY OPERATIONS</span>
        <h1>Every order has<br /><em>a live story.</em></h1>
        <p>One workspace for the people who make delivery happen—from the first tap to the front door.</p>
        <div className="hero-orbit orbit-one" />
        <div className="hero-orbit orbit-two" />
        <div className="hero-stat"><span className="hero-stat-dot" /><span>Real-time dispatch &amp; tracking</span><ArrowRight size={14} /></div>
      </div>

      <section className="auth-card">
        <div className="auth-card-top">
          <div className="brand-mark small-mark"><span>t</span></div>
          <div><span className="eyebrow">Welcome to Tomato Live</span><h2>{mode === 'login' ? 'Sign in to continue' : 'Create your account'}</h2></div>
        </div>
        <div className="auth-tabs">
          <button className={mode === 'login' ? 'active' : ''} onClick={() => { setMode('login'); setError(null) }} type="button"><LogIn size={15} /> Sign in</button>
          <button className={mode === 'register' ? 'active' : ''} onClick={() => { setMode('register'); setError(null) }} type="button"><UserPlus size={15} /> Register</button>
        </div>
        <ErrorBanner error={error} onDismiss={() => setError(null)} />
        {authError && <div className="token-warning">{authError}</div>}
        <form className="auth-form" onSubmit={(event) => void submit(event)}>
          {mode === 'register' && (
            <>
              <label className="field-label">Full name<input maxLength={120} minLength={1} onChange={(event) => setFullName(event.target.value)} required value={fullName} /></label>
              <label className="field-label">Workspace role
                <select onChange={(event) => setNewRole(event.target.value as RegisterRole)} value={newRole}>
                  <option value="customer">Customer</option>
                  <option value="restaurant">Restaurant</option>
                  <option value="rider">Rider</option>
                </select>
              </label>
            </>
          )}
          <label className="field-label">Email address<input autoComplete="email" onChange={(event) => setEmail(event.target.value)} required type="email" value={email} /></label>
          <label className="field-label">Password
            <span className="password-input">
              <input autoComplete={mode === 'login' ? 'current-password' : 'new-password'} minLength={mode === 'register' ? 8 : undefined} onChange={(event) => setPassword(event.target.value)} required type={showPassword ? 'text' : 'password'} value={password} />
              <button aria-label={showPassword ? 'Hide password' : 'Show password'} onClick={() => setShowPassword((value) => !value)} type="button">{showPassword ? <EyeOff size={16} /> : <Eye size={16} />}</button>
            </span>
          </label>
          <button className="button button-primary button-wide auth-submit" disabled={busy || checking} type="submit">
            {busy ? 'Please wait…' : mode === 'login' ? 'Sign in' : 'Create account'}<ArrowRight size={16} />
          </button>
        </form>

        <div className="auth-divider"><span />OR TEST WITH A TOKEN<span /></div>
        <details className="token-paste">
          <summary><KeyRound size={15} /> Paste or switch a bearer token</summary>
          <form onSubmit={applyToken}>
            <textarea autoComplete="off" onChange={(event) => setTokenInput(event.target.value)} placeholder="Paste a JWT (or “Bearer …”) to switch roles" rows={3} spellCheck={false} value={tokenInput} />
            <button className="button button-dark button-small" type="submit">Use token</button>
          </form>
          {tokenMessage && <span className="token-success">{tokenMessage}</span>}
        </details>
        <p className="auth-footnote">Role-specific screens follow your verified API identity. Admins must be provisioned by an existing administrator.</p>
      </section>
    </main>
  )
}
