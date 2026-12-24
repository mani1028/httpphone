import type { Status } from './api'

/**
 * Dev voice paths (API-driven) — all call audio on the HTTPPhone app.
 * The portal only queues jobs, consent, and activity; no browser microphone.
 */
export function VoiceTestRoutes({
  status,
  simSipReady,
  hasPhoneRoute,
  onSimApiCall,
  onHandsetCall,
}: {
  status: Status
  simSipReady: boolean
  hasPhoneRoute: boolean
  onSimApiCall: () => void
  onHandsetCall: () => void
}) {
  if (!status.services.voice || status.key_device) return null
  return (
    <section className="panel voice-test-routes" aria-label="Testing voice routes">
      <h2>Testing voice (app-handled audio)</h2>
      <p className="page-lead">
        Queue calls from this portal; the paired <strong>HTTPPhone app</strong> places them and carries audio.
        No browser WebRTC or portal listen — use the phone (and optional API clients) only.
      </p>
      <div className="voice-test-grid">
        <article className={`voice-test-card${simSipReady ? ' is-ready' : ''}`}>
          <h3>1 · API + SIM bridge</h3>
          <p className="muted small">
            <code>POST /v1/calls</code> with <code>provider: sim_sip</code> — agents on the server, two-way audio on the phone bridge (screen off when takeover is on).
          </p>
          <ul className="voice-test-tags">
            <li>API-driven testing</li>
            <li>App-native SIP</li>
            <li>Muted bridge handset</li>
          </ul>
          {simSipReady ? (
            <button type="button" className="primary" onClick={onSimApiCall}>Queue dev voice call</button>
          ) : (
            <p className="muted small">Run <code>./scripts/test_lab.sh up</code> or configure SIM SIP on the gateway.</p>
          )}
        </article>
        <article className={`voice-test-card${hasPhoneRoute ? ' is-ready' : ''}`}>
          <h3>2 · Direct SIM (handset)</h3>
          <p className="muted small">
            <code>provider: handset</code> — the app dials from the SIM with normal phone audio.
          </p>
          <ul className="voice-test-tags">
            <li>Smoke test</li>
            <li>Gateway queue</li>
          </ul>
          {hasPhoneRoute ? (
            <button type="button" className="secondary" onClick={onHandsetCall}>Queue handset call</button>
          ) : (
            <p className="muted small">Pair a phone with Voice enabled in the app.</p>
          )}
        </article>
      </div>
    </section>
  )
}