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
  mine: string | null // the first of the chosen voices, and the only one in earlier versions
  chosen?: string[]
  balance: Balance
  volumes: Record<string, number> // when everyone is heard
  adjusted?: Record<string, number> // moved by hand since this balance was chosen
  tempo: number | null // quarters a minute
  transpose: number
  sound: 'choir' | 'strings' | 'piano'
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
  shared?: string // the link it was shared with, or came by
  tune?: number[] // how it begins, for its picture in the list
}

export const chosenOf = (p: Pick<Piece, 'mine' | 'chosen'>): string[] => p.chosen ?? (p.mine ? [p.mine] : [])

/** How loud a voice is now: what the balance makes of it, unless it was moved by hand since. The sliders show the same. */
export function volumeOf(p: Pick<Piece, 'volumes' | 'adjusted' | 'balance'> & { chosen: string[] }, track: string): number {
  const own = p.volumes[track] ?? 1
  if (!p.chosen.length || p.balance === 'all') return own
  if (p.adjusted?.[track] !== undefined) return p.adjusted[track]
  const isMine = p.chosen.includes(track)
  if (p.balance === 'louder') return isMine ? Math.min(1.5, own * 1.25) : own * 0.3
  return isMine === (p.balance === 'only') ? own : 0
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
/** The library asks for the code of the choir. */
export class Locked extends Error {}
/** These same files are in the library already. */
export class Known extends Error {
  constructor(public scan: string) {
    super('This score is already in the library.')
  }
}

const CODE = 'singeasy-code'
export const useCode = (code: string) => localStorage.setItem(CODE, code.replace(/[^\p{L}\p{N}]/gu, '').toLowerCase())
export const forgetCode = () => localStorage.removeItem(CODE)
/** An invitation is a link that ends in #code=...; true when this was one. What comes after # is never sent to the website. */
export function takeInvitation(): boolean {
  const code = /^#code=(.+)$/.exec(location.hash)?.[1]
  if (!code) return false
  try {
    useCode(decodeURIComponent(code))
  } catch {
    // a damaged link: the code can still be typed
  }
  window.history.replaceState(null, '', location.pathname + location.search)
  return true
}

async function call(path: string, init: RequestInit = {}): Promise<Response> {
  let r: Response
  const code = localStorage.getItem(CODE)
  if (code) init = { ...init, headers: { ...(init.headers as Record<string, string>), 'X-Singeasy-Code': code } }
  try {
    r = await fetch(away ? READER + path : path, init)
  } catch {
    if (away) {
      // Browsers ask before a public page may reach a private computer, and only say "failed" when it was refused.
      const asked = await navigator.permissions?.query({ name: 'local-network-access' as PermissionName }).then((p) => p.state, () => '')
      if (asked === 'denied')
        throw new Error('This browser is not letting the page reach the library. Open the settings of this page, beside its address, and allow access to the local network.')
      throw new Error('The library can’t be reached. Check your connection; if that is fine, the computer that keeps it is probably off.')
    }
    throw new Error('The reader can’t be reached. Check that this device is connected and the server is running.')
  }
  if (!r.ok) {
    if (r.status === 404 && init.method !== 'POST') throw new Gone('The reader no longer has these pages. Send them again.')
    const detail = await r.json().then((j) => j.detail, () => null)
    if (r.status === 401 && typeof detail === 'string') throw new Locked(detail)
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
      if (e instanceof Gone || e instanceof Locked || ++misses > 10) throw e // the phone may just have been asleep
    }
    signal.throwIfAborted()
    if (s) {
      progress(s.done, s.pages)
      if (s.state === 'failed') throw new Error(s.error)
      if (s.state === 'known') throw new Known(s.known)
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

// ---- The shared library: what anybody scanned, kept by the reader
export interface Past {
  id: string
  name: string
  created: number // seconds
  pages: number
  pieces: { title: string; pages: number[]; version?: string; look?: string; composer?: string; words?: string; printed?: string }[]
  pdf?: string // where to download it
  deletable?: boolean
}
export const pdfLink = (s: Past) => (away ? READER : '') + s.pdf
export const history = async (): Promise<Past[]> => {
  const r = await call('/api/history')
  // GitHub Pages answers with a page of its own.
  if (!r.headers.get('content-type')?.includes('json')) throw new Error(NO_READER)
  return r.json()
}
export const pastPiece = async (id: string, n: number): Promise<Found> => (await call(`/api/history/${id}/pieces/${n}`)).json()
export const pastPicture = async (id: string, page: number) => (await call(`/api/history/${id}/pages/${page}`)).blob()
export const deletePast = (id: string) => call(`/api/history/${id}`, { method: 'DELETE' })

const sha = async (data: BufferSource) => new Uint8Array(await crypto.subtle.digest('SHA-256', data))
const hex = (sum: Uint8Array, length: number) => [...sum].map((b) => b.toString(16).padStart(2, '0')).join('').slice(0, length)
/** The same fingerprint the reader gives a version of a piece. */
export const version = async (xml: string) => hex(await sha(new TextEncoder().encode(xml)), 16)
/** The same fingerprint the reader gives the pictures of the pages of a piece. */
export async function look(pages: Blob[]): Promise<string> {
  const sums = await Promise.all(pages.map(async (p) => sha(await p.arrayBuffer())))
  return hex(await sha(await new Blob(sums).arrayBuffer()), 24)
}
/** As the reader wrote it. A correction made on this device writes it anew, without the space in <chord />. */
export const untouched = (xml: string) => xml.includes(' />')

/** Where a piece is in the history: by its scan or, when that is gone, by its pages having been scanned again. */
async function whereabouts(p: Piece, past: Past[]) {
  const all = past.flatMap((s) => s.pieces.map((x, n) => ({ ...x, scan: s.id, n })))
  const there = all.find((x) => p.source === `${x.scan}/${x.n}`)
  if (there || !p.pages) return there
  const own = await look(await loadPages(p.id))
  const same = all.filter((x) => x.look === own)
  // Two pieces can be on the same page.
  return same.find((x) => x.title === p.title) ?? (new Set(same.map((x) => x.title)).size === 1 ? same[0] : undefined)
}
/** What a piece becomes when it is taken from the history again. The settings for listening stay. */
async function fetched(there: { scan: string; n: number }): Promise<Partial<Piece>> {
  const { xml } = await pastPiece(there.scan, there.n)
  return { xml, source: `${there.scan}/${there.n}`, staves: null, names: {}, tune: undefined }
}

/** Replaces copies that aren't the newest reading; a copy that was corrected on this device is left alone. */
export async function refresh(pieces: Piece[], past: Past[]): Promise<number> {
  let changed = 0
  if (!globalThis.crypto?.subtle) return changed
  for (const p of pieces) {
    if (!untouched(p.xml)) continue
    const there = await whereabouts(p, past)
    if (!there?.version || there.version === (await version(p.xml))) continue
    await savePiece({ ...p, ...(await fetched(there)) })
    changed++
  }
  return changed
}

/** The newest reading of one piece, whatever was changed here. */
export async function again(p: Piece): Promise<Partial<Piece>> {
  const there = await whereabouts(p, await history())
  if (!there) throw new Error('This piece isn’t in the shared library any more. Scan its pages again.')
  return fetched(there)
}

// ---- One song for anybody, with a link that ends in #song=...
/** What goes along with the notes. Whose voice is mine, and how loud, is everyone's own business. */
const SETTINGS = ['staves', 'names', 'tempo', 'transpose', 'sound', 'instruments', 'hideWords', 'fermatas', 'repeats'] as const

export async function shareSong(p: Piece): Promise<string> {
  const settings = Object.fromEntries(SETTINGS.filter((k) => p[k] !== undefined).map((k) => [k, p[k]]))
  const body = JSON.stringify({ title: p.title.slice(0, 300), xml: p.xml, settings })
  return (await (await call('/api/shared', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body })).json()).id
}
export const songLink = (id: string) => `${location.origin}${location.pathname}#song=${id}`
export const stopSharing = (id: string) =>
  call(`/api/shared/${id}`, { method: 'DELETE' }).catch((e) => {
    if (!(e instanceof Gone)) throw e // it had stopped already
  })
export const sharedSong = () => /^#song=([\w-]+)$/.exec(location.hash)?.[1] ?? null

/** Puts a shared song on this device, once, and tells which piece it is. */
export async function openShared(id: string): Promise<string> {
  const known = (await listPieces()).find((p) => p.shared === id)
  if (known) return known.id
  let song: { title: string; xml: string; settings: Partial<Piece> }
  try {
    song = await (await call(`/api/shared/${id}`)).json()
  } catch (e) {
    throw e instanceof Gone ? new Error('This link doesn’t work any more. Ask for a new one.') : e
  }
  const piece = newPiece(song.title, song.xml)
  for (const k of SETTINGS) if (song.settings[k] !== undefined) Object.assign(piece, { [k]: song.settings[k] })
  piece.shared = id
  await savePiece(piece)
  return piece.id
}
