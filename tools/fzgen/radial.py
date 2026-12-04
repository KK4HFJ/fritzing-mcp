"""Generate a radial PTC resettable fuse (polyfuse) as a Fritzing part: a yellow disc standing on two legs, the
way it looks on a breadboard (SparkFun's PTC shows a green PCB footprint instead). Pins connector0 / connector1,
named "1" / "2" like SparkFun's part, so it is a drop-in replacement.

    from radial import make_ptc
    fzp = make_ptc('1.1A')         # marking printed on the disc
"""
import hashlib
import html
import time

try:
    from . import fzgen          # installed: fritzing_mcp.fzgen
except ImportError:
    import fzgen                 # repo checkout: tools/fzgen on sys.path

P = 100   # thousandths of an inch


def _id(label, pitch):
    h = hashlib.sha1(f'{label}#{pitch}'.encode('utf-8')).hexdigest()[:8]
    return f'fzgen_ptc_{h}'


def _breadboard(label, pitch):
    span = pitch * P
    w = max(span + 100, 300)
    x0, x1 = (w - span) / 2, (w + span) / 2               # pin centres
    h = 520
    body_w, body_h = min(w - 10, 290), 300
    cx = w / 2
    size = 70 if len(label) <= 4 else max(40, int(280 / len(label)))
    return f'''<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="{w / 1000:.3f}in" height="{h / 1000:.3f}in" viewBox="0 0 {w} {h}">
 <g id="breadboard">
  <path d="M{x0},{h - 50} L{x0},{body_h - 20} M{x1},{h - 50} L{x1},{body_h - 20}" stroke="#9a9a9a" stroke-width="22"
        stroke-linecap="round" fill="none"/>
  <rect x="{cx - body_w / 2}" y="5" width="{body_w}" height="{body_h}" rx="{body_w / 2}" ry="{body_h / 2.2}"
        fill="#f2b705" stroke="#b88a00" stroke-width="8"/>
  <path d="M{cx - body_w / 2 + 40},{body_h - 70} Q{cx},{body_h + 10} {cx + body_w / 2 - 40},{body_h - 70}"
        fill="none" stroke="#d99f00" stroke-width="10"/>
  <text x="{cx}" y="{body_h / 2 + size * 0.35:.0f}" font-family="Droid Sans" font-size="{size}"
        text-anchor="middle" fill="#3a2a00">{html.escape(label)}</text>
  <rect id="connector0pin" x="{x0 - 18}" y="{h - 70}" width="36" height="40" fill="#9a9a9a"/>
  <rect id="connector1pin" x="{x1 - 18}" y="{h - 70}" width="36" height="40" fill="#9a9a9a"/>
 </g>
</svg>
'''


def _schematic(label):
    # 0.6 in long, pins on the 0.1 in grid at y = 0.1 in; standard PTC symbol: box with a bent diagonal
    return f'''<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="0.6in" height="0.3in" viewBox="0 0 600 300">
 <g id="schematic">
  <line id="connector0pin" x1="0" y1="200" x2="150" y2="200" stroke="#555555" stroke-width="10"/>
  <rect id="connector0terminal" x="0" y="195" width="0.1" height="10" fill="none"/>
  <line id="connector1pin" x1="450" y1="200" x2="600" y2="200" stroke="#555555" stroke-width="10"/>
  <rect id="connector1terminal" x="599.9" y="195" width="0.1" height="10" fill="none"/>
  <rect x="150" y="160" width="300" height="80" fill="none" stroke="#000000" stroke-width="10"/>
  <path d="M120,280 L170,280 L430,120" fill="none" stroke="#000000" stroke-width="8"/>
  <text x="300" y="100" font-family="Droid Sans" font-size="60" text-anchor="middle"
        fill="#000000">{html.escape(label)}</text>
 </g>
</svg>
'''


def _pcb(pitch):
    span = pitch * P
    w, h = span + 100, 100
    pads = '\n'.join(
        (f'    <rect id="connector{i}pin" x="{x - 31.5}" y="18.5" width="63" height="63" stroke="rgb(255, 191, 0)" '
         f'stroke-width="25" fill="none"/>') if i == 0 else
        (f'    <circle id="connector{i}pin" cx="{x}" cy="50" r="31.5" stroke="rgb(255, 191, 0)" stroke-width="25" '
         f'fill="none"/>')
        for i, x in enumerate((50, 50 + span)))
    return f'''<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="{w / 1000:.3f}in" height="{h / 1000:.3f}in" viewBox="0 0 {w} {h}">
 <g id="silkscreen">
  <rect x="5" y="5" width="{w - 10}" height="{h - 10}" rx="45" fill="none" stroke="#ffffff" stroke-width="8"/>
 </g>
 <g id="copper1">
  <g id="copper0">
{pads}
  </g>
 </g>
</svg>
'''


def _fzp(mid, label, pitch):
    conns = []
    for i in range(2):
        conns.append(f'''  <connector id="connector{i}" name="{i + 1}" type="male">
   <description>lead {i + 1}</description>
   <views>
    <breadboardView><p layer="breadboard" svgId="connector{i}pin"/></breadboardView>
    <schematicView><p layer="schematic" svgId="connector{i}pin" terminalId="connector{i}terminal"/></schematicView>
    <pcbView><p layer="copper0" svgId="connector{i}pin"/><p layer="copper1" svgId="connector{i}pin"/></pcbView>
   </views>
  </connector>''')
    lab = html.escape(label)
    return f'''<?xml version="1.0" encoding="UTF-8"?>
<module moduleId="{mid}" fritzingVersion="1.0.8">
 <version>1</version>
 <author>fzgen (Fritzing MCP)</author>
 <title>PTC resettable fuse {lab} (radial)</title>
 <label>F</label>
 <date>{time.strftime('%Y-%m-%d')}</date>
 <tags><tag>fuse</tag><tag>ptc</tag><tag>polyfuse</tag><tag>resettable</tag><tag>fzgen</tag><tag>standing</tag></tags>
 <properties>
  <property name="family">Fuse (Resettable)</property>
  <property name="package">radial, {pitch / 10:.1f} in pitch [THT]</property>
  <property name="marking">{lab}</property>
 </properties>
 <description>Radial PTC resettable fuse (polyfuse), marked {lab}, leads {pitch / 10:.1f} in apart. Generated by fzgen.</description>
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


def make_ptc(label='PTC', pitch=2):
    """Write (once) a radial PTC fuse part marked `label` with leads `pitch` holes apart (2 = 0.2 in).
    Returns the .fzp file name."""
    label = str(label or 'PTC').strip()[:10]
    pitch = int(pitch)
    if pitch < 1 or pitch > 5:
        raise ValueError(f'pitch is in 0.1 in holes, 1 to 5 (got {pitch})')
    mid = _id(label, pitch)
    root = fzgen.GENERATED
    files = {
        root / 'fzgen' / f'{mid}.fzp': _fzp(mid, label, pitch),
        root / 'svg' / 'fzgen' / 'breadboard' / f'{mid}_breadboard.svg': _breadboard(label, pitch),
        root / 'svg' / 'fzgen' / 'schematic' / f'{mid}_schematic.svg': _schematic(label),
        root / 'svg' / 'fzgen' / 'pcb' / f'{mid}_pcb.svg': _pcb(pitch),
    }
    for path, text in files.items():
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding='utf-8', newline='\n')
    return f'{mid}.fzp'
