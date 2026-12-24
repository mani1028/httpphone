import { useEffect, useRef } from 'react'
import type { ReactNode } from 'react'
import { ArrowRight, Check, Code2, Download, MessageCircle, MessageSquare, PhoneCall, QrCode, Server, ShieldCheck, Smartphone, Terminal, Zap } from 'lucide-react'

/**
 * Public landing content shown around the sign-in card when nobody is signed in.
 * Pure CSS animations (transform/opacity keyframes) plus one IntersectionObserver
 * for scroll reveals. Every animation is disabled under prefers-reduced-motion.
 */

export const APK_URL = '/downloads/HTTPPhone.apk'
export const APK_SIZE_LABEL = '9.3 MB'

/** Adds .is-in to every [data-reveal] inside the ref once it scrolls into view. */
export function useScrollReveal<T extends HTMLElement>() {
  const ref = useRef<T>(null)
  useEffect(() => {
    const root = ref.current
    if (!root) return
    const items = Array.from(root.querySelectorAll<HTMLElement>('[data-reveal]'))
    if (!('IntersectionObserver' in window)) {
      items.forEach(item => item.classList.add('is-in'))
      return
    }
    const observer = new IntersectionObserver(entries => {
      for (const entry of entries) {
        if (!entry.isIntersecting) continue
        entry.target.classList.add('is-in')
        observer.unobserve(entry.target)
      }
    }, { rootMargin: '0px 0px -8% 0px', threshold: 0.12 })
    items.forEach(item => observer.observe(item))
    return () => observer.disconnect()
  }, [])
  return ref
}

export function LandingTop() {
  return <nav className="lp-top" aria-label="Landing">
    <a className="lp-top-links" href="#how-portal-works">How it works</a>
    <a className="lp-top-links" href="#portal-features">Features</a>
    <a className="lp-download" href={APK_URL} download>
      <Download size={15} aria-hidden="true" /><span className="lp-dl-text">Android app</span> <span>{APK_SIZE_LABEL}</span>
    </a>
  </nav>
}

export function LandingHero() {
  return <div className="lp-hero-copy">
    <p className="lp-eyebrow lp-in" style={{ ['--d' as string]: '0ms' }}>
      <span className="lp-live-dot" aria-hidden="true" />Self-hosted SMS · 2-way SIP voice · WhatsApp
    </p>
    <h2 className="lp-title lp-in" style={{ ['--d' as string]: '80ms' }}>
      Your Android phone,<br />as a simple <span className="lp-accent">HTTP API</span>.
    </h2>
    <p className="lp-lead lp-in" style={{ ['--d' as string]: '160ms' }}>
      HTTPPhone turns one Android phone into a private gateway. Send SMS, place two-way SIP voice calls and queue
      WhatsApp messages from this portal or with a single <code>curl</code> request.
    </p>
    <ul className="lp-chips lp-in" style={{ ['--d' as string]: '240ms' }} aria-label="Highlights">
      <li><ShieldCheck size={15} aria-hidden="true" />No wireless debugging</li>
      <li><ShieldCheck size={15} aria-hidden="true" />No Shizuku, no root</li>
      <li><Zap size={15} aria-hidden="true" />Lean {APK_SIZE_LABEL} app</li>
    </ul>
    <div className="lp-actions lp-in" style={{ ['--d' as string]: '320ms' }}>
      <a className="lp-btn lp-btn-primary" href="#how-portal-works">See how the portal works<ArrowRight size={16} aria-hidden="true" /></a>
      <a className="lp-btn lp-btn-ghost" href="#sign-in-card">Sign in to the portal</a>
    </div>
  </div>
}

function FlowNode({ icon, title, sub, children, className = '' }: {
  icon: ReactNode; title: string; sub: string; children?: ReactNode; className?: string
}) {
  return <div className={`lp-node ${className}`}>
    <span className="lp-node-ico" aria-hidden="true">{icon}</span>
    <strong>{title}</strong>
    <small>{sub}</small>
    {children}
  </div>
}

function FlowLink({ delay }: { delay: string }) {
  return <div className="lp-link" aria-hidden="true" style={{ ['--d' as string]: delay }}>
    <span className="lp-link-line" />
    <span className="lp-packet" />
    <span className="lp-packet lp-packet-2" />
  </div>
}

export function LandingFlow() {
  return <section className="lp-section lp-flow-section" aria-labelledby="lp-flow-title" data-reveal>
    <div className="lp-section-head">
      <p className="lp-kicker">Live flow</p>
      <h2 id="lp-flow-title">From your code to the phone, and back</h2>
      <p>Every request goes through your own HTTPPhone Portal, which hands the job to the paired Android phone and records each status.</p>
    </div>
    <div className="lp-flow" role="img" aria-label="Your app or API sends requests to the HTTPPhone Portal, which passes them to the Android phone for SMS, two-way SIP voice and WhatsApp. Status and replies flow back.">
      <FlowNode className="lp-node-src" icon={<Code2 size={22} />} title="Your App / API" sub="Portal clicks or curl / REST" />
      <FlowLink delay="0s" />
      <FlowNode className="lp-node-portal" icon={<Server size={22} />} title="HTTPPhone Portal" sub="Queues jobs · live logs · webhooks">
        <span className="lp-node-status"><span className="lp-live-dot" aria-hidden="true" />Gateway online</span>
      </FlowNode>
      <FlowLink delay="1.1s" />
      <FlowNode className="lp-node-phone" icon={<Smartphone size={22} />} title="Android Phone" sub="HTTPPhone app on your SIM">
        <span className="lp-node-channels">
          <span className="lp-ch is-sms"><MessageSquare size={13} aria-hidden="true" />SMS</span>
          <span className="lp-ch is-voice"><PhoneCall size={13} aria-hidden="true" />2-Way SIP Voice</span>
          <span className="lp-ch is-wa"><MessageCircle size={13} aria-hidden="true" />WhatsApp</span>
        </span>
      </FlowNode>
    </div>
    <p className="lp-flow-back"><span aria-hidden="true">↩</span> Delivery status, incoming SMS and two-way call audio travel back the same way.</p>
  </section>
}

