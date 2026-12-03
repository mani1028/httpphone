import React, { useEffect, useState } from 'react'
import {
  Alert, AppState, NativeModules, Pressable, SafeAreaView,
  ScrollView, StatusBar, StyleSheet, Text, TextInput, View,
} from 'react-native'

import { ActivityList } from './ActivityUI'
import { LogoSplash, Wordmark } from './LogoMark'
import { Icon } from './Icons'
import { StatGrid, TabIntro } from './StatsUI'
import { WhatsAppTab } from './WhatsAppUI'
import { DANGER } from './theme'
import {
  SetupScreen, SetupChecklist, SetupReminder, SmsLimitBanner, SmsSafetyCard,
  ensureStartPermissions, grantAll, grantItem, missingItems,
} from './SetupUI'

const gateway = NativeModules.PhoneGateway

const emptyPhone = {
  paired: false, running: false, autostart: false, workspace: '', state: 'Gateway stopped',
  emulator: false, lanHttpAllowed: false, suggestedServer: '', server: '', startedAt: 0, lastSyncAt: 0, jobsHandled: 0,
  charging: false, online: true, batteryUnrestricted: true, deviceName: '',
  deviceLabel: 'Android 01', networkLabel: '—', selectedSim: 1, simNumber: '', simLabel: 'Primary SIM',
  simReady: false, sims: [], todayTotal: 0, todayAnswered: 0, todayUnanswered: 0, todayTalkMinutes: 0,
  todaySmsSent: 0, todaySmsFailed: 0, todaySmsDelivered: 0, todaySmsInbound: 0,
  // Setup defaults to "done" so the checklist never flashes before the first native snapshot arrives.
  setupDone: true, setupRequiredReady: true, setupAllReady: true, smsGranted: true, phoneGranted: true,
  notificationsRequired: false, notificationsGranted: true, backgroundDataRestricted: false, backgroundDataState: 'off',
  smsLimitAt: 0, smsWaitingOnAndroid: false, smsCap: 15, smsServerCap: 15, smsOff: false, smsUsed: 0, smsResumeAt: 0,
  channelsEnabled: [], channelsKnown: false,
}

function IconSignal() {
  return (
    <View style={styles.signalIcon}>
      {[6, 10, 14].map((h, i) => (
        <View key={i} style={[styles.signalBar, { height: h }]} />
      ))}
    </View>
  )
}

function IconPower() {
  return <View style={styles.powerGlyph}><Icon name="power" size={20} color={INK} /></View>
}

// A tab-bar icon: a vector outline that turns brand blue inside a soft pill when its tab is active.
function NavIcon({ name, active }) {
  return (
    <View style={[styles.navGlyphWrap, active && styles.navGlyphActive]}>
      <Icon name={name} size={22} color={active ? BRAND : MUTED} stroke={active ? 2.2 : 1.9} />
    </View>
  )
}

function enabledSet(phone) {
  return new Set(phone.channelsEnabled || [])
}

function channelListText(phone, forCopy = false) {
  const enabled = enabledSet(phone)
  const names = []
  if (enabled.has('sms')) names.push('SMS')
  if (enabled.has('voice')) names.push(forCopy ? 'calls' : 'Voice')
  if (enabled.has('whatsapp')) names.push('WhatsApp')
  if (names.length === 0) return forCopy ? 'jobs' : 'None'
  if (!forCopy) return names.join(', ')
  if (names.length === 1) return names[0]
  return `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`
}

function Header({ onSettings }) {
  return (
    <View style={styles.header}>
      <View>
        <Wordmark width={176} />
        <Text style={styles.brandSub}>Personal phone gateway</Text>
      </View>
      <Pressable accessibilityRole="button" accessibilityLabel="Settings" style={styles.gearBtn} onPress={onSettings}>
        <Icon name="settings" size={24} color={INK} />
      </Pressable>
    </View>
  )
}

function Hero({ phone }) {
  const online = phone.running && /online|ready|sending|dialing/i.test(phone.state || '')
  const channels = channelListText(phone, true)
  const title = !phone.paired
    ? 'Pair to begin'
    : phone.running
      ? (online && !/setup needed|no services enabled/i.test(phone.state) ? `Ready for ${channels}` : phone.state)
      : phone.autostart ? 'Gateway interrupted' : 'Gateway stopped'
  const status = !phone.paired
    ? 'Not paired'
    : phone.running
      ? (online ? 'Gateway online' : 'Reconnecting')
      : 'Gateway offline'
  return (
    <View style={[styles.hero, !phone.running && styles.heroIdle]}>
      <View style={styles.heroTop}>
        <View style={styles.heroStatus}>
          <View style={[styles.pulse, online ? styles.pulseOn : styles.pulseOff]} />
          <Text style={styles.heroStatusText}>{status}</Text>
        </View>
        <IconSignal />
      </View>
      <Text style={styles.heroTitle}>{title}</Text>
      <Text style={styles.heroCopy}>
        {phone.running
          ? 'You can close this screen. The gateway stays active while its notification is present.'
          : phone.paired && phone.autostart
            ? 'Tap Start gateway if Android stopped it. Jobs wait while this phone is offline.'
            : !phone.channelsKnown ? 'Waiting to sync this phone’s services from the portal.'
              : enabledSet(phone).size === 0 ? 'No services are enabled. Change this phone’s services in the portal.'
                : `Your phone handles ${channels} for this workspace.`}
      </Text>
      <View style={styles.heroMeta}>
        <View style={styles.heroMetaCol}>
          <Text style={styles.heroMetaLabel}>Device</Text>
          <Text style={styles.heroMetaValue}>{phone.deviceLabel || 'Android 01'}</Text>
        </View>
        <View style={styles.heroMetaCol}>
          <Text style={styles.heroMetaLabel}>Network</Text>
          <Text style={styles.heroMetaValue}>{phone.networkLabel || '—'}</Text>
        </View>
      </View>
    </View>
  )
}

