"""python -m unittest discover -s converter/tests

The PDF test runs Audiveris and only runs when SAMPLE_PDF points at a score
(the sample scores are not kept in the repo).
"""
import base64, json, os, sys, tempfile, threading, unittest, urllib.error, urllib.request
import xml.etree.ElementTree as ET
from http.server import ThreadingHTTPServer

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
import midi2xml, pdf2score, server
from music21 import converter, note, stream, tempo


def make_midi(path):
    s = stream.Score(); p = stream.Part()
    p.append(tempo.MetronomeMark(number=90))
    for name, ql in [('E5', 1), ('D5', 1), ('C5', 0.5), ('B4', 0.5), ('A4', 1), ('G4', 4)]:
        p.append(note.Note(name, quarterLength=ql))
    s.insert(0, p); s.write('midi', fp=path)
    return ['E5', 'D5', 'C5', 'B4', 'A4', 'G4']


class Cleanup(unittest.TestCase):
    def test_syllables(self):
        self.assertEqual(pdf2score.syllables('be - Shaa she—Me — Iech'),
                         [('be', 'begin'), ('Shaa', 'end'), ('she', 'begin'), ('Me', 'middle'), ('lech', 'end')])

    def test_pad_bar_missing_rest(self):
        root = ET.fromstring('''<score-partwise><part id="P1">
          <measure number="1"><attributes><divisions>2</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
            <note><rest/><duration>8</duration><voice>1</voice><staff>1</staff></note></measure>
          <measure number="2"><note><pitch><step>E</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><staff>1</staff></note></measure>
        </part></score-partwise>''')
        self.assertEqual(pdf2score.bad_bars(root), ['2'])
        pdf2score.pad_bars(root)
        self.assertEqual(pdf2score.bad_bars(root), [])
        self.assertEqual(root.find('.//measure[@number="2"]/note[2]/type').text, 'half')

    def test_tempo_text(self):
        root = ET.fromstring('<score-partwise><part id="P1"><measure number="1"><direction placement="above">'
                             '<direction-type><words>J=1OO con moto</words></direction-type></direction></measure></part></score-partwise>')
        pdf2score.tempo_marks(root)
        self.assertEqual(root.find('.//per-minute').text, '100')
        self.assertEqual(root.find('.//sound').get('tempo'), '100')
        self.assertEqual(root.find('.//words').text, 'con moto')

    def test_ped_dot_is_not_staccato(self):
        root = ET.fromstring('''<score-partwise><part id="P1"><measure number="1">
          <direction><direction-type><pedal type="start"/></direction-type><staff>2</staff></direction>
          <note><pitch><step>A</step><octave>2</octave></pitch><duration>1</duration><staff>2</staff>
            <notations><articulations><staccato/></articulations></notations></note></measure></part></score-partwise>''')
        pdf2score.remove_artifacts(root)
        self.assertIsNone(root.find('.//staccato'))
        self.assertIsNone(root.find('.//notations'))


class Midi(unittest.TestCase):
    def test_midi_to_musicxml(self):
        with tempfile.TemporaryDirectory() as tmp:
            want = make_midi(os.path.join(tmp, 'a.mid'))
            midi2xml.midi_to_musicxml(os.path.join(tmp, 'a.mid'), os.path.join(tmp, 'a.musicxml'))
            got = [n.nameWithOctave for n in converter.parse(os.path.join(tmp, 'a.musicxml')).recurse().notes]
            self.assertEqual(got, want)


class Server(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = ThreadingHTTPServer(('127.0.0.1', 0), server.Handler)
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()
        cls.base = f'http://127.0.0.1:{cls.httpd.server_port}'

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()

    def post(self, path, body):
        try:
            with urllib.request.urlopen(urllib.request.Request(self.base + path, data=body, method='POST'), timeout=600) as r:
                return r.status, json.load(r)
        except urllib.error.HTTPError as e:
            return e.code, json.load(e)

    def test_health(self):
        with urllib.request.urlopen(self.base + '/health') as r:
            self.assertEqual(json.load(r), {'ok': True})

    def test_rejects_wrong_file_type(self):
        self.assertEqual(self.post('/convert/pdf', b'not a pdf')[0], 415)
        self.assertEqual(self.post('/convert/midi', b'%PDF-1.4')[0], 415)

    def test_midi_endpoint(self):
        with tempfile.TemporaryDirectory() as tmp:
            make_midi(os.path.join(tmp, 'a.mid'))
            status, r = self.post('/convert/midi?name=My%20Song.mid', server.read(os.path.join(tmp, 'a.mid')))
        self.assertEqual(status, 200)
        self.assertEqual(r['name'], 'My Song')
        self.assertIn('<score-partwise', r['musicxml'])

    @unittest.skipUnless(os.environ.get('SAMPLE_PDF'), 'set SAMPLE_PDF to a score PDF to run Audiveris')
    def test_pdf_endpoint(self):
        status, r = self.post('/convert/pdf?name=sample', server.read(os.environ['SAMPLE_PDF']))
        self.assertEqual(status, 200, r)
        self.assertEqual(r['warnings'], [])
        self.assertTrue(base64.b64decode(r['midi']).startswith(b'MThd'))
        self.assertEqual(pdf2score.bad_bars(ET.fromstring(r['musicxml'].split('\n', 2)[2].encode())), [])


if __name__ == '__main__':
    unittest.main()
