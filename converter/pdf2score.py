"""pdf2score.py  score.pdf  [outdir]

Sheet-music PDF -> MusicXML + MIDI (+ a side-by-side check page).

1. Audiveris (optical music recognition) reads the PDF at 300 and 400 dpi; the
   run with fewer bars whose beats don't add up is kept.
2. Known Audiveris mistakes on printed piano music are cleaned up:
   - the period of "Ped." read as a staccato dot; pedal marks read as breath marks
   - lyrics exported as loose text -> real lyrics attached to the melody notes;
     bars where the kept run missed the lyrics borrow them from the other run
   - tempo text ("J=1OO con moto") -> metronome mark; tempo marks missed by the
     kept run are borrowed from the other run
   - bar numbers / stray syllables exported as page text -> dropped; title,
     composer and arranger filled in from the title block
   - bars missing a rest at the end -> padded with rests
3. Writes <name>.musicxml, <name>.mid and <name>-omr/check.html (PDF next to the result).

Needs: Audiveris with English OCR data (see README), pip install -r requirements.txt,
and for the check page also pip install verovio pymupdf.
"""
import copy, os, re, subprocess, sys, zipfile
import xml.etree.ElementTree as ET
from fractions import Fraction

AUDIVERIS = os.environ.get('AUDIVERIS', r'C:\Program Files\Audiveris\Audiveris.exe' if os.name == 'nt' else '/opt/audiveris/bin/Audiveris')
DPIS = (300, 400)


# ---------- OMR ----------
class OmrError(RuntimeError):
    pass

def run_audiveris(pdf, workdir, dpi, warnings):
    out = os.path.join(workdir, f'omr{dpi}')
    cmd = [AUDIVERIS, '-batch', '-export', '-constant', f'org.audiveris.omr.image.ImageLoading.pdfResolution={dpi}',
           '-output', out, '--', pdf]
    log = subprocess.run(cmd, capture_output=True, text=True, errors='replace')
    if 'No installed OCR languages' in log.stdout + log.stderr:
        warnings.add('Audiveris has no OCR language data; lyrics and text will be missing or wrong.')
    mxl = [os.path.join(out, f) for f in os.listdir(out) if f.endswith('.mxl')] if os.path.isdir(out) else []
    if not mxl:
        raise OmrError(f'Audiveris produced no MusicXML at {dpi} dpi:\n' + (log.stdout + log.stderr)[-3000:])
    # shortcut: multi-movement books export several .mxl; only the first is used
    with zipfile.ZipFile(sorted(mxl)[0]) as z:
        name = next(n for n in z.namelist() if n.endswith('.xml') and not n.startswith('META-INF'))
        return ET.fromstring(z.read(name))


# ---------- helpers ----------
def txt(el, path, default=None):
    x = el.find(path)
    return x.text if x is not None and x.text is not None else default

def measures(root):
    return root.findall('./part/measure')

def voice_layout(root):
    """Yield (part, measure, {voice: [notes]}, voice_lengths, expected_length) with time-signature tracking."""
    for part in root.findall('./part'):
        div, beats, btype = 1, 4, 4
        for m in part.findall('measure'):
            a = m.find('attributes')
            if a is not None:
                div = int(txt(a, 'divisions', div)); beats = int(txt(a, 'time/beats', beats)); btype = int(txt(a, 'time/beat-type', btype))
            voices, length = {}, {}
            for n in m.findall('note'):
                if n.find('grace') is not None: continue
                v = (txt(n, 'staff', '1'), txt(n, 'voice', '1'))
                voices.setdefault(v, []).append(n)
                if n.find('chord') is None: length[v] = length.get(v, 0) + int(txt(n, 'duration', 0))
            yield part, m, voices, length, div * beats * 4 // btype, div

def bad_bars(root):
    """Bars (after the first, which may be a pickup) where a voice doesn't fill the time signature."""
    return sorted({m.get('number') for _, m, _, ln, exp, _ in voice_layout(root)
                   if m.get('number') != '1' and any(v != exp for v in ln.values())})

def drop(parent_of, el):
    parent_of[el].remove(el)

def parents(root):
    return {c: p for p in root.iter() for c in p}


# ---------- cleanup steps ----------
def remove_artifacts(root):
    par = parents(root)
    for b in root.iter('breath-mark'): drop(par, b)
    for m in measures(root):
        ped_staff = set()
        for el in list(m):
            if el.tag == 'direction' and el.find('.//pedal[@type="start"]') is not None:
                ped_staff.add(txt(el, 'staff', '1'))
            elif el.tag == 'note' and txt(el, 'staff', '1') in ped_staff:
                st = txt(el, 'staff', '1'); ped_staff.discard(st)
                for s in el.iter('staccato'):  # the "." of "Ped." printed under the note
                    drop(par, s)
    for tag in ('articulations', 'notations'):  # remove now-empty containers
        for e in [e for e in root.iter(tag) if len(e) == 0]: drop(par, e)

