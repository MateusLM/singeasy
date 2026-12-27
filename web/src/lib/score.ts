// The score model: MusicXML in, notes / voices / playing order out.
// Everything that is shown, played or edited goes through the same XML document,
// so ids set here are the ids of the drawn notes too.

export type StaffMode = 'one' | 'two' | 'instrument'

export interface Staff {
  key: string // "part:staff"
  part: number
  staff: number
  mode: StaffMode
}

export interface Track {
  id: string // "0:1", "0:1:a" (upper voice), "0:1:b" (lower voice), "2" (instrument)
  name: string
  kind: 'voice' | 'instrument'
}

export interface Note {
  id: string
  el: Element
  part: number
  staff: number
  voice: string
  measure: number
  onset: number // quarters from the start of the measure
  dur: number
  midi: number | null // null: a rest
  grace: boolean
  tieStart: boolean
  tieStop: boolean
  fermata: boolean
  staccato: boolean
  velocity: number
  passes: number[] | null // the times through a repeat it is sung, null for all
}

export interface Measure {
  index: number
  number: string
  length: number
  nominal: number
  beats: number
  beatType: number
  forward: boolean
  backward: number // times the section is played, 0 when there is no repeat
  endings: number[] // the voltas this measure belongs to
  marks: { segno?: boolean; coda?: boolean; fine?: boolean; toCoda?: boolean; dacapo?: boolean; dalsegno?: boolean }
  problems: string[]
}

export interface Score {
  doc: Document
  title: string
  measures: Measure[]
  notes: Note[]
  staves: { key: string; part: number; staff: number; partName: string }[]
  tempo: number // quarters a minute
  tempoChanges: { measure: number; onset: number; tempo: number }[]
}

export type Soloist = 'soprano' | 'alto' | 'tenor' | 'bass'
export type SoundName = Soloist | 'women' | 'men' | 'organ' | 'pedal' | 'piano' | 'harpsichord' | 'strings' | 'flute'

export interface PlayedNote {
  track: string
  ids: string[]
  midi: number
  start: number // quarters from the start of the performance
  dur: number
  velocity: number
  staccato: boolean
  syllable: boolean // sung anew, not carried on from the note before
}

export interface PlayedMeasure {
  index: number
  start: number
  length: number
}

export interface Performance {
  notes: PlayedNote[]
  measures: PlayedMeasure[]
  length: number
}

const STEPS = ['C', 'D', 'E', 'F', 'G', 'A', 'B']
const SEMIS = [0, 2, 4, 5, 7, 9, 11]
const DYNAMICS: Record<string, number> = {
  pppp: 0.25, ppp: 0.3, pp: 0.38, p: 0.48, mp: 0.6, mf: 0.72, f: 0.85, ff: 0.95, fff: 1, ffff: 1,
  sf: 0.9, sfz: 0.95, fp: 0.6, fz: 0.9,
}
const EPS = 1e-4

const child = (e: Element, tag: string) => [...e.children].find((c) => c.tagName === tag) ?? null
const text = (e: Element | null, tag: string) => (e && child(e, tag)?.textContent?.trim()) || ''
const num = (e: Element | null, tag: string, fallback = 0) => {
  const v = parseFloat(text(e, tag))
  return Number.isFinite(v) ? v : fallback
}
const same = (a: number, b: number) => Math.abs(a - b) < EPS

export function pitchOf(note: Element): number | null {
  const p = child(note, 'pitch')
  if (!p) return null
  return 12 * (num(p, 'octave') + 1) + SEMIS[STEPS.indexOf(text(p, 'step'))] + num(p, 'alter')
}

/** Reads the XML text. Durations are rescaled so that a sixteenth triplet is still a whole number. */
export function parseXml(xml: string): Document {
  const doc = new DOMParser().parseFromString(xml, 'application/xml')
  if (doc.getElementsByTagName('parsererror').length) throw new Error('This file is not valid MusicXML.')
  if (doc.documentElement.tagName !== 'score-partwise')
    throw new Error('Only part-by-part MusicXML files can be opened. Export the score again as MusicXML.')
  let n = 0
  let m = 0
  for (const part of doc.querySelectorAll('part')) {
    let factor = 1
    for (const measure of part.querySelectorAll(':scope > measure')) {
      measure.setAttribute('id', `m${m++}`)
      for (const e of measure.children) {
        if (e.tagName === 'attributes') {
          const d = child(e, 'divisions')
          if (d) {
            const old = parseFloat(d.textContent || '1') || 1
            factor = old % 48 === 0 ? 1 : 48
            d.textContent = String(old * factor)
          }
        } else if (['note', 'backup', 'forward'].includes(e.tagName)) {
          const d = child(e, 'duration')
          if (d) d.textContent = String(Math.round(parseFloat(d.textContent || '0') * factor))
          if (e.tagName === 'note') e.setAttribute('id', `n${n++}`)
        }
      }
    }
  }
  if (!n) throw new Error('No notes were found in this file.')
  return doc
}

