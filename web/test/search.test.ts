import { expect, it } from 'vitest'
import type { Past } from '../src/lib/library'
import { fold, search } from '../src/lib/search'

const piece = (title: string, words = '', composer = '') => ({ title, pages: [0], words, composer })
const past: Past[] = [
  { id: 'a', name: 'Missa do Galo', created: 2, pages: 3, pieces: [piece('Não me direis, Maria', 'gloria menino'), piece('2. Gloria', 'paz'), piece('Lullaby', 'clear in the darkness', 'John Rutter')] },
  { id: 'b', name: '', created: 1, pages: 1, pieces: [{ ...piece('Santo'), printed: 'arr david willcocks' }] },
]
const titles = (q: string) => search(past, q).map((h) => h.scan.pieces[h.n].title)

it('ignores accents, capitals and punctuation', () => {
  expect(fold('  É Natal! (Jingle Bells)')).toBe('e natal jingle bells')
  expect(titles('NAO me')).toEqual(['Não me direis, Maria'])
})
it('puts titles before words', () => {
  expect(titles('gloria')).toEqual(['2. Gloria', 'Não me direis, Maria'])
  expect(search(past, 'gloria').map((h) => h.inside)).toEqual([false, true])
})
it('finds by composer, booklet and words, also mixed', () => {
  expect(titles('rutter')).toEqual(['Lullaby'])
  expect(titles('galo')).toHaveLength(3)
  expect(titles('lullaby dark')).toEqual(['Lullaby'])
  expect(titles('willcocks')).toEqual(['Santo'])
})
it('needs every word, from its beginning', () => {
  expect(titles('santo gloria')).toEqual([])
  expect(titles('anto')).toEqual([])
  expect(titles(' ! ')).toEqual([])
})