TEMPO_RE = re.compile(r'^\s*[J♩lI|]?\s*=\s*([0-9OoIl]{2,3})\b\s*(.*)$')

def tempo_marks(root):
    """Turn OCR'd tempo text into metronome marks and add playback tempo."""
    for d in root.iter('direction'):
        for dt in d.findall('direction-type'):
            met, w = dt.find('metronome'), dt.find('words')
            if met is not None:  # Audiveris sometimes puts the text into <per-minute>
                pm = met.find('per-minute'); mm = re.match(r'\s*(\d+)\s*(.*)', pm.text or '')
                if mm:
                    pm.text = mm.group(1)
                    if mm.group(2): ET.SubElement(ET.SubElement(d, 'direction-type'), 'words').text = mm.group(2)
                    bpm = mm.group(1)
                else: continue
            elif w is not None and (mm := TEMPO_RE.match(w.text or '')):
                bpm = mm.group(1).translate(str.maketrans('OoIl', '0011'))
                dt.remove(w); met = ET.SubElement(dt, 'metronome')
                ET.SubElement(met, 'beat-unit').text = 'quarter'; ET.SubElement(met, 'per-minute').text = bpm
                if mm.group(2): ET.SubElement(ET.SubElement(d, 'direction-type'), 'words').text = mm.group(2)
            else: continue
            d[:] = [c for c in d if c.tag == 'direction-type'] + [c for c in d if c.tag not in ('direction-type', 'sound')]
            ET.SubElement(d, 'sound', tempo=bpm)
            d.set('placement', 'above')
            break

def borrow_tempos(root, other):
    """Copy tempo marks found only in the other OMR run (same bar number)."""
    have = {m.get('number') for m in measures(root) if m.find('.//metronome') is not None}
    mine = {m.get('number'): m for m in measures(root)}
    for m in measures(other):
        n = m.get('number')
        if n in have or n not in mine: continue
        for d in m.findall('direction'):
            if d.find('.//metronome') is not None:
                tgt = mine[n]; first = next(i for i, c in enumerate(tgt) if c.tag in ('note', 'direction', 'backup'))
                tgt.insert(first, copy.deepcopy(d))

def syllables(text):
    """'ab-cd ef' -> [('ab','begin'),('cd','end'),('ef','single')]"""
    toks = [t for t in re.split(r'(\s*[-—–]+\s*|\s+)', text.strip()) if t]
    out, joined_before = [], False
    for i, t in enumerate(toks):
        if re.fullmatch(r'\s*[-—–]+\s*|\s+', t): continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ''
        joined_after = bool(re.search(r'[-—–]', nxt))
        if joined_before and t[:1] == 'I' and t[1:2].islower(): t = 'l' + t[1:]  # OCR: l read as I mid-word
        out.append((t, {(0, 0): 'single', (0, 1): 'begin', (1, 1): 'middle', (1, 0): 'end'}[(joined_before, joined_after)]))
        joined_before = joined_after
    return out

def add_lyric(n, ly):
    # schema order: lyric goes after notations, before play/listen
    idx = max([j + 1 for j, c in enumerate(n) if c.tag in ('notations', 'lyric', 'staff', 'beam', 'stem', 'type', 'dot', 'accidental', 'time-modification', 'notehead')] or [len(n)])
    n.insert(idx, ly)

def melody(m):
    return [n for n in m.findall('note') if txt(n, 'staff', '1') == '1' and n.find('rest') is None and n.find('chord') is None]

def pitch(n):
    return (txt(n, 'pitch/step'), txt(n, 'pitch/alter', '0'), txt(n, 'pitch/octave'))

def borrow_lyrics(root, other):
    """Bars where this run read no lyrics but the other run did, on the same melody notes."""
    theirs = {m.get('number'): m for m in measures(other)}
    for m in measures(root):
        o = theirs.get(m.get('number')); mine = melody(m)
        if o is None or any(n.find('lyric') is not None for n in mine): continue
        if [pitch(n) for n in mine] != [pitch(n) for n in melody(o)]: continue
        for a, b in zip(mine, melody(o)):
            for ly in b.findall('lyric'): add_lyric(a, copy.deepcopy(ly))

