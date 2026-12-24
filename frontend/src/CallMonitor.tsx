import { useEffect, useRef, useState } from 'react'

const sampleRates = [8000, 12000, 16000, 24000, 32000, 44100, 48000, 96000, 192000]

async function playCall(response: Response, context: AudioContext) {
  if (!response.ok || !response.body) {
    const error = await response.json().catch(() => ({}))
    throw new Error(typeof error.detail === 'string' ? error.detail : 'Live call audio is unavailable.')
  }
  const output = context.createGain()
  output.gain.value = 0.5
  output.connect(context.destination)
  const reader = response.body.getReader()
  const nextStart = [0, 0]
  let remainder = new Uint8Array(0)
  try {
    while (true) {
      const { value, done } = await reader.read()
      if (done) return
      const chunk = new Uint8Array(remainder.length + value.length)
      chunk.set(remainder)
      chunk.set(value, remainder.length)
      let offset = 0
      while (chunk.length - offset >= 3) {
        const kind = chunk[offset]
        const size = chunk[offset + 1] * 256 + chunk[offset + 2]
        if (chunk.length - offset < 3 + size) break
        const rate = sampleRates[(kind & 0x7f) - 0x10]
        if (!rate || !size || size % 2) throw new Error('The call sent an invalid audio frame.')
        const direction = kind >> 7
        const now = context.currentTime
        if (nextStart[direction] < now + 0.35) {
          const buffer = context.createBuffer(1, size / 2, rate)
          const pcm = new DataView(chunk.buffer, offset + 3, size)
          const samples = buffer.getChannelData(0)
          for (let i = 0; i < samples.length; i++) samples[i] = pcm.getInt16(i * 2, true) / 32768
          const source = context.createBufferSource()
          source.buffer = buffer
          source.connect(output)
          const start = nextStart[direction] >= now ? nextStart[direction] : now + 0.06
          source.start(start)
          nextStart[direction] = start + buffer.duration
        }
        offset += 3 + size
      }
      remainder = chunk.slice(offset)
    }
  } finally {
    await reader.cancel().catch(() => undefined)
  }
}

export function CallMonitor({ jobId, token }: { jobId: string; token: string }) {
  const active = useRef<AbortController | null>(null)
  const [listening, setListening] = useState(false)
  const [status, setStatus] = useState('')
  useEffect(() => () => active.current?.abort(), [])

  async function start() {
    if (active.current) return
    const controller = new AbortController()
    active.current = controller
    let context: AudioContext | undefined
    setListening(true)
    setStatus('Connecting to call audio…')
    try {
      context = new AudioContext()
      await context.resume()
      const response = await fetch(`/v1/calls/${jobId}/audio`, {
        headers: token ? { Authorization: `Bearer ${token}` } : undefined,
        signal: controller.signal,
      })
      if (response.ok) setStatus('Listening to caller and agent.')
      await playCall(response, context)
      if (!controller.signal.aborted) setStatus('Live audio ended.')
    } catch (error) {
      if (!controller.signal.aborted) setStatus(error instanceof Error ? error.message : 'Live audio could not be played.')
    } finally {
      if (context) await context.close().catch(() => undefined)
      if (active.current === controller && !controller.signal.aborted) setListening(false)
      if (active.current === controller) active.current = null
    }
  }

  function stop() {
    active.current?.abort()
    active.current = null
    setListening(false)
    setStatus('')
  }

  return <div className="message-box">
    <button type="button" className="secondary" onClick={listening ? stop : () => void start()}>
      {listening ? 'Stop listening' : 'Listen live'}
    </button>
    {status && <p className="muted" role="status">{status}</p>}
  </div>
}
