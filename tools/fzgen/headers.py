"""Generate labelled 0.1 in pin headers as Fritzing parts (fzp + breadboard/schematic/PCB SVGs).

Fritzing's own pin headers are made inside Fritzing at run time (no SVG files to read), and they can't carry
signal names. These are ordinary parts: fzgen packs them into every .fzz that uses them, so the sketch opens in
any Fritzing. Files go to fzgen.GENERATED (fzgen/<id>.fzp, svg/fzgen/<view>/<id>_<view>.svg).

    from headers import make_header
    fzp = make_header(['GND', '3V3', 'SDA', 'SCL', 'OFF1'], title='Controller header')   # -> 'fzgen_header_...fzp'
"""
import hashlib
import html
import time

try:
    from . import fzgen          # installed: fritzing_mcp.fzgen
except ImportError:
    import fzgen                 # repo checkout: tools/fzgen on sys.path

PITCH = 100          # SVG units are thousandths of an inch: 0.1 in pitch


def _id(labels, title):
    h = hashlib.sha1(('|'.join(labels) + '#' + title).encode('utf-8')).hexdigest()[:8]
    return f'fzgen_header_1x{len(labels)}_{h}'


def _breadboard(n):
    w = n * PITCH
    pins = '\n'.join(
        f'  <rect id="connector{i}pin" x="{i * PITCH + 30}" y="30" width="40" height="40" fill="#b8a46a"/>'
        for i in range(n))
    return (f'<?xml version="1.0" encoding="UTF-8"?>\n'
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{n * 0.1:.3f}in" height="0.1in" viewBox="0 0 {w} 100">\n'
            f' <g id="breadboard">\n  <rect x="0" y="0" width="{w}" height="100" fill="#3c3c3c"/>\n{pins}\n </g>\n</svg>\n')


