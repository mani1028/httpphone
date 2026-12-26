import { Globe } from 'lucide-react'
import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { FormEvent, ReactNode } from 'react'
import { createRoot } from 'react-dom/client'
import { apiFor, ApiError, date, label } from './api'
import type { Api, ApiKey, AuthState, Channel, Job, LabReport, Metrics, Status, Timeline } from './api'
import { AccountPanel, SignIn, getAuthState } from './signin'
import type { SignedIn } from './signin'
import { ActivityPager, Pager } from './Pager'
import { activityPageCount } from './pagination'
import { Avatar, Brand, EmptyState, FieldIcon, Icon, icons, Notice, pageIcon, WhatsAppPhoneRequirements } from './ui'
import { Smartphone } from 'lucide-react'
import { StatusPill } from './components/StatusPill'
import { ProviderPicker } from './components/ProviderPicker'
import { ConfirmDialog } from './components/ConfirmDialog'
import { JobDrawer, type SendPrefill } from './components/JobDrawer'
import { AndroidAppPage } from './pages/AndroidApp'
import { HowItWorksPage } from './pages/HowItWorks'
import { SendPage } from './pages/Send'
import { VoiceTestRoutes } from './VoiceTestRoutes'
import './style.css'
import './design-tokens.css'
import './landing.css'
import './portal-polish.css'

const OTPPage = lazy(() => import('./business').then(module => ({ default: module.OTPPage })))
const CampaignPage = lazy(() => import('./business').then(module => ({ default: module.CampaignPage })))
const DeveloperPage = lazy(() => import('./integrate').then(module => ({ default: module.DeveloperPage })))
const simBridgeHash = '#sim-bridge'

const formatPairCode = (value: string) => value.length === 8 ? value.replace(/(\d{4})(\d{4})/, '$1 $2') : value.replace(/(\d{3})(\d{3})/, '$1 $2')

/** Name shown on the phone and in pairing copy — must match the Android app label. */
const GATEWAY_APP_NAME = 'HTTPPhone'

type Page = 'Activity' | 'Overview' | 'Send' | 'SMS' | 'Voice' | 'OTP' | 'Campaigns' | 'Phone gateway' | 'WhatsApp' | 'Integrations' | 'Developers' | 'Webhooks' | 'API keys' | 'Settings' | 'Android app' | 'How it works'
const channelPages: Record<Channel, Page> = { sms: 'SMS', voice: 'Voice', whatsapp: 'WhatsApp' }
const phoneChannels = ['sms', 'voice', 'whatsapp'] as const
/* Space Build v5 nav: Workspace / Build / Companion app / Project.
   'Send' is the one composer (channel tabs above ChannelPage);
   'Phones' is the Phone gateway page relabelled; 'Android app'
   and 'How it works' are info pages. Channel pages (SMS/Voice/
   WhatsApp) stay reachable — they are the per-channel views the
   Send tabs and phone cards link into. */
const workspaceNav: { page: Page; label: string; group: string }[] = [
  { page: 'Overview', label: 'Home', group: 'Workspace' },
  { page: 'Send', label: 'Send', group: 'Workspace' },
  { page: 'Activity', label: 'Activity', group: 'Workspace' },
  { page: 'Phone gateway', label: 'Phones', group: 'Workspace' },
  { page: 'Settings', label: 'Settings', group: 'Workspace' },
  { page: 'Developers', label: 'Developers', group: 'Scoped' },
  { page: 'OTP', label: 'OTP', group: 'Scoped' },
  { page: 'Campaigns', label: 'Campaigns', group: 'Scoped' },
]
const pageTitle: Record<Page, string> = {
  Overview: 'HTTPPhone Workspace',
  Activity: 'Activity',
  Send: 'Send',
  SMS: 'SMS',
  Voice: 'Voice',
  OTP: 'OTP',
  Campaigns: 'Campaigns',
  'Phone gateway': 'Phones',
  WhatsApp: 'WhatsApp',
  Integrations: 'Integrations',
  Developers: 'Developers',
  Webhooks: 'Webhooks',
  'API keys': 'API keys',
  Settings: 'Settings',
  'Android app': 'Android app',
  'How it works': 'How it works',
}
const pageLead: Partial<Record<Page, string>> = {
  Overview: 'Your private SMS, Voice and WhatsApp gateway.',
  Send: 'Pick a channel, pick a phone or route, send.',
  SMS: 'Send texts and check replies from your connected phones.',
  Voice: 'Calls route to your paired app. The phone dials from its SIM.',
  'Phone gateway': 'Paired Android phones that send for you. Max 10.',
  WhatsApp: 'Queued from the portal like SMS — the paired app sends through WhatsApp on the phone. No Meta API needed.',
  Webhooks: 'Receive delivery and inbound events on your server.',
  'API keys': 'Create keys your app uses to call the HTTP API.',
  Developers: 'Create a key, call the API, the app delivers.',
  Settings: 'Manage workspace channels, sending limits, and connected phones.',
  'Android app': 'Pair it once — it sends SMS, calls & WhatsApp from API jobs.',
}
const keyScopes: { value: string; label: string; tip: string }[] = [
  { value: 'admin', label: 'All', tip: 'Full workspace: phone, webhooks, keys, send, and logs.' },
  { value: 'dispatch', label: 'Send messages & calls', tip: 'Send SMS, WhatsApp and calls, and read activity.' },
  { value: 'read', label: 'Read only', tip: 'View logs, metrics, and phone status.' },
  { value: 'otp', label: 'OTP', tip: 'Issue and verify one-time codes.' },
  { value: 'marketing', label: 'Campaigns', tip: 'Campaigns and marketing consent.' },
  { value: 'optout', label: 'Opt-out only', tip: 'Marketing opt-out endpoint only.' },
]
const scopeLabel = (value: string) => keyScopes.find(item => item.value === value)?.label ?? label(value)

function ScopeSelect({ value, onChange, disabled = false }: {
  value: string; onChange: (value: string) => void; disabled?: boolean
}) {
  return <select value={value} disabled={disabled} onChange={event => onChange(event.target.value)}>
    <optgroup label="Gateway">
      {keyScopes.filter(item => ['admin', 'dispatch', 'read'].includes(item.value)).map(item =>
        <option key={item.value} value={item.value}>{item.label}</option>)}
    </optgroup>
    <optgroup label="Optional products">
      {keyScopes.filter(item => !['admin', 'dispatch', 'read'].includes(item.value)).map(item =>
        <option key={item.value} value={item.value}>{item.label}</option>)}
    </optgroup>
  </select>
}
const message = (error: unknown) => error instanceof Error ? error.message : 'Request failed'
const channelName = (channel: Channel) => channel === 'sms' ? 'SMS' : channel === 'voice' ? 'Voice' : 'WhatsApp'

/** Route names: Android Local Server and handset. */
function routeProviderLabel(provider: string, platformCloud: boolean) {
  if (provider === 'handset') return 'Handset · your SIM'
  if (provider === 'web') return 'Web call'
  if (provider === 'bluetooth') return 'SIM + AI (Bluetooth)'
  if (provider === 'sim_sip') return 'Testing · SIM + API'
  if (provider === 'android') return platformCloud ? 'Cloud SMS · platform Android local' : 'Android local server'
  return label(provider)
}
const pollingStates = new Set(['queued', 'dispatching', 'provider_accepted', 'sent', 'ringing', 'answered'])
const statuses: Record<Channel, string[]> = {
  sms: ['queued', 'dispatching', 'provider_accepted', 'sent', 'delivered', 'failed', 'unknown', 'cancelled', 'expired'],
  voice: ['queued', 'dispatching', 'provider_accepted', 'ringing', 'answered', 'completed', 'failed', 'unknown', 'cancelled', 'expired'],
  whatsapp: ['queued', 'dispatching', 'provider_accepted', 'sent', 'delivered', 'failed', 'unknown', 'cancelled', 'expired'],
}
type Retries = Map<string, string>
const phonePattern = '\\+[1-9][0-9]{7,14}'
const sessionKey = 'httpphone.session'
const stateClass = (value: string) => value.trim().toLowerCase().replaceAll(/[_\s]+/g, '-')
type LogFilters = { recipient: string; status: string; provider: string; range: string }
const noFilters: LogFilters = { recipient: '', status: '', provider: '', range: '' }
const dateRanges: { value: string; label: string; seconds: number }[] = [
  { value: '', label: 'Any time', seconds: 0 },
  { value: '1d', label: 'Last 24 hours', seconds: 86400 },
  { value: '7d', label: 'Last 7 days', seconds: 7 * 86400 },
  { value: '30d', label: 'Last 30 days', seconds: 30 * 86400 },
]
const filtered = (values: LogFilters) =>
  Boolean(values.recipient || values.status || values.provider || values.range)

function Panel({ title, children, className = '', id }: { title: string; children: ReactNode; className?: string; id?: string }) {
  return <section id={id} className={`panel ${className}`.trim()}><h2>{title}</h2>{children}</section>
}

function statusText(value: string, provider?: string) {
  if (provider === 'handset' && value === 'answered') return 'Line active'
  if (provider === 'handset' && value === 'ringing') return 'Dialing'
  return label(value)
}

function State({ value, provider }: { value: string; provider?: string }) {
  return <span className={`state state-${stateClass(value)}`}>{statusText(value, provider)}</span>
}

function App() {
  const [session, setSession] = useState<SignedIn>()
  const [auth, setAuth] = useState<AuthState>()
  const [booting, setBooting] = useState(true)
  const [notice, setNotice] = useState('')
  const [localOpen, setLocalOpen] = useState(false)
  useEffect(() => {
    void (async () => {
      const state = await getAuthState()
      setAuth(state)
      try {
        if (state.session) {
          const status = await apiFor('', state.session.csrf)<Status>('/v1/status')
          setSession({ kind: 'account', csrf: state.session.csrf, username: state.session.username, status })
        } else {
          const saved = JSON.parse(sessionStorage.getItem(sessionKey) ?? 'null') as { token?: string } | null
          if (saved?.token) setSession({ kind: 'key', token: saved.token, status: await apiFor(saved.token)<Status>('/v1/status') })
          else if (state.local_open) {
            // Self-hosted local mode (./httpphone up): open the workspace directly, no login wall.
            setLocalOpen(true)
            setSession({ kind: 'key', token: '', status: await apiFor('')<Status>('/v1/status') })
          }
        }
      } catch {
        sessionStorage.removeItem(sessionKey)
      }
      setBooting(false)
    })()
  }, [])
  const leave = useCallback(async (reason = '') => {
    // An account session is revoked on the server too, so the cookie cannot be reused after signing out.
    if (session?.kind === 'account') await apiFor('', session.csrf)('/v1/auth/logout', 'POST').catch(() => undefined)
    sessionStorage.removeItem(sessionKey)
    const state = await getAuthState()
    setAuth(state)
    setNotice(reason)
    // Local-open self-hosted mode has nothing to sign out of: stay in the workspace.
    if (state.local_open && !state.session) {
      try { setSession({ kind: 'key', token: '', status: await apiFor('')<Status>('/v1/status') }); return } catch { /* fall through to the gate */ }
    }
    setSession(undefined)
  }, [session])
  if (booting || !auth) {
    return <main className="sign-in"><div className="sign-card boot-card"><Brand hero />
      <div className="boot-bar" aria-hidden="true"><span /></div>
      <p className="muted" role="status">Restoring workspace…</p></div></main>
  }
  return session ? <Workspace session={session} leave={leave} localOpen={localOpen} />
    : <SignIn state={auth} notice={notice} enter={next => {
      if (next.kind === 'key') sessionStorage.setItem(sessionKey, JSON.stringify({ token: next.token }))
      setSession(next)
    }} />
}

function Workspace({ session, leave, localOpen = false }: { session: SignedIn; leave: (reason?: string) => void | Promise<void>; localOpen?: boolean }) {
  const initial = session.status
  const [status, setStatus] = useState(initial)
  const [page, setPage] = useState<Page>(initial.scope === 'otp' ? 'OTP' : initial.scope === 'marketing' ? 'Campaigns'
    : initial.scope === 'optout' ? 'Developers' : location.hash === '#whatsapp' && initial.services.whatsapp ? 'WhatsApp'
    : location.hash === '#send' ? 'Send' : location.hash === '#phones' ? 'Phone gateway'
    : location.hash === '#android-app' ? 'Android app' : location.hash === '#how-it-works' ? 'How it works'
    : location.hash === '#connections' ? 'Phone gateway' : location.hash === '#activity' ? 'Activity' : initial.services.voice && location.hash === simBridgeHash ? 'Voice' : 'Overview')
  const [sendChannel, setSendChannel] = useState<Channel>('sms')
  const [sendPrefill, setSendPrefill] = useState<SendPrefill | null>(null)
  const retries = useRef<Retries>(new Map())
  const api = useCallback<Api>(async <T,>(...args: Parameters<Api>): Promise<T> => {
    try {
      return await (session.kind === 'key' ? apiFor(session.token) : apiFor('', session.csrf))<T>(...args)
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        void leave(session.kind === 'key' ? 'Your access key is no longer accepted. Sign in again.' : 'Your session ended. Sign in again.')
      }
      throw err
    }
  }, [session, leave])
  const allowed = (item: Page) => {
    const channel = phoneChannels.find(ch => channelPages[ch] === item)
    if (channel && !status.services[channel]) return false
    // Info pages are visible to every scope — they explain the product.
    if (item === 'Android app' || item === 'How it works') return true
    if (status.scope === 'admin') return true
    if (item === 'Send') return status.scope === 'dispatch' && phoneChannels.some(ch => status.services[ch])
    if (status.scope === 'otp') return ['OTP', 'WhatsApp', 'Developers'].includes(item)
    if (status.scope === 'optout') return item === 'Developers'
    if (status.scope === 'marketing') return ['Campaigns', 'WhatsApp', 'Developers'].includes(item)
    return ['Overview', 'Activity', 'SMS', 'Voice', 'WhatsApp', 'Phone gateway', 'Developers', 'Settings'].includes(item)
  }
  const accountName = session.kind === 'account' ? session.username : status.scope === 'admin' ? 'admin' : status.workspace
  const heading = useRef<HTMLHeadingElement>(null)
  const [phones, setPhones] = useState<PhoneInfo[]>([])
  const [sendFrom, setSendFrom] = useState<string>()
  const [startPairing, setStartPairing] = useState(false)
  const updateWebhookStatus = useCallback((enabled: boolean) => {
    setStatus(current => current.webhook_enabled === enabled ? current : { ...current, webhook_enabled: enabled })
  }, [])
  const paired = phones.length > 0
  const phonesOnline = phones.filter(phone => phone.online).length
  const onlineChannel = phoneChannels.find(ch => status.services[ch] && phones.some(phone => phone.online && phone.channels[ch]))
  const homeChannel = onlineChannel ?? phoneChannels.find(ch => status.services[ch])
  const activeChannel = phoneChannels.find(ch => channelPages[ch] === page)
  // Send page: the tab channel, falling back to the first enabled channel.
  const effectiveSendChannel = status.services[sendChannel] ? sendChannel : homeChannel ?? 'sms'
  const activeServicePaused = activeChannel !== undefined && !status.services[activeChannel]
  const primaryNav = workspaceNav.filter(item =>
    allowed(item.page) && (item.group === 'Workspace' || ['otp', 'marketing', 'optout'].includes(status.scope))
  )
  const headerTone = phonesOnline ? 'online' : paired ? 'offline' : 'idle'
  useEffect(() => {
    if (!['admin', 'read', 'dispatch'].includes(status.scope)) return
    const needsRoster = page === 'Overview' || page === 'Send' || page === 'Activity'
      || page === 'Developers' || page === 'Webhooks' || page === 'API keys'
      || page === 'Settings' || page === 'Integrations' || (activeChannel && !activeServicePaused)
    if (!needsRoster) return
    const liveRoster = page === 'Overview' || page === 'Send' || page === 'Activity' || Boolean(activeChannel)
    let active = true
    let fetching = false
    const refresh = async () => {
      if (document.hidden || fetching) return
      fetching = true
      try {
        const result = await api<{ phones: PhoneInfo[] }>('/v1/handset')
        if (active) setPhones(result.phones)
      } catch { /* Keep the last known roster until the next refresh. */ }
      finally { fetching = false }
    }
    void refresh()
    const timer = liveRoster ? window.setInterval(refresh, 6000) : undefined
    document.addEventListener('visibilitychange', refresh)
    return () => {
      active = false
      window.clearInterval(timer)
      document.removeEventListener('visibilitychange', refresh)
    }
  }, [api, status.scope, page, activeChannel, activeServicePaused])
  useEffect(() => {
    let current = true
    const sync = () => {
      if (!document.hidden) void api<Status>('/v1/status')
        .then(next => { if (current) setStatus(next) }).catch(() => {})
    }
    document.addEventListener('visibilitychange', sync)
    return () => { current = false; document.removeEventListener('visibilitychange', sync) }
  }, [api])
  useEffect(() => {
    if (location.hash === simBridgeHash && !status.capabilities.dev_sim_voice) {
      history.replaceState(null, '', `${location.pathname}${location.search}`)
    }
  }, [status.capabilities.dev_sim_voice])
  useEffect(() => {
    if (activeServicePaused) {
      setSendFrom(undefined)
      setPage(['otp', 'marketing'].includes(status.scope) ? 'Developers' : 'Overview')
    }
  }, [activeServicePaused, status.scope])

  const headerBadge = phonesOnline ? 'All Systems Online' : paired ? 'Phones Offline' : 'Ready to Pair'
  const currentTitle = pageTitle[page]
  const currentLead = pageLead[page]
  useEffect(() => {
    heading.current?.focus({ preventScroll: true })
    window.scrollTo({ top: 0 })
  }, [page, sendFrom])
  function navigate(next: Page, device?: string, addPhone = false) {
    if (!allowed(next)) return
    setSendFrom(device)
    setStartPairing(addPhone)
    setPage(next)
  }
  const navButton = (item: (typeof workspaceNav)[number]) => <button type="button" key={item.page}
    aria-current={page === item.page ? 'page' : undefined} onClick={() => navigate(item.page)}>
    <Icon as={pageIcon(item.page)} /><span>{item.label}</span>
  </button>
  const canSend = status.scope === 'admin' || status.scope === 'dispatch'
  const launchFromPhone = (channel: Channel, id: string) =>
    navigate(channelPages[channel], id)
  return <div className="shell">
    <a className="skip-link" href="#main">Skip to content</a>
    <aside className="rail" aria-label="Workspace sidebar">
      <Brand />
      <nav aria-label="Workspace">
        {primaryNav.map(navButton)}
        <a className="rail-link" href="/site/" title="Open the HTTPPhone website">
          <Icon as={Globe} size={18} /><span>Website</span><span className="rail-link-ext" aria-hidden="true">↗</span>
        </a>
      </nav>
      <div className="side-footer">
        <button type="button" className="workspace-meta workspace-meta-card" title={`Workspace ${status.workspace}`}
          onClick={() => navigate('Settings')}>
          <Avatar name={accountName} />
          <span className="workspace-text">
            <strong>{accountName}</strong>
            <span className="workspace-sub">Workspace</span>
          </span>
          <Icon as={icons.chevron} size={16} className="workspace-chevron" />
        </button>
        {localOpen
          ? <p className="local-open-note"><span className="local-open-dot" aria-hidden="true" />Self-hosted · local access</p>
          : <button type="button" className="text-button" onClick={() => leave()}>
            <Icon as={icons.logout} size={16} />Sign out</button>}
      </div>
    </aside>
    <div className="stage">
      <div className="mobile-top">
        <Brand />
        <div className="mobile-top-actions">
          <span className="mobile-workspace" title={`Workspace ${status.workspace}`}>
            {accountName}
          </span>
          {!localOpen && <button type="button" className="text-button icon-only" aria-label="Sign out" onClick={() => leave()}>
            <Icon as={icons.logout} size={18} /></button>}
        </div>
      </div>
      <main className="content" id="main">
        <header>
          <div>
            <div className="eyebrow">{page === 'Overview' ? 'Workspace home' : `${status.workspace} workspace`}</div>
            <h1 tabIndex={-1} ref={heading}>{currentTitle}</h1>
            {currentLead && <p className="page-lead">{currentLead}</p>}
          </div>
          <div className="status-pills" aria-label="Gateway status">
            <span className="status-pill is-ok"><span aria-hidden="true" />Gateway online</span>
            <span className={`status-pill ${status.capabilities.dev_sim_voice ? 'is-ok' : 'is-muted'}`}><span aria-hidden="true" />Voice Engine {status.capabilities.dev_sim_voice ? 'ready' : 'off'}</span>
            <span className="portal-health" data-tone={headerTone}><span aria-hidden="true" />{phonesOnline ? `${phonesOnline} phone${phonesOnline === 1 ? '' : 's'} online` : headerBadge}</span>
          </div>
        </header>
        {page === 'Activity' && <UnifiedActivity api={api} status={status} phones={phones}
          onOpenSend={prefill => { setSendChannel(prefill.channel); setSendPrefill(prefill); setPage('Send') }} />}
        {page === 'Overview' && <HomeOverview
          api={api}
          status={status}
          phones={phones}
          phonesOnline={phonesOnline}
          canSend={canSend}
          homeChannel={homeChannel}
          onAddPhone={() => navigate('Phone gateway', undefined, true)}
          onApiKeys={() => navigate('Developers')}
          onSend={() => { if (homeChannel) { setSendChannel(homeChannel); navigate('Send') } }}
          onActivity={() => navigate('Activity')}
          onOpenVoice={() => { window.location.hash = simBridgeHash; setPage('Voice') }}
        />}
        {page === 'Send' && <SendPage
          api={api}
          status={status}
          phones={phones}
          retries={retries.current}
          initialChannel={effectiveSendChannel}
          prefill={sendPrefill}
          onClearPrefill={() => setSendPrefill(null)}
          onOpenActivity={() => navigate('Activity')}
          onOpenPhones={() => navigate('Phone gateway')}
        />}
        {page === 'Android app' && <AndroidAppPage onNavigate={next => navigate(next as Page)} />}
        {page === 'How it works' && <HowItWorksPage onNavigate={next => navigate(next as Page)} />}
        {activeChannel && !activeServicePaused &&
          <ChannelPage key={`${page}:${sendFrom ?? 'all'}`} channel={activeChannel}
            status={status} api={api} retries={retries.current}
            paired={paired} phones={phones}
            lockedDevice={sendFrom} composeOnOpen={Boolean(sendFrom)} onViewAll={() => navigate(page)} />}
        {page === 'Phone gateway' && <PhoneGateway key={startPairing ? 'add' : sendFrom ?? 'roster'} initialPhone={sendFrom} initialAdd={startPairing}
          status={status} api={api} onPhones={setPhones} onSend={launchFromPhone}
          onOpenSend={prefill => { setSendChannel(prefill.channel); setSendPrefill(prefill); setPage('Send') }} />}
        {page === 'Phone gateway' && (status.providers.meta || status.providers.openwa) && <WhatsAppConnections status={status} api={api} />}
        {page === 'Webhooks' && <Webhooks api={api} status={status} phones={phones}
          updated={updateWebhookStatus} />}
        <Suspense fallback={<p className="muted" role="status">Loading tools…</p>}>
          {page === 'OTP' && <OTPPage api={api} status={status} retries={retries.current} paired={paired} />}
          {page === 'Campaigns' && <CampaignPage api={api} />}
          {page === 'Developers' && <DeveloperPage status={status} paired={paired}
            openKeys={() => navigate('API keys')} openRoutes={() => navigate('Integrations')} openWebhooks={() => navigate('Webhooks')} />}
        </Suspense>
        {page === 'Developers' && <>
          <section className="panel" aria-label="API keys">
            <h2>API keys</h2>
            <p className="muted">Secret shown once. Keep it on your server.</p>
            <Keys api={api} phones={phones} />
          </section>
          <Webhooks api={api} status={status} phones={phones} updated={updateWebhookStatus} />
          <section className="panel" aria-label="OTP">
            <h2>OTP</h2>
            <p className="muted"><code>POST /v1/otp</code> via SMS (app route). Codes never stored. Only trust <code>verified: true</code> in live mode.</p>
            <button type="button" className="secondary" onClick={() => navigate('OTP')}>Open OTP</button>
          </section>
        </>}
        {page === 'Integrations' && <IntegrationsHub status={status} paired={paired} onNavigate={navigate} />}
        {page === 'Settings' && <Settings api={api} status={status} phoneCount={phones.length}
          identity={session.kind === 'account' ? { kind: 'account', username: session.username } : { kind: 'key' }}
          signOut={reason => void leave(reason)}
          updated={next => setStatus(next)}
          openAdvanced={navigate} />}
        {page === 'API keys' && <Keys api={api} phones={phones} />}
      </main>
    </div>
    <nav className="bottom-tabs" aria-label="Primary">
      {primaryNav.map(item => <button type="button" key={`tab-${item.page}`}
        aria-current={page === item.page ? 'page' : undefined}
        onClick={() => navigate(item.page)}>
        <Icon as={pageIcon(item.page)} size={20} />
        <span className="tab-label">{item.label}</span>
      </button>)}
    </nav>
  </div>
}

