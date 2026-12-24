// Colors shared by the setup and history screens (App.js keeps its own copy of the same palette).
// Same design system as the portal: blue #2456d6 / dark #1d47b4, ink #17233c.
export const BRAND = '#2456d6'
export const BRAND_DARK = '#1d47b4'
export const BRAND_SOFT = '#eaf0fd'
export const INK = '#141419'
export const INK_BLUE = '#17233c'
export const MUTED = '#6b7280'
export const LINE = '#e5e7eb'
export const BG = '#f4f5f7'
export const DANGER = '#a1261d'
export const DANGER_SOFT = '#f8e8e6'
export const AMBER = '#92400e'
export const AMBER_SOFT = '#fff4d6'
export const SUCCESS = '#15803d'
export const SUCCESS_SOFT = '#e7f6ec'

// Spacing scale — one scale for every mobile screen (4-pt base). Use these
// instead of ad-hoc numbers so card padding, section gaps and row heights
// stay consistent across App.js, SetupUI.js, ActivityUI.js, WhatsAppUI.js
// and StatsUI.js. xs = tight in-row gaps, sm = small gaps (chip/pill
// padding), md = default in-card gaps, lg = card padding + the gap between
// stacked cards/sections, xl = screen horizontal padding, xxl = large gaps.
export const SPACE = { xs: 4, sm: 8, md: 12, lg: 16, xl: 20, xxl: 24 }
// Card padding and the vertical gap between stacked cards/sections.
export const CARD_PADDING = SPACE.lg
export const SECTION_GAP = SPACE.lg
// Compact tiles (StatGrid) use tighter padding than full cards.
export const TILE_PADDING = 14

// Shared type scale — tab titles, section headers, and body text stay aligned
// across Home, Activity, Settings, and the first-run Permissions screen.
export const TYPE = {
  pageTitle: { fontSize: 18, fontWeight: '700', letterSpacing: -0.3 },
  pageMeta: { fontSize: 13, lineHeight: 18 },
  sectionTitle: { fontSize: 16, fontWeight: '700', letterSpacing: -0.2 },
  body: { fontSize: 14, lineHeight: 20 },
  caption: { fontSize: 13, lineHeight: 18 },
  small: { fontSize: 12, lineHeight: 17 },
}

// Cap system font scaling so layout stays consistent on devices with large text.
export const FONT_SCALE_CAP = 1.2
