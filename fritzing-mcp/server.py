"""Fritzing MCP server (proof of concept, 2026-12-03).

Lets Claude build Fritzing breadboard sketches step by step and have Fritzing itself draw them:
  search_parts / part_info        find parts in the Fritzing parts library and see their pins
  create_sketch / add_part / add_wire / remove / show_sketch / list_sketches   edit a sketch (stored as YAML)
  render                          write the .fzz (via tools/fzgen) and export PNGs with Fritzing's own -svg

Sketches live in <this folder>/sketches/<name>/<name>.yaml; the YAML is the source of truth and uses the same
format as tools/fzgen and tools/bbviz. Run: python server.py (stdio).

Environment:
  FRITZING_EXE    default C:\\Program Files\\Fritzing\\Fritzing.exe
  FRITZING_PARTS  default <Fritzing install>\\fritzing-parts
  FRITZING_SKETCHES  default <this folder>\\sketches
"""
import json
import os
import re
import subprocess
import sys
from functools import lru_cache
from pathlib import Path

import yaml
from lxml import etree
from mcp.server.mcpserver import Image, MCPServer

HERE = Path(__file__).resolve().parent
TOOLS = HERE.parent / 'tools'
FRITZING_EXE = Path(os.environ.get('FRITZING_EXE', r'C:\Program Files\Fritzing\Fritzing.exe'))
PARTS = Path(os.environ.get('FRITZING_PARTS', FRITZING_EXE.parent / 'fritzing-parts'))
SKETCHES = Path(os.environ.get('FRITZING_SKETCHES', HERE / 'sketches'))
os.environ['FRITZING_PARTS'] = str(PARTS)

sys.path.insert(0, str(TOOLS / 'fzgen'))
import fzgen  # noqa: E402
import headers  # noqa: E402
import dips  # noqa: E402
import radial  # noqa: E402
import kicad_import  # noqa: E402

fzgen.PARTS = PARTS
_RealPart = fzgen.Part


@lru_cache(maxsize=256)
def _part(fzp_name):
    return _RealPart(fzp_name)


fzgen.Part = _part          # cache parsed parts (breadboard SVGs are slow to parse)

WIRE_COLORS = sorted(fzgen.WIRE_COLORS)
mcp = MCPServer('fritzing', instructions=(
    'Build Fritzing breadboard sketches. Typical flow: search_parts → part_info (pin names) → create_sketch → '
    'add_part (pin into a hole) → add_wire → show_sketch (check nets) → render (look at the images). '
    'Holes on the default Half_breadboard_v2 are named like 20J (column 1-30, row A-J; row J is the top row, '
    'A-E and F-J are the two 5-hole strips per column); rails are W/X (bottom) and Y/Z (top), e.g. 25Z. '
    'Rotate parts with add_part(rotate=90/180/270). DIP chips straddle the centre channel with pin rows in E and F. '
    'For a readable schematic, place symbols with place_schematic (pin on a 0.1 in grid point, rotate/flip). '
    'Parts beside the board (USB connectors, power, a microcontroller on jumpers) go in with place_offboard; '
    'make_header makes a labelled pin header for a connector to an undrawn board. '
    'Rails are Y (+, red line) and Z (−, blue line) on top; W/X at the bottom.'))


# ---------------------------------------------------------------- parts index

def _index_path():
    return HERE / 'cache' / 'parts_index.json'


def _build_index():
    files = [f for folder in fzgen.PART_FOLDERS if folder != 'fzgen' for f in sorted((PARTS / folder).glob('*.fzp'))]
    stamp = max((f.stat().st_mtime for f in files), default=0)
    p = _index_path()
    if p.exists():
        data = json.loads(p.read_text(encoding='utf-8'))
        if data.get('stamp') == stamp and data.get('parts_dir') == str(PARTS):
            return data['parts']
    parts = []
    for f in files:
        try:
            root = etree.parse(str(f)).getroot()
        except etree.XMLSyntaxError:
            continue
        props = {pr.get('name', '').lower(): (pr.text or '').strip() for pr in root.iter('property')}
        bb = root.find('.//breadboardView/layers')
        if bb is None:
            continue                                   # no breadboard image: not placeable here
        conns = [(c.get('id'), c.get('name')) for c in root.iter('connector')]
        parts.append({
            'fzp': f.name, 'folder': f.parent.name, 'moduleId': root.get('moduleId'), 'title': (root.findtext('title') or '').strip(),
            'family': props.get('family', ''), 'package': props.get('package', ''),
            'props': {k: v for k, v in props.items() if k not in ('family', 'package') and v and len(v) < 60},
            'tags': [t.text for t in root.iter('tag') if t.text],
            'pins': len(conns),
            'pin_names': [n for _, n in conns[:12]],
        })
    p.parent.mkdir(exist_ok=True)
    p.write_text(json.dumps({'stamp': stamp, 'parts_dir': str(PARTS), 'parts': parts}), encoding='utf-8')
    return parts


@lru_cache(maxsize=1)
def _index():
    return _build_index()


@mcp.tool()
def search_parts(query: str, limit: int = 12) -> str:
    """Search the Fritzing parts library (core, contrib and user parts). Words are matched against title, family, package, tags,
    properties and file name; more matching words rank higher. Returns fzp file names to use with add_part.
    Examples: "resistor", "n-channel fet to220", "led 5mm red", "half breadboard", "esp32"."""
    words = [w for w in re.split(r'\s+', query.lower().strip()) if w]
    pn_lines = []
    for w in words:
        key, e = _pn_lookup(w)
        if key and len(_pn_norm(w)) >= 4:
            pn_lines.append(_pn_report(key, e))
    pn_text = ('\n'.join(pn_lines) + '\n\n') if pn_lines else ''
    scored = []
    for p in _index():
        hay_title = p['title'].lower()
        hay = ' '.join([hay_title, p['family'].lower(), p['package'].lower(), p['fzp'].lower(),
                        ' '.join(t.lower() for t in p['tags']), ' '.join(f'{k} {v}'.lower() for k, v in p['props'].items())])
        hits = sum(1 for w in words if w in hay)
        if not hits:
            continue
        score = hits * 10 + sum(3 for w in words if w in hay_title) - (2 if 'obsolete' in p['fzp'].lower() else 0)
        scored.append((score, -len(p['title']), p))
    scored.sort(key=lambda s: (s[0], s[1]), reverse=True)
    if not scored:
        return pn_text + f'No parts match "{query}". Try fewer or more general words.'
    lines = []
    for _, _, p in scored[:limit]:
        extra = ', '.join(x for x in (p['family'], p['package']) if x)
        where = '' if p.get('folder', 'core') == 'core' else f"  [{p['folder']}]"
        lines.append(f"{p['fzp']}  |  {p['title']}  |  {extra}  |  {p['pins']} pins{where}")
    return pn_text + f'{len(scored)} matches (showing {min(limit, len(scored))}):\n' + '\n'.join(lines)


_LEG_ALIASES = {'GATE': 'G', 'DRAIN': 'D', 'SOURCE': 'S', 'BASE': 'B', 'COLLECTOR': 'C', 'EMITTER': 'E'}


def _pn_table():
    f = HERE / 'part_numbers.yaml'
    return yaml.safe_load(f.read_text(encoding='utf-8')) if f.exists() else {}


def _pn_norm(text):
    return re.sub(r'[^A-Z0-9]', '', str(text).upper())


def _pn_lookup(text):
    """Table entry for a part number such as "2N3904BU" or "IRLZ44NPBF": the longest table key or alias that the
    number starts with. Returns (key, entry) or (None, None)."""
    t = _pn_norm(text)
    best = None
    for key, e in _pn_table().items():
        for name in [key] + list(e.get('aliases') or []):
            n = _pn_norm(name)
            if n and t.startswith(n) and (best is None or len(n) > best[0]):
                best = (len(n), key, e)
    return (best[1], best[2]) if best else (None, None)


def _leg_order(fzp):
    """Pin names of a part's breadboard legs, left to right (unrotated), normalised (gate -> G ...)."""
    part = _part(fzp)
    legs = sorted((x, n) for n, (x, y) in part.pins.items() if not n.startswith('connector'))
    return [_LEG_ALIASES.get(n.upper(), n.upper()) for _, n in legs]


def _pn_report(key, e):
    pins = '-'.join(e['pins'])
    lines = [f"{key}: {e.get('type', '')}, {e.get('package', '')}, pins {pins} (left to right, legs down, "
             f"flat face / front toward you). Checked against: {e.get('source', 'unknown')}."]
    if e.get('fzp'):
        order = _leg_order(e['fzp'])
        ok = order == [x.upper() for x in e['pins']]
        lines.append(f"  Use {e['fzp']} (its legs run {'-'.join(order)}: "
                     f"{'same order' if ok else 'DIFFERENT ORDER, do not use; table needs fixing'}).")
    else:
        lines.append('  No Fritzing part has this pin order; placing a lookalike would wire the circuit wrong.')
    if e.get('note'):
        lines.append(f"  Note: {e['note']}")
    lines.append("  Pinouts can differ between makers: check the datasheet of the part in hand.")
    return '\n'.join(lines)


@mcp.tool()
def part_number(part_number: str) -> str:
    """Look up a real part number (e.g. "2N3904", "IRLZ44NPBF", "L7805CV") and get the Fritzing part with the same
    package AND the same left-to-right pin order, checked against the part's actual legs. Fritzing's generic
    parts don't carry part numbers, and some lookalikes have their legs in a different order. Pass the same
    part_number to add_part so it is recorded and checked."""
    key, e = _pn_lookup(part_number)
    if not key:
        known = ', '.join(sorted(_pn_table()))
        return (f'"{part_number}" is not in the part-number table (part_numbers.yaml). Known: {known}. '
                f'Check its datasheet pinout, then pick a part with search_parts and compare with part_info.')
    return _pn_report(key, e)