type DeviceChannels = { sms: boolean; voice: boolean; whatsapp: boolean }

type PhoneDetail = PhoneInfo & {
  sms_per_minute: number
  activity_24h: { channel: string; status: string; count: number }[]
  api_keys: { id: string; name: string; scope: string }[]
  channels: DeviceChannels
  webhook: { configured: boolean; url: string; enabled: boolean }
}

function IntegrationsHub({ status, paired, onNavigate }: {
  status: Status; paired: boolean; onNavigate: (page: Page) => void
}) {
  return <>
    <div className="integrations-grid">
      <Panel title="Paired Android phone" className="integration-lane">
        <State value={paired ? 'paired' : 'setup required'} />
        <p>Manage channels for each phone.</p>
        <button type="button" className="secondary" onClick={() => onNavigate('Phone gateway')}>Phones</button>
      </Panel>
      <Panel title="API and webhooks" className="integration-lane">
        <State value={status.webhook_enabled ? 'webhook configured' : 'optional webhook'} />
        <p>Send through your paired phone and get signed webhooks.</p>
        <button type="button" className="secondary" onClick={() => onNavigate('Developers')}>Integrate</button>
      </Panel>
      {status.providers.bluetooth && !status.key_device && <Panel title="SIM + AI (Bluetooth)" className="integration-lane">
        <State value="configured" />
        <p>Call an approved number from your Bluetooth-paired SIM with the AI agent.</p>
        <div className="row">
          <button type="button" className="secondary" onClick={() => onNavigate('Developers')}>API example</button>
          {status.services.voice && <button type="button" className="secondary" onClick={() => onNavigate('Voice')}>Voice activity</button>}
        </div>
      </Panel>}
      {status.providers.android && <Panel title="Android Local Server" className="integration-lane">
        <p>Send SMS through the configured Android Local Server.</p>
        <button type="button" className="secondary" onClick={() => onNavigate('SMS')}>Open SMS</button>
      </Panel>}
    </div>
  </>
}

type PairingCode = { code: string; expires: number; device_id: string }
type AndroidDownloads = { apk: string | null; test_apk: string | null; store: string | null }

