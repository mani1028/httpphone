import React, { useCallback, useState } from 'react'
import { NativeModules, Pressable, StyleSheet, Text, View } from 'react-native'

import { CARD_PADDING, SECTION_GAP, SPACE } from './theme'

const gateway = NativeModules.PhoneGateway

export function TestLabCard({ phone }) {
  const [busy, setBusy] = useState(false)
  const [report, setReport] = useState(null)
  const run = useCallback(() => {
    setBusy(true)
    gateway.runTestLab()
      .then(setReport)
      .catch(() => setReport({ passed: false, gatewayOk: false, websiteUrl: phone.server }))
      .finally(() => setBusy(false))
  }, [phone.server])
  const url = report?.websiteUrl || phone.server || phone.suggestedServer || ''
  return (
    <View style={styles.card}>
      <Text accessibilityRole="header" style={styles.title}>Connection check</Text>
      <Text style={styles.meta}>Checks that this phone can reach your HTTPPhone server.</Text>
      {url ? <Text style={styles.url} selectable>{url}</Text> : null}
      <Pressable
        accessibilityRole="button"
        disabled={busy}
        style={[styles.primary, busy && styles.disabled]}
        onPress={run}
      >
        <Text style={styles.primaryText}>{busy ? 'Running…' : 'Run checks'}</Text>
      </Pressable>
      {report ? (
        <View style={styles.checks}>
          <Line ok={report.gatewayOk} label="Gateway online" />
          <Line ok={report.paired} label="Phone paired" />
          {typeof report.bridgeCellularReady === 'boolean' ? (
            <Line
              ok={report.bridgeCellularReady}
              label="Built-in SIP dialer"
              detail={report.bridgeDetail}
            />
          ) : null}
        </View>
      ) : null}
    </View>
  )
}

function Line({ ok, label, detail }) {
  return (
    <View style={styles.line}>
      <Text style={[styles.badge, ok ? styles.badgeOk : styles.badgeFail]}>{ok ? 'OK' : '!'}</Text>
      <View style={styles.lineCopy}>
        <Text style={styles.lineLabel}>{label}</Text>
        {detail ? <Text style={styles.lineDetail} numberOfLines={3}>{detail}</Text> : null}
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
  title: { fontSize: 17, fontWeight: '700', color: '#141419', marginBottom: 6 },
  meta: { fontSize: 13, color: '#6b7280', marginBottom: 10, lineHeight: 18 },
  url: { fontSize: 13, fontWeight: '600', color: '#2456d6', marginBottom: 12 },
  primary: {
    backgroundColor: '#2456d6',
    borderRadius: 14,
    paddingVertical: 12,
    alignItems: 'center',
    marginBottom: 10,
  },
  primaryText: { color: '#fff', fontWeight: '700', fontSize: 15 },
  secondary: {
    borderRadius: 14,
    paddingVertical: 12,
    alignItems: 'center',
    borderWidth: 1,
    borderColor: '#d8dce6',
    marginTop: 4,
  },
  secondaryText: { color: '#2456d6', fontWeight: '650', fontSize: 15 },
  disabled: { opacity: 0.55 },
  checks: { gap: 8, marginTop: 4, marginBottom: 4 },
  line: { flexDirection: 'row', gap: 10, alignItems: 'flex-start' },
  badge: {
    minWidth: 32,
    textAlign: 'center',
    fontSize: 11,
    fontWeight: '800',
    paddingVertical: 4,
    paddingHorizontal: 6,
    borderRadius: 8,
    overflow: 'hidden',
  },
  badgeOk: { backgroundColor: '#e8f5ec', color: '#1a6b3a' },
  badgeFail: { backgroundColor: '#fdecea', color: '#9a3412' },
  lineCopy: { flex: 1 },
  lineLabel: { fontSize: 14, fontWeight: '600', color: '#141419' },
  lineDetail: { fontSize: 12, color: '#6b7280', marginTop: 2 },
})