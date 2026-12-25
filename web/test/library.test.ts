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
import { again, listPieces, loadPiece, look, newPiece, refresh, savePages, savePiece, version, type Past } from '../src/lib/library'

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
  await expect(again((await loadPiece(id))!)).rejects.toThrow('isn’t in the scan history')
})
