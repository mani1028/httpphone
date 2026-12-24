import type { ReactElement } from 'react'

/**
 * ProviderPicker — the route picker for Send.
 *
 * Phase 1, NEW file. Not wired into main.tsx yet.
 * App-only model (Space Build v5, Mani's decision 2026-12-08):
 * only Simulator and App / Handset. No Meta Cloud API, no
 * OpenWA, no web call, no Bluetooth, no SIP, no Android
 * Local Server. The selected route is used exactly as shown —
 * the gateway never switches providers automatically.
 */

export type AppRoute = 'handset'

export function ProviderPicker({
  value,
  onChange,
  statusLine,
  disabled = false,
  id = 'send-route',
}: {
  value: AppRoute
  onChange: (next: AppRoute) => void
  /** One short line only, e.g. "2 phones online". */
  statusLine?: string
  disabled?: boolean
  id?: string
}): ReactElement {
  return (
    <div className="field">
      <label htmlFor={id}>Route</label>
      <select
        id={id}
        value={value}
        disabled={disabled}
        onChange={event => onChange(event.target.value as AppRoute)}
      >
        <option value="handset">App (Handset) — your phone&apos;s SIM</option>
      </select>
      {statusLine ? <p className="muted">{statusLine}</p> : null}
    </div>
  )
}
