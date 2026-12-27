# Singeasy

Singing is easy once you can hear your part. Photograph a choir score, or open a PDF, and Singeasy plays it:
your own voice louder, on its own, or left out so that you can sing it.

- **Listen:** tap a note to hear it, anywhere else to hear the chord, and go on chord by chord.
- **Voices:** choose one or more, and hear them louder, alone or left out. The volumes follow.
- **Repeat:** mark bars on the score itself, starting slowly and getting faster each time.
- **View:** only your own line, with the names of the notes (C D E or Dó Ré Mi).
- **Sing:** the microphone shows whether you are in tune, and which bars to repeat. Nothing is recorded or sent.

**Shared library:** every score that somebody reads is there for the whole choir, to play or to download as a PDF. Search it by
title, composer, or any words that are sung or printed on the pages; accents and capitals don't matter.

**One song for anybody:** Share makes a link to a single song. Whoever has it can listen without the choir's code, and gets nothing else.

## Run it

    ./start.sh               # this computer and phones on the same Wi-Fi
    ./start.sh --only-here   # this computer only

It needs [uv](https://docs.astral.sh/uv/) and Node 22. The first start downloads the reading models.

## How it works

| Path | What |
|---|---|
| `server/reader.py` | Turns photos and PDF pages into MusicXML with [homr](https://github.com/liebharc/homr), several pages at once. |
| `server/join.py` | Joins the pages. Choir scores hide silent staves, so parts are matched by clef and type, and hidden ones get rests. |
| `server/handwriting.py` | Pages written by hand: reads each staff five times, takes what most readings agree on, and finds the clefs, key and beats from the whole page. |
| `server/app.py` | Uploads, progress and results; also serves the website. The files sent are deleted after an hour at most; the pages and the PDF stay in the library. |
| `server/history.py` | The shared library: what was scanned, as plain files in `~/.local/share/singeasy/history` (or `SINGEASY_HISTORY`), for all devices. |
| `server/shares.py` | The songs shared with a link, in `shared` beside the history. |
| `web/src/lib/search.ts` | Searches the library, in the browser. |
| `web/src/lib/score.ts` | The music: which voice sings what, repeats, ties, fermatas, bars that don't add up, corrections. |
| `web/src/lib/player.ts` | Plays it in the browser with recordings of single singers, a choir and instruments. |
| `web/src/lib/pitch.ts` | Hears which note is being sung. |
| `web/src/ScoreView.svelte` | The score, the highlighter, the cursor and the controls. [Verovio](https://www.verovio.org) draws the notes. |

Pieces are kept in the browser of the device that opened them, with the corrections made there. The reader keeps
every scan in the shared library, from where any device can take a copy. The same files sent twice are read once.

## The website and the reader apart

`./publish.sh` puts the website on GitHub Pages. The reader can't run there: it stays on a computer of yours and is
shared through [Tailscale](https://tailscale.com): with you by your account, and with the choir by a code.

1. `~/.config/singeasy/reader.env`: `SINGEASY_OWNER`, your Tailscale account, which needs no code and is the only one that can
   delete; `SINGEASY_CODE`, the code of the choir (long and random; without it only the owner gets in); and `SINGEASY_SITES`,
   the address of the website, as in `https://someone.github.io`.
2. `server/singeasy-reader.service` keeps it running on a Linux computer, on port 8094 of that computer only. That matters:
   the reader believes what Tailscale's proxy says about the visitor. After changing the server's code, restart it with
   `systemctl --user restart singeasy-reader`.
3. `tailscale funnel --bg --https=10000 http://127.0.0.1:8094` opens it to the internet, for whoever has the code.
   For your own devices only, use `tailscale serve` instead. `tailscale funnel --https=10000 off` closes it again.
4. `~/.config/singeasy/site.env`: `VITE_READER=https://your-computer.your-tailnet.ts.net:10000`, built into the website by
   `./publish.sh`.

Invite the choir with a link: `https://someone.github.io/singeasy/#code=THE-CODE`. To shut somebody out, change the code, restart
the reader and send a new link.

## Tests

    npm --prefix web test && npm --prefix web run check
    cd server && .venv/bin/python -m pytest
    uv run --with pytest,numpy,pedalboard,pyworld,scipy,soundfile,"setuptools<81" --python 3.12 --no-project pytest tools/tests
    uvx ruff check && uvx ruff format --check

## Not read yet

Handwriting is read much less well than print: always check it against the paper.
Crescendo hairpins, pedal marks and most tempo markings are not taken from photos and PDFs.
They are shown and played, except pedal and hairpins, when a MusicXML file has them.

## Licences

homr is AGPL-3.0, Verovio LGPL-3.0. The singers, alone and as a choir, are made by `tools/soloists.py` from recordings in
[VocalSet](https://zenodo.org/records/1203819) by Julia Wilkins, Prem Seetharaman, Alison Wahl and Bryan Pardo ([CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)),
changed in pitch, length and vibrato. The organ, strings and flute
are recordings of the [Sonatina Symphonic Orchestra](https://github.com/peastman/sso) (Mattias Westlund and others, Creative Commons
Sampling Plus 1.0), prepared by `tools/sounds.py`; piano and harpsichord come from FluidR3 (MIT), by midi-js-soundfonts.
The example is a chorale by J. S. Bach from the music21 corpus.
