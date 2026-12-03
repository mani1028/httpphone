import React, { useCallback, useEffect, useState } from 'react'
import { AppState, NativeModules, Pressable, StyleSheet, Text, View } from 'react-native'
import { ActivityList } from './ActivityUI'
import { StatGrid, StatusLine, TabIntro } from './StatsUI'
import { AMBER, AMBER_SOFT, BRAND, BRAND_SOFT, LINE } from './theme'

const gateway = NativeModules.PhoneGateway
const REFRESH_MS = 8000

// Today's totals as the gateway counts them (the same numbers the website's WhatsApp page lists).
async function todayTotal(status) {
  const page = await gateway.serverActivity('whatsapp', status, '', 'today', 0, 1)
  return page.total || 0
}

function useTodayCounts(paired) {
  const [counts, setCounts] = useState(null)
  const load = useCallback(async () => {
    if (!paired || !gateway?.serverActivity) return
    try {
      const [sent, failed, queued] = await Promise.all([todayTotal('sent'), todayTotal('failed'), todayTotal('queued')])
      setCounts({ sent, failed, queued })
    } catch (_) {
      setCounts(null)
    }
  }, [paired])
  useEffect(() => {
    void load()
    const timer = setInterval(() => { if (AppState.currentState === 'active') void load() }, REFRESH_MS)
    return () => clearInterval(timer)
  }, [load])
  return counts
}

export function WhatsAppTab({ phone }) {
  const counts = useTodayCounts(phone.paired)
  const installed = !!phone.whatsappInstalled
  const accessOn = !!phone.whatsappAccessOn
  const screenAvailable = !!phone.whatsappScreenAvailable
  const ready = !!phone.whatsappReady && screenAvailable && phone.running
  const stateText = !installed ? 'WhatsApp is not installed on this phone.'
    : !accessOn ? 'Automation is off, so WhatsApp jobs wait in the queue.'
    : !phone.whatsappReady ? 'Automation is on. Waiting for Android to start it.'
    : !screenAvailable ? 'Turn on the screen and unlock the phone. Jobs wait while the screen is locked.'
    : !phone.running ? 'Start the gateway in HTTPPhone to receive WhatsApp jobs.'
    : 'Gateway ready. Open WhatsApp to check the signed-in account and clear any app lock prompt.'
  const value = key => (counts ? counts[key] : '–')

  return (
    <>
      <TabIntro
        icon="chat"
        title="WhatsApp"
        copy="Test messages are sent from the account signed in to regular WhatsApp on this phone."
      />
      <View style={styles.card}>
        <Text accessibilityRole="header" style={styles.heading}>Before you send</Text>
        <Text style={styles.requirement}>Keep this phone’s screen awake and unlocked until the send finishes.</Text>
        <Text style={styles.requirement}>Open WhatsApp and clear any fingerprint, PIN, or Android App Lock prompt. Leave WhatsApp open for the first test.</Text>
        <StatusLine label="WhatsApp app" value={installed ? 'Installed' : 'Not installed'} good={installed} />
        <StatusLine label="Automation" value={accessOn ? 'On' : 'Off'} good={accessOn} />
        <StatusLine label="Gateway" value={phone.running ? 'Running' : 'Stopped'} good={phone.running} />
        <StatusLine label="Screen" value={screenAvailable ? 'Unlocked' : 'Off or locked'} good={screenAvailable} />
        <Text accessibilityLiveRegion="polite" style={[styles.state, ready && styles.stateGood]}>{stateText}</Text>
        {installed && !accessOn && (
          <>
            <Pressable
              accessibilityRole="button"
              accessibilityLabel="Open Accessibility settings to turn on WhatsApp automation"
              onPress={() => gateway?.openWhatsAppAccessibility?.().catch(() => {})}
              style={styles.button}
            >
              <Text style={styles.buttonText}>Turn on in Accessibility settings</Text>
            </Pressable>
            <Text style={styles.hint}>
              Find “HTTPPhone” under installed apps, then switch it on.
            </Text>
          </>
        )}
        <Text style={styles.hint}>
          If a send is unconfirmed, check the WhatsApp chat on this phone before retrying. The message may already be there.
        </Text>
      </View>

      <StatGrid
        columns={3}
        items={[
          { label: 'Sent today', value: value('sent'), icon: 'sent' },
          { label: 'Failed today', value: value('failed'), icon: 'alert', tone: counts && counts.failed ? 'bad' : 'quiet' },
          { label: 'Queued', value: value('queued'), icon: 'queue', tone: 'quiet' },
        ]}
      />

      <ActivityList kind="whatsapp" />
    </>
  )
}

const styles = StyleSheet.create({
  card: { backgroundColor: 'white', borderRadius: 22, borderWidth: 1, borderColor: LINE, padding: 18, marginBottom: 14 },
  heading: { color: '#141419', fontSize: 17, fontWeight: '700', marginBottom: 6 },
  requirement: { color: '#4b5563', fontSize: 14, lineHeight: 20, marginBottom: 8 },
  state: { color: AMBER, backgroundColor: AMBER_SOFT, borderRadius: 12, padding: 10, fontSize: 13, lineHeight: 18, marginTop: 12 },
  stateGood: { color: BRAND, backgroundColor: BRAND_SOFT },
  button: {
    marginTop: 12, minHeight: 50, borderRadius: 999, backgroundColor: BRAND, alignItems: 'center', justifyContent: 'center',
    paddingHorizontal: 18,
  },
  buttonText: { color: 'white', fontSize: 15, fontWeight: '700' },
  hint: { color: '#6b7280', fontSize: 12, lineHeight: 17, marginTop: 8 },
})