@mcp.tool()
def part_info(fzp: str) -> str:
    """Show a part's properties and its pins (connector id and name). Use the id or the name as the `pin`
    in add_part and in wire endpoints like "R1.connector0". For breadboards, shows how holes are named."""
    folder = fzgen.find_folder(fzp)
    f = fzgen.fzp_path(fzp) or (PARTS / 'core' / fzp)
    if folder is None:
        return f'No such part file: {fzp}. Use search_parts first.'
    root = etree.parse(str(f)).getroot()
    out = [f'{fzp}: {root.findtext("title")}  (moduleId {root.get("moduleId")})']
    for pr in root.iter('property'):
        if pr.text and pr.text.strip():
            out.append(f'  property {pr.get("name")}: {pr.text.strip()[:80]}')
    conns = list(root.iter('connector'))
    is_bb = 'breadboard' in (root.get('moduleId') or '').lower() or len(conns) > 100
    if is_bb:
        ids = [c.get('id') for c in conns]
        out.append(f'  {len(ids)} holes, e.g. {", ".join(ids[:6])} ... {", ".join(ids[-4:])}')
        out.append('  Refer to holes without the "pin" prefix, e.g. 20J or BB.20J.')
        return '\n'.join(out)
    try:
        part = _part(fzp)
    except Exception as e:
        return f'Could not read {fzp}: {type(e).__name__}: {e}. Try a similar part.'
    out.append('  pins (id / name / description):')
    for c in conns:
        legs = ' [bendable leg]' if c.find('.//breadboardView/p[@legId]') is not None else ''
        out.append(f'    {c.get("id")} / {c.get("name")} / {(c.findtext("description") or "").strip()[:50]}{legs}')
    pins = {cid: part.pins[cid] for cid in {c.get('id') for c in conns} if cid in part.pins}
    if len(pins) > 1:
        xs = sorted(pins.items(), key=lambda kv: (kv[1][1], kv[1][0]))
        x0, y0 = xs[0][1]
        rel = ', '.join(f'{k} ({(x - x0) / 9:+.0f},{(y - y0) / 9:+.0f})' for k, (x, y) in xs)
        out.append(f'  pin offsets in 0.1 in holes (columns, rows) from {xs[0][0]}: {rel}')
    return '\n'.join(out)


# ---------------------------------------------------------------- sketches

def _sk_dir(name):
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,60}', name):
        raise ValueError('sketch name: letters, digits, _ and - only')
    return SKETCHES / name


def _load(name):
    f = _sk_dir(name) / f'{name}.yaml'
    if not f.exists():
        raise ValueError(f'No sketch "{name}". Use create_sketch or list_sketches.')
    return yaml.safe_load(f.read_text(encoding='utf-8'))


def _save(name, design):
    d = _sk_dir(name)
    d.mkdir(parents=True, exist_ok=True)
    (d / f'{name}.yaml').write_text(yaml.safe_dump(design, sort_keys=False, allow_unicode=True),
                                     encoding='utf-8', newline='\n')


def _ambiguous(who, pin, part):
    ids = part.ambiguous[pin]
    return (f'{who}: pin name "{pin}" is used by {len(ids)} pins ({", ".join(ids)}); '
            f'give the connector id instead, e.g. {ids[0]} (connector0 = pin 1).')


def _hole(design, ref):
    """'20J', 'pin20J', 'BB.20J' -> 'BB.pin20J'; 'R1.connector0' stays."""
    ref = ref.strip()
    if '.' in ref and not ref.upper().startswith('BB.'):
        pref, pin = ref.split('.', 1)
        spec = design.get('parts', {}).get(pref)
        if spec is None:
            raise ValueError(f'No part {pref} in this sketch.')
        part = _part(spec['fzp'])
        pin = _kicad_pin(design, pref, pin)
        if pin not in part.ids:
            if pin in getattr(part, 'ambiguous', {}):
                raise ValueError(_ambiguous(pref, pin, part))
            names = sorted({n for n in part.ids if not n.startswith('connector')} | set(part.ids.values()))
            raise ValueError(f'{pref} has no pin "{pin}". Pins: {", ".join(names)}')
        return f'{pref}.{pin}'
    h = ref.split('.', 1)[1] if '.' in ref else ref
    h = h if h.startswith('pin') else 'pin' + h.upper()
    bb = _part(design['breadboard'])
    if h not in bb.ids:
        m = re.fullmatch(r'pin(\d+)([A-Z])', h)
        if m:
            col, row = int(m.group(1)), m.group(2)
            same_row = sorted((int(re.sub(r'\D', '', i)), i[3:]) for i in bb.ids
                              if re.fullmatch(rf'pin\d+{row}', i))
            if same_row:
                near = sorted(same_row, key=lambda c: abs(c[0] - col))[:4]
                raise ValueError(f'No hole {ref} on {design["breadboard"]} (row {row} has gaps). '
                                 f'Nearest holes in row {row}: {", ".join(n for _, n in sorted(near))}.')
        raise ValueError(f'No hole {ref} on {design["breadboard"]} (holes look like 20J, 25Z).')
    return 'BB.' + h


def _nets(design):
    """Build the sketch in memory and return (nets, warnings, report)."""
    report = {}
    fzgen.build(design, report)
    parent = {}

    def find(a):
        parent.setdefault(a, a)
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    def union(a, b):
        parent[find(a)] = find(b)

    idx_ref = {}
    for ref, (part, idx, _) in report['placed'].items():
        idx_ref[idx] = ref
        root = etree.parse(str(part.fzp_file)).getroot()
        for bus in root.iter('bus'):
            members = [m.get('connectorId') for m in bus.iter('nodeMember')]
            for m in members[1:]:
                union((ref, members[0]), (ref, m))
    for idx, (kind, wi) in report['items'].items():
        if kind == 'wire':
            # breadboard wires carry their design index (all segments of a bent wire share it)
            idx_ref[idx] = f'Wire{wi + 1}' if isinstance(wi, int) else f'SchWire{idx}'
            union((idx_ref[idx], 'connector0'), (idx_ref[idx], 'connector1'))
    for (a_idx, a_con), others in report['links'].items():
        for b_idx, b_con in others:
            union((idx_ref[a_idx], a_con), (idx_ref[b_idx], b_con))
    groups = {}
    for node in list(parent):
        groups.setdefault(find(node), []).append(node)
    nets, warnings = [], list(report['warnings'])
    occupied = {}
    for (a_idx, a_con), others in report['links'].items():
        if idx_ref.get(a_idx) == 'BB':
            users = [idx_ref[b] for b, _ in others if not idx_ref[b].startswith('Wire')]
            if len(users) > 1:
                warnings.append(f'hole {a_con[3:]} holds more than one part pin: {", ".join(users)}')
    # holes something is actually plugged into (part pin or wire end), not every hole on the strip
    used_holes = set()
    for (a_idx, a_con), others in report['links'].items():
        if idx_ref.get(a_idx) == 'BB' and others:
            used_holes.add(a_con)
    for members in groups.values():
        pins = []
        for ref, con in members:
            if ref == 'BB' or ref.startswith('Wire'):
                continue
            part = report['placed'][ref][0]
            name = next((n for n, i in part.ids.items() if i == con and n != con), con)
            # use the pin name when it's a plain word (gate, VCC, GPIO4); else the id (resistor "Pin 0")
            pins.append(f'{ref}.{name if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_+-]*", name) and not name.isdigit() else con}')
        refs = [p.split('.')[0] for p in pins]
        for r in sorted({r for r in refs if refs.count(r) > 1}):
            warnings.append(f'{r} is shorted: {", ".join(p for p in pins if p.split(".")[0] == r)} are on the same '
                            f'net (same breadboard strip or wired together)')
        holes = sorted((c[3:] for r, c in members if r == 'BB' and c in used_holes),
                       key=lambda h: (h[-1], int(re.sub(r'\D', '', h) or 0)))
        raw = sorted(f'{r}.{c}' for r, c in members if r != 'BB' and not r.startswith('Wire'))
        if len(raw) > 1 and len(set(refs)) > 1:          # a net between two or more parts: draw it
            report.setdefault('raw_nets', []).append(raw)
            report.setdefault('raw_kinds', []).append(_net_kind(pins, holes))
        if pins:
            nets.append((sorted(pins), holes))
    nets.sort()
    report['offboard'] = {r for r, sp in design.get('parts', {}).items() if sp.get('offboard')}
    blocked, tidy = _layout_check(report, idx_ref, find)
    warnings += blocked
    report['tidy'] = tidy
    return nets, warnings, report


GRID = 9.0          # Fritzing scene px per 0.1 in (90 dpi); schematic pins sit on this grid


_POS_NAME = re.compile(r'^(VCC|VDD|V\+|VIN|VBAT|VBUS(_IN)?|3V3|3\.3V|5V|12V|\+\d+V)$', re.I)
_GND_NAME = re.compile(r'^(GND\d*|VSS|V-|0V|GROUND)$', re.I)
_IN_NAME = re.compile(r'^(IN\d*|INPUT|.*_IN\d*|GPIO\d*|OFF\d*|PORT\d+|EN\w*|CTRL|TRIG\w*|SIG\w*|PWM\w*|RX\w*|SER|DATA)$', re.I)
_OUT_NAME = re.compile(r'^(OUT\d*|OUTPUT|.*_OUT\d*|TX\w*)$', re.I)


