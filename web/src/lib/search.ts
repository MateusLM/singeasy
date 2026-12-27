// Finds pieces in the shared library by title, composer, booklet, or anything sung or printed on its pages.
import type { Past } from './library'

export interface Hit {
  scan: Past
  n: number // which piece of the scan
  inside: boolean // found only by what is sung or printed in it
}

/** Without accents, capitals and punctuation: "nao" finds "Não". */
export const fold = (s: string) =>
  s.normalize('NFD').replace(/\p{M}/gu, '').toLowerCase().replace(/[^\p{L}\p{N}]+/gu, ' ').trim()

/** Every word that was typed has to begin a word of the piece. The best matches come first: title, then who and where, then the rest. */
export function search(past: Past[], query: string): Hit[] {
  const wanted = fold(query).split(' ').filter(Boolean)
  if (!wanted.length) return []
  const found: (Hit & { rank: number })[] = []
  for (const scan of past)
    for (const [n, p] of scan.pieces.entries()) {
      let text = ''
      const rank = [p.title, `${p.composer ?? ''} ${scan.name}`, `${p.words ?? ''} ${p.printed ?? ''}`].findIndex((more) => {
        text += ` ${fold(more)}`
        return wanted.every((w) => text.includes(` ${w}`))
      })
      if (rank >= 0) found.push({ scan, n, inside: rank === 2, rank })
    }
  return found.sort((a, b) => a.rank - b.rank)
}