function ActivityGrid({ phone }) {
  const cells = [
    { label: 'Total calls', value: String(phone.todayTotal || 0), icon: 'phone' },
    { label: 'Answered', value: String(phone.todayAnswered || 0), icon: 'received' },
    { label: 'Unanswered', value: String(phone.todayUnanswered || 0), icon: 'close', tone: phone.todayUnanswered ? 'bad' : 'brand' },
    { label: 'Talk time', value: `${phone.todayTalkMinutes || 0}m`, icon: 'clock' },
  ]
  return (
    <View style={styles.block}>
      <Text style={styles.sectionTitle}>Today’s activity</Text>
      <StatGrid items={cells} />
    </View>
  )
}

function ActionButton({ title, onPress, disabled, tone = 'stop' }) {
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityState={{ disabled }}
      disabled={disabled}
      onPress={onPress}
      style={[
        styles.actionBtn,
        tone === 'start' && styles.actionStart,
        disabled && styles.disabled,
      ]}
    >
      {tone === 'stop' ? <IconPower /> : null}
      <Text style={[styles.actionText, tone === 'start' && styles.actionStartText]}>{title}</Text>
    </Pressable>
  )
}

function TabBar({ tab, setTab, phone }) {
  const enabled = enabledSet(phone)
  const tabs = [
    { id: 'home', label: 'Home', icon: 'home' },
    enabled.has('sms') && { id: 'messages', label: 'Messages', icon: 'mail' },
    enabled.has('voice') && { id: 'calls', label: 'Calls', icon: 'phone' },
    enabled.has('whatsapp') && { id: 'whatsapp', label: 'WhatsApp', icon: 'chat' },
    { id: 'settings', label: 'Settings', icon: 'settings' },
  ].filter(Boolean)
  return (
    <View style={styles.tabBar}>
      {tabs.map(item => {
        const active = tab === item.id
        return (
          <Pressable
            key={item.id}
            accessibilityRole="tab"
            accessibilityState={{ selected: active }}
            style={styles.tab}
            onPress={() => setTab(item.id)}
          >
            <NavIcon name={item.icon} active={active} />
            <Text style={[styles.tabLabel, active && styles.tabLabelActive]}>{item.label}</Text>
          </Pressable>
        )
      })}
    </View>
  )
}

const PHONE_SERVICES = [
  { id: 'sms', title: 'SMS' },
  { id: 'voice', title: 'Voice' },
  { id: 'whatsapp', title: 'WhatsApp' },
]