def _net_kind(pins, holes):
    """'pos', 'gnd' or 'sig' for one net: rail holes first (Y/W = +, Z/X = -), then pin names."""
    rails = {h[-1] for h in holes if h[-1] in 'WXYZ'}
    names = [p.split('.', 1)[1] for p in pins]
    if rails & {'Z', 'X'} or any(_GND_NAME.match(n) for n in names):
        return 'gnd'
    if rails & {'Y', 'W'} or any(_POS_NAME.match(n) for n in names):
        return 'pos'
    return 'sig'


def _sch_spec(part, x, y, deg, flip=None):
    """Schematic placement for a symbol whose (rotated) outline should start at x, y: a plain origin when
    unrotated, else {pin, at, rotate} with that pin on the 0.1 in grid."""
    if (not deg and not flip) or not part.sch_pins:
        return [round(x / GRID) * GRID, round(y / GRID) * GRID]
    w, h = part.sch_w, part.sch_h
    ew, eh = (h, w) if deg in (90, 270) else (w, h)
    ox, oy = x - (w - ew) / 2, y - (h - eh) / 2           # rotation is about the centre
    cid = next(iter(part.sch_pins))
    px, py = fzgen.apply(fzgen.transform(deg, flip, w, h), *part.sch_pins[cid])
    spec = {'pin': cid, 'at': [round((ox + px) / GRID), round((oy + py) / GRID)], 'rotate': deg}
    if flip:
        spec['flip'] = flip
    return spec


def _schematic_layout(design, nets, report):
    """Place schematic symbols so the circuit reads as signal flow: left to right from the inputs (a part with a
    pin named like GPIO / OFF1 / IN / EN / TRIG on a signal net) to the outputs (a part whose signal pins are named
    like OUT / VBUS_OUT / TX), one column per stage. Power nets (on a rail, or named VCC / VBUS / 3V3 / GND...)
    don't count as signal paths. In each column the part that carries the signal on to the next stage sits on a
    common baseline; side parts tied to the + supply go above it, those tied to ground below. Parts with no
    signal path to an input start their own band underneath, leftmost breadboard part first.
    Entries in design['schematic'] (ref: [x, y]) override the computed positions."""
    refs = list(design.get('parts', {}))
    if not refs:
        return {}
    placed = report['placed']
    bb_x = {r: placed[r][2][0] for r in refs}
    adj = {r: set() for r in refs}
    touches = {r: set() for r in refs}
    sig_names = {r: [] for r in refs}
    pin_net = {}
    for pins, holes in nets:
        kind = _net_kind(pins, holes)
        rs = sorted({p.split('.')[0] for p in pins if p.split('.')[0] in adj})
        for p in pins:
            pin_net[p] = (kind, rs, pins)
        for p in pins:
            r, n = p.split('.', 1)
            if r in adj:
                touches[r].add(kind)
                if kind == 'sig' and len(rs) > 1:
                    sig_names[r].append(n)
        if kind == 'sig':
            for a in rs:
                adj[a] |= set(rs) - {a}
    sinks = {r for r in refs if sig_names[r] and all(_OUT_NAME.match(n) for n in sig_names[r])}
    sources = [r for r in refs if r not in sinks and any(_IN_NAME.match(n) for n in sig_names[r])]
    col, band = {}, {}
    pending = set(refs)
    b = 0
    while pending:
        roots = [r for r in sources if r in pending] or [min(pending, key=lambda r: bb_x[r])]
        frontier = sorted(roots, key=lambda r: bb_x[r])
        for r in frontier:
            col[r], band[r] = 0, b
        seen = set(frontier)
        while frontier:                                   # breadth first: column = steps from an input
            nxt = []
            for r in frontier:
                for o in sorted(adj[r], key=lambda r: bb_x[r]):
                    if o not in seen and o in pending:
                        seen.add(o)
                        col[o], band[o] = col[r] + 1, b
                        nxt.append(o)
            frontier = nxt
        comp = seen
        last = max(col[r] for r in comp)
        for r in comp & sinks:                            # outputs at the far right of their band
            col[r] = last if len(comp) > 1 else col[r]
        pending -= comp
        b += 1

    def side(r):
        """-1 above the baseline (tied to +), 0 on it (carries the signal on), +1 below (tied to ground)."""
        fwd = any(col[o] > col[r] for o in adj[r] if band[o] == band[r])
        if fwd or r in sinks or not ({'pos', 'gnd'} & touches[r]):
            return 0
        return 1 if 'gnd' in touches[r] else -1

    # two-pin parts (resistors, fuses...) are turned so the wiring runs straight: on the baseline the pin from the
    # previous stage faces left; side parts stand up with the signal end toward the baseline
    rot, keypin = {}, {}
    for r in refs:
        part = placed[r][0]
        if len(part.sch_pins) != 2 or not part.sch_w:
            continue
        name_of = {i: n for n, i in part.ids.items() if n != i}
        ends = []
        for cid in part.sch_pins:
            kind, rs, _ = pin_net.get(f'{r}.{name_of.get(cid, cid)}', pin_net.get(f'{r}.{cid}', ('sig', [], [])))
            back = kind == 'sig' and any(col.get(o, 99) < col[r] and band.get(o) == band[r] for o in rs if o != r)
            ends.append((cid, kind, back))
        sd = side(r)
        if sd == 0:
            key = next((c for c, k, bk in ends if bk), None)
            want, options = 'left', (0, 180)
        else:
            key = next((c for c, k, bk in ends if k == 'sig'), None)
            want, options = ('top' if sd > 0 else 'bottom'), (90, 270)
        if key is None:
            continue
        other = next(c for c in part.sch_pins if c != key)

        def score(deg):
            t = fzgen.transform(deg, None, part.sch_w, part.sch_h)
            (kx, ky), (ox, oy) = [fzgen.apply(t, *part.sch_pins[c]) if t else part.sch_pins[c] for c in (key, other)]
            return {'left': kx - ox, 'top': ky - oy, 'bottom': oy - ky}[want]
        rot[r] = min(options, key=score)
        keypin[r] = key

    # connectors with all their pins on one side: an input faces right (toward the circuit), an output faces left
    flip = {}
    for r in refs:
        part = placed[r][0]
        if r in rot or len(part.sch_pins) < 2 or not part.sch_w or not adj[r]:
            continue
        xs = [x for x, _ in part.sch_pins.values()]
        first, last = col[r] == 0, col[r] == max(col[o] for o in refs if band[o] == band[r])
        if first and not last and max(xs) < part.sch_w / 2 or last and not first and min(xs) > part.sch_w / 2:
            flip[r] = 'h'

    # small parts (transistors, regulators) are mirrored top to bottom when that puts the supply pin up and the
    # ground pin down, the usual way to draw them (a high-side P-FET with its source toward VBUS)
    for r in refs:
        part = placed[r][0]
        if r in rot or r in flip or not 3 <= len(part.sch_pins) <= 4 or not part.sch_h:
            continue
        name_of = {i: n for n, i in part.ids.items() if n != i}
        score = 0
        for cid, (_, py) in part.sch_pins.items():
            kind = pin_net.get(f'{r}.{name_of.get(cid, cid)}', pin_net.get(f'{r}.{cid}', ('sig',)))[0]
            up = py < part.sch_h / 2 - 1
            down = py > part.sch_h / 2 + 1
            score += (kind == 'pos') * (down - up) + (kind == 'gnd') * (up - down)
        if score > 0:
            flip[r] = 'v'

    def size(r):
        w, h = placed[r][0].sch_w or 60.0, placed[r][0].sch_h or 60.0
        return (h, w) if rot.get(r) in (90, 270) else (w, h)
    sizes = {r: size(r) for r in refs}
    gap = 6 * GRID                                        # 0.6 in between symbols
    pos, y0 = {}, 0.0
    for bnd in range(b):
        members = [r for r in refs if band[r] == bnd]
        ncol = max(col[r] for r in members) + 1
        cells = {(c, s): sorted((r for r in members if col[r] == c and side(r) == s), key=lambda r: bb_x[r])
                 for c in range(ncol) for s in (-1, 0, 1)}
        col_w = [max([sizes[r][0] for s in (-1, 0, 1) for r in cells[(c, s)]] or [0]) for c in range(ncol)]
        col_x = [sum(col_w[:i]) + i * gap for i in range(ncol)]

        def stack_h(rs):
            return sum(sizes[r][1] for r in rs) + gap * max(0, len(rs) - 1)
        above = max(stack_h(cells[(c, -1)]) + (gap if cells[(c, -1)] else 0) for c in range(ncol))
        base_h = max([stack_h(cells[(c, 0)]) for c in range(ncol)] or [0])
        below = max(stack_h(cells[(c, 1)]) + (gap if cells[(c, 1)] else 0) for c in range(ncol))
        base_y = y0 + above
        for c in range(ncol):
            def put(rs, y):
                for r in rs:
                    w, h = sizes[r]
                    x = col_x[c] + (col_w[c] - w) / 2
                    pos[r] = _sch_spec(placed[r][0], x, y, rot.get(r, 0), flip.get(r))
                    y += h + gap
            on = cells[(c, 0)]
            top = base_y + (base_h - stack_h(on)) / 2             # side parts hug their own column's stage,
            put(on, top)                                          # not the tallest part in the row
            up = cells[(c, -1)]
            near = 2 * GRID                                        # pull-ups/downs sit 0.2 in from their stage
            put(up, top - near - stack_h(up))
            put(cells[(c, 1)], top + stack_h(on) + near)
        y0 = base_y + base_h + below + 2 * gap
    def pin_at(ref, cid):
        part, spec = placed[ref][0], pos[ref]
        if isinstance(spec, dict):
            t = fzgen.transform(spec['rotate'], spec.get('flip'), part.sch_w, part.sch_h)
            ax, ay = fzgen.apply(t, *part.sch_pins[spec['pin']])
            ox, oy = spec['at'][0] * GRID - ax, spec['at'][1] * GRID - ay
            return fzgen.apply(t, *part.sch_pins[cid])[0] + ox
        return spec[0] + part.sch_pins[cid][0]

    def pin_xy(ref, cid):
        part, spec = placed[ref][0], pos[ref]
        if isinstance(spec, dict):
            t = fzgen.transform(spec['rotate'], spec.get('flip'), part.sch_w, part.sch_h)
            ax, ay = fzgen.apply(t, *part.sch_pins[spec['pin']])
            ox, oy = spec['at'][0] * GRID - ax, spec['at'][1] * GRID - ay
            x, y = fzgen.apply(t, *part.sch_pins[cid])
            return x + ox, y + oy
        return spec[0] + part.sch_pins[cid][0], spec[1] + part.sch_pins[cid][1]

    def partner_pin(r, cid, o):
        """The pin of part o on the same net as r's pin cid, or None."""
        names = {i: n for n, i in placed[r][0].ids.items() if n != i}
        _, _, members = pin_net.get(f'{r}.{names.get(cid, cid)}', pin_net.get(f'{r}.{cid}', (None, [], [])))
        for m in members:
            ref, n = m.split('.', 1)
            if ref == o:
                c = placed[o][0].ids.get(n, n)
                return c if c in placed[o][0].sch_pins else None
        return None

    bias = set()
    for r, key in keypin.items():
        # a resistor across two pins of one transistor (base-emitter, gate-source): lay it flat at the height of
        # the transistor's supply-side pin, just beside it, so that end joins straight and the other end drops to
        # the signal pin's wire
        if side(r) == 0:
            continue
        part = placed[r][0]
        other = next(c for c in part.sch_pins if c != key)
        for o in refs:
            if o == r or band[o] != band[r] or col[o] != col[r] or side(o) != 0:
                continue
            sig_pin, pwr_pin = partner_pin(r, key, o), partner_pin(r, other, o)
            if not sig_pin or not pwr_pin:
                continue
            sx, _ = pin_xy(o, sig_pin)
            px, py = pin_xy(o, pwr_pin)
            right = px >= sx                                      # supply pin to the right: resistor to its left

            def lean(deg):
                t = fzgen.transform(deg, None, part.sch_w, part.sch_h)
                (ox_, _), (kx, _) = [fzgen.apply(t, *part.sch_pins[c]) if t else part.sch_pins[c] for c in (other, key)]
                return (ox_ - kx) if right else (kx - ox_)          # want the signal end away from the transistor
            deg = min((0, 180), key=lambda d: -lean(d))
            step = -2 if right else 2
            pos[r] = {'pin': other, 'at': [round(px / GRID) + step, round(py / GRID)], 'rotate': deg}
            bias.add(r)
            break

    for r, key in keypin.items():
        if side(r) == 0 or not isinstance(pos[r], dict) or r in bias:
            continue
        part = placed[r][0]
        name_of = {i: n for n, i in part.ids.items() if n != i}
        _, _, members = pin_net.get(f'{r}.{name_of.get(key, key)}', pin_net.get(f'{r}.{key}', (None, [], [])))
        for m in members:
            o, n = m.split('.', 1)
            if o != r and o in pos and band[o] == band[r] and col[o] == col[r] and side(o) == 0:
                cid = placed[o][0].ids.get(n, n)
                if cid in placed[o][0].sch_pins:
                    dx = round((pin_at(o, cid) - pin_at(r, key)) / GRID)
                    pos[r]['at'][0] += dx
                break
    # a two-pin part on the baseline that feeds an output connector (the PTC into VBUS_OUT) moves up or down to the
    # height of that connector pin, so the last wire runs straight across
    for r in refs:
        part = placed[r][0]
        if side(r) != 0 or r in sinks or len(part.sch_pins) != 2 or rot.get(r) not in (None, 0, 180):
            continue
        for cid in part.sch_pins:
            target = next((o for o in sinks if band[o] == band[r] and partner_pin(r, cid, o)), None)
            if target:
                dy = pin_xy(target, partner_pin(r, cid, target))[1] - pin_xy(r, cid)[1]
                if isinstance(pos[r], dict):
                    pos[r]['at'][1] += round(dy / GRID)
                else:
                    pos[r][1] += dy          # exact: some library symbols have pins slightly off the 0.1 in grid
                break
    # an input connector (the controller header) moves up or down so its signal pin is level with the two-pin part
    # it feeds (PORT1 straight into R4): the connector moves, not the chain
    for r in sources:
        if col[r] != 0:
            continue
        for o in sorted((o for o in adj[r] if band[o] == band[r] and col[o] == 1 and side(o) == 0
                         and len(placed[o][0].sch_pins) == 2), key=lambda o: bb_x[o]):
            mine = next((c for c in placed[r][0].sch_pins if partner_pin(r, c, o)), None)
            if not mine:
                continue
            dy = pin_xy(o, partner_pin(r, mine, o))[1] - pin_xy(r, mine)[1]
            if isinstance(pos[r], dict):
                pos[r]['at'][1] += round(dy / GRID)
            else:
                pos[r][1] += dy
            break
    for r, xy in (design.get('schematic') or {}).items():
        if r in pos:
            pos[r] = xy if isinstance(xy, dict) else list(xy)     # hand placement wins
    return pos


