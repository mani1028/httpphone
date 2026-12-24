import React from 'react'
import { NativeModules, Pressable, StyleSheet, Text, View } from 'react-native'
import { StatusLine } from './StatsUI'
import { AMBER, AMBER_SOFT, BRAND, BRAND_SOFT, CARD_PADDING, LINE, SECTION_GAP } from './theme'

const gateway = NativeModules.PhoneGateway

function whatsappState(phone) {
  const installed = !!phone.whatsappInstalled
  const accessOn = !!phone.whatsappAccessOn
  const screenAvailable = !!phone.whatsappScreenAvailable
  const ready = !!phone.whatsappReady && screenAvailable && phone.running
  const stateText = !installed ? 'WhatsApp is not installed on this phone.'
    : !accessOn ? 'Automation is off, so WhatsApp jobs wait in the queue.'
    : !phone.whatsappReady ? 'Automation is on. Waiting for Android to start it.'
    : !screenAvailable ? 'Unlock the phone — HTTPPhone turns the screen on when a job is waiting.'
    : !phone.running ? 'Start the gateway in HTTPPhone to receive WhatsApp jobs.'
    : 'Gateway ready. Open WhatsApp to check the signed-in account and clear any app lock prompt.'
  return { installed, accessOn, screenAvailable, ready, stateText }
}

// Settings card for the WhatsApp channel (shown only when WhatsApp is on
// for this phone). Separate from the normal permission list: the helper
// opens wa.me and presses Send, and that is testing-only — see the risks below.
export function WhatsAppCard({ phone }) {
  const { installed, accessOn, screenAvailable, ready, stateText } = whatsappState(phone)
  return (
    <View style={styles.card}>
      <Text accessibilityRole="header" style={styles.heading}>WhatsApp — testing only</Text>
      <Text style={styles.requirement}>Testing only · screen must stay unlocked · no delivery receipts (max 1000 chars).</Text>
      <StatusLine label="WhatsApp app" value={installed ? 'Installed' : 'Not installed'} good={installed} />
      <StatusLine label="Automation" value={accessOn ? 'On' : 'Off'} good={accessOn} />
      <StatusLine label="Gateway" value={phone.running ? 'Running' : 'Stopped'} good={phone.running} />
      <StatusLine label="Screen" value={screenAvailable ? 'Unlocked' : 'Off or locked'} good={screenAvailable} />
      <Text accessibilityLiveRegion="polite" style={[styles.state, ready && styles.stateGood]}>{stateText}</Text>
      {installed && !accessOn && (
        <Pressable
          accessibilityRole="button"
          accessibilityLabel="Open Accessibility settings to turn on WhatsApp automation"
          onPress={() => gateway?.openWhatsAppAccessibility?.().catch(() => {})}
          style={styles.button}
        >
          <Text style={styles.buttonText}>Open Accessibility →</Text>
        </Pressable>
      )}
    </View>
  )
}

const styles = StyleSheet.create({
  card: { backgroundColor: 'white', borderRadius: 22, borderWidth: 1, borderColor: LINE, padding: CARD_PADDING, marginBottom: SECTION_GAP },
  heading: { color: '#141419', fontSize: 16, fontWeight: '700', letterSpacing: -0.2, marginBottom: 6 },
  requirement: { color: '#4b5563', fontSize: 14, lineHeight: 20, marginBottom: 8 },
  state: { color: AMBER, backgroundColor: AMBER_SOFT, borderRadius: 12, padding: 10, fontSize: 13, lineHeight: 18, marginTop: 12 },
  stateGood: { color: BRAND, backgroundColor: BRAND_SOFT },
  button: {
    marginTop: 12, minHeight: 48, borderRadius: 999, backgroundColor: BRAND, alignItems: 'center', justifyContent: 'center',
    paddingHorizontal: 14,
  },
  buttonText: { color: 'white', fontSize: 15, fontWeight: '700', textAlign: 'center' },
  hint: { color: '#6b7280', fontSize: 12, lineHeight: 17, marginTop: 8 },
})
