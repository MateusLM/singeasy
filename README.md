# Singeasy

Singing is easy once you can hear your part. Photograph a choir score, or open a PDF, and Singeasy plays it:
your own voice louder, on its own, or left out so that you can sing it.

## Run it

    ./start.sh               # this computer and phones on the same Wi-Fi
    ./start.sh --only-here   # this computer only

It needs [uv](https://docs.astral.sh/uv/) and Node 22. The first start downloads the reading models.

## How it works

| Path | What |
|---|---|
| `server/reader.py` | Turns photos and PDF pages into MusicXML with [homr](https://github.com/liebharc/homr), several pages at once. |
| `server/join.py` | Joins the pages. Choir scores hide silent staves, so parts are matched by clef and type, and hidden ones get rests. |
| `server/app.py` | Uploads, progress and results; also serves the website. The files sent are deleted after an hour at most; the pages stay in the history. |
| `server/history.py` | What was scanned, as plain files in `~/.local/share/singeasy/history` (or `SINGEASY_HISTORY`), for all devices. |
| `web/src/lib/score.ts` | The music: which voice sings what, repeats, ties, fermatas, bars that don't add up, corrections. |
| `web/src/lib/player.ts` | Plays it in the browser with sampled voices and piano. |
| `web/src/ScoreView.svelte` | The score, the highlighter, the cursor and the controls. [Verovio](https://www.verovio.org) draws the notes. |

Pieces are kept in the browser of the device that opened them, with the corrections made there. The reader keeps
every scan in its history, from where any device can take a copy.

## The website and the reader apart

`./publish.sh` puts the website on GitHub Pages. The reader has to run elsewhere, with these settings:

- `SINGEASY_SITES`: the addresses of the websites that may use it, as in `https://someone.github.io`
- `SINGEASY_KEY`: a secret, so that not everybody can use it

Then write `https://address-of-the-reader/?key=secret` in the website, under "Where pages are read", or open
`https://website/#reader=` followed by that address, URL-encoded: it asks before using it.

`server/singeasy-reader.service` keeps the reader running on a Linux computer, on port 8094 of that computer only.
Put the two settings in `~/.config/singeasy/reader.env`. After changing the server's code, restart it:
`systemctl --user restart singeasy-reader`.

## Tests

    npm --prefix web test && npm --prefix web run check
    cd server && .venv/bin/python -m pytest

## Not read yet

Words under the notes, crescendo hairpins, pedal marks and most tempo markings are not taken from photos and PDFs.
They are shown and played, except pedal and hairpins, when a MusicXML file has them.

## Licences

homr is AGPL-3.0, Verovio LGPL-3.0. The sounds come from FluidR3 (MIT), prepared by midi-js-soundfonts.
The example is a chorale by J. S. Bach from the music21 corpus.
