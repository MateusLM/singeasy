// Listens to a singer: which pitch, and how clearly.

export interface Heard {
  midi: number // with cents, as in 60.12
  clarity: number // 1: a pure tone
}

/** The McLeod pitch method: the first strong peak of how well the sound matches itself, shifted. */
export function pitchIn(x: Float32Array, rate: number, low = 65, high = 1100): Heard | null {
  const size = x.length
  let energy = 0
  for (const v of x) energy += v * v
  if (Math.sqrt(energy / size) < 0.006) return null // silence
  const from = Math.floor(rate / high)
  const to = Math.min(Math.ceil(rate / low), size >> 1)
  const match = new Float32Array(to + 2)
  const window = size - to - 1
  for (let lag = from - 1; lag <= to + 1; lag++) {
    let same = 0
    let both = 0
    for (let i = 0; i < window; i++) {
      same += x[i] * x[i + lag]
      both += x[i] * x[i] + x[i + lag] * x[i + lag]
    }
    match[lag] = both ? (2 * same) / both : 0
  }
  let best = 0
  const peaks: number[] = []
  // The shift by nothing always matches: begin after it has stopped to.
  let lag = from
  while (lag < to && match[lag] > 0.5 && match[lag] <= match[lag - 1]) lag++
  for (; lag <= to; lag++) {
    if (match[lag] > match[lag - 1] && match[lag] >= match[lag + 1]) {
      peaks.push(lag)
      best = Math.max(best, match[lag])
    }
  }
  const p = peaks.find((l) => match[l] > 0.88 * best)
  if (!p || best < 0.6) return null
  const [a, b, c] = [match[p - 1], match[p], match[p + 1]]
  const exact = p + (a - c) / (2 * (a - 2 * b + c) || 1)
  return { midi: 69 + 12 * Math.log2(rate / exact / 440), clarity: b }
}

/** How far a voice is from a note, in semitones; the octave doesn't matter, men and women sing the same tune. */
export const distance = (sung: number, note: number) => ((((sung - note + 6) % 12) + 12) % 12) - 6

export class Microphone {
  private stream: MediaStream | null = null
  private ctx: AudioContext | null = null
  private analyser!: AnalyserNode
  private data = new Float32Array(2048)

  async start() {
    if (!navigator.mediaDevices?.getUserMedia) throw new Error('This page can only use the microphone over https.')
    const session = (navigator as unknown as { audioSession?: { type: string } }).audioSession
    if (session) session.type = 'play-and-record'
    try {
      // The browser's own cleaning is made for speech and bends singing; only keep it from hearing the app.
      this.stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: false, autoGainControl: false } })
    } catch {
      throw new Error('The microphone is not allowed. Open the settings of this page, beside its address, and allow it.')
    }
    this.ctx = new AudioContext()
    await this.ctx.resume()
    this.analyser = this.ctx.createAnalyser()
    this.analyser.fftSize = 2048
    this.ctx.createMediaStreamSource(this.stream).connect(this.analyser)
  }
  hear(): Heard | null {
    if (!this.ctx) return null
    this.analyser.getFloatTimeDomainData(this.data)
    return pitchIn(this.data, this.ctx.sampleRate)
  }
  stop() {
    this.stream?.getTracks().forEach((t) => t.stop())
    void this.ctx?.close()
    this.stream = this.ctx = null
    const session = (navigator as unknown as { audioSession?: { type: string } }).audioSession
    if (session) session.type = 'playback'
  }
}
