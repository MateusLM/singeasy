// Plays a performance with sampled voices. Positions are in quarters, as in the score;
// the clock turns them into seconds.
import { beatLength, type Clock, type Measure, type Performance, type PlayedNote, type SoundName } from './score'

interface Bank {
  data: Record<string, string>
  held: [number, number] | null // the seconds of each recording that can be repeated
  loops: Record<string, [number, number]> | null // or, for a single singer, where each note goes round by itself
  ready: Map<number, { buffer: AudioBuffer; loop?: [number, number] }>
}

const AHEAD = 0.2
const LEVEL = 0.9
interface Character {
  gain: number
  attack: number
  release: number
  echo: number // how much of it the church gives back
  sung?: boolean
  place?: number // one singer, standing here: -1 is left, 1 right
}
const SOUNDS: Record<SoundName, Character> = {
  women: { gain: 1.25, attack: 0.07, release: 0.32, echo: 0.5, sung: true },
  men: { gain: 1.25, attack: 0.07, release: 0.32, echo: 0.5, sung: true },
  soprano: { gain: 1.85, attack: 0.05, release: 0.2, echo: 0.42, sung: true, place: -0.35 },
  alto: { gain: 1.85, attack: 0.05, release: 0.2, echo: 0.42, sung: true, place: -0.12 },
  tenor: { gain: 1.85, attack: 0.05, release: 0.2, echo: 0.42, sung: true, place: 0.12 },
  bass: { gain: 2, attack: 0.05, release: 0.2, echo: 0.42, sung: true, place: 0.35 },
  organ: { gain: 0.42, attack: 0.03, release: 0.16, echo: 0.5 },
  pedal: { gain: 0.6, attack: 0.05, release: 0.2, echo: 0.35 },
  strings: { gain: 1.1, attack: 0.08, release: 0.25, echo: 0.4 },
  flute: { gain: 0.6, attack: 0.05, release: 0.18, echo: 0.4 },
  piano: { gain: 6, attack: 0.004, release: 0.25, echo: 0.18 },
  harpsichord: { gain: 4, attack: 0.003, release: 0.15, echo: 0.25 },
}

/** One singer for each voice, all the choir, or the choir softly on "ooh". */
export type Choir = 'quartet' | 'full' | 'soft'
const CHOIRS: Record<Choir, { gain: number; slow: number; second: number; echo: number }> = {
  full: { gain: 1, slow: 1, second: 0.5, echo: 1 },
  soft: { gain: 0.85, slow: 1.7, second: 0.45, echo: 0.9 },
  quartet: { gain: 1, slow: 0.8, second: 0, echo: 1 },
}

export class Player {
  private ctx: AudioContext | null = null
  private out!: GainNode
  private gains = new Map<string, GainNode>()
  private sends = new Map<string, GainNode>()
  private room!: ConvolverNode
  private wet!: GainNode
  private banks = new Map<SoundName, Promise<Bank>>()
  private live = new Set<{ source: AudioScheduledSourceNode; gain: GainNode; track: string }>()
  private timer = 0
  private anchors: { time: number; q: number; rate: number }[] = []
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
  /** Repeating slowly at first, and a little faster each time. */
  climb = false
  pass = 0
  get rate() {
    return this.loop && this.climb ? Math.min(1, 0.64 + 0.06 * this.pass) : 1
  }
  sound: (track: string) => SoundName = () => 'women'
  onstop = () => {}
  private echo = true
  private choir: Choir = 'quartet'
  setChoir(choir: Choir) {
    if (choir === this.choir) return
    this.choir = choir
    if (this.playing) void this.play(false)
  }
  private echoOf(track: string) {
    const { echo, sung } = SOUNDS[this.sound(track)]
    return sung ? echo * CHOIRS[this.choir].echo : echo
  }
  /** Four voices and an organ aren't sung as loudly each as one alone: the more there are, the more each gives way. */
  private balance() {
    if (!this.ctx) return
    const heard = new Set(this.performance.notes.map((n) => n.track))
    let crowd = 0
    for (const t of heard) crowd += Math.min(1.5, this.volumes.get(t) ?? 1) ** 2
    this.out.gain.setTargetAtTime(LEVEL * Math.max(1, crowd) ** -0.42, this.ctx.currentTime, 0.12)
  }
  setEcho(on: boolean) {
    this.echo = on
    if (this.ctx) this.wet.gain.setTargetAtTime(on ? 1 : 0, this.ctx.currentTime, 0.1)
  }

