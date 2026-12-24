// Plays a performance with sampled voices. Positions are in quarters, as in the score;
// the clock turns them into seconds.
import { beatLength, type Clock, type Measure, type Performance, type PlayedNote } from './score'

export type Sound = 'choir' | 'piano'

interface Bank {
  data: Record<string, string>
  ready: Map<number, { buffer: AudioBuffer; loop?: [number, number] }>
}

const AHEAD = 0.2
const ENVELOPE = { choir: { attack: 0.06, release: 0.18, gain: 2.4 }, piano: { attack: 0.004, release: 0.25, gain: 3 } }

export class Player {
  private ctx: AudioContext | null = null
  private out!: GainNode
  private gains = new Map<string, GainNode>()
  private banks = new Map<Sound, Promise<Bank>>()
  private live = new Set<{ source: AudioScheduledSourceNode; gain: GainNode; track: string }>()
  private timer = 0
  private anchors: { time: number; q: number }[] = []
  private next = 0
  private nextBeat = 0
  private endsAt = Infinity
  private at = 0
  private run = 0

  private performance: Performance = { notes: [], measures: [], length: 0 }
  private clock: Clock | null = null
  private beats: { q: number; strong: boolean }[] = []
  private scoreMeasures: Measure[] = []
  private volumes = new Map<string, number>()

  playing = false
  transpose = 0
  metronome = false
  countIn = false
  loop: { from: number; to: number } | null = null
  sound: (track: string) => Sound = () => 'choir'
  onstop = () => {}

  /** Has to be called from a tap: phones don't let a page make sound by itself. */
  private async wake(): Promise<AudioContext> {
    if (!this.ctx) {
      // Without this an iPhone set to silent plays nothing.
      const session = (navigator as unknown as { audioSession?: { type: string } }).audioSession
      if (session) session.type = 'playback'
      this.ctx = new AudioContext()
      const limiter = this.ctx.createDynamicsCompressor()
      this.out = this.ctx.createGain()
      this.out.gain.value = 0.8
      this.out.connect(limiter).connect(this.ctx.destination)
    }
    if (this.ctx.state !== 'running') await this.ctx.resume()
    return this.ctx
  }

  private bank(sound: Sound): Promise<Bank> {
    if (!this.banks.has(sound)) {
      const loading = fetch(`./sounds/${sound}.json`).then(async (r) => {
        if (!r.ok) throw new Error('The sounds could not be loaded. Check the connection and press play again.')
        return { data: await r.json(), ready: new Map() } as Bank
      })
      loading.catch(() => this.banks.delete(sound))
      this.banks.set(sound, loading)
    }
    return this.banks.get(sound)!
  }

  private async prepare(sound: Sound, midis: Iterable<number>) {
    const ctx = this.ctx!
    const bank = await this.bank(sound)
    await Promise.all(
      [...new Set([...midis].map((m) => nearest(bank, m)))].map(async (m) => {
        if (bank.ready.has(m)) return
        const bytes = Uint8Array.from(atob(bank.data[m]), (c) => c.charCodeAt(0))
        const buffer = await ctx.decodeAudioData(bytes.buffer)
        bank.ready.set(m, sound === 'choir' ? sustain(ctx, buffer) : { buffer })
      }),
    )
    return bank
  }

  private gain(track: string): GainNode {
    let g = this.gains.get(track)
    if (!g) {
      g = this.ctx!.createGain()
      g.gain.value = this.volumes.get(track) ?? 1
      g.connect(this.out)
      this.gains.set(track, g)
    }
    return g
  }

  setVolume(track: string, volume: number) {
    this.volumes.set(track, volume)
    if (this.ctx) this.gain(track).gain.setTargetAtTime(volume, this.ctx.currentTime, 0.03)
  }

  /** New notes or a new tempo; playing goes on from the same place. */
  load(performance: Performance, clock: Clock, measures: Measure[]) {
    const q = this.position()
    this.performance = performance
    this.clock = clock
    this.scoreMeasures = measures
    this.beats = []
    for (const m of performance.measures) {
      const info = measures[m.index]
      const beat = beatLength(info)
      const missing = m.length < info.nominal ? info.nominal - m.length : 0 // an upbeat ends its bar
      const from = m.start === 0 ? missing : 0
      for (let b = 0; b < m.length + from - 1e-3; b += beat) if (b >= from - 1e-3) this.beats.push({ q: m.start + b - from, strong: b === 0 })
    }
    this.at = Math.min(q, performance.length)
    if (this.playing) void this.play(false)
  }

