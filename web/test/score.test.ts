import { describe, expect, it } from 'vitest'
import {
  Clock, assignNotes, guessStaves, lengthOf, moveStep, parseXml, perform, pitchOf, playingOrder, readScore, setAlter, setLength,
  soloists, toggleRest, tracksOf,
} from '../src/lib/score'

const n = (p: string, d = 1, voice = 1, more = '', staff = 1) => {
  const type = { 1: 'quarter', 2: 'half', 4: 'whole' }[d]
  const pitch = p === 'r' ? '<rest/>' : `<pitch><step>${p[0]}</step><octave>${p[1]}</octave></pitch>`
  const chord = more.includes('chord') ? '<chord/>' : ''
  return `<note>${chord}${pitch}<duration>${d}</duration><voice>${voice}</voice><type>${type}</type><staff>${staff}</staff>${more.replace('chord', '')}</note>`
}
const back = (d: number) => `<backup><duration>${d}</duration></backup>`
const attrs = '<attributes><divisions>1</divisions><key><fifths>1</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time></attributes>'
const file = (...parts: string[][]) =>
  `<score-partwise><part-list>${parts.map((_, i) => `<score-part id="P${i}"><part-name>Voice</part-name></score-part>`).join('')}</part-list>${parts
    .map((ms, i) => `<part id="P${i}">${ms.map((m, k) => `<measure number="${k + 1}">${k ? '' : attrs}${m}</measure>`).join('')}</part>`)
    .join('')}</score-partwise>`
const open = (...parts: string[][]) => readScore(parseXml(file(...parts)))
const whole = n('C4', 4)
const rep = (d: string) => `<barline><repeat direction="${d}"/></barline>`
const volta = (k: string, type: string) => `<barline><ending number="${k}" type="${type}"/></barline>`

describe('voices', () => {
  const sa = n('G4', 4) + back(4) + n('D4', 4, 2)
  const tb = n('B3', 4) + back(4) + n('G2', 4, 2)

  it('splits a short score into soprano, alto, tenor and bass', () => {
    const s = open([sa, sa], [tb, tb])
    const staves = guessStaves(s)
    expect(tracksOf(s, staves).map((t) => t.name)).toEqual(['Soprano', 'Alto', 'Tenor', 'Bass'])
    const p = perform(s, staves)
    expect(p.notes.slice(0, 4).map((x) => [x.track, x.midi])).toEqual([['0:1:a', 67], ['0:1:b', 62], ['1:1:a', 59], ['1:1:b', 43]])
  })

  it('gives each voice its own singer', () => {
    const s = open([sa, sa], [tb, tb])
    const tracks = tracksOf(s, guessStaves(s))
    expect([...soloists(tracks, perform(s, guessStaves(s))).values()]).toEqual(['soprano', 'alto', 'tenor', 'bass'])
    // without names, by how high they lie
    const unnamed = tracks.map((t) => ({ ...t, name: 'Voice' }))
    expect(soloists(unnamed, perform(s, guessStaves(s))).get('1:1:b')).toBe('bass')
    const [soprano, alto] = tracks
    expect([...soloists([alto], perform(s, guessStaves(s))).values()]).toEqual(['alto'])
    expect(soloists([{ ...soprano, name: 'Voice' }], perform(s, guessStaves(s))).get(soprano.id)).toBe('soprano')
  })

  it('divides chords on one stem and gives a lone note to both voices', () => {
    const s = open([n('D4', 2) + n('G4', 2, 1, 'chord') + n('A4', 2)])
    const who = assignNotes(s, [{ key: '0:1', part: 0, staff: 1, mode: 'two' }])
    expect(s.notes.map((x) => who.get(x.id))).toEqual([['0:1:b'], ['0:1:a'], ['0:1:a', '0:1:b']])
  })

  it('keeps four single staves as four voices', () => {
    const s = open([whole], [whole], [whole], [whole])
    expect(tracksOf(s, guessStaves(s)).map((t) => t.name)).toEqual(['Soprano', 'Alto', 'Tenor', 'Bass'])
  })

  it('finds the piano under the choir', () => {
    const piano = sa + back(4) + n('G2', 4, 5, '', 2)
    const s = open([sa], [tb], [piano])
    expect(tracksOf(s, guessStaves(s)).map((t) => t.name)).toEqual(['Soprano', 'Alto', 'Tenor', 'Bass', 'Piano'])
  })
})

describe('playing order', () => {
  const order = (...ms: string[]) => playingOrder(open(ms).measures)
  it('repeats', () => {
    expect(order(whole, whole + rep('backward'), whole)).toEqual([0, 1, 0, 1, 2])
    expect(order(whole, rep('forward') + whole, whole + rep('backward'), whole)).toEqual([0, 1, 2, 1, 2, 3])
    expect(order(whole + rep('backward'), rep('forward') + whole + rep('backward'))).toEqual([0, 0, 1, 1])
  })
  it('voltas', () => {
    const first = volta('1', 'start') + whole + rep('backward') + volta('1', 'stop')
    const second = volta('2', 'start') + whole + volta('2', 'stop')
    expect(order(whole, first, second, whole)).toEqual([0, 1, 0, 2, 3])
    expect(order(whole, first, second, whole + rep('backward'), whole)).toEqual([0, 1, 0, 2, 3, 3, 4])
    const both = volta('1, 2', 'start') + whole + rep('backward') + volta('1, 2', 'stop')
    expect(order(whole, both, volta('3', 'start') + whole + volta('3', 'stop'))).toEqual([0, 1, 0, 1, 0, 2])
  })
  it('da capo al fine and dal segno al coda', () => {
    expect(order(whole, whole + '<sound fine="yes"/>', whole + '<sound dacapo="yes"/>')).toEqual([0, 1, 2, 0, 1])
    expect(order(whole, '<sound segno="a"/>' + whole, whole + '<sound tocoda="b"/>', whole + '<sound dalsegno="a"/>', '<sound coda="b"/>' + whole)).toEqual([0, 1, 2, 3, 1, 2, 4])
  })
})

