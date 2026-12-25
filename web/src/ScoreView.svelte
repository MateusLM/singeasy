<script lang="ts">
  import { onMount, tick, untrack } from 'svelte'
  import { fade, fly } from 'svelte/transition'
  import { cubicOut } from 'svelte/easing'
  import Icon from './Icon.svelte'
  import { deletePiece, loadPages, savePiece, type Balance, type Piece } from './lib/library'
  import { engrave, toMidi } from './lib/engrave'
  import { Player } from './lib/player'
  import {
    Clock, assignNotes, beatLength, describe, guessStaves, lengthOf, moveStep, parseXml, perform, pitchOf, readScore, setAlter,
    setLength, soundOf, toXml, toggleRest, tracksOf, type Note, type SoundName, type StaffMode,
  } from './lib/score'

  let { saved, close }: { saved: Piece; close: () => void } = $props()

  const COLOURS = ['#d62f6b', '#b86e00', '#0a8a70', '#3657cf', '#8447bd', '#5d7a10', '#b9472c', '#227f9e']
  const PIANO = '#5a647b'
  const LENGTHS: [number, string][] = [[4, 'Whole'], [2, 'Half'], [1, 'Quarter'], [0.5, 'Eighth'], [0.25, 'Sixteenth']]
  const BALANCES: [Balance, string][] = [['all', 'Everyone'], ['louder', 'Mine louder'], ['only', 'Only mine'], ['without', 'Without mine']]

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
  const mine = $derived(tracks.find((t) => t.id === piece.mine) ?? null)

  const sounds = $derived(
    new Map<string, SoundName>(
      tracks.map((t) => [t.id, piece.instruments?.[t.id] ?? (t.kind === 'voice' && piece.sound === 'piano' ? 'piano' : soundOf(t, performance))]),
    ),
  )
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
    for (const t of tracks) {
      let v = piece.volumes[t.id] ?? 1
      if (mine) {
        if (piece.balance === 'louder' && t !== mine) v *= 0.3
        if (piece.balance === 'only' && t !== mine) v = 0
        if (piece.balance === 'without' && t === mine) v = 0
      }
      player.setVolume(t.id, v)
    }
  })
  $effect(() => {
    if (!loop) return void (player.loop = null)
    const { from, to } = loop
    const a = performance.measures.findIndex((m) => m.index === from)
    const b = performance.measures.findIndex((m, i) => i >= a && m.index === to)
    player.loop = a >= 0 && b >= 0 ? { from: performance.measures[a].start, to: performance.measures[b].start + performance.measures[b].length } : null
    untrack(() => player.playing && player.seek(player.position()))
  })

  async function toggle() {
    error = ''
    if (playing) {
      player.stop()
      playing = false
      return
    }
    starting = true
    try {
      await player.play()
      playing = player.playing
    } catch (e) {
      error = (e as Error).message
    }
    starting = false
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
    const firsts = (mine && piece.balance === 'only' ? [mine] : voices.length ? voices : tracks).flatMap((t) => {
      const n = performance.notes.find((x) => x.track === t.id && x.start >= from - 1e-3)
      return n ? [{ midi: n.midi, track: t.id }] : []
    })
    playing = false
    player.give(firsts).catch((e: Error) => (error = e.message))
  }

  // ---- Drawing -------------------------------------------------------------------------------
  let scroller: HTMLElement
  let paper = $state<HTMLElement>()!
  let ink = $state<HTMLElement>()!
  let width = $state(0)
  let drawn = $state(0)
  let cursor = $state<{ x: number; top: number; height: number } | null>(null)
  let strokes = $state<{ d: string; width: number }[]>([])
  let marks = $state<{ x: number; y: number; w: number; h: number; index: number }[]>([])

  interface Box { x: number; y: number; w: number; h: number; system: number }
  let systems: { top: number; bottom: number }[] = []
  let heads = new Map<string, Box>()
  let bars = new Map<number, Box>()
  let columns = new Map<number, { onset: number; x: number }[]>()

  let job = 0
  $effect(() => {
    const [w, scale, transpose, words] = [width, piece.scale, piece.transpose, !piece.hideWords]
    version
    if (!w || view !== 'score') return
    const mineJob = ++job
    const t = setTimeout(async () => {
      try {
        const svgs = await engrave(toXml(doc), w, scale, transpose, words)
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
      g.querySelectorAll('g.note, g.rest, g.mRest').forEach((n) => heads.set(n.id, box(n.querySelector('.notehead') ?? n, s)))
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

  // The chosen voice is marked the way singers do it: with a highlighter, along the line.
  $effect(() => {
    drawn
    const id = mine?.id
    const out: typeof strokes = []
    if (id) {
      let points: { x: number; y: number }[] = []
      let [system, size] = [-1, 10]
      const flush = () => {
        if (points.length === 1) points.push({ x: points[0].x + 0.1, y: points[0].y })
        if (points.length) out.push({ d: 'M' + points.map((p) => `${p.x.toFixed(1)} ${p.y.toFixed(1)}`).join('L'), width: size * 1.9 })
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

  function tap(e: MouseEvent) {
    const id = (e.target as Element).closest('g.note, g.rest, g.mRest')?.id
    if (fixing) {
      const p = paper.getBoundingClientRect()
      select(id && heads.has(id) ? id : near(e.clientX - p.left, e.clientY - p.top))
      return
    }
    const p = paper.getBoundingClientRect()
    const [x, y] = [e.clientX - p.left, e.clientY - p.top]
    const s = systems.findIndex((q, i) => y < (systems[i + 1] ? (q.bottom + systems[i + 1].top) / 2 : Infinity))
    const hit = [...bars].find(([, b]) => b.system === s && x >= b.x && x <= b.x + b.w)
    if (!hit) return
    const list = columns.get(hit[0]) ?? []
    const c = list.findLast((k) => k.x <= x + 8)
    const again = performance.measures.filter((m) => m.index === hit[0])
    const m = again.find((k) => k.start === bar?.start) ?? again[0]
    if (m) goTo(m.start + (c?.onset ?? 0))
  }

  // ---- Corrections ---------------------------------------------------------------------------
  let fixing = $state(false)
  let selected = $state<string | null>(null)
  let undo = $state.raw<string[]>([])
  const note = $derived<Note | null>(score.notes.find((n) => n.id === selected) ?? null)
  const length = $derived(note ? lengthOf(note.el) : null)
  const selection = $derived(after(drawn, () => (selected ? heads.get(selected) : null)))

  function near(x: number, y: number): string | null {
    let best: string | null = null
    let far = 28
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
    if (e.key === 'Escape' && sheet) sheet = false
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
      playing = false
      position = 0
      drawCursor(true)
    }
    void loadPages(piece.id).then((b) => (pages = b.map((x) => URL.createObjectURL(x))))
    let frame = 0
    const loopFrame = () => {
      if (player.playing) {
        position = player.position()
        drawCursor(true)
      }
      frame = requestAnimationFrame(loopFrame)
    }
    frame = requestAnimationFrame(loopFrame)
    return () => {
      cancelAnimationFrame(frame)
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
    {#if pages.length}
      <button onclick={() => (view = view === 'score' ? 'pages' : 'score')}><Icon name={view === 'score' ? 'page' : 'note'} />{view === 'score' ? 'Original' : 'Score'}</button>
    {/if}
    <button aria-pressed={fixing} onclick={() => { fixing = !fixing; selected = null; view = 'score' }}><Icon name={fixing ? 'check' : 'pencil'} />{fixing ? 'Done' : 'Fix'}</button>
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
          {#each strokes as s}<path d={s.d} stroke-width={s.width} />{/each}
          {#if fixing}{#each marks as m}<rect class="doubt" x={m.x} y={m.y - 8} width={m.w} height={m.h + 16} />{/each}{/if}
          {#if selection}<rect class="selected" x={selection.x - 6} y={selection.y - 6} width={selection.w + 12} height={selection.h + 12} />{/if}
        </svg>
        <div class="ink" bind:this={ink}></div>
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
      <div class="voices" role="group" aria-label="My voice">
        {#each tracks as t (t.id)}
          <button style:--voice={colours.get(t.id)} aria-pressed={mine?.id === t.id} onclick={() => (piece.mine = mine?.id === t.id ? null : t.id)}>{t.name}</button>
        {/each}
      </div>
      {#if mine}
        <div class="balance" role="group" aria-label="What to hear">
          {#each BALANCES as [id, label]}<button aria-pressed={piece.balance === id} onclick={() => (piece.balance = id)}>{label}</button>{/each}
        </div>
      {/if}
      <div class="along">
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
        <button onclick={() => goTo(loop && player.loop ? player.loop.from : 0)} aria-label="Back to the start">
          <Icon name="start" />
        </button>
        <button class="tool" onclick={giveNotes}><Icon name="fork" />Give notes</button>
        <button class="tool" aria-expanded={sheet} onclick={() => (sheet = !sheet)}><Icon name="sliders" />Practise</button>
      </div>
    {/if}
  </footer>

  {#if sheet && !fixing}
    <button class="shade" aria-label="Close" tabindex="-1" onclick={() => (sheet = false)} transition:fade={{ duration: calm() ? 0 : 160 }}></button>
    <aside aria-label="Practise" in:fly={{ y: calm() ? 0 : 280, duration: calm() ? 0 : 260, easing: cubicOut }} out:fade={{ duration: calm() ? 0 : 120 }}>
      <div class="line">
        <h2>Practise</h2>
        <button onclick={() => (sheet = false)}>Close</button>
      </div>

      <label for="tempo">Tempo <output>{bpm} beats a minute</output></label>
      <div class="step">
        <button aria-label="Slower" onclick={() => setBpm(bpm - 2)}>−</button>
        <input id="tempo" type="range" min="30" max="200" value={bpm} oninput={(e) => setBpm(Number(e.currentTarget.value))} />
        <button aria-label="Faster" onclick={() => setBpm(bpm + 2)}>+</button>
      </div>

      <div class="line">
        <label class="check"><input type="checkbox" checked={!!loop} onchange={() => (loop = loop ? null : { from: bar?.index ?? 0, to: clamp((bar?.index ?? 0) + 3, 0, score.measures.length - 1) })} /> Repeat bars</label>
        {#if loop}
          <span class="range">
            <input type="number" aria-label="From bar" min="1" max={score.measures.length} value={loop.from + 1}
              onchange={(e) => { const v = clamp(Number(e.currentTarget.value) - 1 || 0, 0, score.measures.length - 1); loop = { from: v, to: Math.max(v, loop!.to) } }} />
            to
            <input type="number" aria-label="To bar" min="1" max={score.measures.length} value={loop.to + 1}
              onchange={(e) => { const v = clamp(Number(e.currentTarget.value) - 1 || 0, 0, score.measures.length - 1); loop = { from: Math.min(loop!.from, v), to: v } }} />
          </span>
        {/if}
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
        <select aria-label="Voices sound like" bind:value={piece.sound}><option value="choir">A choir</option><option value="piano">A piano</option></select>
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
      <label class="check"><input type="checkbox" checked={!piece.hideWords} onchange={(e) => (piece.hideWords = !e.currentTarget.checked)} /> Show the words</label>
      <div class="line">
        <span>Size of the score</span>
        <span class="pair">
          <button aria-label="Smaller" onclick={() => (piece.scale = clamp(piece.scale - 5, 20, 80))}>−</button>
          <button aria-label="Bigger" onclick={() => (piece.scale = clamp(piece.scale + 5, 20, 80))}>+</button>
        </span>
      </div>

      <h3>Volume</h3>
      {#each tracks as t (t.id)}
        <label class="volume"><span>{t.name}</span>
          <input type="range" min="0" max="1.5" step="0.05" style:accent-color={colours.get(t.id)} value={piece.volumes[t.id] ?? 1} oninput={(e) => (piece.volumes[t.id] = Number(e.currentTarget.value))} />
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
  .along { display: flex; align-items: center; gap: 0.9rem; }
  .along input { flex: 1; accent-color: var(--pink); height: 2.2rem; }
  .where { font-variant-numeric: tabular-nums lining-nums; white-space: nowrap; min-width: 5.6rem; text-align: right; }
  .of { color: var(--on-night-soft); }
  .transport { display: grid; grid-template-columns: auto auto 1fr 1fr; align-items: center; gap: 0.45rem; }
  .transport .play, .transport .play:hover:not(:disabled) { background: var(--pink); color: var(--night); width: 4rem; height: 4rem; padding: 0; border-radius: 50%; }
  .tool { padding-inline: 0.6rem; white-space: nowrap; }

  @media (max-width: 24rem) {
    .balance button { font-size: 0.95rem; padding-inline: 0.1rem; }
    .transport { grid-template-columns: auto auto auto auto; justify-content: space-between; gap: 0.3rem; }
    .transport button:not(.play) { padding-inline: 0.6rem; }
    .tool { gap: 0.35rem; font-size: 1rem; }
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
  .line { display: flex; align-items: center; justify-content: space-between; gap: 1rem; min-height: 3.3rem; }
  .range input { width: 4.4rem; }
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
