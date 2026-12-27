import { beforeEach, expect, it, vi } from 'vitest'

const stores = new Map<string, Map<string, unknown>>()
vi.mock('idb-keyval', () => {
  const of = (s: string) => stores.get(s) ?? stores.set(s, new Map()).get(s)!
  return {
    createStore: (name: string) => name,
    get: async (k: string, s: string) => of(s).get(k),
    set: async (k: string, v: unknown, s: string) => void of(s).set(k, v),
    del: async (k: string, s: string) => void of(s).delete(k),
    entries: async (s: string) => [...of(s)],
  }
})
import { Known, Locked, again, history, listPieces, loadPiece, look, newPiece, openShared, refresh, savePages, savePiece, shareSong, takeInvitation, version, chosenOf, volumeOf, wait, type Past, type Piece } from '../src/lib/library'

const OLD = '<score><chord /></score>'
const NEW = '<score><chord /><better /></score>'
const PAGE = new Blob(['picture'])
const LOOK = 'c6816b02f98a782f5fbed5d3' // what the reader's history.look gives for this page
let past: Past[]

async function add(xml: string, source?: string, title = 'Ah! Vinde todos') {
  const p = { ...newPiece(title, xml, 1), source, volumes: { a: 0.5 } }
  await savePages(p.id, [PAGE])
  await savePiece(p)
  return p.id
}
beforeEach(async () => {
  stores.clear()
  past = [{ id: 'new', name: '', created: 1, pages: 1, pieces: [{ title: 'Ah! Vinde todos', pages: [0], version: await version(NEW), look: LOOK }] }]
  vi.stubGlobal('fetch', async (url: string) =>
    new Response(JSON.stringify(url.endsWith('/api/history') ? past : { xml: NEW }), { headers: { 'content-type': 'application/json' } }),
  )
})

it('gives pages the same fingerprint as the reader', async () => expect(await look([PAGE])).toBe(LOOK))

it('updates a copy whose scan is gone, by its pages, and keeps its settings', async () => {
  const id = await add(OLD, 'gone/3')
  expect(await refresh(await listPieces(), past)).toBe(1)
  expect(await loadPiece(id)).toMatchObject({ xml: NEW, source: 'new/0', volumes: { a: 0.5 } })
  expect(await refresh(await listPieces(), past)).toBe(0)
})

it('updates an old copy even when the reader forgot that version', async () => {
  const id = await add(OLD, 'new/0')
  expect(await refresh(await listPieces(), past)).toBe(1)
  expect((await loadPiece(id))!.xml).toBe(NEW)
})

it('leaves corrections alone, until asked for the newest', async () => {
  const mine = '<score><chord/><mine/></score>'
  const id = await add(mine, 'gone/3')
  expect(await refresh(await listPieces(), past)).toBe(0)
  expect((await loadPiece(id))!.xml).toBe(mine)
  expect(await again((await loadPiece(id))!)).toMatchObject({ xml: NEW, source: 'new/0' })
})

it('does not guess between two pieces on one page', async () => {
  past[0].pieces.push({ ...past[0].pieces[0], title: 'Santo' })
  const id = await add(OLD, 'gone/3', 'Renamed')
  expect(await refresh(await listPieces(), past)).toBe(0)
  await expect(again((await loadPiece(id))!)).rejects.toThrow('isn’t in the shared library')
})

it('takes the code from an invitation and sends it from then on', async () => {
  const sent: unknown[] = []
  vi.stubGlobal('fetch', async (_: string, init: RequestInit) => {
    sent.push(init.headers)
    return new Response('[]', { headers: { 'content-type': 'application/json' } })
  })
  location.hash = '#some-piece'
  expect(takeInvitation()).toBe(false)
  location.hash = '#code=ABCDE-fghjk'
  expect(takeInvitation()).toBe(true)
  expect(location.hash).toBe('')
  await history()
  expect(sent).toEqual([{ 'X-Singeasy-Code': 'abcdefghjk' }])
  localStorage.clear()
})

it('tells a closed library and a known score from other trouble', async () => {
  vi.stubGlobal('fetch', async () => new Response('{"detail":"The library opens with a code."}', { status: 401 }))
  await expect(history()).rejects.toBeInstanceOf(Locked)
  vi.stubGlobal('fetch', async () => new Response('{"state":"known","known":"abc","done":0,"pages":0}'))
  const e = await wait('x', () => {}, new AbortController().signal).catch((e) => e)
  expect(e).toBeInstanceOf(Known)
  expect(e.scan).toBe('abc')
})

it('shares a song with its settings but not whose voice it is, and opens it once', async () => {
  const mine: Piece = { ...newPiece('Santo', NEW), tempo: 70, names: { '0:1': 'Cantus' }, mine: '0:1', volumes: { a: 0.2 }, source: 'x/0' }
  let sent: any, asked = 0
  vi.stubGlobal('fetch', async (_: string, init: RequestInit) => {
    if (init.method === 'POST') sent = JSON.parse(init.body as string)
    else asked++
    return new Response(JSON.stringify(init.method === 'POST' ? { id: 'abc' } : { ...sent, settings: { ...sent.settings, id: 'evil', mine: 'z' } }))
  })
  expect(await shareSong(mine)).toBe('abc')
  const id = await openShared('abc')
  const got = (await loadPiece(id))!
  expect(got).toMatchObject({ title: 'Santo', xml: NEW, tempo: 70, names: { '0:1': 'Cantus' }, mine: null, volumes: {}, shared: 'abc', id })
  expect(got.source).toBeUndefined()
  expect(await openShared('abc')).toBe(id)
  expect(asked).toBe(1)
  vi.stubGlobal('fetch', async () => new Response('{"detail":"gone"}', { status: 404 }))
  await expect(openShared('def')).rejects.toThrow('Ask for a new one')
})

it('sets the volumes by the balance, until one is moved by hand', () => {
  const p = { volumes: { b: 0.5 } as Record<string, number>, balance: 'louder' as Piece['balance'], chosen: ['a'], adjusted: undefined as Record<string, number> | undefined }
  const all = () => ['a', 'b', 'c'].map((t) => Math.round(volumeOf(p, t) * 100) / 100)
  expect(all()).toEqual([1.25, 0.15, 0.3])
  p.adjusted = { b: 0.8 }
  expect(all()).toEqual([1.25, 0.8, 0.3])
  p.adjusted = undefined
  p.balance = 'only'
  expect(all()).toEqual([1, 0, 0])
  p.balance = 'without'
  expect(all()).toEqual([0, 0.5, 1])
  p.balance = 'all'
  expect(all()).toEqual([1, 0.5, 1])
  p.balance = 'louder'
  p.chosen = ['a', 'b']
  expect(all()).toEqual([1.25, 0.63, 0.3])
  p.balance = 'only'
  expect(all()).toEqual([1, 0.5, 0])
  p.chosen = []
  expect(all()).toEqual([1, 0.5, 1])
})

it('knows the voice chosen in earlier versions', () => {
  expect(chosenOf({ mine: 'a' })).toEqual(['a'])
  expect(chosenOf({ mine: 'a', chosen: ['a', 'b'] })).toEqual(['a', 'b'])
  expect(chosenOf({ mine: null })).toEqual([])
})
