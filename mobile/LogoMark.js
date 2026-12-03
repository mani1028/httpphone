import React, { useEffect, useRef, useState } from 'react'
import { AccessibilityInfo, Animated, Easing, Image, StatusBar, StyleSheet, View } from 'react-native'

// HTTPPhone brand artwork: the wordmark with the blue "P" (assets/logo-wordmark.png, 720x112).
// The same artwork is the Android launcher icon and native launch screen (res/drawable-nodpi, res/drawable/launch_screen.xml).
export const BRAND = '#2456d6'
const WORDMARK = require('./assets/logo-wordmark.png')
const RATIO = 720 / 112

/** The wordmark at a given width. */
export function Wordmark({ width = 176 }) {
  return <Image source={WORDMARK} style={{ width, height: width / RATIO }} resizeMode="contain"
    accessibilityRole="header" accessibilityLabel="HTTPPhone" />
}

const MIN_SPLASH_MS = 1700
const FADE_MS = 320
const BAR = 120

/**
 * Branded launch animation. It continues the native launch screen (wordmark on white): the wordmark springs up,
 * a blue bar sweeps underneath while the app loads, then everything fades once `ready` and the minimum time passed.
 */
export function LogoSplash({ ready }) {
  const intro = useRef(new Animated.Value(0)).current
  const sweep = useRef(new Animated.Value(0)).current
  const fade = useRef(new Animated.Value(1)).current
  const [minElapsed, setMinElapsed] = useState(false)
  const [gone, setGone] = useState(false)

  useEffect(() => {
    let stopped = false
    let loop
    Animated.spring(intro, { toValue: 1, friction: 7, tension: 70, useNativeDriver: true }).start()
    // Honour "remove animations": keep the wordmark static, skip the sweeping bar.
    AccessibilityInfo.isReduceMotionEnabled().then(reduce => {
      if (reduce || stopped) { if (reduce) intro.setValue(1); return }
      loop = Animated.loop(Animated.timing(sweep, { toValue: 1, duration: 1100, easing: Easing.inOut(Easing.quad), useNativeDriver: true }))
      loop.start()
    }).catch(() => {})
    const timer = setTimeout(() => setMinElapsed(true), MIN_SPLASH_MS)
    return () => { stopped = true; clearTimeout(timer); if (loop) loop.stop() }
  }, [intro, sweep])

  useEffect(() => {
    if (!ready || !minElapsed) return
    Animated.timing(fade, { toValue: 0, duration: FADE_MS, useNativeDriver: true }).start(() => setGone(true))
  }, [ready, minElapsed, fade])

  if (gone) return null
  return (
    <Animated.View style={[styles.splash, { opacity: fade }]} pointerEvents={ready && minElapsed ? 'none' : 'auto'}
      accessible accessibilityLabel="HTTPPhone is starting" accessibilityRole="progressbar">
      <StatusBar barStyle="dark-content" backgroundColor="#ffffff" />
      <Animated.View style={{
        opacity: intro,
        transform: [{ scale: intro.interpolate({ inputRange: [0, 1], outputRange: [0.86, 1] }) },
          { translateY: intro.interpolate({ inputRange: [0, 1], outputRange: [10, 0] }) }],
      }}>
        <Image source={WORDMARK} style={styles.splashWordmark} resizeMode="contain" />
      </Animated.View>
      <View style={styles.track}>
        <Animated.View style={[styles.bar, {
          transform: [{ translateX: sweep.interpolate({ inputRange: [0, 1], outputRange: [-BAR, 200] }) }],
        }]} />
      </View>
    </Animated.View>
  )
}

const styles = StyleSheet.create({
  splash: { position: 'absolute', top: 0, left: 0, right: 0, bottom: 0, backgroundColor: '#fff', alignItems: 'center', justifyContent: 'center', zIndex: 50, elevation: 50 },
  splashWordmark: { width: 240, height: 240 / RATIO },
  track: { width: 200, height: 3, borderRadius: 2, marginTop: 28, backgroundColor: '#e5e7eb', overflow: 'hidden' },
  bar: { width: BAR, height: 3, borderRadius: 2, backgroundColor: BRAND },
})
