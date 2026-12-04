"""Generate labelled DIP ICs (0.3 in row spacing) as Fritzing parts: fzp + breadboard/schematic/PCB SVGs.

Fritzing's own generic ICs ("mystery part", generic IC) are drawn at run time, so there are no SVG files for
fzgen to read. These are ordinary parts that fzgen packs into every .fzz that uses them. Files go to
fzgen.GENERATED (fzgen/<id>.fzp, svg/fzgen/<view>/<id>_<view>.svg), like headers.py.

    from dips import make_dip
    fzp = make_dip('NE555', ['GND', 'TRIG', 'OUT', 'RESET', 'CTRL', 'THR', 'DIS', 'VCC'])

Pin numbering is the real top view: notch on the left, pin 1 bottom left, counting anticlockwise (bottom row
1..N/2 left to right, top row N/2+1..N right to left). On a breadboard the bottom row goes in row E and the top
row in row F, straddling the centre channel.
"""
import hashlib
import html
import time

try:
    from . import fzgen          # installed: fritzing_mcp.fzgen
except ImportError:
    import fzgen                 # repo checkout: tools/fzgen on sys.path

P = 100            # SVG units are thousandths of an inch: 0.1 in pin pitch
ROW = 300          # 0.3 in between the two rows of pins


def _id(chip, labels):
    h = hashlib.sha1(('|'.join(labels) + '#' + chip).encode('utf-8')).hexdigest()[:8]
    return f'fzgen_dip{len(labels)}_{h}'


def _pin_xy(i, n):
    """Centre of pin i (0-based) in the breadboard/PCB views (thousandths of an inch)."""
    half = n // 2
    if i < half:                                     # bottom row, pin 1 at the left
        return 50 + i * P, 50 + ROW
    return 50 + (n - 1 - i) * P, 50                  # top row, counting back from the right


def _breadboard(chip, n):
    half = n // 2
    w, h = half * P, ROW + 100
    parts = []
    for i in range(n):
        x, y = _pin_xy(i, n)
        # short silver legs; the connector element is the leg end that sits in the hole
        parts.append(f'  <rect id="connector{i}pin" x="{x - 18}" y="{y - 20}" width="36" height="40" fill="#b5b5b5"/>')
    parts.append(f'  <rect x="0" y="75" width="{w}" height="{h - 150}" rx="12" fill="#2b2b2b"/>')
    parts.append(f'  <path d="M0,{h / 2 - 40} A40,40 0 0 1 0,{h / 2 + 40} Z" fill="#555555"/>')      # notch
    parts.append(f'  <circle cx="45" cy="{h - 120}" r="16" fill="#555555"/>')                          # pin-1 dot
    size = max(40, min(80, int((w - 100) / max(1, len(chip)) * 1.6)))
    parts.append(f'  <text x="{w / 2:.0f}" y="{h / 2 + size * 0.35:.0f}" font-family="Droid Sans" '
                 f'font-size="{size}" text-anchor="middle" fill="#e8e8e8">{html.escape(chip)}</text>')
    body = '\n'.join(parts)
    return (f'<?xml version="1.0" encoding="UTF-8"?>\n'
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{w / 1000:.3f}in" height="{h / 1000:.3f}in" '
            f'viewBox="0 0 {w} {h}">\n <g id="breadboard">\n{body}\n </g>\n</svg>\n')