function PhonePairing({ api, status, phones, reconnectPhone, onClose, onConnected, onRefresh }: {
  api: Api; status: Status; phones: PhoneInfo[]; reconnectPhone?: PhoneInfo; onClose: () => void;
  onConnected: (id: string) => void; onRefresh: () => Promise<void>
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [name, setName] = useState('')
  const [channels, setChannels] = useState<DeviceChannels>({
    sms: status.services.sms, voice: false, whatsapp: false,
  })
  const [pairing, setPairing] = useState<PairingCode>()
  const [now, setNow] = useState(Date.now)
  const loopback = ['localhost', '127.0.0.1', '[::1]'].includes(window.location.hostname)
  const [server, setServer] = useState(loopback ? '' : window.location.origin)
  const lanSetup = window.location.protocol === 'http:'

  const [copied, setCopied] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [downloads, setDownloads] = useState<AndroidDownloads>()
  const connected = pairing && phones.find(device => reconnectPhone
    ? device.id === reconnectPhone.id && device.last_reconnect_id === pairing.device_id
    : device.id === pairing.device_id)
  const canCreateCode = Boolean(reconnectPhone) || Object.values(channels).some(Boolean)
  const seconds = pairing ? Math.max(0, Math.ceil(pairing.expires - now / 1000)) : 0
  const countdown = `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`

  useEffect(() => {
    let open = true
    void api<AndroidDownloads>('/v1/android/downloads').then(result => {
      if (open) setDownloads(result)
    }).catch(() => {})
    return () => { open = false }
  }, [api])

  useEffect(() => {
    const element = dialog.current
    element?.showModal()
    return () => element?.close()
  }, [])
  useEffect(() => {
    if (!pairing || connected) return
    const tick = window.setInterval(() => { if (!document.hidden) setNow(Date.now()) }, 1000)
    const onVisible = () => { if (!document.hidden) setNow(Date.now()) }
    document.addEventListener('visibilitychange', onVisible)
    return () => { window.clearInterval(tick); document.removeEventListener('visibilitychange', onVisible) }
  }, [pairing, connected?.id])

  async function makeCode(event: FormEvent) {
    event.preventDefault()
    setBusy(true); setError(''); setCopied('')
    try {
      const next = reconnectPhone
        ? await api<PairingCode>(`/v1/handset/${reconnectPhone.id}/reconnect-code`, 'POST')
        : await api<PairingCode>('/v1/handset/pairing-code', 'POST', { ...channels, phone_label: name.trim() })
      setNow(Date.now())
      setPairing(next)
      void onRefresh()
    } catch (err) { setError(message(err)) }
    finally { setBusy(false) }
  }

  async function close() {
    if (busy) return
    if (pairing && !connected && seconds > 0) {
      setBusy(true); setError('')
      try {
        await api(`/v1/handset/pairing-code/${pairing.device_id}`, 'DELETE')
        void onRefresh()
      } catch (err) {
        setError(message(err)); setBusy(false)
        return
      }
    }
    onClose()
  }

  async function copy(value: string, field: string) {
    try { await navigator.clipboard.writeText(value); setCopied(field) }
    catch { setError('Clipboard is unavailable. Select and copy the value manually.') }
  }

  return <dialog ref={dialog} className="pair-dialog" aria-labelledby="pair-title" onCancel={event => {
    event.preventDefault(); void close()
  }}>
    <div className="sheet-head">
      <h2 id="pair-title">{connected ? (reconnectPhone ? 'Phone reconnected' : 'Phone paired')
        : reconnectPhone ? `Reconnect ${reconnectPhone.name}` : 'Connect Android phone'}</h2>
      <button type="button" className="secondary icon-only" aria-label="Close pairing" disabled={busy} onClick={() => void close()}>
        <Icon as={icons.close} size={18} />
      </button>
    </div>
    {error && <Notice error>{error}</Notice>}
    {!connected && !pairing && <section className="pair-install" aria-label="Android app setup">
      <div className="pair-install-copy">
        <strong>{lanSetup ? 'Test on the same Wi-Fi' : 'Install HTTPPhone for Android'}</strong>
        <p className="muted">{lanSetup
          ? 'Wi-Fi test APK only. The public APK requires HTTPS.'
          : 'Use the signed APK.'}</p>
      </div>
      {downloads && <div className="row">
        {lanSetup && downloads.test_apk && <a className="button-link" href={downloads.test_apk} download>Download Wi-Fi test APK</a>}
        {!lanSetup && downloads.apk && <a className="button-link" href={downloads.apk} download>Download HTTPS APK</a>}
        {!lanSetup && downloads.store && <a href={downloads.store} target="_blank" rel="noopener noreferrer">PhonePe Appstore</a>}
        {lanSetup && !downloads.test_apk && <p className="muted">Wi-Fi test APK not available. Use an HTTPS gateway or enable local test downloads.</p>}
      </div>}
    </section>}
    {connected ? <div className="pair-confirmation" role="status">
      <div className="row"><strong>{connected.name}</strong><State value={connected.online ? 'online' : 'paired'} /></div>
      <p className="muted">{connected.online
        ? 'The gateway is running and checking for jobs.'
        : 'On Android, allow the requested permissions and tap Start gateway. This screen updates when the phone checks in.'}</p>
      <button type="button" onClick={() => onConnected(connected.id)}>Open phone</button>
    </div> : !pairing || !seconds ? <form className="pair-form" onSubmit={makeCode}>
      {reconnectPhone
        ? <p className="muted">Open <strong>{GATEWAY_APP_NAME}</strong> and enter a fresh code. Name, settings, and logs are kept.</p>
        : <p className="muted">Open <strong>{GATEWAY_APP_NAME}</strong> on the Android phone you want to connect.</p>}
      {pairing && <Notice>The code expired. Create a new code to continue.</Notice>}
      {!reconnectPhone && <>
        <label><span>Phone name <span className="muted">(optional)</span></span>
          <input maxLength={70} value={name} onChange={event => setName(event.target.value)} placeholder="Office SIM" />
        </label>
        <details className="pair-channels">
          <summary>Phone channels <span className="muted">{Object.values(channels).filter(Boolean).length} enabled</span></summary>
          <div className="row">
            <button type="button" className="secondary" disabled={busy || !status.services.sms}
              onClick={() => setChannels({ sms: true, voice: false, whatsapp: false })}>SMS only</button>
            <button type="button" className="secondary" disabled={busy || !status.services.voice}
              onClick={() => setChannels({ sms: false, voice: true, whatsapp: false })}>Calls only</button>
          </div>
          <fieldset className="device-channel-pick" aria-label="Phone channels">
            {(['sms', 'voice', 'whatsapp'] as const).map(channel => <label className="check" key={channel}>
              <input type="checkbox" checked={channels[channel]} disabled={!status.services[channel]}
                onChange={event => setChannels({ ...channels, [channel]: event.target.checked })} />
              {channelName(channel)}{!status.services[channel] && <span className="muted"> (off in Settings)</span>}
            </label>)}
          </fieldset>
        </details>
        {!canCreateCode && <Notice>Enable a channel before creating a code.</Notice>}
      </>}
      <div className="row">
        <button type="submit" disabled={busy || !canCreateCode}>
          {busy ? 'Creating code…' : reconnectPhone ? 'Create reconnect code' : 'Create pairing code'}
        </button>
      </div>
    </form> : <div className="pair-form">
      <p className="muted">In the Android app, enter this server address and code, then tap <strong>Pair phone</strong>.</p>
      <div className="pair-address">
        <label>Server address
          <input type="url" value={server} onChange={event => { setServer(event.target.value); setCopied('') }}
            placeholder="http://192.168.1.10:8000" readOnly={!loopback} spellCheck={false} />
        </label>
        <button type="button" className="secondary" disabled={!server.trim()} onClick={() => void copy(server.trim(), 'server')}>
          {copied === 'server' ? 'Copied' : 'Copy address'}
        </button>
      </div>
      {lanSetup && !loopback && <p className="muted pair-address-help">This HTTP address works only with the Wi-Fi test APK. Keep the phone and Mac on the same Wi-Fi.</p>}
      {loopback && <p className="muted pair-address-help">For a real phone on the same Wi-Fi, use the address from <code>run_local.py --lan</code>.
        {' '}<button type="button" className="text-button" onClick={() => { setServer('http://10.0.2.2:8000'); setCopied('') }}>Use emulator address</button>
      </p>}
      <div className="pair-code-block">
        <div><div className="metric-label">Pairing code</div><div className="pair-digits">{formatPairCode(pairing.code)}</div></div>
        <button type="button" className="secondary" onClick={() => void copy(pairing.code, 'code')}>
          {copied === 'code' ? 'Copied' : 'Copy code'}
        </button>
      </div>
      <ol className="checklist">
        <li className="done"><span className="check-ico">✓</span><div className="step-body"><span className="step-title">Install the app</span><p className="muted small">On the phone that holds the SIM.</p></div></li>
        <li className="current"><span className="check-ico">2</span><div className="step-body"><span className="step-title">Enter the gateway address + this code</span><p className="muted small">Use the LAN address — localhost is not reachable from the phone.</p></div></li>
        <li><span className="check-ico">3</span><div className="step-body"><span className="step-title">Approve permissions, tap Start gateway</span><p className="muted small">Online when it pulls its first job (within 35 seconds).</p></div></li>
      </ol>
      <div className="pair-progress">
        <span role="status"><span className="pair-progress-dot" aria-hidden="true" /> Waiting for phone</span>
        <span>Expires in {countdown}</span>
      </div>
      <div className="row">
        <button type="button" className="secondary" disabled={busy} onClick={() => void close()}>Cancel code</button>
      </div>
    </div>}
  </dialog>
}

type InboundRow = { event: string; sender: string; message: string; received_at: string; phone: string; device: string; created?: number }

function activityTotal(headers: Headers) {
  const value = headers.get('X-Total-Count')
  const count = Number(value)
  return value !== null && Number.isSafeInteger(count) && count >= 0 ? count : undefined
}

function PhoneActivity({ api, status, phone, onOpenSend }: {
  api: Api; status: Status; phone: PhoneInfo; onOpenSend: (prefill: SendPrefill) => void
}) {
  const [mode, setMode] = useState<'outbound' | 'inbound'>('outbound')
  const [showFilters, setShowFilters] = useState(false)
  const [channel, setChannel] = useState<'' | Channel>('')
  const device = phone.id
  const [recipient, setRecipient] = useState('')
  const [statusFilter, setStatusFilter] = useState('')
  const [range, setRange] = useState('7d')
  const [filters, setFilters] = useState({ channel: '', recipient: '', status: '', range: '7d' })
  const [jobs, setJobs] = useState<Job[]>([])
  const [inbound, setInbound] = useState<InboundRow[]>([])
  const [selectedJob, setSelectedJob] = useState<Job | null>(null)
  const [drawerTimeline, setDrawerTimeline] = useState<Timeline | null>(null)
  const [loadingTimeline, setLoadingTimeline] = useState(false)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [offset, setOffset] = useState(0)
  const [total, setTotal] = useState<number>()
  const [pageSize, setPageSize] = useState(20)
  const requestId = useRef(0)

  const refresh = useCallback(async () => {
    const request = ++requestId.current
    setLoading(true)
    setError('')
    const query = new URLSearchParams({ limit: String(pageSize + 1), offset: String(offset) })
    query.set('device', device)
    if (filters.recipient) query.set('recipient', filters.recipient)
    if (mode === 'outbound' && filters.status) query.set('status', filters.status)
    const span = dateRanges.find(item => item.value === filters.range)?.seconds
    if (span) query.set('since', String(Math.floor(Date.now() / 1000) - span))
    try {
      if (mode === 'inbound') {
        let count: number | undefined
        const rows = await api<InboundRow[]>(`/v1/inbox/events?${query}`, 'GET', undefined, undefined, headers => {
          count = activityTotal(headers)
        })
        if (request === requestId.current) {
          setInbound(rows)
          setJobs([])
          setTotal(count)
          if (count !== undefined && offset > 0 && offset >= count) setOffset((activityPageCount(count, pageSize) - 1) * pageSize)
        }
      } else {
        if (filters.channel) query.set('channel', filters.channel)
        let count: number | undefined
        const rows = await api<Job[]>(`/v1/handset/activity?${query}`, 'GET', undefined, undefined, headers => {
          count = activityTotal(headers)
        })
        if (request === requestId.current) {
          setJobs(rows)
          setInbound([])
          setTotal(count)
          if (count !== undefined && offset > 0 && offset >= count) setOffset((activityPageCount(count, pageSize) - 1) * pageSize)
        }
      }
    } catch (err) {
      if (request === requestId.current) {
        setJobs([])
        setInbound([])
        setTotal(undefined)
        setError(message(err))
      }
    } finally { if (request === requestId.current) setLoading(false) }
  }, [api, mode, device, filters, offset, pageSize])

  useEffect(() => {
    void refresh()
    return () => { requestId.current++ }
  }, [refresh])
  const hasFilters = Boolean(filters.recipient || (mode === 'outbound' && (filters.channel || filters.status)) || filters.range !== '7d')
  const filtersEdited = recipient !== filters.recipient || range !== filters.range
    || (mode === 'outbound' && (channel !== filters.channel || statusFilter !== filters.status))
  const rowCount = mode === 'outbound' ? jobs.length : inbound.length
  function changeMode(next: typeof mode) {
    if (next === mode) return
    setOffset(0)
    setMode(next)
  }
  function applyFilters(event: FormEvent) {
    event.preventDefault()
    if (!filtersEdited) return
    setOffset(0)
    setFilters({ channel, recipient, status: statusFilter, range })
    setShowFilters(false)
  }
  function clearFilters() {
    setChannel(''); setRecipient(''); setStatusFilter(''); setRange('7d')
    setOffset(0)
    if (filters.channel || filters.recipient || filters.status || filters.range !== '7d') {
      setFilters({ channel: '', recipient: '', status: '', range: '7d' })
    }
  }

  const openRow = useCallback(async (job: Job) => {
    setSelectedJob(job)
    setDrawerTimeline(null)
    if (job.kind === 'inbound' || job.id.startsWith('inbound-sms-')) {
      setLoadingTimeline(false)
      return
    }
    setLoadingTimeline(true)
    try {
      setDrawerTimeline(await api<Timeline>(`/v1/activity/${job.channel}/${job.id}`))
    } catch { setDrawerTimeline(null) }
    finally { setLoadingTimeline(false) }
  }, [api])
  const closeRow = useCallback(() => { setSelectedJob(null); setDrawerTimeline(null) }, [])

  return <>
    {error && <Notice error>{error}</Notice>}
    <section className="console device-logs-console phone-activity-console" aria-label={`Activity for ${phone.name}`}>
      <div className="console-head phone-activity-head">
        <div>
          <h2>Activity</h2>
          <p className="muted">Showing only {phone.name}.</p>
        </div>
        <button type="button" className="secondary" disabled={loading} onClick={() => void refresh()}>
          <Icon as={icons.refresh} size={16} />Refresh activity</button>
      </div>
      <div className="device-logs-tabs" role="group" aria-label="Activity type">
        <button type="button" aria-pressed={mode === 'outbound'} className={mode === 'outbound' ? 'active' : ''}
          onClick={() => changeMode('outbound')}>Outgoing</button>
        {(status.scope === 'admin' || status.key_device) && <button type="button"
          aria-pressed={mode === 'inbound'} className={mode === 'inbound' ? 'active' : ''}
          onClick={() => changeMode('inbound')}>Received SMS</button>}
      </div>
      <button type="button" className="text-button phone-mobile-filter-toggle" aria-expanded={showFilters}
        aria-controls="phone-activity-filters" onClick={() => setShowFilters(show => !show)}>
        <Icon as={icons.manage} size={16} />{showFilters ? 'Hide filters' : hasFilters ? 'Filters applied' : 'Filters'}
      </button>
      <form id="phone-activity-filters" className="filter-bar device-logs-filters phone-activity-filters"
        data-mobile-open={showFilters} onSubmit={applyFilters}>
        {mode === 'outbound' && <label>Channel
          <select value={channel} onChange={event => setChannel(event.target.value as '' | Channel)}>
            <option value="">All</option>
            {phoneChannels.map(ch => <option key={ch} value={ch}>
              {channelName(ch)}{!status.services[ch] ? ' (paused, history only)' : ''}
            </option>)}
          </select>
        </label>}
        <label>Number<FieldIcon><input type="tel" pattern="[+0-9]*" maxLength={16} placeholder="+ country code"
          value={recipient} onChange={event => setRecipient(event.target.value)} /></FieldIcon></label>
        {mode === 'outbound' && <label>Status
          <select value={statusFilter} onChange={event => setStatusFilter(event.target.value)}>
            <option value="">Any</option>
            <option value="queued">Queued</option>
            <option value="sent">Sent</option>
            <option value="delivered">Delivered</option>
            <option value="completed">Completed</option>
            <option value="failed">Failed</option>
            <option value="cancelled">Cancelled</option>
          </select>
        </label>}
        <label>When
          <select value={range} onChange={event => setRange(event.target.value)}>
            {dateRanges.map(item => <option key={item.value} value={item.value}>{item.label}</option>)}
          </select>
        </label>
        <div className="phone-filter-actions">
          <button type="submit" className="secondary" disabled={!filtersEdited}>Apply filters</button>
          {(hasFilters || filtersEdited) && <button type="button" className="text-button" onClick={clearFilters}>Clear</button>}
        </div>
      </form>
      <div className="console-body">
        {loading && <p className="empty-state loading" role="status">Loading activity…</p>}
        {!loading && !error && (mode === 'outbound' ? jobs.length === 0 : inbound.length === 0) &&
          <EmptyState icon={mode === 'outbound' ? icons.activity : icons.inbox}
            title={hasFilters ? 'No matching activity' : mode === 'outbound' ? 'No outgoing activity in the last 7 days' : 'No received SMS in the last 7 days'}>
            {hasFilters ? 'Clear or change your filters to see more results.' : ''}
          </EmptyState>}
        {!loading && mode === 'outbound' && jobs.length > 0 && <div className="scroll"><table className="data-grid device-logs-table" role="table">
          <thead role="rowgroup"><tr role="row">
            <th scope="col" role="columnheader">When</th><th scope="col" role="columnheader">Channel</th><th scope="col" role="columnheader">To</th>
            <th scope="col" role="columnheader">Status</th><th scope="col" role="columnheader">Preview</th>
          </tr></thead>
          <tbody role="rowgroup">{jobs.slice(0, pageSize).map(job => <tr role="row" key={job.id} style={{ cursor: 'pointer' }}
            onClick={() => void openRow(job)}>
            <td role="cell" data-label="When">{date(job.created)}</td>
            <td role="cell" data-label="Channel">{channelName(job.channel)}</td>
            <td role="cell" data-label="To"><code>{job.recipient}</code></td>
            <td role="cell" data-label="Status"><div><StatusPill value={job.status} />
              {job.phone_claimed === false && job.status === 'queued' && <span className="activity-source">Waiting for phone</span>}</div></td>
            <td role="cell" data-label="Preview" className="message-cell"><span>{job.text?.slice(0, 80) || '—'}</span></td>
          </tr>)}</tbody>
        </table></div>}
        {!loading && mode === 'inbound' && inbound.length > 0 && <div className="scroll"><table className="data-grid device-logs-table" role="table">
          <thead role="rowgroup"><tr role="row"><th scope="col" role="columnheader">When</th><th scope="col" role="columnheader">From</th><th scope="col" role="columnheader">Message</th></tr></thead>
          <tbody role="rowgroup">{inbound.slice(0, pageSize).map(row => <tr role="row" key={`${row.device}:${row.event}`} style={{ cursor: 'pointer' }}
            onClick={() => void openRow({
              id: `inbound-sms-${row.event}`, kind: 'inbound', channel: 'sms', provider: 'handset',
              recipient: row.sender, status: 'received', created: row.created ?? 0,
              connection_retries: 0, phone: row.device, text: row.message,
            })}>
            <td role="cell" data-label="When">{row.created ? date(row.created) : row.received_at || '—'}</td>
            <td role="cell" data-label="From"><code>{row.sender}</code></td>
            <td role="cell" data-label="Message" className="message-cell"><span>{row.message}</span></td>
          </tr>)}</tbody>
        </table></div>}
      </div>
      {!error && <ActivityPager label="Phone activity pages" offset={offset} pageSize={pageSize}
        count={Math.min(rowCount, pageSize)} total={total} hasMore={rowCount > pageSize} loading={loading}
        onOffset={setOffset} onPageSize={size => { setOffset(0); setPageSize(size) }} />}
    </section>
    <JobDrawer job={selectedJob} timeline={drawerTimeline} loadingTimeline={loadingTimeline}
      webhookEnabled={status.webhook_enabled} onClose={closeRow}
      onSendAgain={prefill => { closeRow(); onOpenSend(prefill) }} />
  </>
}

function DeviceChannelsEditor({ deviceId, channels, workspace, api, onSaved }: {
  deviceId: string; channels: DeviceChannels; workspace: DeviceChannels; api: Api; onSaved: (next: DeviceChannels) => void
}) {
  const [draft, setDraft] = useState(channels)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const synced = useRef(channels)
  const sms = channels.sms, voice = channels.voice, whatsapp = channels.whatsapp
  useEffect(() => {
    const next = { sms, voice, whatsapp }
    const previous = synced.current
    synced.current = next
    setDraft(current => ({
      sms: current.sms === previous.sms ? next.sms : current.sms,
      voice: current.voice === previous.voice ? next.voice : current.voice,
      whatsapp: current.whatsapp === previous.whatsapp ? next.whatsapp : current.whatsapp,
    }))
  }, [sms, voice, whatsapp])
  const valid = draft.sms || draft.voice || draft.whatsapp
  async function save() {
    if (!valid) return
    setBusy(true)
    setError('')
    try {
      const next = await api<PhoneDetail>(`/v1/handset/${deviceId}/channels`, 'PUT', draft)
      setDraft(next.channels)
      onSaved(next.channels)
    } catch (err) { setError(message(err)) }
    finally { setBusy(false) }
  }
  const unchanged = phoneChannels.every(ch => channels[ch] === draft[ch])
  const saveDisabled = busy || !valid || unchanged
  const saveNote = busy ? 'Saving channels…'
    : !valid ? 'At least one channel must stay on.'
    : unchanged ? 'No changes to save.' : ''
  return <>
    {error && <Notice error>{error}</Notice>}
    <fieldset className="device-channel-pick">
      <legend className="metric-label">This phone may handle</legend>
      {(['sms', 'voice', 'whatsapp'] as const).map(ch => <label key={ch} className="check">
        <input type="checkbox" checked={draft[ch]} disabled={!workspace[ch] || busy}
          onChange={event => setDraft({ ...draft, [ch]: event.target.checked })} />
        {channelName(ch)}{!workspace[ch] && <span className="muted"> (workspace off)</span>}
      </label>)}
    </fieldset>
    <p className="muted">This phone only. The app updates on its next sync. At least one channel must stay on.</p>
    <div className="row">
      <button type="button" className="secondary" disabled={saveDisabled} onClick={() => void save()}>Save channels</button>
      {saveNote && <span className="muted small">{saveNote}</span>}
    </div>
  </>
}

function DeviceWebhookPanel({ device, detail, api, onSaved }: {
  device: PhoneInfo; detail: PhoneDetail; api: Api; onSaved: () => void
}) {
  const [url, setUrl] = useState(detail.webhook.url)
  const [secret, setSecret] = useState('')
  const [enabled, setEnabled] = useState(detail.webhook.enabled || !detail.webhook.configured)
  const [result, setResult] = useState({ text: '', error: false })
  const [busy, setBusy] = useState(false)
  useEffect(() => {
    setUrl(detail.webhook.url)
    setEnabled(detail.webhook.enabled || !detail.webhook.configured)
    setSecret('')
  }, [detail])
  return <>
    {result.text && <Notice error={result.error}>{result.text}</Notice>}
    <p className="muted">
      <strong>Your application</strong> — HTTPPhone POSTs signed events here when this phone sends, delivers, fails,
      or receives SMS. Not {GATEWAY_APP_NAME} (that app only carries the SIM).
    </p>
    <p className="muted">Leave blank to use the workspace default webhook for <strong>{device.name}</strong>.</p>
    <form className="device-webhook-form" onSubmit={event => {
      event.preventDefault()
      if (!url.trim()) {
        setBusy(true)
        void api(`/v1/handset/${device.id}/webhook`, 'DELETE').then(() => onSaved())
          .then(() => setResult({ text: 'Using workspace default webhook.', error: false }))
          .catch(err => setResult({ text: message(err), error: true }))
          .finally(() => setBusy(false))
        return
      }
      if (secret.trim().length < 32 && !detail.webhook.configured) {
        setResult({ text: 'New webhook needs a signing secret (32+ characters).', error: true })
        return
      }
      const body: { url: string; secret?: string; enabled: boolean } = { url: url.trim(), enabled }
      if (secret.trim()) body.secret = secret.trim()
      setBusy(true)
      void api(`/v1/handset/${device.id}/webhook`, 'PUT', body).then(() => {
        setSecret('')
        onSaved()
        setResult({ text: 'Device webhook saved.', error: false })
      }).catch(err => setResult({ text: message(err), error: true }))
        .finally(() => setBusy(false))
    }}>
      <label>HTTPS URL<input type="url" value={url} placeholder="https://myapp.com/hooks/this-sim"
        onChange={event => setUrl(event.target.value)} /></label>
      <label>Signing secret<input type="password" minLength={32} maxLength={256} value={secret}
        placeholder={detail.webhook.configured ? 'Leave blank to keep current' : 'At least 32 characters'}
        onChange={event => setSecret(event.target.value)} autoComplete="new-password" /></label>
      <label className="check"><input type="checkbox" checked={enabled} onChange={event => setEnabled(event.target.checked)} />
        Deliver events</label>
      <div className="row">
        <button type="submit" disabled={busy}>{detail.webhook.configured ? 'Update' : 'Save'} webhook</button>
        {detail.webhook.configured && <button type="button" className="secondary" disabled={busy} onClick={async () => {
          setBusy(true)
          try {
            await api(`/v1/handset/${device.id}/webhook`, 'DELETE')
            onSaved()
          } catch (err) { setResult({ text: message(err), error: true }) }
          finally { setBusy(false) }
        }}>Use workspace default</button>}
      </div>
    </form>
  </>
}

function PhoneDeviceDetail({ device, status, api, phones, onRemoved, onChannelsSaved }: {
  device: PhoneInfo; status: Status; api: Api; phones: PhoneInfo[]
  onRemoved: () => void
  onChannelsSaved: (channels: DeviceChannels) => void
}) {
  const [detail, setDetail] = useState<PhoneDetail>()
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [confirmRemove, setConfirmRemove] = useState(false)
  const isAdmin = status.scope === 'admin'
  const workspaceChannels: DeviceChannels = {
    sms: status.services.sms, voice: status.services.voice, whatsapp: status.services.whatsapp,
  }
  const loadDetail = useCallback(() => {
    void api<PhoneDetail>(`/v1/handset/${device.id}`).then(setDetail).catch(err => setError(message(err)))
  }, [api, device.id])
  useEffect(() => { loadDetail() }, [loadDetail])
  async function remove() {
    setBusy(true)
    try {
      await api(`/v1/handset/${device.id}`, 'DELETE')
      onRemoved()
    } catch (err) { setError(message(err)) }
    finally { setBusy(false) }
  }
  return <>
    {error && <Notice error>{error}</Notice>}
    {!device.online && <Notice info>Open HTTPPhone on Android and tap <strong>Start gateway</strong>.
      {isAdmin && <> If you reinstalled it, reconnect to keep using this phone entry.</>}
    </Notice>}
    <div className="phone-detail-grid">
      <section className="panel">
        <h2>Sending channels</h2>
        {isAdmin && detail ? <DeviceChannelsEditor deviceId={device.id} channels={device.channels}
          workspace={workspaceChannels} api={api} onSaved={channels => {
            setDetail(current => current ? { ...current, channels } : current)
            onChannelsSaved(channels)
          }} />
          : <PhoneChannelTags phone={device} workspace={workspaceChannels} />}
      </section>

    </div>
    <details className="panel phone-tools">
      <summary>Developer settings</summary>
      <p className="device-id-row"><span>Device ID</span><code>{device.id}</code>
        <button type="button" className="text-button" onClick={async () => {
          try { await navigator.clipboard.writeText(device.id) } catch { setError('Copy failed. Select the ID and copy it manually.') }
        }}>Copy ID</button></p>
      {detail && isAdmin && <details className="phone-tool-item">
        <summary>Phone webhook</summary>
        <DeviceWebhookPanel device={device} detail={detail} api={api} onSaved={loadDetail} />
      </details>}
      {isAdmin && <details className="phone-tool-item">
        <summary>Phone API keys</summary>
        <Keys api={api} phones={phones} focusDevice={device.id} />
      </details>}
    </details>
    {isAdmin && <section className="panel phone-danger-zone" aria-label="Danger zone">
      <h2>Remove this phone</h2>
      <p className="muted small">Unpairs {device.name} from this workspace. Its job history stays in Activity.</p>
      <button type="button" className="danger" disabled={busy} onClick={() => setConfirmRemove(true)}>Remove this phone</button>
    </section>}
    <ConfirmDialog open={confirmRemove} title={`Remove ${device.name}?`}
      consequences={['Work pinned to this phone is cancelled.', 'Its device-specific API keys are revoked.', 'The phone is unpaired — the app returns to the pairing screen on its next poll.', 'Its job history stays in Activity.']}
      confirmLabel="Remove phone" cancelLabel="Keep phone" busy={busy}
      onConfirm={() => { setConfirmRemove(false); void remove() }} onCancel={() => setConfirmRemove(false)} />
  </>
}

function PhoneGateway({ status, api, onPhones, onSend, onOpenSend, initialPhone, initialAdd }: {
  status: Status; api: Api; onPhones: (phones: PhoneInfo[]) => void
  onSend: (channel: Channel, id: string) => void
  onOpenSend: (prefill: SendPrefill) => void
  initialPhone?: string; initialAdd: boolean
}) {
  const [roster, setRoster] = useState<{ phones: PhoneInfo[]; max_phones: number }>()
  const [error, setError] = useState('')
  const [selectedId, setSelectedId] = useState(initialPhone)
  const [phoneTab, setPhoneTab] = useState<'activity' | 'configure' | null>(null)
  const [pairTarget, setPairTarget] = useState<'new' | PhoneInfo | undefined>(initialAdd ? 'new' : undefined)
  const full = !!roster && roster.phones.length >= roster.max_phones
  const isAdmin = status.scope === 'admin'
  const pairOpen = Boolean(isAdmin && roster && pairTarget && (pairTarget !== 'new' || !full))
  const [confirmRemove, setConfirmRemove] = useState<PhoneInfo | null>(null)
  const [removing, setRemoving] = useState(false)
  async function removePhone(device: PhoneInfo) {
    setRemoving(true)
    try {
      await api(`/v1/handset/${device.id}`, 'DELETE')
      setConfirmRemove(null)
      setSelectedId(current => current === device.id ? undefined : current)
      setPhoneTab(null)
      await refresh()
    } catch (err) { setError(message(err)) }
    finally { setRemoving(false) }
  }
  const request = useRef(0)
  const refresh = useCallback(async () => {
    const version = ++request.current
    try {
      const result = await api<NonNullable<typeof roster>>('/v1/handset')
      if (request.current !== version) return
      setRoster(result)
      onPhones(result.phones)
      setError('')
    } catch (err) {
      if (request.current === version) setError(message(err))
    }
  }, [api, onPhones])
  useEffect(() => {
    void refresh()
    return () => { request.current++ }
  }, [refresh])
  useEffect(() => {
    let fetching = false
    const refreshVisible = async () => {
      if (document.hidden || fetching) return
      fetching = true
      try { await refresh() }
      finally { fetching = false }
    }
    const timer = window.setInterval(refreshVisible, pairOpen ? 2000 : 6000)
    document.addEventListener('visibilitychange', refreshVisible)
    return () => {
      window.clearInterval(timer)
      document.removeEventListener('visibilitychange', refreshVisible)
    }
  }, [pairOpen, refresh])

  const phones = roster?.phones ?? []
  const selected = phones.find(device => device.id === selectedId && (!status.key_device || device.id === status.key_device))
  const online = phones.filter(device => device.online).length
  return <div className="phones-page device-workspace">
    {error && <Notice error>{error} <button type="button" className="text-button" onClick={() => void refresh()}>Retry</button></Notice>}
    {!roster && !error && <p className="muted" role="status">Loading phones…</p>}
    {roster && !selected && <header className="panel device-toolbar"><div><strong>My phones ({phones.length})</strong><p className="muted">{online} online · {phones.length - online} offline</p></div>
      {isAdmin && <button disabled={full} onClick={() => setPairTarget('new')}><Icon as={icons.add} size={16}/>{full ? 'Phone limit reached' : 'Add phone'}</button>}</header>}
    {roster && !phones.length && <section className="panel"><EmptyState icon={Smartphone} title="Connect your first phone">{isAdmin ? 'Choose Add phone to pair your Android gateway.' : 'Ask a workspace administrator to pair a phone.'}</EmptyState></section>}
    {!selected && phones.length > 0 && <aside className="panel device-picker" aria-label="My phones">{phones.map(device =>
      <button key={device.id} className="secondary" onClick={() => { setPhoneTab(null); setSelectedId(device.id) }}>
        <Icon as={Smartphone} size={19}/><span>{device.name}</span><State value={device.online ? 'online' : 'offline'}/></button>)}</aside>}
    {selected && <section className="selected-phone device-content" aria-label={selected.name}>
      <button className="text-button" onClick={() => setSelectedId(undefined)}>← All phones</button>
      <header className="panel device-header"><div><h2>{selected.name} <State value={selected.online ? 'online' : 'offline'}/></h2>
        <p className="muted">Android · {selected.last_seen ? 'Last seen ' + date(selected.last_seen) : 'Waiting for first check-in'}</p>
        <PhoneChannelTags phone={selected} workspace={status.services}/></div>
        {isAdmin && <button className="secondary" onClick={() => setPairTarget(selected)}>Reconnect</button>}</header>
      <section className="panel device-actions"><div><strong>Quick actions</strong>{!selected.online && <p className="muted">Start the gateway on this phone to send.</p>}</div>
        {(['sms','voice','whatsapp'] as const).map(ch => <button key={ch} className="secondary" disabled={!selected.online || !selected.channels[ch] || !status.services[ch] || !['admin','dispatch'].includes(status.scope)} onClick={() => onSend(ch, selected.id)}>
          {ch === 'sms' ? 'Send SMS' : ch === 'voice' ? 'Place call' : 'Send WhatsApp'}</button>)}</section>
      <div className="row device-options">

        {isAdmin && <button className="secondary" aria-haspopup="dialog" onClick={() => setPhoneTab('configure')}><Icon as={icons.manage} size={16}/>Phone settings</button>}
      </div>
      {phoneTab === 'configure' && isAdmin && <PortalDialog title={selected.name + ' · Settings'} onClose={() => setPhoneTab(null)}>
      <section id="selected-phone-settings" className="selected-phone" aria-label="Phone settings">
          <PhoneDeviceDetail key={selected.id} device={selected} status={status} api={api} phones={phones}
            onRemoved={() => {
              const next = { ...roster!, phones: phones.filter(phone => phone.id !== selected.id) }
              setRoster(next)
              onPhones(next.phones)
              setSelectedId(undefined)
              setPhoneTab(null)
              setPairTarget(undefined)
              void refresh()
            }}
            onChannelsSaved={channels => {
              const next = { ...roster!, phones: phones.map(phone => phone.id === selected.id ? { ...phone, channels } : phone) }
              setRoster(next)
              onPhones(next.phones)
              void refresh()
            }} />
      </section>
      </PortalDialog>}
      <PhoneActivity key={selected.id} api={api} status={status} phone={selected} onOpenSend={onOpenSend} />
    </section>}
    {pairOpen && pairTarget && <PhonePairing api={api} status={status} phones={phones}
      reconnectPhone={pairTarget === 'new' ? undefined : pairTarget} onClose={() => setPairTarget(undefined)}
      onConnected={id => { setSelectedId(id); setPhoneTab(null); setPairTarget(undefined) }} onRefresh={refresh} />}
    {status.providers.android && isAdmin && <details className="panel">
      <summary>Local Server health</summary>
      <AndroidHealth api={api} />
    </details>}
    <ConfirmDialog open={confirmRemove !== null} title={`Remove ${confirmRemove?.name ?? 'phone'}?`}
      consequences={['Queued jobs for this phone stop immediately.', 'The phone is unpaired — the app returns to the pairing screen on its next poll.', 'Its job history stays in Activity.', 'You can pair it again any time with a fresh code.']}
      confirmLabel="Remove phone" cancelLabel="Keep phone" busy={removing}
      onConfirm={() => confirmRemove && void removePhone(confirmRemove)} onCancel={() => setConfirmRemove(null)} />
  </div>
}

function AndroidHealth({ api }: { api: Api }) {
  const [busy, setBusy] = useState(false)
  const [result, setResult] = useState<{ text: string; error: boolean }>()
  async function check() {
    setBusy(true)
    setResult(undefined)
    try {
      const response = await api<{ status: 'pass' | 'warn' | 'fail' }>('/v1/integrations/android/health')
      const findings = { pass: 'Android gateway reported ready.', warn: 'Android gateway reported a warning. Check the phone.',
        fail: 'Android gateway reported a failure. Check the phone.' }
      setResult({ text: findings[response.status], error: response.status !== 'pass' })
    } catch (err) {
      setResult({ text: message(err), error: true })
    } finally {
      setBusy(false)
    }
  }
  return <div className="integration-check">
    <button type="button" className="secondary" disabled={busy} onClick={() => void check()}>{busy ? 'Checking…' : 'Check device health'}</button>
    {result && <Notice error={result.error}>{result.text}</Notice>}
  </div>
}

/** Self-hosted setup guide on Home: the same universal APK for everyone, pointed at your own portal. */
function SelfHostedGuide({ phones, phonesOnline, canPair, onPair, onSend, voiceReady }: {
  phones: PhoneInfo[]; phonesOnline: number; canPair: boolean; onPair: () => void; onSend: () => void; voiceReady: boolean
}) {
  const paired = phones.length > 0
  const portalUrl = location.origin
  const steps = [
    { title: 'Self-host the portal & voice bridge', done: true,
      body: <>Running now at <code>{portalUrl}</code>. Host it on this machine with <code>./httpphone up</code> or with Docker on your own VPS.</> },
    { title: 'Download the universal 9.3 MB APK', done: paired,
      body: <>The same <code>HTTPPhone.apk</code> works for everyone — no custom rebuild per server. Open this portal URL on the phone to download it.</> },
    { title: 'Enter your VPS URL in the app & use all features', done: phonesOnline > 0,
      body: <>Open the universal app and enter your VPS/portal URL <code>{portalUrl}</code> plus the 8-digit pairing code. Then use SMS, built-in 2-way SIP voice calls and WhatsApp from this portal or your HTTP API.</> },
  ]
  return <details className="selfhost-guide" open>
    <summary>
      <span className="selfhost-guide-title">How your self-hosted HTTPPhone works</span>
      <span className="selfhost-guide-sub">Self-host on your VPS or machine · one universal APK · point the app at your URL</span>
      <span className="selfhost-guide-state">{phonesOnline ? 'Phone online' : paired ? 'Phone paired · offline' : 'No phone paired yet'}</span>
    </summary>
    <ol className="selfhost-steps">
      {steps.map((step, index) => <li key={step.title} className={step.done ? 'is-done' : ''}>
        <span className="selfhost-step-num" aria-hidden="true">{step.done ? '✓' : index + 1}</span>
        <div><h3>{step.title}</h3><p>{step.body}</p></div>
      </li>)}
    </ol>
    <div className="selfhost-actions">
      <a className="button-link selfhost-download" href="/downloads/HTTPPhone.apk" download>Download HTTPPhone.apk (9.3 MB)</a>
      {canPair && <button type="button" className="secondary" onClick={onPair}>{paired ? 'Pair another phone' : 'Get pairing code'}</button>}
      {phonesOnline > 0 && <button type="button" className="secondary" onClick={onSend}>Send a test message</button>}
      <span className="selfhost-voice">{voiceReady ? 'Voice Engine ready for 2-way SIP calls' : 'Voice Engine not available — SMS and handset calls still work'}</span>
    </div>
  </details>
}

function HomeOverview({
  api, status, phones, phonesOnline, canSend, homeChannel, onAddPhone, onApiKeys, onSend, onActivity, onOpenVoice,
}: {
  api: Api
  status: Status
  phones: PhoneInfo[]
  phonesOnline: number
  canSend: boolean
  homeChannel?: Channel
  onAddPhone: () => void
  onApiKeys: () => void
  onSend: () => void
  onActivity: () => void
  onOpenVoice: () => void
}) {
  const [sentToday, setSentToday] = useState(0)
  useEffect(() => {
    let open = true
    void api<Metrics>('/v1/metrics').then(result => {
      if (!open) return
      const total = result.activity.reduce((sum, row) => sum + (status.services[row.channel] ? row.count : 0), 0)
      setSentToday(total)
    }).catch(() => {})
    return () => { open = false }
  }, [api, status.services])

  const routeCount = useMemo(() => {
    let count = 1 // handset (paired phone SIM / WhatsApp)
    if (!status.key_device && status.providers.web) count++
    if (!status.key_device && status.capabilities.dev_sim_voice) count++
    if (!status.key_device && status.providers.bluetooth) count++
    if (status.providers.android) count++
    if (!status.key_device && status.providers.meta) count++
    if (!status.key_device && status.providers.openwa) count++
    return count
  }, [status.key_device, status.providers])

  return <>
    <section className="home-hero" aria-label="Workspace overview">
      <div className="home-hero-copy">
        <h2>
          Connect your phone,<br />
          send SMS, make calls and<br />
          send WhatsApp — <span className="home-hero-accent">via API.</span>
        </h2>
        <div className="home-hero-actions">
          {status.scope === 'admin' ? (
            <>
              <button type="button" className="home-cta-primary" onClick={onAddPhone}>
                <Icon as={icons.add} size={17} />Add Phone
              </button>
              <button type="button" className="home-cta-secondary" onClick={onApiKeys}>
                <Icon as={icons.key} size={17} />Get API Key
              </button>
            </>
          ) : (
            <>
              {canSend && homeChannel && (
                <button type="button" className="home-cta-primary" onClick={onSend}>
                  <Icon as={icons.send} size={17} />Send Message
                </button>
              )}
              <button type="button" className="home-cta-secondary" onClick={onActivity}>
                <Icon as={icons.activity} size={17} />View Activity
              </button>
            </>
          )}
        </div>
      </div>
      <div className="home-hero-art" aria-hidden="true">
        <svg className="hero-waves" viewBox="0 0 420 220" preserveAspectRatio="none">
          <path d="M0 165 C90 135, 190 190, 290 140 C350 110, 390 125, 420 110 L420 220 L0 220 Z" fill="rgba(11, 100, 244, 0.08)" />
          <path d="M40 195 C140 155, 240 205, 345 162 C380 148, 405 152, 420 145 L420 220 L40 220 Z" fill="rgba(11, 100, 244, 0.06)" />
          <ellipse cx="225" cy="112" rx="135" ry="62" fill="none" stroke="rgba(11, 100, 244, 0.16)" strokeWidth="1.2" transform="rotate(-14 225 112)" />
          <circle cx="298" cy="40" r="4.5" fill="#1d6ef5" />
          <circle cx="114" cy="176" r="3" fill="#6aa5ff" />
        </svg>
        <div className="hero-phone">
          <div className="hero-phone-screen">
            <span className="hero-phone-mark"><Icon as={icons.phone} size={20} /></span>
            <strong>HTTPPhone</strong>
          </div>
        </div>
        <div className="hero-badge hero-badge-sms">
          <span className="hero-badge-ico is-sms"><Icon as={icons.chat} size={14} /></span>
          <span>SMS</span>
        </div>
        <div className="hero-badge hero-badge-voice">
          <span className="hero-badge-ico is-voice"><Icon as={icons.phone} size={14} /></span>
          <span>Voice</span>
        </div>
        <div className="hero-badge hero-badge-whatsapp">
          <span className="hero-badge-ico is-wa"><Icon as={icons.whatsapp} size={14} /></span>
          <span>WhatsApp</span>
        </div>
      </div>
    </section>
    <SelfHostedGuide phones={phones} phonesOnline={phonesOnline} canPair={status.scope === 'admin'}
      onPair={onAddPhone} onSend={onSend} voiceReady={Boolean(status.capabilities.dev_sim_voice)} />
    <div className="home-stats">
      <div className="home-stat-card">
        <span className="home-stat-ico is-blue"><Icon as={Smartphone} size={18} /></span>
        <div className="home-stat-num">{phonesOnline}<span className="home-stat-muted"> / {phones.length}</span></div>
        <div className="home-stat-label">Phones Online</div>
      </div>
      <div className="home-stat-card">
        <span className="home-stat-ico is-green"><Icon as={icons.send} size={18} /></span>
        <div className="home-stat-num">{sentToday}</div>
        <div className="home-stat-label">Sent Today</div>
      </div>
      <div className="home-stat-card">
        <span className="home-stat-ico is-purple"><Icon as={icons.layers} size={18} /></span>
        <div className="home-stat-num">{routeCount}</div>
        <div className="home-stat-label">Routes</div>
      </div>
      <div className="home-stat-card">
        <span className="home-stat-ico is-amber"><Icon as={icons.gauge} size={18} /></span>
        <div className="home-stat-num">{status.limit_per_minute}<span className="home-stat-muted"> /min</span></div>
        <div className="home-stat-label">Workspace Send Limit</div>
      </div>
    </div>
    {status.scope === 'admin' && status.capabilities.dev_sim_voice ? (
      <TestLabPanel api={api} status={status} onOpenVoice={onOpenVoice} />
    ) : null}
  </>
}

function TestLabPanel({ api, status, onOpenVoice }: { api: Api; status: Status; onOpenVoice: () => void }) {
  const [report, setReport] = useState<LabReport | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  useEffect(() => {
    let open = true
    void api<LabReport>('/v1/lab/summary').then(data => {
      if (open) setReport(data)
    }).catch(() => {})
    return () => { open = false }
  }, [api])
  const runChecks = () => {
    setBusy(true)
    setError('')
    void api<LabReport>('/v1/lab/run', 'POST', {})
      .then(data => setReport(data))
      .catch(err => setError(err instanceof Error ? err.message : 'Checks failed'))
      .finally(() => setBusy(false))
  }
  const url = report?.website_url || report?.portal_url || ''
  return (
    <section className="panel test-lab" aria-label="Test lab">
      <div className="test-lab-head">
        <h2>Test lab</h2>
        <p className="page-lead">Portal control only — checks gateway and app bridge. All call audio stays on the HTTPPhone app.</p>
      </div>
      {url ? (
        <div className="test-lab-url">
          <span className="metric-label">Website</span>
          <a href={url} target="_blank" rel="noreferrer">{url}</a>
        </div>
      ) : null}
      <div className="test-lab-actions">
        <button type="button" className="primary" disabled={busy} onClick={runChecks}>
          {busy ? 'Running checks…' : 'Run all checks'}
        </button>
        {status.capabilities.dev_sim_voice ? (
          <button type="button" className="secondary" onClick={onOpenVoice}>Open voice testing</button>
        ) : null}
      </div>
      {error ? <p className="error" role="alert">{error}</p> : null}
      {report?.checks?.length ? (
        <ul className="test-lab-checks">
          {report.checks.map(row => (
            <li key={row.id} className={row.ok ? 'is-ok' : 'is-fail'}>
              <span className="test-lab-mark" aria-hidden="true">{row.ok ? '✓' : '!'}</span>
              <div>
                <strong>{row.label}</strong>
                <p className="muted">{row.detail}</p>
              </div>
            </li>
          ))}
        </ul>
      ) : null}
      {report?.passed === false ? (
        <p className="muted test-lab-teardown">When you finish on the server: <code>{report.teardown_hint}</code></p>
      ) : null}
    </section>
  )
}

type SendMode = 'live' | 'test'
type RouteProvider = 'meta' | 'openwa' | 'handset' | 'android' | 'web' | 'bluetooth' | 'sim_sip'
type PhoneInfo = {
  id: string; name: string; online: boolean; paired_at: number; last_seen: number; channels: DeviceChannels
  last_reconnect_id?: string
  whatsapp_ready?: boolean
  whatsapp_detail?: string
}

function handsetWhatsAppQueuedHint(phones: PhoneInfo[], deviceId?: string): string {
  const candidates = phones.filter(phone => phone.online && phone.channels.whatsapp)
  const device = (deviceId ? candidates.find(phone => phone.id === deviceId) : candidates[0]) ?? candidates[0]
  if (!device) return 'No online phone has WhatsApp enabled. Open HTTPPhone on the sending phone and tap Start gateway.'
  if (device.whatsapp_detail) return device.whatsapp_detail
  if (device.whatsapp_ready === false) return 'The phone is not ready for WhatsApp automation yet. Check HTTPPhone on the device.'
  return 'Waiting for the phone to claim the job. It sends like SMS once accessibility is on and the screen is unlocked.'
}

function PhoneChannelTags({ phone, workspace }: { phone: PhoneInfo; workspace: DeviceChannels }) {
  const available = phoneChannels.filter(channel => workspace[channel] && phone.channels[channel])
  return available.length ? <span className="phone-channel-tags" aria-label="Enabled sending channels">
    {available.map(channel => <span key={channel}>{channelName(channel)}</span>)}
  </span> : <span className="muted">No sending channels enabled</span>
}

/* Activity (Space Build v5): filters for channel / status / route /
   search, StatusPill on every row, and a JobDrawer with the event
   timeline, webhook delivery, and unknown-retry guidance.
   Filters apply to the page loaded from /api/v1/activity (20 rows);
   the per-channel pages keep the full server-side filtered history. */
// /api/v1/activity can also return OTP jobs, whose channel is 'otp' —
// channelName() would mislabel those as WhatsApp.
const activityChannelName = (value: string) => value === 'otp' ? 'OTP' : channelName(value as Channel)

function UnifiedActivity({ api, status, phones, onOpenSend }: {
  api: Api; status: Status; phones: PhoneInfo[]; onOpenSend: (prefill: SendPrefill) => void
}) {
  const [offset, setOffset] = useState(0)
  const [page, setPage] = useState<{items: Job[]; total: number}>()
  const [selected, setSelected] = useState<Job>()
  const [drawerTimeline, setDrawerTimeline] = useState<Timeline | null>(null)
  const [loadingTimeline, setLoadingTimeline] = useState(false)
  const [error, setError] = useState('')
  const [revision, refresh] = useState(0)
  const [channelFilter, setChannelFilter] = useState('')
  const [statusFilter, setStatusFilter] = useState('')
  const [providerFilter, setProviderFilter] = useState('')
  const [deviceFilter, setDeviceFilter] = useState('')
  const [rangeFilter, setRangeFilter] = useState('')
  const [search, setSearch] = useState('')
  const phoneName = (id?: string) => id ? (phones.find(p => p.id === id)?.name ?? id.slice(0, 8)) : ''

  useEffect(() => {
    let active = true
    setPage(undefined)
    setError('')
    const query = new URLSearchParams({ limit: '20', offset: String(offset) })
    if (channelFilter) query.set('channel', channelFilter)
    if (statusFilter) query.set('status', statusFilter)
    if (providerFilter) query.set('provider', providerFilter)
    if (deviceFilter) query.set('device', deviceFilter)
    const trimmed = search.trim()
    if (trimmed && /^[+0-9]+$/.test(trimmed)) query.set('recipient', trimmed.slice(0, 16))
    const span = dateRanges.find(item => item.value === rangeFilter)?.seconds
    if (span) query.set('since', String(Math.floor(Date.now() / 1000) - span))
    api<{items: Job[]; total: number}>(`/api/v1/activity?${query}`)
      .then(result => { if (active) setPage(result) })
      .catch(e => { if (active) setError(e.message) })
    return () => { active = false }
  }, [offset, api, revision, channelFilter, statusFilter, providerFilter, deviceFilter, rangeFilter, search])

  const openJob = useCallback(async (job: Job) => {
    setSelected(job)
    setDrawerTimeline(null)
    if (job.kind === 'inbound' || job.id.startsWith('inbound-sms-')) {
      setLoadingTimeline(false)
      return
    }
    setLoadingTimeline(true)
    try {
      const timeline = await api<Timeline>(`/v1/activity/${job.channel}/${job.id}`)
      setDrawerTimeline(timeline)
    } catch { setDrawerTimeline(null) }
    finally { setLoadingTimeline(false) }
  }, [api])
  const closeJob = useCallback(() => { setSelected(undefined); setDrawerTimeline(null) }, [])
  const needle = search.trim().toLowerCase()
  const isPhoneSearch = !needle || /^[+0-9]+$/.test(needle)
  const visible = (page?.items ?? []).filter(job =>
    isPhoneSearch || job.recipient.toLowerCase().includes(needle) || job.id.toLowerCase().includes(needle))
  const hasFilters = Boolean(channelFilter || statusFilter || providerFilter || deviceFilter || rangeFilter || needle)
  return <section className="panel">
    <div className="row spaced">
      <h2>All activity</h2>
      <button className="secondary" onClick={() => refresh(n => n + 1)}>Refresh</button>
    </div>
    <p className="muted small">Tap any job or inbound SMS for details.</p>
    <div className="activity-filters">
      <label>Channel
        <select value={channelFilter} onChange={event => { setOffset(0); setChannelFilter(event.target.value) }}>
          <option value="">All channels</option>
          <option value="sms">SMS</option>
          <option value="voice">Voice</option>
          <option value="whatsapp">WhatsApp</option>
        </select>
      </label>
      <label>Status
        <select value={statusFilter} onChange={event => { setOffset(0); setStatusFilter(event.target.value) }}>
          <option value="">Any status</option>
          <option value="delivered">Delivered</option>
          <option value="completed">Completed (call)</option>
          <option value="sent">Sent</option>
          <option value="received">Received (inbound)</option>
          <option value="queued">Queued</option>
          <option value="dispatching">Dispatching</option>
          <option value="failed">Failed</option>
          <option value="unknown">Unknown</option>
          <option value="cancelled">Cancelled</option>
          <option value="expired">Expired</option>
        </select>
      </label>
      <label>Route
        <select value={providerFilter} onChange={event => { setOffset(0); setProviderFilter(event.target.value) }}>
          <option value="">All routes</option>
          <option value="handset">App (SIM)</option>
          <option value="web">Web call</option>
        </select>
      </label>
      {!status.key_device && phones.length > 0 && <label>Phone
        <select value={deviceFilter} onChange={event => { setOffset(0); setDeviceFilter(event.target.value) }}>
          <option value="">All phones</option>
          {phones.map(phone => <option key={phone.id} value={phone.id}>{phone.name}</option>)}
        </select>
      </label>}
      <label>When
        <select value={rangeFilter} onChange={event => { setOffset(0); setRangeFilter(event.target.value) }}>
          {dateRanges.map(item => <option key={item.value} value={item.value}>{item.label}</option>)}
        </select>
      </label>
      <label>Recipient
        <input type="text" value={search} placeholder="+1202555…" onChange={event => { setOffset(0); setSearch(event.target.value) }} />
      </label>
      {hasFilters && <button type="button" className="text-button" onClick={() => {
        setOffset(0); setChannelFilter(''); setStatusFilter(''); setProviderFilter(''); setDeviceFilter(''); setRangeFilter(''); setSearch('')
      }}>Clear filters</button>}
    </div>
    {error && <p role="alert">{error}</p>}
    {page ? <>
      <p className="muted small">{page.total} matching record{page.total === 1 ? '' : 's'}</p>
      <div className="job-list">
        {visible.map(job => <button type="button" className="job-row" key={job.id} onClick={() => void openJob(job)}>
          <span className="chan-ico" aria-hidden="true"><Icon as={pageIcon(channelPages[job.channel] ?? 'Activity')} size={19} /></span>
          <span className="job-main">
            <span className="job-title">{activityChannelName(job.channel)} {job.kind === 'inbound' ? '←' : '→'} {job.recipient}</span><br />
            <span className="job-meta">{routeProviderLabel(job.provider, false)}{job.phone ? ` · ${phoneName(job.phone)}` : ''} · {date(job.created)} · <span className="mono">{job.id}</span></span>
          </span>
          <span className="job-status"><StatusPill value={job.status} /></span>
        </button>)}
      </div>
      {visible.length === 0 && <EmptyState icon={icons.search} title="No jobs match those filters">
        Widen the filters, or send a test from Send.
      </EmptyState>}
    </> : !error && <p>Loading activity…</p>}
    <div className="row"><button disabled={!offset} onClick={() => setOffset(offset - 20)}>Previous</button>
      <button disabled={!page || offset + 20 >= page.total} onClick={() => setOffset(offset + 20)}>Next</button></div>
    <JobDrawer job={selected ?? null} timeline={drawerTimeline} loadingTimeline={loadingTimeline}
      webhookEnabled={status.webhook_enabled} onClose={closeJob}
      onSendAgain={prefill => { closeJob(); onOpenSend(prefill) }} />
  </section>
}

function WhatsAppConnections({ api, status }: { api: Api; status: Status }) {
  const [open, show] = useState(false)
  const [busy, wait] = useState(false)
  const [result, setResult] = useState<{status: string; qr?: string}>()
  const [error, setError] = useState('')
  async function action(name: string) {
    wait(true)
    setError('')
    setResult(undefined)
    try { setResult(await api(`/api/v1/connections/openwa/${name}`, 'POST')) }
    catch (e) { setError(e instanceof Error ? e.message : 'Request failed') }
    finally { wait(false) }
  }
  if (!status.providers.meta && !status.providers.openwa) return status.scope === 'admin' && status.services.whatsapp
    ? <section className="panel"><h2>WhatsApp accounts</h2><p>No WhatsApp account connected.</p><p className="muted">WhatsApp sends through your paired phone&apos;s WhatsApp account, testing only — the phone opens WhatsApp and presses Send. No delivery or read receipts.</p></section> : null
  return <section className="panel"><h2>WhatsApp accounts</h2>
    {status.providers.meta && <p className="muted small">WhatsApp Cloud API is also configured on this gateway. The paired-phone route is the primary route — send from the Send page.</p>}
    {status.providers.openwa && <p>Linked testing account {status.scope === 'admin' &&
      <button className="secondary" onClick={() => { show(true); void action('status') }}>Manage</button>}</p>}
    {open && <PortalDialog title="Linked WhatsApp account" busy={busy} onClose={() => { show(false); setResult(undefined) }}>
      <p role="status">{busy ? 'Contacting engine…' : result?.status}</p>{error && <p role="alert">{error}</p>}
      {result?.qr && <img src={result.qr} alt="Scan with WhatsApp Linked devices" width="240" />}
      <div className="row">{[['start','Connect or reconnect'],['qr','Show QR'],['status','Refresh'],['logout','Log out']].map(([id,text]) =>
        <button disabled={busy} key={id} onClick={() => void action(id)}>{text}</button>)}</div>
    </PortalDialog>}</section>
}

function PortalDialog({ title, children, onClose, busy = false }: {
  title: string; children: ReactNode; onClose: () => void; busy?: boolean
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const element = dialog.current
    element?.showModal()
    return () => element?.close()
  }, [])
  return <dialog ref={dialog} className="portal-dialog" aria-label={title}
    onCancel={event => { event.preventDefault(); if (!busy) onClose() }}>
    <div className="sheet-head">
      <h2>{title}</h2>
      <button type="button" className="secondary icon-only" aria-label="Close dialog" disabled={busy} onClick={onClose}>
        <Icon as={icons.close} size={18} />
      </button>
    </div>
    {children}
  </dialog>
}