describe('timing', () => {
  it('joins tied notes, also across a repeat', () => {
    const s = open([n('C4', 4, 1, '<tie type="start"/>'), n('C4', 4, 1, '<tie type="stop"/>') + rep('backward')])
    expect(perform(s, guessStaves(s)).notes.map((x) => [x.start, x.dur])).toEqual([[0, 8], [8, 8]])
  })
  it('sings each verse with the right voices', () => {
    const verse = (k: string) => n('C4', 4).replace('<note>', `<note time-only="${k}">`) + rep('backward')
    const s = open([verse('1')], [verse('2')])
    expect(perform(s, guessStaves(s)).notes.map((x) => [x.track, x.start])).toEqual([['0:1', 0], ['1:1', 4]])
  })
  it('one misread staff does not push the others out of time', () => {
    const s = open([whole, whole], [n('C4', 2) + n('C4', 4), whole])
    expect(s.measures.map((m) => [m.length, m.problems.length])).toEqual([[4, 1], [4, 0]])
  })
  it('accepts an upbeat', () => {
    const s = open([n('C4', 1), whole], [n('C4', 1), whole])
    expect(s.measures.map((m) => [m.length, m.problems.length])).toEqual([[1, 0], [4, 0]])
  })
  it('accepts a long last note when several voices have it', () => {
    const long = n('C4', 4).replace('<duration>4', '<duration>8')
    expect(open([whole, long], [whole, long]).measures.map((m) => [m.length, m.problems.length])).toEqual([[4, 0], [8, 0]])
    expect(open([whole, long]).measures[1]).toMatchObject({ length: 8, problems: ['Too many beats'] })
  })
  it('never loses a note, whatever the time signature says', () => {
    const psalm = n('C5', 4) + n('B4', 1) + n('A4', 1) + n('G4', 2)
    const s = open([whole, psalm, n('C4', 2)])
    expect(perform(s, guessStaves(s)).notes.map((x) => [x.start, x.dur])).toEqual([[0, 4], [4, 4], [8, 1], [9, 1], [10, 2], [12, 2]])
    // one voice misread as six beats among others of four
    const t = open([whole], [n('C4', 2) + n('D4', 2) + n('E4', 2)], [whole])
    expect(t.measures[0].length).toBe(4)
    const second = perform(t, guessStaves(t)).notes.filter((x) => x.track === '1:1')
    expect(second.map((x) => x.midi)).toEqual([60, 62, 64])
    expect(second[2].start + second[2].dur).toBeCloseTo(4)
  })
  it('accepts a bar split in two, but not a bar that is just too short', () => {
    const [half, rest] = [n('C4', 2) + n('C4', 1), n('C4', 1)]
    const problems = (...ms: string[]) => open(ms, ms).measures.map((m) => m.problems.length)
    expect(problems(whole, half, rest, whole)).toEqual([0, 0, 0, 0])
    expect(problems(whole, half, whole, whole)).toEqual([0, 1, 0, 0])
  })
  it('converts both ways, holding fermatas', () => {
    const s = open([n('C4', 2) + n('C4', 2, 1, '<notations><fermata/></notations>'), whole])
    const p = perform(s, guessStaves(s))
    const c = new Clock(s, p, 60, true)
    expect(c.seconds(2)).toBeCloseTo(2)
    expect(c.seconds(4)).toBeCloseTo(5.2)
    expect(c.seconds(8)).toBeCloseTo(9.2)
    for (const q of [0, 1.3, 3, 4, 7.9]) expect(c.quarters(c.seconds(q))).toBeCloseTo(q)
    expect(new Clock(s, p, 60, false).seconds(8)).toBeCloseTo(8)
  })
})

describe('corrections', () => {
  it('moves by step in the key', () => {
    const s = open([n('E4', 4)])
    moveStep(s.notes[0].el, 1)
    expect(pitchOf(s.notes[0].el)).toBe(66) // F sharp in G major
    setAlter(s.notes[0].el, 0)
    expect(pitchOf(s.notes[0].el)).toBe(65)
    moveStep(s.notes[0].el, -3)
    expect(pitchOf(s.notes[0].el)).toBe(60)
  })
  it('changes a length without moving the next voice', () => {
    const s = open([n('G4', 2) + n('G4', 1) + back(3) + n('D4', 4, 2)])
    setLength(s.notes[1].el, 1, true)
    expect(lengthOf(s.notes[1].el)).toEqual({ quarters: 1, dotted: true })
    const again = readScore(s.doc)
    expect(again.notes.map((x) => [x.onset, x.dur])).toEqual([[0, 2], [2, 1.5], [0, 4]])
  })
  it('turns notes into rests and back, and takes notes out of chords', () => {
    const s = open([n('D4', 4) + n('G4', 4, 1, 'chord'), whole])
    toggleRest(s.notes[0].el)
    expect(readScore(s.doc).notes.map((x) => [x.midi, x.onset])).toEqual([[67, 0], [60, 0]])
    toggleRest(s.notes[2].el)
    expect(readScore(s.doc).notes[1].midi).toBeNull()
    toggleRest(s.notes[2].el)
    expect(readScore(s.doc).notes[1].midi).toBe(67)
  })
})
