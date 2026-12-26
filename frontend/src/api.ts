export type Channel = 'sms' | 'voice' | 'whatsapp'
export type Scope = 'admin' | 'read' | 'dispatch' | 'otp' | 'marketing' | 'optout'
export interface AuthState {
  /** True when the gateway runs in self-hosted local-open mode (./httpphone up): no sign-in needed. */
  local_open?: boolean
  setup_required: boolean
  passkeys: boolean
  session: { username: string; workspace: string; csrf: string; method: string } | null
}
export interface AccountInfo {
  username: string
  workspace: string
  method: string
  passkeys: { id: string; name: string; created: number; last_used: number | null }[]
  sessions: { method: string; created: number; last_seen: number; address: string; agent: string; current: boolean }[]
}
export interface Status {
  workspace: string
  scope: Scope
  /** Set when signed in with a device-bound API key; portal routes SMS/logs to that phone only. */
  key_device?: string
  services: Record<Channel, boolean>
  providers: Record<string, boolean>
  capabilities: {
    web_invite: boolean
    call_audio?: boolean
    dev_sim_voice?: boolean
    sim_bridge_handset_ready?: boolean
  }
  web_agents: string[]
  sim_agents?: string[]
  webhook_enabled: boolean
  android_events_enabled: boolean
  limit_per_minute: number
  limit_default: number
  limit_max: number
  limit_used: number
  phone_sms_per_minute: number
  phone_sms_ceiling: number
  /** This workspace may use the Android Local Server from the gateway configuration. */
  platform_cloud?: boolean
  routing_profile?: 'handset_primary' | 'handset_and_platform'
}
export interface Job {
  id: string
  kind?: string
  channel: Channel
  provider: string
  recipient: string
  status: string
  created: number
  connection_retries: number
  /** Paired-phone jobs only: the id of the phone that sent or will send it. Empty for other routes. */
  phone?: string
  phone_claimed?: boolean
  /** Message (SMS) or spoken text (call). Empty once it has been cleared by the retention setting. */
  text?: string
  /** Web calls only, dispatch/admin keys only: the one-time browser link while the call can still be joined. */
  join_url?: string
}
export interface Timeline extends Job {
  can_end: boolean
  events: { id: number; status: string; detail: string; created: number }[]
}
export interface ApiKey {
  id: string
  name: string
  scope: Scope
  device?: string
  created?: number
  secret_recoverable?: boolean
}
export interface Authorization {
  recipient: string
  channel: Channel
  evidence: string
  updated: number
}
export interface Metrics {
  activity: { channel: Channel; provider: string; status: string; count: number }[]
}
export interface LabCheck {
  id: string
  label: string
  ok: boolean
  detail: string
}
export interface LabReport {
  portal_url: string
  website_url: string
  lan_ip: string | null
  sim_sip_enabled: boolean
  teardown_hint: string
  passed?: boolean
  checks?: LabCheck[]
}
export type Api = <T>(path: string, method?: string, body?: object, idem?: string, meta?: (headers: Headers) => void) => Promise<T>

export class ApiError extends Error {
  constructor(message: string, readonly status: number) { super(message) }
}

/** A Bearer API key, or (empty token) the signed-in account's cookie session with its CSRF token. */
export function apiFor(token: string, csrf = ''): Api {
  return async <T>(path: string, method = 'GET', body?: object, idem?: string, meta?: (headers: Headers) => void): Promise<T> => {
    const headers: Record<string, string> = {}
    if (token) headers.Authorization = `Bearer ${token}`
    else if (csrf && method !== 'GET') headers['X-CSRF-Token'] = csrf
    if (body) headers['Content-Type'] = 'application/json'
    if (idem) headers['Idempotency-Key'] = idem
    const response = await fetch(path, {
      method, headers, body: body ? JSON.stringify(body) : undefined,
      signal: AbortSignal.timeout(15000),
    })
    if (!response.ok) {
      const result = await response.json().catch(() => ({}))
      const detail = typeof result.detail === 'string' ? result.detail :
        Array.isArray(result.detail) ? result.detail.map((item: { loc: string[]; msg: string }) =>
          `${item.loc.at(-1)} – ${item.msg}`).join('. ') : `Request failed (${response.status})`
      throw new ApiError(detail, response.status)
    }
    meta?.(response.headers)
    return response.status === 204 ? undefined as T : response.json()
  }
}

export const label = (value: string) => value.replaceAll('_', ' ').replaceAll(/\b[a-z]/g, letter => letter.toUpperCase())
const dateFormatter = new Intl.DateTimeFormat(undefined, {
  dateStyle: 'medium', timeStyle: 'short',
})

export function date(seconds: number | null | undefined) {
  if (typeof seconds !== 'number') return '—'
  const timestamp = new Date(seconds * 1000)
  return Number.isFinite(timestamp.getTime()) ? dateFormatter.format(timestamp) : '—'
}
