import type { ReactElement } from 'react'
import type { Channel, Job, Timeline } from '../api'
import { date } from '../api'
import { StatusPill } from './StatusPill'

/**
 * JobDrawer — job detail drawer for the Activity page (Phase 2, NEW).
 * Space Build v5: status meaning + what to do next, event timeline,
 * webhook delivery, and retry guidance for unknown jobs.
 *
 * The timeline comes from GET /v1/activity/{channel}/{id} (loaded by
 * the parent); when it is not loaded yet the drawer shows the job row
 * facts and a loading line. Webhook delivery is workspace-level state
 * (configured/enabled), not per-job — there is no per-job delivery
 * endpoint, so the drawer says so instead of inventing a delivery.
 */

const STATUS_META: Record<string, { meaning: string; next: string; tone: 'info' | 'warn' | 'danger' }> = {
  queued: { meaning: 'Waiting in the gateway queue. No phone or provider has picked it up yet.', next: 'Nothing to do — it moves on its own when a phone polls.', tone: 'info' },
  dispatching: { meaning: 'The gateway is handing the job to the phone or provider right now.', next: 'Wait a few seconds and refresh.', tone: 'info' },
  provider_accepted: { meaning: 'The app accepted the job but has not confirmed it was sent.', next: 'Normal for WhatsApp — delivery confirmation follows as its own event.', tone: 'info' },
  sent: { meaning: 'Sent onward, but delivery to the handset is not confirmed yet.', next: 'Nothing to do — most jobs confirm within seconds.', tone: 'info' },
  delivered: { meaning: "Confirmed delivered to the recipient's handset.", next: 'Done — webhook event sent.', tone: 'info' },
  ringing: { meaning: 'The phone is dialling and the other side is ringing.', next: 'Nothing to do.', tone: 'info' },
  answered: { meaning: 'The call was picked up and is in progress.', next: 'Nothing to do.', tone: 'info' },
  completed: { meaning: 'The call finished normally.', next: 'Done.', tone: 'info' },
  failed: { meaning: 'The job failed — the timeline shows the exact reason (phone offline, provider rejected, no route).', next: 'Fix the cause, then send again. Reusing the same idempotency key is safe — it cannot double-send.', tone: 'danger' },
  unknown: { meaning: 'The gateway cannot tell whether this was sent. The phone went quiet mid-job, so the message may or may not have been delivered.', next: "Check the phone and, if you can, the recipient first. Don't re-send with a new idempotency key — the original key protects you from a duplicate.", tone: 'warn' },
  expired: { meaning: 'Waited too long unsent — no phone came online — and was dropped.', next: 'Bring a phone online, then send again.', tone: 'warn' },
  received: { meaning: 'Inbound SMS received on the paired phone.', next: 'Forwarded to your webhook if enabled.', tone: 'info' },
  read: { meaning: 'Recipient read the WhatsApp message.', next: 'Done.', tone: 'info' },
  cancelled: { meaning: 'Cancelled before it was dispatched.', next: 'Nothing to do.', tone: 'info' },
}

export type SendPrefill = {
  channel: Channel
  recipient: string
  text: string
  device?: string
  provider?: string
}

const channelName = (channel: Channel) => channel === 'sms' ? 'SMS' : channel === 'voice' ? 'Voice call' : (channel as string) === 'otp' ? 'OTP' : 'WhatsApp'

function eventTone(status: string): 'hit' | 'bad' | 'warn' | '' {
  if (['delivered', 'completed', 'received', 'read', 'sent', 'answered', 'ringing', 'provider_accepted', 'dispatching', 'queued'].includes(status)) return 'hit'
  if (['failed', 'cancelled', 'expired'].includes(status)) return 'bad'
  if (status === 'unknown') return 'warn'
  return ''
}