function PairPanel({ phone, server, code, notice, busy, setServer, setCode, onPair }) {
  const [selection, setSelection] = useState(null)
  const toggle = id => setSelection(current => current?.includes(id)
    ? current.filter(item => item !== id) : [...(current || []), id])
  const validSelection = selection === null || selection.length > 0
  return <View style={styles.card}>
      <Text style={styles.sectionTitle}>Connect this phone</Text>
      <Text style={styles.hint}>In your HTTPPhone portal, open Phones → Add phone. Enter the server address and the 8-digit code here.</Text>
      <Text style={styles.fieldLabel}>Server address</Text>
      <TextInput
        accessibilityLabel="Server address"
        value={server}
        onChangeText={setServer}
        autoCapitalize="none"
        autoCorrect={false}
        keyboardType="url"
        placeholder={phone.lanHttpAllowed ? (phone.emulator ? 'http://10.0.2.2:8000' : 'http://192.168.1.10:8000') : 'https://gateway.example.com'}
        placeholderTextColor="#9ca3af"
        style={styles.input}
      />
      <Text style={styles.hint}>
        {phone.lanHttpAllowed
          ? (phone.emulator ? 'Wi-Fi test build. Use http://10.0.2.2:8000 to reach your Mac from this emulator.'
            : 'Wi-Fi test build. Use the private HTTP address shown in the portal and stay on the same Wi-Fi.')
          : 'This build requires HTTPS. For a private HTTP Wi-Fi test, install the Wi-Fi test APK from your portal.'}
      </Text>
      <Text style={styles.fieldLabel}>Pairing code</Text>
      <TextInput
        accessibilityLabel="Pairing code"
        value={code}
        onChangeText={text => setCode(text.replace(/\D/g, '').slice(0, 8))}
        keyboardType="number-pad"
        placeholder="8-digit code"
        placeholderTextColor="#9ca3af"
        style={[styles.input, styles.codeInput]}
      />
      <Text style={styles.fieldLabel}>Services on this phone</Text>
      <Text style={styles.hint}>Pick only the services this phone should handle. The pairing code must allow them.</Text>
      <View style={styles.serviceChoices}>
        {[['sms', 'SMS only'], ['voice', 'Calls only']].map(([id, title]) => (
          <Pressable key={id} accessibilityRole="button" accessibilityState={{ selected: selection?.length === 1 && selection[0] === id }}
            disabled={busy} onPress={() => setSelection([id])} style={styles.serviceChoice}>
            <Text style={styles.serviceChoiceText}>{title}</Text>
          </Pressable>
        ))}
      </View>
      <View style={styles.serviceChoices}>
        {PHONE_SERVICES.map(({ id, title }) => {
          const selected = selection?.includes(id) === true
          return (
            <Pressable
              key={id}
              accessibilityRole="checkbox"
              accessibilityLabel={title}
              accessibilityState={{ checked: selected }}
              disabled={busy}
              onPress={() => toggle(id)}
              style={[styles.serviceChoice, selected && styles.serviceChoiceOn]}
            >
              <Text style={[styles.serviceChoiceText, selected && styles.serviceChoiceTextOn]}>{title}</Text>
            </Pressable>
          )
        })}
      </View>
      <Pressable accessibilityRole="button" accessibilityState={{ selected: selection === null }}
        disabled={busy} onPress={() => setSelection(null)}
        style={[styles.serviceChoice, selection === null && styles.serviceChoiceOn]}>
        <Text style={[styles.serviceChoiceText, selection === null && styles.serviceChoiceTextOn]}>Use portal settings</Text>
      </Pressable>
      <Text style={styles.hint}>{selection === null ? 'Using services configured in the portal. Reconnect keeps existing services.' :
        validSelection ? 'Only the services allowed by both your selection and the code will be enabled.' :
          'Select a service or use portal settings to continue.'}</Text>
      <ActionButton
        title={busy ? 'Pairing…' : 'Pair phone'}
        tone="start"
        disabled={busy || ![6, 8].includes(code.length) || !server.trim() || !validSelection}
        onPress={() => onPair(selection)}
      />
      {!!notice && <Text accessibilityRole="alert" style={styles.error}>{notice}</Text>}
    </View>
}

function MessagesTab({ phone }) {
  return (
    <>
      <TabIntro
        icon="mail"
        title="Messages"
        copy="Sent through your connected SIM. Queue them with POST /v1/messages and provider handset."
      />
      <StatGrid items={[
        { label: 'Sent today', value: phone.todaySmsSent || 0, icon: 'sent' },
        { label: 'Delivered', value: phone.todaySmsDelivered || 0, icon: 'check' },
        { label: 'Failed', value: phone.todaySmsFailed || 0, icon: 'alert', tone: phone.todaySmsFailed ? 'bad' : 'quiet' },
        { label: 'Inbound synced', value: phone.todaySmsInbound || 0, icon: 'received', tone: 'quiet' },
      ]} />
      <SmsLimitBanner phone={phone} />
      <ActivityList kind="messages" />
    </>
  )
}

function CallsTab({ phone }) {
  return (
    <>
      <TabIntro
        icon="phone"
        title="Calls"
        copy="Outbound calls use your connected SIM unless a job sets sim_slot."
      />
      <StatGrid items={[
        { label: 'Answered today', value: phone.todayAnswered || 0, icon: 'received' },
        { label: 'Missed today', value: phone.todayUnanswered || 0, icon: 'close', tone: phone.todayUnanswered ? 'bad' : 'quiet' },
        { label: 'Talk time', value: `${phone.todayTalkMinutes || 0}m`, icon: 'clock' },
        { label: 'Jobs this run', value: phone.jobsHandled || 0, icon: 'hash', tone: 'quiet' },
      ]} />
      <ActivityList kind="calls" />
    </>
  )
}

// Which SIM sends SMS and places calls. Chosen once here and used everywhere, so no other screen needs a picker.
function SimCard({ phone, busy, onSelect }) {
  const enabled = enabledSet(phone)
  const hasSms = enabled.has('sms')
  const hasVoice = enabled.has('voice')
  if (!hasSms && !hasVoice) return null
  const detected = phone.sims || []
  const selected = phone.selectedSim || 1
  const simTitle = hasSms && hasVoice ? 'SIM for SMS and calls' : hasSms ? 'SIM for SMS' : 'SIM for calls'
  const simCopy = hasSms && hasVoice
    ? 'Every message and call from the API uses this SIM unless a job names another one.'
    : hasSms
      ? 'Every SMS from the API uses this SIM unless a job names another one.'
      : 'Every call from the API uses this SIM unless a job names another one.'
  return (
    <View style={styles.card}>
      <Text style={styles.sectionTitle}>{simTitle}</Text>
      <Text style={styles.copy}>{simCopy}</Text>
      <View style={styles.simChoices}>
        {[1, 2].map(slot => {
          const info = detected.find(sim => sim.slot === slot)
          const missing = detected.length > 0 && !info
          const on = selected === slot
          return (
            <Pressable
              key={slot}
              accessibilityRole="radio"
              accessibilityState={{ selected: on, disabled: busy || missing }}
              accessibilityLabel={`SIM ${slot}${info?.label ? `, ${info.label}` : ''}${missing ? ', not detected' : ''}`}
              disabled={busy || missing}
              onPress={() => !on && onSelect(slot)}
              style={[styles.simChoice, on && styles.simChoiceOn, missing && styles.disabled]}
            >
              <View style={[styles.simChoiceIcon, on && styles.simChoiceIconOn]}>
                <Icon name="sim" size={22} color={on ? 'white' : MUTED} />
              </View>
              <Text style={[styles.simChoiceTitle, on && styles.simChoiceTitleOn]}>SIM {slot}</Text>
              <Text style={[styles.simChoiceSub, on && styles.simChoiceSubOn]} numberOfLines={1}>
                {missing ? 'Not detected' : (info?.label || (on ? 'In use' : 'Available'))}
              </Text>
            </Pressable>
          )
        })}
      </View>
    </View>
  )
}