function ChannelPage({ channel, status, api, retries, paired, phones, lockedDevice, composeOnOpen = false, onViewAll }: {
  channel: Channel; status: Status; api: Api; retries: Retries; paired: boolean; phones: PhoneInfo[]
  lockedDevice?: string; composeOnOpen?: boolean; onViewAll: () => void
}) {
  const isVoice = channel === 'voice'
  const isMessage = channel === 'sms' || channel === 'whatsapp'
  const isSms = channel === 'sms'
  const isWhatsApp = channel === 'whatsapp'
  const webReady = isVoice && Boolean(status.providers.web)
  const bluetoothReady = isVoice && Boolean(status.providers.bluetooth) && !lockedDevice && !status.key_device
  const simSipReady = isVoice && Boolean(status.capabilities.dev_sim_voice) && !lockedDevice && !status.key_device
  const phoneOnly = lockedDevice
  const targetDevice = lockedDevice || status.key_device
  const eligiblePhones = phones.filter(phone =>
    status.services[channel] && phone.channels[channel] && (!targetDevice || phone.id === targetDevice))
  const hasPhoneRoute = eligiblePhones.length > 0
  const webInviteReady = status.capabilities.web_invite && status.services.sms && phones.some(phone => phone.channels.sms)
  // Space Build v5, app-only model: the primary routes are App (SIM) and
  // Simulator (test mode). Meta / OpenWA / Bluetooth / SIP / web / Android
  // Local Server stay available as secondary routes when configured, but
  // they are never the default while a phone route exists.
  const defaultRoute: RouteProvider = phoneOnly ? 'handset' : hasPhoneRoute ? 'handset'
    : isWhatsApp && !targetDevice && status.providers.meta ? 'meta'
    : isWhatsApp && !targetDevice && status.providers.openwa ? 'openwa'
    : bluetoothReady ? 'bluetooth' : webReady ? 'web' : isSms && status.providers.android ? 'android' : 'handset'
  const bridgeLink = simSipReady && location.hash === simBridgeHash && !composeOnOpen
  const [bridgeForm, setBridgeForm] = useState(bridgeLink)
  const [bridgeCheck, setBridgeCheck] = useState<{
    available: boolean; message: string;
    voice_readiness?: {ready: boolean; checks: {id: string; label: string; ok: boolean; detail: string}[]};
  } | null>(null)
  const [mode, setMode] = useState<SendMode>(bridgeLink || hasPhoneRoute ? 'live' : 'test')
  const [route, setRoute] = useState<RouteProvider>(bridgeLink ? 'sim_sip' : defaultRoute)
  const [phoneChoice, setPhoneChoice] = useState('')
  // Phone names come from the workspace's phone list; a phone that was removed keeps its id on old jobs.
  const phoneName = (id: string) => phones.find(item => item.id === id)?.name ?? 'Removed phone'
  const [recipient, setRecipient] = useState('')
  const [body, setBody] = useState('')
  const [imageId, setImageId] = useState('')
  const [attachment, setAttachment] = useState<File>()
  const [sim, setSim] = useState('')
  const [webAgent, setWebAgent] = useState('')
  const [simAgent, setSimAgent] = useState('welcome')
  const [invite, setInvite] = useState(false)
  const [recordConsent, setRecordConsent] = useState(false)
  const [copied, setCopied] = useState(false)
  const [jobs, setJobs] = useState<Job[]>([])
  const [timeline, setTimeline] = useState<Timeline>()
  const [offset, setOffset] = useState(0)
  const [activityPhone, setActivityPhone] = useState('')
  const visiblePhone = lockedDevice || status.key_device || activityPhone
  const [filters, setFilters] = useState<LogFilters>(noFilters)
  const [draft, setDraft] = useState<LogFilters>(noFilters)
  const [total, setTotal] = useState<number>()
  const [loading, setLoading] = useState(true)
  const [listError, setListError] = useState('')
  const [ttl, setTtl] = useState(isMessage ? 300 : 600)
  const [readingInbox, setReadingInbox] = useState(false)
  const [error, setError] = useState('')
  const [info, setInfo] = useState('')
  const [busy, setBusy] = useState(false)
  const [showCompose, setShowCompose] = useState(composeOnOpen || bridgeLink)
  // ConfirmDialog (replaces window.confirm) for live sends / ending calls.
  // askConfirm resolves when the user picks an answer in the dialog.
  const [confirmSend, setConfirmSend] = useState<{ text: string; confirm: string; consequences: string[] } | null>(null)
  const confirmResolve = useRef<((ok: boolean) => void) | null>(null)
  const askConfirm = (text: string, confirm: string, consequences: string[]) => new Promise<boolean>(resolve => {
    confirmResolve.current = resolve
    setConfirmSend({ text, confirm, consequences })
  })
  const settleConfirm = (ok: boolean) => {
    const resolve = confirmResolve.current
    confirmResolve.current = null
    setConfirmSend(null)
    resolve?.(ok)
  }
  const [showFilters, setShowFilters] = useState(false)
  const [showInbox, setShowInbox] = useState(false)
  const inboxRequest = useRef(0)
  const [inboxError, setInboxError] = useState('')
  const [inbox, setInbox] = useState<InboundRow[]>()
  const [inboxOffset, setInboxOffset] = useState(0)
  const [inboxTotal, setInboxTotal] = useState<number>()
  const listRequest = useRef(0)
  const selection = useRef(0)
  const selectedJob = useRef<string | undefined>(undefined)
  const [pageSize, setPageSize] = useState(20)
  const path = `/v1/activity/${channel}`

  function changePageSize(size: number) {
    setOffset(0)
    setInboxOffset(0)
    setPageSize(size)
  }

  const altRoutes = useMemo(() => {
    if (phoneOnly) {
      return [{ value: 'handset' as RouteProvider, label: 'This phone' }]
    }
    const routes: { value: RouteProvider; label: string }[] = []
    const cloud = Boolean(status.platform_cloud)
    // App (SIM) first — it is the primary route. The rest are secondary.
    if (hasPhoneRoute) routes.push({ value: 'handset', label: isWhatsApp ? 'Paired phone · WhatsApp account (testing)' : 'Handset · your SIM' })
    if (isWhatsApp && !status.key_device && status.providers.meta) routes.push({ value: 'meta', label: 'WhatsApp Cloud API' })
    if (isWhatsApp && !status.key_device && status.providers.openwa) routes.push({ value: 'openwa', label: 'Linked testing account' })
    if (simSipReady) routes.push({ value: 'sim_sip', label: 'Testing · HTTPPhone SIP dialer (sim_sip)' })
    if (bluetoothReady) routes.push({ value: 'bluetooth', label: 'SIM + AI · Bluetooth phone' })
    if (webReady) routes.push({ value: 'web', label: 'Web call · talk in a browser' })
    if (isSms && status.providers.android) routes.push({ value: 'android', label: routeProviderLabel('android', cloud) })
    return routes.length ? routes : [{ value: 'handset' as RouteProvider, label: 'Handset · your SIM' }]
  }, [phoneOnly, hasPhoneRoute, status, isSms, isWhatsApp, webReady, bluetoothReady, simSipReady])

  useEffect(() => {
    if (composeOnOpen) {
      setRoute('handset')
      setMode('live')
    }
  }, [composeOnOpen])

  useEffect(() => {
    if (!simSipReady) {
      if (route === 'sim_sip') setRoute(hasPhoneRoute ? 'handset' : defaultRoute)
      if (bridgeForm) setBridgeForm(false)
    }
  }, [simSipReady, route, hasPhoneRoute, defaultRoute, bridgeForm])

  const effectiveProvider = route
  const pinnedPhone = effectiveProvider === 'handset'
    ? (targetDevice || phoneChoice || (eligiblePhones.length === 1 ? eligiblePhones[0].id : undefined))
    : undefined
  const selectedPhone = eligiblePhones.find(phone => phone.id === pinnedPhone)
  const showPhonePicker = !lockedDevice && !status.key_device &&
    (eligiblePhones.length > 1 || Boolean(phoneChoice && !selectedPhone && eligiblePhones.length))
  const handsetIssue = effectiveProvider !== 'handset' ? '' :
    !paired ? 'Connect an Android phone to send from a handset.' :
    !eligiblePhones.length ? `No paired phone has ${channelName(channel)} enabled.` :
    !pinnedPhone ? 'Choose which phone should send this request.' :
    !selectedPhone ? 'This phone is unavailable for this channel. Choose an enabled phone.' : ''

  const unavailableRoute = !altRoutes.some(option => option.value === route)
  const routeIssue = unavailableRoute ? 'The selected route is unavailable. Choose another route to continue.' : handsetIssue
  const needsConsent = status.scope === 'admin' && (effectiveProvider !== 'web' || invite)

  const apiProviderFilter = filters.provider

  const refresh = useCallback(async () => {
    const id = ++listRequest.current
    const query = new URLSearchParams({ limit: String(pageSize + 1), offset: String(offset) })
    if (filters.recipient) query.set('recipient', filters.recipient)
    if (filters.status) query.set('status', filters.status)
    if (apiProviderFilter) query.set('provider', apiProviderFilter)
    const span = dateRanges.find(item => item.value === filters.range)?.seconds
    if (span) query.set('since', String(Math.floor(Date.now() / 1000) - span))
    if (visiblePhone) query.set('device', visiblePhone)
    try {
      let count: number | undefined
      const results = await api<Job[]>(`${path}?${query}`, 'GET', undefined, undefined, headers => {
        count = activityTotal(headers)
      })
      if (id === listRequest.current) {
        setJobs(results)
        setTotal(count)
        setListError('')
        if (count !== undefined && offset > 0 && offset >= count) setOffset((activityPageCount(count, pageSize) - 1) * pageSize)
      }
    } catch (err) {
      if (id === listRequest.current) setListError(message(err))
    } finally {
      if (id === listRequest.current) setLoading(false)
    }
  }, [api, path, offset, filters, apiProviderFilter, visiblePhone, pageSize])

  useEffect(() => {
    if (showInbox) return
    setLoading(true)
    setJobs([])
    void refresh()
    return () => { listRequest.current++ }
  }, [refresh, showInbox])

  const loadInbox = useCallback(async () => {
    const request = ++inboxRequest.current
    setReadingInbox(true)
    setInbox(undefined)
    setInboxError('')
    try {
      const query = new URLSearchParams({ limit: String(pageSize + 1), offset: String(inboxOffset) })
      if (visiblePhone) query.set('device', visiblePhone)
      let count: number | undefined
      const rows = await api<InboundRow[]>(`/v1/inbox/events?${query}`, 'GET', undefined, undefined, headers => {
        count = activityTotal(headers)
      })
      if (request === inboxRequest.current) {
        setInbox(rows)
        setInboxTotal(count)
        if (count !== undefined && inboxOffset > 0 && inboxOffset >= count) {
          setInboxOffset((activityPageCount(count, pageSize) - 1) * pageSize)
        }
      }
    } catch (err) {
      if (request === inboxRequest.current) setInboxError(message(err))
    } finally {
      if (request === inboxRequest.current) setReadingInbox(false)
    }
  }, [api, visiblePhone, inboxOffset, pageSize])
  useEffect(() => {
    if (showInbox) void loadInbox()
    return () => { inboxRequest.current++ }
  }, [showInbox, loadInbox])

  const select = useCallback(async (jobId: string, background = false) => {
    if (background && selectedJob.current !== jobId) return
    selectedJob.current = jobId
    const request = ++selection.current
    try {
      const response = await api<Timeline>(`${path}/${jobId}`)
      if (request === selection.current) {
        setTimeline(response)
        const { events: _events, can_end: _canEnd, ...summary } = response
        // A status-filtered page is owned by its list query, not by the detail sheet.
        if (!filters.status) setJobs(rows => rows.map(row => row.id === summary.id ? { ...row, ...summary } : row))
      }
    } catch (err) {
      if (request === selection.current) setError(message(err))
    }
  }, [api, path, filters.status])

  const isActiveJob = (job: Job) => pollingStates.has(job.status) &&
    !(job.status === 'sent' && job.channel === 'whatsapp' && ['handset', 'handset_whatsapp'].includes(job.provider))
  const activeTimeline = timeline && isActiveJob(timeline) ? timeline.id : undefined
  const polling = !showInbox && offset === 0 && jobs.some(job => isActiveJob(job) && (filters.status || job.id !== activeTimeline))
  useEffect(() => {
    if (!polling && !activeTimeline) return
    let stopped = false
    let fetching = false
    let timer: number | undefined
    let lastListRead = 0
    const schedule = () => {
      window.clearTimeout(timer)
      if (!stopped && !document.hidden) timer = window.setTimeout(tick, activeTimeline ? 2000 : 3000)
    }
    const tick = async () => {
      if (stopped || document.hidden || fetching) return
      fetching = true
      const now = Date.now()
      const shouldRefresh = polling && (!activeTimeline || now - lastListRead >= 8000)
      if (shouldRefresh) lastListRead = now
      try {
        // Read the list first, so the newer single-job response wins if both contain this row.
        if (shouldRefresh) await refresh()
        if (!stopped && !document.hidden && activeTimeline) await select(activeTimeline, true)
      } finally {
        fetching = false
        schedule()
      }
    }
    const onVisibility = () => {
      window.clearTimeout(timer)
      if (!document.hidden) void tick()
    }
    schedule()
    document.addEventListener('visibilitychange', onVisibility)
    return () => {
      stopped = true
      window.clearTimeout(timer)
      document.removeEventListener('visibilitychange', onVisibility)
    }
  }, [polling, activeTimeline, refresh, select])

  const needsBridgeCheck = effectiveProvider === 'sim_sip' && mode === 'live'
  const liveBlocked = mode === 'live' && (
    (needsBridgeCheck && !bridgeCheck?.available) || Boolean(routeIssue)
    || (effectiveProvider === 'handset' && !selectedPhone)
  )

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (busy || liveBlocked) return
    const deadline = Number.isFinite(ttl) ? ttl : (isMessage ? 300 : 600)
    const maxDeadline = isMessage ? 86400 : 300
    if (deadline < 30 || deadline > maxDeadline) {
      setError(`Dispatch deadline must be between 30 and ${maxDeadline} seconds.`)
      return
    }
    if (!Number.isFinite(ttl)) setTtl(deadline)
    const provider = effectiveProvider
    let media: {id?: string; mimetype?: string; base64?: string} | undefined
    if (provider === 'meta' && imageId.trim()) media = {id: imageId.trim()}
    if (provider === 'openwa' && attachment) {
      if (attachment.size > 49152 || !['image/png', 'image/jpeg'].includes(attachment.type)) {
        setError('Choose a PNG or JPEG up to 48 KiB.')
        return
      }
      try {
        const data = new Uint8Array(await attachment.arrayBuffer())
        media = {mimetype: attachment.type, base64: btoa(Array.from(data, b => String.fromCharCode(b)).join(''))}
      } catch { setError('Could not read the image. Choose it again.'); return }
    }
    const payload = isMessage ? {
      ...(media ? {media} : {}),
      channel, provider, recipient: recipient.trim(), text: body.trim(), ttl: deadline,
      sim_slot: isSms && mode === 'live' && ['android', 'handset'].includes(provider) && sim ? Number(sim) : null,
      device: pinnedPhone,
    } :
      provider === 'web'
        ? { provider, recipient: recipient.trim(), ttl: deadline, agent: webAgent, invite: invite && webInviteReady }
        : provider === 'sim_sip'
          ? { provider, recipient: recipient.trim(), ttl: deadline, agent: simAgent }
        : { provider, recipient: recipient.trim(), ttl: deadline, device: pinnedPhone }
    const fingerprint = JSON.stringify([channel, payload])
    const previous = retries.get(fingerprint)
    if (!previous && !(await askConfirm(
      provider === 'web' ? `Create a web call for ${payload.recipient}?`
        : isWhatsApp && provider === 'handset' ? `Send a WhatsApp to ${payload.recipient} from the paired phone?`
        : isWhatsApp ? `Send a WhatsApp message to ${payload.recipient}?`
        : `${isSms ? 'Send a live SMS to' : 'Place a live call to'} ${payload.recipient}?`,
      isVoice ? 'Place call' : 'Send',
      [isWhatsApp && provider === 'handset'
        ? 'Testing route: the phone sends through WhatsApp (not the SIM). Unlock the phone if prompted.'
        : 'This sends for real — carrier charges may apply.'],
    ))) return
    setBusy(true)
    setError('')
    setInfo('')
    try {
      const key = previous ?? Array.from(crypto.getRandomValues(new Uint8Array(18)),
        byte => byte.toString(16).padStart(2, '0')).join('')
      retries.set(fingerprint, key)
      if (needsConsent && recordConsent) {
        await api('/v1/consent', 'PUT', {
          recipient: payload.recipient, channel, evidence: 'Recorded in portal before send',
        })
      }
      const queued = await api<Job>(isMessage ? '/v1/messages' : '/v1/calls', 'POST', payload, key)
      retries.delete(fingerprint)
      setInfo(mode === 'test' ? 'Test request submitted.' : 'Request submitted.')
      setRecordConsent(false)
      setRecipient('')
      setBody('')
      setAttachment(undefined)
      setImageId('')
      setShowCompose(false)
      if (offset) setOffset(0)
      else await refresh()
      await select(queued.id)
    } catch (err) {
      if (err instanceof ApiError && err.status < 500) retries.delete(fingerprint)
      setError(retries.has(fingerprint)
        ? 'The result could not be confirmed. Retrying the same request in this session reuses its original reference.'
        : message(err))
    } finally {
      setBusy(false)
    }
  }

  async function action(endpoint: string) {
    if (endpoint.endsWith('/end') && !(await askConfirm('End this live call?', 'End call',
      ['The call ends immediately for both sides.', 'The job history stays in Activity.']))) return
    setBusy(true)
    setError('')
    try {
      await api(endpoint, 'POST')
      setInfo(endpoint.endsWith('/end') ? 'Hangup requested. Refresh for provider confirmation.' : 'Request cancelled.')
      await refresh()
      if (timeline) await select(timeline.id, true)
    } catch (err) {
      setError(message(err))
    } finally {
      setBusy(false)
    }
  }

  const sendLabel = isWhatsApp ? 'Send WhatsApp' : isSms ? 'Send SMS' : 'Place call'
  const pageRows = jobs.slice(0, pageSize)
  const hasNext = jobs.length > pageSize
  const canCompose = ['admin', 'dispatch'].includes(status.scope) && status.services[channel] &&
    (!phoneOnly || hasPhoneRoute)
  const [checkAttempt, setCheckAttempt] = useState(0)
  useEffect(() => {
    setBridgeCheck(null)
    if (!needsBridgeCheck || !showCompose || !simSipReady || !canCompose) return
    let current = true
    api<{available: boolean; message: string; voice_readiness?: {ready: boolean; checks: {id: string; label: string; ok: boolean; detail: string}[]}}>('/v1/sim-bridge')
      .then(value => { if (current) setBridgeCheck(value) })
      .catch(err => { if (current) setBridgeCheck({available: false, message: message(err)}) })
    return () => { current = false }
  }, [needsBridgeCheck, showCompose, simSipReady, canCompose, checkAttempt, api])
  function openBridge() {
    setBridgeForm(true)
    setBridgeCheck(null)
    setMode('live')
    setRoute('sim_sip')
    setSimAgent('welcome')
    setRecordConsent(false)
    setError('')
    setShowCompose(true)
  }
  function openCompose() {
    setBridgeForm(false)
    setMode((phoneOnly || hasPhoneRoute || defaultRoute !== 'handset') ? 'live' : 'test')
    setRoute(defaultRoute)
    setPhoneChoice('')
    setError('')
    setShowCompose(true)
  }
  const canOpenWebCall = canCompose && webReady && !phoneOnly && !status.key_device
  function openWebCall() {
    setBridgeForm(false)
    setMode('live')
    setRoute('web')
    setWebAgent('')
    setInvite(false)
    setRecordConsent(false)
    setError('')
    setShowCompose(true)
  }
  function closeTimeline() {
    selectedJob.current = undefined
    selection.current++
    setTimeline(undefined)
  }
  const canInbox = isSms && (status.scope === 'admin' || Boolean(status.key_device)) && (paired || status.providers.android)

  function applyFilters(event: FormEvent) {
    event.preventDefault()
    setOffset(0)
    setFilters({
      recipient: draft.recipient.trim(),
      status: draft.status,
      provider: draft.provider,
      range: draft.range,
    })
  }

  function clearFilters() {
    setDraft(noFilters)
    setOffset(0)
    setFilters(noFilters)
  }

  return <>
    {!showCompose && !timeline && error && <Notice error>{error}</Notice>}
    {info && <Notice>{info}</Notice>}
    <section className="channel-action" aria-label="Send and receive">
      <div className="channel-action-copy">
        <span className="action-icon"><Icon as={pageIcon(isSms ? 'SMS' : isVoice ? 'Voice' : 'WhatsApp')} size={23} /></span>
        <div>
          <h2>{lockedDevice ? `Using ${phoneName(lockedDevice)}` : isSms ? 'Text messages' : isVoice ? 'Voice' : 'WhatsApp messages'}</h2>
          <p>{!status.services[channel] ? 'Sending is paused in Settings.' : lockedDevice
            ? 'This activity and new requests are tied to this phone.'
            : isVoice && hasPhoneRoute ? 'Calls queue to the HTTPPhone app — audio stays on the phone.'
            : canCompose ? 'Choose a recipient and queue from the portal; the app executes on the SIM.' : 'Review activity and delivery details.'}</p>
        </div>
      </div>
      <div className="row">
        {lockedDevice && <button type="button" className="text-button" onClick={onViewAll}>View all activity</button>}
        {canOpenWebCall && isVoice && <button type="button" className="text-button" onClick={openWebCall}>Web agent link (optional)</button>}
        {canCompose && <button type="button" onClick={openCompose}><Icon as={icons.send} size={16} />{sendLabel}</button>}
      </div>
    </section>
    {isVoice && !lockedDevice && simSipReady ? <VoiceTestRoutes
      status={status}
      simSipReady={simSipReady}
      hasPhoneRoute={hasPhoneRoute}
      onSimApiCall={openBridge}
      onHandsetCall={() => {
        setRoute('handset')
        setMode('live')
        openCompose()
      }}
    /> : null}
    {isVoice && !simSipReady && location.hash === simBridgeHash && <Notice>The SIM bridge is unavailable for this workspace or key.</Notice>}
    {isWhatsApp && <section className="panel" aria-label="WhatsApp via app">
      <div className="row spaced"><h2>Via App (Handset)</h2><span className="muted small">{phones.filter(phone => phone.online).length} phones online</span></div>
      <p className="muted small" style={{ marginTop: 6 }}>API: <code>POST /v1/whatsapp/send</code>, <code>provider: &quot;handset&quot;</code>.</p>
      <p className="muted small">Live sends need consent for that number. Record it once in Send — same check for SMS &amp; WhatsApp.</p>
    </section>}
    {isWhatsApp && hasPhoneRoute && !status.providers.meta && !status.providers.openwa && <section className="panel whatsapp-phone-help" aria-label="Paired phone requirements">
      <WhatsAppPhoneRequirements />
      <details>
        <summary>First test and troubleshooting</summary>
        <ol className="setup-steps">
          <li>On the sending phone, open the regular WhatsApp app and check which account is signed in. If WhatsApp asks for a fingerprint, PIN, or App Lock, unlock it and leave WhatsApp open for your first test.</li>
          <li>In the portal, choose Live and the paired-phone route. Send one message to a test recipient who has given permission.</li>
          <li>Select the recipient in Activity to see the result. If WhatsApp did not confirm the send, check the chat on the sending phone before retrying.</li>
        </ol>
      </details>
    </section>}
    {status.services[channel] && lockedDevice && !canCompose && ['admin', 'dispatch'].includes(status.scope) &&
      <Notice>{channelName(channel)} is off for this phone or the phone is unavailable.</Notice>}
    {(canInbox || (!lockedDevice && !status.key_device && (phones.length > 1 || activityPhone))) && <div className="channel-history-bar">
      {canInbox && <nav className="activity-tabs" aria-label="SMS activity">
        <button type="button" className="secondary" aria-current={!showInbox ? 'page' : undefined}
          onClick={() => setShowInbox(false)}>Outgoing</button>
        <button type="button" className="secondary" aria-current={showInbox ? 'page' : undefined}
          onClick={() => setShowInbox(true)}>Inbox</button>
      </nav>}
      {!lockedDevice && !status.key_device && (phones.length > 1 || activityPhone) && <label className="activity-phone-filter">
        Phone
        <select value={activityPhone} onChange={event => {
          setActivityPhone(event.target.value)
          setOffset(0)
          setInboxOffset(0)
        }}>
          <option value="">{showInbox ? 'All phones' : 'All phones and routes'}</option>
          {activityPhone && !phones.some(phone => phone.id === activityPhone) &&
            <option value={activityPhone}>Removed phone</option>}
          {phones.map(phone => <option key={phone.id} value={phone.id}>{phone.name}</option>)}
        </select>
      </label>}
    </div>}
    {!showInbox && <section className="console activity-console" aria-label={`${channelName(channel)} activity`}>
      <div className="console-head">
        <h2>Activity</h2>
        <div className="row">
          <button type="button" className="secondary" aria-expanded={showFilters} aria-controls="activity-filters"
            onClick={() => setShowFilters(open => !open)}>
            <Icon as={icons.search} size={16} />Filters{filtered(filters) && ' · on'}
          </button>
          <button type="button" className="secondary icon-only" aria-label="Refresh activity" title="Refresh activity"
            onClick={() => void refresh()}><Icon as={icons.refresh} size={16} /></button>
        </div>
      </div>
      <form id="activity-filters" className="filter-bar" hidden={!showFilters} onSubmit={event => {
        applyFilters(event)
        setShowFilters(false)
      }}>
          <label>{isVoice ? 'Called number' : 'Recipient'}<FieldIcon><input type="tel" pattern="[+0-9]*" maxLength={16} placeholder="Search number"
            value={draft.recipient} onChange={event => setDraft(current => ({ ...current, recipient: event.target.value }))} /></FieldIcon></label>
          <label>Status<select value={draft.status} onChange={event => setDraft(current => ({ ...current, status: event.target.value }))}>
            <option value="">All</option>
            {statuses[channel].map(state => <option key={state} value={state}>{label(state)}</option>)}
          </select></label>
          {!lockedDevice && <label>Route<select value={draft.provider} onChange={event => setDraft(current => ({ ...current, provider: event.target.value }))}>
            <option value="">All</option>
            <option value="live">Live</option>
            <option value="test">Test</option>
            {webReady && <option value="web">Web call</option>}
            {bluetoothReady && <option value="bluetooth">SIM + AI (Bluetooth)</option>}
            {simSipReady && <option value="sim_sip">Dev voice (SIM + API)</option>}
            {paired && <option value="handset">Paired phone</option>}
            {isSms && status.providers.android && <option value="android">Android Local Server</option>}
          </select></label>}
          <label>Date<select value={draft.range} onChange={event => setDraft(current => ({ ...current, range: event.target.value }))}>
            {dateRanges.map(item => <option key={item.value} value={item.value}>{item.label}</option>)}
          </select></label>
          <div className="filter-actions">
            <button type="submit" className="secondary"><Icon as={icons.search} size={16} />Apply</button>
            {(filtered(draft) || filtered(filters)) && <button type="button" className="text-button" onClick={clearFilters}>
              <Icon as={icons.close} size={14} />Clear</button>}
          </div>
        </form>

        <div className="console-body">
          {listError && <div style={{ padding: '0.75rem 1rem' }}><Notice error>{listError}</Notice></div>}
          {loading && <p className="empty-state loading" role="status">Loading logs…</p>}
          {!loading && pageRows.length === 0 && (filtered(filters)
            ? <EmptyState icon={icons.search} title="No logs match these filters">Try a different status, route or date range.</EmptyState>
            : <EmptyState icon={isMessage ? icons.send : icons.activity}
              title={isWhatsApp ? 'No WhatsApp logs yet' : isSms ? 'No SMS logs yet' : 'No call logs yet'}>
              {canCompose ? `Use “${sendLabel}” to send your first one.` : 'Activity will show up here.'}
            </EmptyState>)}
          {pageRows.length > 0 && <div className="scroll" role="region" aria-label="Log results" tabIndex={0}>
            <table className="data-grid">
              <thead>
                <tr>
                  <th scope="col">Recipient</th>
                  {isMessage && <th scope="col" className="activity-message-column">Message</th>}
                  <th scope="col" className="activity-phone-column">{phones.length > 1 && !visiblePhone ? 'Phone or route' : 'Route'}</th>
                  <th scope="col">Status</th>
                  <th scope="col">Time</th>
                </tr>
              </thead>
              <tbody>
                {pageRows.map(job => {
                  const from = job.phone ? (phones.length > 1 && !visiblePhone || !phones.some(phone => phone.id === job.phone) ? phoneName(job.phone) : 'Paired phone')
                    : job.provider === 'handset' ? 'Unassigned'
                    : routeProviderLabel(job.provider, Boolean(status.platform_cloud))
                  const assigned = job.phone && job.phone_claimed === false
                  return <tr key={job.id} className={timeline?.id === job.id ? 'is-selected' : undefined}
                    onClick={() => void select(job.id)}>
                    <td data-label="Recipient"><button type="button" className="text-button activity-recipient"
                      onClick={event => { event.stopPropagation(); void select(job.id) }}>{job.recipient}</button>
                      <span className="activity-source activity-source-mobile">{from}{assigned && ' · assigned'}</span>
                    </td>
                    {isMessage && <td data-label="Message" className="message-cell activity-message-column" title={job.text || undefined}>
                      {job.text || <span className="muted">—</span>}
                    </td>}
                    <td data-label={phones.length > 1 && !visiblePhone ? 'Phone or route' : 'Route'} className="activity-phone-column">{from}{assigned && <span className="activity-source">Assigned</span>}</td>
                    <td data-label="Status"><StatusPill value={job.status === 'queued' && job.connection_retries ? 'waiting for phone' : job.status} /></td>
                    <td data-label="Time">{date(job.created)}</td>
                  </tr>
                })}
              </tbody>
            </table>
          </div>}
        </div>

        <ActivityPager label={`${channelName(channel)} activity pages`} offset={offset} pageSize={pageSize}
          count={pageRows.length} total={total} hasMore={hasNext} loading={loading}
          onOffset={setOffset} onPageSize={changePageSize} />
      </section>}

      {timeline && <PortalDialog title={isVoice ? 'Call details' : 'Message details'} onClose={closeTimeline}>
        {error && <Notice error>{error}</Notice>}
        <div className="row detail-status">
          <State provider={timeline.provider} value={timeline.status === 'queued' && timeline.connection_retries ? 'waiting for phone' : timeline.status} />
          <span className="muted">{date(timeline.created)}</span>
        </div>
        <dl className="detail-facts">
          <div><dt>Recipient</dt><dd>{timeline.recipient}</dd></div>
          <div><dt>Route</dt><dd>{routeProviderLabel(timeline.provider, Boolean(status.platform_cloud))}</dd></div>
          {timeline.phone && <div><dt>{timeline.phone_claimed === false ? 'Assigned phone' : 'Phone'}</dt><dd>{phoneName(timeline.phone)}</dd></div>}
          {timeline.channel === 'whatsapp' && timeline.provider === 'handset' &&
            <div><dt>Sender account</dt><dd>WhatsApp account signed in on the selected phone</dd></div>}
        </dl>
        {['failed', 'cancelled', 'expired', 'unknown'].includes(timeline.status) && <p className="failure-note" role="status">
          <strong>{label(timeline.status)}</strong>
          {[...timeline.events].reverse().find(event => event.status === timeline.status)?.detail ?? 'No reason was reported.'}
        </p>}
        {timeline.channel === 'sms' && timeline.provider === 'handset' && timeline.status === 'failed' &&
          timeline.events.some(event => event.detail === 'Android reported a send, dial, or delivery failure') &&
          <p className="muted">Check the selected SIM’s outgoing SMS balance and service before sending again.</p>}
        {timeline.channel === 'whatsapp' && timeline.provider === 'handset' && timeline.status === 'failed' &&
          timeline.events.some(event => event.status === 'failed' && event.detail.includes('did not confirm')) &&
          <Notice info>Check the chat on the sending phone before retrying — it may already be there.</Notice>}
        {timeline.channel === 'whatsapp' && timeline.provider === 'handset' && timeline.status === 'queued' &&
          <Notice info>{handsetWhatsAppQueuedHint(phones, timeline.phone || undefined)}</Notice>}
        {timeline.provider === 'web' && timeline.join_url && <div className="message-box" role="group" aria-label="Web call link">
          <h3>Join link</h3>
          <p className="muted">One-time link. Whoever opens it talks to the voice agent; it stops working once used or after it expires.</p>
          <input readOnly value={timeline.join_url} aria-label="Join link" onFocus={event => event.currentTarget.select()} />
          <div className="row">
            <button type="button" className="secondary" onClick={() => {
              void navigator.clipboard?.writeText(timeline.join_url ?? '').then(() => {
                setCopied(true)
                window.setTimeout(() => setCopied(false), 2000)
              }).catch(() => setError('Copy failed. Select the link and copy it manually.'))
            }}>{copied ? 'Copied' : 'Copy link'}</button>
            <a className="button-link" href={timeline.join_url} target="_blank" rel="noopener noreferrer">Open call page</a>
          </div>
        </div>}
        {timeline.provider === 'web' && !timeline.join_url && timeline.status === 'answered' &&
          <p className="muted">The caller has joined. The link has been used.</p>}
        {timeline.provider !== 'web' && <div className="message-box">
          <h3>{isMessage ? 'Message' : 'Spoken text'}</h3>
          {timeline.text
            ? <p className="message-text">{timeline.text}</p>
            : <p className="muted">{isMessage ? 'Not stored: cleared after retention, or never kept (OTP).' : 'No spoken text for this call.'}</p>}
        </div>}
        {['bluetooth', 'sim_sip', 'handset'].includes(timeline.provider) && timeline.status === 'answered' &&
          <p className="muted">Call audio is on the paired HTTPPhone app — the portal does not play microphone or speaker streams.</p>}
        <details className="timeline-events">
          <summary>Event history</summary>
          <ol className="events">{timeline.events.map(event => <li key={event.id}>
            <time>{date(event.created)}</time>
            <strong>{statusText(event.status, timeline.provider)}</strong>
            <span>{event.detail}</span>
          </li>)}</ol>
          <p className="muted">Request ID <code>{timeline.id}</code></p>
        </details>
        {status.scope !== 'read' && timeline.status === 'queued' && <button type="button" className="secondary" disabled={busy}
          onClick={() => void action(`${path}/${timeline.id}/cancel`)}>Cancel request</button>}
        {status.scope !== 'read' && timeline.can_end && <button type="button" className="secondary" disabled={busy}
          onClick={() => void action(`/v1/calls/${timeline.id}/end`)}>End call</button>}
      </PortalDialog>}

    {showInbox && canInbox && <section className="console" aria-label="Inbox">
      <div className="console-head">
        <h2>Received SMS</h2>
        <button type="button" className="secondary" disabled={readingInbox} onClick={() => void loadInbox()}>
          <Icon as={icons.refresh} size={16} />{readingInbox ? 'Loading…' : 'Refresh inbox'}
        </button>
      </div>
      <div className="inbox-content">
        {inboxError && <Notice error>{inboxError}</Notice>}
        {readingInbox && !inbox && <p className="muted" role="status">Loading received messages…</p>}
        {inbox?.length === 0 && <p className="muted">No inbound messages yet.</p>}
        {!!inbox?.length && <ul className="key-list">{inbox.slice(0, pageSize).map(item =>
          <li key={`${item.device}:${item.event}`}><span><strong>{item.sender || 'Unknown sender'}</strong>{item.phone && <span className="muted"> · to {item.phone}</span>}<br />{item.message}</span>
            <time className="muted">{item.received_at}</time></li>)}</ul>}
      </div>
      {!inboxError && <ActivityPager label="SMS inbox pages" offset={inboxOffset} pageSize={pageSize}
        count={Math.min(inbox?.length ?? 0, pageSize)} total={inboxTotal} hasMore={(inbox?.length ?? 0) > pageSize}
        loading={readingInbox} onOffset={setInboxOffset} onPageSize={changePageSize} />}
    </section>}

    {showCompose && canCompose && <PortalDialog title={bridgeForm ? 'Dev voice (SIM + API)' : isWhatsApp ? 'New WhatsApp message' : isSms ? 'New SMS' : effectiveProvider === 'web' ? 'New web call' : 'New call'}
      onClose={() => { if (!busy) setShowCompose(false) }} busy={busy}>
        {error && <Notice error>{error}</Notice>}
        <form onSubmit={submit}>
          {needsBridgeCheck && <p role="status">{bridgeCheck?.message ?? 'Checking phone registration…'}{' '}
            {bridgeCheck && !bridgeCheck.available && <>
              <button type="button" className="text-button" onClick={() => {
                setBridgeCheck(null); setCheckAttempt(value => value + 1)
              }}>Check again</button>
              {' · '}On the phone tap <strong>Enable voice</strong> in HTTPPhone setup, then check again.
              {bridgeCheck.voice_readiness?.checks?.filter(row => !row.ok).slice(0, 4).map(row => (
                <span key={row.id} className="check-fail"> · {row.label}: {row.detail || 'not ready'}</span>
              ))}
            </>}</p>}
          {!bridgeForm && route === 'handset' && <ProviderPicker
            value="handset"
            onChange={() => { setMode('live'); setRoute('handset') }}
            statusLine={`${eligiblePhones.length} ${eligiblePhones.length === 1 ? 'phone' : 'phones'} available for ${channelName(channel)}`}
          />}
          {!bridgeForm && route !== 'handset' && (altRoutes.length > 1 || unavailableRoute) && <label>Route<select value={unavailableRoute ? '' : route}
            onChange={event => setRoute(event.target.value as RouteProvider)}>
            {unavailableRoute && <option value="" disabled>Choose an available route</option>}
            {altRoutes.map(option => <option key={option.value} value={option.value}>{option.label}</option>)}
          </select></label>}
          {showPhonePicker && effectiveProvider === 'handset' && <label>Send from phone
            <select value={selectedPhone?.id ?? ''} onChange={event => setPhoneChoice(event.target.value)}>
              <option value="">Choose a phone</option>
              {eligiblePhones.map(phone => <option key={phone.id} value={phone.id}>
                {phone.name} · {phone.online ? 'Online' : phone.last_seen ? 'Offline' : 'Paired, not started'}
              </option>)}
            </select>
          </label>}
          {selectedPhone && effectiveProvider === 'handset' && (!showPhonePicker || !selectedPhone.online) && <p className="muted" role="status">
            {showPhonePicker ? null : <>Sending from <strong>{selectedPhone.name}</strong>. </>}
            {!selectedPhone.online && (selectedPhone.last_seen
              ? 'This phone is offline. Check its connection and gateway notification. The job waits until it reconnects or the deadline passes.'
              : 'Paired, but hasn’t checked in yet. Open HTTPPhone on Android and tap Start gateway.')}
          </p>}
          {isWhatsApp && effectiveProvider === 'handset' && mode === 'live' && <WhatsAppPhoneRequirements />}
          <label>{effectiveProvider === 'web' && !(invite && webInviteReady) ? 'Test or recipient number (not dialed)' : 'Recipient'}<input type="tel" placeholder="+12025550123" pattern={phonePattern} required
            value={recipient} onChange={event => setRecipient(event.target.value)} autoFocus /></label>
          {effectiveProvider === 'meta' && <label>Uploaded image ID (optional)
            <input value={imageId} onChange={e => setImageId(e.target.value)} pattern="[0-9]{1,64}" /></label>}
          {effectiveProvider === 'openwa' && <label>Image (optional, 48 KiB maximum)
            <input type="file" accept="image/png,image/jpeg" onChange={e => setAttachment(e.target.files?.[0])} /></label>}
          {isMessage && <label>Message
            <textarea maxLength={isWhatsApp && effectiveProvider === 'handset' ? 1000 : 1200}
              required value={body} onChange={event => setBody(event.target.value)} /></label>}
          {isMessage && <p className="small muted" style={{ textAlign: 'right', marginTop: 4 }}>{body.length} characters · {body.length === 0 ? 0 : Math.ceil(body.length / 160)} segment(s)</p>}
          {needsConsent && <div className={`consent-note${recordConsent ? ' recorded' : ''}`}>
            <span><strong>{recordConsent ? 'Consent will be recorded' : 'Consent required'}</strong> for this recipient{recordConsent ? ' when you send.' : ' — tap Record consent before the first real send.'}</span>
            <button type="button" className="secondary" aria-pressed={recordConsent}
              onClick={() => setRecordConsent(value => !value)}>
              {recordConsent ? 'Don’t record' : 'Record consent'}
            </button>
          </div>}
          {isVoice && mode === 'live' && effectiveProvider === 'web' && <>
            <p className="muted">Open the link over HTTPS, allow the microphone, and talk. No phone number rings.</p>
            {status.web_agents.length > 1 && <label>Voice agent<select value={webAgent} onChange={event => setWebAgent(event.target.value)}>
              <option value="">Default ({status.web_agents.includes('assistant') ? 'assistant' : 'echo'})</option>
              {status.web_agents.map(name => <option key={name} value={name}>{label(name)}</option>)}
            </select></label>}
            {status.web_agents.length === 1 && <p className="muted">Agent: {status.web_agents[0]} · repeats what you say, no AI key needed.</p>}
            <label className="check"><input type="checkbox" checked={invite && webInviteReady} disabled={!webInviteReady}
              onChange={event => setInvite(event.target.checked)} /> Text the link to the recipient from the paired phone</label>
            {!webInviteReady && <p className="muted">Texting the link needs SMS on the workspace and a paired phone, plus HTTPPHONE_PUBLIC_URL.</p>}
          </>}
          {isVoice && mode === 'live' && effectiveProvider === 'bluetooth' &&
            <p className="muted">The Bluetooth phone dials from its SIM. Your AI agent speaks. Use only an approved test number.</p>}
          {effectiveProvider === 'sim_sip' && <label>Agent<select value={simAgent} onChange={event => setSimAgent(event.target.value)}>
            {(status.sim_agents ?? status.web_agents).map(name => <option key={name} value={name}>
              {name === 'echo' ? 'Echo audio test'
                : name === 'welcome' || name === 'portal_support' ? 'Customer support welcome (portal)'
                : label(name)}
            </option>)}
          </select></label>}
          {isVoice && mode === 'live' && effectiveProvider === 'handset' &&
            <p className="muted">The phone dials from its SIM. It reports status only — no AI speech, no relay.</p>}
          <details>
            <summary>Sending options</summary>
            {isSms && mode === 'live' && ['android', 'handset'].includes(effectiveProvider) && <label>SIM slot<select value={sim}
              onChange={event => setSim(event.target.value)}>
              <option value="">Device default</option><option value="1">SIM 1</option><option value="2">SIM 2</option>
            </select></label>}
            <label>Dispatch deadline (seconds)<input type="number" min={30} max={isMessage ? 86400 : 300}
              value={Number.isFinite(ttl) ? ttl : ''} onChange={event => setTtl(event.target.valueAsNumber)} /></label>
          </details>
          <button type="submit" disabled={busy || (isMessage && !body.trim()) || liveBlocked}>
            <Icon as={icons.send} size={16} />{busy ? 'Submitting…' : mode === 'test' ? `Queue test ${isVoice ? 'call' : channelName(channel)}` : effectiveProvider === 'web' ? 'Create link' : sendLabel}
          </button>
        </form>
    </PortalDialog>}
    <ConfirmDialog open={confirmSend !== null} title={confirmSend?.text ?? ''}
      consequences={confirmSend?.consequences ?? []} confirmLabel={confirmSend?.confirm ?? 'Confirm'}
      cancelLabel="Cancel" onConfirm={() => settleConfirm(true)} onCancel={() => settleConfirm(false)} />
  </>
}