def _padded_svg(svg_path, pad_in=0.15):
    """Fritzing crops its export canvas to the parts' outlines, so pin ends on the edge get cut off.
    Return the SVG text with the canvas grown by pad_in inches on every side."""
    text = Path(svg_path).read_text(encoding='utf-8', errors='ignore')
    m = re.search(r'<svg\b[^>]*>', text, re.S)
    tag = m.group(0)
    w = re.search(r'\bwidth="([0-9.]+)in"', tag)
    h = re.search(r'\bheight="([0-9.]+)in"', tag)
    vb = re.search(r'\bviewBox="([^"]+)"', tag)
    if not (w and h and vb):
        return text
    vx, vy, vw, vh = (float(v) for v in vb.group(1).replace(',', ' ').split())
    w_in, h_in = float(w.group(1)), float(h.group(1))
    p = pad_in * vw / w_in                               # padding in viewBox units
    new = tag.replace(w.group(0), f'width="{w_in + 2 * pad_in:.4f}in"')
    new = new.replace(h.group(0), f'height="{h_in + 2 * pad_in:.4f}in"')
    new = new.replace(vb.group(0), f'viewBox="{vx - p:.3f} {vy - p:.3f} {vw + 2 * p:.3f} {vh + 2 * p:.3f}"')
    return text[:m.start()] + new + text[m.end():]


def _stands_up(part):
    """True for parts that stand up off the breadboard (TO-92, TO-220, LEDs, radial capacitors): Fritzing draws
    them lying flat, but their bendable legs all leave one side of the body. Axial parts (resistors, diodes) have
    legs at opposite ends, through the body's centre line, and really do lie on the board."""
    if getattr(part, 'standing', False):
        return True
    bases = list(getattr(part, 'leg_base', {}).values())
    if len(bases) < 2 or not getattr(part, 'w', 0) or not getattr(part, 'h', 0):
        return False
    cx, cy = part.w / 2, part.h / 2
    xs, ys = [b[0] for b in bases], [b[1] for b in bases]
    tol = 0.15 * max(part.w, part.h)
    if max(ys) - min(ys) < tol:                       # legs along a horizontal edge
        return abs(sum(ys) / len(ys) - cy) > 0.3 * part.h
    if max(xs) - min(xs) < tol:                       # legs along a vertical edge
        return abs(sum(xs) / len(xs) - cx) > 0.3 * part.w
    return False