  position(): number {
    if (!this.playing || !this.ctx || !this.clock || !this.anchors.length) return this.at
    const now = this.ctx.currentTime - (this.ctx.outputLatency || 0)
    const a = this.anchors.findLast((x) => x.time <= now) ?? this.anchors[0]
    if (now <= a.time) return a.q
    return Math.min(this.clock.quarters(this.clock.seconds(a.q) + now - a.time), this.performance.length)
  }

  async play(count = this.countIn) {
    if (!this.clock) return
    const run = ++this.run
    const from = this.at
    await this.wake()
    const wanted: Record<Sound, Set<number>> = { choir: new Set(), piano: new Set() }
    for (const n of this.performance.notes) wanted[this.sound(n.track)].add(n.midi + this.transpose)
    await Promise.all((['choir', 'piano'] as Sound[]).filter((s) => wanted[s].size).map((s) => this.prepare(s, wanted[s])))
    if (run !== this.run) return
    this.silence()
    let q = from >= this.performance.length - 1e-3 ? 0 : from
    if (this.loop && (q < this.loop.from - 1e-3 || q >= this.loop.to - 1e-3)) q = this.loop.from
    let time = this.ctx!.currentTime + 0.08
    if (count) time = this.count(q, time)
    this.playing = true
    this.anchors = [{ time, q }]
    this.endsAt = Infinity
    this.seekLists(q)
    // Notes already sounding at this point.
    for (const n of this.performance.notes) if (n.start < q - 1e-3 && n.start + n.dur > q + 1e-3) this.note(n, time, q)
    this.tick()
    this.timer = window.setInterval(() => this.tick(), 25)
  }

  private count(q: number, time: number): number {
    const m = this.performance.measures.findLast((x) => x.start <= q + 1e-3) ?? this.performance.measures[0]
    const info = this.scoreMeasures[m.index]
    const beat = beatLength(info)
    const upbeat = m.start === 0 && m.length < info.nominal ? info.nominal - m.length : 0
    const seconds = (this.clock!.seconds(q + 1e-3) - this.clock!.seconds(q)) / 1e-3
    const total = info.nominal + upbeat
    for (let b = 0; b < total - 1e-3; b += beat) this.click(time + b * seconds, Math.abs(b % info.nominal) < 1e-3)
    return time + total * seconds
  }

  private seekLists(q: number) {
    const i = this.performance.notes.findIndex((n) => n.start >= q - 1e-3)
    this.next = i < 0 ? this.performance.notes.length : i
    const b = this.beats.findIndex((x) => x.q >= q - 1e-3)
    this.nextBeat = b < 0 ? this.beats.length : b
  }

  private tick() {
    const ctx = this.ctx!
    const now = ctx.currentTime
    if (now >= this.endsAt) {
      this.stop()
      this.at = 0
      this.onstop()
      return
    }
    // A page in the background is only woken about once a second.
    const until = now + (document.hidden ? 1.5 : AHEAD)
    for (;;) {
      const a = this.anchors[this.anchors.length - 1]
      const when = (q: number) => a.time + this.clock!.seconds(q) - this.clock!.seconds(a.q)
      const stop = this.loop && this.loop.to > a.q ? this.loop.to : this.performance.length
      const { notes } = this.performance
      while (this.next < notes.length && notes[this.next].start < stop - 1e-3 && when(notes[this.next].start) < until) {
        const n = notes[this.next++]
        this.note(n, when(n.start), n.start, stop)
      }
      while (this.nextBeat < this.beats.length && this.beats[this.nextBeat].q < stop - 1e-3 && when(this.beats[this.nextBeat].q) < until) {
        const b = this.beats[this.nextBeat++]
        if (this.metronome) this.click(when(b.q), b.strong)
      }
      const end = when(stop)
      if (end >= until) return
      if (!this.loop || stop !== this.loop.to) {
        this.endsAt = end + 0.4
        return
      }
      this.anchors = [...this.anchors.slice(-3), { time: end, q: this.loop.from }]
      this.seekLists(this.loop.from)
    }
  }

  private note(n: PlayedNote, time: number, from: number, stop = this.performance.length) {
    const end = Math.min(n.start + (n.staccato ? n.dur * 0.55 : n.dur), stop)
    if (end <= from) return
    const seconds = this.clock!.seconds(end) - this.clock!.seconds(from)
    this.voice(this.sound(n.track), n.midi + this.transpose, time, seconds, n.velocity, n.track)
  }