type DeviceWebhookRow = { device: string; name: string; url: string; enabled: boolean; configured: boolean; source: string }
type WebhookConfig = { url: string; enabled: boolean; configured: boolean; source: string; devices: DeviceWebhookRow[] }

function Webhooks({ api, status, phones, updated }: {
  api: Api; status: Status; phones: PhoneInfo[]
  updated: (enabled: boolean) => void
}) {
  const [url, setUrl] = useState('')
  const [secret, setSecret] = useState('')
  const [enabled, setEnabled] = useState(true)
  const [config, setConfig] = useState<WebhookConfig>()
  const [deviceEdits, setDeviceEdits] = useState<Record<string, { url: string; secret: string; enabled: boolean }>>({})
  const [busy, setBusy] = useState(false)
  const [result, setResult] = useState({ text: '', error: false })
  const [confirmClear, setConfirmClear] = useState(false)
  const [confirmDeviceWebhook, setConfirmDeviceWebhook] = useState<string | null>(null)
  const refresh = useCallback(async () => {
    const next = await api<WebhookConfig>('/v1/webhooks')
    setConfig(next)
    setUrl(next.source === 'workspace' ? next.url : '')
    setEnabled(next.enabled)
    const deviceRows = next.devices ?? []
    updated(
      (next.configured && next.enabled)
      || deviceRows.some(row => row.configured && row.enabled),
    )
    const edits: typeof deviceEdits = {}
    for (const row of deviceRows) {
      edits[row.device] = { url: row.url, secret: '', enabled: row.configured ? row.enabled : true }
    }
    setDeviceEdits(edits)
  }, [api, updated])
  useEffect(() => {
    void refresh().catch(err => setResult({ text: message(err), error: true }))
  }, [refresh])
  async function save(event: FormEvent) {
    event.preventDefault()
    setBusy(true)
    setResult({ text: '', error: false })
    try {
      await api('/v1/webhooks', 'PUT', { url: url.trim(), secret: secret.trim(), enabled })
      setSecret('')
      await refresh()
      setResult({ text: 'Webhook saved. Live job events will POST with HMAC signatures.', error: false })
    } catch (err) {
      setResult({ text: message(err), error: true })
    } finally {
      setBusy(false)
    }
  }
  async function clear() {
    setBusy(true)
    setResult({ text: '', error: false })
    try {
      await api('/v1/webhooks', 'DELETE')
      await refresh()
      setResult({ text: 'Workspace webhook removed.', error: false })
    } catch (err) {
      setResult({ text: message(err), error: true })
    } finally {
      setBusy(false)
    }
  }
  async function removeDeviceWebhook(device: string) {
    setBusy(true)
    setResult({ text: '', error: false })
    try {
      await api(`/v1/handset/${device}/webhook`, 'DELETE')
      await refresh()
      const name = config?.devices.find(row => row.device === device)?.name ?? device
      setResult({ text: `Webhook removed for ${name}.`, error: false })
    } catch (err) {
      setResult({ text: message(err), error: true })
    } finally {
      setBusy(false)
    }
  }
  return <>
    {result.text && <Notice error={result.error}>{result.text}</Notice>}
    <div className="setup-grid">
      <Panel title="What is this for?" className="guide-panel">
        <p>
          A webhook tells your app what happened after you send — delivered, answered, received.
        </p>
        <ol className="setup-steps">
          <li>
            <strong>Webhook URL</strong> = an address <em>in your app</em>, reachable over the internet.
            Example: <code>https://myapp.com/api/connect-events</code>. Must be HTTPS and accept <code>POST</code>.
          </li>
          <li>
            <strong>Signing secret</strong> = a password <em>you invent</em>. Store it in your app as
            <code> HTTPPHONE_WEBHOOK_SECRET</code>. Your app checks the signature to reject fake requests.
          </li>
        </ol>
        <p className="muted">
          Make one with <code>python3 -c "import secrets; print(secrets.token_urlsafe(32))"</code>. Keep it private, at least 32 characters.
        </p>
      </Panel>
      <Panel title={phones.length > 1 ? 'Default webhook (all phones)' : 'Webhook'}>
        <div className="row spaced" style={{ marginBottom: '0.75rem' }}>
          <State value={status.webhook_enabled ? 'receiving events' : 'not configured'} />
        </div>
        {config?.source === 'environment' && <p className="muted">An environment webhook is already active. Saving below replaces it with this portal URL.</p>}
        <form onSubmit={save}>
          <label>Your app’s webhook URL (HTTPS)<input type="url" required value={url} placeholder="https://myapp.com/api/connect-events"
            onChange={event => setUrl(event.target.value)} /></label>
          <p className="muted scope-tip">Public HTTPS address. Not <code>127.0.0.1</code> or a phone address.</p>
          <label>Signing secret (you create it)<input type="password" required minLength={32} maxLength={256} value={secret}
            placeholder="At least 32 characters — also set HTTPPHONE_WEBHOOK_SECRET in your app" onChange={event => setSecret(event.target.value)}
            autoComplete="new-password" /></label>
          <p className="muted scope-tip">Save this value in your app too. It is not shown again after saving.</p>
          <label className="check"><input type="checkbox" checked={enabled}
            onChange={event => setEnabled(event.target.checked)} /> Deliver events</label>
          <div className="row">
            <button disabled={busy || !url.trim() || secret.trim().length < 32}>Save webhook</button>
            {config?.source === 'workspace' && <button type="button" className="secondary" disabled={busy} onClick={() => setConfirmClear(true)}>Remove</button>}
          </div>
        </form>
      </Panel>
    </div>
    {phones.length > 1 && <section className="panel device-webhooks-panel" aria-labelledby="device-hooks-title">
      <h2 id="device-hooks-title">Per-phone webhooks</h2>
      <p className="muted">
        A phone uses its own URL when set, otherwise the default above.
      </p>
      <ul className="device-webhook-list">
        {(config?.devices ?? []).map(row => {
          const edit = deviceEdits[row.device] ?? { url: row.url, secret: '', enabled: true }
          return <li key={row.device} className="device-webhook-row">
            <div className="device-webhook-head">
              <strong>{row.name}</strong>
              <State value={row.configured ? (row.enabled ? 'configured' : 'paused') : 'uses default'} />
            </div>
            <form className="device-webhook-form" onSubmit={event => {
              event.preventDefault()
              const body = edit
              if (!body.url.trim() || body.secret.trim().length < 32) {
                setResult({ text: 'Each phone webhook needs HTTPS URL and a new secret (32+ chars).', error: true })
                return
              }
              setBusy(true)
              setResult({ text: '', error: false })
              void api(`/v1/handset/${row.device}/webhook`, 'PUT', {
                url: body.url.trim(), secret: body.secret.trim(), enabled: body.enabled,
              }).then(() => refresh()).then(() => {
                setResult({ text: `Webhook saved for ${row.name}.`, error: false })
                setDeviceEdits(current => ({
                  ...current,
                  [row.device]: { ...body, secret: '' },
                }))
              }).catch(err => setResult({ text: message(err), error: true }))
                .finally(() => setBusy(false))
            }}>
              <label>URL<input type="url" required value={edit.url}
                placeholder="https://myapp.com/hooks/office-sim"
                onChange={event => setDeviceEdits(current => ({
                  ...current,
                  [row.device]: { ...edit, url: event.target.value },
                }))} /></label>
              <label>Secret{row.configured
                ? <input type="password" minLength={32} maxLength={256} value={edit.secret}
                  placeholder="Leave blank to keep current · enter new secret to change"
                  onChange={event => setDeviceEdits(current => ({
                    ...current,
                    [row.device]: { ...edit, secret: event.target.value },
                  }))} />
                : <input type="password" required minLength={32} maxLength={256} value={edit.secret}
                  placeholder="At least 32 characters"
                  onChange={event => setDeviceEdits(current => ({
                    ...current,
                    [row.device]: { ...edit, secret: event.target.value },
                  }))} />}</label>
              <label className="check"><input type="checkbox" checked={edit.enabled}
                onChange={event => setDeviceEdits(current => ({
                  ...current,
                  [row.device]: { ...edit, enabled: event.target.checked },
                }))} /> Deliver events</label>
              <div className="row">
                <button type="submit" disabled={busy}>Save for {row.name}</button>
                {row.configured && <button type="button" className="secondary" disabled={busy}
                  onClick={() => setConfirmDeviceWebhook(row.device)}>Use default</button>}
              </div>
            </form>
          </li>
        })}
      </ul>
    </section>}
    <ConfirmDialog open={confirmClear} title="Remove the workspace webhook URL?"
      consequences={['Job events stop being delivered to your endpoint.', 'Per-phone webhooks, if set, keep working.']}
      confirmLabel="Remove webhook" cancelLabel="Keep webhook" busy={busy}
      onConfirm={() => { setConfirmClear(false); void clear() }} onCancel={() => setConfirmClear(false)} />
    <ConfirmDialog open={confirmDeviceWebhook !== null}
      title={`Remove the webhook for ${config?.devices.find(row => row.device === confirmDeviceWebhook)?.name ?? 'this phone'}?`}
      consequences={['Events for this phone will use the default URL.']}
      confirmLabel="Use default" cancelLabel="Keep webhook" busy={busy}
      onConfirm={() => { const device = confirmDeviceWebhook; setConfirmDeviceWebhook(null); if (device) void removeDeviceWebhook(device) }}
      onCancel={() => setConfirmDeviceWebhook(null)} />
  </>
}