def _module_breadboard(labels, name, pins_edge):
    """A small breakout board: green PCB with its name on it and one row of labelled 0.1 in pins along the
    bottom (or top) edge, so wires leave towards the breadboard."""
    n = len(labels)
    # wide enough for the pins and for the name in rows of ~22 characters; pins centred along the edge
    w = max(n * PITCH + 200, min(1100, 45 * len(name) + 120))
    w = int(round(w / PITCH)) * PITCH                     # keep the pins on the 0.1 in grid
    words, rows, cur = name.split(), [], ''
    max_chars = max(8, (w - 80) // 45)
    for word in words:
        if len(cur) + len(word) + 1 > max_chars and cur:
            rows.append(cur)
            cur = word
        else:
            cur = f'{cur} {word}'.strip()
    rows.append(cur)
    label_len = max(len(s) for s in labels) * 30 + 40     # rotated pin labels, 45-unit font
    h = 80 + len(rows) * 85 + 60 + label_len + 90
    h = int(-(-h // PITCH)) * PITCH
    pin_y = h - 80 if pins_edge == 'bottom' else 80
    lab_y = pin_y - 70 if pins_edge == 'bottom' else pin_y + 70 + label_len - 40
    name_y = 110 if pins_edge == 'bottom' else h - 60 - (len(rows) - 1) * 85
    x0 = (w - n * PITCH) // 2                             # left edge of the pin row
    lines = [f'  <rect x="0" y="0" width="{w}" height="{h}" rx="30" fill="#1f7a34"/>']
    for k, row in enumerate(rows):
        lines.append(f'  <text x="{w / 2:.0f}" y="{name_y + k * 85}" font-family="Droid Sans" font-size="75" '
                     f'text-anchor="middle" fill="#ffffff">{html.escape(row)}</text>')
    for i, label in enumerate(labels):
        cx = x0 + i * PITCH + 50
        lines.append(f'  <rect id="connector{i}pin" x="{cx - 20}" y="{pin_y - 20}" width="40" height="40" '
                     f'fill="#b8a46a"/>')
        lines.append(f'  <text x="0" y="0" font-family="Droid Sans" font-size="45" fill="#ffffff" '
                     f'transform="translate({cx + 15},{lab_y}) rotate(-90)">{html.escape(label)}</text>')
    body = '\n'.join(lines)
    return (f'<?xml version="1.0" encoding="UTF-8"?>\n'
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{w / 1000:.3f}in" height="{h / 1000:.3f}in" '
            f'viewBox="0 0 {w} {h}">\n <g id="breadboard">\n{body}\n </g>\n</svg>\n')


def _schematic(labels):
    n = len(labels)
    pin_len = 300
    box_w = max(500, (max(len(s) for s in labels) * 62 + 160) // 100 * 100)
    w, h = pin_len + box_w, (n + 1) * PITCH
    parts = [f'  <rect x="{pin_len}" y="50" width="{box_w}" height="{h - 100}" fill="none" stroke="#000000" '
             f'stroke-width="10"/>']
    for i, label in enumerate(labels):
        y = (i + 1) * PITCH
        parts.append(f'  <line id="connector{i}pin" x1="0" y1="{y}" x2="{pin_len}" y2="{y}" stroke="#555555" '
                     f'stroke-width="10"/>')
        # terminal = where a schematic wire attaches: the outer end of the pin, on the 0.1 in grid
        parts.append(f'  <rect id="connector{i}terminal" x="0" y="{y - 5}" width="0.1" height="10" fill="none"/>')
        parts.append(f'  <text x="{pin_len // 2}" y="{y - 18}" font-family="Droid Sans" font-size="50" '
                     f'text-anchor="middle" fill="#555555">{i + 1}</text>')
        parts.append(f'  <text x="{pin_len + 40}" y="{y + 25}" font-family="Droid Sans" font-size="70" '
                     f'fill="#000000">{html.escape(label)}</text>')
    body = '\n'.join(parts)
    return (f'<?xml version="1.0" encoding="UTF-8"?>\n'
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{w / 1000:.3f}in" height="{h / 1000:.3f}in" '
            f'viewBox="0 0 {w} {h}">\n <g id="schematic">\n{body}\n </g>\n</svg>\n')


def _pcb(n):
    w = n * PITCH
    # THT pad: ring of radius 31.5 with 25 stroke -> 0.088 in pad, 0.038 in drill (fits 0.1 in header pins)
    pads = '\n'.join(f'    <circle id="connector{i}pin" cx="{i * PITCH + 50}" cy="50" r="31.5" '
                     f'stroke="rgb(255, 191, 0)" stroke-width="25" fill="none"/>' for i in range(n))
    return (f'<?xml version="1.0" encoding="UTF-8"?>\n'
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{n * 0.1:.3f}in" height="0.1in" viewBox="0 0 {w} 100">\n'
            f' <g id="silkscreen">\n  <rect x="5" y="5" width="{w - 10}" height="90" fill="none" stroke="#ffffff" '
            f'stroke-width="10"/>\n </g>\n <g id="copper1">\n  <g id="copper0">\n{pads}\n  </g>\n </g>\n</svg>\n')


def _fzp(mid, labels, title):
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
    joined = html.escape(', '.join(labels), quote=True)
    return f'''<?xml version="1.0" encoding="UTF-8"?>
<module moduleId="{mid}" fritzingVersion="1.0.8">
 <version>1</version>
 <author>fzgen (Fritzing MCP)</author>
 <title>{html.escape(title)}</title>
 <label>J</label>
 <date>{time.strftime('%Y-%m-%d')}</date>
 <tags><tag>header</tag><tag>fzgen</tag></tags>
 <properties>
  <property name="family">Labelled pin header (fzgen)</property>
  <property name="pins">{n}</property>
  <property name="pitch">0.1in (2.54mm)</property>
  <property name="pin labels">{joined}</property>
 </properties>
 <description>1 x {n} 0.1 in male pin header with labelled pins ({joined}). Generated by fzgen.</description>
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


def make_header(labels, title='', module='', pins_edge='bottom'):
    """Write (once) a 1 x len(labels) header part whose pins carry these names; return its .fzp file name.
    With `module` (e.g. "USB-A out, to the ESP32 under test") the breadboard view is a small breakout board with
    that name printed on it and the labelled pins along its bottom edge (pins_edge='top' to flip)."""
    labels = [str(s).strip() for s in labels]
    if not labels or any(not s for s in labels):
        raise ValueError('every pin needs a label')
    # repeated labels (GND at both ends) are fine: refer to those pins by connector id (connector0 = pin 1)
    if pins_edge not in ('bottom', 'top'):
        raise ValueError("pins_edge must be 'bottom' or 'top'")
    title = title or module or f'Header 1x{len(labels)}: ' + ', '.join(labels)
    mid = _id(labels, f'{title}|{module}|{pins_edge}')
    root = fzgen.GENERATED
    bb = _module_breadboard(labels, module, pins_edge) if module else _breadboard(len(labels))
    files = {
        root / 'fzgen' / f'{mid}.fzp': _fzp(mid, labels, title),
        root / 'svg' / 'fzgen' / 'breadboard' / f'{mid}_breadboard.svg': bb,
        root / 'svg' / 'fzgen' / 'schematic' / f'{mid}_schematic.svg': _schematic(labels),
        root / 'svg' / 'fzgen' / 'pcb' / f'{mid}_pcb.svg': _pcb(len(labels)),
    }
    for path, text in files.items():
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding='utf-8', newline='\n')
    return f'{mid}.fzp'
