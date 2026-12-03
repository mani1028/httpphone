// Audio worklets for the web call page. The wire format is mono signed 16-bit PCM at 24 kHz in both directions;
// these convert to and from whatever rate the browser's audio device runs at.
const WIRE_RATE = 24000;

class Capture extends AudioWorkletProcessor {
  constructor() {
    super();
    this.step = sampleRate / WIRE_RATE; // input samples per output sample
    this.phase = 0;
    this.previous = 0;
    this.out = new Int16Array(960);     // 40 ms per message
    this.filled = 0;
    this.energy = 0;
  }

  emit(value) {
    const clamped = Math.max(-1, Math.min(1, value));
    this.out[this.filled++] = clamped < 0 ? clamped * 32768 : clamped * 32767;
    this.energy += clamped * clamped;
    if (this.filled === this.out.length) {
      const level = Math.sqrt(this.energy / this.filled);
      const pcm = this.out.buffer;
      this.out = new Int16Array(960);
      this.filled = 0;
      this.energy = 0;
      this.port.postMessage({ pcm, level }, [pcm]);
    }
  }

  process(inputs) {
    const channel = inputs[0] && inputs[0][0];
    if (!channel) return true;
    for (let i = 0; i < channel.length; i++) {
      const current = channel[i];
      while (this.phase < 1) {
        this.emit(this.previous + (current - this.previous) * this.phase);
        this.phase += this.step;
      }
      this.phase -= 1;
      this.previous = current;
    }
    return true;
  }
}

class Player extends AudioWorkletProcessor {
  constructor() {
    super();
    this.queue = [];      // Float32Array chunks already converted to the device rate
    this.index = 0;
    this.queued = 0;      // samples waiting
    this.playing = false; // false while (re)filling the jitter buffer
    this.prebuffer = Math.round(sampleRate * 0.08);
    this.tick = 0;
    this.port.onmessage = (event) => {
      if (event.data.clear) {
        this.queue = [];
        this.index = 0;
        this.queued = 0;
        this.playing = false;
        return;
      }
      const pcm = new Int16Array(event.data.pcm);
      const step = WIRE_RATE / sampleRate; // wire samples per device sample
      const count = Math.floor(pcm.length / step);
      const chunk = new Float32Array(count);
      for (let i = 0; i < count; i++) {
        const position = i * step;
        const base = Math.floor(position);
        const next = Math.min(base + 1, pcm.length - 1);
        const fraction = position - base;
        chunk[i] = (pcm[base] + (pcm[next] - pcm[base]) * fraction) / 32768;
      }
      if (!count) return;
      this.queue.push(chunk);
      this.queued += count;
    };
  }

  process(inputs, outputs) {
    const out = outputs[0][0];
    let energy = 0;
    if (!this.playing && this.queued >= this.prebuffer) this.playing = true;
    for (let i = 0; i < out.length; i++) {
      let sample = 0;
      if (this.playing) {
        const chunk = this.queue[0];
        if (chunk) {
          sample = chunk[this.index++];
          this.queued--;
          if (this.index >= chunk.length) { this.queue.shift(); this.index = 0; }
        } else {
          this.playing = false; // underrun: wait for the buffer to refill instead of crackling
        }
      }
      out[i] = sample;
      energy += sample * sample;
    }
    if (++this.tick % 12 === 0) this.port.postMessage({ level: Math.sqrt(energy / out.length), queued: this.queued / sampleRate });
    return true;
  }
}

registerProcessor('capture', Capture);
registerProcessor('player', Player);
