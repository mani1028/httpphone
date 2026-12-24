import type { ReactElement } from 'react'

/**
 * StatusPill — one small pill for a job status.
 *
 * Phase 1, NEW file. Not wired into main.tsx yet.
 * Status names and meanings come from docs/ARCHITECTURE.md.
 * The `title` attribute is the plain-English explanation shown
 * on hover / to assistive technology — it is the "what this
 * means" text, not decoration.
 */

export type JobStatus =
  | 'queued'
  | 'dispatching'
  | 'provider_accepted'
  | 'sent'
  | 'delivered'
  | 'ringing'
  | 'answered'
  | 'completed'
  | 'failed'
  | 'expired'
  | 'cancelled'
  | 'unknown'

const STATUS_TEXT: Record<JobStatus, { label: string; meaning: string; tone: string }> = {
  queued: {
    label: 'Queued',
    meaning: 'Saved by the gateway. It can still be cancelled before a worker claims it.',
    tone: 'queued',
  },
  dispatching: {
    label: 'Dispatching',
    meaning: 'A worker claimed the job and is trying to send it.',
    tone: 'active',
  },
  provider_accepted: {
    label: 'Provider accepted',
    meaning: 'The phone accepted the job. The recipient may not have received anything yet.',
    tone: 'active',
  },
  sent: {
    label: 'Sent',
    meaning: 'The phone reported the message was sent.',
    tone: 'done',
  },
  delivered: {
    label: 'Delivered',
    meaning: 'The carrier or phone reported delivery. A carrier may omit delivery reports.',
    tone: 'done',
  },
  ringing: {
    label: 'Ringing',
    meaning: 'The call is ringing.',
    tone: 'active',
  },
  answered: {
    label: 'Answered',
    meaning: 'The call was answered.',
    tone: 'active',
  },
  completed: {
    label: 'Completed',
    meaning: 'The call finished.',
    tone: 'done',
  },
  failed: {
    label: 'Failed',
    meaning: 'The provider rejected it or it failed. Check the job detail for the reason before retrying.',
    tone: 'failed',
  },
  expired: {
    label: 'Expired',
    meaning: 'The dispatch deadline passed before it could be sent.',
    tone: 'failed',
  },
  cancelled: {
    label: 'Cancelled',
    meaning: 'Cancelled before it was sent.',
    tone: 'queued',
  },
  unknown: {
    label: 'Unknown',
    meaning:
      'The result is ambiguous — the phone may already have sent it. Do not retry with a new request. Check the phone or provider history first, then reuse the original idempotency key only if the result was never confirmed.',
    tone: 'unknown',
  },
}

export function StatusPill({ value }: { value: string }): ReactElement {
  const key = value as JobStatus
  const info = STATUS_TEXT[key] ?? {
    label: value.replaceAll('_', ' '),
    meaning: `Status: ${value}.`,
    tone: 'queued',
  }
  return (
    <span className={`status-pill status-${info.tone}`} title={info.meaning}>
      {info.label}
    </span>
  )
}