/** The other phones paired to this workspace. Each phone runs its own app; the gateway shares work between them. */
function WorkspacePhones({ phone }) {
  const [roster, setRoster] = useState(null)
  const [failed, setFailed] = useState('')
  useEffect(() => {
    let alive = true
    const load = () => {
      if (AppState.currentState !== 'active') return
      void gateway.workspacePhones()
        .then(next => { if (alive) { setRoster(next); setFailed('') } })
        .catch(error => { if (alive) setFailed(error?.message || 'Could not load the phone list') })
    }
    load()
    const timer = setInterval(load, 20000)
    const wake = AppState.addEventListener('change', state => { if (state === 'active') load() })
    return () => { alive = false; clearInterval(timer); wake.remove() }
  }, [phone.running])
  if (roster && roster.phones.length < 2 && !failed) return null
  return (
    <View style={styles.roster}>
      <Text accessibilityRole="header" style={styles.sectionTitle}>Phones in this workspace</Text>
      {roster?.phones.map((item, index) => (
        <View key={`${item.name}-${index}`} style={styles.row}>
          <Text style={styles.rowLabel}>{item.self ? `${item.name} (this phone)` : item.name}</Text>
          <Text style={styles.rowValue}>{item.online ? 'Online' : 'Offline'}</Text>
        </View>
      ))}
      {roster && (
        <>
          <Text style={styles.hint}>{roster.phones.length} of {roster.maxPhones} phones paired.</Text>
          {enabledSet(phone).has('sms') && (
            <View style={styles.row}>
              <Text style={styles.rowLabel}>This phone sends up to</Text>
              <Text style={styles.rowValue}>{roster.smsPerMinute} SMS a minute</Text>
            </View>
          )}
        </>
      )}
      {!roster && !failed && <Text style={styles.hint}>Loading…</Text>}
      {!!failed && <Text accessibilityRole="alert" style={styles.error}>{failed}</Text>}
    </View>
  )
}

function SettingsToggle({ title, summary, expanded, onPress }) {
  return (
    <Pressable accessibilityRole="button" accessibilityState={{ expanded }} onPress={onPress} style={styles.settingsToggle}>
      <View style={styles.settingsToggleCopy}>
        <Text style={styles.settingsToggleTitle}>{title}</Text>
        {!!summary && <Text style={styles.settingsMeta}>{summary}</Text>}
      </View>
      <Text style={styles.link}>{expanded ? 'Hide' : 'Show'}</Text>
    </Pressable>
  )
}

