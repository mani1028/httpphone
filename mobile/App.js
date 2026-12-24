import React, { useEffect, useState } from 'react'
import {
  Alert, AppState, Modal, NativeModules, Pressable, SafeAreaView,
  ScrollView, StatusBar, StyleSheet, Switch, Text, TextInput, View,
} from 'react-native'

import { visibleRefresh } from './visibleRefresh'
import { LogoSplash, Wordmark } from './LogoMark'
import { Icon } from './Icons'
import { StatGrid, TabIntro } from './StatsUI'
import { ActivityList } from './ActivityUI'
import { WhatsAppCard } from './WhatsAppUI'
import { CARD_PADDING, DANGER, SECTION_GAP, SPACE } from './theme'
import {
  SetupScreen, SetupChecklist, SetupReminder, PortalQuickSetup, portalFeaturesPending, SmsLimitBanner, SmsSafetyCard,
  ensureStartPermissions, grantAll, grantItem,
  missingPermissionTitles, usePermissionRows,
} from './SetupUI'
import { TestLabCard } from './TestLabCard'
import { SipDialerTab } from './SipDialerUI'

const gateway = NativeModules.PhoneGateway

const emptyPhone = {
  paired: false, running: false, autostart: false, workspace: '', state: 'Gateway stopped',
  emulator: false, lanHttpAllowed: false, suggestedServer: '', server: '', startedAt: 0, lastSyncAt: 0, jobsHandled: 0,
  charging: false, online: true, batteryUnrestricted: true, batteryLevel: -1, deviceName: '',
  versionName: '', versionCode: 0, releaseBuild: false, sdk: 0,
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

function timeAgo(epochMs) {
  if (!epochMs) return '—'
  const seconds = Math.max(0, Math.floor((Date.now() - epochMs) / 1000))
  if (seconds < 60) return seconds + ' s ago'
  const minutes = Math.floor(seconds / 60)
  if (minutes < 60) return minutes + ' min ago'
  const hours = Math.floor(minutes / 60)
  if (hours < 24) return hours + ' h ago'
  return Math.floor(hours / 24) + ' d ago'
}

function clockTime(epochMs) {
  try {
    return new Date(epochMs).toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' })
  } catch (_) {
    return ''
  }
}

// The workspace roster (phones, per-phone SMS share). Refreshed only when SMS is enabled on this phone.
function useSmsShare(phone) {
  const [share, setShare] = useState(null)
  const hasSms = enabledSet(phone).has('sms')
  useEffect(() => {
    if (!hasSms || !phone.paired) {
      setShare(null)
      return undefined
    }
    let alive = true
    const stop = visibleRefresh(AppState, async () => {
      try {
        const next = await gateway.workspacePhones()
        if (alive) setShare(next)
      } catch (_) {
        if (alive) setShare(null)
      }
    }, 20000)
    return () => { alive = false; stop() }
  }, [phone.running, phone.paired, hasSms])
  return share
}

// The 5 pairing steps, end to end. The at prop is the step the user is on now (1-5).
function PairSteps({ at }) {
  const steps = [
    { n: 1, where: 'Portal', what: 'Generate the code' },
    { n: 2, where: 'Phone', what: 'Address + code' },
    { n: 3, where: 'Phone', what: 'Permissions' },
    { n: 4, where: 'Phone', what: 'Start gateway' },
    { n: 5, where: 'Portal', what: 'Phone shows Online' },
  ]
  return (
    <View style={styles.steps}>
      <Text style={styles.stepsTitle}>Pairing, end to end — 5 steps</Text>
      {steps.map(step => (
        <View key={step.n} style={styles.stepRow}>
          <View style={[styles.stepDot, at === step.n && styles.stepDotNow, at > step.n && styles.stepDotDone]}>
            <Text style={[styles.stepDotText, (at === step.n || at > step.n) && styles.stepDotTextOn]}>{step.n}</Text>
          </View>
          <Text style={[styles.stepText, at === step.n && styles.stepTextNow]}>{step.where} — {step.what}</Text>
        </View>
      ))}
    </View>
  )
}

function ThisPhoneCard({ phone }) {
  const share = useSmsShare(phone)
  const enabled = enabledSet(phone)
  const hasSms = enabled.has('sms')
  const hasVoice = enabled.has('voice')
  const perMinute = (share && share.smsPerMinute) || phone.smsCap || 15
  const smsRate = phone.smsOff ? 'Full SIM (Off)' : `${perMinute}/min of ${phone.smsServerCap || 15}/min`
  const battery = phone.batteryLevel >= 0
    ? phone.batteryLevel + '%' + (phone.charging ? ' · charging' : '')
    : phone.batteryUnrestricted ? 'Unrestricted' : 'Optimized'
  const paused = hasSms && phone.smsResumeAt > 0
  return (
    <View style={styles.card}>
      <Text style={styles.sectionTitle}>This phone</Text>
      {!!phone.workspace && (
        <View style={styles.row}>
          <Text style={styles.rowLabel}>Workspace</Text>
          <Text style={styles.rowValue}>{phone.workspace}</Text>
        </View>
      )}
      <View style={styles.row}>
        <Text style={styles.rowLabel}>Channels</Text>
        <Text style={styles.rowValue}>{channelListText(phone)}</Text>
      </View>
      {(hasSms || hasVoice) && (
        <View style={styles.row}>
          <Text style={styles.rowLabel}>SIM</Text>
          <Text style={styles.rowValue}>{phone.simLabel || `SIM ${phone.selectedSim || 1}`}</Text>
        </View>
      )}
      {hasSms && (
        <View style={styles.row}>
          <Text style={styles.rowLabel}>SMS rate</Text>
          <Text style={styles.rowValue}>{smsRate}</Text>
        </View>
      )}
      <View style={styles.row}>
        <Text style={styles.rowLabel}>Last pull</Text>
        <Text style={styles.rowValue}>{timeAgo(phone.lastSyncAt)}</Text>
      </View>
      <View style={styles.row}>
        <Text style={styles.rowLabel}>Battery</Text>
        <Text style={styles.rowValue}>{battery}</Text>
      </View>
      {paused && (
        <Text accessibilityRole="alert" style={styles.bannerNote}>
          Paused — SMS limit, resumes {clockTime(phone.smsResumeAt)}. Queued messages resume automatically.
        </Text>
      )}
    </View>
  )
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
  const state = phone.state || ''
  const online = phone.running && (/online|ready|sending|dialing/i.test(state) || /^connecting/i.test(state))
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
          <Text style={styles.heroMetaValue} numberOfLines={1}>{phone.deviceLabel || 'Android 01'}</Text>
        </View>
        <View style={styles.heroMetaCol}>
          <Text style={styles.heroMetaLabel}>Network</Text>
          <Text style={styles.heroMetaValue} numberOfLines={1}>{phone.networkLabel || '—'}</Text>
        </View>
      </View>
    </View>
  )
}

