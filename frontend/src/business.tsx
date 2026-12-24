import { useCallback, useEffect, useState } from 'react'
import type { FormEvent, ReactNode } from 'react'
import { ApiError, label } from './api'
import type { Api, Channel, Status } from './api'
import { Pager } from './Pager'
import { ConfirmDialog } from './components/ConfirmDialog'
import { WhatsAppPhoneRequirements } from './ui'

const phonePattern = '\\+[1-9][0-9]{7,14}'
const phone = /^\+[1-9][0-9]{7,14}$/
const errorText = (error: unknown) => error instanceof Error ? error.message : 'Request failed'
const key = () => Array.from(crypto.getRandomValues(new Uint8Array(18)),
  byte => byte.toString(16).padStart(2, '0')).join('')

function Card({ title, children }: { title: string; children: ReactNode }) {
  return <section className="panel"><h2>{title}</h2>{children}</section>
}

type Challenge = { id: string; expires: number; state: string; provider: string; delivery_status: string }
type Verification = { verified: boolean }

const isWhatsAppOTP = (provider: string) => provider === 'handset_whatsapp'

export function OTPPage({ api, status, retries, paired }: { api: Api; status: Status; retries: Map<string, string>; paired: boolean }) {
  const [recipient, setRecipient] = useState('')
  const [purpose, setPurpose] = useState('login')
  const [provider, setProvider] = useState<'handset' | 'handset_whatsapp'>('handset')
  const [challenge, setChallenge] = useState<Challenge>()
  const [code, setCode] = useState('')
  const [confirmOtp, setConfirmOtp] = useState(false)
  const [busy, setBusy] = useState(false)
  const [feedback, setFeedback] = useState('')
  const [error, setError] = useState('')
  const id = challenge?.id
  const state = challenge?.state
  useEffect(() => {
    if (!id || state !== 'pending') return
    const timer = window.setInterval(() => {
      if (!document.hidden) void api<Challenge>(`/v1/otp/${id}`).then(result =>
        setChallenge(current => current?.id === result.id && current.state === 'pending' ? result : current))
        .catch(err => setError(errorText(err)))
    }, 2500)
    return () => window.clearInterval(timer)
  }, [api, id, state])

  async function submitOtp() {
    const body = { recipient, purpose, provider }
    const fingerprint = JSON.stringify(['otp', body])
    const previous = retries.get(fingerprint)
    setError(''); setFeedback(''); setBusy(true)
    try {
      const reference = previous ?? key()
      retries.set(fingerprint, reference)
      const result = await api<Challenge>('/v1/otp', 'POST', body, reference)
      retries.delete(fingerprint)
      setCode('')
      setChallenge(result)
    } catch (err) {
      if (err instanceof ApiError && err.status < 500) retries.delete(fingerprint)
      setError(errorText(err))
    } finally { setBusy(false) }
  }

  function issue(event: FormEvent) {
    event.preventDefault()
    const body = { recipient, purpose, provider }
    const fingerprint = JSON.stringify(['otp', body])
    if (!retries.has(fingerprint)) {
      setConfirmOtp(true)
      return
    }
    void submitOtp()
  }

  async function verify(event: FormEvent) {
    event.preventDefault()
    if (!id) return
    setError(''); setFeedback(''); setBusy(true)
    try {
      const result = await api<Verification>(`/v1/otp/${id}/verify`, 'POST', { code })
      setFeedback(result.verified ? 'Phone verified.' : 'Incorrect code.')
      setChallenge(await api<Challenge>(`/v1/otp/${id}`))
      setCode('')
    } catch (err) { setError(errorText(err)) }
    finally { setBusy(false) }
  }

  return <>
    {error && <p className="notice error" role="alert">{error}</p>}
    {feedback && <p className="notice" role="status">{feedback}</p>}
    {((isWhatsAppOTP(provider) && !status.services.whatsapp) || (!isWhatsAppOTP(provider) && !status.services.sms)) &&
      <p className="notice">This channel is paused in Settings. Existing challenges can still be checked.</p>}
    <div className="split">
      <Card title="Send an OTP">
        <form onSubmit={issue}>
          <fieldset className="mode-fieldset">
            <legend className="metric-label">Route</legend>
            <div className="seg" role="radiogroup" aria-label="OTP delivery route">
              <label><input type="radio" name="otp-mode" checked={provider === 'handset'}
                disabled={!paired}
                onChange={() => setProvider('handset')} /> SMS via phone</label>
              <label><input type="radio" name="otp-mode" checked={provider === 'handset_whatsapp'}
                disabled={!paired}
                onChange={() => setProvider('handset_whatsapp')} /> WhatsApp via phone (testing)</label>
            </div>
          </fieldset>
          {!paired && <p className="notice">Pair an Android phone in Phones before sending an OTP.</p>}
          {provider === 'handset_whatsapp' && <WhatsAppPhoneRequirements />}
          <label>Recipient<input type="tel" required pattern={phonePattern} value={recipient}
            onChange={event => setRecipient(event.target.value)} placeholder="+919876543210" /></label>
          <label>Purpose<input required maxLength={60} pattern={String.raw`[A-Za-z0-9._\-]+`} value={purpose} onChange={event => setPurpose(event.target.value)} /></label>
          <button disabled={busy || (isWhatsAppOTP(provider) ? !status.services.whatsapp : !status.services.sms)}>
            Request code</button>
        </form>
      </Card>
      <Card title="Verify a code">
        {challenge ? <>
          <p className="notice" role="status">Delivery {label(challenge.delivery_status)} · Challenge {label(challenge.state)}</p>
          <form onSubmit={verify}>
            <label>Six-digit code<input required pattern="[0-9]{6}" inputMode="numeric" autoComplete="one-time-code"
              maxLength={6} value={code} onChange={event => setCode(event.target.value)} /></label>
            <button disabled={busy || challenge.state !== 'pending' ||
              !['provider_accepted', 'sent', 'delivered'].includes(challenge.delivery_status)}>Verify code</button>
          </form>
        </> : <p className="muted">Request a code to start.</p>}
      </Card>
    </div>
    <ConfirmDialog
      open={confirmOtp}
      title={`Send an OTP to ${recipient}?`}
      consequences={['Sends a live verification message through your paired phone.']}
      confirmLabel="Send OTP"
      cancelLabel="Cancel"
      busy={busy}
      onConfirm={() => { setConfirmOtp(false); void submitOtp() }}
      onCancel={() => setConfirmOtp(false)}
    />
  </>
}

