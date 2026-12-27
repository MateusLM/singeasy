<script lang="ts">
  import { onMount, tick, untrack } from 'svelte'
  import { fade, fly } from 'svelte/transition'
  import { cubicOut } from 'svelte/easing'
  import Icon from './Icon.svelte'
  import { Locked, again, chosenOf, deletePiece, loadPages, savePiece, shareSong, songLink, stopSharing, untouched, volumeOf, type Balance, type Piece } from './lib/library'
  import { engrave, toMidi } from './lib/engrave'
  import { Player, type Choir } from './lib/player'
  import { Microphone, distance } from './lib/pitch'
  import {
    Clock, assignNotes, beatLength, describe, guessStaves, lengthOf, moveStep, nameOf, onlyParts, parseXml, perform, pitchOf, readScore, setAlter,
    setLength, soloists, soundOf, toXml, toggleRest, tracksOf, type Naming, type Note, type SoundName, type StaffMode,
  } from './lib/score'

  let { saved, close }: { saved: Piece; close: () => void } = $props()

  const COLOURS = ['#d62f6b', '#b86e00', '#0a8a70', '#3657cf', '#8447bd', '#5d7a10', '#b9472c', '#227f9e']
  const PIANO = '#5a647b'
  const LENGTHS: [number, string][] = [[4, 'Whole'], [2, 'Half'], [1, 'Quarter'], [0.5, 'Eighth'], [0.25, 'Sixteenth']]
  const BALANCES: [Balance, string][] = [['all', 'Everyone'], ['louder', 'Mine louder'], ['only', 'Only mine'], ['without', 'Without mine']]
  const SEVERAL: Partial<Record<Balance, string>> = { louder: 'These louder', only: 'Only these', without: 'Without these' }

  let piece = $state(untrack(() => structuredClone(saved)))
  let doc = $state.raw(untrack(() => parseXml(saved.xml)))
  let version = $state(0) // goes up when the notes change
  // The XML document is changed in place, which Svelte can't see: reading the version is what makes these run again.
  const after = <T,>(_: number, value: () => T) => value()
  const score = $derived(after(version, () => readScore(doc)))
  const staves = $derived(piece.staves ?? guessStaves(score))
  const tracks = $derived(tracksOf(score, staves).map((t) => ({ ...t, name: piece.names[t.id] || t.name })))
  const who = $derived(assignNotes(score, staves))
  const performance = $derived(perform(score, staves, piece.repeats))
  const beat = $derived(score.measures.length ? beatLength(score.measures[0]) : 1)
  const tempo = $derived(piece.tempo ?? (score.tempo || 76 * beat))
  const clock = $derived(new Clock(score, performance, tempo, piece.fermatas))
  const problems = $derived(score.measures.filter((m) => m.problems.length))
  const colours = $derived.by(() => {
    let i = 0
    return new Map(tracks.map((t) => [t.id, t.kind === 'voice' ? COLOURS[i++ % COLOURS.length] : PIANO]))
  })
  const ours = $derived(tracks.filter((t) => chosenOf(piece).includes(t.id))) // the chosen voices, one or more
  const mine = $derived(ours[0] ?? null)
  const heard = $derived({ volumes: piece.volumes, adjusted: piece.adjusted, balance: piece.balance, chosen: ours.map((t) => t.id) })

  // The choir one likes is the same for every piece.
  const CHOIRS: [Choir, string][] = [['quartet', 'Four singers, one for each voice'], ['full', 'Full choir']]
  const LIKED = 'singeasy-voices'
  const liked = localStorage.getItem(LIKED)
  let choir = $state<Choir>(CHOIRS.find(([id]) => id === liked)?.[0] ?? 'quartet')

  const sounds = $derived.by(() => {
    const alone = piece.sound === 'choir' && choir === 'quartet' ? soloists(tracks, performance) : null
    const of = (t: (typeof tracks)[number]): SoundName =>
      t.kind === 'voice' && piece.sound !== 'choir' ? piece.sound : (alone?.get(t.id) ?? soundOf(t, performance))
    return new Map<string, SoundName>(tracks.map((t) => [t.id, piece.instruments?.[t.id] ?? of(t)]))
  })
  const INSTRUMENTS: [SoundName, string][] = [
    ['organ', 'Organ'], ['pedal', 'Organ pedals'], ['piano', 'Piano'], ['harpsichord', 'Harpsichord'], ['strings', 'Strings'], ['flute', 'Flute'],
  ]

  const player = new Player()
  let playing = $state(false)
  let starting = $state(false)
  let position = $state(0)
  let error = $state('')
  let sheet = $state(false)
  let view = $state<'score' | 'pages'>('score')
  let pages = $state.raw<string[]>([])
  let loop = $state<{ from: number; to: number } | null>(null) // bar indexes, both included
  // What the strip above the controls is about.
  let strip = $state<'' | 'listen' | 'repeat' | 'sing'>('')
  // ---- Sharing this song with a link ---------------------------------------------------------
  let sharing = $state(false)
  let link = $state('')
  let busy = $state(false)
  let copied = $state(false)
  let refused = $state('')
  const canSend = typeof navigator.share === 'function'
  async function makeLink() {
    busy = true
    refused = ''
    try {
      const id = await shareSong($state.snapshot(piece) as Piece)
      piece.shared = id
      link = songLink(id)
    } catch (e) {
      refused = e instanceof Locked ? 'Only the choir can share songs. Go back to your pieces and enter the choir code under Shared library.' : (e as Error).message
    }
    busy = false
  }
  async function copyLink() {
    try {
      await navigator.clipboard.writeText(link)
      copied = true
      setTimeout(() => (copied = false), 2500)
    } catch {
      refused = 'This browser doesn’t let the page copy. Hold the link to copy it.'
    }
  }
  // Closing the phone's own menu without choosing anybody is no error.
  const sendLink = () => navigator.share({ title: piece.title, text: `${piece.title}, on Singeasy`, url: link }).catch(() => {})
  async function endLink() {
    if (!piece.shared) return
    busy = true
    refused = ''
    try {
      await stopSharing(piece.shared)
      piece.shared = undefined
      link = ''
    } catch (e) {
      refused = (e as Error).message
    }
    busy = false
  }
  function openSharing() {
    link = refused = ''
    copied = looks = sheet = false
    sharing = true
  }

  let looks = $state(false) // the sheet about how the score is shown
  let speed = $state(1)

  // ---- Saving --------------------------------------------------------------------------------
  let first = true
  $effect(() => {
    const copy = $state.snapshot(piece) as Piece
    if (first) return void (first = false)
    const t = setTimeout(() => savePiece(copy).catch(() => (error = 'The last change could not be saved. This device may be full.')), 300)
    return () => clearTimeout(t)
  })

  // ---- Sound ---------------------------------------------------------------------------------
  $effect(() => player.setEcho(!piece.dry))
  $effect(() => player.setChoir(choir))
  function chooseVoices(id: string) {
    const kind = CHOIRS.find(([c]) => c === id)?.[0]
    piece.sound = kind ? 'choir' : (id as Piece['sound'])
    if (!kind) return
    choir = kind
    localStorage.setItem(LIKED, kind)
  }
  $effect(() => player.load(performance, clock, score.measures))
  $effect(() => {
    player.metronome = piece.metronome
    player.countIn = piece.countIn
  })
  $effect(() => {
    const transpose = piece.transpose
    const own = sounds
    player.sound = (t) => own.get(t) ?? 'piano'
    player.transpose = transpose
    untrack(() => player.playing && player.seek(player.position()))
  })
  $effect(() => {
    for (const t of tracks) player.setVolume(t.id, volumeOf(heard, t.id))
  })
  function setVolume(track: string, volume: number) {
    if (!mine || piece.balance === 'all') piece.volumes[track] = volume
    else piece.adjusted = { ...piece.adjusted, [track]: volume }
  }
  /** Another voice or another balance sets the volumes anew. */
  function listenTo(balance: Balance) {
    piece.adjusted = undefined
    piece.balance = balance
  }
  function choose(track: string) {
    const now = ours.map((t) => t.id)
    const next = now.includes(track) ? now.filter((id) => id !== track) : [...now, track]
    piece.adjusted = undefined
    piece.chosen = next
    piece.mine = next[0] ?? null
  }
  $effect(() => {
    player.climb = !!piece.climb
    player.pass = 0
    if (!loop) return void (player.loop = null)
    const { from, to } = loop
    // A bar that is played twice: repeat it where we are.
    const here = untrack(() => performance.measures.findLastIndex((m) => m.index === from && m.start <= position + 1e-3))
    const a = here >= 0 ? here : performance.measures.findIndex((m) => m.index === from)
    const b = performance.measures.findIndex((m, i) => i >= a && m.index === to)
    player.loop = a >= 0 && b >= 0 ? { from: performance.measures[a].start, to: performance.measures[b].start + performance.measures[b].length } : null
    untrack(() => player.playing && player.seek(player.position()))
  })

  async function toggle() {
    error = ''
    if (playing) {
      halt()
      return
    }
    if (strip === 'listen') strip = ''
    player.pass = 0
    starting = true
    try {
      await player.play()
      playing = player.playing
      if (strip === 'sing') fresh()
      // A phone that falls asleep is no use on a music stand.
      awake ??= (await navigator.wakeLock?.request('screen').catch(() => null)) ?? null
    } catch (e) {
      error = (e as Error).message
    }
    starting = false
  }

  let awake: WakeLockSentinel | null = null
  function halt() {
    player.stop()
    playing = false
    void awake?.release()
    awake = null
  }

  const bar = $derived(performance.measures.findLast((m) => m.start <= position + 1e-3) ?? performance.measures[0])
  const playedBar = $derived(Math.max(0, performance.measures.findLastIndex((m) => m.start <= position + 1e-3)))
  function goTo(q: number) {
    player.seek(q)
    position = q
    drawCursor(true)
  }

  /** What each voice sings first from here on. */
  function giveNotes() {
    const from = bar?.start ?? 0
    const voices = tracks.filter((t) => t.kind === 'voice')
    const firsts = (mine && piece.balance === 'only' ? ours : voices.length ? voices : tracks).flatMap((t) => {
      const n = performance.notes.find((x) => x.track === t.id && x.start >= from - 1e-3)
      return n ? [{ midi: n.midi, track: t.id }] : []
    })
    halt()
    player.give(firsts).catch((e: Error) => (error = e.message))
  }

  // ---- Drawing -------------------------------------------------------------------------------
  let scroller: HTMLElement
  let paper = $state<HTMLElement>()!
  let ink = $state<HTMLElement>()!
  let width = $state(0)
  let drawn = $state(0)
  let cursor = $state<{ x: number; top: number; height: number } | null>(null)
  let strokes = $state<{ d: string; width: number; colour: string }[]>([])
  let marks = $state<{ x: number; y: number; w: number; h: number; index: number }[]>([])

  interface Box { x: number; y: number; w: number; h: number; system: number; staff?: number }
  let systems: { top: number; bottom: number }[] = []
  let heads = new Map<string, Box>()
  let bars = new Map<number, Box>()
  let columns = new Map<number, { onset: number; x: number }[]>()

  /** The parts that are drawn; null for all of them. */
  const shown = $derived.by(() => {
    const part = (id: string) => Number(id.split(':')[0])
    const wanted = piece.show === 'mine' && mine ? ours : piece.show === 'choir' ? tracks.filter((t) => t.kind === 'voice') : tracks
    const parts = new Set(wanted.map((t) => part(t.id)))
    return parts.size && parts.size < new Set(tracks.map((t) => part(t.id))).size ? parts : null
  })

  let job = 0
  $effect(() => {
    const [w, transpose, words, parts] = [width, piece.transpose, !piece.hideWords, shown]
    // One line has the whole screen for itself.
    const scale = piece.scale * (parts?.size === 1 ? 1.4 : 1)
    version
    if (!w || view !== 'score') return
    const mineJob = ++job
    const t = setTimeout(async () => {
      try {
        const svgs = await engrave(toXml(parts ? onlyParts(doc, parts) : doc), w, scale, transpose, words)
        if (mineJob !== job) return
        ink.innerHTML = svgs.join('')
        await tick()
        measure()
        untrack(() => drawn++)
      } catch (e) {
        error = (e as Error).message
      }
    }, untrack(() => drawn) ? 60 : 0) // tracking it would make every drawing start the next
    return () => clearTimeout(t)
  })

  function measure() {
    const origin = paper.getBoundingClientRect()
    const box = (e: Element, system: number): Box => {
      const r = e.getBoundingClientRect()
      return { x: r.left - origin.left, y: r.top - origin.top, w: r.width, h: r.height, system }
    }
    systems = []
    heads = new Map()
    bars = new Map()
    columns = new Map()
    ink.querySelectorAll('g.system').forEach((g, s) => {
      let [top, bottom] = [Infinity, -Infinity]
      g.querySelectorAll('g.measure').forEach((m) => {
        // The staff lines, not the words and slurs around them.
        const own = [...m.querySelectorAll(':scope > g.staff')].flatMap((st) => [...st.querySelectorAll(':scope > path')].map((p) => box(p, s)))
        if (!own.length) return
        const y = Math.min(...own.map((b) => b.y))
        const end = Math.max(...own.map((b) => b.y + b.h))
        const x = Math.min(...own.map((b) => b.x))
        bars.set(Number(m.id.slice(1)), { x, y, w: Math.max(...own.map((b) => b.x + b.w)) - x, h: end - y, system: s })
        top = Math.min(top, y)
        bottom = Math.max(bottom, end)
      })
      systems.push({ top, bottom })
      const tops = new Map<Element, number>()
      g.querySelectorAll('g.note, g.rest, g.mRest').forEach((n) => {
        const staff = n.closest('g.staff')
        if (staff && !tops.has(staff)) tops.set(staff, Math.min(...[...staff.querySelectorAll(':scope > path')].map((p) => box(p, s).y)))
        heads.set(n.id, { ...box(n.querySelector('.notehead') ?? n, s), staff: staff ? tops.get(staff) : undefined })
      })
    })
    for (const n of score.notes) {
      const b = heads.get(n.id)
      if (!b || n.grace) continue
      if (!columns.has(n.measure)) columns.set(n.measure, [])
      const list = columns.get(n.measure)!
      // A whole-bar rest is drawn in the middle of its bar, but starts at the beginning.
      const alone = n.midi === null && n.onset === 0 && n.dur >= score.measures[n.measure].length - 1e-3
      if (alone) continue
      const c = list.find((x) => Math.abs(x.onset - n.onset) < 1e-3)
      if (!c) list.push({ onset: n.onset, x: b.x })
      else c.x = Math.min(c.x, b.x)
    }
    for (const l of columns.values()) l.sort((a, b) => a.onset - b.onset)
  }

  // Every chosen voice is marked the way singers do it: with a highlighter, along the line.
  $effect(() => {
    drawn
    const out: typeof strokes = []
    for (const { id } of ours) {
      const colour = colours.get(id)!
      let points: { x: number; y: number }[] = []
      let [system, size] = [-1, 10]
      const flush = () => {
        if (points.length === 1) points.push({ x: points[0].x + 0.1, y: points[0].y })
        if (points.length) out.push({ d: 'M' + points.map((p) => `${p.x.toFixed(1)} ${p.y.toFixed(1)}`).join('L'), width: size * 1.9, colour })
        points = []
      }
      const own = score.notes.filter((n) => !n.grace && who.get(n.id)?.includes(id)).sort((a, b) => a.measure - b.measure || a.onset - b.onset)
      for (const n of own) {
        const b = heads.get(n.id)
        if (!b || n.midi === null || b.system !== system) flush()
        if (!b || n.midi === null) continue
        system = b.system
        size = b.h
        points.push({ x: b.x + b.w / 2, y: b.y + b.h / 2 })
      }
      flush()
    }
    strokes = out
  })
  $effect(() => {
    drawn
    marks = problems.flatMap((m) => {
      const b = bars.get(m.index)
      return b ? [{ ...b, index: m.index }] : []
    })
  })

  // ---- The names of the notes, over the line one sings ------------------------------------------
  const naming = $derived<Naming>(piece.noteNames === 'solfege' ? 'solfege' : 'letters')
  const labels = $derived(
    after(drawn, () => {
      if (!mine || !piece.noteNames || piece.noteNames === 'none') return []
      const staff = (id: string) => id.split(':').slice(0, 2).join(':')
      return ours.flatMap((t, i) => {
        const own = score.notes.filter((n) => n.midi !== null && !n.grace && !n.tieStop && who.get(n.id)?.includes(t.id))
        const taken = new Set<string>()
        const colour = colours.get(t.id)!
        // Two chosen voices on one staff: the lower one has its names below.
        const below = ours.slice(0, i).some((o) => staff(o.id) === staff(t.id))
        return own.flatMap((n) => {
          const b = heads.get(n.id)
          const at = `${n.measure}|${n.onset.toFixed(3)}`
          if (!b || taken.has(at)) return []
          taken.add(at)
          const size = Math.max(12, Math.min(17, b.h * 1.55))
          const y = below ? Math.max((b.staff ?? b.y) + 4 * b.h, b.y + b.h) + size : Math.min((b.staff ?? b.y) - 7, b.y - b.h * 0.7)
          return [{ x: b.x + b.w / 2, y, text: nameOf(n.el, naming, piece.transpose), size, colour }]
        })
      })
    }),
  )

  // ---- Listening to one place ----------------------------------------------------------------
  let chosen = $state<string | null>(null) // one voice of the chord, null for all
  const byId = $derived(new Map(score.notes.map((n) => [n.id, n])))
  const moments = $derived([...new Set(performance.notes.map((n) => Math.round(n.start * 1000) / 1000))].sort((a, b) => a - b))
  const chord = $derived(
    tracks.flatMap((t) => {
      const own = performance.notes.filter((n) => n.track === t.id && n.start <= position + 2e-3 && n.start + n.dur > position + 2e-3)
      if (!own.length) return []
      const names = [...new Set(own.sort((a, b) => a.midi - b.midi).map((n) => nameOf(byId.get(n.ids[0])!.el, naming, piece.transpose, naming === 'letters')))]
      return [{ track: t, notes: own, name: names.join(' ') }]
    }),
  )
  const rings = $derived(
    after(drawn, () =>
      strip !== 'listen' ? [] : chord.filter((c) => !chosen || c.track.id === chosen).flatMap((c) =>
        c.notes.flatMap((n) => {
          // Of tied notes, the one that is held here.
          const b = heads.get(n.ids.findLast((id) => { const x = byId.get(id)!; return x.measure < (bar?.index ?? 0) || x.onset <= position - (bar?.start ?? 0) + 2e-3 }) ?? n.ids[0])
          return b ? [{ x: b.x + b.w / 2, y: b.y + b.h / 2, r: b.h * 0.95, colour: colours.get(c.track.id) }] : []
        }),
      ),
    ),
  )
  function hear(only: string | null = null) {
    chosen = only
    strip = 'listen'
    const notes = chord.filter((c) => !only || c.track.id === only).flatMap((c) => c.notes.map((n) => ({ midi: n.midi, track: n.track })))
    if (notes.length) player.hear(notes).catch((e: Error) => (error = e.message))
  }
  function stepTo(by: 1 | -1) {
    const q = by > 0 ? moments.find((m) => m > position + 2e-3) : moments.findLast((m) => m < position - 2e-3)
    if (q === undefined) return
    goTo(q)
    // Keeps to the voice one is following, while it has something to sing.
    hear(chosen && performance.notes.some((n) => n.track === chosen && n.start <= q + 2e-3 && n.start + n.dur > q + 2e-3) ? chosen : null)
  }

  // ---- Repeating some bars -------------------------------------------------------------------
  const bands = $derived(
    after(drawn, () => {
      if (!loop) return []
      const out: { x: number; right: number; top: number; bottom: number; system: number }[] = []
      for (let i = loop.from; i <= loop.to; i++) {
        const b = bars.get(i)
        if (!b) continue
        const last = out[out.length - 1]
        if (last?.system === b.system) last.right = b.x + b.w
        else out.push({ x: b.x, right: b.x + b.w, top: systems[b.system].top - 14, bottom: systems[b.system].bottom + 14, system: b.system })
      }
      return out
    }),
  )
  function repeat() {
    if (strip === 'repeat') {
      strip = ''
      return
    }
    strip = 'repeat'
    if (loop) return
    // Begin with the rest of the line one is on, two to four bars: that is what one usually wants again.
    const at = bar?.index ?? 0
    const line = bars.get(at)?.system
    let to = at
    while (to + 1 < score.measures.length && to - at < 3 && (to === at || line === undefined || bars.get(to + 1)?.system === line)) to++
    loop = { from: at, to }
  }
  function stretch(index: number, end?: 'from' | 'to') {
    if (!loop) return
    const { from, to } = loop
    end ??= index < from || index - from < to - index ? 'from' : 'to'
    if (end === 'from') loop = { from: Math.min(index, to), to }
    else loop = { from, to: Math.max(index, from) }
    if (!playing) goTo(performance.measures.find((m) => m.index === loop!.from)?.start ?? 0)
  }
  function dragging(end: 'from' | 'to') {
    return {
      onpointerdown: (e: PointerEvent) => (e.currentTarget as Element).setPointerCapture(e.pointerId),
      onpointermove: (e: PointerEvent) => {
        if (!(e.currentTarget as Element).hasPointerCapture(e.pointerId)) return
        const view = scroller.getBoundingClientRect()
        if (e.clientY > view.bottom - 50) scroller.scrollBy(0, 12)
        if (e.clientY < view.top + 50) scroller.scrollBy(0, -12)
        const index = barAt(e.clientX, e.clientY)
        if (index !== null && loop && loop[end] !== index) stretch(index, end)
      },
      onkeydown: (e: KeyboardEvent) => {
        const by = e.key === 'ArrowRight' || e.key === 'ArrowUp' ? 1 : e.key === 'ArrowLeft' || e.key === 'ArrowDown' ? -1 : 0
        if (!by || !loop) return
        e.preventDefault()
        e.stopPropagation()
        stretch(clamp(loop[end] + by, 0, score.measures.length - 1), end)
      },
    }
  }

  // ---- Singing along -------------------------------------------------------------------------
  const microphone = new Microphone()
  let singing = $state(false)
  let voice = $state<{ off: number | null; note: string }>({ off: null, note: '' })
  let trail = $state.raw<{ x: number; y: number; good: boolean }[]>([])
  let tally = $state.raw(new Map<number, { good: number; all: number }>())
  const tuned = $derived([...tally.values()].reduce((a, t) => ({ good: a.good + t.good, all: a.all + t.all }), { good: 0, all: 0 }))
  /** The bars that went worst, close together, to do again. */
  const weak = $derived.by(() => {
    const poor = [...tally].filter(([, t]) => t.all >= 6 && t.good / t.all < 0.6).sort((a, b) => a[1].good / a[1].all - b[1].good / b[1].all)
    if (!poor.length) return null
    let [from, to] = [poor[0][0], poor[0][0]]
    const set = new Set(poor.map(([i]) => i))
    while (set.has(from - 1) && to - from < 3) from--
    while (set.has(to + 1) && to - from < 3) to++
    return { from, to }
  })
  const fresh = () => {
    trail = []
    tally = new Map()
  }
  async function sing() {
    if (strip === 'sing') {
      stopSinging()
      strip = ''
      return
    }
    strip = 'sing'
    if (!mine) return
    try {
      await microphone.start()
      singing = true
      fresh()
    } catch (e) {
      error = (e as Error).message
      strip = ''
    }
  }
  function stopSinging() {
    microphone.stop()
    singing = false
    voice = { off: null, note: '' }
    trail = []
  }
  $effect(() => {
    if (strip !== 'sing') untrack(() => singing && stopSinging())
  })
  let lastHeard = 0
  function listenToMe(now: number) {
    if (!singing || !mine || now - lastHeard < 45) return
    lastHeard = now
    const heard = microphone.hear()
    // What one hears of oneself is a moment old: compare it with the note of that moment.
    // With several voices chosen, it is the one that is nearest to what is sung.
    const target = (q: number) => {
      const now = performance.notes.filter((n) => ours.some((t) => t.id === n.track) && n.start <= q && n.start + n.dur > q)
      const off = (n: (typeof now)[number]) => (heard ? Math.abs(distance(heard.midi, n.midi + piece.transpose)) : 0)
      return now.length ? now.reduce((a, n) => (off(n) < off(a) ? n : a)) : undefined
    }
    const note = playing ? target(position - 0.12) : target(position + 2e-3)
    const name = note ? nameOf(byId.get(note.ids[0])!.el, naming, piece.transpose, naming === 'letters') : ''
    if (!heard || !note) return void (voice = { off: null, note: name })
    const off = distance(heard.midi, note.midi + piece.transpose)
    voice = { off, note: name }
    if (!playing || !cursor) return
    const good = Math.abs(off) < 0.4
    const m = performance.measures.findLast((x) => x.start <= position - 0.12 + 1e-3)
    if (m) {
      const t = tally.get(m.index) ?? { good: 0, all: 0 }
      tally = new Map(tally).set(m.index, { good: t.good + (good ? 1 : 0), all: t.all + 1 })
    }
    const b = heads.get(note.ids.findLast((id) => heads.has(id)) ?? '')
    if (b && b.system === lastSystem) trail = [...trail.slice(-1400), { x: cursor.x, y: b.y + b.h / 2 - clamp(off, -2.2, 2.2) * b.h * 0.55, good }]
  }

  let lastSystem = -1
  function drawCursor(follow: boolean) {
    const m = performance.measures.findLast((x) => x.start <= position + 1e-3)
    const b = m && bars.get(m.index)
    if (!m || !b) return void (cursor = null)
    const at = position - m.start
    const list = columns.get(m.index) ?? []
    const i = list.findLastIndex((c) => c.onset <= at + 1e-3)
    const from = i >= 0 ? list[i] : { onset: 0, x: list[0] ? Math.max(b.x, list[0].x - 14) : b.x + 6 }
    const to = list[i + 1] ?? { onset: m.length, x: b.x + b.w }
    const part = to.onset > from.onset ? Math.min(1, (at - from.onset) / (to.onset - from.onset)) : 0
    const s = systems[b.system]
    cursor = { x: from.x + (to.x - from.x) * part, top: s.top - 12, height: s.bottom - s.top + 24 }
    if (follow && b.system !== lastSystem) {
      const { clientHeight, scrollTop } = scroller
      const [top, bottom] = [s.top + paper.offsetTop, s.bottom + paper.offsetTop]
      if (top < scrollTop + 10 || bottom > scrollTop + clientHeight - 10) {
        scroller.scrollTo({ top: top - Math.min(50, clientHeight * 0.1), behavior: calm() ? 'auto' : 'smooth' })
      }
    }
    lastSystem = b.system
  }
  $effect(() => {
    drawn
    untrack(() => drawCursor(false))
  })

  function placeOf(clientX: number, clientY: number) {
    const p = paper.getBoundingClientRect()
    return [clientX - p.left, clientY - p.top]
  }
  function barAt(clientX: number, clientY: number): number | null {
    const [x, y] = placeOf(clientX, clientY)
    const s = systems.findIndex((q, i) => y < (systems[i + 1] ? (q.bottom + systems[i + 1].top) / 2 : Infinity))
    const line = [...bars].filter(([, b]) => b.system === s)
    if (!line.length) return null
    return (line.find(([, b]) => x <= b.x + b.w) ?? line[line.length - 1])[0]
  }

  function tap(e: MouseEvent) {
    const id = (e.target as Element).closest('g.note, g.rest, g.mRest')?.id
    const [x, y] = placeOf(e.clientX, e.clientY)
    if (fixing) {
      select(id && heads.has(id) ? id : near(x, y))
      return
    }
    const index = barAt(e.clientX, e.clientY)
    if (index === null) return
    if (strip === 'repeat') return stretch(index)
    // A finger on a notehead means that note; anywhere else it means everything that sounds there.
    const touched = byId.get(near(x, y, 13) ?? '')
    const again = performance.measures.filter((m) => m.index === (touched?.measure ?? index))
    const m = again.find((k) => k.start === bar?.start) ?? again[0]
    if (!m) return
    const c = (columns.get(index) ?? []).findLast((k) => k.x <= x + 8)
    goTo(m.start + (touched?.onset ?? c?.onset ?? 0))
    if (playing || strip === 'sing') return
    const own = touched && touched.midi !== null ? (who.get(touched.id) ?? []) : []
    hear(own.length === 1 ? own[0] : null)
  }

  // ---- Corrections ---------------------------------------------------------------------------
  let fixing = $state(false)
  let selected = $state<string | null>(null)
  let undo = $state.raw<string[]>([])
  const note = $derived<Note | null>(score.notes.find((n) => n.id === selected) ?? null)
  const length = $derived(note ? lengthOf(note.el) : null)
  const selection = $derived(after(drawn, () => (selected ? heads.get(selected) : null)))

  function near(x: number, y: number, far = 28): string | null {
    let best: string | null = null
    for (const [id, b] of heads) {
      const d = Math.hypot(b.x + b.w / 2 - x, b.y + b.h / 2 - y)
      if (d < far) [best, far] = [id, d]
    }
    return best
  }
  function select(id: string | null) {
    selected = id
    const midi = note?.midi
    if (midi != null) player.taste(midi).catch(() => {})
  }
  function change(f: (el: Element) => void) {
    if (!note) return
    const el = note.el
    undo = [...undo.slice(-49), toXml(doc)]
    f(el)
    changed()
    const midi = el.isConnected ? pitchOf(el) : null
    if (midi !== null) player.taste(midi).catch(() => {})
  }
  function changed() {
    version++
    piece.xml = toXml(doc)
  }
  function takeBack() {
    const xml = undo[undo.length - 1]
    if (!xml) return
    undo = undo.slice(0, -1)
    doc = parseXml(xml)
    changed()
  }
  // ---- The newest reading from the PC ------------------------------------------------------------
  let update = $state<'' | 'sure' | 'busy' | 'new' | 'same'>('')
  async function downloadAgain() {
    if (!untouched(piece.xml) && update !== 'sure') return void (update = 'sure')
    update = 'busy'
    error = ''
    try {
      const newest = await again($state.snapshot(piece) as Piece)
      if (newest.xml === piece.xml) return void (update = 'same')
      halt()
      undo = [...undo.slice(-49), toXml(doc)]
      doc = parseXml(newest.xml!)
      Object.assign(piece, newest)
      version++
      update = 'new'
    } catch (e) {
      error = (e as Error).message
      update = ''
    }
  }
  const UPDATE = { '': 'Download again', sure: 'Tap again to replace your corrections', busy: 'Downloading', new: 'Downloaded', same: 'This is the newest version' }
  let checking = -1
  function nextProblem() {
    checking = (checking + 1) % problems.length
    const m = problems[checking]
    const p = performance.measures.find((x) => x.index === m.index)
    if (p) goTo(p.start)
  }
  const accidental = (n: Note) => Math.round(parseFloat(n.el.querySelector('pitch > alter')?.textContent || '0'))

  function keys(e: KeyboardEvent) {
    if ((e.target as Element).closest('input, select, button') && e.key !== 'Escape') return
    if (e.key === 'Escape' && (sheet || looks || strip)) {
      if (sheet || looks) sheet = looks = false
      else strip = ''
    } else if (!fixing && (e.key === 'ArrowRight' || e.key === 'ArrowLeft') && !playing) stepTo(e.key === 'ArrowRight' ? 1 : -1)
    else if (e.key === ' ') toggle()
    else if (fixing && note && e.key === 'ArrowUp') change((el) => moveStep(el, 1))
    else if (fixing && note && e.key === 'ArrowDown') change((el) => moveStep(el, -1))
    else if (fixing && (e.ctrlKey || e.metaKey) && e.key === 'z') takeBack()
    else return
    e.preventDefault()
  }

  // ---- The rest ------------------------------------------------------------------------------
  function save(blob: Blob, extension: string) {
    const a = document.createElement('a')
    a.href = URL.createObjectURL(blob)
    a.download = piece.title.replace(/[^\p{L}\p{N} ]/gu, '').trim().slice(0, 80) + extension
    a.click()
    setTimeout(() => URL.revokeObjectURL(a.href), 10000)
  }
  let sure = $state(false)
  async function remove() {
    if (!sure) return void (sure = true)
    await deletePiece(piece.id)
    close()
  }
  function setMode(key: string, mode: StaffMode) {
    piece.staves = staves.map((s) => (s.key === key ? { ...s, mode } : s))
    piece.names = {}
  }
  const calm = () => matchMedia('(prefers-reduced-motion: reduce)').matches
  const clamp = (n: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, n))
  const bpm = $derived(Math.round(tempo / beat))
  const setBpm = (v: number) => (piece.tempo = clamp(v, 20, 260) * beat)

  onMount(() => {
    player.onstop = () => {
      halt()
      position = 0
      drawCursor(true)
    }
    // The buttons of headphones and the lock screen.
    const media = navigator.mediaSession
    if (media) {
      media.metadata = new MediaMetadata({ title: piece.title, artist: 'Singeasy' })
      media.setActionHandler('play', () => void (playing || toggle()))
      media.setActionHandler('pause', () => void (playing && toggle()))
    }
    void loadPages(piece.id).then((b) => (pages = b.map((x) => URL.createObjectURL(x))))
    let frame = 0
    const loopFrame = (now: number) => {
      if (player.playing) {
        position = player.position()
        speed = player.speed
        drawCursor(true)
      }
      listenToMe(now)
      frame = requestAnimationFrame(loopFrame)
    }
    frame = requestAnimationFrame(loopFrame)
    return () => {
      cancelAnimationFrame(frame)
      microphone.stop()
      void awake?.release()
      media?.setActionHandler('play', null)
      media?.setActionHandler('pause', null)
      player.close()
      pages.forEach((u) => URL.revokeObjectURL(u))
    }
  })
