import { useEffect, useMemo, useState, type FormEvent, type ReactElement } from 'react'
import { ApiError } from '../api'
import type { Api, Channel, Job, Status } from '../api'
import { ConfirmDialog } from '../components/ConfirmDialog'
import type { SendPrefill } from '../components/JobDrawer'
import type { AppRoute } from '../components/ProviderPicker'
import { StatusPill } from '../components/StatusPill'

export type SendPhone = {
  id: string
  name: string
  online: boolean
  channels: { sms: boolean; voice: boolean; whatsapp: boolean }
}

type ExtraRoute = 'meta' | 'openwa' | 'web' | 'bluetooth' | 'sim_sip' | 'android'
type RouteChoice = AppRoute | ExtraRoute

const phonePattern = /^\+[1-9][0-9]{7,14}$/
const errorText = (error: unknown) => error instanceof Error ? error.message : 'Request failed'

export function SendPage({
  api,
  status,
  phones,
  retries,
  initialChannel,
  prefill,
  onClearPrefill,
  onOpenActivity,
  onOpenPhones,
}: {
  api: Api
  status: Status
  phones: SendPhone[]
  retries: Map<string, string>
  initialChannel: Channel
  prefill?: SendPrefill | null
  onClearPrefill: () => void
  onOpenActivity: () => void
  onOpenPhones: () => void
}): ReactElement {
  const [channel, setChannel] = useState<Channel>(prefill?.channel ?? initialChannel)
  const [route, setRoute] = useState<RouteChoice>(() => {
    if (prefill?.provider) return prefill.provider as RouteChoice
    return 'handset'
  })
  const [device, setDevice] = useState<string>(prefill?.device ?? status.key_device ?? '')
  const [simSlot, setSimSlot] = useState<string>('')
  const [agent, setAgent] = useState<string>('')
  const [bridgeCheck, setBridgeCheck] = useState<{ available: boolean; message: string } | null>(null)
  const [recipient, setRecipient] = useState<string>(prefill?.recipient ?? '')
  const [message, setMessage] = useState<string>(prefill?.text ?? '')
  const [recordConsent, setRecordConsent] = useState(false)
  const [consentSaved, setConsentSaved] = useState(false)
  const [busy, setBusy] = useState(false)
  const [confirmOpen, setConfirmOpen] = useState(false)
  const [error, setError] = useState('')
  const [queued, setQueued] = useState<Job | null>(null)

  useEffect(() => {
    if (!prefill) return
    setChannel(prefill.channel)
    setRecipient(prefill.recipient)
    setMessage(prefill.text)
    if (prefill.device) setDevice(prefill.device)
    if (prefill.provider) {
      setRoute(prefill.provider as RouteChoice)
    }
    setQueued(null)
    setError('')
    onClearPrefill()
  }, [prefill, onClearPrefill])

  const isVoice = channel === 'voice'
  const isWhatsApp = channel === 'whatsapp'
  const isSms = channel === 'sms'
  const maxChars = isWhatsApp ? 1000 : 1200

  const targetDevice = status.key_device || device
  const eligiblePhones = useMemo(() =>
    phones.filter(p => status.services[channel] && p.channels[channel] && (!status.key_device || p.id === status.key_device)),
    [phones, status.services, channel, status.key_device],
  )
  const onlineEligible = eligiblePhones.filter(p => p.online)

  const extraRoutes = useMemo(() => {
    const list: { value: ExtraRoute; label: string }[] = []
    if (isWhatsApp && !status.key_device && status.providers.meta) list.push({ value: 'meta', label: 'WhatsApp Cloud API (Meta)' })
    if (isWhatsApp && !status.key_device && status.providers.openwa) list.push({ value: 'openwa', label: 'Linked WhatsApp engine (OpenWA)' })
    if (isVoice && !status.key_device && status.providers.sim_sip) list.push({ value: 'sim_sip', label: 'SIM + AI (SIP bridge)' })
    if (isVoice && !status.key_device && status.providers.bluetooth) list.push({ value: 'bluetooth', label: 'SIM + AI (Bluetooth)' })
    if (isVoice && !status.key_device && status.providers.web) list.push({ value: 'web', label: 'Web call (browser link)' })
    if (isSms && status.providers.android) list.push({ value: 'android', label: 'Android Local Server' })
    return list
  }, [isWhatsApp, isVoice, isSms, status])

  const activeProvider: RouteChoice = route
  const effectiveDevice = activeProvider === 'handset'
    ? (status.key_device || (eligiblePhones.some(p => p.id === targetDevice) ? targetDevice : '') || (eligiblePhones.length === 1 ? eligiblePhones[0].id : ''))
    : ''

  useEffect(() => {
    if (activeProvider !== 'sim_sip') {
      setBridgeCheck(null)
      return
    }
    let active = true
    api<{ available: boolean; message: string }>('/v1/sim-bridge')
      .then(res => { if (active) setBridgeCheck(res) })
      .catch(err => { if (active) setBridgeCheck({ available: false, message: errorText(err) }) })
    return () => { active = false }
  }, [api, activeProvider])

  const recipientOk = phonePattern.test(recipient.trim())
  const messageOk = isVoice || (message.trim().length > 0 && message.length <= maxChars)
  const channelEnabled = Boolean(status.services[channel])

  const handsetIssue = activeProvider === 'handset'
    ? (!phones.length ? 'No Android phone paired yet.'
      : !eligiblePhones.length ? `No paired phone has ${channel.toUpperCase()} enabled.`
      : '')
    : ''

  const canSubmit = channelEnabled && recipientOk && messageOk && !handsetIssue
    && (activeProvider !== 'sim_sip' || bridgeCheck?.available === true)
    && !busy

  function buildPayload() {
    if (isVoice) {
      return {
        provider: activeProvider,
        recipient: recipient.trim(),
        ...(effectiveDevice ? { device: effectiveDevice } : {}),
        ...((activeProvider === 'web' || activeProvider === 'sim_sip') && agent ? { agent } : {}),
      }
    }
    return {
      channel,
      provider: activeProvider,
      recipient: recipient.trim(),
      text: message.trim(),
      ...(isSms && activeProvider === 'handset' && simSlot ? { sim_slot: Number(simSlot) } : {}),
      ...(effectiveDevice ? { device: effectiveDevice } : {}),
    }
  }

  async function saveConsentNow() {
    if (!recipientOk || busy) return
    setBusy(true)
    setError('')
    try {
      await api('/v1/consent', 'PUT', {
        recipient: recipient.trim(),
        channel,
        evidence: 'Recorded in portal before send',
      })
      setConsentSaved(true)
      setRecordConsent(false)
    } catch (err) {
      setError(errorText(err))
    } finally {
      setBusy(false)
    }
  }

  async function executeSend() {
    setBusy(true)
    setError('')
    setQueued(null)
    const payload = buildPayload()
    const fingerprint = JSON.stringify(['send', channel, payload])
    const previous = retries.get(fingerprint)
    try {
      const idem = previous ?? Array.from(crypto.getRandomValues(new Uint8Array(18)),
        b => b.toString(16).padStart(2, '0')).join('')
      retries.set(fingerprint, idem)
      if (status.scope === 'admin' && recordConsent && !consentSaved && activeProvider !== 'web') {
        await api('/v1/consent', 'PUT', {
          recipient: recipient.trim(),
          channel,
          evidence: 'Recorded in portal before send',
        })
        setConsentSaved(true)
      }
      const endpoint = isVoice ? '/v1/calls' : '/v1/messages'
      const job = await api<Job>(endpoint, 'POST', payload, idem)
      retries.delete(fingerprint)
      setQueued(job)
      if (!isVoice) setMessage('')
    } catch (err) {
      if (err instanceof ApiError && err.status < 500) retries.delete(fingerprint)
      setError(retries.has(fingerprint)
        ? 'The result could not be confirmed. Retrying the same request reuses its original reference.'
        : errorText(err))
    } finally {
      setBusy(false)
    }
  }

  function handleSubmit(event: FormEvent) {
    event.preventDefault()
    if (!canSubmit) return
    setConfirmOpen(true)
  }

  const chosenPhone = eligiblePhones.find(p => p.id === effectiveDevice)

  return (
    <div className="stack">
      <section className="panel">
        <div className="channel-tabs" role="tablist" aria-label="Channel">
          {(['sms', 'voice', 'whatsapp'] as Channel[]).map(item => (
            <button
              key={item}
              type="button"
              role="tab"
              aria-selected={channel === item}
              className={channel === item ? 'active' : ''}
              disabled={!status.services[item]}
              onClick={() => {
                setChannel(item)
                setConsentSaved(false)
                setQueued(null)
                setError('')
                if (route !== 'handset') setRoute('handset')
              }}
            >
              {item === 'sms' ? 'SMS' : item === 'voice' ? 'Voice call' : 'WhatsApp'}
              {!status.services[item] ? ' (off)' : ''}
            </button>
          ))}
        </div>

        <form onSubmit={handleSubmit}>
          <div className="field">
            <label htmlFor="send-route">Route</label>
            <select
              id="send-route"
              value={route}
              onChange={event => { setRoute(event.target.value as RouteChoice); setAgent('') }}
            >
              <option value="handset">App (Handset) — your phone&apos;s SIM</option>
              {extraRoutes.map(item => (
                <option key={item.value} value={item.value}>{item.label}</option>
              ))}
            </select>
            <p className="muted">
              {route === 'handset'
                ? `${onlineEligible.length} online of ${eligiblePhones.length} ${eligiblePhones.length === 1 ? 'phone' : 'phones'} enabled for ${channel.toUpperCase()}`
                : 'External / server route'}
            </p>
          </div>

          {isVoice && (activeProvider === 'sim_sip' || activeProvider === 'web') && (
            <div className="field" style={{ marginTop: 12 }}>
              <label htmlFor="send-agent">Voice agent</label>
              <select id="send-agent" value={agent} onChange={event => setAgent(event.target.value)}>
                <option value="">Default ({activeProvider === 'sim_sip' ? 'echo' : status.web_agents.includes('assistant') ? 'assistant' : 'echo'})</option>
                {(activeProvider === 'sim_sip' ? (status.sim_agents ?? status.web_agents) : status.web_agents).map(name => (
                  <option key={name} value={name}>{name}</option>
                ))}
              </select>
              {activeProvider === 'sim_sip' && (
                <p className={bridgeCheck && !bridgeCheck.available ? 'notice error' : 'muted small'} role="status">
                  {bridgeCheck?.message ?? 'Checking phone registration…'}
                </p>
              )}
            </div>
          )}

          {activeProvider === 'handset' && !status.key_device && eligiblePhones.length > 1 && (
            <div className="field" style={{ marginTop: 12 }}>
              <label htmlFor="send-device">Phone</label>
              <select id="send-device" value={device} onChange={event => setDevice(event.target.value)}>
                <option value="">Any online phone (auto-assign)</option>
                {eligiblePhones.map(p => (
                  <option key={p.id} value={p.id}>
                    {p.name} · {p.online ? 'Online' : 'Offline'}
                  </option>
                ))}
              </select>
            </div>
          )}

          {activeProvider === 'handset' && chosenPhone && !chosenPhone.online && (
            <p className="notice info" role="status" style={{ marginTop: 12 }}>
              <strong>{chosenPhone.name}</strong> is currently offline. The job will wait in the queue until the phone comes online or its TTL expires.
            </p>
          )}

          {handsetIssue && (
            <p className="notice" role="status" style={{ marginTop: 12 }}>
              {handsetIssue}{' '}
              <button type="button" className="text-button" onClick={onOpenPhones}>Open Phones</button>
            </p>
          )}

          <div className="field" style={{ marginTop: 12 }}>
            <label htmlFor="send-recipient">Recipient phone number</label>
            <input
              id="send-recipient"
              type="tel"
              value={recipient}
              onChange={event => {
                setRecipient(event.target.value)
                setConsentSaved(false)
              }}
              placeholder="+919876543210"
              autoComplete="tel"
              required
            />
            {!recipientOk && recipient.trim() !== '' && (
              <p className="muted small">Use E.164 format with country code, for example +919876543210.</p>
            )}
          </div>

          {!isVoice && (
            <div className="field" style={{ marginTop: 12 }}>
              <label htmlFor="send-message">Message</label>
              <textarea
                id="send-message"
                value={message}
                maxLength={maxChars}
                onChange={event => setMessage(event.target.value)}
                required
              />
              <p className="muted small">
                {message.length}/{maxChars} characters{isSms ? ` · ${message.length === 0 ? 0 : Math.ceil(message.length / 160)} SMS segment(s)` : ''}
              </p>
            </div>
          )}

          {isSms && activeProvider === 'handset' && (
            <div className="field" style={{ marginTop: 12 }}>
              <label htmlFor="send-sim">SIM slot (optional)</label>
              <select id="send-sim" value={simSlot} onChange={event => setSimSlot(event.target.value)}>
                <option value="">Phone default SIM</option>
                <option value="1">SIM 1</option>
                <option value="2">SIM 2</option>
              </select>
            </div>
          )}

          {status.scope === 'admin' && activeProvider !== 'web' && (
            <div className={`consent-note${consentSaved || recordConsent ? ' recorded' : ''}`}>
              <span>
                <strong>{consentSaved ? 'Consent recorded' : recordConsent ? 'Consent will be recorded with send' : 'Consent required for live sends'}</strong>
              </span>
              <div className="row">
                {!consentSaved && (
                  <button
                    type="button"
                    className="secondary"
                    disabled={!recipientOk || busy}
                    onClick={() => void saveConsentNow()}
                  >
                    Record consent now
                  </button>
                )}
                {!consentSaved && (
                  <label className="check" style={{ margin: 0 }}>
                    <input
                      type="checkbox"
                      checked={recordConsent}
                      onChange={event => setRecordConsent(event.target.checked)}
                    />
                    Auto-record on send
                  </label>
                )}
              </div>
            </div>
          )}

          {error && <p className="notice error" role="alert" style={{ marginTop: 12 }}>{error}</p>}

          {queued && (
            <div className="notice" role="status" style={{ marginTop: 12 }}>
              <div className="row spaced">
                <span>
                  <strong>Queued</strong> · <span className="mono">{queued.id}</span>
                </span>
                <StatusPill value={queued.status} />
              </div>
              <p className="small muted" style={{ marginTop: 6 }}>
                Track live status and events in Activity.{' '}
                <button type="button" className="text-button" onClick={onOpenActivity}>Open Activity</button>
              </p>
              {queued.join_url && (
                <p className="small" style={{ marginTop: 6 }}>
                  Browser call link: <a href={queued.join_url} target="_blank" rel="noopener noreferrer">{queued.join_url}</a>
                </p>
              )}
            </div>
          )}

          <div className="row" style={{ marginTop: 16 }}>
            <button type="submit" className="primary" disabled={!canSubmit}>
              {busy ? 'Sending…' : isVoice ? 'Place call' : `Send ${channel.toUpperCase()}`}
            </button>
          </div>
        </form>
      </section>

      <ConfirmDialog
        open={confirmOpen}
        title={`Send ${isVoice ? 'call' : channel.toUpperCase()} to ${recipient.trim()}?`}
        consequences={[
          'This sends directly through your configured route — carrier or account rules apply.',
          chosenPhone ? `Routed through ${chosenPhone.name}.` : 'Routed through any available online phone.',
        ]}
        confirmLabel={isVoice ? 'Place call' : 'Send now'}
        cancelLabel="Cancel"
        busy={busy}
        onConfirm={() => { setConfirmOpen(false); void executeSend() }}
        onCancel={() => setConfirmOpen(false)}
      />
    </div>
  )
}