const steps = [
  {
    icon: <Terminal size={20} />,
    title: 'Start the gateway',
    body: <>Run <code>./httpphone up</code> on your computer or server. It starts the portal, the API and the HTTPPhone Voice Engine, then prints the portal URL.</>,
    hint: './httpphone up',
  },
  {
    icon: <QrCode size={20} />,
    title: `Install & pair the ${APK_SIZE_LABEL} Android app`,
    body: <>Download <a href={APK_URL} download>HTTPPhone.apk</a> on the phone, then enter the portal URL and the 8-digit pairing code from <code>./httpphone pair</code>. <strong>No wireless debugging, no Shizuku, no root</strong> — just normal Android permissions.</>,
    hint: './httpphone pair',
  },
  {
    icon: <MessageSquare size={20} />,
    title: 'Send SMS, 2-way SIP calls & WhatsApp',
    body: <>Use the web portal or simple HTTP API calls (<code>curl</code> / REST). Follow live delivery logs, and talk both ways through the built-in SIP voice audio.</>,
    hint: 'POST /v1/messages · POST /v1/calls',
  },
]

export function LandingHow() {
  return <section className="lp-section" id="how-portal-works" aria-labelledby="lp-how-title">
    <div className="lp-section-head" data-reveal>
      <p className="lp-kicker">How it works</p>
      <h2 id="lp-how-title">How the HTTPPhone Portal works</h2>
      <p>Three steps from a fresh install to your first message or call.</p>
    </div>
    <ol className="lp-steps">
      {steps.map((step, index) => <li key={step.title} className="lp-step" data-reveal style={{ ['--d' as string]: `${index * 120}ms` }}>
        <span className="lp-step-num" aria-hidden="true">{index + 1}</span>
        <span className="lp-step-ico" aria-hidden="true">{step.icon}</span>
        <h3>{step.title}</h3>
        <p>{step.body}</p>
        <code className="lp-step-hint">{step.hint}</code>
      </li>)}
    </ol>
  </section>
}

const features = [
  { icon: <MessageSquare size={20} />, tone: 'sms', title: 'SMS in the background', body: 'Send and receive SMS through the phone\u2019s SIM. Runs silently with standard Android permissions.' },
  { icon: <PhoneCall size={20} />, tone: 'voice', title: 'Built-in 2-way SIP dialer', body: 'Real two-way voice audio between your API calls and the phone, using only the Microphone permission.' },
  { icon: <MessageCircle size={20} />, tone: 'wa', title: 'WhatsApp from the portal', body: 'Queue WhatsApp messages for the paired phone. The app sends them on the phone through Android Accessibility.' },
  { icon: <ShieldCheck size={20} />, tone: 'safe', title: 'Simple and private', body: 'Self-hosted on your own machine or server. No wireless debugging, no Shizuku, no root, and your data stays with you.' },
  { icon: <Zap size={20} />, tone: 'fast', title: 'Lightweight by design', body: `A ${APK_SIZE_LABEL} app, a small Voice Engine footprint, compressed responses and cached static files.` },
  { icon: <Code2 size={20} />, tone: 'api', title: 'Developer friendly', body: 'REST endpoints, scoped API keys, signed webhooks and copy-paste curl examples.' },
]

export function LandingFeatures() {
  return <section className="lp-section" id="portal-features" aria-labelledby="lp-features-title">
    <div className="lp-section-head" data-reveal>
      <p className="lp-kicker">Features</p>
      <h2 id="lp-features-title">Everything the portal gives you</h2>
    </div>
    <div className="lp-features">
      {features.map((feature, index) => <article key={feature.title} className={`lp-feature is-${feature.tone}`} data-reveal style={{ ['--d' as string]: `${(index % 3) * 100}ms` }}>
        <span className="lp-feature-ico" aria-hidden="true">{feature.icon}</span>
        <h3>{feature.title}</h3>
        <p>{feature.body}</p>
      </article>)}
    </div>
  </section>
}

export function LandingFooter() {
  return <footer className="lp-footer">
    <ul aria-label="Included">
      <li><Check size={14} aria-hidden="true" />Open source</li>
      <li><Check size={14} aria-hidden="true" />Runs on your LAN or server</li>
      <li><Check size={14} aria-hidden="true" />Survives phone reboots without re-pairing</li>
    </ul>
    <a href={APK_URL} download><Download size={14} aria-hidden="true" />Download HTTPPhone.apk ({APK_SIZE_LABEL})</a>
  </footer>
}