export const toXml = (doc: Document) => new XMLSerializer().serializeToString(doc)

/** The first notes of the top voice. */
export function openingTune(score: Score): number[] {
  const top = new Map<string, { at: number; midi: number }>()
  const first = score.notes.find((n) => n.midi !== null && !n.grace)
  for (const n of score.notes) {
    if (!first || n.midi === null || n.grace || n.tieStop || n.part !== first.part || n.staff !== first.staff) continue
    const at = n.measure * 1000 + n.onset
    const k = at.toFixed(3)
    if (!top.has(k) || top.get(k)!.midi < n.midi) top.set(k, { at, midi: n.midi })
  }
  return [...top.values()].sort((a, b) => a.at - b.at).slice(0, 10).map((x) => x.midi)
}

export function readScore(doc: Document): Score {
  const names = new Map<string, string>()
  for (const p of doc.querySelectorAll('part-list > score-part')) names.set(p.getAttribute('id') || '', text(p, 'part-name'))

  const measures: Measure[] = []
  const notes: Note[] = []
  const staves = new Map<string, Score['staves'][number]>()
  const tempoChanges: Score['tempoChanges'] = []
  const parts = [...doc.querySelectorAll('part')]
  // Where each staff's music ends, by measure, to find misread bars.
  const ends: Map<string, number>[] = []

  parts.forEach((part, pi) => {
    let divisions = 1
    let transpose = 0
    let beats = 4
    let beatType = 4
    let velocity = 0.72
    let voltas: number[] = []
    ;[...part.children].filter((c) => c.tagName === 'measure').forEach((el, mi) => {
      let at = 0
      let onset = 0
      ends[mi] ??= new Map()
      const measure: Measure = (measures[mi] ??= {
        index: mi, number: el.getAttribute('number') || String(mi + 1), length: 0, nominal: 0, beats, beatType,
        forward: false, backward: 0, endings: [], marks: {}, problems: [],
      })
      const sound = (s: Element) => {
        const t = parseFloat(s.getAttribute('tempo') || '')
        if (t > 0) tempoChanges.push({ measure: mi, onset: at / divisions, tempo: t })
        if (s.hasAttribute('segno')) measure.marks.segno = true
        if (s.hasAttribute('coda')) measure.marks.coda = true
        if (s.hasAttribute('fine')) measure.marks.fine = true
        if (s.hasAttribute('tocoda')) measure.marks.toCoda = true
        if (s.hasAttribute('dacapo')) measure.marks.dacapo = true
        if (s.hasAttribute('dalsegno')) measure.marks.dalsegno = true
      }
      for (const e of el.children) {
        switch (e.tagName) {
          case 'attributes': {
            divisions = num(e, 'divisions', divisions)
            const time = child(e, 'time')
            if (time && child(time, 'beats')) {
              beats = text(time, 'beats').split('+').reduce((a, b) => a + parseFloat(b), 0) || 4
              beatType = num(time, 'beat-type', 4)
            }
            const tr = child(e, 'transpose')
            if (tr) transpose = num(tr, 'chromatic') + 12 * num(tr, 'octave-change')
            break
          }
          case 'backup': at -= num(e, 'duration'); break
          case 'forward': at += num(e, 'duration'); break
          case 'sound': sound(e); break
          case 'direction': {
            const s = child(e, 'sound')
            if (s) sound(s)
            const metro = e.querySelector('metronome')
            if (metro && !s?.hasAttribute('tempo')) {
              const unit: Record<string, number> = { whole: 4, half: 2, quarter: 1, eighth: 0.5, '16th': 0.25 }
              const bpm = parseFloat(text(metro, 'per-minute'))
              const dots = [...metro.children].filter((c) => c.tagName === 'beat-unit-dot').length
              const q = (unit[text(metro, 'beat-unit')] ?? 1) * (dots ? 1.5 : 1)
              if (bpm > 0) tempoChanges.push({ measure: mi, onset: at / divisions, tempo: bpm * q })
            }
            for (const d of e.querySelectorAll('dynamics > *')) velocity = DYNAMICS[d.tagName] ?? velocity
            if (e.querySelector('segno')) measure.marks.segno = true
            if (e.querySelector('coda')) measure.marks.coda = true
            const words = (e.querySelector('words')?.textContent || '').toLowerCase().trim()
            if (/^d\.? ?c\.?\b|da capo/.test(words)) measure.marks.dacapo = true
            if (/^d\.? ?s\.?\b|dal segno/.test(words)) measure.marks.dalsegno = true
            if (/^fine\b/.test(words)) measure.marks.fine = true
            if (/^to coda/.test(words)) measure.marks.toCoda = true
            break
          }
          case 'barline': {
            const r = child(e, 'repeat')
            if (r?.getAttribute('direction') === 'forward') measure.forward = true
            if (r?.getAttribute('direction') === 'backward') measure.backward = parseInt(r.getAttribute('times') || '2') || 2
            const end = child(e, 'ending')
            if (end && pi === 0) {
              const ns = (end.getAttribute('number') || '1').split(/[ ,]+/).map((x) => parseInt(x)).filter((x) => x > 0)
              if (end.getAttribute('type') === 'start') voltas = ns
              measure.endings = voltas.length ? voltas : ns
              if (end.getAttribute('type') !== 'start') voltas = []
            }
            break
          }
          case 'note': {
            const chord = !!child(e, 'chord')
            const grace = !!child(e, 'grace')
            const d = grace ? 0 : num(e, 'duration')
            if (!chord) onset = at
            const staff = num(e, 'staff', 1)
            const key = `${pi}:${staff}`
            if (!staves.has(key)) staves.set(key, { key, part: pi, staff, partName: names.get(part.getAttribute('id') || '') || '' })
            const ties = [...e.children].filter((c) => c.tagName === 'tie').map((c) => c.getAttribute('type'))
            for (const t of e.querySelectorAll('notations > tied')) ties.push(t.getAttribute('type'))
            const midi = pitchOf(e)
            if (!(e.getAttribute('print-object') === 'no' && midi === null) && !child(e, 'cue'))
              notes.push({
                id: e.getAttribute('id') || '', el: e, part: pi, staff, voice: text(e, 'voice') || '1', measure: mi,
                onset: onset / divisions, dur: d / divisions, midi: midi === null ? null : midi + transpose, grace,
                tieStart: ties.includes('start'), tieStop: ties.includes('stop'),
                fermata: !!e.querySelector('fermata'), staccato: !!e.querySelector('staccato, staccatissimo'), velocity,
                passes: e.getAttribute('time-only')?.split(/[ ,]+/).map(Number) ?? null,
              })
            if (!chord) at += d
            // Hidden rests only fill up a voice; the bar is as long as what is printed.
            if (e.getAttribute('print-object') !== 'no' || midi !== null) ends[mi].set(key, Math.max(ends[mi].get(key) ?? 0, at / divisions))
            break
          }
        }
      }
      if (voltas.length && pi === 0) measure.endings = voltas
      if (pi === 0) {
        measure.beats = beats
        measure.beatType = beatType
        measure.nominal = (beats * 4) / beatType
      }
    })
  })

  // A bar lasts as long as most of its voices say, whatever the time signature: psalms and chant are written
  // freely. No note is ever cut off: a voice that was misread as longer is squeezed into the bar.
  measures.forEach((m, i) => {
    const sung = notes.filter((n) => n.measure === i && n.midi !== null)
    const singing = new Set(sung.map((n) => `${n.part}:${n.staff}`))
    const all = [...(ends[i] ?? [])].filter(([, x]) => x > EPS)
    const lengths = (singing.size ? all.filter(([key]) => singing.has(key)) : all).map(([, x]) => x)
    const votes = (x: number) => lengths.filter((y) => same(x, y)).length
    m.length = lengths.length ? lengths.reduce((a, b) => (votes(b) - votes(a) || Number(same(b, m.nominal)) - Number(same(a, m.nominal)) || b - a) > 0 ? b : a) : m.nominal
    for (const [key, end] of all) {
      if (end <= m.length + EPS) continue
      for (const n of notes) {
        if (n.measure !== i || `${n.part}:${n.staff}` !== key) continue
        n.onset *= m.length / end
        n.dur *= m.length / end
      }
    }
    const agreed = all.every(([, x]) => same(x, m.length))
    const edge = i === 0 || i === measures.length - 1 || m.backward > 0 || m.forward || measures[i - 1]?.backward > 0
    if (!agreed) m.problems.push('The staves don’t line up')
    else if (m.length > m.nominal + EPS && singing.size < 2) m.problems.push('Too many beats')
    else if (m.length < m.nominal - EPS && !edge) m.problems.push('Too few beats')
  })

  // One bar written in two halves, as around a repeat or at the end of a verse, is not a mistake.
  for (let i = 0; i + 1 < measures.length; i++) {
    const [a, b] = [measures[i], measures[i + 1]]
    if (a.length < a.nominal && b.length < b.nominal && same(a.length + b.length, a.nominal)) {
      a.problems = a.problems.filter((p) => p !== 'Too few beats')
      b.problems = b.problems.filter((p) => p !== 'Too few beats')
      i++
    }
  }

  const first = tempoChanges.find((t) => t.measure === 0)
  return {
    doc, measures, notes, staves: [...staves.values()], tempoChanges,
    title: doc.querySelector('work > work-title')?.textContent?.trim() || doc.querySelector('movement-title')?.textContent?.trim() || '',
    tempo: first?.tempo ?? 0,
  }
}

