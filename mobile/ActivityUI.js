import React, { useCallback, useEffect, useRef, useState } from 'react'
import { AppState, Modal, NativeModules, Pressable, ScrollView, StyleSheet, Text, TextInput, View } from 'react-native'
import { Icon } from './Icons'
import { AMBER, AMBER_SOFT, CARD_PADDING, DANGER, DANGER_SOFT, BRAND, BRAND_SOFT, INK, LINE, MUTED, SECTION_GAP } from './theme'

const gateway = NativeModules.PhoneGateway

export const PAGE_SIZE = 20
const REFRESH_MS = 5000
const MAX_ACTIVITY_PAGE = Math.floor(10000 / PAGE_SIZE)

const humanize = value => value.replace(/_/g, ' ').replace(/\b[a-z]/g, letter => letter.toUpperCase())

// The same status names the website's logs use. "Received" is the phone's own record of inbound SMS.
const SHARED = ['queued', 'dispatching', 'provider_accepted']
const TAIL = ['failed', 'unknown', 'cancelled', 'expired']
const CONFIG = {
  messages: {
    noun: 'messages',
    statuses: [...SHARED, 'sent', 'delivered', ...TAIL, 'received'],
    // What the phone's own journal can answer when the gateway is out of reach.
    local: { all: 'all', sent: 'sent', delivered: 'delivered', failed: 'failed', received: 'inbound' },
  },
  calls: {
    noun: 'calls',
    statuses: [...SHARED, 'ringing', 'answered', 'completed', ...TAIL],
    local: { all: 'all', answered: 'answered', completed: 'answered', failed: 'failed' },
  },
  whatsapp: {
    noun: 'WhatsApp messages',
    // WhatsApp shows no delivery receipts to the phone, so a message ends as Sent or Failed.
    statuses: [...SHARED, 'sent', ...TAIL],
    // The phone keeps no local WhatsApp journal; the gateway is the record.
    local: {},
  },
}
const statusOptions = config => [['all', 'All'], ...config.statuses.map(value => [value, humanize(value)])]
const RANGES = [['today', 'Today'], ['7d', '7 days'], ['30d', '30 days'], ['all', 'All time']]

const STATUS_LABEL = {
  pending: 'Pending', sent: 'Sent', delivered: 'Delivered', failed: 'Failed', forwarded: 'Forwarded', queued: 'Queued',
  ringing: 'Dialing', answered: 'Line active', completed: 'Completed', dispatching: 'Dispatching',
  provider_accepted: 'Accepted', unknown: 'Unknown', cancelled: 'Cancelled', expired: 'Expired',
}
const GOOD = new Set(['delivered', 'answered', 'completed', 'forwarded'])
const NEUTRAL = new Set(['cancelled', 'expired', 'unknown'])

function when(created) {
  try {
    const date = new Date(created)
    const day = date.toLocaleDateString(undefined, { month: 'short', day: 'numeric' })
    const time = date.toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' })
    return `${day}, ${time}`
  } catch (_) {
    return ''
  }
}

function directionIcon(kind) {
  if (kind === 'inbound') return 'received'
  if (kind === 'call') return 'phone'
  if (kind === 'whatsapp') return 'chat'
  return 'sent'
}

function Chip({ label, selected, onPress, accessibilityLabel }) {
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityState={{ selected }}
      accessibilityLabel={accessibilityLabel || label}
      onPress={onPress}
      style={[styles.chip, selected && styles.chipOn]}
    >
      <Text style={[styles.chipText, selected && styles.chipTextOn]}>{label}</Text>
    </Pressable>
  )
}

function StatusPill({ status }) {
  const failed = status === 'failed'
  const neutral = NEUTRAL.has(status)
  return (
    <View style={[styles.pill, GOOD.has(status) && styles.pillGood, failed && styles.pillBad, neutral && styles.pillNeutral]}>
      <Text style={[styles.pillText, GOOD.has(status) && styles.pillTextGood, failed && styles.pillTextBad, neutral && styles.pillTextNeutral]}>
        {STATUS_LABEL[status] || status}
      </Text>
    </View>
  )
}

