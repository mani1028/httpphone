import type { ReactElement } from 'react'

/**
 * AndroidApp — the Companion app page (Phase 2, NEW).
 * Space Build v5 "Android app" page, adapted to the real portal:
 * pairing steps, what the app does, permissions, and the
 * pre-release checklist. No demo data — the copy describes the
 * real app; live state (phones, build) lives on the Phones page.
 */

export function AndroidAppPage({ onNavigate }: { onNavigate: (page: string) => void }): ReactElement {
  return <div className="stack">
    <div className="space-banner">
      <strong>The phone that does the work</strong>
      Pair it once — it sends SMS, calls &amp; WhatsApp from API jobs.
    </div>
    <section className="panel">
      <h2>Pairing, end to end</h2>
      <ol className="checklist">
        <li><span className="check-ico">1</span><div className="step-body"><span className="step-title">Portal generates an 8-digit code</span><p className="muted small">Phones → Pair a phone. The code is single-use and expires after 10 minutes.</p></div><button type="button" className="secondary" onClick={() => onNavigate('Phone gateway')}>Phones</button></li>
        <li><span className="check-ico">2</span><div className="step-body"><span className="step-title">Phone: address + code</span><p className="muted small">Use the LAN address — localhost is not reachable from the phone.</p></div></li>
        <li><span className="check-ico">3</span><div className="step-body"><span className="step-title">Phone: permissions</span><p className="muted small">Only the channels switched on for that phone are requested.</p></div></li>
        <li><span className="check-ico">4</span><div className="step-body"><span className="step-title">Phone: Start gateway</span><p className="muted small">A persistent notification appears, with a Stop action.</p></div></li>
        <li><span className="check-ico">5</span><div className="step-body"><span className="step-title">Portal: phone shows Online</span><p className="muted small">Online means the phone pulled a job in the last 35 seconds.</p></div></li>
      </ol>
    </section>
    <div className="grid grid-2">
      <section className="panel">
        <h2>The gateway runs as a foreground service</h2>
        <p className="muted small">Swiping the app out of Recents does <strong>not</strong> stop it. <strong>Force Stop</strong> does — the phone shows offline until someone opens the app and taps Start again.</p>
      </section>
      <section className="panel">
        <h2>Restart after reboot</h2>
        <p className="muted small">Settings → <strong>Restart after reboot</strong>, On/Off. On: after a restart, the gateway starts itself and the phone shows Online. Default On for a dedicated gateway phone.</p>
      </section>
      <section className="panel">
        <h2>SMS safety limit</h2>
        <p className="muted small">Android caps a non-default SMS app at about <strong>30 SMS/min</strong>. Workspace limit is <strong>15/min shared</strong> — each phone&apos;s share is 15 ÷ online phones. Sending <strong>pauses</strong> at the share instead of failing. Calls and WhatsApp don&apos;t count.</p>
      </section>
      <section className="panel">
        <h2>Dual-SIM picker</h2>
        <p className="muted small">Settings picks the SIM for SMS and calls. If it is <strong>not inserted</strong>, jobs fail with “SIM missing”. The app never silently sends from the other SIM.</p>
      </section>
      <section className="panel">
        <h2>Least privilege — the full manifest list</h2>
        <p className="muted small">Runtime permissions match enabled channels: SMS (<code>SEND_SMS</code>, <code>RECEIVE_SMS</code>), calls (<code>CALL_PHONE</code>), plus <code>READ_PHONE_STATE</code> and <code>POST_NOTIFICATIONS</code> when needed. <code>RECORD_AUDIO</code> is for the in-app voice bridge when Voice is enabled. The portal never uses your phone microphone. <strong>Never requested:</strong> Contacts, Location, Camera, Storage.</p>
      </section>
      <section className="panel">
        <h2>Phone can only turn things off</h2>
        <p className="muted small">A phone can switch a channel off, or set itself SMS-only / Calls-only. It cannot enable a channel the workspace turned off.</p>
      </section>
      <section className="panel">
        <h2>Signed release build</h2>
        <p className="muted small">Ship the <strong>release keystore</strong>, never the debug key. Back it up — losing it means updates can never be signed as the same app again. Bump <code>versionCode</code> on every release.</p>
      </section>
      <section className="panel">
        <h2>Reinstall? Re-pair</h2>
        <p className="muted small">Reinstall wipes the pairing. Get a fresh code and pair again — same phone slot. Unpairing from the phone (Settings → Reset pairing) removes the phone from the portal.</p>
      </section>
    </div>
    <section className="panel">
      <h2>Pre-release checklist</h2>
      <p className="muted small">On the signed release build, on a real phone, before shipping:</p>
      <ol className="checklist">
        {[
          ['Pair', 'Fresh install, enter gateway address + 8-digit code, phone pairs into its slot.'],
          ['Grant', 'Allow required permissions for the enabled channels; optional items stay optional.'],
          ['Start', 'Tap Start gateway; the persistent notification appears and stays.'],
          ['Send a test SMS', 'Via API, from the picked SIM; confirm it arrives and shows Delivered in Activity.'],
          ['Test call', 'Via API; confirm ringing → answered → completed states come back.'],
          ['Test WhatsApp', 'Screen awake and unlocked; the helper opens wa.me and presses Send. Status is “sent” only — no receipt expected.'],
          ['Reboot the phone', 'With Restart after reboot On, the phone shows Online without opening the app.'],
          ['Revoke a permission', 'Take away SEND_SMS in Android settings. The row shows Denied, Start is disabled with the reason named, and the app keeps running — never crash.'],
        ].map(([title, detail], index) => <li key={title}><span className="check-ico">{index + 1}</span><div className="step-body"><span className="step-title">{title}</span><p className="muted small">{detail}</p></div></li>)}
      </ol>
    </section>
  </div>
}
