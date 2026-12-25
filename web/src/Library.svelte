<script lang="ts">
  import { onMount } from 'svelte'
  import { isMusicXml, listPieces, newPiece, readerAddress, readMusicXml, savePages, savePiece, scan, setReaderAddress, type Piece } from './lib/library'
  import { parseXml, readScore } from './lib/score'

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
      (p) => { pieces = p; loaded = true },
      () => { error = 'This browser is not letting Singeasy save pieces. Turn off private browsing and open the page again.'; loaded = true },
    )
    const timer = setInterval(() => (now = Date.now()), 1000)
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

  async function keep(xml: string, fallback: string, pages: Blob[], empty: number[]) {
    const { title } = readScore(parseXml(xml))
    const piece = newPiece(words(title) ? title : fallback || 'Untitled piece', xml, pages.length, empty)
    if (pages.length) await savePages(piece.id, pages)
    await savePiece(piece)
    return piece.id
  }

  function remove(i: number) {
    URL.revokeObjectURL(tray[i].url)
    tray = tray.filter((_, k) => k !== i)
  }

  async function read() {
    error = ''
    reading = { done: 0, pages: 0, since: Date.now() }
    stop = new AbortController()
    // Keeps the screen on, or the phone falls asleep half way.
    const lock = await navigator.wakeLock?.request('screen').catch(() => null)
    try {
      const files = tray.map((t) => t.file)
      const result = await scan(files, (done, pages) => reading && (reading = { ...reading, done, pages }), stop.signal)
      const named = files.length === 1 && files[0].type === 'application/pdf' ? cleanName(files[0].name) : ''
      open(await keep(result.xml, named, result.pages, result.empty))
    } catch (e) {
      if (!stop.signal.aborted) error = (e as Error).message
    } finally {
      reading = null
      void lock?.release()
    }
  }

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
    } catch {
      error = 'That is not a web address. It should look like https://reader.example'
    }
  }

  const day = (t: number) => new Date(t).toLocaleDateString(undefined, { day: 'numeric', month: 'long' })
  const isPdf = (f: File) => f.type === 'application/pdf' || /\.pdf$/i.test(f.name)
</script>

