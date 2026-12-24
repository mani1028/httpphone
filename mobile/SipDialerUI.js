import React, { useCallback, useEffect, useState } from 'react'
import {
  AppState, NativeModules, PermissionsAndroid, Pressable, StyleSheet, Switch, Text, TextInput, View,
} from 'react-native'
import { Icon } from './Icons'
import { TabIntro } from './StatsUI'
import {
  BRAND, BRAND_SOFT, CARD_PADDING, DANGER, DANGER_SOFT, INK, LINE, MUTED, SECTION_GAP, SPACE, SUCCESS, SUCCESS_SOFT,
} from './theme'
import { visibleRefresh } from './visibleRefresh'

const gateway = NativeModules.PhoneGateway

const KEYPAD = [
  ['1', '2', '3'],
  ['4', '5', '6'],
  ['7', '8', '9'],
  ['*', '0', '#'],
]

function formatDuration(startedAt) {
  if (!startedAt) return '00:00'
  const secs = Math.max(0, Math.floor((Date.now() - startedAt) / 1000))
  const m = String(Math.floor(secs / 60)).padStart(2, '0')
  const s = String(secs % 60).padStart(2, '0')
  return m + ':' + s
}

export function SipDialerTab({ phone }) {
  const [sip, setSip] = useState(null)
  const [target, setTarget] = useState('*43')
  const [busy, setBusy] = useState(false)
  const [notice, setNotice] = useState('')
  const [showDtmf, setShowDtmf] = useState(false)
  const [showSettings, setShowSettings] = useState(false)
  const [tick, setTick] = useState(0)

  // Manual SIP account override form
  const [server, setServer] = useState('')
  const [port, setPort] = useState('5060')
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [domain, setDomain] = useState('')
  const [formLoaded, setFormLoaded] = useState(false)

  const refresh = useCallback(async () => {
    if (!gateway || !gateway.sipStatus) return
    try {
      const next = await gateway.sipStatus()
      setSip(next)
      if (!formLoaded && next) {
        setServer(next.server || '')
        setPort(String(next.port || 5060))
        setUsername(next.username || '')
        setDomain(next.domain || '')
        setFormLoaded(true)
      }
    } catch (_) {
      // Keep last known snapshot
    }
  }, [formLoaded])

  useEffect(() => {
    const stop = visibleRefresh(AppState, refresh, 2000)
    return stop
  }, [refresh])

  useEffect(() => {
    if (!sip || sip.callState !== 'connected') return undefined
    const timer = setInterval(() => setTick(t => t + 1), 1000)
    return () => clearInterval(timer)
  }, [sip?.callState])

  async function runAction(work) {
    setBusy(true)
    setNotice('')
    try {
      await work()
      await refresh()
    } catch (error) {
      setNotice(error?.message || 'SIP action failed.')
    } finally {
      setBusy(false)
    }
  }

  async function requestMic() {
    const result = await PermissionsAndroid.request(PermissionsAndroid.PERMISSIONS.RECORD_AUDIO)
    if (result !== PermissionsAndroid.RESULTS.GRANTED) {
      throw new Error('Microphone permission is required for two-way SIP call audio.')
    }
  }

  const state = sip?.callState || 'idle'
  const inCall = state === 'dialing' || state === 'ringing_out' || state === 'connected'
  const ringingIn = state === 'ringing_in'
  const registered = !!sip?.registered
  const configured = !!sip?.configured
  const micGranted = sip ? !!sip.micGranted : true
  const pbxLabel = configured ? (sip.username + '@' + sip.server + ':' + sip.port) : 'Waiting for gateway SIP config'

  return (
    <View>
      <TabIntro
        icon="phone"
        title="SIP Dialer"
        copy="Built-in two-way SIP audio for developer testing"
      />

      {!!notice && <Text accessibilityRole="alert" style={styles.error}>{notice}</Text>}
      {!!sip?.lastError && !notice && <Text style={styles.hintError}>{sip.lastError}</Text>}

      {!micGranted && (
        <View style={styles.micCard}>
          <Text style={styles.micTitle}>Allow microphone for SIP audio</Text>
          <Text style={styles.micCopy}>
            HTTPPhone uses standard Android microphone and earpiece/speaker audio for SIP calls — no root or helper apps needed.
          </Text>
          <Pressable
            accessibilityRole="button"
            disabled={busy}
            onPress={() => runAction(requestMic)}
            style={[styles.primaryBtn, busy && styles.disabled]}
          >
            <Text style={styles.primaryBtnText}>Allow microphone</Text>
          </Pressable>
        </View>
      )}

      <View style={styles.card}>
        <View style={styles.statusHeader}>
          <View style={styles.statusCopy}>
            <Text style={styles.sectionTitle}>HTTPPhone SIP status</Text>
            <Text style={styles.meta} numberOfLines={1}>{pbxLabel}</Text>
          </View>
          <View style={[styles.pill, registered ? styles.pillOk : styles.pillOff]}>
            <Text style={[styles.pillText, registered ? styles.pillTextOk : styles.pillTextOff]}>
              {registered ? 'Registered' : configured ? 'Connecting' : 'Not set'}
            </Text>
          </View>
        </View>
        {!!sip?.detail && <Text style={styles.detail}>{sip.detail}</Text>}

        <View style={styles.switchRow}>
          <View style={styles.switchCopy}>
            <Text style={styles.switchTitle}>Auto-answer API calls</Text>
            <Text style={styles.meta}>Automatically answer incoming SIP calls from POST /v1/calls.</Text>
          </View>
          <Switch
            accessibilityRole="switch"
            accessibilityLabel="Auto-answer API calls"
            value={!!sip?.autoAnswer}
            disabled={busy}
            onValueChange={val => runAction(() => gateway.sipSetAutoAnswer(val))}
            trackColor={{ false: '#e5e7eb', true: BRAND }}
            thumbColor="white"
          />
        </View>

        <View style={styles.inlineBtns}>
          <Pressable
            accessibilityRole="button"
            disabled={busy || !configured}
            onPress={() => runAction(() => gateway.sipConnect())}
            style={[styles.secondaryBtn, (busy || !configured) && styles.disabled]}
          >
            <Text style={styles.secondaryBtnText}>Reconnect SIP</Text>
          </Pressable>
          {registered && (
            <Pressable
              accessibilityRole="button"
              disabled={busy}
              onPress={() => runAction(() => gateway.sipDisconnect())}
              style={[styles.secondaryBtn, busy && styles.disabled]}
            >
              <Text style={styles.secondaryBtnText}>Disconnect</Text>
            </Pressable>
          )}
        </View>
      </View>

      {ringingIn && (
        <View style={[styles.card, styles.incomingCard]}>
          <Text style={styles.incomingLabel}>Incoming SIP call</Text>
          <Text style={styles.remoteBig}>{sip.remoteParty || 'HTTPPhone Gateway'}</Text>
          <View style={styles.callActionsRow}>
            <Pressable
              accessibilityRole="button"
              disabled={busy}
              onPress={() => runAction(async () => {
                if (!micGranted) await requestMic()
                await gateway.sipAnswer()
              })}
              style={[styles.answerBtn, busy && styles.disabled]}
            >
              <Text style={styles.answerBtnText}>Answer</Text>
            </Pressable>
            <Pressable
              accessibilityRole="button"
              disabled={busy}
              onPress={() => runAction(() => gateway.sipHangup())}
              style={[styles.hangupBtn, busy && styles.disabled]}
            >
              <Text style={styles.hangupBtnText}>Decline</Text>
            </Pressable>
          </View>
        </View>
      )}

      {inCall && (
        <View style={[styles.card, styles.activeCard]}>
          <Text style={styles.activeLabel}>
            {state === 'connected' ? 'Connected · ' + formatDuration(sip.callStartedAt) : state === 'ringing_out' ? 'Ringing…' : 'Dialing…'}
          </Text>
          <Text style={styles.remoteBig}>{sip.remoteParty || target}</Text>
          <View style={styles.controlsRow}>
            <Pressable
              accessibilityRole="button"
              onPress={() => runAction(() => gateway.sipSetMuted(!sip.muted))}
              style={[styles.ctrlChip, sip.muted && styles.ctrlChipOn]}
            >
              <Text style={[styles.ctrlChipText, sip.muted && styles.ctrlChipTextOn]}>
                {sip.muted ? 'Unmute' : 'Mute'}
              </Text>
            </Pressable>
            <Pressable
              accessibilityRole="button"
              onPress={() => runAction(() => gateway.sipSetSpeaker(!sip.speaker))}
              style={[styles.ctrlChip, sip.speaker && styles.ctrlChipOn]}
            >
              <Text style={[styles.ctrlChipText, sip.speaker && styles.ctrlChipTextOn]}>
                {sip.speaker ? 'Earpiece' : 'Speaker'}
              </Text>
            </Pressable>
            <Pressable
              accessibilityRole="button"
              onPress={() => setShowDtmf(v => !v)}
              style={[styles.ctrlChip, showDtmf && styles.ctrlChipOn]}
            >
              <Text style={[styles.ctrlChipText, showDtmf && styles.ctrlChipTextOn]}>Keypad</Text>
            </Pressable>
          </View>
          {showDtmf && (
            <View style={styles.keypad}>
              {KEYPAD.map((row, idx) => (
                <View key={idx} style={styles.keyRow}>
                  {row.map(digit => (
                    <Pressable
                      key={digit}
                      accessibilityRole="button"
                      onPress={() => gateway.sipSendDtmf(digit).catch(() => {})}
                      style={styles.keyBtn}
                    >
                      <Text style={styles.keyText}>{digit}</Text>
                    </Pressable>
                  ))}
                </View>
              ))}
            </View>
          )}
          <Pressable
            accessibilityRole="button"
            disabled={busy}
            onPress={() => runAction(() => gateway.sipHangup())}
            style={[styles.hangupFullBtn, busy && styles.disabled]}
          >
            <Text style={styles.hangupBtnText}>Hang up</Text>
          </Pressable>
        </View>
      )}

      {!inCall && !ringingIn && (
        <View style={styles.card}>
          <Text style={styles.sectionTitle}>Dial pad &amp; quick test</Text>
          <View style={styles.dialInputRow}>
            <TextInput
              accessibilityLabel="SIP extension or phone number"
              value={target}
              onChangeText={setTarget}
              autoCapitalize="none"
              autoCorrect={false}
              placeholder="*43, echo, or +1..."
              placeholderTextColor="#9ca3af"
              style={styles.dialInput}
            />
            {!!target && (
              <Pressable accessibilityRole="button" onPress={() => setTarget(t => t.slice(0, -1))} style={styles.clearBtn}>
                <Text style={styles.clearBtnText}>⌫</Text>
              </Pressable>
            )}
          </View>

          <View style={styles.keypad}>
            {KEYPAD.map((row, idx) => (
              <View key={idx} style={styles.keyRow}>
                {row.map(digit => (
                  <Pressable
                    key={digit}
                    accessibilityRole="button"
                    onPress={() => setTarget(t => (t + digit).slice(0, 32))}
                    style={styles.keyBtn}
                  >
                    <Text style={styles.keyText}>{digit}</Text>
                  </Pressable>
                ))}
              </View>
            ))}
          </View>

          <View style={styles.callActionsRow}>
            <Pressable
              accessibilityRole="button"
              disabled={busy || !registered || !target.trim()}
              onPress={() => runAction(async () => {
                if (!micGranted) await requestMic()
                await gateway.sipDial(target.trim())
              })}
              style={[styles.answerBtn, (busy || !registered || !target.trim()) && styles.disabled]}
            >
              <Text style={styles.answerBtnText}>SIP Call</Text>
            </Pressable>
            <Pressable
              accessibilityRole="button"
              disabled={busy || !phone.paired}
              onPress={() => runAction(async () => {
                if (!micGranted) await requestMic()
                await gateway.sipTestCall(target.trim(), 'echo')
              })}
              style={[styles.primaryBtn, styles.flexBtn, (busy || !phone.paired) && styles.disabled]}
            >
              <Text style={styles.primaryBtnText}>API Echo Test</Text>
            </Pressable>
          </View>
          <Text style={styles.hint}>
            Dial *43 or echo directly over SIP, or enter an allowlisted E.164 test number and tap API Echo Test to test POST /v1/calls end to end.
          </Text>
        </View>
      )}

      <View style={styles.card}>
        <Pressable
          accessibilityRole="button"
          accessibilityState={{ expanded: showSettings }}
          onPress={() => setShowSettings(v => !v)}
          style={styles.toggleHeader}
        >
          <View style={styles.statusCopy}>
            <Text style={styles.sectionTitle}>SIP account settings</Text>
            <Text style={styles.meta}>
              {sip?.manualOverride ? 'Custom manual SIP account' : 'Auto-provisioned by HTTPPhone gateway'}
            </Text>
          </View>
          <Text style={styles.link}>{showSettings ? 'Hide' : 'Edit'}</Text>
        </Pressable>

        {showSettings && (
          <View style={styles.form}>
            <Text style={styles.fieldLabel}>SIP server host / IP</Text>
            <TextInput
              value={server}
              onChangeText={setServer}
              autoCapitalize="none"
              autoCorrect={false}
              placeholder="192.168.1.10"
              placeholderTextColor="#9ca3af"
              style={styles.input}
            />
            <Text style={styles.fieldLabel}>Port</Text>
            <TextInput
              value={port}
              onChangeText={t => setPort(t.replace(/\D/g, '').slice(0, 5))}
              keyboardType="number-pad"
              placeholder="5060"
              placeholderTextColor="#9ca3af"
              style={styles.input}
            />
            <Text style={styles.fieldLabel}>Username</Text>
            <TextInput
              value={username}
              onChangeText={setUsername}
              autoCapitalize="none"
              autoCorrect={false}
              placeholder="httpphone-sim"
              placeholderTextColor="#9ca3af"
              style={styles.input}
            />
            <Text style={styles.fieldLabel}>Password</Text>
            <TextInput
              value={password}
              onChangeText={setPassword}
              autoCapitalize="none"
              autoCorrect={false}
              secureTextEntry
              placeholder="SIP password"
              placeholderTextColor="#9ca3af"
              style={styles.input}
            />
            <Text style={styles.fieldLabel}>Domain (optional)</Text>
            <TextInput
              value={domain}
              onChangeText={setDomain}
              autoCapitalize="none"
              autoCorrect={false}
              placeholder="Defaults to server host"
              placeholderTextColor="#9ca3af"
              style={styles.input}
            />
            <View style={styles.inlineBtns}>
              <Pressable
                accessibilityRole="button"
                disabled={busy}
                onPress={() => runAction(async () => {
                  const p = parseInt(port || '5060', 10) || 5060
                  await gateway.sipConfigure(server.trim(), p, username.trim(), password, domain.trim())
                })}
                style={[styles.primaryBtn, styles.flexBtn, busy && styles.disabled]}
              >
                <Text style={styles.primaryBtnText}>Save &amp; register</Text>
              </Pressable>
              {sip?.manualOverride && (
                <Pressable
                  accessibilityRole="button"
                  disabled={busy}
                  onPress={() => runAction(() => gateway.sipClearManual())}
                  style={[styles.secondaryBtn, busy && styles.disabled]}
                >
                  <Text style={styles.secondaryBtnText}>Use gateway</Text>
                </Pressable>
              )}
            </View>
          </View>
        )}
      </View>
    </View>
  )
}