function SettingsTab({ phone, busy, onStop, onStart, onForget, onFix, onSmsCap, onSelectSim, onConnectionSettings }) {
  const enabled = enabledSet(phone)
  const [showPermissions, setShowPermissions] = useState(null)
  const [showWorkspace, setShowWorkspace] = useState(false)
  const [showCallConnection, setShowCallConnection] = useState(false)
  const missing = missingItems(phone).length
  const permissionsOpen = showPermissions ?? (missing > 0)
  return (
    <>
      <View style={styles.settingsHeading}>
        <Text accessibilityRole="header" style={styles.settingsTitle}>Settings</Text>
        <Text style={styles.settingsMeta}>{phone.deviceLabel}{phone.workspace ? ` · ${phone.workspace}` : ''}</Text>
      </View>
      <View style={[styles.card, styles.gatewaySettings]}>
        <View style={styles.settingsGatewayHeader}>
          <View style={styles.simIconWrap}><Icon name="power" size={21} color={BRAND} /></View>
          <View style={styles.settingsToggleCopy}>
            <Text accessibilityRole="header" style={styles.settingsToggleTitle}>Gateway</Text>
            <Text style={styles.settingsMeta}>{phone.state}</Text>
          </View>
        </View>
        <Text style={styles.settingsChannels}>{phone.channelsKnown ? `Services · ${channelListText(phone)}` : 'Syncing services from the portal…'}</Text>
        {phone.running
          ? <ActionButton title="Stop gateway" disabled={busy} onPress={onStop} />
          : <ActionButton title="Start gateway" tone="start" disabled={busy} onPress={onStart} />}
      </View>
      <View style={styles.card}>
        <SettingsToggle title="Permissions and background access"
          summary={missing ? `${missing} ${missing === 1 ? 'setting needs' : 'settings need'} attention` : 'All checks passed'}
          expanded={permissionsOpen} onPress={() => setShowPermissions(!permissionsOpen)} />
        {permissionsOpen && <SetupChecklist phone={phone} busy={busy} onFix={onFix} />}
      </View>
      {(enabled.has('sms') || enabled.has('voice')) && <SimCard phone={phone} busy={busy} onSelect={onSelectSim} />}
      {enabled.has('voice') && <View style={styles.card}>
        <SettingsToggle title="Call connection" summary={phone.online ? 'Phone network connected' : 'Phone network offline'}
          expanded={showCallConnection} onPress={() => setShowCallConnection(!showCallConnection)} />
        {showCallConnection && <>
          <Text style={styles.settingsMeta}>For SIM + AI calls, pair your phone with the Bluetooth bridge and enable Phone calls for that device. The portal tracks the call.</Text>
          <ActionButton title="Open Bluetooth settings" disabled={busy} onPress={() => onConnectionSettings('bluetooth')} />
          <ActionButton title="Open internet settings" disabled={busy} onPress={() => onConnectionSettings('internet')} />
        </>}
      </View>}
      {enabled.has('sms') && <SmsSafetyCard phone={phone} busy={busy} onChange={onSmsCap} />}
      <View style={styles.card}>
        <SettingsToggle title="Connection details" expanded={showWorkspace} onPress={() => setShowWorkspace(!showWorkspace)} />
        {showWorkspace && <>
          <View style={styles.row}><Text style={styles.rowLabel}>Model</Text><Text style={styles.rowValue}>{phone.deviceName || '—'}</Text></View>
          <View style={styles.row}><Text style={styles.rowLabel}>Network</Text><Text style={styles.rowValue}>{phone.networkLabel}</Text></View>
          <View style={styles.row}><Text style={styles.rowLabel}>Server</Text><Text style={styles.rowValue}>{phone.server || '—'}</Text></View>
          <View style={styles.row}><Text style={styles.rowLabel}>Restart after reboot</Text><Text style={styles.rowValue}>{phone.autostart ? 'On' : 'Off'}</Text></View>
          <WorkspacePhones phone={phone} />
        </>}
      </View>
      <Pressable accessibilityRole="button" accessibilityState={{ disabled: busy }} disabled={busy}
        style={[styles.disconnectButton, busy && styles.disabled]}
        onPress={() => Alert.alert('Forget this phone?', 'This stops the gateway on this phone. You’ll need a new pairing code from the portal to reconnect.', [
          { text: 'Cancel', style: 'cancel' },
          { text: 'Forget phone', style: 'destructive', onPress: onForget },
        ], { cancelable: true })}>
        <Text style={styles.disconnectText}>Forget this phone</Text>
      </Pressable>
    </>
  )
}