/** Guesses how the voices are laid out: one or two voices on a staff, or an instrument. */
export function guessStaves(score: Score): Staff[] {
  const stats = score.staves.map((s) => {
    const own = score.notes.filter((n) => n.part === s.part && n.staff === s.staff && n.midi !== null && !n.grace)
    const moments = new Map<string, number>()
    const voices = new Map<number, Set<string>>()
    for (const n of own) {
      const k = `${n.measure}|${n.onset.toFixed(3)}`
      moments.set(k, (moments.get(k) ?? 0) + 1)
      if (!voices.has(n.measure)) voices.set(n.measure, new Set())
      voices.get(n.measure)!.add(n.voice)
    }
    const sizes = [...moments.values()]
    const share = (f: (x: number) => boolean) => sizes.filter(f).length / (sizes.length || 1)
    return {
      ...s,
      pairs: share((x) => x === 2),
      thick: share((x) => x > 2),
      split: [...voices.values()].filter((v) => v.size > 1).length / (voices.size || 1),
      siblings: score.staves.filter((o) => o.part === s.part).length,
    }
  })
  const keyboard = /piano|organ|keyb|klav|órg|orgel|accomp|acomp|reduction|pedal/i
  // A short score on two staves is one bracketed pair, just like a piano: tell them apart by the writing.
  const shortScore = stats.length === 2 && stats.every((s) => s.thick < 0.05 && s.pairs > 0.5)
  return stats.map((s) => {
    let mode: StaffMode = 'one'
    if (shortScore) mode = 'two'
    else if (s.siblings > 1 || keyboard.test(s.partName)) mode = 'instrument'
    else if (s.pairs > 0.35 || s.split > 0.35) mode = 'two'
    return { key: s.key, part: s.part, staff: s.staff, mode }
  })
}

