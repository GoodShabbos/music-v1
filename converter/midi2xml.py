"""midi2xml.py  song.mid  [out.musicxml]

MIDI -> MusicXML. Note timings are snapped to a 16th/triplet grid; tempo,
time and key signatures come from the MIDI. A MIDI has no dynamics, slurs,
fingering or pedal text, so the score has notes and rhythm only.
"""
import os, sys
from music21 import converter, instrument, layout, stream


def midi_to_musicxml(midi_path, xml_path):
    s = converter.parse(midi_path, quantizePost=True, quarterLengthDivisors=(4, 3))
    parts = list(s.parts)
    # two-track piano files (right hand / left hand) -> one grand staff
    if len(parts) == 2 and all(isinstance(p.getInstrument(returnDefault=True), (instrument.Piano, instrument.Instrument)) for p in parts):
        s.insert(0, layout.StaffGroup(parts, symbol='brace', barTogether=True, name='Piano'))
    title = os.path.splitext(os.path.basename(midi_path))[0]
    if s.metadata is None:
        from music21 import metadata
        s.metadata = metadata.Metadata()
    s.metadata.title = s.metadata.title or title
    s.write('musicxml', fp=xml_path)
    return xml_path


if __name__ == '__main__':
    if len(sys.argv) < 2: sys.exit(__doc__)
    src = sys.argv[1]
    print('wrote', midi_to_musicxml(src, sys.argv[2] if len(sys.argv) > 2 else os.path.splitext(src)[0] + '.musicxml'))
