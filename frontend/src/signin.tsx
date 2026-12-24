import { useCallback, useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import { apiFor, date } from './api'
import type { AccountInfo, Api, AuthState, Status } from './api'
import { ConfirmDialog } from './components/ConfirmDialog'
import { Brand, Icon, icons, Notice } from './ui'
import { LandingFeatures, LandingFlow, LandingFooter, LandingHero, LandingHow, LandingTop, useScrollReveal } from './pages/Landing'

export type SignedIn =
  | { kind: 'account'; csrf: string; username: string; status: Status }
  | { kind: 'key'; token: string; status: Status }

type Mode = 'setup' | 'password' | 'key'

const message = (error: unknown) => error instanceof Error ? error.message : 'Request failed'
const dockerHint = 'docker compose exec gateway python -m httpphone.admin'
const localHint = 'python -m httpphone.admin'

// Browsers that can turn the server's JSON options into WebAuthn options (Chrome 129+, Safari 18.4+, Firefox 119+).
type PasskeyApi = {
  parseCreationOptionsFromJSON(options: object): CredentialCreationOptions['publicKey']
  parseRequestOptionsFromJSON(options: object): CredentialRequestOptions['publicKey']
}
const passkeyApi = (): PasskeyApi | undefined => {
  const api = (globalThis as { PublicKeyCredential?: Partial<PasskeyApi> }).PublicKeyCredential
  return api?.parseCreationOptionsFromJSON && api.parseRequestOptionsFromJSON ? api as PasskeyApi : undefined
}
const cancelled = (error: unknown) => error instanceof DOMException && (error.name === 'NotAllowedError' || error.name === 'AbortError')

export async function getAuthState(): Promise<AuthState> {
  try {
    return await apiFor('')<AuthState>('/v1/auth/state')
  } catch {
    return { setup_required: false, passkeys: false, session: null }
  }
}

function Field({ label, hint, children }: { label: string; hint?: string; children: React.ReactNode }) {
  return <label>{label}{children}{hint && <small className="field-hint">{hint}</small>}</label>
}

function Recovery({ username }: { username?: string }) {
  const name = username || 'YOUR-USERNAME'
  return <div className="recovery">
    <p>Lost your password? Anyone who controls the server can set a new one. Your messages and settings are not touched.</p>
    <p><code>{localHint} reset-password --username {name}</code></p>
    <p className="muted">With Docker: <code>{dockerHint} reset-password --username {name}</code>. The access key from your server settings
      also still signs you in, and from Settings you can then set a new password.</p>
  </div>
}

export function SignIn({ state, notice, enter }: { state: AuthState; notice: string; enter: (session: SignedIn) => void }) {
  const [mode, setMode] = useState<Mode>(state.setup_required ? 'setup' : 'password')
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [confirm, setConfirm] = useState('')
  const [code, setCode] = useState('')
  const [token, setToken] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [forgot, setForgot] = useState(false)
  const passkeys = state.passkeys && !!passkeyApi()
  const landingRef = useScrollReveal<HTMLDivElement>()

  async function run(work: () => Promise<void>) {
    setBusy(true)
    setError('')
    try { await work() } catch (err) { setError(cancelled(err) ? 'Passkey sign-in was cancelled.' : message(err)) } finally { setBusy(false) }
  }

  const finish = async (made: { username: string; csrf: string }) => {
    const status = await apiFor('', made.csrf)<Status>('/v1/status')
    enter({ kind: 'account', csrf: made.csrf, username: made.username, status })
  }

  const submitSetup = (event: FormEvent) => {
    event.preventDefault()
    if (password !== confirm) { setError('The two passwords do not match.'); return }
    void run(async () => finish(await apiFor('')<{ username: string; csrf: string }>('/v1/auth/setup', 'POST',
      { username, password, setup_code: code })))
  }
  const submitPassword = (event: FormEvent) => {
    event.preventDefault()
    void run(async () => finish(await apiFor('')<{ username: string; csrf: string }>('/v1/auth/login', 'POST', { username, password })))
  }
  const submitKey = (event: FormEvent) => {
    event.preventDefault()
    void run(async () => {
      const key = token.trim()
      enter({ kind: 'key', token: key, status: await apiFor(key)<Status>('/v1/status') })
    })
  }
  const withPasskey = () => void run(async () => {
    const browser = passkeyApi()
    if (!browser) throw new Error('This browser does not support passkeys. Use your password.')
    const anonymous = apiFor('')
    const issued = await anonymous<{ challenge_id: string; options: object }>('/v1/auth/passkey/options', 'POST', {})
    const credential = await navigator.credentials.get({ publicKey: browser.parseRequestOptionsFromJSON(issued.options) })
    if (!credential) throw new Error('No passkey was chosen.')
    await finish(await anonymous<{ username: string; csrf: string }>('/v1/auth/passkey/login', 'POST',
      { ...(credential as PublicKeyCredential).toJSON(), challenge_id: issued.challenge_id }))
  })

  return <main className="landing" ref={landingRef}><div className="landing-inner">
    <header className="lp-header"><Brand /><LandingTop /></header>
    <section className="lp-hero" aria-label="HTTPPhone portal">
      <LandingHero />
      <div className="sign-card" id="sign-in-card"><Brand hero />
    {mode === 'setup' ? <>
      <h1>Create your admin account</h1>
      <p className="muted">This server has no account yet. You will use this username and password (or a passkey) instead of pasting a key.</p>
    </> : <h1>Sign in to HTTPPhone</h1>}
    {notice && <Notice>{notice}</Notice>}

    {mode === 'setup' && <form onSubmit={submitSetup}>
      <Field label="Setup code" hint="Copy the Account setup code from the server startup log.">
        <input value={code} onChange={event => setCode(event.target.value)} required autoFocus autoComplete="off"
          spellCheck={false} placeholder="xxxx-xxxx-xxxx-xxxx" />
      </Field>
      <div className="recovery"><p>For Docker, check <code>docker compose logs gateway</code> for the account setup code.</p>
        <p className="muted">To print it again on the server, run <code>{localHint} setup-code</code> or <code>{dockerHint} setup-code</code> with Docker.</p></div>
      <Field label="Username"><input value={username} onChange={event => setUsername(event.target.value)} required
        autoComplete="username" autoCapitalize="none" spellCheck={false} placeholder="for example: owner" /></Field>
      <Field label="Password" hint="At least 12 characters. Three or four random words work well.">
        <input type="password" value={password} onChange={event => setPassword(event.target.value)} required
          minLength={12} autoComplete="new-password" /></Field>
      <Field label="Repeat password"><input type="password" value={confirm} onChange={event => setConfirm(event.target.value)}
        required minLength={12} autoComplete="new-password" /></Field>
      {error && <Notice error>{error}</Notice>}
      <button type="submit" disabled={busy}>{busy ? 'Creating…' : 'Create account and open workspace'}</button>
      <button type="button" className="text-button" onClick={() => { setMode('key'); setError('') }}>I have an access key instead</button>
    </form>}

    {mode === 'password' && <form onSubmit={submitPassword}>
      <Field label="Username"><input value={username} onChange={event => setUsername(event.target.value)} required autoFocus
        autoComplete="username webauthn" autoCapitalize="none" spellCheck={false} /></Field>
      <Field label="Password"><input type="password" value={password} onChange={event => setPassword(event.target.value)} required
        autoComplete="current-password webauthn" /></Field>
      {error && <Notice error>{error}</Notice>}
      <button type="submit" disabled={busy}>{busy ? 'Signing in…' : 'Sign in'}</button>
      {passkeys && <button type="button" className="secondary" disabled={busy} onClick={withPasskey}>
        <Icon as={icons.key} size={16} /> Sign in with a passkey</button>}
      <div className="sign-links">
        <button type="button" className="text-button" onClick={() => setForgot(!forgot)} aria-expanded={forgot}>Forgot your password?</button>
        <button type="button" className="text-button" onClick={() => { setMode('key'); setError('') }}>Use an access key</button>
      </div>
      {forgot && <Recovery username={username.trim().toLowerCase() || undefined} />}
    </form>}

    {mode === 'key' && <form onSubmit={submitKey}>
      <Field label="Access key" hint="The key from your server settings, or an API key for a limited view.">
        <input type="password" autoComplete="off" value={token} onChange={event => setToken(event.target.value)} required autoFocus
          placeholder="Paste your workspace key" /></Field>
      {error && <Notice error>{error}</Notice>}
      <button type="submit" disabled={busy}>{busy ? 'Connecting…' : 'Open workspace'}</button>
      <div className="sign-links">
        <button type="button" className="text-button" onClick={() => { setMode(state.setup_required ? 'setup' : 'password'); setError('') }}>
          {state.setup_required ? 'Create an account instead' : 'Back to username and password'}</button>
      </div>
    </form>}
      <p className="lp-signin-note">Self-hosted · your data stays on your own server</p>
      </div>
    </section>
    <LandingFlow />
    <LandingHow />
    <LandingFeatures />
    <LandingFooter />
  </div></main>
}

const agentName = (agent: string) => {
  const browser = /Edg\//.test(agent) ? 'Edge' : /Firefox\//.test(agent) ? 'Firefox' : /Chrome\//.test(agent) ? 'Chrome'
    : /Safari\//.test(agent) ? 'Safari' : 'Browser'
  const system = /iPhone|iPad/.test(agent) ? 'iOS' : /Android/.test(agent) ? 'Android' : /Mac OS/.test(agent) ? 'macOS'
    : /Windows/.test(agent) ? 'Windows' : /Linux/.test(agent) ? 'Linux' : ''
  return system ? `${browser} on ${system}` : browser
}

/** Settings → Account: password, passkeys and signed-in browsers (or, for an access key, how to get a password). */
export function AccountPanel({ api, identity, onSignedOut }: {
  api: Api; identity: { kind: 'account'; username: string } | { kind: 'key' }; onSignedOut: (reason: string) => void
}) {
  const [info, setInfo] = useState<AccountInfo>()
  const [result, setResult] = useState({ text: '', error: false })
  const [busy, setBusy] = useState(false)
  const [confirmPasskey, setConfirmPasskey] = useState<{ id: string; name: string } | null>(null)
  const [current, setCurrent] = useState('')
  const [next, setNext] = useState('')
  const [again, setAgain] = useState('')
  const [keyName, setKeyName] = useState('This device')
  const [username, setUsername] = useState('')
  const [created, setCreated] = useState(false)
  const account = identity.kind === 'account'

  const load = useCallback(async () => {
    if (!account) return
    try { setInfo(await api<AccountInfo>('/v1/auth/account')) } catch (err) { setResult({ text: message(err), error: true }) }
  }, [api, account])
  useEffect(() => { void load() }, [load])

  async function run(work: () => Promise<string | void>) {
    setBusy(true)
    setResult({ text: '', error: false })
    try {
      const text = await work()
      if (text) setResult({ text, error: false })
    } catch (err) {
      setResult({ text: cancelled(err) ? 'That was cancelled.' : message(err), error: true })
    } finally { setBusy(false) }
  }

  const changePassword = (event: FormEvent) => {
    event.preventDefault()
    if (next !== again) { setResult({ text: 'The two new passwords do not match.', error: true }); return }
    void run(async () => {
      await api('/v1/auth/password', 'PUT', { current_password: current, new_password: next })
      setCurrent(''); setNext(''); setAgain('')
      await load()
      return 'Password changed. Your other browsers were signed out.'
    })
  }
  const addPasskey = () => void run(async () => {
    const browser = passkeyApi()
    if (!browser) throw new Error('This browser does not support passkeys.')
    const issued = await api<{ challenge_id: string; options: object }>('/v1/auth/passkeys/options', 'POST', {})
    const credential = await navigator.credentials.create({ publicKey: browser.parseCreationOptionsFromJSON(issued.options) })
    if (!credential) throw new Error('No passkey was created.')
    await api('/v1/auth/passkeys', 'POST', {
      ...(credential as PublicKeyCredential).toJSON(), challenge_id: issued.challenge_id, name: keyName.trim() || 'Passkey' })
    await load()
    return 'Passkey added. Next time choose “Sign in with a passkey”.'
  })
  const removePasskey = (id: string, name: string) => {
    setConfirmPasskey({ id, name })
  }
  const confirmRemovePasskey = () => {
    if (!confirmPasskey) return
    const target = confirmPasskey
    setConfirmPasskey(null)
    void run(async () => { await api(`/v1/auth/passkeys/${target.id}`, 'DELETE'); await load(); return 'Passkey removed.' })
  }
  const signOutOthers = () => void run(async () => {
    const done = await api<{ revoked: number }>('/v1/auth/sessions/revoke-others', 'POST', {})
    await load()
    return done.revoked ? `Signed out ${done.revoked} other browser${done.revoked === 1 ? '' : 's'}.` : 'No other browsers were signed in.'
  })
  const createAccount = (event: FormEvent) => {
    event.preventDefault()
    if (next !== again) { setResult({ text: 'The two passwords do not match.', error: true }); return }
    void run(async () => {
      await api('/v1/auth/account', 'POST', { username, password: next })
      setNext(''); setAgain(''); setCreated(true)
      return `Created “${username.trim().toLowerCase()}”. Sign out, then sign in with that username and password.`
    })
  }

  if (!account) {
    return <section className="panel settings-panel" aria-labelledby="account-title">
      <div className="settings-head"><div>
        <h2 id="account-title">Sign-in</h2>
        <p className="muted">You are using an access key. Create a username and password so nobody has to keep that key, and so you can add a passkey.</p>
      </div></div>
      {result.text && <Notice error={result.error}>{result.text}</Notice>}
      {!created && <form className="account-form" onSubmit={createAccount}>
        <Field label="Username"><input value={username} onChange={event => setUsername(event.target.value)} required autoComplete="username"
          autoCapitalize="none" spellCheck={false} /></Field>
        <Field label="Password" hint="At least 12 characters."><input type="password" value={next} onChange={event => setNext(event.target.value)}
          required minLength={12} autoComplete="new-password" /></Field>
        <Field label="Repeat password"><input type="password" value={again} onChange={event => setAgain(event.target.value)} required
          minLength={12} autoComplete="new-password" /></Field>
        <button type="submit" disabled={busy}>Create sign-in</button>
      </form>}
    </section>
  }

  return <section className="panel settings-panel" aria-labelledby="account-title">
    <div className="settings-head"><div>
      <h2 id="account-title">Account and sign-in</h2>
      <p className="muted">Signed in as <strong>{identity.username}</strong>{info ? ` · workspace ${info.workspace}` : ''}.</p>
    </div></div>
    {result.text && <Notice error={result.error}>{result.text}</Notice>}

    <div className="account-block">
      <h3>Change password</h3>
      <form className="account-form" onSubmit={changePassword}>
        <Field label="Current password"><input type="password" value={current} onChange={event => setCurrent(event.target.value)} required
          autoComplete="current-password" /></Field>
        <Field label="New password" hint="At least 12 characters."><input type="password" value={next}
          onChange={event => setNext(event.target.value)} required minLength={12} autoComplete="new-password" /></Field>
        <Field label="Repeat new password"><input type="password" value={again} onChange={event => setAgain(event.target.value)} required
          minLength={12} autoComplete="new-password" /></Field>
        <button type="submit" disabled={busy}>Change password</button>
      </form>
    </div>

    <div className="account-block">
      <h3>Passkeys</h3>
      <p className="muted">Sign in with your fingerprint, face or device PIN. Nothing to type, and it cannot be phished.</p>
      {!info ? <p className="muted">Loading…</p> : info.passkeys.length === 0 ? <p className="muted">No passkeys yet.</p> :
        <ul className="audit-list">{info.passkeys.map(key => <li key={key.id}>
          <span><strong>{key.name}</strong></span>
          <span className="muted">Added {date(key.created)}{key.last_used ? ` · used ${date(key.last_used)}` : ' · never used'}</span>
          <button type="button" className="text-button" disabled={busy} onClick={() => removePasskey(key.id, key.name)}>Remove</button>
        </li>)}</ul>}
      {passkeyApi() ? <div className="erase-row">
        <label>Name this passkey<input value={keyName} maxLength={60} onChange={event => setKeyName(event.target.value)} /></label>
        <button type="button" className="secondary" disabled={busy} onClick={addPasskey}>Add a passkey</button>
      </div> : <p className="muted">This browser cannot create passkeys. Try a current Chrome, Edge, Safari or Firefox over HTTPS or on localhost.</p>}
      <p className="muted">Passkeys need the address you normally use (a domain name or <code>localhost</code>, not a bare IP address).</p>
    </div>

    <div className="account-block">
      <h3>Signed-in browsers</h3>
      {!info ? <p className="muted">Loading…</p> : <ul className="audit-list">{info.sessions.map((item, index) => <li key={index}>
        <span><strong>{agentName(item.agent)}</strong>{item.current && <span className="tool-badge ok">This browser</span>}</span>
        <span className="muted">{item.method === 'passkey' ? 'Passkey' : 'Password'}{item.address ? ` · ${item.address}` : ''} · active {date(item.last_seen)}</span>
      </li>)}</ul>}
      <button type="button" className="secondary" disabled={busy || !info || info.sessions.length < 2} onClick={signOutOthers}>
        Sign out other browsers</button>
    </div>

    <div className="account-block">
      <h3>Lost access?</h3>
      <Recovery username={identity.username} />
    </div>
    <button type="button" className="text-button" onClick={() => onSignedOut('')}>
      <Icon as={icons.logout} size={16} />Sign out of this browser</button>
    <ConfirmDialog
      open={confirmPasskey !== null}
      title={`Remove the passkey “${confirmPasskey?.name ?? ''}”?`}
      consequences={['You can still sign in with your password or another passkey.']}
      confirmLabel="Remove passkey"
      cancelLabel="Keep passkey"
      busy={busy}
      onConfirm={confirmRemovePasskey}
      onCancel={() => setConfirmPasskey(null)}
    />
  </section>
}