function Settings({ api, status, phoneCount, updated, openAdvanced, identity, signOut }: {
  api: Api; status: Status; phoneCount: number
  identity: { kind: 'account'; username: string } | { kind: 'key' }
  signOut: (reason: string) => void
  updated: (status: Status) => void
  openAdvanced: (page: Page) => void
}) {
  const [channelDraft, setChannelDraft] = useState<Partial<Status['services']>>({})
  const [limitDraft, setLimitDraft] = useState<string>()
  const [busy, setBusy] = useState(false)
  const [result, setResult] = useState<{ text: string; error: boolean }>()
  const [accountOpened, setAccountOpened] = useState(false)
  const isAdmin = status.scope === 'admin'
  const choices = { ...status.services, ...channelDraft }
  const limit = limitDraft ?? String(status.limit_per_minute)
  const limitNumber = Number(limit)
  const limitValid = /^\d+$/.test(limit.trim()) && limitNumber >= 1 && limitNumber <= status.limit_max
  const limitChanged = limit.trim() !== String(status.limit_per_minute)
  const dirty = limitChanged || phoneChannels.some(channel => choices[channel] !== status.services[channel])
  const activeCount = phoneChannels.filter(channel => status.services[channel]).length

  const latest = useRef({ api, updated, status })
  latest.current = { api, updated, status }
  const saving = useRef(false)
  const saveSequence = useRef(0)
  useEffect(() => {
    let mounted = true
    let refreshing = false
    const timer = window.setInterval(async () => {
      if (document.hidden || saving.current || refreshing) return
      const sequence = saveSequence.current
      refreshing = true
      try {
        const next = await latest.current.api<Status>('/v1/status')
        if (mounted && sequence === saveSequence.current) latest.current.updated(next)
      } catch { /* Try again on the next visible tick. */ }
      finally { refreshing = false }
    }, 5000)
    return () => { mounted = false; window.clearInterval(timer) }
  }, [])

  function discard() {
    setChannelDraft({})
    setLimitDraft(undefined)
    setResult(undefined)
  }
  async function save(event: FormEvent) {
    event.preventDefault()
    if (!isAdmin || !dirty || !limitValid || saving.current) return
    saving.current = true
    saveSequence.current += 1
    setBusy(true)
    setResult(undefined)
    const body = limitChanged
      ? { ...choices, limit_per_minute: limitNumber === status.limit_default ? null : limitNumber }
      : choices
    try {
      const { limit_per_minute, ...services } = await api<Status['services'] & Pick<Status, 'limit_per_minute'>>('/v1/settings', 'PUT', body)
      latest.current.updated({ ...latest.current.status, services, limit_per_minute })
      discard()
      setResult({ text: 'Settings saved.', error: false })
    } catch (err) { setResult({ text: message(err), error: true }) }
    finally { saving.current = false; setBusy(false) }
  }

  const services = [
    { key: 'sms', page: 'SMS', title: 'SMS', text: 'Send texts and receive replies.' },
    { key: 'voice', page: 'Voice', title: 'Voice', text: 'Place calls and track their status.' },
    { key: 'whatsapp', page: 'WhatsApp', title: 'WhatsApp', text: 'Send messages via your WhatsApp route.' },
  ] as const
  const tools = [
    { page: 'OTP', title: 'OTP', text: 'Send and verify one-time codes.', visible: status.services.sms || status.services.whatsapp },
    { page: 'Campaigns', title: 'Campaigns', text: 'Manage opt-in cloud campaigns.', visible: activeCount > 0 },
    { page: 'Developers', title: 'Integration guide', text: 'Copy API examples for your app.', visible: true },
    { page: 'API keys', title: 'API keys', text: 'Manage access for your app and devices.', visible: true },
  ] as const
  const [section, setSection] = useState('Channels')
  const sections = [
    ['Channels', 'services-title'], ['Sending limits', 'workspace-rate-limit'],
    ['Webhooks & API', 'settings-connections-title'],
    ...(isAdmin ? [['Account & access', 'account-access'], ['Data retention', 'data-retention']] : []),
  ]
  return <div className="workspace-settings settings-dashboard">
    <nav className="panel settings-index" aria-label="Workspace settings">{sections.map(([name, id]) =>
      <button type="button" key={id} aria-current={name === section ? 'location' : undefined} onClick={() => {
        setSection(name)
        const target = document.getElementById(id)
        if (target instanceof HTMLDetailsElement) target.open = true
        target?.scrollIntoView({block:'center'})
        target?.focus({preventScroll:true})
      }}>{name}</button>)}</nav>
    <div className="settings-body">
    <div className="settings-card-grid">
      <form className="workspace-options" aria-labelledby="services-title" onSubmit={save}>
        <section className="panel channel-card"><div className="settings-head settings-channel-head">
          <div>
            <h2 tabIndex={-1} id="services-title">Workspace channels</h2>
            <p className="muted">Choose which channels your connected phones can use.</p>
          </div>
          <span className="settings-count">{activeCount} of 3 active</span>
        </div>
        <div className="service-list">
          {services.map(item => {
            const enabled = choices[item.key]
            return <label key={item.key} className={`service-row${enabled ? ' is-on' : ''}`}>
              <span className="tool-tile"><Icon as={pageIcon(item.page)} /></span>
              <span className="service-copy">
                <strong>{item.title}</strong>
                <span className="muted" id={`settings-${item.key}-description`}>{item.text}</span>
              </span>
              <span className="settings-switch-group">
                <input type="checkbox" role="switch" className="switch" checked={enabled} disabled={busy || !isAdmin}
                  aria-label={`${item.title} enabled`} aria-describedby={`settings-${item.key}-description`}
                  onChange={event => {
                    const checked = event.target.checked
                    setResult(undefined)
                    setChannelDraft(current => {
                      const next = { ...current }
                      if (checked === status.services[item.key]) delete next[item.key]
                      else next[item.key] = checked
                      return next
                    })
                  }} />
                <span className="service-state" aria-hidden="true">{enabled ? 'Active' : 'Paused'}</span>
              </span>
            </label>
          })}
        </div>
        </section>
        <div className="panel limit-card">
          <div className="limit-row">
            <span className="tool-tile"><Icon as={icons.gauge} /></span>
            <div className="service-copy">
              <strong><label htmlFor="workspace-rate-limit">Sending limit</label></strong>
              <span className="muted" id="limit-help">Shared across channels. Android caps each phone at {status.phone_sms_ceiling} SMS/min.</span>
            </div>
            <span className="limit-field">
              <input id="workspace-rate-limit" type="number" inputMode="numeric" min={1} max={status.limit_max} step={1} value={limit}
                disabled={busy || !isAdmin} aria-label="Requests per minute" aria-describedby="limit-help limit-meta"
                aria-invalid={!limitValid} onChange={event => {
                  setResult(undefined)
                  setLimitDraft(event.target.value === String(status.limit_per_minute) ? undefined : event.target.value)
                }} />
              <span className="muted">/ min</span>
            </span>
          </div>
          <div className="limit-meta" id="limit-meta">
            <span><strong>{status.limit_used} / {status.limit_per_minute}</strong> used this minute</span>
            {limit.trim() !== String(status.limit_default) && isAdmin &&
              <button type="button" className="text-button" disabled={busy}
                onClick={() => { setLimitDraft(String(status.limit_default)); setResult(undefined) }}>Reset to server default ({status.limit_default})</button>}
            {!limitValid && <span className="limit-error" role="alert">Enter a whole number from 1 to {status.limit_max}.</span>}
          </div>
        </div>
        {(dirty || busy || result) && <div className="settings-foot">
          <div className="settings-feedback">
            {result ? <Notice error={result.error}>{result.text}</Notice> : <span role="status" className={dirty ? 'unsaved' : 'muted'}>
              {!isAdmin ? 'Read only. Admin access is required to make changes.'
                : busy ? 'Saving changes…' : dirty ? 'Unsaved changes' : 'Changes apply after you save.'}
            </span>}
          </div>
          {isAdmin && <div className="settings-actions">
            {dirty && <button type="button" className="secondary" disabled={busy} onClick={discard}>Discard</button>}
            <button type="submit" disabled={busy || !dirty || !limitValid}>
              <Icon as={icons.check} size={16} />Save settings</button>
          </div>}
        </div>}
      </form>

      <section className="panel settings-panel settings-connections" aria-labelledby="settings-connections-title">
        <div className="settings-head">
          <h2 tabIndex={-1} id="settings-connections-title">Webhooks &amp; API</h2>
          {isAdmin && <button className="secondary" onClick={() => openAdvanced('API keys')}>API keys</button>}
        </div>
        <p className="muted">Integrate with your applications.</p>
        {isAdmin && <button className="secondary" onClick={() => openAdvanced('Webhooks')}>Webhooks</button>}
      </section>
    </div>

    {isAdmin && <section id="data-retention" tabIndex={-1} className="panel" aria-label="Data retention">
        <h2>Data retention</h2>
        <dl className="kv" style={{ marginTop: 10 }}>
          <dt>Message text</dt><dd>30 days (<code>HTTPPHONE_MESSAGE_TEXT_DAYS</code>; 0 = clear as soon as a job finishes)</dd>
          <dt>OTP codes</dt><dd>Never stored</dd>
          <dt>Inbound messages</dt><dd>7 days</dd>
          <dt>Activity records</dt><dd>30 days</dd>
          <dt>Media URLs</dt><dd>1 hour</dd>
        </dl>
      </section>}
    {isAdmin && <>
      <details className="panel settings-disclosure">
        <summary>
          <span className="tool-tile"><Icon as={pageIcon('Developers')} /></span>
          <span className="service-copy"><strong>Developer &amp; testing tools</strong>
            <span className="muted">API keys, code examples, OTP and campaigns.</span></span>
          <Icon as={icons.chevron} className="settings-chevron" />
        </summary>
                <div className="settings-connection-list">
          <div className="settings-connection">
            <span className="tool-tile"><Icon as={Smartphone} /></span>
            <div>
              <h3>{phoneCount > 1 ? 'Android phones' : 'Android phone'}</h3>
              <p className="muted">{phoneCount ? `${phoneCount} paired` : 'No phone paired'}</p>
              {(phoneCount > 0 || isAdmin) && <button type="button" className="text-button" onClick={() => openAdvanced('Phone gateway')}>
                {phoneCount > 1 ? 'Manage phones' : phoneCount === 1 ? 'Manage phone' : 'Connect a phone'}
                <Icon as={icons.chevron} size={14} />
              </button>}
            </div>
          </div>
          {isAdmin && <>
            <div className="settings-connection">
              <span className="tool-tile"><Icon as={pageIcon('Webhooks')} /></span>
              <div>
                <h3>Webhooks</h3>
                <p className="muted">{status.webhook_enabled ? 'Workspace webhook enabled' : 'Workspace webhook off'}</p>
                <button type="button" className="text-button" onClick={() => openAdvanced('Webhooks')}>
                  Manage webhooks <Icon as={icons.chevron} size={14} />
                </button>
              </div>
            </div>
            <div className="settings-connection">
              <span className="tool-tile"><Icon as={pageIcon('Integrations')} /></span>
              <div>
                <h3>Developer integrations</h3>
                <p className="muted">Configure API keys, webhooks, and phone routes.</p>
                <button type="button" className="text-button" onClick={() => openAdvanced('Integrations')}>
                  View integrations <Icon as={icons.chevron} size={14} />
                </button>
              </div>
            </div>
          </>}
        </div>

        {isAdmin && <div className="row">
          <button type="button" className="secondary" disabled={busy} onClick={() => {
            setChannelDraft({ sms: true, voice: false, whatsapp: false }); setResult(undefined)
          }}>SMS only</button>
          <button type="button" className="secondary" disabled={busy} onClick={() => {
            setChannelDraft({ sms: false, voice: true, whatsapp: false }); setResult(undefined)
          }}>Calls only</button>
        </div>}

        <div className="tool-grid">
          {tools.filter(item => item.visible).map(item => <button type="button" key={item.page} className="tool-card" onClick={() => openAdvanced(item.page)}>
            <span className="tool-tile"><Icon as={pageIcon(item.page)} /></span>
            <span className="service-copy"><strong>{item.title}</strong><span className="muted">{item.text}</span></span>
            <Icon as={icons.chevron} size={16} className="tool-go" />
          </button>)}
        </div>
      </details>
      <details id="account-access" tabIndex={-1} className="panel settings-disclosure" onToggle={event => {
        if (event.currentTarget.open) setAccountOpened(true)
      }}>
        <summary>
          <span className="tool-tile"><Icon as={pageIcon('API keys')} /></span>
          <span className="service-copy"><strong>Account &amp; sign-in</strong>
            <span className="muted">{identity.kind === 'account' ? 'Password, passkeys and signed-in browsers.' : 'Set up a username and password instead of using an access key.'}</span></span>
          <Icon as={icons.chevron} className="settings-chevron" />
        </summary>
        {accountOpened && <AccountPanel api={api} identity={identity} onSignedOut={signOut} />}
      </details>

      <section className="panel" aria-label="Danger zone">
        <h2>Danger zone</h2>
        <p className="muted small">Removing a phone stops its jobs and unpairs it.</p>
        <button type="button" className="danger" style={{ marginTop: 10 }} onClick={() => openAdvanced('Phone gateway')}>Manage phones…</button>
      </section>
    </>}
  </div></div>
}

