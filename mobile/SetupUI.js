import React, { useCallback, useEffect, useState } from 'react'
import { AppState, NativeModules, PermissionsAndroid, Pressable, StyleSheet, Text, View } from 'react-native'
import { Icon } from './Icons'
import { TabIntro } from './StatsUI'
import { AMBER, AMBER_SOFT, CARD_PADDING, DANGER, DANGER_SOFT, BRAND, BRAND_SOFT, INK, LINE, MUTED, SECTION_GAP, SUCCESS, SUCCESS_SOFT } from './theme'

const gateway = NativeModules.PhoneGateway
const P = PermissionsAndroid.PERMISSIONS
const R = PermissionsAndroid.RESULTS

// Runtime permissions per checklist item. Only the "required" ones decide whether an item is granted.
const REQUIRED = {
  sms: [P.SEND_SMS, P.RECEIVE_SMS, P.READ_PHONE_STATE],
  phone: [P.CALL_PHONE, P.READ_PHONE_STATE],
  notifications: [P.POST_NOTIFICATIONS],
}
const RUNTIME_IDS = ['sms', 'phone', 'notifications']

// One row per Android permission, channel-scoped: only the rows for the
// channels switched on for this phone are shown. The app only ever asks
// for the channels switched on for that phone — nothing more.
const PERMISSION_ROWS = [
  { id: 'sendSms', permission: P.SEND_SMS, channels: ['sms'], title: 'Send SMS', androidName: 'SEND_SMS', why: 'Send messages from this phone’s SIM.', icon: 'sent' },
  { id: 'receiveSms', permission: P.RECEIVE_SMS, channels: ['sms'], title: 'Receive SMS', androidName: 'RECEIVE_SMS', why: 'Receive replies and delivery reports.', icon: 'received' },
  { id: 'calls', permission: P.CALL_PHONE, channels: ['voice'], title: 'Make calls', androidName: 'CALL_PHONE', why: 'Dial calls from this phone’s SIM.', icon: 'phone' },
  { id: 'phoneState', permission: P.READ_PHONE_STATE, channels: ['sms', 'voice'], title: 'Phone state', androidName: 'READ_PHONE_STATE', why: 'Pick which SIM sends and calls on a dual-SIM phone.', icon: 'sim' },
  { id: 'notifications', permission: P.POST_NOTIFICATIONS, channels: ['any'], title: 'Notifications', androidName: 'POST_NOTIFICATIONS', why: 'The persistent gateway notification — how you know it’s running and stop it (Android 13+).', icon: 'bell' },
]

// Permissions Android will no longer show a dialog for (never ask again),
// learned from request results. A permission that was never asked for is
// Denied, never Blocked: tapping Allow is always safe for it.
const blockedPermissions = new Set()

// Which permission rows apply to this phone right now.
export function permissionRowsFor(phone) {
  const enabled = new Set(phone.channelsEnabled || [])
  return PERMISSION_ROWS.filter(row => {
    if (row.id === 'notifications') return !!phone.notificationsRequired
    return row.channels.some(channel => enabled.has(channel))
  })
}