</script>

<svelte:window onkeydown={keys} />

<div class="room" style:--mine={mine ? colours.get(mine.id) : 'var(--violet)'}>
  <header>
    <button class="back" onclick={close} aria-label="Back to your pieces">
      <Icon name="back" size={26} />
    </button>
    <h1>{piece.title}</h1>
    {#if fixing || view === 'pages'}
      <button aria-pressed="true" onclick={() => { fixing = false; selected = null; view = 'score' }}><Icon name="check" />Done</button>
    {:else}
      <button class="only" aria-label="Share this song" aria-expanded={sharing} onclick={openSharing}><Icon name="share" /></button>
      <button aria-expanded={looks} onclick={() => { looks = !looks; sheet = false }}><Icon name="eye" />View</button>
    {/if}
  </header>

  {#if error}<p class="error" role="alert">{error} <button class="link" onclick={() => (error = '')}>Close</button></p>{/if}

  <div class="scroller" bind:this={scroller}>
    {#if view === 'pages'}
      <div class="originals">{#each pages as url, i}<img src={url} alt="Original page {i + 1}" />{/each}</div>
    {:else}
      {#if piece.emptyPages.length}
        <p class="notice">No music was found on page {piece.emptyPages.join(', ')}. <button class="link" onclick={() => (piece.emptyPages = [])}>OK</button></p>
      {/if}
      {#if !drawn}<p class="notice" role="status">Drawing the score</p>{/if}
      <!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions -->
      <div class="paper" bind:this={paper} bind:clientWidth={width} onclick={tap}>
        <svg class="under" aria-hidden="true">
          {#each bands as b}<rect class="band" x={b.x} y={b.top} width={b.right - b.x} height={b.bottom - b.top} rx="8" />{/each}
          {#each strokes as s}<path d={s.d} stroke-width={s.width} style:--mine={s.colour} />{/each}
          {#if fixing}{#each marks as m}<rect class="doubt" x={m.x} y={m.y - 8} width={m.w} height={m.h + 16} />{/each}{/if}
          {#if selection}<rect class="selected" x={selection.x - 6} y={selection.y - 6} width={selection.w + 12} height={selection.h + 12} />{/if}
        </svg>
        <div class="ink" bind:this={ink}></div>
        <svg class="over" aria-hidden="true">
          {#each labels as l}<text x={l.x} y={l.y} font-size={l.size} style:--mine={l.colour}>{l.text}</text>{/each}
          {#each trail as t}<circle class={{ dot: true, good: t.good }} cx={t.x} cy={t.y} r="2.6" />{/each}
          {#each rings as c}<circle class="ring" cx={c.x} cy={c.y} r={c.r} stroke={c.colour} />{/each}
        </svg>
        {#if strip === 'repeat' && loop && bands.length}
          <button class="end" aria-label="First bar repeated, {loop.from + 1}" style:left="{bands[0].x}px" style:top="{bands[0].top}px" style:height="{bands[0].bottom - bands[0].top}px" onclick={(e) => e.stopPropagation()} {...dragging('from')}><span></span></button>
          <button class="end" aria-label="Last bar repeated, {loop.to + 1}" style:left="{bands.at(-1)!.right}px" style:top="{bands.at(-1)!.top}px" style:height="{bands.at(-1)!.bottom - bands.at(-1)!.top}px" onclick={(e) => e.stopPropagation()} {...dragging('to')}><span></span></button>
        {/if}
        {#if cursor && !fixing}<div class="cursor" style:transform="translate({cursor.x}px, {cursor.top}px)" style:height="{cursor.height}px"></div>{/if}
      </div>
    {/if}
  </div>

  <footer>
    {#if fixing}
      <div class="fix">
        {#if note && length}
          <div class="row">
            <strong class="name">{describe(note.el)}</strong>
            {#if note.midi !== null}
              <button onclick={() => change((el) => moveStep(el, 1))}>Up</button>
              <button onclick={() => change((el) => moveStep(el, -1))}>Down</button>
              {#each [[-1, '♭', 'Flat'], [0, '♮', 'Natural'], [1, '♯', 'Sharp']] as const as [alter, sign, label]}
                <button class="sign" aria-label={label} aria-pressed={accidental(note) === alter} onclick={() => change((el) => setAlter(el, alter))}>{sign}</button>
              {/each}
            {/if}
          </div>
          <div class="row">
            <select aria-label="Length" value={length.quarters} onchange={(e) => { const q = Number(e.currentTarget.value); change((el) => setLength(el, q, false)) }}>
              {#if !LENGTHS.some(([q]) => q === length.quarters)}<option value={length.quarters}>Other</option>{/if}
              {#each LENGTHS as [q, name]}<option value={q}>{name}</option>{/each}
            </select>
            <button aria-pressed={length.dotted} onclick={() => { const { quarters, dotted } = length; change((el) => setLength(el, quarters, !dotted)) }}>Dotted</button>
            <button onclick={() => change(toggleRest)}>{note.midi === null ? 'Make it a note' : 'Remove'}</button>
          </div>
        {:else}
          <p>Tap a note or a rest to correct it.</p>
        {/if}
        <div class="row">
          <button disabled={!undo.length} onclick={takeBack}>Undo</button>
          {#if problems.length}
            <button onclick={nextProblem}>Next doubtful bar ({problems.length})</button>
          {:else}<span class="quiet">Every bar adds up.</span>{/if}
        </div>
      </div>
    {:else}
      {#if strip === 'listen'}
        <div class="strip" role="group" aria-label="What sounds here">
          <button class="step" aria-label="The chord before" onclick={() => stepTo(-1)}><Icon name="back" /></button>
          <button class="chord" aria-pressed={!chosen} onclick={() => hear()}>Chord</button>
          <div class="heard">
            {#each chord as c (c.track.id)}
              <button style:--voice={colours.get(c.track.id)} aria-pressed={chosen === c.track.id} aria-label="{c.track.name}, {c.name}" onclick={() => hear(c.track.id)}>
                <small>{chord.length > 3 && c.track.kind === 'voice' ? c.track.name.replace(/^(\w)\w*/, '$1') : c.track.name}</small>{c.name}
              </button>
            {:else}<p>Nobody sings here.</p>{/each}
          </div>
          <button class="step" aria-label="The next chord" onclick={() => stepTo(1)}><Icon name="next" /></button>
        </div>
      {:else if strip === 'repeat' && loop}
        <div class="strip" role="group" aria-label="Repeat">
          <span class="what">{loop.from === loop.to ? `Bar ${loop.from + 1}` : `Bars ${loop.from + 1} to ${loop.to + 1}`}<small>{playing && piece.climb ? `${Math.round(speed * 100)}% of the tempo` : 'Drag the ends, or tap a bar'}</small></span>
          <button class="toggle" aria-pressed={!!piece.climb} onclick={() => (piece.climb = !piece.climb)}>{#if piece.climb}<Icon name="check" size={18} />{/if}Start slow</button>
          <button class="off" onclick={() => { loop = null; strip = '' }}>Stop</button>
        </div>
      {:else if strip === 'sing'}
        <div class="strip" role="group" aria-label="Sing along">
          {#if !mine}
            <p>Choose your voice below, then press Sing.</p>
          {:else if !playing && tuned.all > 20}
            <span class="what">{Math.round((100 * tuned.good) / tuned.all)}% in tune<small>{weak ? 'Some bars need another go' : 'Well sung'}</small></span>
            {#if weak}<button class="toggle" aria-pressed="true" onclick={() => { const w = weak!; stopSinging(); loop = { ...w }; strip = 'repeat'; goTo(performance.measures.find((m) => m.index === w.from)?.start ?? 0) }}>Repeat {weak.from === weak.to ? `bar ${weak.from + 1}` : `bars ${weak.from + 1} to ${weak.to + 1}`}</button>{/if}
          {:else}
            <span class="what">{voice.note || 'Rest'}<small>{!playing ? 'Press play' : voice.note ? 'Sing' : 'Breathe'}</small></span>
            <span class="meter" role="img" aria-label={voice.off === null ? 'Not singing' : voice.off > 0.4 ? 'Too high' : voice.off < -0.4 ? 'Too low' : 'In tune'}>
              {#if voice.off !== null}<i class={{ good: Math.abs(voice.off) < 0.4 }} style:left="{50 + clamp(voice.off, -2, 2) * 23}%"></i>{:else}<small>{tuned.all ? '' : 'Use headphones, or it hears the app'}</small>{/if}
            </span>
            {#if tuned.all}<span class="what right">{Math.round((100 * tuned.good) / tuned.all)}%<small>in tune</small></span>{/if}
          {/if}
        </div>
      {/if}
      <div class="voices" role="group" aria-label="My voice, or several">
        {#each tracks as t (t.id)}
          <button style:--voice={colours.get(t.id)} aria-pressed={ours.includes(t)} onclick={() => choose(t.id)}>{t.name}</button>
        {/each}
      </div>
      {#if mine}
        <div class="balance" role="group" aria-label="What to hear">
          {#each BALANCES as [id, label]}<button aria-pressed={piece.balance === id} onclick={() => listenTo(id)}>{(ours.length > 1 && SEVERAL[id]) || label}</button>{/each}
        </div>
      {/if}
      <div class="along">
        <button class="start" onclick={() => goTo(loop && player.loop ? player.loop.from : 0)} aria-label="Back to the start"><Icon name="start" size={20} /></button>
        <input type="range" aria-label="Place in the piece" min="0" max={Math.max(0, performance.measures.length - 1)} value={playedBar}
          aria-valuetext="Bar {(bar?.index ?? 0) + 1}" oninput={(e) => goTo(performance.measures[Number(e.currentTarget.value)].start)} />
        <span class="where"><span>Bar {(bar?.index ?? 0) + 1}</span> <span class="of">of {score.measures.length}</span></span>
      </div>
      <div class="transport">
        <button class="play" onclick={toggle} disabled={starting} aria-label={playing ? 'Pause' : 'Play'}>
          <svg viewBox="0 0 24 24" width="30" height="30" aria-hidden="true" fill="currentColor">
            {#if playing}<path d="M6 4h4v16H6zM14 4h4v16h-4z" />{:else}<path d="M7 3.5v17L21 12z" />{/if}
          </svg>
        </button>
        <button class="tool" onclick={giveNotes}><Icon name="fork" />Notes</button>
        <button class="tool" aria-pressed={!!loop} onclick={repeat}><Icon name="loop" />Repeat</button>
        <button class="tool" aria-pressed={strip === 'sing'} onclick={sing}><Icon name="mic" />Sing</button>
        <button class="tool" aria-expanded={sheet} onclick={() => { sheet = !sheet; looks = false }}><Icon name="sliders" />More</button>
      </div>
    {/if}
  </footer>

  {#if looks && !fixing}
    <button class="shade" aria-label="Close" tabindex="-1" onclick={() => (looks = false)} transition:fade={{ duration: calm() ? 0 : 160 }}></button>
    <aside aria-label="View" in:fly={{ y: calm() ? 0 : 280, duration: calm() ? 0 : 260, easing: cubicOut }} out:fade={{ duration: calm() ? 0 : 120 }}>
      <div class="line">
        <h2>View</h2>
        <button onclick={() => (looks = false)}>Close</button>
      </div>
      <span class="caption" id="show">Show</span>
      <div class="choice" role="group" aria-labelledby="show">
        {#each [['all', 'Everything'], ['choir', 'The choir'], ['mine', ours.length > 1 ? 'Only my lines' : 'Only my line']] as const as [id, label]}
          {#if id !== 'choir' || tracks.some((t) => t.kind === 'instrument')}
            <button aria-pressed={(piece.show ?? 'all') === id} disabled={id === 'mine' && !mine} onclick={() => (piece.show = id)}>{label}</button>
          {/if}
        {/each}
      </div>
      <span class="caption" id="names">Names of the notes</span>
      <div class="choice" role="group" aria-labelledby="names">
        {#each [['none', 'None'], ['letters', 'C D E'], ['solfege', 'Dó Ré Mi']] as const as [id, label]}
          <button aria-pressed={(piece.noteNames ?? 'none') === id} onclick={() => (piece.noteNames = id)}>{label}</button>
        {/each}
      </div>
      {#if !mine}<p class="quiet">Choose your voice first: the names go over your line.</p>{/if}
      <label class="check"><input type="checkbox" checked={!piece.hideWords} onchange={(e) => (piece.hideWords = !e.currentTarget.checked)} /> Show the words</label>
      <div class="line">
        <span>Size of the score</span>
        <span class="pair">
          <button aria-label="Smaller" onclick={() => (piece.scale = clamp(piece.scale - 5, 20, 80))}>−</button>
          <button aria-label="Bigger" onclick={() => (piece.scale = clamp(piece.scale + 5, 20, 80))}>+</button>
        </span>
      </div>
      <div class="files">
        {#if pages.length}<button onclick={() => { view = 'pages'; looks = false }}><Icon name="page" />Original pages</button>{/if}
        <button onclick={() => { halt(); strip = ''; fixing = true; selected = null; piece.show = 'all'; looks = false }}><Icon name="pencil" />Fix wrong notes</button>
      </div>
    </aside>
  {/if}
  {#if sharing}
    <button class="shade" aria-label="Close" tabindex="-1" onclick={() => (sharing = false)} transition:fade={{ duration: calm() ? 0 : 160 }}></button>
    <aside aria-label="Share" in:fly={{ y: calm() ? 0 : 280, duration: calm() ? 0 : 260, easing: cubicOut }} out:fade={{ duration: calm() ? 0 : 120 }}>
      <div class="line">
        <h2>Share this song</h2>
        <button onclick={() => (sharing = false)}>Close</button>
      </div>
      {#if refused}<p class="error" role="alert">{refused}</p>{/if}
      {#if link}
        <p>Anyone who opens this link can hear the song and see its notes:</p>
        <input class="link-text" type="text" readonly aria-label="Link to this song" value={link} onfocus={(e) => e.currentTarget.select()} />
        <div class="files">
          {#if canSend}<button class="main" onclick={sendLink}><Icon name="share" />Send</button>{/if}
          <button class={{ main: !canSend }} onclick={copyLink}><Icon name={copied ? 'check' : 'file'} />{copied ? 'Copied' : 'Copy the link'}</button>
          <button class="danger" onclick={endLink} disabled={busy}>Stop sharing</button>
        </div>
      {:else}
        <p>Makes a link for this song alone. Whoever has it can listen without the choir’s code. They won’t get the PDF or anything else in the library.</p>
        <div class="files"><button class="main" onclick={makeLink} disabled={busy}>{busy ? 'Making the link' : 'Make the link'}</button></div>
      {/if}
    </aside>
  {/if}
  {#if sheet && !fixing}
    <button class="shade" aria-label="Close" tabindex="-1" onclick={() => (sheet = false)} transition:fade={{ duration: calm() ? 0 : 160 }}></button>
    <aside aria-label="More" in:fly={{ y: calm() ? 0 : 280, duration: calm() ? 0 : 260, easing: cubicOut }} out:fade={{ duration: calm() ? 0 : 120 }}>
      <div class="line">
        <h2>More</h2>
        <button onclick={() => (sheet = false)}>Close</button>
      </div>

      <label for="tempo">Tempo <output>{bpm} beats a minute</output></label>
      <div class="step">
        <button aria-label="Slower" onclick={() => setBpm(bpm - 2)}>−</button>
        <input id="tempo" type="range" min="30" max="200" value={bpm} oninput={(e) => setBpm(Number(e.currentTarget.value))} />
        <button aria-label="Faster" onclick={() => setBpm(bpm + 2)}>+</button>
      </div>

      <label class="check"><input type="checkbox" bind:checked={piece.metronome} /> Metronome</label>
      <label class="check"><input type="checkbox" bind:checked={piece.countIn} /> Count one bar before starting</label>
      <label class="check"><input type="checkbox" bind:checked={piece.fermatas} /> Hold the fermatas</label>
      <label class="check"><input type="checkbox" bind:checked={piece.repeats} /> Play the repeats</label>

      <div class="line">
        <span>Transpose <output>{piece.transpose ? `${piece.transpose > 0 ? '+' : '−'}${Math.abs(piece.transpose)} semitone${Math.abs(piece.transpose) > 1 ? 's' : ''}` : 'as written'}</output></span>
        <span class="pair">
          <button aria-label="Lower" onclick={() => (piece.transpose = clamp(piece.transpose - 1, -12, 12))}>−</button>
          <button aria-label="Higher" onclick={() => (piece.transpose = clamp(piece.transpose + 1, -12, 12))}>+</button>
        </span>
      </div>
      <div class="line">
        <span>Voices sound like</span>
        <select aria-label="Voices sound like" value={piece.sound === 'choir' ? choir : piece.sound} onchange={(e) => chooseVoices(e.currentTarget.value)}>
          {#each CHOIRS as [id, name]}<option value={id}>{name}</option>{/each}
          <option value="strings">Strings</option><option value="piano">Piano</option>
        </select>
      </div>
      {#each tracks.filter((t) => t.kind === 'instrument') as t (t.id)}
        <div class="line">
          <span>{t.name} sounds like</span>
          <select aria-label="{t.name} sounds like" value={sounds.get(t.id)} onchange={(e) => (piece.instruments = { ...piece.instruments, [t.id]: e.currentTarget.value as SoundName })}>
            {#each INSTRUMENTS as [id, name]}<option value={id}>{name}</option>{/each}
          </select>
        </div>
      {/each}
      <label class="check"><input type="checkbox" checked={!piece.dry} onchange={(e) => (piece.dry = !e.currentTarget.checked)} /> Sing in a church</label>

      <h3>Volume</h3>
      {#each tracks as t (t.id)}
        <label class="volume"><span>{t.name}</span>
          <input type="range" min="0" max="1.5" step="0.05" style:accent-color={colours.get(t.id)} value={volumeOf(heard, t.id)} oninput={(e) => setVolume(t.id, Number(e.currentTarget.value))} />
        </label>
      {/each}

      <h3>Staves</h3>
      <p class="quiet">Change this if the voices were divided wrongly.</p>
      {#each staves as s, i (s.key)}
        <div class="line">
          <span>Staff {i + 1}</span>
          <select aria-label="Staff {i + 1}" value={s.mode} onchange={(e) => setMode(s.key, e.currentTarget.value as StaffMode)}>
            <option value="one">One voice</option><option value="two">Two voices</option><option value="instrument">Piano</option>
          </select>
        </div>
      {/each}
      {#each tracks.filter((t) => t.kind === 'voice') as t (t.id)}
        <label class="line"><span>Name</span><input type="text" value={t.name} onchange={(e) => (piece.names[t.id] = e.currentTarget.value.trim())} /></label>
      {/each}

      <h3>This piece</h3>
      <label class="line"><span>Title</span><input type="text" value={piece.title} onchange={(e) => (piece.title = e.currentTarget.value.trim() || piece.title)} /></label>
      <div class="files">
        {#if piece.source || piece.pages}<button onclick={downloadAgain} disabled={update === 'busy'}>{UPDATE[update]}</button>{/if}
        <button onclick={() => save(new Blob([piece.xml], { type: 'application/vnd.recordare.musicxml+xml' }), '.musicxml')}>Save as MusicXML</button>
        <button onclick={async () => { try { save(await toMidi(toXml(doc)), '.mid') } catch { error = 'The MIDI file could not be made.' } }}>Save as MIDI</button>
        <button class="danger" onclick={remove}>{sure ? 'Tap again to delete for good' : 'Delete this piece'}</button>
      </div>
    </aside>
  {/if}
</div>

<style>
  .room { height: 100dvh; display: flex; flex-direction: column; overflow: hidden; background: var(--night); }
  header { color: var(--on-night); display: flex; align-items: center; gap: 0.4rem; padding: calc(env(safe-area-inset-top) + 0.5rem) 0.6rem 0.5rem; }
  header h1 { flex: 1; min-width: 0; margin: 0; font: 500 1.3rem/1.15 var(--serif); overflow: hidden; display: -webkit-box; -webkit-line-clamp: 2; line-clamp: 2; -webkit-box-orient: vertical; }
  header button, header button:hover:not(:disabled) { background: var(--indigo); padding-inline: 0.8rem; gap: 0.4rem; }
  header button[aria-pressed='true'], header button[aria-pressed='true']:hover { background: var(--paper); color: var(--night); }
  header .only, header .only:hover:not(:disabled) { padding: 0; width: 3rem; flex: none; }
  .link-text { width: 100%; margin: 0.4rem 0 0.8rem; }
  header .back, header .back:hover:not(:disabled) { background: none; padding: 0; width: 2.75rem; flex: none; }
  .error { margin: 0 0.6rem 0.5rem; }
  .scroller { flex: 1; overflow-y: auto; overscroll-behavior: contain; position: relative; background: var(--paper); border-radius: 1.1rem; }
  .paper { position: relative; max-width: 75rem; margin: 0 auto; min-height: 100%; }
  .ink { position: relative; }
  .ink :global(svg) { display: block; }
  .under { position: absolute; inset: 0; width: 100%; height: 100%; }
  .under path { fill: none; stroke: var(--mine); stroke-opacity: 0.3; stroke-linecap: round; stroke-linejoin: round; }
  .doubt { fill: #ffc400; fill-opacity: 0.28; }
  .selected { fill: none; stroke: var(--focus); stroke-width: 3; rx: 4; }
  .cursor { position: absolute; top: 0; left: -2px; width: 4px; border-radius: 4px; background: var(--mine); opacity: 0.7; pointer-events: none; }
  .over { position: absolute; inset: 0; width: 100%; height: 100%; pointer-events: none; }
  .over text { fill: color-mix(in srgb, var(--mine) 78%, #000); font-weight: 700; text-anchor: middle; paint-order: stroke; stroke: var(--paper); stroke-width: 3px; }
  .ring { fill: none; stroke-width: 3; }
  .dot { fill: var(--focus); }
  .dot.good { fill: #0a8a70; }
  .band { fill: var(--pink); fill-opacity: 0.24; }
  .end, .end:hover:not(:disabled), .end:active:not(:disabled) { position: absolute; z-index: 1; width: 44px; margin-left: -22px; min-height: 0; padding: 0; background: none; border-radius: 0; transform: none; touch-action: none; cursor: ew-resize; }
  .end::before { content: ''; position: absolute; top: 0; bottom: 0; left: 50%; width: 4px; margin-left: -2px; border-radius: 4px; background: var(--focus); }
  .end span { position: relative; width: 30px; height: 30px; border-radius: 50%; background: var(--focus); border: 3px solid var(--paper); display: grid; place-items: center; }
  .end span::before { content: ''; width: 8px; height: 10px; border: solid #fff; border-width: 0 2px; }
  .notice { margin: 0; padding: 0.85rem 1.1rem; }
  .originals img { display: block; width: 100%; max-width: 60rem; margin: 0 auto 0.5rem; }

  footer { color: var(--on-night); padding: 0.75rem 0.75rem calc(env(safe-area-inset-bottom) + 0.75rem); display: grid; grid-template-columns: minmax(0, 1fr); gap: 0.5rem; justify-items: center; }
  footer > * { width: 100%; min-width: 0; max-width: 46rem; }
  footer button, footer button:hover:not(:disabled) { background: var(--indigo); }
  .voices { display: flex; gap: 0.4rem; overflow-x: auto; scrollbar-width: none; }
  .voices button, .voices button:hover:not(:disabled) { flex: 1 0 auto; min-height: 2.9rem; padding-inline: 0.8rem; gap: 0.45rem; border-radius: 2rem; }
  .voices button::before { content: ''; width: 0.7rem; height: 0.7rem; border-radius: 50%; background: var(--voice); box-shadow: 0 0 0 2px #ffffff40; }
  .voices button[aria-pressed='true'], .voices button[aria-pressed='true']:hover { background: var(--voice); color: #fff; }
  .voices button[aria-pressed='true']::before { background: #fff; }
  .balance { display: grid; grid-template-columns: repeat(4, auto); background: var(--indigo); border-radius: 2rem; padding: 0.2rem; }
  .balance button, .balance button:hover:not(:disabled) { min-height: 2.75rem; padding: 0.2rem 0.3rem; background: none; border-radius: 2rem; font-weight: 400; color: var(--on-night-soft); line-height: 1.1; }
  .balance button[aria-pressed='true'], .balance button[aria-pressed='true']:hover { background: var(--on-night); color: var(--night); font-weight: 700; }
  .strip { display: flex; align-items: center; gap: 0.35rem; min-height: 3.9rem; background: var(--paper); color: var(--ink); border-radius: var(--round); padding: 0.4rem; }
  .strip p { margin: 0 0.7rem; }
  .strip button, .strip button:hover:not(:disabled) { background: var(--mist); min-height: 3.1rem; padding-inline: 0.7rem; }
  .strip .step { flex: none; width: 2.75rem; padding: 0; }
  .strip .chord[aria-pressed='true'], .strip .chord[aria-pressed='true']:hover { background: var(--violet); color: #fff; }
  .heard { flex: 1; min-width: 0; display: flex; gap: 0.3rem; overflow-x: auto; scrollbar-width: none; }
  .heard button, .heard button:hover:not(:disabled) { flex: 1 0 auto; min-width: 2.75rem; display: grid; gap: 0; justify-items: center; align-content: center; padding: 0.2rem 0.4rem; font-size: 1.1rem; line-height: 1.1; background: none; border-radius: 0.6rem; box-shadow: inset 0 -0.25rem 0 var(--voice); font-variant-numeric: lining-nums; }
  .heard button[aria-pressed='true'], .heard button[aria-pressed='true']:hover { background: var(--voice); color: #fff; }
  .strip small { font-size: 0.9rem; font-weight: 400; color: var(--soft); }
  .heard button[aria-pressed='true'] small { color: inherit; }
  .what { flex: 1; min-width: 0; display: grid; padding-inline: 0.6rem; font: 500 1.3rem/1.15 var(--serif); font-variant-numeric: lining-nums; }
  .what small { font-family: 'Alegreya Sans', sans-serif; line-height: 1.2; }
  .what.right { text-align: right; flex: none; }
  .strip .toggle[aria-pressed='true'], .strip .toggle[aria-pressed='true']:hover { background: #ffd9e5; }
  .meter { flex: 1.6; position: relative; height: 2.8rem; border-radius: 0.7rem; background: linear-gradient(90deg, #ffd9e4, #d4f4ea 41%, #d4f4ea 59%, #ffd9e4); display: grid; place-items: center; text-align: center; }
  .meter::before { content: ''; position: absolute; left: 50%; top: 0; bottom: 0; width: 2px; margin-left: -1px; background: var(--ink); opacity: 0.3; }
  .meter small { position: relative; padding-inline: 0.5rem; line-height: 1.1; color: var(--ink); background: #ffffffb0; border-radius: 0.4rem; }
  .meter i { position: absolute; top: 0.35rem; bottom: 0.35rem; width: 0.6rem; margin-left: -0.3rem; border-radius: 1rem; background: var(--focus); transition: left 70ms linear; }
  .meter i.good { background: #0a8a70; }
  .along { display: flex; align-items: center; gap: 0.6rem; }
  .along .start, .along .start:hover:not(:disabled) { background: none; min-height: 2.75rem; width: 2.75rem; padding: 0; flex: none; }
  .along input { flex: 1; accent-color: var(--pink); height: 2.2rem; }
  .where { font-variant-numeric: tabular-nums lining-nums; white-space: nowrap; min-width: 5.6rem; text-align: right; }
  .of { color: var(--on-night-soft); }
  .transport { display: grid; grid-template-columns: auto repeat(4, minmax(0, 1fr)); align-items: center; gap: 0.4rem; }
  .transport .play, .transport .play:hover:not(:disabled) { background: var(--pink); color: var(--night); width: 4rem; height: 4rem; padding: 0; border-radius: 50%; }
  .transport .tool { display: grid; gap: 0.1rem; justify-items: center; min-height: 3.9rem; padding: 0.4rem 0.2rem; font-size: 1rem; line-height: 1.1; }
  .transport .tool[aria-pressed='true'], .transport .tool[aria-pressed='true']:hover, .transport .tool[aria-expanded='true'] { background: var(--on-night); color: var(--night); }

  @media (max-width: 24rem) {
    .balance button { font-size: 0.95rem; padding-inline: 0.1rem; }
    .transport .play, .transport .play:hover:not(:disabled) { width: 3.6rem; height: 3.6rem; }
    .strip .toggle { padding-inline: 0.5rem; }
  }

  .fix { display: grid; gap: 0.5rem; }
  .fix p { margin: 0; }
  .fix .quiet { color: var(--on-night-soft); }
  .row { display: flex; align-items: center; gap: 0.4rem; flex-wrap: wrap; }
  .row button { padding-inline: 0.85rem; }
  .row select { background: var(--indigo); border-color: transparent; min-height: 3rem; }
  .row select option { background: var(--paper); color: var(--ink); }
  .row button[aria-pressed='true'], .row button[aria-pressed='true']:hover { background: var(--on-night); color: var(--night); }
  .row .sign { font-size: 1.35rem; min-width: 3rem; padding: 0; }
  .name { min-width: 2.6rem; font-size: 1.3rem; }

  .shade, .shade:hover:not(:disabled), .shade:active { position: fixed; z-index: 1; inset: 0; background: #0d0b2a8c; border-radius: 0; transform: none; }
  aside { position: fixed; z-index: 2; inset: auto 0 0 0; max-height: 78dvh; overflow-y: auto; overscroll-behavior: contain; background: var(--paper); border-radius: 1.4rem 1.4rem 0 0; padding: 1rem 1.2rem calc(env(safe-area-inset-bottom) + 1.25rem); }
  aside h2, aside h3 { font: 500 1.6rem/1.2 var(--serif); margin: 0; }
  aside h3 { font-size: 1.3rem; margin: 1.5rem 0 0.3rem; }
  aside p { margin: 0 0 0.4rem; }
  .caption { display: block; margin: 0.5rem 0 0.4rem; }
  .choice { display: flex; gap: 0.3rem; background: var(--mist); border-radius: var(--round); padding: 0.25rem; margin-bottom: 0.7rem; }
  .choice button, .choice button:hover:not(:disabled) { flex: 1; min-height: 2.75rem; padding-inline: 0.4rem; background: none; border-radius: 0.7rem; font-weight: 400; }
  .choice button[aria-pressed='true'], .choice button[aria-pressed='true']:hover { background: var(--violet); color: #fff; font-weight: 700; }
  .line { display: flex; align-items: center; justify-content: space-between; gap: 1rem; min-height: 3.3rem; }
  output { color: var(--soft); margin-left: 0.4rem; }
  .step { display: flex; gap: 0.7rem; align-items: center; margin: 0.3rem 0 0.4rem; }
  .step button, .pair button { width: 3rem; padding: 0; font-size: 1.3rem; flex: none; }
  .pair { display: flex; gap: 0.5rem; }
  .volume { display: grid; grid-template-columns: 6.5rem 1fr; align-items: center; }
  .files { display: flex; flex-wrap: wrap; gap: 0.5rem; margin-top: 0.6rem; }
  .danger { color: #a3123f; }
  @media (min-width: 56rem) {
    .scroller { margin-inline: 0.75rem; }
    .room:has(aside) { padding-right: 25rem; }
    .shade { display: none; }
    aside { inset: 0.75rem 0.75rem 0.75rem auto; width: 23.75rem; max-height: none; border-radius: 1.1rem; }
  }
</style>
