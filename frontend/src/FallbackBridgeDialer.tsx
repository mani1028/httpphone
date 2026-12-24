import { FormEvent, useCallback, useEffect, useState } from 'react'
import type { Api } from './api'
import { Notice } from './ui'

type BridgeCheck = { available: boolean; message: string }

type Props = {
  api: Api
  phonePattern: string
  hasWebCalls: boolean
  onOpenSimBridge: () => void
  onOpenWebCall?: () => void
}

/** Use only when the primary SIM SIP + in-app voice bridge is not working. */
export function FallbackBridgeDialer({ api, phonePattern, hasWebCalls, onOpenSimBridge, onOpenWebCall }: Props) {
  const [bridge, setBridge] = useState<BridgeCheck | null>(null)
  const [recipient, setRecipient] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [info, setInfo] = useState('')

  const refreshBridge = useCallback(() => {
    setBridge(null)
    void api<BridgeCheck>('/v1/sim-bridge').then(setBridge).catch(err => {
      setBridge({ available: false, message: err instanceof Error ? err.message : 'Could not check bridge' })
    })
  }, [api])

  useEffect(() => {
    refreshBridge()
  }, [refreshBridge])

  async function placeRelay(event: FormEvent) {
    event.preventDefault()
    if (busy) return
    setBusy(true)
    setError('')
    setInfo('')
    try {
      await api('/v1/calls', 'POST', {
        provider: 'handset',
        recipient: recipient.trim(),
        ttl: 120,
        relay_fallback: true,
      })
      setInfo('Fallback call queued. The phone dials with local earpiece muted — use a headset or portal web call for your side of the conversation.')
      setRecipient('')
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not queue call')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="fallback-bridge-dialer stack">
      <Notice>
        Fallback only — prefer <strong>Dev voice (SIM + API)</strong> when the voice bridge helper and HTTPPhone Voice Engine are healthy.
        Full agent audio and <strong>Listen live</strong> need the primary bridge, not this screen.
      </Notice>
      <p role="status" className="muted">
        {bridge ? bridge.message : 'Checking SIM bridge…'}{' '}
        <button type="button" className="text-button" onClick={refreshBridge}>Refresh</button>
      </p>
      {bridge?.available && (
        <p>
          <button type="button" onClick={onOpenSimBridge}>Use primary SIM bridge</button>
        </p>
      )}
      {!bridge?.available && (
        <>
          <h3>Local relay (phone dials, earpiece cut)</h3>
          <p className="muted small">
            Queues a <code>handset</code> call with <code>relay_fallback</code>: the app lowers in-call volume on the device.
            Callee audio still plays on the phone speaker unless you use a wired headset. Portal agents cannot hear this leg.
          </p>
          <form onSubmit={placeRelay}>
            {error && <Notice error>{error}</Notice>}
            {info && <Notice>{info}</Notice>}
            <label>Test number (E.164)
              <input type="tel" required pattern={phonePattern} value={recipient} onChange={e => setRecipient(e.target.value)} />
            </label>
            <button type="submit" disabled={busy}>{busy ? 'Queuing…' : 'Place fallback relay call'}</button>
          </form>
          {hasWebCalls && onOpenWebCall && (
            <p className="muted">
              For two-way voice with an agent and no SIM bridge, use{' '}
              <button type="button" className="text-button" onClick={onOpenWebCall}>browser web call</button> instead.
            </p>
          )}
        </>
      )}
    </div>
  )
}