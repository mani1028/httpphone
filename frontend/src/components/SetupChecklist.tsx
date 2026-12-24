import { useEffect, useState, type ReactElement } from 'react'
import type { Api, ApiKey } from '../api'

/**
 * SetupChecklist — the 5-step Overview checklist (Phase 2, NEW).
 * Space Build v5: Create workspace account / Pair a phone /
 * Create a dispatch API key / Set your webhook (optional) /
 * Send a test. Each step links to the page that does it.
 *
 * Step state is live: paired + webhook come from the parent,
 * keys and "sent a test" are fetched here (GET /v1/api-keys and
 * GET /api/v1/activity?limit=1). The account step is done because
 * the user is signed in to see this page at all.
 */

type StepId = 'account' | 'pair' | 'key' | 'webhook' | 'test'

type Step = {
  id: StepId
  title: string
  detail: string
  done: boolean
  page: string
  cta: string
}

export function SetupChecklist({ api, isAdmin, paired, webhookEnabled, onNavigate }: {
  api: Api
  isAdmin: boolean
  paired: boolean
  webhookEnabled: boolean
  onNavigate: (page: string) => void
}): ReactElement {
  const [hasKey, setHasKey] = useState(!isAdmin)
  const [hasSent, setHasSent] = useState(false)
  useEffect(() => {
    let open = true
    if (isAdmin) {
      void api<ApiKey[]>('/v1/api-keys')
        .then(keys => { if (open) setHasKey(keys.length > 0) })
        .catch(() => {})
    }
    void api<{ total: number }>('/api/v1/activity?limit=1')
      .then(result => { if (open) setHasSent(result.total > 0) })
      .catch(() => {})
    return () => { open = false }
  }, [api, isAdmin])

  const steps: Step[] = [
    { id: 'account', title: 'Create your workspace account', detail: 'Signed in — workspace created.', done: true, page: 'Settings', cta: 'Account' },
    { id: 'pair', title: 'Pair a phone', detail: paired ? 'At least one phone is paired.' : '8-digit code, 10-minute expiry. Max 10 phones.', done: paired, page: 'Phone gateway', cta: 'Phones' },
    { id: 'key', title: 'Create a dispatch API key', detail: hasKey ? 'At least one API key exists.' : 'Your server uses this key to call the API.', done: hasKey, page: 'Developers', cta: 'Keys' },
    { id: 'webhook', title: 'Set your webhook (optional)', detail: webhookEnabled ? 'Webhook is enabled — delivery events flow back.' : 'Get delivery events back on your server. Optional.', done: webhookEnabled, page: 'Developers', cta: 'Webhook' },
    { id: 'test', title: 'Send a message or call', detail: hasSent ? 'At least one job has been sent.' : 'Send through a paired phone (SIM or WhatsApp) or browser call.', done: hasSent, page: 'Send', cta: 'Open Send' },
  ]
  const doneCount = steps.filter(step => step.done).length
  const current = steps.find(step => !step.done)
  return <section className="panel" aria-labelledby="setup-title">
    <div className="row spaced">
      <h2 id="setup-title">Set up your gateway</h2>
      <span className="status-pill status-active">{doneCount} of 5 done</span>
    </div>
    <ol className="checklist">
      {steps.map((step, index) => <li key={step.id} className={step.done ? 'done' : current?.id === step.id ? 'current' : ''}>
        <span className="check-ico">{step.done ? '✓' : index + 1}</span>
        <div className="step-body">
          <span className="step-title">{step.title}</span>
          <p className="muted small">{step.detail}</p>
        </div>
        <button type="button" className="secondary" onClick={() => onNavigate(step.page)}>{step.cta}</button>
      </li>)}
    </ol>
  </section>
}
