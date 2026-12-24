import type { ComponentType, ReactNode } from 'react'
import {
  Activity, Check, ChevronRight, Code, Copy, Inbox, KeyRound, Layers, LogOut, MessageCircle, MessageSquare, MessageSquareText,
  PhoneCall, Plus, RefreshCw, RotateCw, Search, Send, Settings, ShieldCheck, SlidersHorizontal, Smartphone,
  Trash2, Webhook, X, House, Zap, Gauge,
} from 'lucide-react'
import type { LucideProps } from 'lucide-react'

export type IconType = ComponentType<LucideProps>

/** One place that fixes size, stroke and a11y so every glyph in the portal looks the same. */
export function Icon({ as: Glyph, size = 18, ...rest }: { as: IconType; size?: number } & Omit<LucideProps, 'size'>) {
  return <Glyph size={size} strokeWidth={2} aria-hidden="true" focusable="false" {...rest} />
}

export const icons = {
  add: Plus, chat: MessageSquare, check: Check, chevron: ChevronRight, close: X, copy: Copy, inbox: Inbox, key: KeyRound,
  layers: Layers, logout: LogOut, manage: SlidersHorizontal, phone: PhoneCall, refresh: RefreshCw, rotate: RotateCw,
  search: Search, send: Send, trash: Trash2, whatsapp: MessageCircle, activity: Activity, zap: Zap, gauge: Gauge,
} as const

const pageIcons: Record<string, IconType> = {
  Overview: House,
  Send: Send,
  'Phone gateway': Smartphone,
  'Device logs': Activity,
  SMS: MessageSquare,
  Voice: PhoneCall,
  OTP: ShieldCheck,
  Campaigns: Send,
  WhatsApp: MessageSquareText,
  Integrations: SlidersHorizontal,
  Developers: Code,
  Webhooks: Webhook,
  'API keys': KeyRound,
  Settings: Settings,
  'Android app': Smartphone,
  'How it works': Zap,
}
export const pageIcon = (page: string): IconType => pageIcons[page] ?? Activity

/** Round initial badge; hue is derived from the name so each workspace keeps one colour. */
export function Avatar({ name, size = 36 }: { name: string; size?: number }) {
  const initial = (name.trim()[0] ?? '?').toUpperCase()
  let hue = 0
  for (const char of name) hue = (hue * 31 + char.charCodeAt(0)) % 360
  return <span className="avatar" aria-hidden="true"
    style={{ width: size, height: size, background: `hsl(${hue} 70% 94%)`, color: `hsl(${hue} 60% 30%)` }}>{initial}</span>
}

export function EmptyState({ icon = Inbox, title, children }: { icon?: IconType; title: string; children?: ReactNode }) {
  return <div className="empty-state" role="status">
    <span className="empty-icon"><Icon as={icon} size={22} /></span>
    <strong>{title}</strong>
    {children && <p>{children}</p>}
  </div>
}

/** Text input with a leading glyph (search, phone, ...). */
export function FieldIcon({ icon = Search, children }: { icon?: IconType; children: ReactNode }) {
  return <span className="field-icon"><Icon as={icon} size={16} />{children}</span>
}

/** The HTTPPhone "P" tile. With `animated`, it springs in and signal rings radiate from it (CSS only). */
export function LogoMark({ size = 56, animated = false }: { size?: number; animated?: boolean }) {
  return <span className={`logo-mark${animated ? ' animated' : ''}`} style={{ width: size, height: size }} role="img" aria-label="HTTPPhone logo">
    {animated && <><i className="logo-ring" /><i className="logo-ring" /><i className="logo-ring" /></>}
    <svg viewBox="0 0 64 64" width={size} height={size} aria-hidden="true" focusable="false">
      <rect width="64" height="64" rx="16" fill="#2456d6" />
      <path className="logo-p" transform="translate(-2.25 0)" fill="#fff" fillRule="evenodd"
        d="M22 15H35A11.5 11.5 0 0 1 35 38H30V49H22ZM30 22V31H35A4.5 4.5 0 0 0 35 22Z" />
    </svg>
  </span>
}

export function Brand({ hero = false }: { hero?: boolean }) {
  const wordmark = <img className="wordmark" src="/logo.png" width={196} height={28} alt="HTTPPhone" />
  return hero
    ? <div className="brand brand-hero"><LogoMark size={64} animated />{wordmark}</div>
    : <div className="brand">{wordmark}</div>
}

export function Notice({ children, error = false, info = false }: { children: ReactNode; error?: boolean; info?: boolean }) {
  return <p className={error ? 'notice error' : info ? 'notice info' : 'notice'} role={error ? 'alert' : 'status'}>{children}</p>
}

export function WhatsAppPhoneRequirements() {
  return <div className="notice info whatsapp-requirements">
    <strong>WhatsApp via paired phone (like SMS from the portal)</strong>
    <p>Queue a message here; the HTTPPhone app on the phone opens WhatsApp and taps Send. No Meta API required.</p>
    <p>One-time setup: turn on <strong>HTTPPhone WhatsApp automation</strong> in Android Accessibility, sign in to WhatsApp, disable battery restrictions for HTTPPhone, and allow the screen to unlock when a job runs. Android cannot bypass your lock PIN — keep the phone unlocked or use a short timeout.</p>
    <p>Testing only: “Sent” means Send was pressed on the phone — no delivery or read receipt.</p>
  </div>
}
