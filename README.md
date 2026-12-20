# Sheet Music Converter

Turn sheet music you have into editable files:

| You give it | You get |
|---|---|
| a sheet-music **PDF** | **MusicXML** + **MIDI** |
| a **MIDI** file | **MusicXML** |

Three pieces:

- **`converter/`** – the conversion engine (Python) and its HTTP API, packaged as a Docker image.
  PDFs are read with [Audiveris](https://github.com/Audiveris/audiveris) (optical music recognition),
  then cleaned up: pedal marks misread as staccato or breath marks, lyrics attached to the melody,
  tempo text turned into tempo marks, title/composer/arranger filled in, bars missing a rest padded.
  Audiveris reads each PDF at 300 and 400 dpi and the better reading is kept.
- **`worker/`** – a Cloudflare Worker that is the public API. It checks the API key and passes each
  conversion to the converter running in a [Cloudflare Container](https://developers.cloudflare.com/containers/).
- **`extension/`** – a Chrome/Edge extension: click its icon, drop in a PDF or MIDI, and the converted
  files download.

Recognition from a PDF is never perfect. The API returns `warnings` for bars it could not make add up;
for anything you will publish or perform from, compare the result with the PDF
(`python converter/pdf2score.py score.pdf` writes a side-by-side check page).

## API

All `/convert` calls need `Authorization: Bearer <API_KEY>`. Send the file as the raw request body.

```
POST /convert/pdf?name=<file name>    -> { "name", "musicxml": "<xml text>", "midi": "<base64>", "warnings": [] }
POST /convert/midi?name=<file name>   -> { "name", "musicxml": "<xml text>", "warnings": [] }
GET  /health                          -> { "ok": true }
```

A PDF takes 1–3 minutes (two recognition passes); a MIDI a few seconds. Uploads are limited to 25 MB.

```sh
curl -X POST "https://<your worker>/convert/pdf?name=song.pdf" \
  -H "Authorization: Bearer $API_KEY" --data-binary @song.pdf
```

## Deploy to Cloudflare

Needs a Cloudflare account with Containers enabled (Workers Paid plan) and Docker running locally,
because `wrangler deploy` builds the converter image.

```sh
cd worker
npm install
npx wrangler login
npx wrangler secret put API_KEY      # choose a long random key; the API refuses all calls without one
npx wrangler deploy
```

The converter runs in `standard-1` containers (½ vCPU, 4 GiB): Audiveris needs about 3 GB while
reading a PDF. Containers sleep when idle, so the first call after a quiet spell waits a few
seconds for one to start.

## Use the extension

1. Open `chrome://extensions`, turn on **Developer mode**, click **Load unpacked**, pick the `extension` folder.
2. Click the extension's icon. Under **Settings** enter your Worker address and API key.
3. Drop in a PDF or MIDI.

## Run without Cloudflare

On your own computer (Windows, macOS or Linux):

1. Install [Audiveris](https://github.com/Audiveris/audiveris/releases) (Windows: `winget install audiveris.org.Audiveris`).
2. Give it English OCR data, used for lyrics, titles and tempo text: download
   [`eng.traineddata`](https://github.com/tesseract-ocr/tessdata/raw/main/eng.traineddata) into Audiveris's
   `tessdata` folder (Windows: `%APPDATA%\AudiverisLtd\audiveris\config\tessdata`,
   Linux: `~/.config/AudiverisLtd/audiveris/tessdata`). Without it, text comes out as junk symbols.
3. `pip install -r converter/requirements.txt`, plus `pip install verovio pymupdf` for the check page.

Then either use the command line:

```sh
python converter/pdf2score.py song.pdf        # -> song.musicxml, song.mid, song-omr/check.html
python converter/midi2xml.py song.mid         # -> song.musicxml
```

or run the API locally and point the extension at `http://localhost:8080` (any API key):

```sh
cd converter && python server.py 8080
```

Or run the same container Cloudflare runs: `docker build -t smc converter && docker run -p 8080:8080 smc`.
Set `AUDIVERIS` if Audiveris is installed somewhere other than the default place.

## Tests

```sh
python -m unittest discover -s converter/tests
SAMPLE_PDF=/path/to/score.pdf python -m unittest discover -s converter/tests   # also runs Audiveris end to end
cd worker && npm install && npm run check                                       # Worker type-check
```

## Licences

Audiveris is AGPL-3.0; the container image runs it unmodified. Only convert music you have the right to copy.