def _schematic(chip, labels):
    n, half = len(labels), len(labels) // 2
    pin_len = 300
    longest = max(len(s) for s in labels)
    box_w = max(600, (2 * longest * 62 + 200) // 100 * 100)
    w = 2 * pin_len + box_w
    h = (half + 1) * P + P                            # extra row under the box for the chip name
    parts = [f'  <rect x="{pin_len}" y="50" width="{box_w}" height="{half * P}" fill="none" stroke="#000000" '
             f'stroke-width="10"/>']
    for k in range(half):
        y = (k + 1) * P
        for i, left in ((k, True), (n - 1 - k, False)):
            x1, x2 = (0, pin_len) if left else (w - pin_len, w)
            tx = 0 if left else w - 0.1                 # terminal: the outer end of the pin
            parts.append(f'  <line id="connector{i}pin" x1="{x1}" y1="{y}" x2="{x2}" y2="{y}" stroke="#555555" '
                         f'stroke-width="10"/>')
            parts.append(f'  <rect id="connector{i}terminal" x="{tx}" y="{y - 5}" width="0.1" height="10" fill="none"/>')
            parts.append(f'  <text x="{(x1 + x2) // 2}" y="{y - 18}" font-family="Droid Sans" font-size="50" '
                         f'text-anchor="middle" fill="#555555">{i + 1}</text>')
            lx, anchor = (pin_len + 40, 'start') if left else (w - pin_len - 40, 'end')
            parts.append(f'  <text x="{lx}" y="{y + 25}" font-family="Droid Sans" font-size="70" '
                         f'text-anchor="{anchor}" fill="#000000">{html.escape(labels[i])}</text>')
    parts.append(f'  <text x="{w / 2:.0f}" y="{(half + 1) * P + 40}" font-family="Droid Sans" font-size="70" '
                 f'text-anchor="middle" fill="#000000">{html.escape(chip)}</text>')
    body = '\n'.join(parts)
    return (f'<?xml version="1.0" encoding="UTF-8"?>\n'
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{w / 1000:.3f}in" height="{h / 1000:.3f}in" '
            f'viewBox="0 0 {w} {h}">\n <g id="schematic">\n{body}\n </g>\n</svg>\n')


def _pcb(n):
    half = n // 2
    w, h = half * P, ROW + 100
    pads = []
    for i in range(n):
        x, y = _pin_xy(i, n)
        if i == 0:   # square pad for pin 1
            pads.append(f'    <rect id="connector{i}pin" x="{x - 31.5}" y="{y - 31.5}" width="63" height="63" '
                        f'stroke="rgb(255, 191, 0)" stroke-width="25" fill="none"/>')
        else:        # 0.088 in pad, 0.038 in drill
            pads.append(f'    <circle id="connector{i}pin" cx="{x}" cy="{y}" r="31.5" stroke="rgb(255, 191, 0)" '
                        f'stroke-width="25" fill="none"/>')
    pads = '\n'.join(pads)
    return (f'<?xml version="1.0" encoding="UTF-8"?>\n'
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{w / 1000:.3f}in" height="{h / 1000:.3f}in" '
            f'viewBox="0 0 {w} {h}">\n'
            f' <g id="silkscreen">\n  <rect x="5" y="100" width="{w - 10}" height="{h - 200}" fill="none" '
            f'stroke="#ffffff" stroke-width="10"/>\n </g>\n <g id="copper1">\n  <g id="copper0">\n{pads}\n  </g>\n'
            f' </g>\n</svg>\n')


def _fzp(mid, chip, labels, title):
    n = len(labels)
    conns = []
    for i, label in enumerate(labels):
        lab = html.escape(label, quote=True)
        conns.append(f'''  <connector id="connector{i}" name="{lab}" type="male">
   <description>pin {i + 1}: {lab}</description>
   <views>
    <breadboardView><p layer="breadboard" svgId="connector{i}pin"/></breadboardView>
    <schematicView><p layer="schematic" svgId="connector{i}pin" terminalId="connector{i}terminal"/></schematicView>
    <pcbView><p layer="copper0" svgId="connector{i}pin"/><p layer="copper1" svgId="connector{i}pin"/></pcbView>
   </views>
  </connector>''')
    joined = html.escape(', '.join(f'{i + 1} {s}' for i, s in enumerate(labels)), quote=True)
    return f'''<?xml version="1.0" encoding="UTF-8"?>
<module moduleId="{mid}" fritzingVersion="1.0.8">
 <version>1</version>
 <author>fzgen (Fritzing MCP)</author>
 <title>{html.escape(title)}</title>
 <label>U</label>
 <date>{time.strftime('%Y-%m-%d')}</date>
 <tags><tag>ic</tag><tag>dip</tag><tag>fzgen</tag></tags>
 <properties>
  <property name="family">Generic DIP IC (fzgen)</property>
  <property name="package">DIP{n} [THT]</property>
  <property name="chip label">{html.escape(chip)}</property>
  <property name="pins">{n}</property>
  <property name="pin labels">{joined}</property>
 </properties>
 <description>{html.escape(chip)}: {n}-pin DIP, 0.3 in rows, labelled pins ({joined}). Generated by fzgen.</description>
 <views>
  <iconView><layers image="breadboard/{mid}_breadboard.svg"><layer layerId="icon"/></layers></iconView>
  <breadboardView><layers image="breadboard/{mid}_breadboard.svg"><layer layerId="breadboard"/></layers></breadboardView>
  <schematicView><layers image="schematic/{mid}_schematic.svg"><layer layerId="schematic"/></layers></schematicView>
  <pcbView><layers image="pcb/{mid}_pcb.svg"><layer layerId="copper0"/><layer layerId="silkscreen"/><layer layerId="copper1"/></layers></pcbView>
 </views>
 <connectors>
{chr(10).join(conns)}
 </connectors>
</module>
'''


def make_dip(chip, labels=None, pins=0, title=''):
    """Write (once) an N-pin DIP part labelled `chip` (e.g. "NE555") whose pins carry `labels` (pin 1 first);
    without labels, `pins` sets the count and pins are named pin1..pinN. Returns the .fzp file name."""
    chip = str(chip).strip()
    if not chip:
        raise ValueError('chip needs a name, e.g. "NE555"')
    if labels:
        labels = [str(s).strip() for s in labels]
        if any(not s for s in labels):
            raise ValueError('every pin needs a label (or leave labels out and give pins=N)')
    else:
        labels = [f'pin{i + 1}' for i in range(int(pins or 0))]
    n = len(labels)
    if n < 4 or n > 64 or n % 2:
        raise ValueError(f'a DIP needs an even number of pins from 4 to 64 (got {n})')
    title = title or f'{chip} (DIP{n})'
    mid = _id(chip, labels)
    root = fzgen.GENERATED
    files = {
        root / 'fzgen' / f'{mid}.fzp': _fzp(mid, chip, labels, title),
        root / 'svg' / 'fzgen' / 'breadboard' / f'{mid}_breadboard.svg': _breadboard(chip, n),
        root / 'svg' / 'fzgen' / 'schematic' / f'{mid}_schematic.svg': _schematic(chip, labels),
        root / 'svg' / 'fzgen' / 'pcb' / f'{mid}_pcb.svg': _pcb(n),
    }
    for path, text in files.items():
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding='utf-8', newline='\n')
    return f'{mid}.fzp'