// A dropdown like the website's Status filter: a button that opens the full list, with a tick on the current choice.
function StatusPicker({ options, value, onPick, noun }) {
  const [open, setOpen] = useState(false)
  const current = options.find(([key]) => key === value)?.[1] || 'All'
  return (
    <View style={styles.pickerWrap}>
      <Text style={styles.pickerLabel}>Status</Text>
      <Pressable
        accessibilityRole="button"
        accessibilityLabel={`Status filter for ${noun}: ${current}. Double tap to change.`}
        accessibilityState={{ expanded: open }}
        onPress={() => setOpen(true)}
        style={styles.picker}
      >
        <Text style={styles.pickerValue}>{current}</Text>
        <Text style={styles.pickerCaret}>▾</Text>
      </Pressable>
      <Modal visible={open} transparent animationType="fade" onRequestClose={() => setOpen(false)}>
        <Pressable accessibilityLabel="Close status list" style={styles.scrim} onPress={() => setOpen(false)}>
          <View style={styles.sheet} onStartShouldSetResponder={() => true}>
            <Text accessibilityRole="header" style={styles.sheetTitle}>Status</Text>
            <ScrollView>
              {options.map(([key, text]) => {
                const selected = key === value
                return (
                  <Pressable
                    key={key}
                    accessibilityRole="menuitem"
                    accessibilityState={{ selected }}
                    onPress={() => { setOpen(false); onPick(key) }}
                    style={[styles.option, selected && styles.optionOn]}
                  >
                    <Text style={[styles.optionTick, selected && styles.optionTextOn]}>{selected ? '✓' : ''}</Text>
                    <Text style={[styles.optionText, selected && styles.optionTextOn]}>{text}</Text>
                  </Pressable>
                )
              })}
            </ScrollView>
          </View>
        </Pressable>
      </Modal>
    </View>
  )
}

function Row({ item }) {
  const time = when(item.created)
  const short = String(item.id || '').slice(0, 8)
  return (
    <View
      style={styles.item}
      accessible
      accessibilityLabel={`${item.detail}, ${STATUS_LABEL[item.status] || item.status}, ${time}${item.reason ? `. ${item.reason}` : ''}`}
    >
      <View style={styles.glyphBadge}><Icon name={directionIcon(item.kind)} size={18} color={BRAND} /></View>
      <View style={styles.itemBody}>
        <Text style={styles.itemTitle} numberOfLines={1}>{item.detail}</Text>
        <Text style={styles.itemSub} numberOfLines={1}>{time}{short ? ` · ID ${short}` : ''}</Text>
        {!!item.reason && <Text style={styles.reason}>{item.reason}</Text>}
      </View>
      <StatusPill status={item.status} />
    </View>
  )
}