const NAMES: Record<number, string[]> = {
  2: ['Women', 'Men'],
  3: ['Soprano', 'Alto', 'Men'],
  4: ['Soprano', 'Alto', 'Tenor', 'Bass'],
  5: ['Soprano 1', 'Soprano 2', 'Alto', 'Tenor', 'Bass'],
  6: ['Soprano 1', 'Soprano 2', 'Alto', 'Tenor', 'Bass 1', 'Bass 2'],
  8: ['Soprano 1', 'Soprano 2', 'Alto 1', 'Alto 2', 'Tenor 1', 'Tenor 2', 'Bass 1', 'Bass 2'],
}

export function tracksOf(score: Score, staves: Staff[]): Track[] {
  const tracks: Track[] = []
  for (const s of staves) {
    if (s.mode === 'two') tracks.push({ id: s.key + ':a', name: '', kind: 'voice' }, { id: s.key + ':b', name: '', kind: 'voice' })
    else if (s.mode === 'one') tracks.push({ id: s.key, name: '', kind: 'voice' })
    else if (!tracks.some((t) => t.id === String(s.part))) tracks.push({ id: String(s.part), name: '', kind: 'instrument' })
  }
  const voices = tracks.filter((t) => t.kind === 'voice')
  const partName = (t: Track) => score.staves.find((s) => t.id === s.key)?.partName || ''
  const real = (n: string) => n.length > 1 && !/^(voice|piano|part|musicxml|staff|instrument)/i.test(n)
  const own = voices.map(partName)
  const useOwn = own.every(real) && new Set(own).size === own.length
  const depth = (t: Track) => {
    const p = score.notes.filter((n) => n.midi !== null && t.id.startsWith(`${n.part}:${n.staff}`)).map((n) => n.midi!)
    return p.reduce((a, b) => a + b, 0) / (p.length || 1)
  }
  // Two choirs, one above the other, or one choir with all its voices divided?
  const twoChoirs = voices.length === 8 && depth(voices[2]) + 5 < depth(voices[4])
  const women = voices.length === 2 && voices.every((t) => depth(t) > 60)
  const names = twoChoirs ? [1, 2].flatMap((c) => NAMES[4].map((n) => `${n} ${c}`)) : women ? ['Soprano', 'Alto'] : NAMES[voices.length]
  voices.forEach((t, i) => {
    t.name = useOwn ? own[i] : (names?.[i] ?? (voices.length === 1 ? 'Voice' : `Voice ${i + 1}`))
  })
  const instruments = tracks.filter((t) => t.kind === 'instrument')
  instruments.forEach((t, i) => {
    const n = score.staves.find((s) => String(s.part) === t.id)?.partName || ''
    t.name = n && !/^(voice|part|musicxml|staff|instrument)/i.test(n) ? n : instruments.length === 1 ? 'Piano' : `Instrument ${i + 1}`
  })
  return tracks
}

