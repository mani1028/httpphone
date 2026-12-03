import React from 'react'
import Svg, { Circle, Path, Rect } from 'react-native-svg'

// Outline icons on a 24-unit grid (Lucide's open-source shapes), drawn as vectors so they stay crisp at any size.
const SHAPES = {
  home: [['path', 'M3 10.5 12 3l9 7.5V20a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1z']],
  mail: [['rect', { x: 3, y: 5, width: 18, height: 14, rx: 2 }], ['path', 'm3 7 9 6 9-6']],
  phone: [['path', 'M22 16.92v3a2 2 0 0 1-2.18 2 19.79 19.79 0 0 1-8.63-3.07 19.5 19.5 0 0 1-6-6 19.79 19.79 0 0 1-3.07-8.67A2 2 0 0 1 4.11 2h3a2 2 0 0 1 2 1.72 12.84 12.84 0 0 0 .7 2.81 2 2 0 0 1-.45 2.11L8.09 9.91a16 16 0 0 0 6 6l1.27-1.27a2 2 0 0 1 2.11-.45 12.84 12.84 0 0 0 2.81.7A2 2 0 0 1 22 16.92z']],
  chat: [['path', 'M7.9 20A9 9 0 1 0 4 16.1L2 22z']],
  settings: [
    ['path', 'M12.22 2h-.44a2 2 0 0 0-2 2v.18a2 2 0 0 1-1 1.73l-.43.25a2 2 0 0 1-2 0l-.15-.08a2 2 0 0 0-2.73.73l-.22.38a2 2 0 0 0 .73 2.73l.15.1a2 2 0 0 1 1 1.72v.51a2 2 0 0 1-1 1.74l-.15.09a2 2 0 0 0-.73 2.73l.22.38a2 2 0 0 0 2.73.73l.15-.08a2 2 0 0 1 2 0l.43.25a2 2 0 0 1 1 1.73V20a2 2 0 0 0 2 2h.44a2 2 0 0 0 2-2v-.18a2 2 0 0 1 1-1.73l.43-.25a2 2 0 0 1 2 0l.15.08a2 2 0 0 0 2.73-.73l.22-.39a2 2 0 0 0-.73-2.73l-.15-.08a2 2 0 0 1-1-1.74v-.5a2 2 0 0 1 1-1.74l.15-.09a2 2 0 0 0 .73-2.73l-.22-.38a2 2 0 0 0-2.73-.73l-.15.08a2 2 0 0 1-2 0l-.43-.25a2 2 0 0 1-1-1.73V4a2 2 0 0 0-2-2z'],
    ['circle', { cx: 12, cy: 12, r: 3 }],
  ],
  sent: [['path', 'M7 7h10v10'], ['path', 'M7 17 17 7']],
  received: [['path', 'M17 7 7 17'], ['path', 'M17 17H7V7']],
  check: [['path', 'M20 6 9 17l-5-5']],
  alert: [['circle', { cx: 12, cy: 12, r: 10 }], ['path', 'M12 8v4'], ['path', 'M12 16h.01']],
  close: [['path', 'M18 6 6 18'], ['path', 'm6 6 12 12']],
  clock: [['circle', { cx: 12, cy: 12, r: 10 }], ['path', 'M12 6v6l4 2']],
  hash: [['path', 'M4 9h16'], ['path', 'M4 15h16'], ['path', 'M10 3 8 21'], ['path', 'M16 3l-2 18']],
  sim: [
    ['path', 'M18 22H6a2 2 0 0 1-2-2V6.5a2 2 0 0 1 .59-1.41l2.5-2.5A2 2 0 0 1 8.5 2H18a2 2 0 0 1 2 2v16a2 2 0 0 1-2 2z'],
    ['rect', { x: 8, y: 12, width: 8, height: 6, rx: 1 }],
  ],
  power: [['path', 'M12 2v10'], ['path', 'M18.4 6.6a9 9 0 1 1-12.77.04']],
  signal: [['path', 'M5 20v-3'], ['path', 'M10 20v-7'], ['path', 'M15 20V8'], ['path', 'M20 20V4']],
  queue: [['path', 'M8 6h13'], ['path', 'M8 12h13'], ['path', 'M8 18h13'], ['path', 'M3 6h.01'], ['path', 'M3 12h.01'], ['path', 'M3 18h.01']],
}

export function Icon({ name, size = 20, color = '#141419', stroke = 2 }) {
  const shapes = SHAPES[name] || []
  return (
    <Svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke={color} strokeWidth={stroke} strokeLinecap="round" strokeLinejoin="round">
      {shapes.map(([kind, value], index) => {
        if (kind === 'path') return <Path key={index} d={value} />
        if (kind === 'circle') return <Circle key={index} {...value} />
        return <Rect key={index} {...value} />
      })}
    </Svg>
  )
}
