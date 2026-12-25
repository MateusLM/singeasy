// Pieces are kept in the browser of this device. Page pictures are stored apart, so that the list opens fast.
import { createStore, del, entries, get, set } from 'idb-keyval'
import { strFromU8, unzipSync } from 'fflate'
import type { Naming, SoundName, Staff } from './score'

export type Balance = 'all' | 'louder' | 'only' | 'without'

export interface Piece {
  id: string
  title: string
  created: number
  opened: number
  xml: string
  pages: number
  emptyPages: number[]
  staves: Staff[] | null
  names: Record<string, string>
  mine: string | null
  balance: Balance
  volumes: Record<string, number>
  tempo: number | null // quarters a minute
  transpose: number
  sound: 'choir' | 'piano'
  instruments?: Record<string, SoundName> // chosen instead of what the score says
  hideWords?: boolean
  show?: 'all' | 'choir' | 'mine' // which staves are drawn
  noteNames?: 'none' | Naming
  climb?: boolean // repeated bars begin slowly
  dry?: boolean // without the echo of a church
  metronome: boolean
  countIn: boolean
  fermatas: boolean
  repeats: boolean
  scale: number
  source?: string // where it is in the reader's history
  tune?: number[] // how it begins, for its picture in the list
}

const pieces = createStore('singeasy-pieces', 'pieces')
const pictures = createStore('singeasy-pages', 'pages')

export function newPiece(title: string, xml: string, pages = 0, emptyPages: number[] = []): Piece {
  const now = Date.now()
  return {
    // randomUUID only exists on https and localhost
    id: `${now.toString(36)}-${Math.random().toString(36).slice(2, 10)}`,
    title, xml, pages, emptyPages, created: now, opened: now, staves: null, names: {}, mine: null, balance: 'louder', volumes: {},
    tempo: null, transpose: 0, sound: 'choir', metronome: false, countIn: false, fermatas: true, repeats: true, scale: 35,
  }
}

export const savePiece = (p: Piece) => set(p.id, p, pieces)
export const loadPiece = (id: string) => get<Piece>(id, pieces)
export async function listPieces(): Promise<Piece[]> {
  return (await entries<string, Piece>(pieces)).map(([, p]) => p).sort((a, b) => b.opened - a.opened)
}
export const savePages = (id: string, blobs: Blob[]) => set(id, blobs, pictures)
export const loadPages = async (id: string) => (await get<Blob[]>(id, pictures)) ?? []
export async function deletePiece(id: string) {
  await del(id, pieces)
  await del(id, pictures)
}

export const isMusicXml = (f: File) => /\.(musicxml|mxl|xml)$/i.test(f.name)

/** The XML inside a .musicxml or a compressed .mxl file. */
export async function readMusicXml(file: File): Promise<string> {
  const bytes = new Uint8Array(await file.arrayBuffer())
  if (bytes[0] !== 0x50 || bytes[1] !== 0x4b) {
    const utf16 = (bytes[0] === 0xff && bytes[1] === 0xfe) || (bytes[0] === 0xfe && bytes[1] === 0xff)
    return new TextDecoder(utf16 ? (bytes[0] === 0xff ? 'utf-16le' : 'utf-16be') : 'utf-8').decode(bytes)
  }
  const files = unzipSync(bytes)
  const container = files['META-INF/container.xml']
  const path = container && new DOMParser().parseFromString(strFromU8(container), 'application/xml').querySelector('rootfile')?.getAttribute('full-path')
  const name = path && files[path] ? path : Object.keys(files).find((f) => /\.(musicxml|xml)$/i.test(f) && !f.startsWith('META-INF'))
  if (!name) throw new Error('There is no score inside this file.')
  return strFromU8(files[name])
}

// The reader is a separate program. It serves this page too when it runs at home; a page on GitHub is built with its address.
const READER = import.meta.env.VITE_READER && location.protocol === 'https:' ? new URL(import.meta.env.VITE_READER).origin : ''
const away = READER !== '' && READER !== location.origin

const NO_READER = 'This page has no reader, so it can only open MusicXML files.'

export class Gone extends Error {}

