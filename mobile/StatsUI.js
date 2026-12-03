import React from 'react'
import { StyleSheet, Text, View } from 'react-native'
import { Icon } from './Icons'
import { AMBER, AMBER_SOFT, BRAND, BRAND_SOFT, DANGER, DANGER_SOFT, INK, LINE, MUTED } from './theme'

const TONES = {
  brand: { bg: BRAND_SOFT, fg: BRAND },
  bad: { bg: DANGER_SOFT, fg: DANGER },
  warn: { bg: AMBER_SOFT, fg: AMBER },
  quiet: { bg: '#eef0f3', fg: MUTED },
}

// The header of a tab: a tinted icon badge, the title, one line of help, and an optional chip such as the SIM in use.
export function TabIntro({ icon, title, copy, chip }) {
  return (
    <View style={styles.intro}>
      <View style={styles.introBadge}><Icon name={icon} size={26} color={BRAND} /></View>
      <View style={styles.introBody}>
        <Text accessibilityRole="header" style={styles.introTitle}>{title}</Text>
        {!!copy && <Text style={styles.introCopy}>{copy}</Text>}
      </View>
      {!!chip && <View style={styles.chip}><Text style={styles.chipText}>{chip}</Text></View>}
    </View>
  )
}

/**
 * Tiles for the numbers that matter. `columns` is 2 or 3. A tile with tone "bad" or "warn" is only coloured when the
 * caller says so, so a zero failure count stays calm.
 */
export function StatGrid({ items, columns = 2 }) {
  return (
    <View style={styles.grid}>
      {items.map(item => {
        const tone = TONES[item.tone] || TONES.brand
        return (
          <View
            key={item.label}
            accessible
            accessibilityLabel={`${item.label}: ${item.value}`}
            style={[styles.tile, columns === 3 ? styles.tile3 : styles.tile2]}
          >
            <View style={[styles.tileIcon, { backgroundColor: tone.bg }]}>
              <Icon name={item.icon} size={22} color={tone.fg} />
            </View>
            <Text style={[styles.tileValue, item.tone === 'bad' && { color: DANGER }]} numberOfLines={1}>{item.value}</Text>
            <Text style={styles.tileLabel} numberOfLines={1}>{item.label}</Text>
          </View>
        )
      })}
    </View>
  )
}

// A labelled status line: coloured dot, name, and a pill with the current state.
export function StatusLine({ label, value, good }) {
  return (
    <View style={styles.line} accessible accessibilityLabel={`${label}: ${value}`}>
      <View style={[styles.dot, { backgroundColor: good ? BRAND : DANGER }]} />
      <Text style={styles.lineLabel}>{label}</Text>
      <View style={[styles.linePill, { backgroundColor: good ? BRAND_SOFT : DANGER_SOFT }]}>
        <Text style={[styles.linePillText, { color: good ? BRAND : DANGER }]}>{value}</Text>
      </View>
    </View>
  )
}

const styles = StyleSheet.create({
  intro: {
    flexDirection: 'row', alignItems: 'center', gap: 12, backgroundColor: 'white', borderRadius: 22,
    borderWidth: 1, borderColor: LINE, padding: 16, marginBottom: 12,
  },
  introBadge: { width: 50, height: 50, borderRadius: 16, backgroundColor: BRAND_SOFT, alignItems: 'center', justifyContent: 'center' },
  introBody: { flex: 1 },
  introTitle: { color: INK, fontSize: 18, fontWeight: '700', letterSpacing: -0.3 },
  introCopy: { color: MUTED, fontSize: 13, lineHeight: 18, marginTop: 2 },
  chip: { backgroundColor: BRAND_SOFT, borderRadius: 999, paddingHorizontal: 12, paddingVertical: 6 },
  chipText: { color: BRAND, fontSize: 12, fontWeight: '700' },

  grid: { flexDirection: 'row', flexWrap: 'wrap', justifyContent: 'space-between', rowGap: 10, marginBottom: 14 },
  tile: { backgroundColor: 'white', borderRadius: 20, borderWidth: 1, borderColor: LINE, padding: 14 },
  tile2: { width: '48.5%' },
  tile3: { width: '31.6%', paddingHorizontal: 12 },
  tileIcon: { width: 40, height: 40, borderRadius: 13, alignItems: 'center', justifyContent: 'center', marginBottom: 12 },
  tileValue: { color: INK, fontSize: 28, fontWeight: '700', letterSpacing: -0.8 },
  tileLabel: { color: MUTED, fontSize: 12, fontWeight: '600', marginTop: 2 },

  line: { flexDirection: 'row', alignItems: 'center', minHeight: 44, gap: 10 },
  dot: { width: 8, height: 8, borderRadius: 4 },
  lineLabel: { flex: 1, color: INK, fontSize: 14, fontWeight: '600' },
  linePill: { borderRadius: 999, paddingHorizontal: 12, paddingVertical: 5 },
  linePillText: { fontSize: 12, fontWeight: '700' },
})
