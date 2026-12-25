<script lang="ts">
  import { onMount } from 'svelte'
  import {
    Gone, deletePast, divide, forget, history, isMusicXml, listPieces, newPiece, pastPicture, pastPiece, picture, readMusicXml, readerAddress, savePages, savePiece, send, setReaderAddress, wait,
    type MusicPage, type Past, type Piece, type Scan,
  } from './lib/library'
  import { openingTune, parseXml, readScore } from './lib/score'
  import Icon from './Icon.svelte'
  import Tune from './Tune.svelte'
  import Voices from './Voices.svelte'

  let { open, offered = '' }: { open: (id: string) => void; offered?: string } = $props()

  let pieces = $state.raw<Piece[]>([])
  let loaded = $state(false)
  let tray = $state.raw<{ file: File; url: string }[]>([])
  let reading = $state<{ done: number; pages: number; since: number } | null>(null)
  let error = $state('')
  let now = $state(Date.now())
  let stop: AbortController | null = null

  onMount(() => {
    listPieces().then(
      (p) => {
        pieces = p
        loaded = true
        // Pieces saved before the list had pictures.
        for (const old of p.filter((x) => !x.tune)) {
          try {
            old.tune = openingTune(readScore(parseXml(old.xml)))
          } catch {
            old.tune = []
          }
          void savePiece(old)
        }
        pieces = [...p]
      },
      () => { error = 'This browser is not letting Singeasy save pieces. Turn off private browsing and open the page again.'; loaded = true },
    )
    const timer = setInterval(() => (now = Date.now()), 1000)
    void follow()
    void loadPast()
    return () => {
      clearInterval(timer)
      stop?.abort()
      tray.forEach((t) => URL.revokeObjectURL(t.url))
    }
  })

  const cleanName = (name: string) => name.replace(/\.[^.]+$/, '').replace(/[_-]+/g, ' ').trim()
  const words = (s: string) => (s.match(/\p{L}{3,}/gu) ?? []).length > 0

  async function add(list: FileList | null) {
    error = ''
    const files = [...(list ?? [])]
    try {
      for (const f of files.filter(isMusicXml)) {
        const xml = await readMusicXml(f)
        const id = await keep(xml, cleanName(f.name), [], [])
        if (files.length === 1) return open(id)
      }
      const rest = files.filter((f) => !isMusicXml(f))
      tray = [...tray, ...rest.map((file) => ({ file, url: URL.createObjectURL(file) }))]
      pieces = await listPieces()
    } catch (e) {
      error = (e as Error).message
    }
  }

  async function keep(xml: string, fallback: string, pages: Blob[], empty: number[], chosen = false, source?: string) {
    const score = readScore(parseXml(xml))
    const { title } = score
    const piece = newPiece(words(title) && !chosen ? title : fallback || 'Untitled piece', xml, pages.length, empty)
    piece.tune = openingTune(score)
    piece.source = source
    if (pages.length) await savePages(piece.id, pages)
    await savePiece(piece)
    return piece.id
  }

  function remove(i: number) {
    URL.revokeObjectURL(tray[i].url)
    tray = tray.filter((_, k) => k !== i)
  }

  // A booklet takes minutes: remember it, so that closing the page or a sleeping phone doesn't lose it.
  const PENDING = 'singeasy-scan'
  let review = $state.raw<{ scan: Scan; name: string } | null>(null)
  let split = $state<(MusicPage & { url: string })[]>([])
  let saving = $state(false)

  async function read() {
    error = ''
    reading = { done: 0, pages: 0, since: Date.now() }
    stop = new AbortController()
    try {
      const files = tray.map((t) => t.file)
      const id = await send(files, stop.signal)
      const name = files.length === 1 && isPdf(files[0]) ? cleanName(files[0].name) : ''
      localStorage.setItem(PENDING, JSON.stringify({ id, name, since: reading.since }))
    } catch (e) {
      if (!stop.signal.aborted) error = (e as Error).message
      reading = null
      return
    }
    await follow()
  }

  async function follow() {
    const { id, name, since } = JSON.parse(localStorage.getItem(PENDING) ?? '{}')
    if (!id) return
    reading ??= { done: 0, pages: 0, since }
    stop ??= new AbortController()
    // Keeps the screen on while it reads.
    const lock = await navigator.wakeLock?.request('screen').catch(() => null)
    try {
      const scan = await wait(id, (done, pages) => reading && (reading = { ...reading, done, pages }), stop.signal)
      if (scan.music.filter((m) => m.starts).length > 1) {
        split = scan.music.map((m) => ({ ...m, url: '' }))
        review = { scan, name }
        for (const m of split) m.url = URL.createObjectURL(await picture(id, m.page))
      } else {
        review = { scan, name }
        split = scan.music.map((m) => ({ ...m, url: '' }))
        await finish()
      }
    } catch (e) {
      if (!stop.signal.aborted) error = (e as Error).message
      if (stop.signal.aborted || !/can’t be reached/.test((e as Error).message)) localStorage.removeItem(PENDING)
    } finally {
      reading = null
      stop = null
      void lock?.release()
    }
  }

  /** Saves every piece on its own. */
  async function finish() {
    if (!review) return
    const { scan, name } = review
    saving = true
    error = ''
    try {
      const starts = split.filter((m, i) => m.starts || i === 0)
      const { id: kept, pieces: divided } = await divide(scan, starts.map((m) => m.page), starts.map((m) => m.title))
      const music = new Set(scan.music.map((m) => m.page))
      const empty = divided.length === 1 ? Array.from({ length: scan.pages }, (_, i) => i).filter((i) => !music.has(i)) : []
      let last = ''
      let failed = 0
      // From the last to the first, so that the list shows them in the order of the booklet.
      for (const [i, d] of [...divided.entries()].reverse()) {
        const title = d.title || name
        try {
          const blobs = await Promise.all(d.pages.map((p) => picture(scan.id, p)))
          last = await keep(d.xml, title, blobs, empty.map((e) => e + 1), true, `${kept}/${i}`)
        } catch (e) {
          if (e instanceof Gone) throw e
          failed++
        }
      }
      forget(scan.id)
      localStorage.removeItem(PENDING)
      close()
      tray = []
      pieces = await listPieces()
      void loadPast()
      if (divided.length === 1 && last) open(last)
      else if (failed) error = failed === 1 ? 'One piece could not be saved.' : `${failed} pieces could not be saved.`
    } catch (e) {
      error = (e as Error).message
    }
    saving = false
  }
  function close() {
    split.forEach((m) => URL.revokeObjectURL(m.url))
    split = []
    review = null
  }
  // ---- History ---------------------------------------------------------------------------------
  let past = $state.raw<Past[] | null>(null)
  let getting = $state('') // the piece or scan being fetched
  let sure = $state('')
  let unfolded = $state<Record<string, boolean>>({}) // remembered, or any change in a card would fold it again
  const here = $derived(new Map(pieces.filter((p) => p.source).map((p) => [p.source!, p.id])))

  let why = $state('') // why there is no history to show
  let looking = $state(false)
  async function loadPast() {
    looking = true
    try {
      past = await history()
      why = ''
    } catch (e) {
      past = null
      // Without an address, a page that isn't served by a reader has nobody to ask.
      why = readerAddress() ? (e as Error).message : 'none'
    }
    looking = false
  }
  async function fetchPast(scan: Past, n: number): Promise<string> {
    const source = `${scan.id}/${n}`
    const known = here.get(source)
    if (known) return known
    const found = await pastPiece(scan.id, n)
    const blobs = await Promise.all(found.pages.map((p) => pastPicture(scan.id, p)))
    return keep(found.xml, found.title, blobs, [], true, source)
  }
  async function openPast(scan: Past, n: number) {
    error = ''
    getting = `${scan.id}/${n}`
    try {
      open(await fetchPast(scan, n))
    } catch (e) {
      error = (e as Error).message
    }
    getting = ''
  }
  async function addAll(scan: Past) {
    error = ''
    getting = scan.id
    try {
      for (let n = scan.pieces.length - 1; n >= 0; n--) await fetchPast(scan, n)
    } catch (e) {
      error = (e as Error).message
    }
    pieces = await listPieces()
    getting = ''
  }
  async function removePast(scan: Past) {
    if (sure !== scan.id) return void (sure = scan.id)
    sure = ''
    try {
      await deletePast(scan.id)
    } catch (e) {
      error = (e as Error).message
    }
    await loadPast()
  }

  function discard() {
    if (review) forget(review.scan.id)
    localStorage.removeItem(PENDING)
    close()
  }
  const count = $derived(split.filter((m, i) => m.starts || i === 0).length)
  const left = $derived.by(() => {
    if (!reading?.done || reading.pages < 4) return ''
    const seconds = (((now - reading.since) / 1000) * (reading.pages - reading.done)) / reading.done
    return seconds > 90 ? `About ${Math.round(seconds / 60)} minutes left.` : seconds > 45 ? 'About a minute left.' : 'Nearly done.'
  })

  async function example() {
    const xml = await (await fetch('./example.musicxml')).text()
    open(await keep(xml, 'Example', [], []))
  }

  let address = $state(readerAddress())
  // A link may offer a reader, but photos only go there once the person says so.
  let answered = $state('')
  const offer = $derived.by(() => {
    if (!offered || offered === answered || offered === address) return ''
    try {
      const u = new URL(offered)
      return u.protocol === 'https:' ? u.host : ''
    } catch {
      return ''
    }
  })
  function accept() {
    address = offered
    saveAddress()
  }
  function saveAddress() {
    error = ''
    try {
      setReaderAddress(address)
      address = readerAddress()
      void loadPast()
    } catch {
      error = 'That is not a web address. It should look like https://reader.example'
    }
  }

  const COLOURS = ['#ff5c8f', '#ffa51f', '#1fc29a', '#5f7dff']
  const colour = (id: string) => COLOURS[[...id].reduce((a, c) => a + c.charCodeAt(0), 0) % COLOURS.length]
  const day = (t: number) => new Date(t).toLocaleDateString(undefined, { day: 'numeric', month: 'long' })
  const isPdf = (f: File) => f.type === 'application/pdf' || /\.pdf$/i.test(f.name)
