# Sheet Music Downloader & Converter

One project with a MuseScore browser downloader and a sheet-music conversion API:

| You give it | You get |
|---|---|
| a sheet-music **PDF** | **MusicXML** + **MIDI** |
| a **MIDI** file | **MusicXML** |

The project has three parts:

- **`converter/`** – the conversion engine (Python) and its HTTP API, packaged as a Docker image.
  PDFs are read with [Audiveris](https://github.com/Audiveris/audiveris) (optical music recognition),
  then cleaned up: pedal marks misread as staccato or breath marks, lyrics attached to the melody,
  tempo text turned into tempo marks, title/composer/arranger filled in, bars missing a rest padded.
  Audiveris reads each PDF at 300 and 400 dpi and the better reading is kept.
- **`worker/`** – a Cloudflare Worker that is the public API. It checks the API key and passes each
  conversion to the converter running in a [Cloudflare Container](https://developers.cloudflare.com/containers/).
- **`extension/`** – one browser extension with the MuseScore downloader and the PDF/MIDI converter.

Recognition from a PDF is never perfect. The API returns `warnings` for bars it could not make add up;
for anything you will publish or perform from, compare the result with the PDF
(`python converter/pdf2score.py score.pdf` writes a side-by-side check page).

MuseScore media requires an authorization token from the user's active browser session. The extension
continues to acquire that token in the browser; the Worker accepts it per request and does not store it.
Sheet pages are retrieved individually so clients can open them or assemble a PDF.

## API

All API routes use the same Cloudflare Worker. Protected routes need
`Authorization: Bearer <API_KEY>`.

```
GET  /api/v1/health
POST /api/v1/convert/pdf?name=<file>  raw PDF body -> { "name", "musicxml", "midi", "warnings" }
POST /api/v1/convert/midi?name=<file> raw MIDI body -> { "name", "musicxml", "warnings" }
POST /api/v1/media                    JSON body -> image/audio/MIDI binary
```

`/api/v1/media` accepts `{"scoreId":"12345","type":"img","index":0}`. Use `type` `img`, `mp3`, or
`midi`; request each sheet page using its page index. This route returns the media bytes. When the
MuseScore token is missing, it responds with `401` and
`{"code":"MUSESCORE_TOKEN_REQUIRED", ...}` so the calling app can ask the user for their token and
retry with the `X-MuseScore-Token` header. The token must come from the user's active MuseScore
session; the Worker does not store it. The route only fetches media from MuseScore's configured media
hosts.

The older `/health`, `/convert/pdf`, and `/convert/midi` routes remain available. A PDF conversion
takes 1–3 minutes (two recognition passes); a MIDI conversion takes a few seconds. Uploads are
limited to 25 MB.

```sh
curl -X POST "https://<your worker>/api/v1/convert/pdf?name=song.pdf" \
  -H "Authorization: Bearer $API_KEY" --data-binary @song.pdf
```

```sh
curl -X POST "https://<your worker>/api/v1/media" \
  -H "Authorization: Bearer $API_KEY" -H "Content-Type: application/json" \
  -H "X-MuseScore-Token: $MUSESCORE_TOKEN" \
  -d '{"scoreId":"12345","type":"midi","index":0}' \
  --output song.mid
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

Build the combined extension:

```sh
cd extension
npm ci
npm run build
```

In `chrome://extensions`, enable **Developer mode**, choose **Load unpacked**, and select
`extension/dist`. On a MuseScore score page, the extension offers **Open Sheet**, **Download Sheet**,
**Download Audio**, and **Download Midi**. **Convert PDF / MIDI** opens a separate converter page that
accepts local PDF or MIDI files. Under **Settings**, enter the Worker address and API key; the extension
will ask permission to connect to that API origin.

The API handles MuseScore media retrieval and PDF/MIDI conversion. Browser-only page detection and
session token acquisition remain in the extension.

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
cd extension && npm ci && npm run build                                        # Combined extension build
```

## Licences

The downloader extension retains its MIT license in `extension/LICENSE`. Audiveris is AGPL-3.0; the
container image runs it unmodified. Only download or convert music you have the right to copy.