def _layout_check(report, idx_ref, find=None):
    """Breadboard layout checks. Returns (blocked, tidy):
    blocked = can't be built: a part's body sits over a hole that another pin or a wire end needs;
    tidy    = builds, but reads badly: wire over a part body, wires crossing, a wire passing over a hole in use
              (looks connected), a flat part covering rail holes, a flat part hanging off the board
              (parts that stand up, like TO-220s, are drawn lying down but don't really cover anything)."""
    bb = report['placed']['BB'][0]
    holes = {i: bb.pins[i] for i in bb.ids.values() if i in bb.pins}
    bb_idx = report['bb_idx']
    used = {}                                            # hole -> users (part refs / WireN)
    for (a_idx, a_con), others in report['links'].items():
        if a_idx == bb_idx and others:
            used.setdefault(a_con, set()).update(idx_ref[b] for b, _ in others if b in idx_ref)
    own = {}                                             # part ref -> holes its own pins use
    for h, users in used.items():
        for u in users:
            own.setdefault(u, set()).add(h)
    bodies, wires = report.get('bodies', {}), report.get('bb_wires', [])
    blocked, tidy = [], []

    def inside(pt, box, m=2.0):
        return box[0] + m < pt[0] < box[2] - m and box[1] + m < pt[1] < box[3] - m

    def seg_hits_box(a, b, box):
        return any(inside((a[0] + (b[0] - a[0]) * t / 40, a[1] + (b[1] - a[1]) * t / 40), box)
                   for t in range(2, 39))

    def cross(a, b, c, d):
        def orient(p, q, r):
            v = (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
            return 0 if abs(v) < 1e-6 else (1 if v > 0 else -1)
        for x in (a, b):
            for y in (c, d):
                if ((x[0] - y[0]) ** 2 + (x[1] - y[1]) ** 2) ** 0.5 < 2:
                    return False                         # sharing an end
        return orient(a, b, c) * orient(a, b, d) < 0 and orient(c, d, a) * orient(c, d, b) < 0

    def dist_to_seg(pt, a, b):
        dx, dy = b[0] - a[0], b[1] - a[1]
        L = dx * dx + dy * dy
        t = 0 if L == 0 else max(0.0, min(1.0, ((pt[0] - a[0]) * dx + (pt[1] - a[1]) * dy) / L))
        return ((pt[0] - a[0] - t * dx) ** 2 + (pt[1] - a[1] - t * dy) ** 2) ** 0.5, t

    def name(h):
        return h[3:]

    refs_b = sorted(bodies)
    for k, r1 in enumerate(refs_b):
        for r2 in refs_b[k + 1:]:
            a1, a2 = bodies[r1], bodies[r2]
            ox = min(a1[2], a2[2]) - max(a1[0], a2[0])
            oy = min(a1[3], a2[3]) - max(a1[1], a2[1])
            if ox > 2 and oy > 2:
                tidy.append(f'{r1} and {r2} overlap')
    for ref, box in bodies.items():
        covered = [h for h, pt in holes.items() if inside(pt, box) and h not in own.get(ref, set())]
        for h in covered:
            others = sorted(u for u in used.get(h, ()) if u != ref)
            if others:
                blocked.append(f"{ref} sits over hole {name(h)}, which {', '.join(others)} needs: can't be built")
        standing = ref in report['placed'] and _stands_up(report['placed'][ref][0])
        rail = [h for h in covered if h[-1] in 'WXYZ' and not used.get(h)]
        if rail and not standing:
            shown = sorted(name(h) for h in rail)
            tidy.append(f"{ref} covers {len(rail)} rail hole(s) ({', '.join(shown[:4])}{'...' if len(rail) > 4 else ''})")
        bx = report['board']
        if ref not in report.get('offboard', ()) and not standing and \
                (box[0] < bx[0] - 2 or box[1] < bx[1] - 2 or box[2] > bx[2] + 2 or box[3] > bx[3] + 2):
            tidy.append(f'{ref} hangs off the board')
    rail_holes = {h: pt for h, pt in holes.items() if h[-1] in 'WXYZ'}
    # scene positions of every part pin (for wires that end on a part pin instead of a hole)
    part_pin_pts = {}
    for ref, (part, _, (ox, oy)) in report['placed'].items():
        if ref == 'BB':
            continue
        t = report.get('xforms', {}).get(ref)
        pts = set()
        for cid in set(part.ids.values()):
            if cid in part.pins:
                x, y = part.pins[cid]
                if t:
                    x, y = fzgen.apply(t, x, y)
                pts.add((ox + x, oy + y))
        part_pin_pts[ref] = pts

    def wire_issues(wn, a, b, other_wires):
        """Everything wrong with a wire from a to b (named wn), checked against other_wires."""
        out, lead_parts = [], set()
        ends_on = {r for r, part_pins in part_pin_pts.items() if a in part_pin_pts[r] or b in part_pin_pts[r]}
        for ref, box in bodies.items():
            if ref in ends_on:
                continue          # a wire plugged into a part's pin necessarily starts inside that part's outline
            if seg_hits_box(a, b, box):
                out.append(f'{wn} runs over {ref}')
        for i2, c, d in other_wires:
            if cross(a, b, c, d):
                out.append(f'{wn} crosses Wire{i2 + 1}')
            elif f'Wire{i2 + 1}' != wn and not (find and find((wn, 'connector0')) == find((f'Wire{i2 + 1}', 'connector0'))):
                # two wires of different nets that nearly meet (a bend on the other wire) look joined
                gap = min(dist_to_seg(c, a, b)[0], dist_to_seg(d, a, b)[0], dist_to_seg(a, c, d)[0],
                          dist_to_seg(b, c, d)[0])
                if gap < 4.0:
                    out.append(f'{wn} nearly touches Wire{i2 + 1} (different nets): looks connected')
        # a wire over a part's bendable lead is in the way when building by hand, whatever the nets
        for ref, cid, tip, base in report.get('leads', []):
            pts = [(tip[0] + (base[0] - tip[0]) * k / 20, tip[1] + (base[1] - tip[1]) * k / 20) for k in range(1, 20)]
            if cross(a, b, tip, base) or any(dist_to_seg(q, a, b)[0] < 3.0 for q in pts):
                pname = next((nm for nm, i in report['placed'][ref][0].ids.items() if i == cid and nm != cid), cid)
                out.append(f'{wn} runs over the {pname} lead of {ref}')
                lead_parts.add(ref)
        for h, pt in holes.items():
            users = used.get(h)
            if not users or wn in users:
                continue
            part_users = [u for u in users if not u.startswith('Wire')]
            if part_users and set(part_users) <= lead_parts:
                continue          # already reported as running over that part's lead
            if find and find(('BB', h)) == find((wn, 'connector0')):
                continue          # same net: can't mislead; a part's lead in the way is caught by the lead check
            d, t = dist_to_seg(pt, a, b)
            if d < 3.5 and 0.02 < t < 0.98:
                out.append(f"{wn} passes over hole {name(h)} (used by {', '.join(sorted(users))}): looks connected")
        return out

    for n, (i, a, b) in enumerate(wires, 1):
        wn = f'Wire{i + 1}'
        others_all = [w for w in wires if w[0] != i]
        tidy += wire_issues(wn, a, b, wires[n:])          # crossings reported once per pair
        # a jumper to a rail should go as straight up/down as the board allows: suggest the most in-line rail
        # hole whose wire would be clean (nothing in the way); say nothing if the current hole is already that
        ends = {pt: h for h, pt in holes.items() if pt in (a, b)}
        rail_end = next((h for pt, h in ends.items() if h in rail_holes), None)
        col_end = next((h for pt, h in ends.items() if h not in rail_holes), None)
        if rail_end and col_end and abs(a[1] - b[1]) < 120:
            cpt = holes[col_end]
            cands = {h: pt for h, pt in rail_holes.items() if h[-1] == rail_end[-1]
                     and (not used.get(h) or h == rail_end) and not any(inside(pt, box) for box in bodies.values())}
            clean = [h for h, pt in cands.items() if not wire_issues(wn, cpt, pt, others_all)]
            best = min(clean, key=lambda h: abs(cands[h][0] - cpt[0]), default=None)
            cur = abs(rail_holes[rail_end][0] - cpt[0])
            if best and best != rail_end and abs(cands[best][0] - cpt[0]) < cur - 2 and \
                    (cur > 7 or rail_end not in clean):
                tidy.append(f'{wn} slants to the rail: {name(best)} is the most in-line rail hole with nothing in '
                            f'the way from {name(col_end)}')
    return blocked, tidy


def _summary(name, design):
    nets, warnings, rep = _nets(design)
    lines = [f'Sketch {name} on {design["breadboard"]}: {len(design.get("parts", {}))} parts, '
             f'{len(design.get("wires", []))} wires.']
    for ref, spec in design.get('parts', {}).items():
        v = (f' = {spec["value"]}' if spec.get('value') else '') + \
            (f' [{spec["part_number"]}]' if spec.get('part_number') else '')
        rot = f', rotated {spec["rotate"]}°' if spec.get('rotate') else ''
        if spec.get('offboard'):
            ob = spec['offboard']
            lines.append(f'  {ref}: {spec["fzp"]}{v}, OFF THE BOARD, {ob["pin"]} at ({ob["at"][0]}, {ob["at"][1]}){rot}')
        else:
            pin, hole = next(iter(spec['place'].items()))
            lines.append(f'  {ref}: {spec["fzp"]}{v}, {pin} in {hole.split(".")[-1][3:]}{rot}')
    for i, w in enumerate(design.get('wires', []), 1):
        lines.append(f'  Wire{i}: {w["from"]} -> {w["to"]} ({w.get("color", "blue")})')
    lines.append('Nets (connected part pins; holes in use on that net in brackets):')
    for pins, holes in nets:
        flag = '' if len(pins) > 1 else '   <- only one pin'
        lines.append(f'  {" + ".join(pins)}   [{", ".join(holes)}]{flag}')
    if warnings:
        lines.append('WARNINGS:')
        lines += [f'  {w}' for w in warnings]
    if rep.get('tidy'):
        lines.append('TIDINESS (builds, but the breadboard picture reads badly):')
        lines += [f'  {t}' for t in rep['tidy']]
    lines += _kicad_check(design, nets)
    return '\n'.join(lines)


@mcp.tool()
def create_sketch(name: str, breadboard: str = 'Half_breadboard_v2.fzp', title: str = '',
                  overwrite: bool = False) -> str:
    """Start a new empty sketch on a breadboard (default: Fritzing's half breadboard v2)."""
    d = _sk_dir(name)
    if (d / f'{name}.yaml').exists() and not overwrite:
        return f'Sketch "{name}" already exists. Pick another name or pass overwrite=true.'
    if fzgen.find_folder(breadboard) is None:
        return f'No breadboard part {breadboard}. Try search_parts("breadboard").'
    _save(name, {'title': title or name, 'breadboard': breadboard, 'parts': {}, 'wires': []})
    return f'Created sketch "{name}" on {breadboard}. Holes look like 20J; rails W/X (bottom), Y/Z (top).'


@mcp.tool()
def add_part(sketch: str, ref: str, fzp: str, pin: str, hole: str, value: str = '', rotate: int = 0,
             part_number: str = '') -> str:
    """Place a part so that its `pin` (connector id or name from part_info) sits in `hole` (e.g. 20J).
    Its other pins land where the part's shape puts them (unrotated); show_sketch reports what they hit.
    `value` sets a resistor's resistance (e.g. "4.7k"). `rotate` = 0, 90, 180 or 270 degrees clockwise (as
    Fritzing's Rotate 90° Clockwise); the part turns about its own centre and is then moved so `pin` is in `hole`.
    DIP chips straddle the centre channel unrotated: put pin 1's row in E or F (see part_info pin offsets).
    `part_number` (e.g. "2N3904") is recorded and checked: if the table (see part_number) says this fzp's legs
    are in a different order from the real part, the part is refused.
    Replaces an existing part with the same ref."""
    design = _load(sketch)
    if not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,15}', ref) or ref.upper() == 'BB':
        return 'ref must be like R1, Q3, LED1 (and not BB).'
    kp = design.get('kicad', {}).get('parts', {}).get(ref)
    if kp and not fzp:                           # imported from KiCad: use the chosen part
        fzp = kp['fzp']
        value = value or kp.get('value', '') if kp['fzp'] == 'resistor.fzp' else value
        part_number = part_number or kp.get('part_number', '')
    if not fzp:
        return f'Give fzp for {ref} (only parts imported with import_kicad can leave it empty).'
    try:
        pin = _kicad_pin(design, ref, pin)
    except ValueError as e:
        return str(e)
    if fzgen.find_folder(fzp) is None:
        return f'No part {fzp}. Use search_parts.'
    try:
        part = _part(fzp)
    except Exception as e:
        return f'Could not read {fzp}: {type(e).__name__}: {e}. Try a similar part.'
    if pin not in part.ids:
        if pin in getattr(part, 'ambiguous', {}):
            return _ambiguous(fzp, pin, part)
        names = sorted({n for n in part.ids if not n.startswith('connector')} | {i for i in part.ids.values()})
        return f'{fzp} has no pin "{pin}". Pins: {", ".join(names)}'
    try:
        h = _hole(design, hole)
    except ValueError as e:
        return str(e)
    if rotate % 360 not in (0, 90, 180, 270):
        return 'rotate must be 0, 90, 180 or 270.'
    if part_number:
        key, e = _pn_lookup(part_number)
        if key and e.get('fzp') != fzp:
            want = e.get('fzp') or 'none in Fritzing (needs a generated part)'
            return (f'{part_number} has pins {"-".join(e["pins"])}; {fzp} is not the matching part '
                    f'(matching: {want}). Placing it would wire the breadboard wrong. See part_number.')
    spec = {'fzp': fzp, 'place': {pin: h}}
    if part_number:
        spec['part_number'] = part_number
    if rotate % 360:
        spec['rotate'] = rotate % 360
    if value:
        spec['value'] = value
    design.setdefault('parts', {})[ref] = spec
    try:
        _nets(design)
    except Exception as e:                       # e.g. a pin off the board
        return f'Could not place {ref}: {e}'
    _save(sketch, design)
    return _summary(sketch, design)