/** Which singers sing which note. On a shared staff, a lone note is sung by both, a chord is divided. */
export function assignNotes(score: Score, staves: Staff[]): Map<string, string[]> {
  const out = new Map<string, string[]>()
  const groups = new Map<string, Note[]>()
  for (const n of score.notes) {
    const k = `${n.part}:${n.staff}|${n.measure}`
    if (!groups.has(k)) groups.set(k, [])
    groups.get(k)!.push(n)
  }
  const modes = new Map(staves.map((s) => [s.key, s]))
  for (const [k, group] of groups) {
    const key = k.split('|')[0]
    const mode = modes.get(key)?.mode ?? 'one'
    if (mode !== 'two') {
      const id = mode === 'instrument' ? String(group[0].part) : key
      for (const n of group) out.set(n.id, [id])
      continue
    }
    const [upper, lower] = [key + ':a', key + ':b']
    const mean = (v: string) => {
      const p = group.filter((n) => n.voice === v && n.midi !== null).map((n) => n.midi!)
      return p.length ? p.reduce((a, b) => a + b, 0) / p.length : null
    }
    const voices = [...new Set(group.map((n) => n.voice))].sort((a, b) => Number(a) - Number(b))
    // Voice numbers normally run from the top down; trust them unless the pitches clearly disagree.
    if (voices.length === 2) {
      const [a, b] = voices.map(mean)
      if (a !== null && b !== null && b > a + 2) voices.reverse()
    }
    for (const n of group) {
      const rank = voices.indexOf(n.voice)
      const others = group.filter((o) => o.voice !== n.voice)
      const covered = others.some((o) => o.onset <= n.onset + EPS && o.onset + o.dur > n.onset + EPS)
      if (covered) {
        out.set(n.id, [rank === 0 ? upper : lower])
        continue
      }
      const chord = group.filter((o) => o.voice === n.voice && o.midi !== null && same(o.onset, n.onset) && o.grace === n.grace)
      if (n.midi === null || chord.length < 2) out.set(n.id, [upper, lower])
      else out.set(n.id, [n.midi === Math.max(...chord.map((c) => c.midi!)) ? upper : lower])
    }
  }
  return out
}

/** The order the bars are played in, with repeats, voltas, D.C., D.S., fine and coda. */
export const playingOrder = (measures: Measure[], repeats = true) => playingPasses(measures, repeats).map((x) => x.index)

function playingPasses(measures: Measure[], repeats: boolean): { index: number; pass: number }[] {
  if (!repeats) return measures.map((m) => ({ index: m.index, pass: 1 }))
  const order: { index: number; pass: number }[] = []
  const done = new Map<number, number>() // backward repeat -> times played
  let start = 0
  let pass = 1
  let jumped = false
  let i = 0
  while (i < measures.length && order.length < measures.length * 12) {
    const m = measures[i]
    if (m.forward && start !== i) {
      start = i
      pass = 1
    }
    const wrongVolta = m.endings.length > 0 && !m.endings.includes(jumped ? Math.max(...voltasFrom(measures, i)) : pass)
    if (wrongVolta) {
      i++
      continue
    }
    order.push({ index: i, pass })
    if (jumped && m.marks.fine) break
    if (jumped && m.marks.toCoda) {
      const coda = measures.findIndex((x) => x.index > i && x.marks.coda)
      if (coda > 0) {
        i = coda
        continue
      }
    }
    if (m.backward && !jumped) {
      const times = Math.max(m.backward, m.endings.length ? Math.max(...m.endings) + 1 : 2)
      const played = (done.get(i) ?? 1) + 1
      // With voltas, each ending closes with its own sign: stop when no later volta is left.
      const more = m.endings.length ? pass < Math.max(...voltasFrom(measures, i), ...m.endings) || m.endings.length > 1 && pass < Math.max(...m.endings) : played <= times
      if (more) {
        done.set(i, played)
        pass++
        i = start
        continue
      }
      start = i + 1
      pass = 1
    } else if (m.endings.length && !measures[i + 1]?.endings.length) {
      start = i + 1
      pass = 1
    }
    if (!jumped && (m.marks.dacapo || m.marks.dalsegno)) {
      jumped = true
      const segno = measures.findIndex((x) => x.marks.segno)
      i = m.marks.dalsegno && segno >= 0 ? segno : 0
      continue
    }
    i++
  }
  return order
}

function voltasFrom(measures: Measure[], i: number): number[] {
  const out: number[] = []
  let a = i
  while (a > 0 && measures[a - 1].endings.length) a--
  for (; a < measures.length && measures[a].endings.length; a++) out.push(...measures[a].endings)
  return out.length ? out : [1]
}

/** A women's voice, a men's voice, or the instrument its name says. */
export function soundOf(track: Track, performance: Performance): SoundName {
  if (track.kind === 'instrument') {
    if (/pedal/i.test(track.name)) return 'pedal'
    if (/org(an|el|ão|ano|ue)|órg/i.test(track.name)) return 'organ'
    if (/harpsi|cravo|cembalo|clave/i.test(track.name)) return 'harpsichord'
    if (/flut|flaut/i.test(track.name)) return 'flute'
    if (/viol|cello|string|corda|archi/i.test(track.name)) return 'strings'
    return 'piano'
  }
  if (/ten|bas|men\b|homens|bar[iyí]t/i.test(track.name)) return 'men'
  if (/sop|alt|women|mulher|cant|trebl|mezzo/i.test(track.name)) return 'women'
  const own = performance.notes.filter((n) => n.track === track.id)
  return own.reduce((a, n) => a + n.midi, 0) / (own.length || 1) < 59 ? 'men' : 'women'
}