// Paged, filterable history over the phone's local journal. `kind` is "messages", "calls" or "whatsapp".
export function ActivityList({ kind }) {
  const config = CONFIG[kind]
  const [status, setStatus] = useState('all')
  const [range, setRange] = useState('all')
  const [text, setText] = useState('')
  const [query, setQuery] = useState('')
  const [page, setPage] = useState(0)
  const [data, setData] = useState({ items: [], total: 0, hasMore: false })
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  // "gateway" = the same list the website shows; "phone" = only what this phone saved (gateway unreachable).
  const [source, setSource] = useState('gateway')
  const latest = useRef(0)
  const lastQuery = useRef('')

  // Wait for a pause in typing before querying.
  useEffect(() => {
    const timer = setTimeout(() => {
      const next = text.trim()
      if (next === lastQuery.current) return
      lastQuery.current = next
      setQuery(next)
      setPage(0)
    }, 300)
    return () => clearTimeout(timer)
  }, [text])

  const load = useCallback(async () => {
    const id = ++latest.current
    try {
      if (!gateway?.activityPage) throw new Error('History is only available in the Android app.')
      const offset = page * PAGE_SIZE
      let result
      let from = 'gateway'
      // Received texts and searches by message ID live only on the phone; everything else comes from the gateway.
      const phoneOnly = status === 'received' || /[^+0-9]/.test(query)
      if (!phoneOnly && gateway.serverActivity) {
        try {
          result = await gateway.serverActivity(kind, status, query, range, offset, PAGE_SIZE)
        } catch (_) {
          result = null
        }
      }
      if (!result) {
        from = phoneOnly ? 'gateway' : 'phone'
        const localStatus = config.local[status]
        // Queued, cancelled and expired jobs are only known to the gateway, so there is nothing to list offline.
        result = localStatus === undefined
          ? { items: [], total: 0, hasMore: false }
          : await gateway.activityPage(kind, localStatus, query, range, offset, PAGE_SIZE)
      }
      if (id !== latest.current) return
      setSource(from)
      if (result.items.length === 0 && page > 0 && page * PAGE_SIZE >= result.total) {
        setPage(Math.max(0, Math.ceil(result.total / PAGE_SIZE) - 1))
        return
      }
      setData({ items: result.items || [], total: result.total || 0, hasMore: !!result.hasMore })
      setError('')
    } catch (e) {
      if (id === latest.current) setError(e.message || 'Could not load history.')
    } finally {
      if (id === latest.current) setLoading(false)
    }
  }, [kind, status, query, range, page])

  useEffect(() => {
    setLoading(true)
    void load()
    // Quietly refresh the latest page while the app is open.
    const timer = page === 0
      ? setInterval(() => { if (AppState.currentState === 'active') void load() }, REFRESH_MS)
      : undefined
    return () => {
      clearInterval(timer)
      latest.current++
    }
  }, [load, page])

  const options = statusOptions(config)
  const filtered = status !== 'all' || range !== 'all' || query !== ''
  const pages = Math.max(1, Math.min(Math.ceil(data.total / PAGE_SIZE), MAX_ACTIVITY_PAGE + 1))
  const from = data.total === 0 ? 0 : page * PAGE_SIZE + 1
  const to = page * PAGE_SIZE + data.items.length
  const canGoBack = !loading && page > 0
  const canGoNext = !loading && data.hasMore && page < MAX_ACTIVITY_PAGE

  function pick(setter) {
    return value => { setter(value); setPage(0) }
  }

  function clear() {
    setStatus('all')
    setRange('all')
    setText('')
    lastQuery.current = ''
    setQuery('')
    setPage(0)
  }

  return (
    <View style={styles.card}>
      <View style={styles.historyHead}>
        <Text accessibilityRole="header" style={styles.title}>History</Text>
        <Pressable accessibilityRole="button" accessibilityLabel="Refresh activity" accessibilityState={{ disabled: loading }}
          disabled={loading} onPress={() => { setLoading(true); void load() }} style={styles.refreshButton}>
          <Text style={[styles.link, loading && styles.disabled]}>Refresh</Text>
        </Pressable>
      </View>
      <StatusPicker options={options} value={status} onPick={pick(setStatus)} noun={config.noun} />
      <TextInput
        accessibilityLabel="Search by number or ID"
        value={text}
        onChangeText={setText}
        autoCapitalize="none"
        autoCorrect={false}
        placeholder="Search number or ID"
        placeholderTextColor="#9ca3af"
        style={styles.input}
        returnKeyType="search"
      />
      <Text style={styles.hint}>Numbers are masked on this phone. Search by the digits you can see, or by ID.</Text>
      {source === 'phone' && (
        <Text accessibilityLiveRegion="polite" style={styles.offline}>
          Can’t reach the gateway, so this shows what is saved on this phone. Queued, cancelled and expired jobs appear again when you are back online.
        </Text>
      )}
      <View style={styles.chips}>
        {RANGES.map(([value, label]) => (
          <Chip key={value} label={label} selected={range === value} onPress={() => pick(setRange)(value)}
            accessibilityLabel={`Date range: ${label}`} />
        ))}
      </View>

      {!!error && (
        <View accessibilityRole="alert" style={styles.errorBox}>
          <Text style={styles.errorText}>Could not load history: {error}</Text>
          <Pressable accessibilityRole="button" onPress={() => { setLoading(true); void load() }}>
            <Text style={styles.link}>Try again</Text>
          </Pressable>
        </View>
      )}
      {loading && <Text accessibilityRole="progressbar" style={styles.empty}>Loading page {page + 1}…</Text>}
      {!loading && !error && data.items.length === 0 && (
        <View>
          <Text style={styles.empty}>
            {filtered ? `No ${config.noun} match these filters.` : `No ${config.noun} through this gateway yet.`}
          </Text>
          {filtered && (
            <Pressable accessibilityRole="button" onPress={clear}><Text style={styles.link}>Clear filters</Text></Pressable>
          )}
        </View>
      )}
      {!loading && !error && data.items.map(item => <Row key={`${item.kind}-${item.id}`} item={item} />)}

      {(data.total > 0 || page > 0) && (
        <View style={styles.footer}>
          {!loading && !error && <Text accessibilityLiveRegion="polite" style={styles.footText}>
            Showing {from}–{to} of {data.total}{filtered ? ' (filtered)' : ''}
          </Text>}
          {(pages > 1 || page > 0) && <View style={styles.pager}>
            <Pressable
              accessibilityRole="button"
              accessibilityLabel="Previous page"
              accessibilityState={{ disabled: !canGoBack }}
              disabled={!canGoBack}
              onPress={() => setPage(page - 1)}
              style={[styles.pageBtn, !canGoBack && styles.disabled]}
            >
              <Text style={styles.pageText}>Previous</Text>
            </Pressable>
            <Text style={styles.pageCount}>{page + 1} / {pages}</Text>
            <Pressable
              accessibilityRole="button"
              accessibilityLabel="Next page"
              accessibilityState={{ disabled: !canGoNext }}
              disabled={!canGoNext}
              onPress={() => setPage(page + 1)}
              style={[styles.pageBtn, !canGoNext && styles.disabled]}
            >
              <Text style={styles.pageText}>Next</Text>
            </Pressable>
          </View>}
        </View>
      )}
    </View>
  )
}