export function JobDrawer({ job, timeline, loadingTimeline, webhookEnabled, onClose, onSendAgain }: {
  job: Job | null
  timeline: Timeline | null
  loadingTimeline: boolean
  webhookEnabled: boolean
  onClose: () => void
  onSendAgain: (prefill: SendPrefill) => void
}): ReactElement {
  const open = job !== null
  const isInbound = Boolean(job && (job.kind === 'inbound' || job.id.startsWith('inbound-sms-')))
  const messageText = timeline?.text ?? job?.text ?? ''
  const meta = job ? STATUS_META[job.status] ?? { meaning: `Status: ${job.status}.`, next: '', tone: 'info' as const } : null
  const calloutCls = meta?.tone === 'warn' ? 'callout-warn' : meta?.tone === 'danger' ? 'callout-danger' : 'callout-info'
  return <>
    <div className={`drawer-backdrop${open ? ' open' : ''}`} role="presentation" onClick={onClose} />
    <aside className={`job-drawer${open ? ' open' : ''}`} aria-label="Job detail" aria-hidden={!open}>
      <div className="row spaced">
        <h2>{isInbound ? 'Inbound message' : 'Job detail'}</h2>
        <button className="secondary" type="button" onClick={onClose}>Close</button>
      </div>
      {job && <div className="drawer-body">
        <div className="row drawer-status">
          <StatusPill value={job.status} />
          <span className="mono muted small">{job.id}</span>
        </div>
        <dl className="kv">
          <dt>Channel</dt><dd>{channelName(job.channel)}</dd>
          <dt>Provider</dt><dd>{job.provider}</dd>
          <dt>{isInbound ? 'From' : 'Recipient'}</dt><dd>{job.recipient}</dd>
          {job.phone && <><dt>Phone</dt><dd><code>{job.phone}</code></dd></>}
          <dt>{isInbound ? 'Received' : 'Started'}</dt><dd>{date(job.created)}</dd>
        </dl>
        {messageText && <div className="message-box" style={{ marginTop: 12 }}>
          <h3>{job.channel === 'voice' ? 'Spoken text' : 'Message'}</h3>
          <p className="message-text">{messageText}</p>
        </div>}
        {meta && <div className={`callout ${calloutCls}`}>
          <strong>What “{job.status.replaceAll('_', ' ')}” means</strong>
          {meta.meaning}
          {meta.next && <><br /><strong style={{ display: 'inline' }}>Do next:</strong> {meta.next}</>}
        </div>}
        {!isInbound && <>
          <h3>Event timeline</h3>
          {loadingTimeline && <p className="muted" role="status">Loading events…</p>}
          {!loadingTimeline && timeline && timeline.events.length > 0 && <ul className="timeline">
            {timeline.events.map(event => <li key={event.id} className={eventTone(event.status)}>
              <span className="t-dot" />
              <div><div><strong>{event.status.replaceAll('_', ' ')}</strong>{event.detail ? ` — ${event.detail}` : ''}</div>
              <div className="t-time">{date(event.created)}</div></div>
            </li>)}
          </ul>}
          {!loadingTimeline && (!timeline || timeline.events.length === 0) &&
            <p className="muted">No events recorded for this job yet.</p>}
        </>}
        <h3>Webhook delivery</h3>
        <p className="small">
          {webhookEnabled
            ? 'Webhook enabled — events are POSTed, signed (X-Connect-Signature). At-least-once: dedupe by delivery_id.'
            : 'No webhook enabled — no delivery was attempted. Set one up under Developers → Webhook.'}
        </p>
        {job.status === 'unknown' && <p className="small muted">
          The job stays “unknown” in the record — the gateway never rewrites history.
        </p>}
        {job.status === 'failed' && <button type="button" className="drawer-resend" onClick={() => onSendAgain({
          channel: job.channel,
          recipient: job.recipient,
          text: messageText,
          device: job.phone,
          provider: job.provider,
        })}>
          Pre-fill in Send
        </button>}
        {job.status === 'failed' && <p className="small muted">
          Opens Send with the recipient and text pre-filled as a new request.
        </p>}
      </div>}
    </aside>
  </>
}