/** Which single singer takes each voice: as it is called or, without a name that says it, by how high it lies. */
export function soloists(tracks: Track[], performance: Performance): Map<string, Soloist> {
  const out = new Map<string, Soloist>()
  for (const women of [true, false]) {
    const group = tracks
      .filter((t) => t.kind === 'voice' && (soundOf(t, performance) === 'women') === women)
      .map((t) => {
        const own = performance.notes.filter((n) => n.track === t.id)
        return { t, height: own.reduce((a, n) => a + n.midi, 0) / (own.length || 1) }
      })
      .sort((a, b) => b.height - a.height)
    const [high, low]: Soloist[] = women ? ['soprano', 'alto'] : ['tenor', 'bass']
    const middle = women ? 67 : 55
    group.forEach(({ t, height }, i) => {
      if (/sop|trebl|cant|ten/i.test(t.name) && !/contr|sat|mezzo/i.test(t.name)) out.set(t.id, high)
      else if (/alt|mezzo|bas|bar[iyí]t/i.test(t.name)) out.set(t.id, low)
      else out.set(t.id, group.length === 1 ? (height >= middle ? high : low) : i < group.length / 2 ? high : low)
    })
  }
  return out
}

export function perform(score: Score, staves: Staff[], repeats = true): Performance {
  // Words are written once for all who share a staff.
  const moment = (n: Note) => `${n.part}:${n.staff}|${n.measure}|${n.onset.toFixed(3)}`
  const lyrics = new Set(score.notes.filter((n) => n.el.querySelector('lyric')).map(moment))
  const who = assignNotes(score, staves)
  const byMeasure = new Map<number, Note[]>()
  for (const n of score.notes) {
    if (n.midi === null || n.grace) continue
    if (!byMeasure.has(n.measure)) byMeasure.set(n.measure, [])
    byMeasure.get(n.measure)!.push(n)
  }
  const measures: PlayedMeasure[] = []
  const notes: PlayedNote[] = []
  const open = new Map<string, PlayedNote>() // tied notes waiting for their continuation
  let at = 0
  for (const { index, pass } of playingPasses(score.measures, repeats)) {
    const m = score.measures[index]
    measures.push({ index, start: at, length: m.length })
    for (const n of (byMeasure.get(index) ?? []).sort((a, b) => a.onset - b.onset)) {
      const dur = Math.min(n.dur, m.length - n.onset)
      if (dur <= EPS || (n.passes && !n.passes.includes(pass))) continue
      for (const track of who.get(n.id) ?? []) {
        const k = `${track}|${n.midi}`
        const start = at + n.onset
        const held = open.get(k)
        if (n.tieStop && held && same(held.start + held.dur, start)) {
          held.dur += dur
          held.ids.push(n.id)
          if (!n.tieStart) open.delete(k)
          continue
        }
        // Two voices of the same instrument on one pitch is one key press.
        const twin = notes.findLast((p) => p.start < start - EPS || (p.track === track && p.midi === n.midi && same(p.start, start)))
        if (twin && same(twin.start, start) && twin.track === track && twin.midi === n.midi) {
          twin.dur = Math.max(twin.dur, dur)
          twin.ids.push(n.id)
          continue
        }
        const played: PlayedNote = { track, ids: [n.id], midi: n.midi!, start, dur, velocity: n.velocity, staccato: n.staccato, syllable: !lyrics.size || lyrics.has(moment(n)) }
        notes.push(played)
        if (n.tieStart) open.set(k, played)
        else open.delete(k)
      }
    }
    at += m.length
  }
  return { notes, measures, length: at }
}

/** Turns quarters into seconds at the written tempo, holding the fermatas. */
export class Clock {
  private q: number[] = [0]
  private s: number[] = [0]
  private rate: number[] = [] // seconds a quarter, from each breakpoint on

  constructor(score: Score, performance: Performance, tempo: number, holdFermatas: boolean) {
    const points: { q: number; tempo?: number; hold?: number }[] = [{ q: 0, tempo }]
    const base = score.tempo || tempo
    for (const m of performance.measures) {
      for (const t of score.tempoChanges)
        // The first marking is what the tempo control shows; later ones keep their proportion to it.
        if (t.measure === m.index && t.onset < m.length) points.push({ q: m.start + t.onset, tempo: (tempo * t.tempo) / base })
      if (!holdFermatas) continue
      const holds = new Map<string, Note>()
      for (const n of score.notes) {
        if (n.measure !== m.index || !n.fermata || n.dur <= 0) continue
        const k = n.onset.toFixed(3)
        if (!holds.has(k) || holds.get(k)!.dur > n.dur) holds.set(k, n)
      }
      let free = -1
      for (const n of [...holds.values()].sort((a, b) => a.onset - b.onset)) {
        const from = m.start + n.onset
        const to = m.start + Math.min(n.onset + n.dur, m.length)
        if (from < free - EPS || to <= from) continue
        points.push({ q: from, hold: 1.6 }, { q: to, hold: 1 })
        free = to
      }
    }
    points.sort((a, b) => a.q - b.q)
    let t = tempo
    let hold = 1
    this.rate = [60 / tempo]
    for (const p of points) {
      const last = this.q.length - 1
      if (p.q > this.q[last] + EPS) {
        this.s.push(this.s[last] + (p.q - this.q[last]) * this.rate[last])
        this.q.push(p.q)
        this.rate.push(0)
      }
      if (p.tempo) t = p.tempo
      if (p.hold) hold = p.hold
      this.rate[this.q.length - 1] = (60 / t) * hold
    }
  }