@mcp.tool()
def add_wire(sketch: str, from_: str, to: str, color: str = 'blue', via: list[list[int]] | None = None) -> str:
    """Add a jumper wire between two holes (e.g. "22I" → "24I", or a rail hole like "25Z"), or to a part pin
    ("R1.connector0", "J1.PORT1"). Colors: black, blue, green, orange, purple, red, white, yellow.
    `via` = bend points [[x, y], ...] in 0.1 in grid units from the breadboard's top-left corner (as
    place_offboard), to route a wire around parts or other wires; each straight stretch is checked."""
    design = _load(sketch)
    try:
        a, b = _hole(design, from_), _hole(design, to)
    except ValueError as e:
        return str(e)
    if color not in fzgen.WIRE_COLORS:
        return f'color must be one of {", ".join(WIRE_COLORS)}'
    wire = {'from': a, 'to': b, 'color': color}
    if via:
        if any(len(v) != 2 for v in via):
            return 'via must be a list of [x, y] grid points.'
        wire['via'] = [[int(v[0]), int(v[1])] for v in via]
    design.setdefault('wires', []).append(wire)
    _save(sketch, design)
    return _summary(sketch, design)


@mcp.tool()
def remove(sketch: str, item: str) -> str:
    """Remove a part by ref (e.g. "R4") or a wire by name (e.g. "Wire2", as listed by show_sketch)."""
    design = _load(sketch)
    m = re.fullmatch(r'[Ww]ire(\d+)', item)
    if m:
        i = int(m.group(1)) - 1
        if not 0 <= i < len(design.get('wires', [])):
            return f'No {item}.'
        design['wires'].pop(i)
    elif item in design.get('parts', {}):
        del design['parts'][item]
    else:
        return f'No part or wire "{item}".'
    _save(sketch, design)
    return _summary(sketch, design)


@mcp.tool()
def place_schematic(sketch: str, ref: str, pin: str = '', x: int = 0, y: int = 0, rotate: int = 0,
                    flip: str = '', reset: bool = False, label_x: int | None = None,
                    label_y: int | None = None) -> str:
    """Place a part's SCHEMATIC symbol by hand (the breadboard is unaffected): its `pin` (id or name) goes on grid
    point (x, y), in 0.1 in units, x to the right and y down. `rotate` = 0/90/180/270 clockwise, `flip` = "v"
    (mirror top-bottom) or "h" (mirror left-right), applied after rotating. Symbol pins sit on the 0.1 in grid,
    so pins placed on the same x or y get straight wires. Parts not placed by hand are laid out automatically;
    reset=true returns a part (and its label) to automatic. render draws the wires.
    label_x/label_y put the part's label (name, part number, value) with its top-left corner on that grid point
    instead of the automatic spot; give them without `pin` to move only the label."""
    design = _load(sketch)
    if ref not in design.get('parts', {}):
        return f'No part {ref} in {sketch}.'
    sch = design.setdefault('schematic', {})
    if reset:
        sch.pop(ref, None)
        design['parts'][ref].pop('label_at', None)
        _save(sketch, design)
        return f'{ref} schematic placement and label are automatic again.'
    if (label_x is None) != (label_y is None):
        return 'Give both label_x and label_y.'
    if label_x is not None:
        design['parts'][ref]['label_at'] = [label_x, label_y]
        if not pin:
            _save(sketch, design)
            return f'{ref} label at ({label_x}, {label_y}). render to see it.'
    part = _part(design['parts'][ref]['fzp'])
    cid = part.ids.get(pin, pin)
    if cid not in part.sch_pins:
        names = [f'{i} ({n})' for n, i in part.ids.items() if n != i and i in part.sch_pins]
        return f'{ref} has no schematic pin "{pin}". Pins: {", ".join(names) or ", ".join(part.sch_pins)}'
    if rotate % 360 not in (0, 90, 180, 270) or flip not in ('', 'v', 'h'):
        return 'rotate must be 0/90/180/270 and flip "", "v" or "h".'
    entry = {'pin': cid, 'at': [x, y]}
    if rotate % 360:
        entry['rotate'] = rotate % 360
    if flip:
        entry['flip'] = flip
    sch[ref] = entry
    _save(sketch, design)
    hand = ', '.join(sorted(sch))
    return (f'{ref}: {pin} at ({x}, {y}){f", rotated {rotate % 360}°" if rotate % 360 else ""}'
            f'{f", flipped {flip}" if flip else ""}. Placed by hand: {hand}. render to see it.')


@mcp.tool()
def place_offboard(sketch: str, ref: str, fzp: str, pin: str, x: int, y: int, rotate: int = 0,
                   value: str = '') -> str:
    """Put a part BESIDE the breadboard (power input, USB connectors, a microcontroller board on jumpers...).
    For a part from import_kicad, fzp "" uses the chosen part and pin may be "pad:N".
    its `pin` goes on grid point (x, y) in 0.1 in units from the breadboard's top-left corner, x right, y down.
    Use negative x/y or values past the board (Half_breadboard_v2 is about 32 x 21) to keep it clear.
    Nothing plugs into the breadboard; connect it with add_wire to pins like "J1.PORT1" or "USB1.VBUS".
    Replaces an existing part with the same ref."""
    design = _load(sketch)
    if not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,15}', ref) or ref.upper() == 'BB':
        return 'ref must be like J1, USB1, U1 (and not BB).'
    kp = design.get('kicad', {}).get('parts', {}).get(ref)
    if kp and not fzp:                           # imported from KiCad: use the chosen part
        fzp = kp['fzp']
    if not fzp:
        return f'Give fzp for {ref} (only parts imported with import_kicad can leave it empty).'
    try:
        pin = _kicad_pin(design, ref, pin)
    except ValueError as e:
        return str(e)
    if fzgen.find_folder(fzp) is None:
        return f'No part {fzp}. Use search_parts or make_header.'
    try:
        part = _part(fzp)
    except Exception as e:
        return f'Could not read {fzp}: {type(e).__name__}: {e}. Try a similar part.'
    if pin not in part.ids:
        if pin in getattr(part, 'ambiguous', {}):
            return _ambiguous(fzp, pin, part)
        names = sorted({n for n in part.ids if not n.startswith('connector')} | set(part.ids.values()))
        return f'{fzp} has no pin "{pin}". Pins: {", ".join(names)}'
    if rotate % 360 not in (0, 90, 180, 270):
        return 'rotate must be 0, 90, 180 or 270.'
    spec = {'fzp': fzp, 'offboard': {'pin': pin, 'at': [x, y]}}
    if rotate % 360:
        spec['rotate'] = rotate % 360
    if value:
        spec['value'] = value
    design.setdefault('parts', {})[ref] = spec
    try:
        _nets(design)
    except Exception as e:
        return f'Could not place {ref}: {e}'
    _save(sketch, design)
    return _summary(sketch, design)


