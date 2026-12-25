import { describe, expect, it } from 'vitest'
import { distance, pitchIn } from '../src/lib/pitch'
import { nameOf, onlyParts, parseXml, readScore } from '../src/lib/score'

const RATE = 48000
/** Something like a voice: many harmonics, the first not the strongest, some breath. */
const voice = (midi: number, breath = 0.02) => {
  const f = 440 * 2 ** ((midi - 69) / 12)
  let seed = 1
  return Float32Array.from({ length: 2048 }, (_, i) => {
    let v = 0
    ;[0.4, 1, 0.7, 0.5, 0.3, 0.2].forEach((a, h) => (v += a * Math.sin((2 * Math.PI * f * (h + 1) * i) / RATE + h)))
    seed = (seed * 16807) % 2147483647
    return 0.1 * v + breath * (seed / 1073741823 - 1)
  })
}

describe('listening to a singer', () => {
  it('hears every note a choir sings, to a few cents', () => {
    for (let m = 40; m <= 81; m += 0.7) {
      const heard = pitchIn(voice(m), RATE)
      expect(heard, `note ${m}`).not.toBeNull()
      expect(Math.abs(heard!.midi - m), `note ${m}`).toBeLessThan(0.06)
    }
  })
  it('ignores silence and noise', () => {
    expect(pitchIn(new Float32Array(2048), RATE)).toBeNull()
    expect(pitchIn(voice(60, 0).map((_, i) => Math.sin(i * i * 7.3) * 0.2), RATE)).toBeNull()
  })
  it('does not mind the octave', () => {
    expect(distance(48.2, 60)).toBeCloseTo(0.2)
    expect(distance(71.7, 60)).toBeCloseTo(-0.3)
    expect(distance(66, 60)).toBeCloseTo(-6)
  })
})

describe('what is shown', () => {
  const part = (id: string, step: string, alter: string) =>
    `<part id="${id}"><measure><attributes><divisions>1</divisions></attributes><note><pitch><step>${step}</step>${alter}<octave>4</octave></pitch><duration>4</duration></note></measure></part>`
  const doc = parseXml(
    `<score-partwise><part-list><score-part id="P1"><part-name>S</part-name></score-part><score-part id="P2"><part-name>A</part-name></score-part></part-list>${part('P1', 'B', '<alter>-1</alter>')}${part('P2', 'F', '<alter>1</alter>')}</score-partwise>`,
  )
  it('names notes', () => {
    const [b, f] = readScore(doc).notes.map((n) => n.el)
    expect([nameOf(b, 'letters', 0, true), nameOf(b, 'solfege'), nameOf(f, 'solfege'), nameOf(f, 'letters', 2), nameOf(b, 'letters', -2, true), nameOf(b, 'letters', 2, true)]).toEqual([
      'B♭4', 'Si♭', 'Fá♯', 'G♯', 'A♭4', 'C5',
    ])
  })
  it('keeps the ids when only one part is drawn', () => {
    const all = readScore(doc).notes.map((n) => n.id)
    expect([...onlyParts(doc, new Set([1])).querySelectorAll('note')].map((n) => n.id)).toEqual([all[1]])
    expect(readScore(doc).notes).toHaveLength(2)
    expect(onlyParts(doc, new Set([1])).querySelector('measure')!.id).toBe(doc.querySelector('measure')!.id)
  })
})