<main>
  <header>
    <h1>Singeasy</h1>
    <p>Singing is easy once you can hear your part. Photograph the score and listen.</p>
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
        <p class="quiet">{Math.round((now - reading.since) / 1000)} seconds. A page usually takes about half a minute.</p>
        <button class="plain" onclick={() => stop?.abort()}>Cancel</button>
      </div>
    {:else}
      {#if tray.length}
        <ol class="tray">
          {#each tray as t, i (t.url)}
            <li>
              {#if isPdf(t.file)}<span class="pdf">PDF<small>{t.file.name}</small></span>{:else}<img src={t.url} alt="Page {i + 1}" />{/if}
              <button class="remove" aria-label="Remove page {i + 1}" onclick={() => remove(i)}>×</button>
            </li>
          {/each}
        </ol>
        <button class="main" onclick={read}>Read {tray.length === 1 ? 'this score' : `these ${tray.length} pages`}</button>
      {/if}
      <div class="pick">
        <label class={['button', { main: !tray.length }]}>
          {tray.length ? 'Photograph the next page' : 'Photograph a page'}
          <input type="file" accept="image/*" capture="environment" onchange={(e) => { add(e.currentTarget.files); e.currentTarget.value = '' }} />
        </label>
        <label class="button">
          Choose a PDF or pictures
          <input type="file" multiple accept="application/pdf,image/*,.musicxml,.mxl,.xml" onchange={(e) => { add(e.currentTarget.files); e.currentTarget.value = '' }} />
        </label>
      </div>
      {#if !tray.length}<p class="quiet">Lay the page flat, in good light, and fill the picture with it. MusicXML files open without any reading.</p>{/if}
    {/if}
  </section>

  {#if loaded && !reading}
    <section aria-label="Your pieces">
      {#if pieces.length}
        <ul class="pieces">
          {#each pieces as p (p.id)}
            <li>
              <a href="#{p.id}">
                <span class="title">{p.title}</span>
                <span class="quiet">{p.pages ? `${p.pages} page${p.pages > 1 ? 's' : ''}, ` : ''}added {day(p.created)}</span>
              </a>
            </li>
          {/each}
        </ul>
      {:else}
        <p class="empty">Your pieces will be kept here, on this device. <button class="link" onclick={example}>Try it with a Bach chorale</button></p>
      {/if}
    </section>
    <details>
      <summary>Where pages are read</summary>
      <label>Address of the reader <input type="url" placeholder="The same place as this page" bind:value={address} onchange={saveAddress} /></label>
      <p class="quiet">Photos and PDFs are sent there to be read, and deleted afterwards. Your pieces stay on this device.</p>
    </details>
  {/if}
</main>

<style>
  main { max-width: 40rem; margin: 0 auto; padding: calc(env(safe-area-inset-top) + 2.5rem) 1.25rem 3rem; }
  h1 { font: 500 3.25rem/1 var(--serif); margin: 0; letter-spacing: -0.02em; }
  header p { font-size: 1.25rem; margin: 0.5rem 0 0; }
  .add { background: var(--paper); margin: 1.75rem -1.25rem 2rem; padding: 1.25rem; }
  .offer { margin: 1.5rem 0 0; }
  .offer p { margin: 0 0 0.6rem; overflow-wrap: anywhere; }
  .offer button:not(.main) { background: var(--paper); }
  .pick { display: grid; grid-template-columns: repeat(auto-fit, minmax(14rem, 1fr)); gap: 0.6rem; }
  .pick input { position: absolute; opacity: 0; width: 1px; height: 1px; }
  .pick label:focus-within { outline: 3px solid var(--focus); outline-offset: 2px; }
  .add > .quiet { margin: 0.9rem 0 0; }
  .add > .main { width: 100%; margin-bottom: 0.6rem; }
  .tray { list-style: none; display: flex; gap: 0.75rem; overflow-x: auto; margin: 0 0 1rem; padding: 0.5rem 0.5rem 0.25rem 0; }
  .tray li { position: relative; flex: none; }
  .tray img, .pdf { display: block; height: 9rem; min-width: 6.4rem; max-width: 9rem; object-fit: cover; border: 1px solid var(--line); }
  .pdf { width: 6.4rem; padding: 0.6rem; font-weight: 700; font-size: 1.25rem; }
  .pdf small { display: block; font-weight: 400; font-size: 0.85rem; line-height: 1.2; overflow-wrap: anywhere; max-height: 6rem; overflow: hidden; }
  .remove { position: absolute; top: -0.5rem; right: -0.5rem; width: 2rem; height: 2rem; min-height: 0; padding: 0; border-radius: 50%; background: var(--ink); color: #fff; font-size: 1.25rem; line-height: 1; }
  .reading p { margin: 0 0 0.6rem; font-size: 1.15rem; font-weight: 700; }
  .reading .quiet { font-size: 1rem; font-weight: 400; margin-top: 0.6rem; }
  .pieces { list-style: none; margin: 0; padding: 0; }
  .pieces a { display: block; padding: 0.85rem 0; border-bottom: 1px solid var(--line); color: inherit; text-decoration: none; }
  .pieces .title { display: block; font: 500 1.4rem/1.2 var(--serif); }
  .pieces a:hover .title { text-decoration: underline; text-underline-offset: 0.15em; }
  details { margin-top: 2.5rem; }
  summary { cursor: pointer; padding: 0.6rem 0; }
  details input { display: block; width: 100%; min-height: 2.9rem; margin-top: 0.3rem; padding: 0.2rem 0.7rem; border: 1px solid var(--line); border-radius: 0.35rem; background: var(--paper); }
  .empty { font-size: 1.1rem; }
</style>