@mcp.tool()
def make_header(labels: list[str], title: str = '', module: str = '', pins_edge: str = 'bottom') -> str:
    """Make a 1 x N 0.1 in male pin header whose pins carry signal names (e.g. ["GND", "3V3", "SDA", "SCL",
    "OFF1"]): use it for a connector to a board that isn't drawn, such as "any ESP32". Returns the .fzp name to
    use with add_part or place_offboard; pins can then be named in wires ("J1.SDA"). The part travels inside
    the sketch's .fzz, so it opens in any Fritzing.
    `module` = a name printed on a small breakout board (e.g. "USB-A out, to ESP32 under test", "Any ESP32"):
    the breadboard view then shows that board with the labelled pins along its bottom edge (pins_edge="top" for
    a module placed below the breadboard). Use it for breakout modules and boards that aren't in the library."""
    try:
        fzp = headers.make_header(labels, title, module, pins_edge)
    except ValueError as e:
        return str(e)
    _part.cache_clear()
    return (f'{fzp}: 1 x {len(labels)} header, pins ' + ', '.join(f'{i + 1}={lab}' for i, lab in enumerate(labels))
            + '. Pin 1 is the left end on the breadboard; on the schematic the pins are on the left side.')


@mcp.tool()
def make_dip(chip: str, labels: list[str] | None = None, pins: int = 0, title: str = '') -> str:
    """Make a DIP chip (0.3 in rows) named `chip` (e.g. "NE555", "ATtiny85") with pin names `labels`, pin 1
    first, e.g. ["GND", "TRIG", "OUT", "RESET", "CTRL", "THR", "DIS", "VCC"]. Without labels, `pins` = N gives
    pins named pin1..pinN. Use it for any DIP IC the library lacks (Fritzing's own generic IC can't be used).
    Returns the .fzp name for add_part. Place it with add_part(pin="connector0", hole="<col>E"): pin 1 goes in row
    E, the chip straddles the centre channel and its top row lands in row F. Repeated names (two GND pins) are
    fine; refer to those pins by connector id (connector0 = pin 1). The part travels inside the .fzz."""
    try:
        fzp = dips.make_dip(chip, labels, pins, title)
    except ValueError as e:
        return str(e)
    _part.cache_clear()
    n = len(labels) if labels else int(pins)
    return (f'{fzp}: {chip}, DIP{n}. Pins: ' +
            ', '.join(f'{i + 1}={lab}' for i, lab in enumerate(labels or [f'pin{i + 1}' for i in range(n)])) +
            f'. Top view, notch left: pins 1-{n // 2} along the bottom (row E) left to right, '
            f'{n // 2 + 1}-{n} along the top (row F) right to left.')


@mcp.tool()
def make_ptc(label: str = 'PTC', pitch: int = 2) -> str:
    """Make a radial PTC resettable fuse (polyfuse): a yellow disc standing on two leads `pitch` holes apart
    (2 = 0.2 in, the usual), with `label` printed on it (e.g. "1.1A" or the part's marking). Pins connector0 and
    connector1 (named "1", "2"), so it can replace sparkfun-poweric-ptc-pth.fzp, whose breadboard image is a bare
    green PCB footprint. Returns the .fzp name for add_part."""
    try:
        fzp = radial.make_ptc(label, pitch)
    except ValueError as e:
        return str(e)
    _part.cache_clear()
    return f'{fzp}: radial PTC fuse marked {label}, leads {pitch} holes apart (connector0, connector1).'


# ---------------------------------------------------------------- KiCad import

def _leg_connectors(fzp):
    """Connector ids of a part's breadboard legs, left to right (unrotated)."""
    part = _part(fzp)
    by_id = {}
    for n, (x, y) in part.pins.items():
        cid = part.ids.get(n, n)
        by_id.setdefault(cid, (x, y))
    return [cid for cid, _ in sorted(by_id.items(), key=lambda kv: (kv[1][0], kv[1][1]))]


def _kicad_choose(ref, c, override=''):
    """Pick a Fritzing part for one KiCad component. Returns {'fzp', 'pins': {pad: connector}, 'value',
    'part_number', 'how'} or {'skip': reason}."""
    pads = sorted(c['pads'], key=kicad_import.pad_sort_key)
    value, fp = c['value'], c['footprint']
    prefix = re.match(r'[A-Za-z]*', ref).group(0).upper()
    two = [p for p in pads if p in ('1', '2')] == ['1', '2'] and len(pads) == 2
    out = {'value': value, 'footprint': fp}

    def by_legs(fzp, how, pn=''):
        legs = _leg_connectors(fzp)
        num = [p for p in pads if p.isdigit()]
        if len(num) != len(legs):
            return None
        return dict(out, fzp=fzp, pins={p: legs[int(p) - 1] for p in num}, part_number=pn, how=how)

    if override:
        if override.lower().endswith('.fzp'):
            if fzgen.find_folder(override) is None:
                return {'skip': f'override {override} is not a Fritzing part'}
            got = by_legs(override, f'override: {override}, pad n = leg n from the left')
            return got or {'skip': f'{override} has a different number of legs from {ref}\'s {len(pads)} pads'}
        c = dict(c, fields=dict(c['fields'], MPN=override))
    # 1. a real part number from the table (leg order checked there)
    for text in [c['fields'].get(k, '') for k in ('MPN', 'Manufacturer Part Number', 'Part Number', 'PN')] + [value]:
        key, e = _pn_lookup(text) if text else (None, None)
        if key:
            if not e.get('fzp'):
                break                       # known part, no Fritzing part with its leg order: module below
            got = by_legs(e['fzp'], f'part number {key} ({"-".join(e["pins"])})', key)
            if got:
                return got
    fpl = fp.lower()
    # 2. two-pin passives and LEDs, by KiCad's standard pin numbering
    if two and prefix == 'R' and 'pot' not in fpl:
        return dict(out, fzp='resistor.fzp', pins={'1': 'connector0', '2': 'connector1'},
                    value=kicad_import.resistance(value), how='resistor')
    if two and prefix in ('D', 'LED') and ('led' in fpl or 'led' in value.lower() or prefix == 'LED'):
        # KiCad LED: pin 1 = K, pin 2 = A
        return dict(out, fzp='LED-generic-5mm_6852162_005.fzp', pins={'1': 'connector0', '2': 'connector1'},
                    how='LED (KiCad pin 1 = cathode)')
    if two and prefix == 'D':
        return dict(out, fzp='diode_1N4001_300mil.fzp', pins={'1': 'connector0', '2': 'connector1'},
                    how='diode (KiCad pin 1 = cathode)')
    if two and prefix == 'C':
        if re.search(r'(^|[:_])cp[_-]|polar|elec|tantal', fpl):
            # KiCad polarised capacitor: pin 1 = +
            return dict(out, fzp='capacitor_electrolytic_small.fzp', pins={'1': 'connector1', '2': 'connector0'},
                        how='electrolytic capacitor (KiCad pin 1 = +)')
        return dict(out, fzp='capacitor_ceramic_100mil.fzp', pins={'1': 'connector0', '2': 'connector1'},
                    how='ceramic capacitor')
    if two and prefix == 'L':
        return dict(out, fzp='inductor.fzp', pins={'1': 'connector0', '2': 'connector1'}, how='inductor')
    if pads == ['1', '2', '3'] and (prefix in ('RV', 'VR', 'POT') or 'potentiometer' in fpl):
        got = by_legs('potentiometer_trimmer_6mm_5.fzp', 'potentiometer (KiCad pin 2 = wiper)')
        if got:
            return got
    # 3. DIP packages: a generated DIP with the KiCad pin names
    m = re.search(r'dip-(\d+)', fpl)
    if m and all(p.isdigit() for p in pads) and len(pads) == int(m.group(1)):
        n = int(m.group(1))
        labels = [c['pinfn'].get(str(i)) or kicad_import.short_label(c['pads'].get(str(i)) or '', 8) or f'pin{i}'
                  for i in range(1, n + 1)]
        labels = [re.sub(r'[^A-Za-z0-9_+/-]', '', lab)[:8] or f'pin{i + 1}' for i, lab in enumerate(labels)]
        fzp = dips.make_dip(value or ref, labels)
        _part.cache_clear()
        return dict(out, fzp=fzp, pins={str(i): f'connector{i - 1}' for i in range(1, n + 1)},
                    how=f'generated DIP-{n}')
    # 4. anything else: a breakout module with one pin per net (connectors, modules, SMD-only parts)
    nets = []
    for p in pads:
        n = c['pads'][p]
        if n and n not in nets:
            nets.append(n)
    nets.sort(key=lambda n: 0 if _GND_NAME.match(n) else 1 if _POS_NAME.match(n) else 2)   # stable: pad order kept
    if not nets:
        return {'skip': 'no pad is connected to anything'}
    labels = [kicad_import.short_label(n) for n in nets]
    fzp = headers.make_header(labels, title=f'{ref} {value}'.strip(), module=f'{ref} {value}'.strip())
    _part.cache_clear()
    return dict(out, fzp=fzp, pins={p: f'connector{nets.index(c["pads"][p])}' for p in pads if c['pads'][p]},
                how=f'generated breakout module, one pin per net ({", ".join(nets)})')