// Privacy header for the Activity tab: only this phone's jobs, masked numbers, no message text.
export function ActivityPrivacyNote() {
  return (
    <Text style={styles.privacy}>Only jobs this phone handled. Numbers are masked and message text is never stored or shown on the handset.</Text>
  )
}

// Space "About unknown" card: a job whose result was never reported because
// the phone went quiet mid-job. Re-sending with a new idempotency key risks a duplicate.
export function UnknownExplainer() {
  return (
    <View style={styles.unknown}>
      <Text style={styles.unknownTitle}>About “unknown”</Text>
      <Text style={styles.unknownCopy}>
        This phone went quiet mid-job, so the gateway can’t tell if that SMS was sent. Don’t re-send from the portal with a new idempotency key — the original key protects you from a duplicate.
      </Text>
    </View>
  )
}

const styles = StyleSheet.create({
  card: { backgroundColor: 'white', borderRadius: 22, borderWidth: 1, borderColor: LINE, padding: CARD_PADDING, marginBottom: SECTION_GAP },
  historyHead: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', gap: 10, marginBottom: 6 },
  title: { color: INK, fontSize: 16, fontWeight: '700', letterSpacing: -0.2 },
  refreshButton: { minHeight: 44, paddingHorizontal: 6, justifyContent: 'center' },
  chips: { flexDirection: 'row', flexWrap: 'wrap', gap: 8, marginBottom: 12 },
  chip: {
    borderRadius: 999, borderWidth: 1, borderColor: LINE, paddingHorizontal: 14, minHeight: 40,
    justifyContent: 'center', backgroundColor: 'white',
  },
  chipOn: { backgroundColor: BRAND, borderColor: BRAND },
  chipText: { color: INK, fontSize: 13, fontWeight: '700' },
  chipTextOn: { color: 'white' },
  input: {
    color: INK, borderColor: '#d1d5db', borderWidth: 1, borderRadius: 14, minHeight: 48,
    paddingHorizontal: 12, marginBottom: 6, backgroundColor: '#fff',
  },
  hint: { color: MUTED, fontSize: 12, lineHeight: 17, marginBottom: 12 },
  item: {
    flexDirection: 'row', alignItems: 'center', gap: 10, paddingVertical: 12,
    borderBottomWidth: StyleSheet.hairlineWidth, borderBottomColor: '#e5e7eb',
  },
  glyphBadge: { width: 36, height: 36, borderRadius: 12, backgroundColor: BRAND_SOFT, alignItems: 'center', justifyContent: 'center' },
  itemBody: { flex: 1 },
  itemTitle: { color: INK, fontSize: 14, fontWeight: '700' },
  itemSub: { color: MUTED, fontSize: 12, marginTop: 2 },
  reason: { color: DANGER, fontSize: 12, lineHeight: 17, marginTop: 4 },
  pill: { backgroundColor: AMBER_SOFT, borderRadius: 999, paddingHorizontal: 10, paddingVertical: 5 },
  pillGood: { backgroundColor: BRAND_SOFT },
  pillBad: { backgroundColor: DANGER_SOFT },
  pillNeutral: { backgroundColor: '#ece8de' },
  pillTextNeutral: { color: MUTED },
  pickerWrap: { marginBottom: 12 },
  pickerLabel: { color: MUTED, fontSize: 12, fontWeight: '700', marginBottom: 6 },
  picker: {
    flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', minHeight: 48, borderRadius: 14,
    borderWidth: 1, borderColor: '#d1d5db', backgroundColor: '#fff', paddingHorizontal: 14,
  },
  pickerValue: { color: INK, fontSize: 15, fontWeight: '600' },
  pickerCaret: { color: MUTED, fontSize: 14 },
  scrim: { flex: 1, backgroundColor: 'rgba(0,0,0,0.35)', justifyContent: 'center', padding: 20 },
  sheet: { backgroundColor: 'white', borderRadius: 18, paddingVertical: 10, maxHeight: '80%' },
  sheetTitle: { color: MUTED, fontSize: 12, fontWeight: '700', paddingHorizontal: 18, paddingVertical: 8 },
  option: { flexDirection: 'row', alignItems: 'center', minHeight: 46, paddingHorizontal: 12, marginHorizontal: 8, borderRadius: 10 },
  optionOn: { backgroundColor: BRAND },
  optionTick: { width: 26, color: INK, fontSize: 16, fontWeight: '700' },
  optionText: { color: INK, fontSize: 16 },
  optionTextOn: { color: 'white', fontWeight: '700' },
  offline: { color: AMBER, backgroundColor: AMBER_SOFT, borderRadius: 12, padding: 10, fontSize: 12, lineHeight: 17, marginBottom: 12 },
  pillText: { color: AMBER, fontSize: 12, fontWeight: '700' },
  pillTextGood: { color: BRAND },
  pillTextBad: { color: DANGER },
  empty: { color: MUTED, fontSize: 14, lineHeight: 21, paddingVertical: 8 },
  privacy: { color: MUTED, fontSize: 13, lineHeight: 19, marginBottom: 12 },
  unknown: { backgroundColor: '#eef0f3', borderRadius: 16, padding: CARD_PADDING, marginBottom: SECTION_GAP },
  unknownTitle: { color: INK, fontSize: 15, fontWeight: '700', marginBottom: 4 },
  unknownCopy: { color: MUTED, fontSize: 13, lineHeight: 19 },
  link: { color: BRAND, fontWeight: '700', fontSize: 14, paddingVertical: 8 },
  errorBox: { backgroundColor: DANGER_SOFT, borderRadius: 12, padding: 12, marginBottom: 8 },
  errorText: { color: DANGER, fontSize: 13 },
  footer: { marginTop: 12 },
  footText: { color: MUTED, fontSize: 13, marginBottom: 10 },
  pager: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  pageBtn: {
    flex: 1, minHeight: 44, paddingHorizontal: 6, borderRadius: 999, backgroundColor: BRAND_SOFT, alignItems: 'center', justifyContent: 'center',
  },
  pageCount: { color: INK, fontSize: 13, fontVariant: ['tabular-nums'], textAlign: 'center' },
  pageText: { color: BRAND, fontSize: 14, fontWeight: '700' },
  disabled: { opacity: 0.4 },
})