function Keys({ api, phones, focusDevice }: { api: Api; phones: PhoneInfo[]; focusDevice?: string }) {
  const [keys, setKeys] = useState<ApiKey[]>()
  const [name, setName] = useState('')
  const [scope, setScope] = useState('dispatch')
  const [device, setDevice] = useState('')
  const [secret, setSecret] = useState('')
  const [secretNote, setSecretNote] = useState('')
  const [copied, setCopied] = useState(false)
  const [selected, setSelected] = useState<ApiKey>()
  const [editName, setEditName] = useState('')
  const [editScope, setEditScope] = useState('dispatch')
  const [editDevice, setEditDevice] = useState('')
  const [query, setQuery] = useState('')
  const [scopeFilter, setScopeFilter] = useState('')
  const [deviceFilter, setDeviceFilter] = useState('')
  const [page, setPage] = useState(0)
  const [mode, setMode] = useState<'list' | 'create' | 'manage' | 'secret'>('list')
  const keyInput = useRef<HTMLInputElement>(null)
  const [error, setError] = useState('')
  const [info, setInfo] = useState('')
  const [busy, setBusy] = useState(false)
  const [confirmKey, setConfirmKey] = useState<'rotate' | 'revoke' | null>(null)
  const pageSize = 8
  const refresh = useCallback(async () => {
    const next = await api<ApiKey[]>('/v1/api-keys')
    setKeys(next)
    return next
  }, [api])
  useEffect(() => { void refresh().catch(err => setError(message(err))) }, [refresh])
  const selectedScope = keyScopes.find(item => item.value === scope) ?? keyScopes[0]
  const editTip = keyScopes.find(item => item.value === editScope)?.tip

  const phoneName = (id: string) => phones.find(item => item.id === id)?.name ?? (id ? 'Removed phone' : '')

  const visible = useMemo(() => {
    const needle = query.trim().toLowerCase()
    return (keys ?? []).filter(key => {
      if (scopeFilter && key.scope !== scopeFilter) return false
      if (deviceFilter === '__any__' && !key.device) return false
      if (deviceFilter && deviceFilter !== '__any__' && key.device !== deviceFilter) return false
      if (!needle) return true
      return key.name.toLowerCase().includes(needle) || key.id.toLowerCase().includes(needle)
        || scopeLabel(key.scope).toLowerCase().includes(needle)
        || phoneName(key.device || '').toLowerCase().includes(needle)
    })
  }, [keys, query, scopeFilter, deviceFilter, phones])

  const pageRows = visible.slice(page * pageSize, page * pageSize + pageSize)
  const hasNext = visible.length > (page + 1) * pageSize

  useEffect(() => { setPage(0) }, [query, scopeFilter, deviceFilter])

  async function mutate(work: () => Promise<unknown>, success = '') {
    setBusy(true)
    setError('')
    setInfo('')
    try {
      await work()
      await refresh()
      if (success) setInfo(success)
    } catch (err) {
      setError(message(err))
    } finally {
      setBusy(false)
    }
  }

  useEffect(() => {
    if (focusDevice) {
      setDeviceFilter(focusDevice)
      setDevice(focusDevice)
    }
  }, [focusDevice])

  function openCreate() {
    setError('')
    setName('')
    setScope('dispatch')
    setDevice(focusDevice || '')
    setSecret('')
    setCopied(false)
    setSelected(undefined)
    setMode('create')
  }

  function openManage(key: ApiKey) {
    setError('')
    setSelected(key)
    setEditName(key.name)
    setEditScope(key.scope)
    setEditDevice(key.device || '')
    setMode('manage')
  }

  function closeSheets() {
    setError('')
    setMode('list')
    setSelected(undefined)
    setSecret('')
    setSecretNote('')
    setCopied(false)
  }

  async function showSecret(key: ApiKey) {
    setError('')
    setBusy(true)
    try {
      const { token } = await api<{ token: string }>(`/v1/api-keys/${key.id}/reveal`, 'POST')
      setSecret(token)
      setSecretNote('Copy this secret into your server configuration. Keep it private.')
      setCopied(false)
      setMode('secret')
    } catch (err) { setError(message(err)) }
    finally { setBusy(false) }
  }

  return <>
    {mode === 'list' && error && <Notice error>{error}</Notice>}
    {info && <Notice>{info}</Notice>}

    <section className="console keys-console" aria-label="Workspace keys">
      <div className="console-head">
        <h2>Your keys</h2>
        <div className="row keys-actions">
          <button type="button" className="secondary" onClick={() => void refresh().catch(err => setError(message(err)))}>
            <Icon as={icons.refresh} size={16} />Refresh</button>
          <button type="button" onClick={openCreate}><Icon as={icons.add} size={16} />Create key</button>
        </div>
      </div>

      {Boolean(keys?.length) && <form className="keys-filters" onSubmit={event => event.preventDefault()}>
        <label className="keys-search">Search
          <FieldIcon><input value={query} placeholder="Search by name" onChange={event => setQuery(event.target.value)} /></FieldIcon>
        </label>
        <label>Scope
          <select value={scopeFilter} onChange={event => setScopeFilter(event.target.value)}>
            <option value="">Any scope</option>
            {keyScopes.map(item => <option key={item.value} value={item.value}>{item.label}</option>)}
          </select>
        </label>
        {phones.length > 0 && <label>Phone
          <select value={deviceFilter} onChange={event => setDeviceFilter(event.target.value)}>
            <option value="">Any phone binding</option>
            <option value="__any__">Bound to a phone</option>
            {phones.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
          </select>
        </label>}
        {(query || scopeFilter || deviceFilter) && <button type="button" className="secondary" onClick={() => {
          setQuery(''); setScopeFilter(''); setDeviceFilter('')
        }}>
          <Icon as={icons.close} size={14} />Clear</button>}
      </form>}

      <div className="console-body">
        {!keys && !error && <p className="empty-state loading" role="status">Loading keys…</p>}
        {keys && visible.length === 0 && ((keys.length === 0 || (focusDevice && !keys.some(key => key.device === focusDevice)))
          ? <EmptyState icon={icons.key} title={focusDevice ? 'No keys for this phone' : 'No API keys yet'}>
            Your app needs a key to call the API.
            <button type="button" className="empty-action" onClick={openCreate}><Icon as={icons.add} size={16} />Create your first key</button>
          </EmptyState>
          : <EmptyState icon={icons.search} title="No keys match these filters">Clear the search or scope filter.</EmptyState>)}

        {pageRows.length > 0 && <>
          <ul className="key-cards">
            {pageRows.map(key => <li key={key.id}>
              <button type="button" className="key-card" onClick={() => openManage(key)}>
                <span className="key-card-top">
                  <strong>{key.name}</strong>
                  <State value={scopeLabel(key.scope)} />
                </span>
                <span className="key-card-meta muted">
                  <span>ID <code>{key.id.slice(0, 8)}</code></span>
                  {key.device && <span>Phone {phoneName(key.device)}</span>}
                  <span>{date(key.created)}</span>
                </span>
                <span className="key-card-cta">Manage<Icon as={icons.chevron} size={16} /></span>
              </button>
            </li>)}
          </ul>
          <div className="scroll key-table-wrap" role="region" aria-label="API keys table">
            <table className="data-grid key-table">
              <thead>
                <tr>
                  <th scope="col">Name</th>
                  <th scope="col">Scope</th>
                  <th scope="col">Phone</th>
                  <th scope="col">Created</th>
                  <th scope="col">ID</th>
                  <th scope="col"><span className="sr-only">Actions</span></th>
                </tr>
              </thead>
              <tbody>
                {pageRows.map(key => <tr key={key.id}>
                  <td><strong>{key.name}</strong></td>
                  <td><State value={scopeLabel(key.scope)} /></td>
                  <td>{key.device ? phoneName(key.device) : '—'}</td>
                  <td>{date(key.created)}</td>
                  <td><code>{key.id.slice(0, 8)}</code></td>
                  <td><button type="button" className="secondary" onClick={() => openManage(key)}>
                    <Icon as={icons.manage} size={16} />Manage</button></td>
                </tr>)}
              </tbody>
            </table>
          </div>
        </>}
      </div>

      {(visible.length > pageSize || page > 0) && <div className="console-foot">
        <p className="foot-meta" role="status">
          Showing {page * pageSize + 1}–{page * pageSize + pageRows.length} of {visible.length}
        </p>
        <Pager label="Keys pagination" page={page + 1} hasNext={hasNext}
          pageCount={Math.max(1, Math.ceil(visible.length / pageSize))} onPage={target => setPage(target - 1)} />
      </div>}
    </section>

    <details className="panel key-guide">
      <summary>How to use an API key</summary>
      <ol className="setup-steps">
        <li>Choose <strong>Create key</strong>, pick a scope, and copy the secret. When encryption is configured, you can copy it again from <strong>Manage → View secret</strong>.</li>
        <li>Put the secret on your server as <code>HTTPPHONE_API_KEY</code>.</li>
        <li>Optional: bind a key to one <strong>device</strong> so handset jobs always use that phone.</li>
        <li>Pass <code>device</code> on sends when the key is not bound — copy IDs from Phone gateway.</li>
      </ol>
    </details>

    {mode === 'create' && <div className="sheet-backdrop" role="presentation" onClick={event => {
      if (event.target === event.currentTarget) closeSheets()
    }}>
      <div className="sheet" role="dialog" aria-modal="true" aria-labelledby="create-key-title">
        <div className="sheet-head">
          <h2 id="create-key-title">Create key</h2>
          <button type="button" className="secondary icon-only" aria-label="Close" onClick={closeSheets}>
            <Icon as={icons.close} size={18} /></button>
        </div>
        {error && <Notice error>{error}</Notice>}
        <form onSubmit={event => {
          event.preventDefault()
          void mutate(async () => {
            const key = await api<ApiKey & { token: string }>('/v1/api-keys', 'POST', {
              name: name.trim(), scope, device: device || null,
            })
            setSecret(key.token)
            setSecretNote(key.secret_recoverable ? 'You can copy this secret again from Manage key.'
              : 'Copy this secret now — it is not saved.')
            setCopied(false)
            setName('')
            setSelected(key)
            setMode('secret')
          })
        }}>
          <label>Name<input value={name} required maxLength={60} placeholder="e.g. Backend production"
            onChange={event => setName(event.target.value)} autoFocus /></label>
          <label>Scope<ScopeSelect value={scope} onChange={setScope} /></label>
          {phones.length > 0 && <label>Lock to phone (optional)
            <select value={device} onChange={event => setDevice(event.target.value)}>
              <option value="">Any phone (pass device on each send)</option>
              {phones.map(item => <option key={item.id} value={item.id}>{item.name}{item.online ? '' : ' · offline'}</option>)}
            </select>
          </label>}
          <p className="muted scope-tip">{selectedScope.tip}</p>
          <button disabled={busy || !name.trim()}><Icon as={icons.add} size={16} />{busy ? 'Creating…' : 'Create key'}</button>
        </form>
      </div>
    </div>}

    {mode === 'manage' && selected && <div className="sheet-backdrop popup-backdrop" role="presentation" onClick={event => {
      if (!busy && event.target === event.currentTarget) closeSheets()
    }}>
      <div className="sheet popup" role="dialog" aria-modal="true" aria-labelledby="manage-key-title">
        <div className="sheet-head">
          <h2 id="manage-key-title">Manage key</h2>
          <button type="button" className="secondary icon-only" aria-label="Close" disabled={busy} onClick={closeSheets}>
            <Icon as={icons.close} size={18} /></button>
        </div>
        <dl className="key-meta">
          <div><dt>ID</dt><dd><code>{selected.id}</code></dd></div>
          <div><dt>Created</dt><dd>{date(selected.created)}</dd></div>
        </dl>
        {error && <Notice error>{error}</Notice>}
        {selected.secret_recoverable
          ? <button type="button" className="secondary" disabled={busy} onClick={() => void showSecret(selected)}>
            <Icon as={icons.key} size={16} />View secret
          </button>
          : <p className="muted">No recoverable copy — rotate the key for a new secret.</p>}
        <form onSubmit={event => {
          event.preventDefault()
          void mutate(async () => {
            const updated = await api<ApiKey>(`/v1/api-keys/${selected.id}`, 'PUT', {
              name: editName.trim(), scope: editScope, device: editDevice || null,
            })
            setSelected(updated)
          }, 'Key updated.')
        }}>
          <label>Name<input value={editName} required maxLength={60} onChange={event => setEditName(event.target.value)} /></label>
          <label>Scope<ScopeSelect value={editScope} onChange={setEditScope} /></label>
          {phones.length > 0 && <label>Lock to phone
            <select value={editDevice} onChange={event => setEditDevice(event.target.value)}>
              <option value="">Any phone</option>
              {phones.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
            </select>
          </label>}
          {editTip && <p className="muted scope-tip">{editTip}</p>}
          <div className="sheet-actions">
            <button type="submit" disabled={busy || !editName.trim()
              || (editName.trim() === selected.name && editScope === selected.scope
                && (editDevice || '') === (selected.device || ''))}><Icon as={icons.check} size={16} />Save</button>
            <button type="button" className="secondary" disabled={busy} onClick={() => setConfirmKey('rotate')}><Icon as={icons.rotate} size={16} />Rotate secret</button>
            <button type="button" className="danger" disabled={busy} onClick={() => setConfirmKey('revoke')}><Icon as={icons.trash} size={16} />Revoke</button>
          </div>
        </form>
      </div>
    </div>}

    {mode === 'secret' && secret && <div className="sheet-backdrop" role="presentation">
      <div className="sheet" role="dialog" aria-modal="true" aria-labelledby="secret-title">
        <div className="sheet-head">
          <h2 id="secret-title">Copy your secret</h2>
        </div>
        <Notice>{secretNote}</Notice>
        {error && <Notice error>{error}</Notice>}
        <label>Secret<input ref={keyInput} readOnly value={secret} autoComplete="off" spellCheck={false} onFocus={event => event.target.select()} /></label>
        <div className="sheet-actions">
          <button type="button" onClick={async () => {
            try { await navigator.clipboard.writeText(secret); setCopied(true) }
            catch { keyInput.current?.focus(); keyInput.current?.select() }
          }}><Icon as={copied ? icons.check : icons.copy} size={16} />{copied ? 'Copied' : 'Copy secret'}</button>
          <button type="button" className="secondary" onClick={closeSheets}>Done</button>
        </div>
      </div>
    </div>}
    <ConfirmDialog open={confirmKey === 'rotate'} title={`Rotate secret for “${selected?.name ?? ''}”?`}
      consequences={['The old secret stops working immediately.', 'Any app using the old secret starts failing with 401 until it is updated.', 'The new secret is shown once.']}
      confirmLabel="Rotate secret" cancelLabel="Keep secret" busy={busy}
      onConfirm={() => { setConfirmKey(null); if (selected) void mutate(async () => {
        const rotated = await api<ApiKey & { token: string }>(`/v1/api-keys/${selected.id}/rotate`, 'POST')
        setSelected(rotated)
        setSecret(rotated.token)
        setSecretNote(rotated.secret_recoverable ? 'Copy the new secret. You can open it again from Manage key.' : 'Copy the new secret now — it is not saved.')
        setCopied(false)
        setMode('secret')
      }) }} onCancel={() => setConfirmKey(null)} />
    <ConfirmDialog open={confirmKey === 'revoke'} title={`Revoke “${selected?.name ?? ''}”?`}
      consequences={['This cannot be undone.', 'Any app still using this key starts failing with 401.', 'The revocation is written to the audit log.']}
      confirmLabel="Revoke key" cancelLabel="Keep key" busy={busy}
      onConfirm={() => { setConfirmKey(null); if (selected) void mutate(async () => {
        await api(`/v1/api-keys/${selected.id}`, 'DELETE')
        closeSheets()
      }, 'Key revoked.') }} onCancel={() => setConfirmKey(null)} />
  </>
}

createRoot(document.getElementById('root')!).render(<App />)