function ActivityGrid({ phone }) {
  const cells = [
    { label: 'Total calls', value: String(phone.todayTotal || 0), icon: 'phone' },
    { label: 'Active or ended', value: String(phone.todayAnswered || 0), icon: 'received' },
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

// Activity tab: only jobs this phone handled, scoped to the channels enabled
// on this phone (falling back to all if none known yet). Numbers are masked;
// message text is never stored or shown on the handset.
function ActivityTab({ phone }) {
  const enabled = enabledSet(phone)
  const allKinds = [
    { id: 'messages', channel: 'sms', label: 'Messages' },
    { id: 'calls', channel: 'voice', label: 'Calls' },
    { id: 'whatsapp', channel: 'whatsapp', label: 'WhatsApp' },
  ]
  const kinds = enabled.size ? allKinds.filter(item => enabled.has(item.channel)) : allKinds
  const [kind, setKind] = useState(() => kinds[0]?.id || 'messages')
  useEffect(() => {
    if (!kinds.some(item => item.id === kind)) setKind(kinds[0]?.id || 'messages')
  }, [phone.channelsEnabled.join(','), kind])
  return (
    <View>
      <TabIntro icon="queue" title="Activity" copy="Last 30 days · numbers masked" />
      <View style={styles.kindRow}>
        {kinds.map(item => (
          <Pressable
            key={item.id}
            accessibilityRole="tab"
            accessibilityState={{ selected: kind === item.id }}
            onPress={() => setKind(item.id)}
            style={[styles.kindChip, kind === item.id && styles.kindChipOn]}
          >
            <Text style={[styles.kindChipText, kind === item.id && styles.kindChipTextOn]}>{item.label}</Text>
          </Pressable>
        ))}
      </View>
      <ActivityList kind={kind} />
    </View>
  )
}

function TabBar({ tab, setTab, phone }) {
  const tabs = [
    { id: 'home', label: 'Home', icon: 'home' },
    { id: 'dialer', label: 'Dialer', icon: 'phone' },
    { id: 'activity', label: 'Activity', icon: 'queue' },
    { id: 'settings', label: 'Settings', icon: 'settings' },
  ]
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

function PairPanel({ phone, server, code, notice, busy, setServer, setCode, onConnect }) {
  return <View style={styles.card}>
      <Text style={styles.sectionTitle}>Connect to your portal</Text>
      <Text style={styles.hint}>In the HTTP portal open Phone gateway → Pair a phone. Paste the site URL and code here — one step pairs and starts the gateway.</Text>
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
      <ActionButton
        title={busy ? 'Connecting…' : 'Connect & start gateway'}
        tone="start"
        disabled={busy || ![6, 8].includes(code.length) || !server.trim()}
        onPress={onConnect}
      />
      {!!notice && <Text accessibilityRole="alert" style={styles.error}>{notice}</Text>}
    </View>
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
      {detected.length > 0 && [1, 2].some(slot => !detected.some(sim => sim.slot === slot)) && (
        <Text style={styles.copy}>
          A SIM slot that is not inserted shows as Not detected and cannot be selected. Jobs set to that SIM fail with ‘SIM missing’ — the app never silently sends from the other SIM.
        </Text>
      )}
      {!!phone.simNumber && (
        <Text style={styles.copy}>Selected SIM: {phone.simLabel}{phone.simNumber ? ' · ' + phone.simNumber : ''}</Text>
      )}
    </View>
  )
}

/** The other phones paired to this workspace. Each phone runs its own app; the gateway shares work between them. */
function WorkspacePhones({ phone }) {
  const [roster, setRoster] = useState(null)
  const [failed, setFailed] = useState('')
  useEffect(() => {
    let alive = true
    const stop = visibleRefresh(AppState, async () => {
      try {
        const next = await gateway.workspacePhones()
        if (alive) { setRoster(next); setFailed('') }
      } catch (error) {
        if (alive) setFailed(error?.message || 'Could not load the phone list')
      }
    }, 20000)
    return () => { alive = false; stop() }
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

function SettingsTab({ phone, busy, onStop, onStart, onForget, onFix, onAllowAll, onSmsCap, onSelectSim, onSetAutostart }) {
  const enabled = enabledSet(phone)
  const [showPermissions, setShowPermissions] = useState(null)
  const [showWorkspace, setShowWorkspace] = useState(false)
  const { rows: permissionRows } = usePermissionRows(phone)
  const missing = missingPermissionTitles(permissionRows)
  const permissionsOpen = showPermissions ?? (missing.length > 0)
  const startBlocked = !phone.setupRequiredReady
  const buildLine = phone.versionName
    ? 'build ' + phone.versionName + ' (' + phone.versionCode + ') · ' + (phone.releaseBuild ? 'release' : 'debug')
    : 'build unknown'
  const serviceChips = [
    { id: 'sms', label: 'SMS', on: enabled.has('sms') },
    { id: 'voice', label: 'Calls', on: enabled.has('voice') },
    { id: 'whatsapp', label: 'WhatsApp', on: enabled.has('whatsapp') },
  ]
  const settingsCopy = [phone.deviceLabel, phone.workspace].filter(Boolean).join(' · ')
  return (
    <>
      <TabIntro icon="settings" title="Settings" copy={settingsCopy || 'This phone'} />
      <View style={styles.card}>
        <Text style={styles.sectionTitle}>Connection &amp; pairing</Text>
        <View style={styles.row}><Text style={styles.rowLabel}>Workspace</Text><Text style={styles.rowValue}>{phone.workspace || '—'}</Text></View>
        <View style={styles.row}><Text style={styles.rowLabel}>Server</Text><Text style={[styles.rowValue, styles.addressValue]} numberOfLines={1}>{phone.server || '—'}</Text></View>
        <View style={styles.row}><Text style={styles.rowLabel}>App</Text><Text style={styles.rowValue}>{buildLine}</Text></View>
        <ActionButton title="Enter a new pairing code" tone="start" disabled={busy} onPress={() => Alert.alert('Enter a new pairing code?', 'This removes the current pairing from this phone and the portal. Pair again with a fresh 8-digit code.', [
          { text: 'Cancel', style: 'cancel' },
          { text: 'Remove pairing', style: 'destructive', onPress: onForget },
        ], { cancelable: true })} />
      </View>
      <View style={[styles.card, styles.gatewaySettings]}>
        <View style={styles.settingsGatewayHeader}>
          <View style={styles.simIconWrap}><Icon name="power" size={21} color={BRAND} /></View>
          <View style={styles.settingsToggleCopy}>
            <Text accessibilityRole="header" style={styles.settingsToggleTitle}>Gateway</Text>
            <Text style={styles.settingsMeta}>{phone.state}</Text>
          </View>
        </View>
        <View style={styles.serviceChips}>
          {serviceChips.map(chip => (
            <View key={chip.id} style={[styles.serviceChip, chip.on && styles.serviceChipOn]}>
              <Text style={[styles.serviceChipText, chip.on && styles.serviceChipTextOn]}>{chip.label} · {chip.on ? 'On' : 'Off'}</Text>
            </View>
          ))}
        </View>
        <Text style={styles.hint}>Channels are configured in the portal under Phones.</Text>
        {phone.running
          ? <ActionButton title="Stop gateway" disabled={busy} onPress={onStop} />
          : <ActionButton title="Start gateway" tone="start" disabled={busy || startBlocked} onPress={onStart} />}
        {startBlocked && !phone.running && (
          <Text accessibilityRole="alert" style={styles.error}>
            Allow required permissions below before starting.
          </Text>
        )}
      </View>
      <View style={styles.card}>
        <SettingsToggle title="Permissions"
          summary={missing.length
            ? missing.length + ' ' + (missing.length === 1 ? 'permission needs' : 'permissions need') + ' attention'
            : (portalFeaturesPending(phone).length
              ? portalFeaturesPending(phone).length + ' optional portal setup item' + (portalFeaturesPending(phone).length === 1 ? '' : 's')
              : 'All required checks passed')}
          expanded={permissionsOpen} onPress={() => setShowPermissions(!permissionsOpen)} />
        {permissionsOpen && <SetupChecklist phone={phone} busy={busy} onFix={onFix} embedded />}
        {!permissionsOpen && portalFeaturesPending(phone).length > 0 && (
          <PortalQuickSetup phone={phone} busy={busy} onFix={onFix} />
        )}
        <ActionButton title={busy ? 'Working…' : missing.length === 0 ? 'Everything allowed' : 'Allow all'} tone="start" disabled={busy || missing.length === 0} onPress={onAllowAll} />
      </View>
      {enabled.has('whatsapp') && <WhatsAppCard phone={phone} />}
      {(enabled.has('sms') || enabled.has('voice')) && <SimCard phone={phone} busy={busy} onSelect={onSelectSim} />}
      {enabled.has('sms') && <SmsSafetyCard phone={phone} busy={busy} onChange={onSmsCap} />}
      <View style={styles.card}>
        <View style={styles.switchRow}>
          <View style={styles.switchCopy}>
            <Text style={styles.switchTitle}>Restart after reboot</Text>
            <Text style={styles.settingsMeta}>Automatically restart the gateway after device reboot.</Text>
          </View>
          <Switch
            accessibilityRole="switch"
            accessibilityLabel="Restart after reboot"
            value={phone.autostart}
            disabled={busy}
            onValueChange={onSetAutostart}
            trackColor={{ false: '#e5e7eb', true: BRAND }}
            thumbColor="white"
          />
        </View>
      </View>
      <View style={styles.card}>
        <SettingsToggle title="Device &amp; workspace" expanded={showWorkspace} onPress={() => setShowWorkspace(!showWorkspace)} />
        {showWorkspace && <>
          <View style={styles.row}><Text style={styles.rowLabel}>Model</Text><Text style={styles.rowValue}>{phone.deviceName || '—'}</Text></View>
          <View style={styles.row}><Text style={styles.rowLabel}>Network</Text><Text style={styles.rowValue}>{phone.networkLabel}</Text></View>
          <WorkspacePhones phone={phone} />
        </>}
      </View>
      <Pressable accessibilityRole="button" accessibilityState={{ disabled: busy }} disabled={busy}
        style={[styles.disconnectButton, busy && styles.disabled]}
        onPress={() => Alert.alert('Unpair this phone?', 'This stops the gateway and removes the phone from the portal.', [
          { text: 'Cancel', style: 'cancel' },
          { text: 'Unpair phone', style: 'destructive', onPress: onForget },
        ], { cancelable: true })}>
        <Text style={styles.disconnectText}>Unpair phone</Text>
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
  // Live per-permission states, for the Start-gateway disabled reason on Home.
  const { rows: permissionRows } = usePermissionRows(phone)
  const startMissing = missingPermissionTitles(permissionRows)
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
    const stop = visibleRefresh(AppState, () => update().catch(() => {}), 5000)
    const fallback = setTimeout(() => setLoaded(true), 4000)
    return () => { stop(); clearTimeout(fallback) }
  }, [])

  // Keep capabilities synced with the portal while Settings is open and the gateway service is stopped.
  useEffect(() => {
    if (!gateway || !phone.paired || phone.running || !phone.online || tab !== 'settings') return
    return visibleRefresh(AppState, () => gateway.workspacePhones().then(() => update()).catch(() => {}), 15000)
  }, [phone.paired, phone.running, phone.online, tab])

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
            onConnect={() => perform(async () => {
              await gateway.connectAndStart(server, code)
              setCode('')
              setTab('home')
            })}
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
                  : <>
                      <ActionButton title={busy ? 'Starting…' : 'Start using HTTPPhone'} tone="start" disabled={busy || !phone.setupRequiredReady} onPress={() => perform(startGateway)} />
                      {!phone.setupRequiredReady && (
                        <Text accessibilityRole="alert" style={styles.error}>
                          Allow required permissions in Settings before starting ({startMissing.length ? startMissing.join(', ') : 'required permissions'}).
                        </Text>
                      )}
                    </>}
                {enabledSet(phone).has('sms') && <SmsLimitBanner phone={phone} />}
                <SetupReminder phone={phone} onOpen={() => setTab('settings')} />
                <TestLabCard phone={phone} />
                <ThisPhoneCard phone={phone} />
                {enabledSet(phone).has('voice') && <ActivityGrid phone={phone} />}

              </>
            )}
            {phone.sipCallState === 'ringing_in' && tab !== 'dialer' && (
              <Pressable accessibilityRole="button" onPress={() => setTab('dialer')} style={styles.incomingJump}>
                <Text style={styles.incomingJumpText}>
                  Incoming SIP call{phone.sipRemoteParty ? ' from ' + phone.sipRemoteParty : ''} — Tap to open Dialer
                </Text>
              </Pressable>
            )}
            {tab === 'dialer' && <SipDialerTab phone={phone} />}
            {tab === 'activity' && <ActivityTab phone={phone} />}
            {tab === 'settings' && (
              <SettingsTab
                phone={phone} busy={busy}
                onStop={() => perform(async () => gateway.stop())}
                onStart={() => perform(startGateway)}
                onForget={() => perform(async () => {
                  const previousServer = phone.server
                  await gateway.forget()
                  if (previousServer) setServer(previousServer)
                  setTab('home')
                })}
                onFix={id => perform(async () => { const message = await grantItem(id); if (message) throw new Error(message) })}
                onAllowAll={() => perform(async () => { const message = await grantAll(); if (message) throw new Error(message) })}
                onSelectSim={slot => perform(async () => gateway.selectSim(slot))}
                onSmsCap={cap => perform(async () => gateway.setSmsCap(cap))}
                onSetAutostart={value => perform(async () => gateway.setAutostart(value))}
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
  incomingJump: { backgroundColor: '#15803d', borderRadius: 14, padding: 12, marginBottom: 12, alignItems: 'center' },
  incomingJumpText: { color: '#ffffff', fontSize: 14, fontWeight: '700' },
  content: {
    flexGrow: 1, paddingHorizontal: SPACE.xl, paddingTop: SPACE.lg, paddingBottom: 88,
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
    backgroundColor: BRAND, borderRadius: 28, padding: SPACE.xl, marginBottom: SECTION_GAP,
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
  heroTitle: { color: 'white', fontSize: 26, fontWeight: '700', letterSpacing: -0.6, marginBottom: 6 },
  heroCopy: { color: 'rgba(255,255,255,0.72)', fontSize: 14, marginBottom: 18 },
  heroMeta: { flexDirection: 'row', gap: 18 },
  heroMetaCol: { flex: 1 },
  heroMetaLabel: { color: 'rgba(255,255,255,0.55)', fontSize: 12, marginBottom: 4 },
  heroMetaValue: { color: 'white', fontSize: 15, fontWeight: '700' },
  settingsMeta: { color: MUTED, fontSize: 13, lineHeight: 18 },
  gatewaySettings: { backgroundColor: '#f9fbff', borderColor: '#d8e4fc' },
  settingsGatewayHeader: { flexDirection: 'row', alignItems: 'center', gap: 12 },
  settingsChannels: { color: BRAND, fontSize: 14, fontWeight: '600', marginVertical: 14 },
  settingsToggle: { flexDirection: 'row', alignItems: 'center', gap: 12, minHeight: 48 },
  settingsToggleCopy: { flex: 1, gap: 3 },
  settingsToggleTitle: { color: INK, fontSize: 15, fontWeight: '700' },
  roster: { paddingTop: 16 },
  disconnectButton: { alignItems: 'center', justifyContent: 'center', minHeight: 48 },
  disconnectText: { color: DANGER, fontSize: 14, fontWeight: '700', textAlign: 'center' },
  block: { marginBottom: SECTION_GAP },
  sectionLabel: { color: MUTED, fontSize: 14, fontWeight: '600' },
  sectionTitle: { color: INK, fontSize: 16, fontWeight: '700', letterSpacing: -0.2, marginBottom: 10 },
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
  statValue: { color: INK, fontSize: 22, fontWeight: '700', letterSpacing: -0.5 },
  actionBtn: {
    marginTop: 2, marginBottom: 8, minHeight: 48, borderRadius: 999, backgroundColor: '#e5e7eb',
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
    padding: CARD_PADDING, marginBottom: SECTION_GAP,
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
  // flexShrink so a long label (phone name, gateway address) wraps instead of pushing the value off the row.
  rowLabel: { flexShrink: 1, color: MUTED, fontSize: 14 },
  rowValue: { color: INK, fontSize: 14, fontWeight: '700', flex: 1, textAlign: 'right' },
  rowValueGood: { color: '#15803d' },
  addressValue: { fontSize: 12 },
  steps: { marginBottom: 12 },
  stepsTitle: { color: INK, fontSize: 13, fontWeight: '700', marginBottom: 8 },
  stepRow: { flexDirection: 'row', alignItems: 'center', gap: 10, paddingVertical: 3 },
  stepDot: {
    width: 26, height: 26, borderRadius: 13, backgroundColor: '#eef0f3',
    alignItems: 'center', justifyContent: 'center',
  },
  stepDotNow: { backgroundColor: BRAND },
  stepDotDone: { backgroundColor: BRAND_SOFT },
  stepDotText: { color: MUTED, fontSize: 13, fontWeight: '700' },
  stepDotTextOn: { color: 'white' },
  stepText: { color: MUTED, fontSize: 14 },
  stepTextNow: { color: INK, fontWeight: '700' },
  // flexWrap: the three kind chips are wider than a 320px card, so without wrapping the WhatsApp chip is cut off at the screen edge.
  kindRow: { flexDirection: 'row', flexWrap: 'wrap', gap: 8, marginBottom: 12 },
  kindChip: {
    borderRadius: 999, borderWidth: 1, borderColor: '#dce1eb', paddingHorizontal: 14,
    minHeight: 40, justifyContent: 'center', backgroundColor: 'white',
  },
  kindChipOn: { backgroundColor: BRAND, borderColor: BRAND },
  kindChipText: { color: MUTED, fontSize: 14, fontWeight: '600' },
  kindChipTextOn: { color: 'white' },
  serviceChips: { flexDirection: 'row', flexWrap: 'wrap', gap: 8, marginBottom: 12 },
  serviceChip: {
    borderRadius: 999, borderWidth: 1, borderColor: '#dce1eb', paddingHorizontal: 14,
    minHeight: 40, justifyContent: 'center', backgroundColor: 'white',
  },
  serviceChipOn: { backgroundColor: BRAND_SOFT, borderColor: BRAND },
  serviceChipText: { color: MUTED, fontSize: 14, fontWeight: '700' },
  serviceChipTextOn: { color: BRAND },
  switchRow: { flexDirection: 'row', alignItems: 'center', gap: 12 },
  switchCopy: { flex: 1 },
  switchTitle: { color: INK, fontSize: 15, fontWeight: '700', marginBottom: 2 },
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