  private find(list: number[], x: number) {
    let lo = 0
    let hi = list.length - 1
    while (lo < hi) {
      const mid = (lo + hi + 1) >> 1
      if (list[mid] <= x + 1e-9) lo = mid
      else hi = mid - 1
    }
    return lo
  }
  seconds(q: number) {
    const i = this.find(this.q, q)
    return this.s[i] + (q - this.q[i]) * this.rate[i]
  }
  quarters(s: number) {
    const i = this.find(this.s, s)
    return this.q[i] + (s - this.s[i]) / this.rate[i]
  }
}

/** Beats of a bar in quarters: 6/8 is felt in two, 3/4 in three. */
export function beatLength(m: Measure): number {
  return m.beatType === 8 && m.beats % 3 === 0 && m.beats > 3 ? 1.5 : 4 / m.beatType
}

// ---- Corrections -------------------------------------------------------------------------------

const TYPES: [string, number][] = [['whole', 4], ['half', 2], ['quarter', 1], ['eighth', 0.5], ['16th', 0.25], ['32nd', 0.125]]
const ORDER = [
  'grace', 'cue', 'chord', 'pitch', 'unpitched', 'rest', 'duration', 'tie', 'instrument', 'voice', 'type', 'dot', 'accidental',
  'time-modification', 'stem', 'notehead', 'staff', 'beam', 'notations', 'lyric', 'play',
]

function put(note: Element, tag: string, value?: string): Element {
  const old = child(note, tag)
  const e = old ?? note.ownerDocument.createElement(tag)
  if (value !== undefined) e.textContent = value
  if (!old) {
    const rank = ORDER.indexOf(tag)
    const before = [...note.children].find((c) => ORDER.indexOf(c.tagName) > rank)
    note.insertBefore(e, before ?? null)
  }
  return e
}
const drop = (note: Element, ...tags: string[]) => {
  for (const c of [...note.children]) if (tags.includes(c.tagName)) c.remove()
}

function setPitch(note: Element, step: string, octave: number, alter: number) {
  const p = put(note, 'pitch', '')
  const add = (tag: string, v: string) => {
    const e = note.ownerDocument.createElement(tag)
    e.textContent = v
    p.appendChild(e)
  }
  add('step', step)
  if (alter) add('alter', String(alter))
  add('octave', String(octave))
}

/** The alteration the key signature in force gives to a step. */
function keyAlter(note: Element, step: string): number {
  let fifths = 0
  let m: Element | null = note.closest('measure')
  while (m) {
    const f = m.querySelector('key > fifths')
    if (f) {
      fifths = parseInt(f.textContent || '0')
      break
    }
    m = m.previousElementSibling
  }
  const sharps = ['F', 'C', 'G', 'D', 'A', 'E', 'B']
  if (fifths > 0) return sharps.slice(0, fifths).includes(step) ? 1 : 0
  if (fifths < 0) return sharps.reverse().slice(0, -fifths).includes(step) ? -1 : 0
  return 0
}

export function moveStep(note: Element, by: number) {
  const p = child(note, 'pitch')
  if (!p) return
  const i = STEPS.indexOf(text(p, 'step')) + 7 * num(p, 'octave') + by
  const step = STEPS[((i % 7) + 7) % 7]
  setPitch(note, step, Math.floor(i / 7), keyAlter(note, step))
  drop(note, 'accidental')
}

export function setAlter(note: Element, alter: number) {
  const p = child(note, 'pitch')
  if (!p) return
  const step = text(p, 'step')
  setPitch(note, step, num(p, 'octave'), alter)
  put(note, 'accidental', alter > 0 ? 'sharp' : alter < 0 ? 'flat' : 'natural')
}

/** The note itself plus the other notes of its chord. */
function chordOf(note: Element): Element[] {
  let head = note
  while (child(head, 'chord') && head.previousElementSibling?.tagName === 'note') head = head.previousElementSibling
  const out = [head]
  let next = head.nextElementSibling
  while (next?.tagName === 'note' && child(next, 'chord')) {
    out.push(next)
    next = next.nextElementSibling
  }
  return out
}

function divisionsAt(note: Element): number {
  let m: Element | null = note.closest('measure')
  while (m) {
    const d = m.querySelector('attributes > divisions')
    if (d) return parseFloat(d.textContent || '1')
    m = m.previousElementSibling
  }
  return 1
}