// Live Granted / Denied / Blocked state for every row that applies.
// The first paint falls back to the native snapshot's group booleans, then
// each permission is checked directly so a half-granted group shows exactly
// which row is still missing.
export function usePermissionRows(phone) {
  const channelKey = (phone.channelsEnabled || []).join(',')
  const [states, setStates] = useState(() => initialStates(phone))
  const refresh = useCallback(async () => {
    const next = {}
    for (const row of permissionRowsFor(phone)) {
      try {
        next[row.id] = (await PermissionsAndroid.check(row.permission))
          ? 'granted'
          : (blockedPermissions.has(row.permission) ? 'blocked' : 'denied')
      } catch (_) {
        next[row.id] = 'denied'
      }
    }
    setStates(current => ({ ...current, ...next }))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [channelKey, phone.notificationsRequired])
  useEffect(() => { refresh() }, [refresh])
  const rows = permissionRowsFor(phone).map(row => ({ ...row, state: states[row.id] || 'denied' }))
  return { rows, refresh }
}

function initialStates(phone) {
  const states = {}
  for (const row of permissionRowsFor(phone)) {
    if (row.id === 'notifications') states[row.id] = phone.notificationsGranted ? 'granted' : 'denied'
    else if (row.id === 'phoneState') states[row.id] = (phone.smsGranted || phone.phoneGranted) ? 'granted' : 'denied'
    else if (row.channels.includes('sms')) states[row.id] = phone.smsGranted ? 'granted' : 'denied'
    else states[row.id] = phone.phoneGranted ? 'granted' : 'denied'
  }
  return states
}

// Titles of the required permissions that are not granted yet, for the
// Start-gateway disabled reason ("Start is off until these are allowed: …").
export function missingPermissionTitles(rows) {
  return rows.filter(row => row.state !== 'granted').map(row => row.title)
}

export function setupItems(phone) {
  const dataCopy = {
    restricted: 'Data Saver is on and blocks this app in the background.',
    exempt: 'Allowed even when Data Saver is on.',
    off: 'Data Saver is off, so nothing is blocked.',
  }
  const enabled = new Set(phone.channelsEnabled || [])
  const items = []
  if (enabled.has('sms')) items.push(
    { id: 'sms', title: 'SMS and SIM access', why: 'Needed to send messages, forward replies and select an SMS SIM.', granted: !!phone.smsGranted },
  )
  if (enabled.has('voice')) {
    items.push(
      { id: 'phone', title: 'Phone calls and SIM access', why: 'Needed to place calls and select the calling SIM.', granted: !!phone.phoneGranted },
    )
  }
  if (phone.notificationsRequired) {
    items.push({ id: 'notifications', title: 'Notifications', why: 'Shows whether the gateway is running in the background.', granted: !!phone.notificationsGranted })
  }
  items.push(
    { id: 'battery', title: 'Unrestricted battery', why: 'Optional. Can help this phone stay reachable with the screen off. Uses more battery.', granted: !!phone.batteryUnrestricted },
    {
      id: 'data', title: 'Background data', granted: !phone.backgroundDataRestricted,
      why: dataCopy[phone.backgroundDataState] || dataCopy.off,
    },
  )
  return items
}

const REQUIRED_SETUP_IDS = new Set(['sms', 'phone', 'notifications'])

/** Permissions that block Start gateway — not battery or WhatsApp. */
export const missingItems = phone =>
  setupItems(phone).filter(item => REQUIRED_SETUP_IDS.has(item.id) && !item.granted)

/** Website-only features: WhatsApp accessibility (optional for Start). */
export function portalFeatureItems(phone) {
  const enabled = new Set(phone.channelsEnabled || [])
  const items = []
  if (enabled.has('whatsapp')) {
    const installed = !!phone.whatsappInstalled
    items.push({
      id: 'whatsappAccess',
      title: 'WhatsApp from portal',
      why: 'Turns on Accessibility so HTTPPhone can tap Send in WhatsApp (testing only).',
      granted: installed && !!phone.whatsappAccessOn,
      statusNote: !installed ? 'Install WhatsApp first.' : (!phone.whatsappAccessOn ? 'Automation is off.' : ''),
      action: 'Open Accessibility',
      quickLabel: 'WhatsApp',
    })
  }
  return items
}

export const portalFeaturesPending = phone => portalFeatureItems(phone).filter(item => !item.granted)

// Resolves after the user comes back from a system screen (or shortly after, if the screen never took focus).
function returnedToApp() {
  return new Promise(resolve => {
    let left = false
    let finished = false
    let sub
    let giveUp
    let noScreen
    const done = () => {
      if (finished) return
      finished = true
      sub?.remove()
      clearTimeout(giveUp)
      clearTimeout(noScreen)
      resolve()
    }
    sub = AppState.addEventListener('change', state => {
      if (state !== 'active') left = true
      else if (left) done()
    })
    giveUp = setTimeout(done, 120000)
    noScreen = setTimeout(() => { if (!left) done() }, 2500)
  })
}

// Asks only for the runtime permissions listed. Returns which ones Android
// will no longer show a dialog for (never ask again) and which were simply
// denied this time. Blocked permissions are remembered so their rows can
// offer App settings instead of asking again.
async function requestPermissions(permissions) {
  const wanted = []
  for (const permission of permissions) {
    if (permission && !wanted.includes(permission) && !(await PermissionsAndroid.check(permission))) {
      wanted.push(permission)
    }
  }
  if (!wanted.length) return { blocked: [], denied: [] }
  const results = await PermissionsAndroid.requestMultiple(wanted)
  const blocked = []
  const denied = []
  for (const permission of wanted) {
    if (results[permission] === R.GRANTED) blockedPermissions.delete(permission)
    else if (results[permission] === R.NEVER_ASK_AGAIN) { blocked.push(permission); blockedPermissions.add(permission) }
    else if (results[permission] === R.DENIED) denied.push(permission)
  }
  return { blocked, denied }
}

// Asks only for runtime permissions that are actually missing. Returns which required ones Android will no longer
// show a dialog for (never ask again) and which were simply denied this time.
async function requestRuntime(ids) {
  const wanted = []
  for (const id of ids) {
    for (const permission of REQUIRED[id] || []) {
      if (permission && !wanted.includes(permission)) wanted.push(permission)
    }
  }
  return requestPermissions(wanted)
}

const BLOCKED_MESSAGE = 'Android will not ask again for this permission. Turn it on in the Permissions screen that just opened, then come back.'
const DENIED_MESSAGE = 'That permission was not allowed. Tap Allow to be asked again.'

// Grants one checklist item. Returns a message when the user must act, otherwise ''.
// Accepts a single-permission row id ('sendSms', 'receiveSms', 'calls',
// 'phoneState', 'notifications') or a group id ('sms', 'phone', 'notifications'),
// or an optional id ('battery', 'data').
export async function grantItem(id) {
  const row = PERMISSION_ROWS.find(entry => entry.id === id)
  if (row) {
    const { blocked, denied } = await requestPermissions([row.permission])
    if (blocked.length) {
      await gateway.openAppSettings()
      return BLOCKED_MESSAGE
    }
    return denied.length ? DENIED_MESSAGE : ''
  }
  if (RUNTIME_IDS.includes(id)) {
    const { blocked, denied } = await requestRuntime([id])
    if (blocked.length) {
      await gateway.openAppSettings()
      return BLOCKED_MESSAGE
    }
    return denied.length ? DENIED_MESSAGE : ''
  }
  if (id === 'whatsappAccess') {
    await gateway.openWhatsAppAccessibility()
    await returnedToApp()
    return ''
  }
  if (id === 'battery') await gateway.requestBatteryUnrestricted()
  else if (id === 'data') await gateway.requestBackgroundData()
  else return ''
  await returnedToApp()
  return ''
}

// One guided pass over everything still missing: runtime permissions together, then each system screen in turn.
export async function grantAll() {
  const current = await gateway.snapshot()
  const runtime = RUNTIME_IDS.filter(id => !isGranted(current, id))
  if (runtime.length) {
    const { blocked, denied } = await requestRuntime(runtime)
    if (blocked.length) {
      await gateway.openAppSettings()
      return BLOCKED_MESSAGE
    }
    if (denied.length) return DENIED_MESSAGE
  }
  for (const id of ['battery', 'data']) {
    if (!isGranted(await gateway.snapshot(), id)) await grantItem(id)
  }
  return ''
}

// Items that do not apply on this Android version (for example notifications before Android 13) count as granted.
function isGranted(phone, id) {
  const item = setupItems(phone).find(entry => entry.id === id)
  return item ? item.granted : true
}

// Start must only ask for what is actually missing, and never open screens for optional items.
export async function ensureStartPermissions() {
  const phone = await gateway.snapshot()
  const missing = RUNTIME_IDS.filter(id => !isGranted(phone, id))
  if (!missing.length) return
  const { blocked } = await requestRuntime(missing)
  const after = await gateway.snapshot()
  if (!isGranted(after, 'notifications')) {
    if (blocked.length) await gateway.openAppSettings()
    throw new Error('Allow notifications before starting the gateway.')
  }
  // Channel permissions are independent. Keep permitted services working and show what needs setup.
}

function StatePill({ state }) {
  if (state === 'granted') {
    return <View style={[styles.pill, styles.pillGranted]}><Text style={[styles.pillText, styles.pillTextGranted]}>Granted</Text></View>
  }
  if (state === 'blocked') {
    return <View style={[styles.pill, styles.pillBlocked]}><Text style={[styles.pillText, styles.pillTextBlocked]}>Blocked</Text></View>
  }
  return <View style={[styles.pill, styles.pillDenied]}><Text style={[styles.pillText, styles.pillTextDenied]}>Denied</Text></View>
}

function PermissionRow({ row, busy, onFix }) {
  const blocked = row.state === 'blocked'
  const granted = row.state === 'granted'
  return (
    <View style={styles.item}>
      <View style={[styles.rowIcon, granted && styles.rowIconGranted, blocked && styles.rowIconBlocked]}>
        <Icon name={row.icon} size={20} color={granted ? SUCCESS : blocked ? DANGER : AMBER} />
      </View>
      <View style={styles.itemBody}>
        <View style={styles.itemHead}>
          <Text style={styles.itemTitle}>{row.title}</Text>
          <StatePill state={row.state} />
        </View>
        <Text style={styles.itemWhy}>{row.why} · {row.androidName}</Text>
        {blocked && (
          <Text style={styles.itemNote}>Android won’t ask again. Open App settings, allow it there, then come back — this row re-checks.</Text>
        )}
        {!granted && (
          <Pressable
            accessibilityRole="button"
            accessibilityLabel={blocked ? `Open App settings to allow ${row.title}` : `Allow ${row.title}`}
            disabled={busy}
            onPress={() => onFix(row.id)}
            style={[styles.fixBtn, blocked && styles.fixBtnSecondary, busy && styles.disabled]}
          >
            <Text style={[styles.fixText, blocked && styles.fixTextSecondary]}>{blocked ? 'Open settings →' : 'Allow →'}</Text>
          </Pressable>
        )}
      </View>
    </View>
  )
}

export function PortalQuickSetup({ phone, busy, onFix }) {
  const pending = portalFeatureItems(phone).filter(item => !item.granted && item.action)
  if (!pending.length) return null
  const run = id => {
    const result = onFix(id)
    if (result && result.then) result.catch(() => {})
  }
  return (
    <View style={styles.quickCard}>
      <Text style={styles.quickTitle}>Portal extras — tap to open</Text>
      {pending.map(item => (
        <Pressable
          key={item.id}
          accessibilityRole="button"
          accessibilityLabel={item.action}
          disabled={busy}
          onPress={() => run(item.id)}
          style={[styles.quickRow, busy && styles.disabled]}
        >
          <Text style={styles.quickRowLabel}>{item.quickLabel || item.title}</Text>
          <Text style={styles.quickRowLink}>{item.action} →</Text>
        </Pressable>
      ))}
    </View>
  )
}

export function SetupChecklist({ phone, busy, onFix, embedded = false }) {
  const { rows, refresh } = usePermissionRows(phone)
  const optional = setupItems(phone).filter(item => item.id === 'battery' || item.id === 'data')
  const portal = portalFeatureItems(phone)
  const fix = id => {
    const result = onFix(id)
    if (result && result.then) result.then(() => refresh()).catch(() => {})
  }
  return (
    <View style={embedded && styles.embeddedChecklist}>
      {!embedded && <Text style={styles.listIntro}>Tap Allow on each row, or use Allow all below.</Text>}
      {rows.map(row => <PermissionRow key={row.id} row={row} busy={busy} onFix={fix} />)}
      {portal.some(item => !item.granted) && (
        <PortalQuickSetup phone={phone} busy={busy} onFix={onFix} />
      )}
      <Text style={styles.optionalTitle}>Battery &amp; data (optional)</Text>
      {optional.map(item => (
        <View key={item.id} style={styles.item}>
          <View style={styles.rowIcon}>
            <Icon name={item.id === 'battery' ? 'battery' : 'globe'} size={20} color={MUTED} />
          </View>
          <View style={styles.itemBody}>
            <View style={styles.itemHead}>
              <Text style={styles.itemTitle}>{item.title}</Text>
              <View style={[styles.pill, item.granted ? styles.pillGranted : styles.pillOptional]}>
                <Text style={[styles.pillText, item.granted ? styles.pillTextGranted : styles.pillTextOptional]}>{item.granted ? 'On' : 'Off'}</Text>
              </View>
            </View>
            <Text style={styles.itemWhy}>{item.why}</Text>
            {!item.granted && (
              <Pressable
                accessibilityRole="button"
                accessibilityLabel={`Open Android settings for ${item.title}`}
                disabled={busy}
                onPress={() => fix(item.id)}
                style={[styles.fixBtn, styles.fixBtnSecondary, busy && styles.disabled]}
              >
                <Text style={[styles.fixText, styles.fixTextSecondary]}>Open Android settings</Text>
              </Pressable>
            )}
          </View>
        </View>
      ))}
      <Text style={styles.neverLine}>Never requested: Contacts, Location, Camera, Storage, Microphone.</Text>
    </View>
  )
}

export function SetupScreen({ phone, busy, notice, onAllowAll, onFix, onContinue }) {
  const left = missingItems(phone).length
  return (
  <>
    <TabIntro
      icon="bell"
      title="Permissions"
      copy="Tap Allow all, then Continue. SIM 2-way for the portal is optional and separate (Connect voice)."
    />
    <View style={styles.card}>
      <SetupChecklist phone={phone} busy={busy} onFix={onFix} />
      {!!notice && <Text accessibilityRole="alert" style={styles.error}>{notice}</Text>}
      <Pressable
        accessibilityRole="button"
        disabled={busy || left === 0}
        onPress={onAllowAll}
        style={[styles.primary, (busy || left === 0) && styles.disabled]}
      >
        <Text style={styles.primaryText}>{busy ? 'Working…' : left === 0 ? 'Everything allowed' : 'Allow all'}</Text>
      </Pressable>
      <Pressable accessibilityRole="button" disabled={busy} onPress={onContinue} style={styles.secondary}>
        <Text style={styles.secondaryText}>{phone.setupRequiredReady ? 'Continue' : 'Skip for now'}</Text>
      </Pressable>
    </View>
  </>
  )
}

// Home banner: shown while Android's SMS safety prompt is the reason messages are failing.
export function SmsLimitBanner({ phone }) {
  const [open, setOpen] = useState(false)
  if (!phone.smsLimitAt && !phone.smsWaitingOnAndroid) return null
  let when = ''
  try {
    when = new Date(phone.smsLimitAt).toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' })
  } catch (_) { /* time is only informational */ }
  return (
    <View style={styles.limit} accessibilityRole="alert">
      <Text style={styles.limitTitle}>Android is asking permission to send many SMS</Text>
      <Text style={styles.limitCopy}>
        Open the prompt on screen and tap Allow. Until you do, Android holds or blocks messages from this phone and
        they show as failed{when ? ` (last blocked ${when})` : ''}.
      </Text>
      <Pressable accessibilityRole="button" onPress={() => setOpen(!open)}>
        <Text style={styles.limitLink}>{open ? 'Hide explanation' : 'Why am I seeing this?'}</Text>
      </Pressable>
      {open && <SmsLimitExplanation />}
    </View>
  )
}

export function SmsLimitExplanation() {
  return (
    <Text style={styles.explain}>
      This is an Android safety limit, not an app permission. Android lets an app that is not your default SMS app
      send about 30 text messages per minute. Past that it pauses and asks you. Tap Allow to continue; Android asks
      again after the next burst, and the app cannot answer or turn it off for you.{'\n\n'}
      Ways to avoid it: keep the SMS safety limit below on (the gateway then holds extra messages for a few seconds and
      sends them as the minute clears), make HTTPPhone your default SMS app in Android settings (no limit, but it
      replaces your messaging app), or on a developer emulator raise Android's limit with adb.
    </Text>
  )
}

export function SmsSafetyCard({ phone, busy, onChange }) {
  const [open, setOpen] = useState(false)
  // One limit shared with the website: tapping a number here updates the portal, and a change in the portal
  // shows up here within a few seconds. "Off" only switches this phone's own safety limit off.
  const options = [
    ...[5, 10, 15, 20, 25].map(value => ({ cap: value, label: `${value} / min`, off: false, value })),
    { cap: 0, label: 'Off', off: true },
  ]
  const cap = phone.smsCap
  let resume = ''
  if (phone.smsResumeAt) {
    try {
      resume = new Date(phone.smsResumeAt).toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' })
    } catch (_) { /* informational */ }
  }
  return (
    <View style={styles.card}>
      <Text accessibilityRole="header" style={styles.title}>SMS speed</Text>
      <Text style={styles.copy}>
        Shared workspace limit (max 25/min safe, or Off for full SIM speed).
      </Text>
      <View style={styles.chips}>
        {options.map(option => {
          const selected = option.off ? phone.smsOff : !phone.smsOff && phone.smsServerCap === option.value
          return (
            <Pressable
              key={option.cap}
              accessibilityRole="button"
              accessibilityState={{ selected, disabled: busy }}
              accessibilityLabel={option.off ? 'Turn the SMS safety limit off' : `Set the shared sending limit to ${option.value} messages per minute`}
              disabled={busy}
              onPress={() => onChange(option.cap)}
              style={[styles.chip, selected && styles.chipOn]}
            >
              <Text style={[styles.chipText, selected && styles.chipTextOn]}>{option.label}</Text>
            </Pressable>
          )
        })}
      </View>
      {!phone.smsOff && ![5, 10, 15, 20, 25].includes(phone.smsServerCap) && (
        <Text style={styles.copy}>The website limit is {phone.smsServerCap} a minute. Pick a value above to change it.</Text>
      )}
      <Text style={styles.copy}>
        {cap ? `Sent in the last minute: ${phone.smsUsed} of ${cap} messages.` : 'Full SIM speed (app limit off). Follows only the workspace limit and carrier rate; Android may ask once after ~30 SMS.'}
        {resume ? ` Paused — SMS limit, resumes ${resume}.` : ''}
      </Text>
      <Pressable accessibilityRole="button" onPress={() => setOpen(!open)}>
        <Text style={styles.limitLink}>{open ? 'Hide explanation' : 'Why does Android ask for permission?'}</Text>
      </Pressable>
      {open && <SmsLimitExplanation />}
    </View>
  )
}

// Home: gentle reminder when the one-time setup was skipped or something was revoked later.
export function SetupReminder({ phone, onOpen }) {
  const left = missingItems(phone).length
  if (!left) return null
  return (
    <Pressable accessibilityRole="button" onPress={onOpen} style={styles.reminder}>
      <Text style={styles.reminderTitle}>Finish phone setup ({left} left)</Text>
      <Text style={styles.reminderCopy}>Open Settings to allow what the gateway still needs to stay online.</Text>
    </Pressable>
  )
}

const styles = StyleSheet.create({
  card: { backgroundColor: 'white', borderRadius: 22, borderWidth: 1, borderColor: LINE, padding: CARD_PADDING, marginBottom: SECTION_GAP },
  title: { color: INK, fontSize: 16, fontWeight: '700', letterSpacing: -0.2, marginBottom: 10 },
  embeddedChecklist: {
    marginTop: 8, paddingTop: 12,
    borderTopWidth: StyleSheet.hairlineWidth, borderTopColor: LINE,
  },
  listIntroEmbedded: { color: MUTED, fontSize: 13, lineHeight: 18, marginBottom: 8 },
  stepLine: { color: BRAND, fontSize: 13, fontWeight: '700', marginBottom: 8 },
  copy: { color: MUTED, fontSize: 14, lineHeight: 21, marginBottom: 14 },
  guidedCopy: { color: MUTED, fontSize: 12, lineHeight: 17, marginTop: 10, textAlign: 'center' },
  error: { color: DANGER, marginBottom: 12 },
  listIntro: { color: MUTED, fontSize: 13, lineHeight: 18, marginBottom: 4 },
  voiceNote: {
    backgroundColor: BRAND_SOFT, borderRadius: 14, padding: 12, marginTop: 8, marginBottom: 4,
  },
  voiceNoteTitle: { color: INK, fontSize: 14, fontWeight: '700', marginBottom: 6 },
  voiceNoteCopy: { color: MUTED, fontSize: 13, lineHeight: 19 },
  optionalTitle: { color: INK, fontSize: 15, fontWeight: '700', marginTop: 16, marginBottom: 4 },
  neverLine: { color: MUTED, fontSize: 12, lineHeight: 17, marginTop: 14 },
  item: {
    flexDirection: 'row', alignItems: 'flex-start', gap: 12, paddingVertical: 12,
    borderBottomWidth: StyleSheet.hairlineWidth, borderBottomColor: '#e5e7eb',
  },
  rowIcon: {
    width: 40, height: 40, borderRadius: 13, backgroundColor: '#eef0f3', alignItems: 'center', justifyContent: 'center',
  },
  rowIconGranted: { backgroundColor: SUCCESS_SOFT },
  rowIconBlocked: { backgroundColor: DANGER_SOFT },
  itemBody: { flex: 1 },
  itemHead: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', gap: 8, marginBottom: 2 },
  // flex: 1 so a long title shrinks instead of pushing the state pill off the row on narrow phones.
  itemTitle: { flex: 1, color: INK, fontSize: 15, fontWeight: '700' },
  itemWhy: { color: MUTED, fontSize: 13, lineHeight: 18 },
  itemNote: { color: INK, fontSize: 12, lineHeight: 17, marginTop: 6 },
  pill: { backgroundColor: BRAND_SOFT, borderRadius: 999, paddingHorizontal: 12, paddingVertical: 6 },
  pillGranted: { backgroundColor: SUCCESS_SOFT },
  pillDenied: { backgroundColor: AMBER_SOFT },
  pillBlocked: { backgroundColor: DANGER_SOFT },
  pillOptional: { backgroundColor: '#eef0f3' },
  pillText: { color: BRAND, fontSize: 12, fontWeight: '700' },
  pillTextGranted: { color: SUCCESS },
  pillTextDenied: { color: AMBER },
  pillTextBlocked: { color: DANGER },
  pillTextOptional: { color: MUTED },
  // Full-width inside the row body: the longest label ("Open Android settings") is wider than the row
  // body on a 320px phone, so a shrink-to-fit button would clip past the card edge.
  fixBtn: { backgroundColor: BRAND, borderRadius: 999, paddingHorizontal: 16, minHeight: 44, justifyContent: 'center', alignItems: 'center', alignSelf: 'stretch', marginTop: 8 },
  fixBtnSecondary: { backgroundColor: 'white', borderWidth: 1, borderColor: BRAND },
  fixText: { color: 'white', fontSize: 14, fontWeight: '700', textAlign: 'center' },
  fixTextSecondary: { color: BRAND },
  primary: {
    marginTop: 14, minHeight: 48, borderRadius: 999, backgroundColor: BRAND, alignItems: 'center', justifyContent: 'center',
  },
  primaryText: { color: 'white', fontSize: 16, fontWeight: '700' },
  secondary: { marginTop: 8, minHeight: 48, alignItems: 'center', justifyContent: 'center' },
  secondaryText: { color: BRAND, fontSize: 15, fontWeight: '700' },
  disabled: { opacity: 0.45 },
  limit: { backgroundColor: DANGER_SOFT, borderRadius: 18, padding: CARD_PADDING, marginBottom: SECTION_GAP },
  limitTitle: { color: DANGER, fontSize: 16, fontWeight: '700', marginBottom: 6 },
  limitCopy: { color: INK, fontSize: 14, lineHeight: 20, marginBottom: 8 },
  limitLink: { color: BRAND, fontWeight: '700', fontSize: 14, paddingVertical: 6 },
  explain: { color: INK, fontSize: 13, lineHeight: 19, marginTop: 6 },
  chips: { flexDirection: 'row', flexWrap: 'wrap', gap: 8, marginBottom: 12 },
  chip: {
    borderRadius: 999, borderWidth: 1, borderColor: LINE, paddingHorizontal: 14, minHeight: 40,
    justifyContent: 'center', backgroundColor: 'white',
  },
  chipOn: { backgroundColor: BRAND, borderColor: BRAND },
  chipText: { color: INK, fontSize: 13, fontWeight: '700' },
  chipTextOn: { color: 'white' },
  reminder: { backgroundColor: AMBER_SOFT, borderRadius: 18, padding: CARD_PADDING, marginBottom: SECTION_GAP },
  reminderTitle: { color: AMBER, fontSize: 15, fontWeight: '700', marginBottom: 4 },
  reminderCopy: { color: INK, fontSize: 13, lineHeight: 18 },
  quickCard: {
    marginTop: 12, padding: 12, borderRadius: 16, backgroundColor: BRAND_SOFT, borderWidth: 1, borderColor: LINE,
  },
  quickTitle: { color: INK, fontSize: 14, fontWeight: '700', marginBottom: 4 },
  quickRow: {
    flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between',
    minHeight: 48, paddingVertical: 10, paddingHorizontal: 14, marginTop: 6,
    borderRadius: 12, backgroundColor: 'white',
  },
  quickRowLabel: { color: INK, fontSize: 15, fontWeight: '600' },
  quickRowLink: { color: BRAND, fontSize: 14, fontWeight: '700' },
})
