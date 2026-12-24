import type { ReactElement } from 'react'

/**
 * ConfirmDialog — replaces window.confirm for destructive actions.
 *
 * Phase 1, NEW file. Not wired into main.tsx yet.
 * The old code used window.confirm 7 times (remove phone,
 * delete keys, …). This component lists the consequences
 * before the user confirms, and it is keyboard-accessible.
 * Render it only when `open` is true.
 */

export function ConfirmDialog({
  open,
  title,
  consequences,
  confirmLabel = 'Confirm',
  cancelLabel = 'Cancel',
  busy = false,
  onConfirm,
  onCancel,
}: {
  open: boolean
  title: string
  consequences: string[]
  confirmLabel?: string
  cancelLabel?: string
  busy?: boolean
  onConfirm: () => void
  onCancel: () => void
}): ReactElement | null {
  if (!open) return null
  return (
    <div className="dialog-backdrop" role="presentation" onClick={onCancel}>
      <div
        className="dialog"
        role="alertdialog"
        aria-modal="true"
        aria-label={title}
        onClick={event => event.stopPropagation()}
      >
        <h2>{title}</h2>
        <ul>
          {consequences.map(item => (
            <li key={item}>{item}</li>
          ))}
        </ul>
        <div className="row">
          <button type="button" className="secondary" disabled={busy} onClick={onCancel}>
            {cancelLabel}
          </button>
          <button type="button" className="danger" disabled={busy} onClick={onConfirm}>
            {busy ? 'Working…' : confirmLabel}
          </button>
        </div>
      </div>
    </div>
  )
}
