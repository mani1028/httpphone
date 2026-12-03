import React, { useState } from 'react'
import { AppState, NativeModules, PermissionsAndroid, Pressable, StyleSheet, Text, View } from 'react-native'
import { AMBER, AMBER_SOFT, DANGER, DANGER_SOFT, BRAND, BRAND_SOFT, INK, LINE, MUTED } from './theme'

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
  if (enabled.has('voice')) items.push(
    { id: 'phone', title: 'Phone calls and SIM access', why: 'Needed to place calls and select the calling SIM.', granted: !!phone.phoneGranted },
  )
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

export const missingItems = phone => setupItems(phone).filter(item => !item.granted)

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

// Asks only for runtime permissions that are actually missing. Returns which required ones Android will no longer
// show a dialog for (never ask again) and which were simply denied this time.
async function requestRuntime(ids) {
  const wanted = []
  const required = []
  for (const id of ids) {
    for (const permission of REQUIRED[id] || []) {
      if (permission && !wanted.includes(permission) && !(await PermissionsAndroid.check(permission))) {
        wanted.push(permission)
        required.push(permission)
      }
    }
  }
  if (!required.length) return { blocked: [], denied: [] }
  const results = await PermissionsAndroid.requestMultiple(wanted)
  return {
    blocked: required.filter(permission => results[permission] === R.NEVER_ASK_AGAIN),
    denied: required.filter(permission => results[permission] === R.DENIED),
  }
}

const BLOCKED_MESSAGE = 'Android will not ask again for this permission. Turn it on in the Permissions screen that just opened, then come back.'
const DENIED_MESSAGE = 'That permission was not allowed. Tap Allow to be asked again.'

// Grants one checklist item. Returns a message when the user must act, otherwise ''.
export async function grantItem(id) {
  if (RUNTIME_IDS.includes(id)) {
    const { blocked, denied } = await requestRuntime([id])
    if (blocked.length) {
      await gateway.openAppSettings()
      return BLOCKED_MESSAGE
    }
    return denied.length ? DENIED_MESSAGE : ''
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

function Pill({ ok }) {
  return (
    <View style={[styles.pill, !ok && styles.pillOff]}>
      <Text style={[styles.pillText, !ok && styles.pillTextOff]}>{ok ? 'Allowed' : 'Needed'}</Text>
    </View>
  )
}

export function SetupChecklist({ phone, busy, onFix }) {
  const items = setupItems(phone)
  return (
    <View>
      {items.map(item => (
        <View
          key={item.id}
          style={styles.item}
        >
          <View style={styles.itemBody}>
            <Text style={styles.itemTitle}>{item.title}</Text>
            <Text style={styles.itemWhy}>{item.why}</Text>
          </View>
          {item.granted ? <Pill ok /> : (
            <Pressable
              accessibilityRole="button"
              accessibilityLabel={`Allow ${item.title}`}
              disabled={busy}
              onPress={() => onFix(item.id)}
              style={[styles.fixBtn, busy && styles.disabled]}
            >
              <Text style={styles.fixText}>Allow</Text>
            </Pressable>
          )}
        </View>
      ))}
    </View>
  )
}

export function SetupScreen({ phone, busy, notice, onAllowAll, onFix, onContinue }) {
  const left = missingItems(phone).length
  return (
    <View style={styles.card}>
      <Text accessibilityRole="header" style={styles.title}>Set up HTTPPhone Gateway</Text>
      <Text style={styles.copy}>
        Allow permissions for the services enabled on this phone.
        You can change them later in Settings.
      </Text>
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
      <Text accessibilityRole="header" style={styles.title}>SMS safety limit</Text>
      <Text style={styles.copy}>
        The same limit as the website (Settings → Sending limit): change it here and the website updates, change it
        there and this phone follows within a few seconds. It never goes above 25 a minute, so Android’s own limit
        (about 30) never has to stop and ask. Extra messages wait on the server and go out automatically; calls are
        not affected.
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
        {cap ? `Sent in the last minute: ${phone.smsUsed} of ${cap} messages.` : 'No limit set. Android may ask for permission after about 30 messages in a minute.'}
        {resume ? ` Waiting until ${resume}.` : ''}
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
  card: { backgroundColor: 'white', borderRadius: 22, borderWidth: 1, borderColor: LINE, padding: 18, marginBottom: 14 },
  title: { color: INK, fontSize: 18, fontWeight: '700', letterSpacing: -0.3, marginBottom: 10 },
  copy: { color: MUTED, fontSize: 14, lineHeight: 21, marginBottom: 14 },
  error: { color: DANGER, marginBottom: 12 },
  item: {
    flexDirection: 'row', alignItems: 'center', gap: 12, paddingVertical: 12,
    borderBottomWidth: StyleSheet.hairlineWidth, borderBottomColor: '#e5e7eb',
  },
  itemBody: { flex: 1 },
  itemTitle: { color: INK, fontSize: 15, fontWeight: '700', marginBottom: 2 },
  itemWhy: { color: MUTED, fontSize: 13, lineHeight: 18 },
  pill: { backgroundColor: BRAND_SOFT, borderRadius: 999, paddingHorizontal: 12, paddingVertical: 6 },
  pillOff: { backgroundColor: AMBER_SOFT },
  pillText: { color: BRAND, fontSize: 12, fontWeight: '700' },
  pillTextOff: { color: AMBER },
  fixBtn: { backgroundColor: BRAND, borderRadius: 999, paddingHorizontal: 16, minHeight: 40, justifyContent: 'center' },
  fixText: { color: 'white', fontSize: 14, fontWeight: '700' },
  primary: {
    marginTop: 14, minHeight: 54, borderRadius: 999, backgroundColor: BRAND, alignItems: 'center', justifyContent: 'center',
  },
  primaryText: { color: 'white', fontSize: 16, fontWeight: '700' },
  secondary: { marginTop: 8, minHeight: 48, alignItems: 'center', justifyContent: 'center' },
  secondaryText: { color: BRAND, fontSize: 15, fontWeight: '700' },
  disabled: { opacity: 0.45 },
  limit: { backgroundColor: DANGER_SOFT, borderRadius: 18, padding: 16, marginBottom: 14 },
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
  reminder: { backgroundColor: AMBER_SOFT, borderRadius: 18, padding: 16, marginBottom: 14 },
  reminderTitle: { color: AMBER, fontSize: 15, fontWeight: '700', marginBottom: 4 },
  reminderCopy: { color: INK, fontSize: 13, lineHeight: 18 },
})
