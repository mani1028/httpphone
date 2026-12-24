import type { ReactElement } from 'react'

/**
 * HowItWorks — the "How it works" info page (Phase 2, NEW).
 * Space Build v5 plan page, adapted to the real portal:
 * 3 steps, the real API table, and the lightweight note.
 * WhatsApp is testing-only via the paired app — the copy says so.
 */

export function HowItWorksPage({ onNavigate }: { onNavigate: (page: string) => void }): ReactElement {
  return <div className="stack">
    <div className="grid grid-3">
      <section className="panel"><h2>1 · Pair the app</h2><p className="muted small">Install HTTPPhone on an Android phone. Enter gateway address + 8-digit code. Tap Start gateway.</p><button type="button" className="secondary" onClick={() => onNavigate('Phone gateway')}>Phones</button></section>
      <section className="panel"><h2>2 · Call the API</h2><p className="muted small">One endpoint per channel — see Developers for curl.</p><button type="button" className="secondary" onClick={() => onNavigate('Developers')}>Developers</button></section>
      <section className="panel"><h2>3 · App delivers</h2><p className="muted small">Phone pulls the job and sends SMS or dials from its SIM. WhatsApp is testing-only: the helper opens wa.me and presses Send — “sent” only, no receipt.</p></section>
    </div>
    <section className="panel">
      <h2>API — only these</h2>
      <div className="scroll"><table className="data-grid">
        <thead><tr><th scope="col">Endpoint</th><th scope="col">What</th><th scope="col">Route</th></tr></thead>
        <tbody>
          <tr><td><code>POST /v1/messages</code></td><td>SMS</td><td>handset</td></tr>
          <tr><td><code>POST /v1/calls</code></td><td>Voice call</td><td>handset</td></tr>
          <tr><td><code>POST /v1/whatsapp/send</code></td><td>WhatsApp</td><td>handset</td></tr>
          <tr><td><code>POST /v1/otp</code></td><td>OTP via SMS</td><td>handset</td></tr>
          <tr><td><code>GET /v1/activity</code></td><td>Status</td><td>—</td></tr>
          <tr><td><code>POST /v1/handset/pairing-code</code></td><td>Pair phone</td><td>—</td></tr>
        </tbody>
      </table></div>
      <p className="small muted" style={{ marginTop: 12 }}>Flow: queued → dispatching → sent → delivered · calls: ringing → answered → completed. Webhook (optional) gets the same events, signed.</p>
    </section>
    <section className="panel">
      <h2>Keep it lightweight</h2>
      <p className="muted small">One gateway process + SQLite. No campaigns, no templates, no Meta setup, no extra providers.</p>
    </section>
  </div>
}