  /** Has to be called from a tap: phones don't let a page make sound by itself. */
  private async wake(): Promise<AudioContext> {
    if (!this.ctx) {
      // Without this an iPhone set to silent plays nothing.
      const session = (navigator as unknown as { audioSession?: { type: string } }).audioSession
      if (session) session.type = 'playback'
      this.ctx = new AudioContext()
      const limiter = this.ctx.createDynamicsCompressor()
      // Only for the loudest moments. Left as it is, it squeezes everything, and turns a full choir into a wall.
      limiter.threshold.value = -9
      limiter.knee.value = 6
      limiter.ratio.value = 8
      limiter.release.value = 0.35
      this.out = this.ctx.createGain()
      this.out.gain.value = LEVEL
      this.out.connect(limiter).connect(this.ctx.destination)
      this.room = this.ctx.createConvolver()
      this.room.buffer = church(this.ctx)
      this.wet = this.ctx.createGain()
      this.wet.gain.value = this.echo ? 1 : 0
      this.room.connect(this.wet).connect(this.out)
    }
    if (this.ctx.state !== 'running') await this.ctx.resume()
    return this.ctx
  }

  private bank(sound: SoundName): Promise<Bank> {
    if (!this.banks.has(sound)) {
      const loading = fetch(`./sounds/${sound}.json`).then(async (r) => {
        if (!r.ok) throw new Error('The sounds could not be loaded. Check the connection and press play again.')
        const file = await r.json()
        return { data: file.notes ?? file, held: file.held ?? null, loops: file.loops ?? null, ready: new Map() } as Bank
      })
      loading.catch(() => this.banks.delete(sound))
      this.banks.set(sound, loading)
    }
    return this.banks.get(sound)!
  }