</script>

<main>
  <header>
    <div class={['art', { low: pieces.length > 0 }]}><Voices /></div>
    <div class="words">
      <h1>Singeasy</h1>
      <p>Singing is easy once you can hear your part.</p>
    </div>
  </header>

  {#if offer}
    <section class="offer" aria-label="Reader">
      <p>Send your photos and PDFs to <strong>{offer}</strong> to be read?</p>
      <button class="main" onclick={accept}>Use this reader</button>
      <button onclick={() => (answered = offered)}>No</button>
    </section>
  {/if}
  {#if error}<p class="error" role="alert">{error}</p>{/if}

  <section class="add" aria-label="Add a score">
    {#if reading}
      <div class="reading" role="status">
        <p>
          {#if !reading.pages}Sending the pages{:else if reading.pages === 1}Reading the page{:else}Reading {reading.pages} pages, {reading.done} done{/if}
        </p>
        <progress max={reading.pages || 1} value={reading.pages > 1 ? reading.done : undefined}></progress>
        <p class="quiet">{#if left}{left} You can close this page and come back.{:else}{Math.round((now - reading.since) / 1000)} seconds. A page usually takes about half a minute.{/if}</p>
        <button class="plain" onclick={() => stop?.abort()}>Cancel</button>
      </div>
    {:else if review}
      <h2>{count} pieces found</h2>
      <p class="quiet">
        Check where each one begins. {#if review.scan.pages > split.length}{review.scan.pages - split.length} pages without readable music were left out.{/if}
      </p>
      <ol class="split">
        {#each split as m, i (m.page)}
          <li class={{ start: m.starts || i === 0 }}>
            {#if m.url}<img src={m.url} alt="Page {m.page + 1}" />{:else}<span class="blank"></span>{/if}
            <div>
              <label class="check"><input type="checkbox" bind:checked={m.starts} disabled={i === 0} /> Page {m.page + 1} begins a piece</label>
              {#if m.starts || i === 0}<input type="text" aria-label="Title of the piece on page {m.page + 1}" placeholder="Title" bind:value={m.title} />{/if}
            </div>
          </li>
        {/each}
      </ol>
      <button class="main" onclick={finish} disabled={saving}>{saving ? 'Saving' : count === 1 ? 'Save as one piece' : `Save ${count} pieces`}</button>
      <button class="plain" onclick={discard} disabled={saving}>Discard</button>
    {:else}
      {#if tray.length}
        <ol class="tray">
          {#each tray as t, i (t.url)}
            <li>
              {#if isPdf(t.file)}<span class="pdf">PDF<small>{t.file.name}</small></span>{:else}<img src={t.url} alt="Page {i + 1}" />{/if}
              <button class="remove" aria-label="Remove page {i + 1}" onclick={() => remove(i)}><Icon name="close" size={16} /></button>
            </li>
          {/each}
        </ol>
        <button class="main" onclick={read}>Read {tray.length === 1 ? 'this score' : `these ${tray.length} pages`}</button>
      {/if}
      <div class="pick">
        <label class={['button', { main: !tray.length }]}>
          <Icon name="camera" />{tray.length ? 'Photograph the next page' : 'Photograph a page'}
          <input type="file" accept="image/*" capture="environment" onchange={(e) => { add(e.currentTarget.files); e.currentTarget.value = '' }} />
        </label>
        <label class="button">
          <Icon name="file" />Choose a PDF or pictures
          <input type="file" multiple accept="application/pdf,image/*,.musicxml,.mxl,.xml" onchange={(e) => { add(e.currentTarget.files); e.currentTarget.value = '' }} />
        </label>
      </div>
      {#if !tray.length}<p class="quiet">Lay the page flat, in good light, and fill the picture with it. MusicXML files open without any reading.</p>{/if}
    {/if}
  </section>

  {#if loaded && !reading && !review}
    <section aria-label="Your pieces">
      {#if pieces.length}
        <h2>Your pieces</h2>
        <ul class="pieces">
          {#each pieces as p (p.id)}
            <li>
              <a href="#{p.id}">
                <span class="tune">{#if p.tune?.length}<Tune tune={p.tune} colour={colour(p.id)} />{/if}</span>
                <span class="title">{p.title}</span>
                <span class="quiet">{p.pages ? `${p.pages} page${p.pages > 1 ? 's' : ''}, ` : ''}added {day(p.created)}</span>
              </a>
            </li>
          {/each}
        </ul>
      {:else}
        <div class="empty">
          <p>Your pieces will be kept here, on this device.</p>
          <button onclick={example}><Icon name="note" />Try it with a Bach chorale</button>
        </div>
      {/if}
    </section>
    {#if !past?.length}
      <section aria-label="Scan history">
        <h2>Scan history</h2>
        {#if looking}
          <p class="quiet" role="status">Asking the reader. If the browser asks to reach devices on your local network, allow it.</p>
        {:else if why === 'none'}
          <p class="quiet">This device is not connected to your reader yet. Scan its QR code, or write its address below, to see what you scanned before.</p>
        {:else if why}
          <p class="quiet">{why}</p>
          <button class="again" onclick={loadPast}>Try again</button>
        {:else}
          <p class="quiet">Nothing was scanned yet. What you scan will be kept here for all your devices.</p>
        {/if}
      </section>
    {:else}
      <section aria-label="Scan history">
        <h2>Scan history</h2>
        <p class="quiet">Kept by the reader, for all your devices. Opening a piece puts a copy on this one.</p>
        {#each past as s (s.id)}
          <details class="scan" open={unfolded[s.id] ?? past.length === 1} ontoggle={(e) => (unfolded[s.id] = e.currentTarget.open)}>
            <summary>
              <span class="title">{s.name || s.pieces[0]?.title || 'Scan'}</span>
              <span class="quiet">{day(s.created * 1000)}, {s.pieces.length} piece{s.pieces.length === 1 ? '' : 's'} on {s.pages} page{s.pages === 1 ? '' : 's'}</span>
            </summary>
            <ol>
              {#each s.pieces as p, n}
                <li>
                  <button onclick={() => openPast(s, n)} disabled={!!getting}>
                    <span>{p.title}</span>
                    <span class="quiet">{getting === `${s.id}/${n}` ? 'Opening' : here.has(`${s.id}/${n}`) ? 'On this device' : ''}</span>
                  </button>
                </li>
              {/each}
            </ol>
            <div class="scan-actions">
              {#if s.pieces.some((_, n) => !here.has(`${s.id}/${n}`))}
                <button class="main" onclick={() => addAll(s)} disabled={!!getting}>{getting === s.id ? 'Adding' : 'Put all on this device'}</button>
              {/if}
              <button class="plain danger" onclick={() => removePast(s)} disabled={!!getting}>{sure === s.id ? 'Tap again to delete for good' : 'Delete from the history'}</button>
            </div>
          </details>
        {/each}
      </section>
    {/if}
    <details class="where">
      <summary>Where pages are read</summary>
      <label>Address of the reader <input type="url" placeholder="The same place as this page" bind:value={address} onchange={saveAddress} /></label>
      <p class="quiet">Photos and PDFs are sent there to be read, and kept there in your scan history until you delete them.</p>
    </details>
  {/if}
</main>

<style>
  header { position: relative; background: linear-gradient(170deg, var(--lift), var(--night) 72%); color: var(--on-night); overflow: hidden; }
  .art { height: 13.5rem; margin-top: env(safe-area-inset-top); }
  .art.low { height: 8.5rem; }
  .words { max-width: 64rem; margin: 0 auto; padding: 1rem 1.25rem 4.6rem; }
  h1 { font: 500 clamp(3.4rem, 15vw, 5.5rem) / 0.95 var(--serif); margin: 0; letter-spacing: -0.03em; }
  header p { font-size: 1.3rem; line-height: 1.3; margin: 0.6rem 0 0; color: var(--on-night-soft); }
  main > :global(:not(header)) { max-width: 64rem; margin-inline: auto; }
  main > .error { margin: 0 1.25rem 1rem; }
  .add, .offer { position: relative; background: var(--paper); border-radius: 1.4rem; padding: 1.25rem; margin: -3.2rem 0.75rem 1.75rem; box-shadow: 0 1rem 2.5rem -1.2rem #17153a66; }
  .offer + .add, .error + .add { margin-top: 0; }
  .offer p { margin: 0 0 0.8rem; overflow-wrap: anywhere; font-size: 1.15rem; }
  .pick { display: grid; grid-template-columns: repeat(auto-fit, minmax(14rem, 1fr)); gap: 0.6rem; }
  .pick .button { min-height: 3.5rem; font-size: 1.125rem; }
  .pick input { position: absolute; opacity: 0; width: 1px; height: 1px; }
  .pick label:focus-within { outline: 3px solid var(--focus); outline-offset: 2px; }
  .add > .quiet { margin: 0.9rem 0 0; }
  .add > .main { width: 100%; min-height: 3.5rem; font-size: 1.125rem; margin-bottom: 0.6rem; }
  .tray { list-style: none; display: flex; gap: 0.9rem; overflow-x: auto; margin: 0 0 1rem; padding: 0.6rem 0.6rem 0.25rem 0; }
  .tray li { position: relative; flex: none; }
  .tray img, .pdf { display: block; height: 9.5rem; min-width: 6.8rem; max-width: 10rem; object-fit: cover; border-radius: 0.5rem; box-shadow: 0 0 0 1px var(--line); }
  .pdf { width: 6.8rem; padding: 0.7rem; font-weight: 700; font-size: 1.25rem; background: var(--mist); }
  .pdf small { display: block; font-weight: 400; font-size: 0.875rem; line-height: 1.2; overflow-wrap: anywhere; max-height: 6.2rem; overflow: hidden; }
  .remove, .remove:hover:not(:disabled) { position: absolute; top: -0.6rem; right: -0.6rem; width: 2.1rem; height: 2.1rem; min-height: 0; padding: 0; border-radius: 50%; background: var(--night); color: #fff; }
  .remove::after { content: ''; position: absolute; inset: -0.4rem; }
  .reading p { margin: 0 0 0.8rem; font: 500 1.5rem/1.2 var(--serif); }
  .reading .quiet { font: inherit; margin: 0.8rem 0 0.4rem; }
  section > h2 { font: 500 1.75rem/1.2 var(--serif); margin: 0 0 0.8rem; }
  .add h2 + .quiet { margin: -0.4rem 0 1rem; }
  section:not(.add, .offer) { padding: 0 1.25rem; }
  .split { list-style: none; margin: 0 0 1rem; padding: 0; }
  .split li { display: flex; gap: 0.9rem; padding: 0.35rem 0 0.35rem 1.75rem; }
  .split li.start { padding: 1rem 0 0.35rem; border-top: 1px solid var(--line); }
  .split img, .blank { width: 4.4rem; height: 6.1rem; object-fit: cover; object-position: top; border-radius: 0.4rem; box-shadow: 0 0 0 1px var(--line); flex: none; background: var(--mist); }
  .split .start img { width: 6rem; height: 8.4rem; }
  .split div { flex: 1; min-width: 0; }
  .split input[type='text'] { width: 100%; font: 500 1.2rem var(--serif); }
  .pieces { list-style: none; margin: 0; padding: 0; display: grid; grid-template-columns: repeat(auto-fill, minmax(min(100%, 19rem), 1fr)); gap: 0.7rem; }
  .pieces a { display: grid; grid-template-columns: 6.4rem 1fr; column-gap: 1rem; align-content: center; min-height: 5.4rem; padding: 0.6rem; background: var(--paper); border-radius: var(--round); color: inherit; text-decoration: none; transition: box-shadow var(--quick), transform var(--quick) var(--ease); }
  .pieces a:active { transform: scale(0.985); }
  @media (hover: hover) { .pieces a:hover { box-shadow: 0 0 0 2px var(--violet); } }
  .tune { grid-row: 1 / 3; align-self: center; height: 4.2rem; background: var(--mist); border-radius: 0.5rem; overflow: hidden; }
  .title { align-self: end; font: 500 1.3rem/1.15 var(--serif); overflow: hidden; display: -webkit-box; -webkit-line-clamp: 2; line-clamp: 2; -webkit-box-orient: vertical; }
  .pieces .quiet { font-size: 1rem; line-height: 1.3; }
  .empty p { font-size: 1.15rem; margin: 0 0 0.8rem; }
  .empty button { background: var(--paper); }
  section + section { margin-top: 2.4rem; }
  h2 + .quiet { margin: -0.5rem 0 0.9rem; }
  .scan { background: var(--paper); border-radius: var(--round); margin-bottom: 0.7rem; }
  .scan summary { padding: 0.9rem 1.1rem; list-style: none; display: grid; grid-template-columns: 1fr auto; column-gap: 1rem; align-items: center; cursor: pointer; border-radius: var(--round); }
  .scan summary::-webkit-details-marker { display: none; }
  .scan summary::after { content: ''; grid-area: 1 / 2 / 3; width: 0.6rem; height: 0.6rem; margin-right: 0.3rem; border: solid var(--soft); border-width: 0 2px 2px 0; transform: rotate(45deg); transition: transform var(--quick); }
  .scan[open] summary::after { transform: rotate(225deg); }
  .scan summary .quiet { font-size: 1rem; }
  .scan ol { list-style: none; margin: 0; padding: 0 0.5rem; display: grid; grid-template-columns: repeat(auto-fill, minmax(min(100%, 19rem), 1fr)); }
  .scan li button { width: 100%; justify-content: space-between; background: none; font-weight: 400; text-align: left; padding-inline: 0.6rem; border-radius: 0.6rem; }
  @media (hover: hover) { .scan li button:hover:not(:disabled) { background: var(--mist); } }
  .scan li .quiet { font-size: 0.95rem; white-space: nowrap; }
  .scan-actions { display: flex; flex-wrap: wrap; gap: 0.5rem; padding: 0.7rem 1.1rem 1.1rem; }
  .again { background: var(--paper); }
  .danger { color: #a3123f; }
  .where { padding: 1.5rem 1.25rem 3rem; }
  .where summary { cursor: pointer; padding: 0.7rem 0; color: var(--soft); }
  .where input { display: block; width: 100%; margin-top: 0.3rem; }
  @media (min-width: 48rem) {
    .art { height: max(17rem, 13.2vw); }
    .art.low { height: max(11rem, 13.2vw); }
    .add, .offer { margin-inline: max(1.25rem, calc((100% - 64rem) / 2)); padding: 1.6rem; }
  }
</style>