@mcp.tool()
def import_kicad(sketch: str, path: str, breadboard: str = 'Half_breadboard_v2.fzp',
                 overrides: dict[str, str] | None = None, overwrite: bool = False) -> str:
    """Start a breadboard sketch from a KiCad design, so the breadboard picture matches the real board.
    `path`: the .kicad_pcb (best: its pads record the nets of the board as ordered, no KiCad needed), a netlist
    from `kicad-cli sch export netlist` (.xml or .net), or a .kicad_sch (needs kicad-cli).
    Each KiCad part gets a Fritzing part: real part numbers through the part-number table (leg order checked),
    resistors/LEDs/diodes/capacitors as standard through-hole parts (KiCad pin numbering mapped), DIP packages
    as generated DIPs, anything else (USB connectors, modules, SMD-only chips) as a generated breakout module
    with one pin per net. `overrides` = {ref: ".fzp name" or "part number"} to choose differently.
    Nothing is placed yet: place each part with add_part(sketch, ref, fzp="", pin="pad:1", hole=...) (fzp ""
    = the chosen part; "pad:N" = KiCad pad N), wire with add_wire ("R1.pad:2" works too). show_sketch then
    ends with a KiCad check: missing connections, shorts between KiCad nets, parts not placed yet."""
    d = _sk_dir(sketch)
    if (d / f'{sketch}.yaml').exists() and not overwrite:
        return f'Sketch "{sketch}" already exists. Pick another name or pass overwrite=true.'
    if fzgen.find_folder(breadboard) is None:
        return f'No breadboard part {breadboard}. Try search_parts("breadboard").'
    try:
        data = kicad_import.load(path)
    except Exception as e:
        return f'Could not read {path}: {e}'
    overrides = overrides or {}
    parts, lines, skipped = {}, [], []
    for ref in sorted(data['components'], key=kicad_import.pad_sort_key):
        c = data['components'][ref]
        try:
            ch = _kicad_choose(ref, c, overrides.get(ref, ''))
        except Exception as e:
            ch = {'skip': f'{type(e).__name__}: {e}'}
        if 'skip' in ch:
            skipped.append(f'{ref} ({c["value"]}): {ch["skip"]}')
            continue
        parts[ref] = {k: v for k, v in ch.items() if v not in ('', None)}
        pads = ', '.join(f'pad {p}={cid}' for p, cid in sorted(ch['pins'].items(), key=lambda kv: kicad_import.pad_sort_key(kv[0])))
        lines.append(f'  {ref} {c["value"]} [{c["footprint"].split(":")[-1]}] -> {ch["fzp"]} ({ch["how"]}); {pads}')
    nets = {n: [f'{r}.{p}' for r, p in m] for n, m in data['nets'].items()}
    design = {'title': Path(path).stem, 'breadboard': breadboard, 'parts': {}, 'wires': [],
              'kicad': {'source': Path(path).name, 'parts': parts, 'nets': nets}}
    _save(sketch, design)
    out = [f'Created sketch "{sketch}" from {Path(path).name}: {len(parts)} parts to place, {len(nets)} nets.',
           'Parts (KiCad -> Fritzing):'] + lines
    if skipped:
        out += ['Not imported:'] + [f'  {s}' for s in skipped]
    out += ['KiCad nets:'] + [f'  {n}: {" ".join(m)}' for n, m in sorted(nets.items())]
    out.append('Next: add_part(sketch, ref, fzp="", pin="pad:1", hole="..."), then add_wire; show_sketch checks the '
               'breadboard against these nets. Breadboard layout rules: see the README (rails, centre channel).')
    return '\n'.join(out)


def _kicad_pin(design, ref, pin):
    """'pad:2' on an imported part -> its Fritzing connector id; anything else unchanged."""
    if not pin.lower().startswith('pad:'):
        return pin
    k = design.get('kicad', {}).get('parts', {}).get(ref)
    if not k:
        raise ValueError(f'{ref} was not imported from KiCad, so it has no KiCad pads; use its pin names.')
    pad = pin.split(':', 1)[1].strip()
    if pad not in k['pins']:
        raise ValueError(f'{ref} has no connected KiCad pad "{pad}". Pads: {", ".join(sorted(k["pins"], key=kicad_import.pad_sort_key))}')
    return k['pins'][pad]


def _kicad_check(design, nets):
    """Compare the breadboard nets with the KiCad nets. Returns report lines."""
    k = design.get('kicad')
    if not k:
        return []
    placed = design.get('parts', {})
    conn_net = {}                                  # (ref, connector) -> breadboard net index
    for i, (pins, _) in enumerate(nets):
        for pinstr in pins:
            ref, name = pinstr.split('.', 1)
            part = _part(placed[ref]['fzp']) if ref in placed else None
            cid = part.ids.get(name, name) if part else name
            conn_net[(ref, cid)] = i
    want = {}                                       # KiCad net -> {(ref, connector): 'R1.2'}
    for net, members in k['nets'].items():
        for m in members:
            ref, pad = m.split('.', 1)
            kp = k['parts'].get(ref)
            if kp and ref in placed and pad in kp['pins']:
                want.setdefault(net, {}).setdefault((ref, kp['pins'][pad]), m)   # first pad names the pin
    problems = []
    for net, members in sorted(want.items()):
        groups = {}
        for key, label in members.items():
            groups.setdefault(conn_net.get(key, ('alone', key)), []).append(label)
        if len(groups) > 1:
            parts_txt = ' | '.join(' + '.join(sorted(set(g))) for g in groups.values())
            problems.append(f'  NOT CONNECTED: KiCad net {net} is split on the breadboard: {parts_txt}')
    kicad_of = {key: net for net, members in want.items() for key in members}
    for i, (pins, _) in enumerate(nets):
        hit = sorted({kicad_of[key] for key, n in conn_net.items() if n == i and key in kicad_of})
        if len(hit) > 1:
            problems.append(f'  SHORT: KiCad nets {", ".join(hit)} are joined on the breadboard ({" + ".join(pins)})')
        extra = sorted(f'{r}.{c}' for (r, c), n in conn_net.items()
                       if n == i and r in k['parts'] and (r, c) not in kicad_of and len(pins) > 1)
        if extra:
            problems.append(f'  EXTRA: {", ".join(extra)} connected on the breadboard but not in KiCad ({" + ".join(pins)})')
    todo = [r for r in sorted(k['parts'], key=kicad_import.pad_sort_key) if r not in placed]
    lines = [f'KiCad check against {k.get("source", "the KiCad design")}:']
    lines += problems
    if todo:
        lines.append(f'  not placed yet: {", ".join(todo)}')
    if not problems and not todo:
        lines.append(f'  OK: every KiCad net is connected on the breadboard and nothing else is ({len(want)} nets).')
    elif not problems:
        lines.append('  no wrong connections so far.')
    return lines


@mcp.tool()
def show_sketch(sketch: str) -> str:
    """List the sketch's parts and wires, the resulting nets (which part pins are connected through the
    breadboard strips and wires) and any warnings (pins off the holes, two parts in one hole)."""
    return _summary(sketch, _load(sketch))


@mcp.tool()
def list_sketches() -> str:
    """List saved sketches."""
    if not SKETCHES.exists():
        return 'No sketches yet.'
    names = sorted(p.name for p in SKETCHES.iterdir() if (p / f'{p.name}.yaml').exists())
    return '\n'.join(names) if names else 'No sketches yet.'


@mcp.tool()
def render(sketch: str, views: list[str] | None = None, width: int = 1400, schematic_wires: bool = True) -> list:
    """Write the .fzz and have Fritzing export it (Fritzing.exe -svg), then return PNGs of the requested
    views ("breadboard", "schematic", "pcb"; default breadboard + schematic) and the file paths.
    The schematic gets drawn wires for every net between parts (schematic_wires=false leaves Fritzing's
    dashed ratsnest lines instead). Takes ~5-10 s."""
    views = views or ['breadboard', 'schematic']
    design = _load(sketch)
    d = _sk_dir(sketch)
    nets, _, first = _nets(design)
    design = dict(design, schematic=_schematic_layout(design, nets, first))
    if schematic_wires:
        design['schematic_nets'] = first.get('raw_nets', [])
        design['schematic_net_kinds'] = first.get('raw_kinds', [])
    report = {}
    xml = etree.tostring(fzgen.build(design, report), pretty_print=True, xml_declaration=True, encoding='UTF-8')
    fzz = fzgen.write_fzz(d / f'{sketch}.fzz', xml, report)
    for old in d.glob(f'{sketch}_*.svg'):
        old.unlink()
    try:
        r = subprocess.run([str(FRITZING_EXE), '-svg', str(d)], capture_output=True, text=True, timeout=180)
    except subprocess.TimeoutExpired:
        return [f'Fritzing timed out exporting {fzz}.']
    sys.path.insert(0, str(TOOLS))
    import resvg_py
    out = [f'Wrote {fzz}. Fritzing exit code {r.returncode}.'
           + (f' Warnings: {"; ".join(report["warnings"])}' if report['warnings'] else '')]
    for v in views:
        svg = d / f'{sketch}_{v}.svg'
        if not svg.exists():
            out.append(f'No {v} SVG was exported.')
            continue
        png = svg.with_suffix('.png')
        src = _padded_svg(svg) if v != 'breadboard' else svg.read_text(encoding='utf-8', errors='ignore')
        png.write_bytes(bytes(resvg_py.svg_to_bytes(svg_string=src, background='#ffffff', dpi=96.0, width=width)))
        out.append(f'{v}: {png}')
        out.append(Image(path=png))
    out.append('Images exported by Fritzing; credit "created with Fritzing" if shared.')
    return out


if __name__ == '__main__':
    mcp.run()