async function call(path: string, init: RequestInit = {}): Promise<Response> {
  let r: Response
  try {
    r = await fetch(away ? READER + path : path, init)
  } catch {
    if (away) {
      // Browsers ask before a public page may reach a private computer, and only say "failed" when it was refused.
      const asked = await navigator.permissions?.query({ name: 'local-network-access' as PermissionName }).then((p) => p.state, () => '')
      if (asked === 'denied')
        throw new Error('This browser is not letting the page reach your PC. Open the settings of this page, beside its address, and allow access to the local network.')
      throw new Error('Your PC can’t be reached. It has to be on, and Tailscale connected on this device.')
    }
    throw new Error('The reader can’t be reached. Check that this device is connected and the server is running.')
  }
  if (!r.ok) {
    if (r.status === 404 && init.method !== 'POST') throw new Gone('The reader no longer has these pages. Send them again.')
    const detail = await r.json().then((j) => j.detail, () => null)
    if (detail === null && !away && init.method === 'POST')
      throw new Error(NO_READER)
    throw new Error(typeof detail === 'string' ? detail : `The reader answered with an error (${r.status}).`)
  }
  return r
}

export interface MusicPage {
  page: number
  starts: boolean // whether a new piece probably begins here
  title: string
}
export interface Scan {
  id: string
  pages: number
  music: MusicPage[]
}

/** Sends photos and PDFs to the reader; the answer is the number to ask for them with. */
export async function send(files: File[], signal: AbortSignal): Promise<string> {
  const form = new FormData()
  for (const f of files) form.append('files', f)
  return (await (await call('/api/scans', { method: 'POST', body: form, signal })).json()).id
}

/** Waits until all pages are read. */
export async function wait(id: string, progress: (done: number, pages: number) => void, signal: AbortSignal): Promise<Scan> {
  for (let misses = 0; ; ) {
    let s
    try {
      s = await (await call(`/api/scans/${id}`)).json()
      misses = 0
    } catch (e) {
      if (e instanceof Gone || ++misses > 10) throw e // the phone may just have been asleep
    }
    signal.throwIfAborted()
    if (s) {
      progress(s.done, s.pages)
      if (s.state === 'failed') throw new Error(s.error)
      if (s.state === 'done') return { id, pages: s.pages, music: s.music }
    }
    await new Promise((r) => setTimeout(r, 1000))
    signal.throwIfAborted()
  }
}

export interface Found {
  title: string
  pages: number[]
  xml: string
}
export const divide = async (scan: Scan, starts: number[], titles: string[]): Promise<{ id: string; pieces: Found[] }> =>
  (
    await call(`/api/scans/${scan.id}/pieces`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ starts, titles }),
    })
  ).json()

export const picture = async (id: string, page: number) => (await call(`/api/scans/${id}/pages/${page}`)).blob()
export const forget = (id: string) => void call(`/api/scans/${id}`, { method: 'DELETE' }).catch(() => {})

// ---- What was scanned before, on any device: kept by the reader
export interface Past {
  id: string
  name: string
  created: number // seconds
  pages: number
  pieces: { title: string; pages: number[]; version?: string; earlier?: string[] }[]
}
export const history = async (): Promise<Past[]> => {
  const r = await call('/api/history')
  // GitHub Pages answers with a page of its own.
  if (!r.headers.get('content-type')?.includes('json')) throw new Error(NO_READER)
  return r.json()
}
export const pastPiece = async (id: string, n: number): Promise<Found> => (await call(`/api/history/${id}/pieces/${n}`)).json()
export const pastPicture = async (id: string, page: number) => (await call(`/api/history/${id}/pages/${page}`)).blob()
export const deletePast = (id: string) => call(`/api/history/${id}`, { method: 'DELETE' })

/** The same fingerprint the reader gives a version of a piece. */
export async function version(xml: string): Promise<string> {
  const sum = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(xml))
  return [...new Uint8Array(sum)].slice(0, 8).map((b) => b.toString(16).padStart(2, '0')).join('')
}

/** Replaces copies that were read better since; a copy that was corrected on this device is left alone. */
export async function refresh(pieces: Piece[], past: Past[]): Promise<number> {
  let changed = 0
  if (!globalThis.crypto?.subtle) return changed
  for (const p of pieces) {
    const [id, n] = p.source?.split('/') ?? []
    const there = past.find((s) => s.id === id)?.pieces[Number(n)]
    if (!there?.earlier?.includes(await version(p.xml))) continue
    const found = await pastPiece(id, Number(n))
    await savePiece({ ...p, xml: found.xml, staves: null, names: {}, tune: undefined })
    changed++
  }
  return changed
}