  private async prepare(sound: SoundName, midis: Iterable<number>) {
    const ctx = this.ctx!
    const bank = await this.bank(sound)
    await Promise.all(
      [...new Set([...midis].map((m) => nearest(bank, m)))].map(async (m) => {
        if (bank.ready.has(m)) return
        const bytes = Uint8Array.from(atob(bank.data[m]), (c) => c.charCodeAt(0))
        const buffer = await ctx.decodeAudioData(bytes.buffer)
        bank.ready.set(m, bank.loops ? { buffer, loop: bank.loops[m] } : bank.held ? sustain(ctx, buffer, bank.held) : { buffer })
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
      const send = this.ctx!.createGain()
      send.gain.value = track ? this.echoOf(track) : 0.1
      this.sends.set(track, send)
      g.connect(send).connect(this.room)
      this.gains.set(track, g)
    }
    return g
  }

  setVolume(track: string, volume: number) {
    this.volumes.set(track, volume)
    if (this.ctx) this.gain(track).gain.setTargetAtTime(volume, this.ctx.currentTime, 0.03)
    this.balance()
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

  /** How fast it goes now; the next round may already be prepared. */
  get speed() {
    const now = this.ctx?.currentTime ?? 0
    return (this.anchors.findLast((a) => a.time <= now) ?? this.anchors[0])?.rate ?? 1
  }

  position(): number {
    if (!this.playing || !this.ctx || !this.clock || !this.anchors.length) return this.at
    const now = this.ctx.currentTime - (this.ctx.outputLatency || 0)
    const a = this.anchors.findLast((x) => x.time <= now) ?? this.anchors[0]
    if (now <= a.time) return a.q
    return Math.min(this.clock.quarters(this.clock.seconds(a.q) + (now - a.time) * a.rate), this.performance.length)
  }

  async play(count = this.countIn) {
    if (!this.clock) return
    const run = ++this.run
    const from = this.at
    await this.wake()
    const wanted = new Map<SoundName, Set<number>>()
    for (const n of this.performance.notes) {
      const sound = this.sound(n.track)
      if (!wanted.has(sound)) wanted.set(sound, new Set())
      wanted.get(sound)!.add(n.midi + this.transpose)
    }
    await Promise.all([...wanted].map(([sound, midis]) => this.prepare(sound, midis)))
    if (run !== this.run) return
    for (const [track, send] of this.sends) if (track) send.gain.value = this.echoOf(track)
    this.balance()
    this.silence()
    let q = from >= this.performance.length - 1e-3 ? 0 : from
    if (this.loop && (q < this.loop.from - 1e-3 || q >= this.loop.to - 1e-3)) q = this.loop.from
    const rate = this.rate
    let time = this.ctx!.currentTime + 0.08
    if (count) time = this.count(q, time)
    this.playing = true
    this.anchors = [{ time, q, rate }]
    this.endsAt = Infinity
    this.seekLists(q)
    // Notes already sounding at this point.
    for (const n of this.performance.notes) if (n.start < q - 1e-3 && n.start + n.dur > q + 1e-3) this.note(n, time, q, rate)
    this.tick()
    this.timer = window.setInterval(() => this.tick(), 25)
  }

  private count(q: number, time: number): number {
    const m = this.performance.measures.findLast((x) => x.start <= q + 1e-3) ?? this.performance.measures[0]
    const info = this.scoreMeasures[m.index]
    const beat = beatLength(info)
    const upbeat = m.start === 0 && m.length < info.nominal ? info.nominal - m.length : 0
    const seconds = (this.clock!.seconds(q + 1e-3) - this.clock!.seconds(q)) / 1e-3 / this.rate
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
      const when = (q: number) => a.time + (this.clock!.seconds(q) - this.clock!.seconds(a.q)) / a.rate
      const stop = this.loop && this.loop.to > a.q ? this.loop.to : this.performance.length
      const { notes } = this.performance
      while (this.next < notes.length && notes[this.next].start < stop - 1e-3 && when(notes[this.next].start) < until) {
        const n = notes[this.next++]
        this.note(n, when(n.start), n.start, a.rate, stop)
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
      this.pass++
      this.anchors = [...this.anchors.slice(-3), { time: end, q: this.loop.from, rate: this.rate }]
      this.seekLists(this.loop.from)
    }
  }

  private note(n: PlayedNote, time: number, from: number, rate: number, stop = this.performance.length) {
    const end = Math.min(n.start + (n.staccato ? n.dur * 0.55 : n.dur), stop)
    if (end <= from) return
    const seconds = (this.clock!.seconds(end) - this.clock!.seconds(from)) / rate
    const sound = this.sound(n.track)
    if (!SOUNDS[sound].sung) return this.voice(sound, n.midi + this.transpose, time, seconds, n.velocity, n.track)
    // Does the voice come from another note, and go on to one, without taking breath?
    const { notes } = this.performance
    const joined = (at: number) => notes.some((o) => o !== n && o.track === n.track && Math.abs(at - (o.start + o.dur)) < 1e-3)
    const goes = notes.some((o) => o !== n && o.track === n.track && Math.abs(o.start - (n.start + n.dur)) < 1e-3)
    this.sing(sound, n.midi + this.transpose, time, seconds, n, from === n.start && joined(n.start), goes && !n.staccato)
  }

  /** What the mouth does to the voice. Soft singing is darker, not only quieter, and "ooh" darker than "aah". */
  private mouth(midi: number, velocity: number): { from: AudioNode; to: AudioNode } {
    const ctx = this.ctx!
    const colour = ctx.createBiquadFilter()
    colour.type = 'lowpass'
    colour.Q.value = 0.3
    colour.frequency.value = 1400 + 11000 * velocity ** 2
    if (this.choir !== 'soft') return { from: colour, to: colour }
    // Rounded lips keep the note itself and its first overtone, and close the rest.
    const own = 440 * 2 ** ((midi - 69) / 12)
    colour.frequency.value = Math.max(800, own * 1.8)
    const lips = ctx.createBiquadFilter()
    lips.type = 'highshelf'
    lips.frequency.value = Math.max(1300, own * 2.4)
    lips.gain.value = -7
    colour.connect(lips)
    return { from: colour, to: lips }
  }

  /** A section of the choir: two groups of singers who are never quite together. */
  private sing(sound: SoundName, midi: number, time: number, seconds: number, n: PlayedNote, comes: boolean, goes: boolean) {
    const ctx = this.ctx!
    void this.bank(sound).then((bank) => {
      const { gain: level, release } = SOUNDS[sound]
      const choir = CHOIRS[this.choir]
      const near = nearest(bank, midi)
      const other = nearest(bank, midi + (midi % 2 ? 2 : -2))
      const slur = comes && !n.syllable
      const { place } = SOUNDS[sound]
      const alone = place !== undefined
      // One throat can't sing two notes: a single singer slides from one to the next, and quickly.
      const before = alone && slur ? this.performance.notes.findLast((o) => o.track === n.track && o !== n && Math.abs(o.start + o.dur - n.start) < 1e-3) : undefined
      const slide = before && Math.abs(before.midi - n.midi) <= 5 ? before.midi - n.midi : 0
      for (const [k, key] of [near, bank.ready.has(other) ? other : near].entries()) {
        const sample = bank.ready.get(key)
        if (!sample || (k && !choir.second)) continue
        const start = Math.max(time + (k ? 0.012 + Math.random() * 0.022 : Math.random() * 0.008), ctx.currentTime)
        const source = ctx.createBufferSource()
        source.buffer = sample.buffer
        const tune = 2 ** ((midi - key + (k ? 0.05 : -0.03) + (Math.random() - 0.5) * 0.05) / 12)
        source.playbackRate.value = tune
        if (slide) {
          source.playbackRate.setValueAtTime(tune * 2 ** ((slide * 0.7) / 12), start)
          source.playbackRate.exponentialRampToValueAtTime(tune, start + Math.min(0.075, seconds * 0.4))
        } else if (!comes && seconds > 0.35) {
          // Voices reach a first note from just below.
          source.playbackRate.setValueAtTime(tune * 0.985, start)
          source.playbackRate.exponentialRampToValueAtTime(tune, start + 0.13)
        }
        if (sample.loop) {
          source.loop = true
          ;[source.loopStart, source.loopEnd] = sample.loop
        }
        const { from, to } = this.mouth(midi, n.velocity)
        const gain = ctx.createGain()
        const peak = n.velocity * level * choir.gain * (k ? choir.second : 0.8) * (0.95 + Math.random() * 0.1)
        // Within a word the notes run into each other; a new syllable starts afresh; a phrase with a breath.
        const attack = Math.min(seconds * 0.5, (slur ? (alone ? 0.06 : 0.11) : comes ? 0.055 : 0.09) * choir.slow)
        const off = Math.max(start + attack, time + seconds - (goes ? 0.01 : 0.05))
        const g = gain.gain
        g.setValueAtTime(0, start)
        if (seconds > 1.1) {
          // Long notes grow a little and are let go gently.
          g.linearRampToValueAtTime(peak * 0.84, start + attack)
          g.linearRampToValueAtTime(peak, start + Math.min(seconds * 0.45, 1.6))
          g.linearRampToValueAtTime(peak * (goes ? 0.95 : 0.82), off)
        } else {
          g.linearRampToValueAtTime(peak, start + attack)
          g.setValueAtTime(peak, off)
        }
        const fade = (goes ? (alone ? 0.055 : 0.13) : release) * Math.max(1, choir.slow * 0.8)
        g.linearRampToValueAtTime(0, off + fade)
        source.connect(from)
        to.connect(gain)
        if (alone && ctx.createStereoPanner) {
          const stand = ctx.createStereoPanner()
          stand.pan.value = place
          gain.connect(stand).connect(this.gain(n.track))
        } else gain.connect(this.gain(n.track))
        // Skip the beginning of the recording, where the singers come in, when they are already singing.
        // And never twice from the same moment, which is how machines sing.
        source.start(start, alone ? (slur ? 0.35 : comes ? 0.06 : 0) + Math.random() * 0.15 : slur ? 0.5 + k * 0.3 : comes ? 0.1 : 0)
        source.stop(off + fade + 0.02)
        this.keep(source, gain, n.track)
      }
    })
  }

  private voice(sound: SoundName, midi: number, time: number, seconds: number, velocity: number, track: string) {
    const ctx = this.ctx!
    void this.bank(sound).then((bank) => {
      const near = nearest(bank, midi)
      const sample = bank.ready.get(near)
      if (!sample) return
      const { attack, release, gain: level } = SOUNDS[sound]
      const start = Math.max(time, ctx.currentTime)
      const source = ctx.createBufferSource()
      source.buffer = sample.buffer
      source.playbackRate.value = 2 ** ((midi - near) / 12)
      if (sample.loop) {
        source.loop = true
        ;[source.loopStart, source.loopEnd] = sample.loop
      }
      const gain = ctx.createGain()
      // An organ pipe is as loud as it is, whatever the player feels.
      const peak = (sound === 'organ' || sound === 'pedal' || sound === 'harpsichord' ? 0.55 + 0.35 * velocity : velocity) * level
      const off = Math.max(start + attack, time + seconds - 0.03)
      gain.gain.setValueAtTime(0, start)
      gain.gain.linearRampToValueAtTime(peak, start + attack)
      gain.gain.setValueAtTime(peak, off)
      gain.gain.linearRampToValueAtTime(0, off + release)
      if (SOUNDS[sound].sung) {
        const { from, to } = this.mouth(midi, 1)
        source.connect(from)
        to.connect(gain)
      } else source.connect(gain)
      gain.connect(this.gain(track))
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
    gain.gain.setValueAtTime(strong ? 0.8 : 0.5, time)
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

  /** Some notes together, each with its own voice, for as long as one needs to find them. */
  async hear(notes: { midi: number; track: string }[], seconds = 1.7) {
    if (this.playing) return
    const run = ++this.run
    const ctx = await this.wake()
    await Promise.all(notes.map((n) => this.prepare(this.sound(n.track), [n.midi + this.transpose])))
    if (run !== this.run) return
    this.silence()
    // Straight to the speakers: what is chosen should be heard, however quiet its voice is set.
    for (const n of notes) this.voice(this.sound(n.track), n.midi + this.transpose, ctx.currentTime + 0.03, seconds, 0.75, '')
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

/** Blends the middle of a recording into itself, so that a note can be held as long as it takes. */
function sustain(ctx: AudioContext, buffer: AudioBuffer, held: [number, number]): { buffer: AudioBuffer; loop?: [number, number] } {
  const rate = buffer.sampleRate
  const to = Math.floor(Math.min(held[1], buffer.duration - 0.05) * rate)
  const from = Math.floor(held[0] * rate)
  const fade = Math.floor(Math.min(from * 0.8, (to - from) * 0.45))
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

/** The answer of a stone church: a few early walls, then two and a half seconds that lose their brightness first. */
function church(ctx: AudioContext): AudioBuffer {
  const rate = ctx.sampleRate
  const out = ctx.createBuffer(2, Math.floor(2.8 * rate), rate)
  for (let c = 0; c < 2; c++) {
    const d = out.getChannelData(c)
    let low = 0
    for (let i = Math.floor(0.022 * rate); i < d.length; i++) {
      const t = i / rate
      const open = 0.55 * Math.exp(-t * 1.9) + 0.04
      low += open * ((Math.random() * 2 - 1) - low)
      d[i] = low * Math.exp(-t * 2.5) * Math.min(1, (t - 0.022) / 0.05)
    }
    for (const [t, g] of [[0.019, 0.5], [0.031, 0.36], [0.047, 0.3], [0.063, 0.22]]) d[Math.floor((t + c * 0.0037) * rate)] += g
  }
  return out
}