  private voice(sound: Sound, midi: number, time: number, seconds: number, velocity: number, track: string) {
    const ctx = this.ctx!
    void this.bank(sound).then((bank) => {
      const near = nearest(bank, midi)
      const sample = bank.ready.get(near)
      if (!sample) return
      const { attack, release, gain: level } = ENVELOPE[sound]
      const start = Math.max(time, ctx.currentTime)
      const source = ctx.createBufferSource()
      source.buffer = sample.buffer
      source.playbackRate.value = 2 ** ((midi - near) / 12)
      if (sample.loop) {
        source.loop = true
        ;[source.loopStart, source.loopEnd] = sample.loop
      }
      const gain = ctx.createGain()
      const peak = velocity * level
      const off = Math.max(start + attack, time + seconds - 0.03)
      gain.gain.setValueAtTime(0, start)
      gain.gain.linearRampToValueAtTime(peak, start + attack)
      gain.gain.setValueAtTime(peak, off)
      gain.gain.linearRampToValueAtTime(0, off + release)
      source.connect(gain).connect(this.gain(track))
      source.start(start)
      source.stop(off + release + 0.02)
      this.keep(source, gain, track)
    })
  }

  private keep(source: AudioScheduledSourceNode, gain: GainNode, track: string) {
    const entry = { source, gain, track }
    this.live.add(entry)
    source.onended = () => {
      this.live.delete(entry)
      gain.disconnect()
    }
  }

  private click(time: number, strong: boolean) {
    const ctx = this.ctx!
    const source = ctx.createOscillator()
    source.frequency.value = strong ? 1760 : 1175
    const gain = ctx.createGain()
    gain.gain.setValueAtTime(strong ? 0.5 : 0.3, time)
    gain.gain.exponentialRampToValueAtTime(0.001, time + 0.06)
    source.connect(gain).connect(this.out)
    source.start(time)
    source.stop(time + 0.07)
    this.keep(source, gain, '')
  }

  private silence() {
    clearInterval(this.timer)
    if (!this.ctx) return
    const now = this.ctx.currentTime
    for (const { source, gain } of this.live) {
      gain.gain.cancelScheduledValues(now)
      gain.gain.setTargetAtTime(0, now, 0.02)
      source.stop(now + 0.12)
    }
    this.live.clear()
  }

  stop() {
    this.run++
    this.at = this.position()
    this.playing = false
    this.silence()
  }

  seek(q: number) {
    this.at = Math.max(0, Math.min(q, this.performance.length))
    if (!this.playing) return
    this.anchors = []
    void this.play(false)
  }

  /** The starting notes one after the other, then together. */
  async give(notes: { midi: number; track: string }[]) {
    this.stop()
    const run = ++this.run
    const ctx = await this.wake()
    await this.prepare('piano', notes.map((n) => n.midi + this.transpose))
    if (run !== this.run) return
    let time = ctx.currentTime + 0.08
    for (const n of notes) {
      this.voice('piano', n.midi + this.transpose, time, 0.9, 0.8, '')
      time += 0.95
    }
    if (notes.length > 1) for (const n of notes) this.voice('piano', n.midi + this.transpose, time, 2, 0.7, '')
  }

  /** One short note, to hear a correction. */
  async taste(midi: number) {
    await this.wake()
    await this.prepare('piano', [midi + this.transpose])
    this.voice('piano', midi + this.transpose, this.ctx!.currentTime, 0.5, 0.8, '')
  }

  close() {
    this.stop()
    void this.ctx?.close()
  }
}

function nearest(bank: Bank, midi: number): number {
  if (bank.data[midi]) return midi
  return Object.keys(bank.data).map(Number).reduce((a, b) => (Math.abs(b - midi) < Math.abs(a - midi) ? b : a))
}

/** The samples last about two seconds; blend the middle into itself so that long notes can be held. */
function sustain(ctx: AudioContext, buffer: AudioBuffer): { buffer: AudioBuffer; loop?: [number, number] } {
  const rate = buffer.sampleRate
  const to = Math.floor(Math.min(buffer.duration * 0.62, 2.2) * rate)
  const fade = Math.floor(to * 0.3)
  const from = Math.floor(to * 0.4)
  if (from <= fade || to <= from) return { buffer }
  const out = ctx.createBuffer(buffer.numberOfChannels, to, rate)
  for (let c = 0; c < buffer.numberOfChannels; c++) {
    const a = buffer.getChannelData(c)
    const b = out.getChannelData(c)
    b.set(a.subarray(0, to))
    for (let i = 0; i < fade; i++) {
      const x = i / fade
      b[to - fade + i] = a[to - fade + i] * Math.cos((x * Math.PI) / 2) + a[from - fade + i] * Math.sin((x * Math.PI) / 2)
    }
  }
  return { buffer: out, loop: [from / rate, to / rate] }
}