export default function App() {
  const [phone, setPhone] = useState(emptyPhone)
  const [server, setServer] = useState('')
  const [code, setCode] = useState('')
  const [notice, setNotice] = useState('')
  const [busy, setBusy] = useState(false)
  const [tab, setTab] = useState('home')
  // Avoid flashing the pairing form before the first native status arrives.
  const [loaded, setLoaded] = useState(!gateway)

  async function update() {
    if (!gateway) return
    const next = await gateway.snapshot()
    const channels = []
    const raw = next.channelsEnabled || []
    for (let i = 0; i < raw.length; i++) channels.push(raw[i])
    const merged = {
      ...emptyPhone, ...next, sims: next.sims || [],
      channelsEnabled: channels,
    }
    // The gateway keeps working in the background; only redraw when something the screen shows has changed.
    setPhone(current => (JSON.stringify(current) === JSON.stringify(merged) ? current : merged))
    setServer(current => current.trim() ? current : (next.suggestedServer || current))
    setLoaded(true)
  }

  useEffect(() => {
    let timer
    let inFlight = false
    let stopped = false
    const refresh = async () => {
      if (stopped || inFlight || (AppState.currentState && AppState.currentState !== 'active')) return
      inFlight = true
      try { await update() } catch { /* Next visible tick retries. */ } finally {
        inFlight = false
        if (!stopped && AppState.currentState === 'active') timer = setTimeout(refresh, 1500)
      }
    }
    const wake = AppState.addEventListener('change', state => {
      clearTimeout(timer)
      if (state === 'active') void refresh()
    })
    void refresh()
    const fallback = setTimeout(() => setLoaded(true), 4000)
    return () => { stopped = true; clearTimeout(timer); clearTimeout(fallback); wake.remove() }
  }, [])

  // Keep capabilities synced with the portal even while the gateway service is stopped.
  useEffect(() => {
    if (!gateway || !phone.paired || phone.running || !phone.online) return
    const sync = () => {
      if (AppState.currentState !== 'active') return
      void gateway.workspacePhones().then(() => update()).catch(() => {})
    }
    sync()
    const timer = setInterval(sync, 10000)
    const wake = AppState.addEventListener('change', state => { if (state === 'active') sync() })
    return () => { clearInterval(timer); wake.remove() }
  }, [phone.paired, phone.running, phone.online])

  // If a capability is removed in the portal while viewing its tab, return to Home immediately.
  useEffect(() => {
    const enabled = enabledSet(phone)
    if (
      (tab === 'messages' && !enabled.has('sms')) ||
      (tab === 'calls' && !enabled.has('voice')) ||
      (tab === 'whatsapp' && !enabled.has('whatsapp'))
    ) {
      setTab('home')
    }
  }, [tab, phone.channelsEnabled])

  async function perform(work) {
    setBusy(true)
    setNotice('')
    try {
      if (!gateway) throw new Error('Install the Android companion to control this phone.')
      await work()
      await update()
    } catch (error) {
      setNotice(error.message || 'Could not update gateway.')
    } finally {
      setBusy(false)
    }
  }

  // Start only asks for runtime permissions that are still missing (never battery or data screens).
  async function startGateway() {
    await ensureStartPermissions()
    await gateway.start()
  }

  async function finishSetup() {
    await gateway.completeSetup()
  }

  return (
    <SafeAreaView style={styles.shell}>
      <ScrollView contentContainerStyle={styles.content} keyboardShouldPersistTaps="handled">
        <Header onSettings={() => phone.paired && setTab('settings')} />
        {!!notice && <Text accessibilityRole="alert" style={styles.bannerError}>{notice}</Text>}
        {!loaded ? (
          <Text accessibilityRole="progressbar" style={styles.copy}>Loading…</Text>
        ) : !phone.paired ? (
          <PairPanel
            phone={phone} server={server} code={code} notice={notice} busy={busy}
            setServer={setServer} setCode={setCode}
            onPair={selection => perform(async () => { await gateway.pair(server, code, selection); setCode(''); setTab('home') })}
          />
        ) : !phone.setupDone ? (
          <SetupScreen
            phone={phone} busy={busy} notice={notice}
            onAllowAll={() => perform(async () => { const message = await grantAll(); if (message) throw new Error(message) })}
            onFix={id => perform(async () => { const message = await grantItem(id); if (message) throw new Error(message) })}
            onContinue={() => perform(finishSetup)}
          />
        ) : (
          <>
            {tab === 'home' && (
              <>
                <Hero phone={phone} />
                {phone.running
                  ? <ActionButton title={busy ? 'Stopping…' : 'Stop gateway'} disabled={busy} onPress={() => perform(async () => gateway.stop())} />
                  : <ActionButton title={busy ? 'Starting…' : 'Start gateway'} tone="start" disabled={busy} onPress={() => perform(startGateway)} />}
                {enabledSet(phone).has('sms') && <SmsLimitBanner phone={phone} />}
                {enabledSet(phone).has('sms') && phone.smsResumeAt > 0 && (
                  <Text accessibilityRole="alert" style={styles.bannerNote}>
                    SMS briefly paused to stay under Android’s limit ({phone.smsUsed} in the last minute). Queued messages resume automatically.
                  </Text>
                )}
                <SetupReminder phone={phone} onOpen={() => setTab('settings')} />
                {enabledSet(phone).has('voice') && <ActivityGrid phone={phone} />}

              </>
            )}
            {tab === 'messages' && enabledSet(phone).has('sms') && <MessagesTab phone={phone} />}
            {tab === 'calls' && enabledSet(phone).has('voice') && <CallsTab phone={phone} />}
            {tab === 'whatsapp' && enabledSet(phone).has('whatsapp') && <WhatsAppTab phone={phone} />}
            {tab === 'settings' && (
              <SettingsTab
                phone={phone} busy={busy}
                onStop={() => perform(async () => gateway.stop())}
                onStart={() => perform(startGateway)}
                onForget={() => perform(async () => { await gateway.forget(); setTab('home') })}
                onFix={id => perform(async () => { const message = await grantItem(id); if (message) throw new Error(message) })}
                onSelectSim={slot => perform(async () => gateway.selectSim(slot))}
                onConnectionSettings={kind => perform(() => gateway.openCallConnectionSettings(kind))}
                onSmsCap={cap => perform(async () => gateway.setSmsCap(cap))}
              />
            )}
          </>
        )}
      </ScrollView>
      {phone.paired && <TabBar tab={tab} setTab={setTab} phone={phone} />}
      <StatusBar barStyle="dark-content" backgroundColor="#ffffff" />
      <LogoSplash ready={loaded} />
    </SafeAreaView>
  )
}

const BRAND = '#2456d6'
const BRAND_SOFT = '#eaf0fd'
const CREAM = '#f4f5f7'
const INK = '#141419'
const MUTED = '#6b7280'