export function setLength(note: Element, quarters: number, dotted: boolean) {
  const type = TYPES.find(([, q]) => q === quarters)
  if (!type || child(note, 'grace')) return
  const chord = chordOf(note)
  const before = num(chord[0], 'duration')
  const after = Math.round(quarters * (dotted ? 1.5 : 1) * divisionsAt(note))
  for (const n of chord) {
    drop(n, 'dot', 'beam', 'time-modification')
    n.querySelectorAll('notations > tuplet').forEach((t) => t.remove())
    child(n, 'rest')?.removeAttribute('measure')
    put(n, 'duration', String(after))
    put(n, 'type', type[0])
    if (dotted) put(n, 'dot')
  }
  // The next voice still has to start at the beginning of the bar.
  let next = chord[chord.length - 1].nextElementSibling
  while (next && next.tagName !== 'backup') next = next.nextElementSibling
  if (next) put(next, 'duration', String(Math.max(0, num(next, 'duration') + after - before)))
}

export function lengthOf(note: Element): { quarters: number; dotted: boolean } {
  const t = TYPES.find(([n]) => n === text(note, 'type'))
  return { quarters: t?.[1] ?? 0, dotted: !!child(note, 'dot') }
}

/** Notes become rests; a note inside a chord is just taken out of it. Rests become notes. */
export function toggleRest(note: Element) {
  if (child(note, 'rest')) {
    drop(note, 'rest')
    const near = [...(note.closest('part')?.querySelectorAll('note') ?? [])].filter(
      (n) => child(n, 'pitch') && text(n, 'staff') === text(note, 'staff') && text(n, 'voice') === text(note, 'voice'),
    )
    const i = near.findIndex((n) => n.compareDocumentPosition(note) & Node.DOCUMENT_POSITION_PRECEDING)
    const model = near[i > 0 ? i - 1 : 0] ?? null
    const p = model && child(model, 'pitch')
    const step = p ? text(p, 'step') : 'B'
    setPitch(note, step, p ? num(p, 'octave') : 4, keyAlter(note, step))
    return
  }
  const chord = chordOf(note)
  if (chord.length > 1) {
    if (chord[0] === note) drop(chord[1], 'chord')
    note.remove()
    return
  }
  drop(note, 'pitch', 'accidental', 'tie', 'beam', 'stem', 'notations', 'lyric')
  put(note, 'rest')
}

export type Naming = 'letters' | 'solfege'
const SOLFEGE = ['Dó', 'Ré', 'Mi', 'Fá', 'Sol', 'Lá', 'Si']

/** The name of a note as it sounds, spelled as it is written: B♭ stays B♭, and is not A♯. */
export function nameOf(note: Element, naming: Naming, transpose = 0, octave = false): string {
  const p = child(note, 'pitch')
  if (!p) return ''
  let i = STEPS.indexOf(text(p, 'step'))
  let alter = num(p, 'alter')
  let high = num(p, 'octave')
  if (transpose) {
    const midi = 12 * (high + 1) + SEMIS[i] + alter + transpose
    const flat = alter < 0 || transpose < 0
    i = SEMIS.findLastIndex((s) => s <= midi % 12)
    alter = (midi % 12) - SEMIS[i]
    high = Math.floor(midi / 12) - 1
    if (alter && flat) [i, alter] = [i + 1, -1]
  }
  const sign = alter > 1 ? '𝄪' : alter > 0 ? '♯' : alter < -1 ? '𝄫' : alter < 0 ? '♭' : ''
  return (naming === 'solfege' ? SOLFEGE : STEPS)[i] + sign + (octave ? high : '')
}

/** The music with only some of its parts, for a small screen. Every note keeps its id. */
export function onlyParts(doc: Document, parts: Set<number>): Document {
  const copy = doc.cloneNode(true) as Document
  const names = [...copy.querySelectorAll('part-list > score-part')]
  const all = [...copy.documentElement.children].filter((e) => e.tagName === 'part')
  const kept = all.filter((_, i) => parts.has(i))
  // The drawing takes the names of its bars from the first part, whichever that is.
  const bars = [...all[0].children].filter((e) => e.tagName === 'measure').map((m) => m.id)
  for (const part of all) {
    if (kept.includes(part)) continue
    names.find((n) => n.getAttribute('id') === part.getAttribute('id'))?.remove()
    part.remove()
  }
  ;[...(kept[0]?.children ?? [])].filter((e) => e.tagName === 'measure').forEach((m, i) => bars[i] && (m.id = bars[i]))
  copy.querySelectorAll('part-list > part-group').forEach((g) => g.remove())
  return copy
}

export function describe(note: Element): string {
  const p = child(note, 'pitch')
  if (!p) return 'Rest'
  const a = num(p, 'alter')
  return text(p, 'step') + (a > 1 ? '𝄪' : a > 0 ? '♯' : a < -1 ? '𝄫' : a < 0 ? '♭' : '') + text(p, 'octave')
}