type Campaign = {
  id: string; name: string; channel: Channel; provider: string; recipients: string[];
  state: string; totals: Record<string, number>
  deliveries?: { id: string; recipient: string; status: string }[]
}
type Permission = { recipient: string; channel: Channel; allowed: number; evidence: string }

export function CampaignPage({ api }: { api: Api }) {
  const [name, setName] = useState('')
  const [channel, setChannel] = useState<Channel>('sms')
  const [numbers, setNumbers] = useState('')
  const [text, setText] = useState('')
  const [campaigns, setCampaigns] = useState<Campaign[]>([])
  const [page, setPage] = useState(0)
  const [selected, setSelected] = useState<Campaign>()
  const [recipient, setRecipient] = useState('')
  const [permissionChannel, setPermissionChannel] = useState<Channel>('sms')
  const [proof, setProof] = useState('')
  const [permissions, setPermissions] = useState<Permission[]>([])
  const [permissionPage, setPermissionPage] = useState(0)
  const [busy, setBusy] = useState(false)
  const [feedback, setFeedback] = useState('')
  const [error, setError] = useState('')

  const refresh = useCallback(async () => {
    const [campaignList, permissionsList] = await Promise.all([
      api<Campaign[]>(`/v1/campaigns?limit=11&offset=${page * 10}`),
      api<Permission[]>(`/v1/marketing-consent?limit=11&offset=${permissionPage * 10}`),
    ])
    setCampaigns(campaignList)
    setPermissions(permissionsList)
  }, [api, page, permissionPage])

  useEffect(() => { void refresh().catch(err => setError(errorText(err))) }, [refresh])

  async function run(action: () => Promise<unknown>, note: string) {
    setError(''); setFeedback(''); setBusy(true)
    try { await action(); setFeedback(note); await refresh() }
    catch (err) { setError(errorText(err)) }
    finally { setBusy(false) }
  }

  function create(event: FormEvent) {
    event.preventDefault()
    const recipients = [...new Set(numbers.split(/[\s,;]+/).filter(Boolean))]
    if (!recipients.length || recipients.length > 100 || recipients.some(number => !phone.test(number))) {
      setError('Enter 1–100 valid international phone numbers.')
      return
    }
    void run(async () => {
      await api('/v1/campaigns', 'POST', { name, text, channel, provider: 'handset', recipients })
      setName(''); setText(''); setNumbers(''); setPage(0)
    }, 'Draft created.')
  }

  function permission(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const submitter = (event.nativeEvent as SubmitEvent).submitter
    const allowed = submitter?.getAttribute('value') !== 'opt-out'
    void run(() => api('/v1/marketing-consent', 'PUT', {
      recipient, channel: permissionChannel, allowed, evidence: proof,
    }), allowed ? 'Opt-in saved.' : 'Opt-out saved.')
  }

  async function details(campaign: Campaign) {
    try { setSelected(await api<Campaign>(`/v1/campaigns/${campaign.id}`)) }
    catch (err) { setError(errorText(err)) }
  }

  function changeCampaign(campaign: Campaign, action: 'launch' | 'stop') {
    void run(() => api(`/v1/campaigns/${campaign.id}/${action}`, 'POST'),
      action === 'launch' ? 'Campaign queued.' : 'Remaining queued requests stopped.')
  }

  return <>
    {error && <p className="notice error" role="alert">{error}</p>}
    {feedback && <p className="notice" role="status">{feedback}</p>}
    <div className="split">
      <Card title="Campaign draft">
        <form onSubmit={create}>
          <label>Name<input required maxLength={80} value={name} onChange={event => setName(event.target.value)} /></label>
          <label>Campaign channel<select value={channel} onChange={event => setChannel(event.target.value as Channel)}>
            <option value="sms">SMS</option><option value="voice">Voice</option><option value="whatsapp">WhatsApp</option></select></label>
          <p className="muted">Campaigns send through your paired phone.</p>
          <label>Recipients<textarea required placeholder="One international number per line" maxLength={2200}
            value={numbers} onChange={event => setNumbers(event.target.value)} /></label>
          <label>Campaign text<textarea required maxLength={1200} value={text}
            onChange={event => setText(event.target.value)} /></label>
          <button disabled={busy}>Create draft</button>
        </form>
      </Card>
      <Card title="Marketing permission">
        <form onSubmit={permission}>
          <label>Recipient<input type="tel" pattern={phonePattern} required value={recipient} onChange={event => setRecipient(event.target.value)} /></label>
          <label>Permission channel<select value={permissionChannel} onChange={event => setPermissionChannel(event.target.value as Channel)}>
            <option value="sms">SMS</option><option value="voice">Voice</option><option value="whatsapp">WhatsApp</option></select></label>
          <label>Consent or opt-out reference<input required maxLength={400} value={proof} onChange={event => setProof(event.target.value)} /></label>
          <div className="row"><button disabled={busy}>Save opt-in</button>
            <button className="secondary" value="opt-out" disabled={busy}>Save opt-out</button></div>
        </form>
        {!!permissions.length && <ul className="key-list">{permissions.slice(0, 10).map(item =>
          <li key={`${item.channel}/${item.recipient}`}><span>{item.recipient} · {label(item.channel)} · {item.allowed ? 'Opted in' : 'Opted out'}</span>
            <button className="secondary" onClick={() => {
              setRecipient(item.recipient); setPermissionChannel(item.channel); setProof(item.evidence)
            }}>Select</button></li>)}</ul>}
        <ListPager label="Permissions pagination" page={permissionPage} setPage={setPermissionPage} next={permissions.length > 10} />
      </Card>
    </div>
    <Card title="Campaign activity">
      <button className="secondary" onClick={() => void refresh().catch(err => setError(errorText(err)))}>Refresh campaigns</button>
      {!campaigns.length && <p className="muted">No campaigns on this page.</p>}
      <ul className="key-list">{campaigns.slice(0, 10).map(campaign =>
        <li key={campaign.id}><span><strong>{campaign.name}</strong> · {label(campaign.channel)} · {label(campaign.provider)}<br />
          <span className="muted">{label(campaign.state)} · {campaign.recipients.length} recipients
            {Object.entries(campaign.totals).map(([name, count]) => ` · ${count} ${label(name).toLowerCase()}`)}</span></span>
          <div className="row">{campaign.state === 'draft' && campaign.provider === 'handset' && <button disabled={busy} onClick={() => changeCampaign(campaign, 'launch')}>Launch</button>}
            <button className="secondary" onClick={() => void details(campaign)}>View recipients</button>
            {campaign.state !== 'stopped' && <button className="secondary" disabled={busy} onClick={() => changeCampaign(campaign, 'stop')}>Stop</button>}</div>
        </li>)}</ul>
      <ListPager label="Campaigns pagination" page={page} setPage={setPage} next={campaigns.length > 10} />
    </Card>
    {selected && <Card title={`Recipients · ${selected.name}`}>
      <div className="row"><button className="secondary" onClick={() => void details(selected)}>Refresh recipients</button>
        <button className="text-button" onClick={() => setSelected(undefined)}>Close recipients</button></div>
      <ul className="key-list">{selected.deliveries?.length ? selected.deliveries.map(item =>
        <li key={item.id}><span>{item.recipient}</span><span className="state">{label(item.status)}</span></li>)
        : selected.recipients.map(number => <li key={number}>{number}</li>)}</ul>
    </Card>}
  </>
}

function ListPager({ label: name, page, setPage, next }: { label: string; page: number; setPage: (value: number) => void; next: boolean }) {
  if (!page && !next) return null
  return <div className="pagination">
    <Pager label={name} page={page + 1} hasNext={next} onPage={target => setPage(target - 1)} />
  </div>
}
