"""HTTP API around pdf2score and midi2xml (runs inside the container).

POST /convert/pdf?name=<file name>   body: PDF bytes
     -> {"name", "musicxml": <text>, "midi": <base64>, "warnings": [...]}
POST /convert/midi?name=<file name>  body: MIDI bytes
     -> {"name", "musicxml": <text>, "warnings": []}
GET  /health

Authentication is done by the Cloudflare Worker in front of this; the
container itself has no public address.  Run locally: python server.py [port]
"""
import base64, json, os, re, sys, tempfile, threading, traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import midi2xml, pdf2score


def write(path, data):
    with open(path, 'wb') as f: f.write(data)

def read(path):
    with open(path, 'rb') as f: return f.read()

MAX_BYTES = int(os.environ.get('MAX_UPLOAD_MB', '25')) * 1024 * 1024
omr_lock = threading.Lock()  # Audiveris uses most of the container's memory: one PDF at a time


class HttpError(Exception):
    def __init__(self, status, message):
        super().__init__(message); self.status = status


def safe_name(name, default):
    base = re.sub(r'[^\w\- .()]+', '_', os.path.splitext(os.path.basename(name or ''))[0]).strip(' .')
    return base[:120] or default


def convert_pdf(body, name):
    with omr_lock, tempfile.TemporaryDirectory() as tmp:
        pdf = os.path.join(tmp, name + '.pdf')
        write(pdf, body)
        try:
            r = pdf2score.convert_pdf(pdf, tmp, check_page=False)
        except pdf2score.OmrError as e:
            raise HttpError(422, 'Could not read music from this PDF. ' + str(e)[-500:])
        return {'name': name, 'musicxml': read(r['musicxml']).decode('utf-8'),
                'midi': base64.b64encode(read(r['midi'])).decode(), 'warnings': r['warnings']}


def convert_midi(body, name):
    with tempfile.TemporaryDirectory() as tmp:
        mid, xml = os.path.join(tmp, 'in.mid'), os.path.join(tmp, 'out.musicxml')
        write(mid, body)
        midi2xml.midi_to_musicxml(mid, xml)
        return {'name': name, 'musicxml': read(xml).decode('utf-8'), 'warnings': []}


ROUTES = {'/convert/pdf': (b'%PDF', 'PDF', 'score', convert_pdf),
          '/convert/midi': (b'MThd', 'MIDI file', 'song', convert_midi)}


class Handler(BaseHTTPRequestHandler):
    def end_headers(self):
        # lets the extension talk to a converter running on your own computer (the Worker does this in production)
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Access-Control-Allow-Headers', 'Authorization, Content-Type')
        super().end_headers()

    def do_OPTIONS(self):
        self.send_response(204); self.end_headers()

    def send_json(self, status, obj):
        data = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json'); self.send_header('Content-Length', str(len(data)))
        self.end_headers(); self.wfile.write(data)

    def do_GET(self):
        if urlparse(self.path).path == '/health': self.send_json(200, {'ok': True})
        else: self.send_json(404, {'error': 'not found'})

    def do_POST(self):
        url = urlparse(self.path)
        try:
            if url.path not in ROUTES: raise HttpError(404, 'not found')
            magic, kind, default, fn = ROUTES[url.path]
            size = int(self.headers.get('Content-Length') or 0)
            if size > MAX_BYTES: raise HttpError(413, f'{kind} is larger than {MAX_BYTES // 1024 // 1024} MB')
            body = self.rfile.read(size)
            if not body.startswith(magic): raise HttpError(415, f'that file is not a {kind}')
            name = safe_name(parse_qs(url.query).get('name', [''])[0], default)
            self.send_json(200, fn(body, name))
        except HttpError as e:
            self.send_json(e.status, {'error': str(e)})
        except Exception:
            traceback.print_exc()
            self.send_json(500, {'error': 'conversion failed'})


if __name__ == '__main__':
    port = int(sys.argv[1] if len(sys.argv) > 1 else os.environ.get('PORT', 8080))
    print('listening on', port, flush=True)
    ThreadingHTTPServer(('0.0.0.0', port), Handler).serve_forever()