const styles = StyleSheet.create({
  card: {
    backgroundColor: '#fff',
    borderRadius: 20,
    padding: CARD_PADDING,
    marginBottom: SECTION_GAP,
    borderWidth: 1,
    borderColor: '#e8eaef',
  },
  micCard: {
    backgroundColor: BRAND_SOFT,
    borderRadius: 20,
    padding: CARD_PADDING,
    marginBottom: SECTION_GAP,
    borderWidth: 1,
    borderColor: '#c7d7fb',
  },
  micTitle: { color: INK, fontSize: 16, fontWeight: '700', marginBottom: 4 },
  micCopy: { color: '#374151', fontSize: 13, lineHeight: 19, marginBottom: 12 },
  incomingCard: { borderColor: SUCCESS, borderWidth: 2, backgroundColor: SUCCESS_SOFT },
  activeCard: { borderColor: BRAND, borderWidth: 2 },
  incomingLabel: { color: SUCCESS, fontSize: 13, fontWeight: '700', textTransform: 'uppercase', letterSpacing: 0.5 },
  activeLabel: { color: BRAND, fontSize: 13, fontWeight: '700', textTransform: 'uppercase', letterSpacing: 0.5 },
  remoteBig: { color: INK, fontSize: 24, fontWeight: '700', marginTop: 6, marginBottom: 14 },
  statusHeader: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', gap: 10 },
  statusCopy: { flex: 1 },
  sectionTitle: { color: INK, fontSize: 16, fontWeight: '700' },
  meta: { color: MUTED, fontSize: 13, marginTop: 2 },
  detail: { color: '#4b5563', fontSize: 12, marginTop: 8 },
  pill: { paddingHorizontal: 10, paddingVertical: 4, borderRadius: 999 },
  pillOk: { backgroundColor: SUCCESS_SOFT },
  pillOff: { backgroundColor: '#f3f4f6' },
  pillText: { fontSize: 12, fontWeight: '700' },
  pillTextOk: { color: SUCCESS },
  pillTextOff: { color: MUTED },
  switchRow: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', gap: 12, marginTop: 12 },
  switchCopy: { flex: 1 },
  switchTitle: { color: INK, fontSize: 14, fontWeight: '600' },
  inlineBtns: { flexDirection: 'row', gap: 10, marginTop: 12 },
  callActionsRow: { flexDirection: 'row', gap: 10, marginTop: 12 },
  controlsRow: { flexDirection: 'row', gap: 8, marginBottom: 12 },
  ctrlChip: {
    flex: 1, paddingVertical: 10, borderRadius: 12, alignItems: 'center',
    backgroundColor: '#f3f4f6', borderWidth: 1, borderColor: LINE,
  },
  ctrlChipOn: { backgroundColor: BRAND_SOFT, borderColor: BRAND },
  ctrlChipText: { color: INK, fontSize: 13, fontWeight: '600' },
  ctrlChipTextOn: { color: BRAND },
  primaryBtn: { backgroundColor: BRAND, borderRadius: 12, paddingVertical: 12, paddingHorizontal: 14, alignItems: 'center' },
  flexBtn: { flex: 1 },
  primaryBtnText: { color: '#fff', fontSize: 14, fontWeight: '700' },
  secondaryBtn: {
    flex: 1, backgroundColor: '#f3f4f6', borderRadius: 12, paddingVertical: 10, paddingHorizontal: 12,
    alignItems: 'center', borderWidth: 1, borderColor: LINE,
  },
  secondaryBtnText: { color: INK, fontSize: 13, fontWeight: '600' },
  answerBtn: { flex: 1, backgroundColor: SUCCESS, borderRadius: 12, paddingVertical: 12, alignItems: 'center' },
  answerBtnText: { color: '#fff', fontSize: 15, fontWeight: '700' },
  hangupBtn: { flex: 1, backgroundColor: DANGER, borderRadius: 12, paddingVertical: 12, alignItems: 'center' },
  hangupFullBtn: { backgroundColor: DANGER, borderRadius: 12, paddingVertical: 13, alignItems: 'center', marginTop: 8 },
  hangupBtnText: { color: '#fff', fontSize: 15, fontWeight: '700' },
  dialInputRow: { flexDirection: 'row', alignItems: 'center', gap: 8, marginTop: 10, marginBottom: 12 },
  dialInput: {
    flex: 1, backgroundColor: '#f9fafb', borderWidth: 1, borderColor: LINE, borderRadius: 12,
    paddingHorizontal: 14, paddingVertical: 10, fontSize: 20, fontWeight: '600', color: INK,
  },
  clearBtn: { paddingHorizontal: 14, paddingVertical: 10, borderRadius: 12, backgroundColor: '#f3f4f6' },
  clearBtnText: { fontSize: 18, color: INK },
  keypad: { gap: 8, marginBottom: 8 },
  keyRow: { flexDirection: 'row', gap: 8 },
  keyBtn: {
    flex: 1, backgroundColor: '#f9fafb', borderWidth: 1, borderColor: LINE, borderRadius: 14,
    paddingVertical: 14, alignItems: 'center',
  },
  keyText: { color: INK, fontSize: 20, fontWeight: '700' },
  hint: { color: MUTED, fontSize: 12, lineHeight: 18, marginTop: 10 },
  hintError: { color: DANGER, fontSize: 13, marginBottom: 10 },
  error: {
    color: DANGER, backgroundColor: DANGER_SOFT, padding: 12, borderRadius: 12,
    fontSize: 13, fontWeight: '600', marginBottom: SECTION_GAP,
  },
  toggleHeader: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', gap: 10 },
  link: { color: BRAND, fontSize: 14, fontWeight: '600' },
  form: { marginTop: 12 },
  fieldLabel: { color: INK, fontSize: 13, fontWeight: '600', marginTop: 8, marginBottom: 4 },
  input: {
    backgroundColor: '#f9fafb', borderWidth: 1, borderColor: LINE, borderRadius: 10,
    paddingHorizontal: 12, paddingVertical: 9, fontSize: 14, color: INK,
  },
  disabled: { opacity: 0.45 },
})