def drop_garbled_tempo_text(root):
    """OCR leftovers like 'leOO con moto' next to a recognised tempo mark ending in the same words."""
    par = parents(root)
    for m in measures(root):
        tails = [w.text.strip() for d in m.findall('direction') if d.find('.//metronome') is not None
                 for w in d.findall('direction-type/words') if w.text and w.text.strip()]
        for d in m.findall('direction'):
            w = d.find('direction-type/words')
            if (d.find('.//metronome') is None and w is not None and w.text
                    and any(w.text.strip() != t and w.text.strip().endswith(t) for t in tails)):
                drop(par, d)

def lyrics_from_words(root):
    """Lyric lines that Audiveris exported as text below staff 1 -> <lyric> on the next melody notes."""
    par = parents(root)
    for part in root.findall('./part'):
        seq = []  # document order of staff-1 lyric candidates and lyric text directions
        for m in part.findall('measure'):
            for el in m:
                if el.tag == 'note' and txt(el, 'staff', '1') == '1':
                    seq.append(('note', el))
                elif el.tag == 'direction' and el.get('placement') == 'below' and txt(el, 'staff', '1') == '1':
                    w = el.find('direction-type/words')
                    if (w is not None and len(el.findall('direction-type')) == 1 and w.get('font-style') != 'italic'
                            and not TEMPO_RE.match(w.text or '') and re.search(r'[A-Za-z]', w.text or '')):
                        seq.append(('words', el))
        for i, (kind, el) in enumerate(seq):
            if kind != 'words': continue
            sylls = syllables(el.find('direction-type/words').text)
            targets = [n for k, n in seq[i + 1:] if k == 'note' and n.find('rest') is None and n.find('chord') is None
                       and n.find('tie[@type="stop"]') is None and n.find('lyric') is None and n.find('grace') is None]
            for (s, syl), n in zip(sylls, targets):
                ly = ET.Element('lyric', number='1')
                ET.SubElement(ly, 'syllabic').text = syl; ET.SubElement(ly, 'text').text = s
                add_lyric(n, ly)
            drop(par, el)

def credits_and_title(root):
    cw = [(c, c.find('credit-words')) for c in root.findall('credit') if c.find('credit-words') is not None]
    if not cw: return
    top = max(float(w.get('default-y', 0)) for _, w in cw)
    for c, w in cw:  # keep the title block only; the rest is bar numbers / stray lyric syllables
        if float(w.get('default-y', 0)) < top - 150 or not re.search(r'[A-Za-z]{2}', w.text or ''):
            root.remove(c)
    kept = [w for c, w in cw if c in list(root)]
    title = max(kept, key=lambda w: float(w.get('font-size', 0))).text.strip()
    composer = next((re.sub(r'^by\s+', '', w.text.strip()) for w in kept if re.match(r'\s*by\s', w.text)), None)
    arranger = next((re.sub(r'^.*?by\s+', '', w.text.strip()) for w in kept if re.match(r'\s*arr', w.text, re.I)), None)
    work = root.find('work')
    if work is None:
        work = ET.Element('work'); root.insert(0, work)
    (work.find('work-title') if work.find('work-title') is not None else ET.SubElement(work, 'work-title')).text = title
    ident = root.find('identification')
    if ident is None:
        ident = ET.Element('identification'); root.insert(list(root).index(work) + 1, ident)
    for role, name in (('composer', composer), ('arranger', arranger)):
        if name and ident.find(f'creator[@type="{role}"]') is None:
            cr = ET.Element('creator', type=role); cr.text = name; ident.insert(0, cr)

NOTE_TYPES = [(Fraction(4), 'whole', 0), (Fraction(3), 'half', 1), (Fraction(2), 'half', 0), (Fraction(3, 2), 'quarter', 1),
              (Fraction(1), 'quarter', 0), (Fraction(3, 4), 'eighth', 1), (Fraction(1, 2), 'eighth', 0), (Fraction(1, 4), '16th', 0),
              (Fraction(1, 8), '32nd', 0)]

def pad_bars(root):
    for _, m, voices, length, exp, div in voice_layout(root):
        if m.get('number') == '1': continue  # may be a pickup bar
        for v, notes in voices.items():
            gap = Fraction(exp - length[v], div)
            pos = list(m).index(notes[-1]) + 1
            while gap > 0:
                ql, typ, dots = next(t for t in NOTE_TYPES if t[0] <= gap)
                r = ET.Element('note'); ET.SubElement(r, 'rest')
                ET.SubElement(r, 'duration').text = str(int(ql * div)); ET.SubElement(r, 'voice').text = v[1]
                ET.SubElement(r, 'type').text = typ
                for _ in range(dots): ET.SubElement(r, 'dot')
                ET.SubElement(r, 'staff').text = v[0]
                m.insert(pos, r); pos += 1; gap -= ql


