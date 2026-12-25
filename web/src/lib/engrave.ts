// Draws the score. The renderer is 8 MB, so it is only loaded when a score is opened.
import type { VerovioToolkit } from 'verovio/esm'

let toolkit: Promise<VerovioToolkit> | null = null

export function loadEngraver(): Promise<VerovioToolkit> {
  toolkit ??= Promise.all([import('verovio/wasm'), import('verovio/esm')]).then(async ([wasm, esm]) => new esm.VerovioToolkit(await wasm.default()))
  toolkit.catch(() => (toolkit = null))
  return toolkit
}

export async function engrave(xml: string, width: number, scale: number, transpose: number, words = true): Promise<string[]> {
  const t = await loadEngraver()
  t.setOptions({
    breaks: 'auto', scale, pageWidth: Math.max(100, Math.round((width * 100) / scale)), pageHeight: 60000, adjustPageHeight: true,
    pageMarginLeft: 30, pageMarginRight: 30, pageMarginTop: 40, pageMarginBottom: 40,
    header: 'none', footer: 'none', transpose: transpose ? String(transpose) : '', spacingSystem: 14,
  })
  if (!words) xml = xml.replace(/<lyric[\s>][\s\S]*?<\/lyric>/g, '')
  if (!t.loadData(xml.replace(/<part-name>\s*Voice\s*<\/part-name>/g, '<part-name/>'))) throw new Error('This score could not be drawn.')
  return Array.from({ length: t.getPageCount() }, (_, i) => t.renderToSVG(i + 1))
}

export async function toMidi(xml: string): Promise<Blob> {
  const t = await loadEngraver()
  t.loadData(xml)
  return new Blob([Uint8Array.from(atob(t.renderToMIDI()), (c) => c.charCodeAt(0))], { type: 'audio/midi' })
}