const styles = StyleSheet.create({
  shell: { flex: 1, backgroundColor: CREAM },
  content: {
    flexGrow: 1, paddingHorizontal: 20, paddingTop: 14, paddingBottom: 88,
    width: '100%', maxWidth: 520, alignSelf: 'center',
  },
  header: {
    flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', marginBottom: 14,
  },
  brandRow: { flexDirection: 'row', alignItems: 'center', gap: 12 },
  brandText: { color: INK, fontSize: 22, fontWeight: '700', letterSpacing: -0.5 },
  brandSub: { color: MUTED, fontSize: 13, marginTop: 5 },
  gearBtn: {
    width: 40, height: 40, borderRadius: 20, alignItems: 'center', justifyContent: 'center',
  },
  glyph: { fontSize: 22, color: INK },
  lineGlyph: { fontSize: 15, color: BRAND, fontWeight: '600' },
  powerGlyph: { marginRight: 8 },
  hero: {
    backgroundColor: BRAND, borderRadius: 28, padding: 20, marginBottom: 14,
  },
  heroIdle: { backgroundColor: '#3a4f82' },
  heroTop: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', marginBottom: 14 },
  heroStatus: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  pulse: { width: 8, height: 8, borderRadius: 999 },
  pulseOn: { backgroundColor: '#7dffb3' },
  pulseOff: { backgroundColor: '#d9a441' },
  heroStatusText: { color: 'rgba(255,255,255,0.86)', fontSize: 14, fontWeight: '600' },
  signalIcon: { flexDirection: 'row', alignItems: 'flex-end', gap: 3, height: 16 },
  signalBar: { width: 3, borderRadius: 2, backgroundColor: 'rgba(255,255,255,0.85)' },
  heroTitle: { color: 'white', fontSize: 32, fontWeight: '700', letterSpacing: -0.8, marginBottom: 6 },
  heroCopy: { color: 'rgba(255,255,255,0.72)', fontSize: 14, marginBottom: 18 },
  heroMeta: { flexDirection: 'row', gap: 18 },
  heroMetaCol: { flex: 1 },
  heroMetaLabel: { color: 'rgba(255,255,255,0.55)', fontSize: 12, marginBottom: 4 },
  heroMetaValue: { color: 'white', fontSize: 15, fontWeight: '700' },
  settingsHeading: { gap: 4, marginBottom: 16 },
  settingsTitle: { color: INK, fontSize: 28, fontWeight: '700', letterSpacing: -0.7 },
  settingsMeta: { color: MUTED, fontSize: 14, lineHeight: 20 },
  gatewaySettings: { backgroundColor: '#f9fbff', borderColor: '#d8e4fc' },
  settingsGatewayHeader: { flexDirection: 'row', alignItems: 'center', gap: 12 },
  settingsChannels: { color: BRAND, fontSize: 14, fontWeight: '600', marginVertical: 14 },
  settingsToggle: { flexDirection: 'row', alignItems: 'center', gap: 12, minHeight: 48 },
  settingsToggleCopy: { flex: 1, gap: 3 },
  settingsToggleTitle: { color: INK, fontSize: 16, fontWeight: '700' },
  roster: { paddingTop: 16 },
  disconnectButton: { alignItems: 'center', justifyContent: 'center', minHeight: 48 },
  disconnectText: { color: DANGER, fontSize: 14, fontWeight: '700' },
  block: { marginBottom: 14 },
  sectionLabel: { color: MUTED, fontSize: 14, fontWeight: '600' },
  sectionTitle: { color: INK, fontSize: 18, fontWeight: '700', letterSpacing: -0.3, marginBottom: 10 },
  simHead: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', marginBottom: 8 },
  simSelect: {
    flexDirection: 'row', alignItems: 'center', gap: 6,
    backgroundColor: 'white', borderRadius: 999, paddingHorizontal: 12, paddingVertical: 7,
    borderWidth: 1, borderColor: '#e5e7eb',
  },
  simSelectText: { color: INK, fontSize: 13, fontWeight: '700' },
  chevron: { color: MUTED, fontSize: 12 },
  simMenu: {
    backgroundColor: 'white', borderRadius: 14, borderWidth: 1, borderColor: '#e5e7eb',
    marginBottom: 10, overflow: 'hidden',
  },
  simMenuItem: { paddingHorizontal: 14, paddingVertical: 12, borderBottomWidth: StyleSheet.hairlineWidth, borderBottomColor: '#e5e7eb' },
  simMenuText: { color: INK, fontSize: 14, fontWeight: '600' },
  simCard: {
    backgroundColor: 'white', borderRadius: 18, borderWidth: 1, borderColor: '#e5e7eb',
    padding: 14, flexDirection: 'row', alignItems: 'center', gap: 12,
  },
  simChoices: { flexDirection: 'row', gap: 10 },
  simChoice: {
    flex: 1, borderRadius: 18, borderWidth: 1.5, borderColor: '#e5e7eb', backgroundColor: 'white', padding: 14, minHeight: 112,
  },
  simChoiceOn: { borderColor: BRAND, backgroundColor: BRAND_SOFT },
  simChoiceIcon: {
    width: 40, height: 40, borderRadius: 13, backgroundColor: '#eef0f3', alignItems: 'center', justifyContent: 'center', marginBottom: 10,
  },
  simChoiceIconOn: { backgroundColor: BRAND },
  simChoiceTitle: { color: INK, fontSize: 16, fontWeight: '700' },
  simChoiceTitleOn: { color: BRAND },
  simChoiceSub: { color: MUTED, fontSize: 12, marginTop: 2 },
  simChoiceSubOn: { color: BRAND },
  simIconWrap: {
    width: 40, height: 40, borderRadius: 12, backgroundColor: BRAND_SOFT,
    alignItems: 'center', justifyContent: 'center',
  },
  simBody: { flex: 1 },
  simTitle: { color: INK, fontSize: 15, fontWeight: '700', marginBottom: 2 },
  simNumber: { color: MUTED, fontSize: 13 },
  readyPill: {
    backgroundColor: BRAND_SOFT, borderRadius: 999, paddingHorizontal: 12, paddingVertical: 6,
  },
  readyPillOff: { backgroundColor: '#fff4d6' },
  readyText: { color: BRAND, fontSize: 12, fontWeight: '700' },
  readyTextOff: { color: '#92400e' },
  grid: { flexDirection: 'row', flexWrap: 'wrap', gap: 10 },
  statCard: {
    width: '47.8%', flexGrow: 1, backgroundColor: 'white', borderRadius: 18,
    borderWidth: 1, borderColor: '#e5e7eb', padding: 14, minHeight: 100,
  },
  statIcon: { marginBottom: 8 },
  statLabel: { color: MUTED, fontSize: 12, marginBottom: 6 },
  statValue: { color: INK, fontSize: 26, fontWeight: '700', letterSpacing: -0.6 },
  actionBtn: {
    marginTop: 2, marginBottom: 8, minHeight: 54, borderRadius: 999, backgroundColor: '#e5e7eb',
    alignItems: 'center', justifyContent: 'center', flexDirection: 'row', paddingHorizontal: 18,
  },
  actionStart: { backgroundColor: BRAND },
  serviceChoices: { flexDirection: 'row', flexWrap: 'wrap', gap: 8, marginBottom: 8 },
  serviceChoice: {
    alignSelf: 'flex-start', borderWidth: 1, borderColor: '#dce1eb', borderRadius: 12,
    paddingHorizontal: 13, minHeight: 44, justifyContent: 'center', marginBottom: 6,
  },
  serviceChoiceOn: { borderColor: BRAND, backgroundColor: BRAND_SOFT },
  serviceChoiceText: { color: MUTED, fontSize: 14, fontWeight: '600' },
  serviceChoiceTextOn: { color: BRAND },
  actionText: { color: INK, fontSize: 16, fontWeight: '700' },
  actionStartText: { color: 'white' },
  disabled: { opacity: 0.45 },
  card: {
    backgroundColor: 'white', borderRadius: 22, borderWidth: 1, borderColor: '#e5e7eb',
    padding: 18, marginBottom: 14,
  },
  copy: { color: MUTED, fontSize: 14, lineHeight: 21, marginBottom: 14 },
  fieldLabel: { color: INK, fontSize: 13, fontWeight: '600', marginBottom: 6 },
  input: {
    color: INK, borderColor: '#d1d5db', borderWidth: 1, borderRadius: 14,
    minHeight: 48, paddingHorizontal: 12, marginBottom: 8, backgroundColor: '#fff',
  },
  codeInput: { letterSpacing: 6, fontSize: 22, fontWeight: '700', textAlign: 'center' },
  hint: { color: MUTED, fontSize: 13, lineHeight: 18, marginBottom: 12 },
  error: { color: '#a1261d', marginTop: 12 },
  bannerNote: {
    color: '#78350f', backgroundColor: '#fff4d6', borderRadius: 12, padding: 12, marginBottom: 12, overflow: 'hidden',
  },
  bannerError: {
    color: '#a1261d', backgroundColor: '#f8e8e6', borderRadius: 12, padding: 12, marginBottom: 12, overflow: 'hidden',
  },
  row: {
    flexDirection: 'row', justifyContent: 'space-between', gap: 12,
    paddingVertical: 12, borderBottomWidth: StyleSheet.hairlineWidth, borderBottomColor: '#e5e7eb',
  },
  rowLabel: { color: MUTED, fontSize: 14 },
  rowValue: { color: INK, fontSize: 14, fontWeight: '700', flex: 1, textAlign: 'right' },
  link: { color: BRAND, fontWeight: '700', fontSize: 15, paddingVertical: 8 },
  tabBar: {
    flexDirection: 'row', backgroundColor: '#f8f9fb', borderTopWidth: 1, borderTopColor: '#e5e7eb',
    paddingHorizontal: 8, paddingTop: 6, paddingBottom: 12, minHeight: 64,
  },
  tab: { flex: 1, alignItems: 'center', gap: 2, minHeight: 48, justifyContent: 'center' },
  navGlyphWrap: {
    width: 56, height: 34, borderRadius: 17, alignItems: 'center', justifyContent: 'center',
  },
  navGlyphActive: { backgroundColor: BRAND_SOFT },
  navGlyph: { fontSize: 16, color: MUTED },
  navGlyphTextActive: { color: BRAND },
  homeGrid: { width: 16, height: 16, flexDirection: 'row', flexWrap: 'wrap', gap: 2 },
  homeCell: { width: 7, height: 7, borderRadius: 2, backgroundColor: BRAND },
  homeCellOff: { backgroundColor: MUTED },
  deviceGlyph: {
    width: 16, height: 12, borderRadius: 3, borderWidth: 1.5, borderColor: MUTED,
  },
  deviceGlyphActive: { borderColor: BRAND },
  tabLabel: { fontSize: 11, color: MUTED, fontWeight: '600' },
  tabLabelActive: { color: BRAND },
})