# ---------- outputs ----------
def write_midi(xml_path, mid_path):
    from music21 import converter, bar
    s = converter.parse(xml_path)
    try:
        s = s.expandRepeats()
    except Exception:  # unbalanced repeats (e.g. one page of a longer piece): play straight through
        for m in s.recurse().getElementsByClass('Measure'):
            if isinstance(m.leftBarline, bar.Repeat): m.leftBarline = None
            if isinstance(m.rightBarline, bar.Repeat): m.rightBarline = None
    s.write('midi', fp=mid_path)

def write_check_page(pdf, xml_path, html_path):
    import pymupdf, verovio
    base = os.path.splitext(html_path)[0]
    pdf_imgs = []
    for i, page in enumerate(pymupdf.open(pdf)):
        f = f'{base}-pdf{i + 1}.png'; page.get_pixmap(dpi=110).save(f); pdf_imgs.append(os.path.basename(f))
    tk = verovio.toolkit()
    tk.setOptions({'pageWidth': 2100, 'pageHeight': 2970, 'scale': 40, 'breaks': 'encoded', 'footer': 'none', 'svgViewBox': True})
    tk.loadFile(xml_path)
    svgs = []
    for i in range(1, tk.getPageCount() + 1):
        f = f'{base}-xml{i}.svg'; open(f, 'w', encoding='utf-8').write(tk.renderToSVG(i)); svgs.append(os.path.basename(f))
    v = int(os.path.getmtime(xml_path))  # cache-buster: browsers keep old images on re-runs
    rows = ''.join(f'<tr><td>{f"<img src=\'{a}?{v}\'>" if a else ""}</td><td>{f"<img src=\'{b}?{v}\'>" if b else ""}</td></tr>'
                   for a, b in zip(pdf_imgs + [''] * len(svgs), svgs + [''] * len(pdf_imgs)) if a or b)
    open(html_path, 'w', encoding='utf-8').write(
        '<!DOCTYPE html><meta charset="utf-8"><style>td{width:50%;vertical-align:top;border:1px solid #ccc}img{width:100%}</style>'
        f'<table><tr><th>PDF</th><th>MusicXML (re-rendered)</th></tr>{rows}</table>')


def convert_pdf(pdf, outdir, check_page=True):
    """Returns {'musicxml': path, 'midi': path, 'check_page': path|None, 'dpi': kept run, 'warnings': [...]}"""
    pdf, outdir = os.path.abspath(pdf), os.path.abspath(outdir)
    name = os.path.splitext(os.path.basename(pdf))[0]
    work = os.path.join(outdir, name + '-omr'); os.makedirs(work, exist_ok=True)
    warnings = set()

    runs = {dpi: run_audiveris(pdf, work, dpi, warnings) for dpi in DPIS}
    for r in runs.values(): tempo_marks(r); lyrics_from_words(r)
    best = min(DPIS, key=lambda d: len(bad_bars(runs[d])))
    root = runs[best]
    for d in DPIS:
        if d != best: borrow_tempos(root, runs[d]); borrow_lyrics(root, runs[d])
    drop_garbled_tempo_text(root); remove_artifacts(root); credits_and_title(root); pad_bars(root)
    if bad_bars(root):
        warnings.add('Bars whose beats still do not add up: ' + ', '.join(bad_bars(root)))

    xml_path = os.path.join(outdir, name + '.musicxml')
    ET.indent(root)
    with open(xml_path, 'wb') as f:
        f.write(b'<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE score-partwise PUBLIC "-//Recordare//DTD MusicXML 4.0 Partwise//EN" '
                b'"http://www.musicxml.org/dtds/partwise.dtd">\n' + ET.tostring(root, encoding='utf-8'))
    mid_path = os.path.join(outdir, name + '.mid')
    write_midi(xml_path, mid_path)
    check = None
    if check_page:
        check = os.path.join(work, 'check.html'); write_check_page(pdf, xml_path, check)
    return {'musicxml': xml_path, 'midi': mid_path, 'check_page': check, 'dpi': best, 'warnings': sorted(warnings)}


def main():
    if len(sys.argv) < 2: sys.exit(__doc__)
    r = convert_pdf(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else os.path.dirname(os.path.abspath(sys.argv[1])))
    for w in r['warnings']: print('WARNING:', w)
    print('wrote', r['musicxml'], '\n     ', r['midi'], '\n      check page:', r['check_page'])


if __name__ == '__main__':
    main()
