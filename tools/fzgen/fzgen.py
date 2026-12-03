"""fzgen: write a Fritzing sketch (.fzz) from a short YAML description.

Proof of concept (2026-12-03). Breadboard view only; Fritzing derives the schematic
and PCB ratsnest from the connections when it opens the file. Uses the same YAML as bbviz
(breadboard, parts with fzp/value/place, wires from/to), so one description drives both.

Usage: python fzgen.py <design.yaml> <out.fzz>
"""
import os
import re
import sys
import zipfile
from pathlib import Path

import svgelements as se
import yaml
from lxml import etree

PARTS = Path(os.environ.get('FRITZING_PARTS', Path(__file__).resolve().parent / 'fritzing-parts'))
# parts fzgen makes itself (labelled pin headers...), same layout as a parts library: fzgen/<name>.fzp and
# svg/fzgen/<view>/<file>.svg. They are packed into every .fzz that uses them, so the sketch opens anywhere.
GENERATED = Path(os.environ.get('FZGEN_GENERATED', Path(__file__).resolve().parent / 'generated'))


def roots():
    return [PARTS, GENERATED]
DPI = 90.0                       # Fritzing scene units: 90 px per inch
WIRE_COLORS = {'red': '#cc1414', 'black': '#404040', 'blue': '#418dd9', 'green': '#47cc79',
               'yellow': '#ffe24d', 'orange': '#ef6100', 'white': '#ffffff', 'purple': '#ab58a2'}
VALUE_PROPERTY = {'ResistorModuleID': 'resistance'}


PART_FOLDERS = ('core', 'contrib', 'user', 'fzgen')


def find_folder(fzp_name):
    """Which parts folder holds this .fzp (core first)."""
    return next((f for f in PART_FOLDERS for r in roots() if (r / f / fzp_name).exists()), None)


def fzp_path(fzp_name):
    """Full path of a part's .fzp in Fritzing's library or in the generated parts."""
    return next((r / f / fzp_name for f in PART_FOLDERS for r in roots() if (r / f / fzp_name).exists()), None)


def svg_path(folder, image):
    """Full path of a view SVG; contrib parts often point into svg/core, so look in every folder."""
    if not image:
        return None
    return next((r / 'svg' / f / image for f in (folder, 'core', 'contrib', 'user', 'fzgen') for r in roots()
                 if (r / 'svg' / f / image).exists()), None)


def rotation(deg, w, h):
    """Qt transform (m11, m12, m21, m22, m31, m32) for a rotation of `deg` degrees (clockwise on screen, as in
    Fritzing) about the centre of a w x h part. Point mapping: x' = m11*x + m21*y + m31, y' = m12*x + m22*y + m32.
    Checked against a 90-degree capacitor in sketches/core/VoltageRegulator_7800series.fzz."""
    c, s = {0: (1, 0), 90: (0, 1), 180: (-1, 0), 270: (0, -1)}[deg % 360]
    cx, cy = w / 2, h / 2
    return c, s, -s, c, cx - (c * cx - s * cy), cy - (s * cx + c * cy)


def transform(deg, flip, w, h):
    """Rotation (as rotation()) followed by an optional mirror about the part's centre: flip='v' mirrors top to
    bottom, flip='h' left to right. Returns None for the identity."""
    deg = int(deg or 0) % 360
    if not deg and not flip:
        return None
    m11, m12, m21, m22, m31, m32 = rotation(deg, w, h)
    cx, cy = w / 2, h / 2                    # rotation is about the centre, so the centre stays put
    if flip in ('v', 'vertical'):
        m12, m22, m32 = -m12, -m22, 2 * cy - m32
    elif flip in ('h', 'horizontal'):
        m11, m21, m31 = -m11, -m21, 2 * cx - m31
    elif flip:
        raise ValueError(f'flip must be v or h, not {flip!r}')
    return m11, m12, m21, m22, m31, m32


def apply(t, x, y):
    m11, m12, m21, m22, m31, m32 = t
    return m11 * x + m21 * y + m31, m12 * x + m22 * y + m32


class Part:
    @staticmethod
    def _guess_dpi(fzp, doc):
        """px-sized SVGs come from different tools (72, 90 or 96 dpi). Pick the dpi that puts the
        smallest pin spacing on a 0.1 in grid."""
        pts = []
        for c in fzp.iter('connector'):
            p = c.find('.//breadboardView/p')
            el = doc.get_element_by_id(p.get('svgId')) if p is not None else None
            if el is not None and hasattr(el, 'bbox') and el.bbox() is not None:
                x0, y0, x1, y1 = el.bbox()
                pts.append(((x0 + x1) / 2, (y0 + y1) / 2))
            if len(pts) > 60:
                break
        dists = sorted(d for i, a in enumerate(pts) for b in pts[i + 1:]
                       if (d := ((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5) > 1)
        if not dists:
            return 90.0
        d = dists[0]
        return min((72.0, 90.0, 96.0), key=lambda dpi: abs(d / dpi - 0.1))

    @staticmethod
    def _svg_size(folder, image):
        """Size in scene px (90/in) of a view's SVG, from its width/height attributes. (0, 0) if unknown."""
        if not image:
            return 0.0, 0.0
        svg = svg_path(folder, image)
        if svg is None:
            return 0.0, 0.0
        text = svg.read_text(encoding='utf-8', errors='ignore')
        tag = re.search(r'<svg\b[^>]*>', text, re.S)
        # plain px: Fritzing reads Illustrator-made files at 72 dpi, everything else at 90
        px_per_in = 72 if 'Illustrator' in text[:3000] else 90
        size = []
        for attr in ('width', 'height'):
            # attribute values may use single or double quotes
            m = re.search(rf'\b{attr}\s*=\s*["\']([0-9.]+)\s*([a-z%]*)["\']', tag.group(0)) if tag else None
            if not m:
                return 0.0, 0.0
            v, unit = float(m.group(1)), m.group(2)
            per_in = {'in': 1, 'mm': 25.4, 'cm': 2.54, 'pt': 72, 'px': px_per_in, '': px_per_in}.get(unit)
            if per_in is None:
                return 0.0, 0.0
            size.append(v / per_in * DPI)
        return tuple(size)

    @staticmethod
    def _schematic_pins(fzp, folder, image):
        """connector id -> (x, y) in scene px of the point where a schematic wire attaches: the centre of the
        pin's terminal element (the outer end of the pin line), else the centre of the pin itself."""
        if not image:
            return {}
        svg = svg_path(folder, image)
        if svg is None:
            return {}
        text = svg.read_text(encoding='utf-8', errors='ignore')
        tag = re.search(r'<svg\b[^>]*>', text, re.S)
        wm = re.search(r'\bwidth\s*=\s*["\'][0-9.]+\s*([a-z%]*)["\']', tag.group(0)) if tag else None
        unit = wm.group(1) if wm else ''
        # svgelements gives user units at 96 px/in for physical units; plain px stay as written
        if unit in ('', 'px'):
            scale = DPI / (72 if 'Illustrator' in text[:3000] else 90)
        else:
            scale = DPI / 96.0
        try:
            doc = se.SVG.parse(str(svg))
        except Exception:
            return {}
        pins = {}
        for c in fzp.iter('connector'):
            p = c.find('.//schematicView/p')
            if p is None:
                continue
            el = None
            for sid in (p.get('terminalId'), p.get('svgId')):
                if sid:
                    e = doc.get_element_by_id(sid)
                    if e is not None and hasattr(e, 'bbox') and e.bbox() is not None:
                        el = e
                        break
            if el is None:
                continue
            x0, y0, x1, y1 = el.bbox()
            pins[c.get('id')] = ((x0 + x1) / 2 * scale, (y0 + y1) / 2 * scale)
        return pins

    def __init__(self, fzp_name):
        self.fzp_name = fzp_name
        folder = find_folder(fzp_name)
        if folder is None:
            raise FileNotFoundError(f'{fzp_name} is not in {PARTS} core, contrib or user, nor in {GENERATED}')
        self.fzp_file = fzp_path(fzp_name)
        self.folder = folder
        fzp = etree.parse(str(self.fzp_file))
        # generated parts that stand up on their leads (radial PTC...) carry <tag>standing</tag>
        self.standing = any((t.text or '').strip() == 'standing' for t in fzp.iter('tag'))
        root = fzp.getroot()
        self.module_id = root.get('moduleId')
        self.title = root.findtext('title')
        bbl = fzp.find('.//breadboardView/layers')
        self.bb_layer = bbl.find('layer').get('layerId')
        sch = fzp.find('.//schematicView/layers')
        self.sch_layer = sch.find('layer').get('layerId') if sch is not None else 'schematic'
        self.sch_w, self.sch_h = self._svg_size(folder, sch.get('image') if sch is not None else None)
        self.sch_pins = self._schematic_pins(fzp, folder, sch.get('image') if sch is not None else None)
        pcb = fzp.find('.//pcbView/layers')
        pcb_layers = [l.get('layerId') for l in pcb.findall('layer')] if pcb is not None else []
        # connections in PCB view sit on copper; the first listed layer is often silkscreen
        self.pcb_layer = 'copper0' if 'copper0' in pcb_layers or not pcb_layers else pcb_layers[0]
        # the breadboard SVG normally sits in svg/<same folder>/, but contrib parts often point into svg/core
        svg = svg_path(folder, bbl.get('image'))
        if svg is None:
            raise FileNotFoundError(f'breadboard image {bbl.get("image")} of {fzp_name} not found')
        raw = svg.read_text(encoding='utf-8', errors='ignore')
        # attribute values may use single or double quotes
        wm = re.search(r'\bwidth\s*=\s*["\']([^"\']*)["\']', re.search(r'<svg\b[^>]*>', raw, re.S).group(0))
        w = wm.group(1) if wm else ''
        doc = se.SVG.parse(str(svg))
        px_per_in = self._guess_dpi(fzp, doc) if re.fullmatch(r'[0-9.]+(px)?', w.strip()) else 96.0
        # body size in scene px (without bendable legs, which are drawn outside the SVG viewport);
        # Fritzing rotates a part about the centre of this box
        self.w = (doc.width or 0) / px_per_in * DPI
        self.h = (doc.height or 0) / px_per_in * DPI
        # body centre, used to tell which end of a bendable leg is the free end
        cx_body, cy_body = (doc.width or 0) / 2, (doc.height or 0) / 2
        self.pins = {}            # connector id/name -> (x, y) in Fritzing scene px, relative to part origin
        self.leg_base = {}        # connector id -> body end of a bendable leg (scene px, relative to part origin)
        self.ids = {}             # name -> connector id
        for c in fzp.iter('connector'):
            p = c.find('.//breadboardView/p')
            if p is None:
                continue
            leg = doc.get_element_by_id(p.get('legId')) if p.get('legId') else None
            if leg is not None and hasattr(leg, 'x1'):
                # Bendable leg (resistors, LEDs, TO-220/TO-92 FETs...): the free end of the leg goes in the
                # hole, not the centre of the pin. The free end is the endpoint farther from the body centre.
                ends = [(leg.x1, leg.y1), (leg.x2, leg.y2)]
                fx, fy = max(ends, key=lambda e: (e[0] - cx_body) ** 2 + (e[1] - cy_body) ** 2)
                bx_, by_ = min(ends, key=lambda e: (e[0] - cx_body) ** 2 + (e[1] - cy_body) ** 2)
                self.leg_base[c.get('id')] = (bx_ / px_per_in * DPI, by_ / px_per_in * DPI)
                self.pins[c.get('id')] = self.pins[c.get('name')] = (fx / px_per_in * DPI, fy / px_per_in * DPI)
                self.ids[c.get('name')] = c.get('id')
                self.ids[c.get('id')] = c.get('id')
                continue
            el = doc.get_element_by_id(p.get('terminalId') or p.get('svgId'))
            if el is None or not hasattr(el, 'bbox') or el.bbox() is None:
                el = doc.get_element_by_id(p.get('svgId'))
            if el is None or not hasattr(el, 'bbox') or el.bbox() is None:
                continue
            x0, y0, x1, y1 = el.bbox()
            pos = ((x0 + x1) / 2 / px_per_in * DPI, (y0 + y1) / 2 / px_per_in * DPI)
            self.pins[c.get('id')] = pos
            self.pins[c.get('name')] = pos
            self.ids[c.get('name')] = c.get('id')
            self.ids[c.get('id')] = c.get('id')
        # A pin name used by more than one connector (GND twice on a header) can't pick a pin: drop it from
        # the name lookup and keep the connector ids it stands for, so errors can say which ids to use.
        by_name = {}
        for c in fzp.iter('connector'):
            if c.get('name') and c.get('name') != c.get('id'):
                by_name.setdefault(c.get('name'), []).append(c.get('id'))
        self.ambiguous = {n: ids for n, ids in by_name.items() if len(ids) > 1}
        for n in self.ambiguous:
            self.ids.pop(n, None)
            self.pins.pop(n, None)


def _route_schematic(nets, placed, sch_pos, new_index, items, link, warnings, sch_xf=None, kinds=None, links=None,
                     ground_bus=None):
    """Draw schematic wires for each net. For every pair of pins the router tries several orthogonal paths
    (straight; L with either corner; a detour above/below or left/right of the symbols in the way) and scores
    them: 1000 per part symbol crossed + 500 per stretch lying on top of another net's wire + 60 per crossing of
    another net's wire + 500 per other net's pin end lying on the path (it would look connected) + 20 per
    stretch hugging a symbol's edge + length + 5 per bend. Nets with the fewest pins are routed first.
    kinds (one per net: 'pos', 'gnd' or 'sig') add 4 per px a supply net runs below its lowest pin, or a ground
    net above its highest pin, so power wires stay on their own side of the circuit.
    Each net is connected as a minimum spanning tree over those scores; a pin may also join the net by a tee
    into a wire of that net already drawn (the wire is split there, so the ends meet as Fritzing needs). A path of n points becomes n-1 wires
    chained end to end (wire connector1 -> next wire connector0), the way Fritzing stores bent wires.
    ground_bus (True, or a y in 0.1 in grid units) draws each 'gnd' net the way schematics usually show ground:
    one horizontal bus below the circuit (default 0.2 in below the lowest ground pin), every ground pin dropping
    straight down onto it (a sideways pin first steps 0.1-0.3 in out). Bus nets are routed first so the other
    nets avoid them. If a drop would cross a symbol, that net falls back to the ordinary router.
    Returns [(modelIndex, (x, y), (x2, y2)), ...]; links are recorded."""
    G = 9.0                                    # 0.1 in grid
    sch_xf = sch_xf or {}

    def local(ref, x, y):                       # symbol coordinates -> scene, with the part's rotation/flip
        t = sch_xf.get(ref)
        if t:
            x, y = apply(t, x, y)
        return sch_pos[ref][0] + x, sch_pos[ref][1] + y

    boxes, full_box = [], {}
    for ref, (part, _, _) in placed.items():
        if ref == 'BB' or not part.sch_w:
            continue
        corners = [local(ref, x, y) for x, y in ((0, 0), (part.sch_w, 0), (0, part.sch_h), (part.sch_w, part.sch_h))]
        xs, ys = [c[0] for c in corners], [c[1] for c in corners]
        boxes.append((min(xs) + 2, min(ys) + 2, max(xs) - 2, max(ys) - 2))
        full_box[ref] = (min(xs), min(ys), max(xs), max(ys))

    def stub(ref, pt):
        """Points 2, 1 and 3 grid steps out of the pin, away from its symbol (the way a pin points): neighbouring
        pins on one side can then turn at different distances instead of sharing one vertical."""
        x0, y0, x1, y1 = full_box.get(ref, (pt[0], pt[1], pt[0], pt[1]))
        d = {(-1, 0): pt[0] - x0, (1, 0): x1 - pt[0], (0, -1): pt[1] - y0, (0, 1): y1 - pt[1]}
        dx, dy = min(d, key=d.get)
        return [(pt[0] + dx * k * G, pt[1] + dy * k * G) for k in (2, 1, 3)]
    drawn = []                                 # (net_no, p, q) segments already placed

    def seg_cross(p, q):
        (x1, y1), (x2, y2) = p, q
        n = 0
        for bx0, by0, bx1, by1 in boxes:
            if abs(y1 - y2) < 0.5 and by0 < y1 < by1 and min(x1, x2) < bx1 and max(x1, x2) > bx0:
                n += 1
            elif abs(x1 - x2) < 0.5 and bx0 < x1 < bx1 and min(y1, y2) < by1 and max(y1, y2) > by0:
                n += 1
        return n

    def seg_overlap(p, q, net_no):
        (x1, y1), (x2, y2) = p, q
        n = 0
        for other, (u1, v1), (u2, v2) in drawn:
            if other == net_no:
                continue
            if abs(y1 - y2) < 0.5 and abs(v1 - v2) < 0.5 and abs(y1 - v1) < 1.5:
                if min(max(x1, x2), max(u1, u2)) - max(min(x1, x2), min(u1, u2)) > 1:
                    n += 1
            if abs(x1 - x2) < 0.5 and abs(u1 - u2) < 0.5 and abs(x1 - u1) < 1.5:
                if min(max(y1, y2), max(v1, v2)) - max(min(y1, y2), min(v1, v2)) > 1:
                    n += 1
        return n

    def seg_crossings(p, q, net_no):
        """Perpendicular crossings with other nets' wires (a crossing without a junction dot)."""
        (x1, y1), (x2, y2) = p, q
        n = 0
        for other, (u1, v1), (u2, v2) in drawn:
            if other == net_no:
                continue
            if abs(y1 - y2) < 0.5 and abs(u1 - u2) < 0.5:            # we're horizontal, it's vertical
                if min(x1, x2) + 0.5 < u1 < max(x1, x2) - 0.5 and min(v1, v2) + 0.5 < y1 < max(v1, v2) - 0.5:
                    n += 1
            elif abs(x1 - x2) < 0.5 and abs(v1 - v2) < 0.5:          # we're vertical, it's horizontal
                if min(y1, y2) + 0.5 < v1 < max(y1, y2) - 0.5 and min(u1, u2) + 0.5 < x1 < max(u1, u2) - 0.5:
                    n += 1
        return n

    def seg_hugs(p, q):
        """A segment running along a symbol's edge (within ~0.05 in) reads as part of the symbol."""
        (x1, y1), (x2, y2) = p, q
        n = 0
        for bx0, by0, bx1, by1 in boxes:
            X0, Y0, X1, Y1 = bx0 - 2, by0 - 2, bx1 + 2, by1 + 2          # the full symbol box
            if abs(y1 - y2) < 0.5 and (abs(y1 - Y0) < 5 or abs(y1 - Y1) < 5):
                if min(max(x1, x2), X1) - max(min(x1, x2), X0) > 3:
                    n += 1
            elif abs(x1 - x2) < 0.5 and (abs(x1 - X0) < 5 or abs(x1 - X1) < 5):
                if min(max(y1, y2), Y1) - max(min(y1, y2), Y0) > 3:
                    n += 1
        return n

    def seg_touches_pin(p, q, net_no):
        """Another net's pin end lying on this segment: looks like a connection that isn't there."""
        (x1, y1), (x2, y2) = p, q
        n = 0
        for other, (px, py) in all_pins:
            if other == net_no or (abs(px - x1) < 0.5 and abs(py - y1) < 0.5) or (abs(px - x2) < 0.5 and abs(py - y2) < 0.5):
                continue
            if abs(y1 - y2) < 0.5 and abs(py - y1) < 1.5 and min(x1, x2) - 0.5 <= px <= max(x1, x2) + 0.5:
                n += 1
            elif abs(x1 - x2) < 0.5 and abs(px - x1) < 1.5 and min(y1, y2) - 0.5 <= py <= max(y1, y2) + 0.5:
                n += 1
        return n

    def on_seg(pt, u, v, tol=1.5):
        (x, y), (x1, y1), (x2, y2) = pt, u, v
        if abs(y1 - y2) < 0.5:
            return abs(y - y1) < tol and min(x1, x2) - tol <= x <= max(x1, x2) + tol
        if abs(x1 - x2) < 0.5:
            return abs(x - x1) < tol and min(y1, y2) - tol <= y <= max(y1, y2) + tol
        return False

    def seg_touches_wire(p, q, net_no):
        """An end of this segment on another net's wire, or another net's wire end on this segment: it would be
        read as a junction, i.e. the two nets drawn shorted."""
        n = 0
        for other, u, v in drawn:
            if other == net_no:
                continue
            n += on_seg(p, u, v) + on_seg(q, u, v) + on_seg(u, p, q) + on_seg(v, p, q)
        return n

    def candidates(a, b):
        if abs(a[0] - b[0]) < 0.5 or abs(a[1] - b[1]) < 0.5:
            yield [a, b]
        yield [a, (b[0], a[1]), b]
        yield [a, (a[0], b[1]), b]
        x0, x1 = min(a[0], b[0]), max(a[0], b[0])
        y0, y1 = min(a[1], b[1]), max(a[1], b[1])
        in_x = [bx for bx in boxes if bx[0] < x1 and bx[2] > x0] or boxes
        in_y = [bx for bx in boxes if bx[1] < y1 and bx[3] > y0] or boxes
        top = min([y0] + [bx[1] for bx in in_x]) - 2 * G
        bottom = max([y1] + [bx[3] for bx in in_x]) + 2 * G
        left = min([x0] + [bx[0] for bx in in_y]) - 2 * G
        right = max([x1] + [bx[2] for bx in in_y]) + 2 * G
        for yd in (round(top / G) * G, round(bottom / G) * G):
            yield [a, (a[0], yd), (b[0], yd), b]
        for xd in (round(left / G) * G, round(right / G) * G):
            yield [a, (xd, a[1]), (xd, b[1]), b]

    kinds = kinds or []
    ylim = {}

    def cost(path, net_no):
        c = 5 * (len(path) - 2)
        kind = kinds[net_no] if net_no < len(kinds) else 'sig'
        if kind in ('pos', 'gnd') and net_no in ylim:
            ys = [pt[1] for pt in path]
            c += 4 * (max(0, max(ys) - ylim[net_no][1]) if kind == 'pos' else max(0, ylim[net_no][0] - min(ys)))
        for p, q in zip(path, path[1:]):
            c += 1000 * seg_cross(p, q) + 500 * seg_overlap(p, q, net_no) + 60 * seg_crossings(p, q, net_no)
            c += 2000 * seg_touches_pin(p, q, net_no) + 20 * seg_hugs(p, q)
            c += 2000 * seg_touches_wire(p, q, net_no)
            c += abs(p[0] - q[0]) + abs(p[1] - q[1])
        return c

    def with_stubs(a, b, sas, sbs):
        yield from candidates(a, b)
        for sa in sas:
            for sb in sbs:
                for inner in candidates(sa, sb):
                    yield [a] + inner + [b]
            for inner in candidates(sa, b):
                yield [a] + inner
        for sb in sbs:
            for inner in candidates(a, sb):
                yield inner + [b]

    def best_path(a, b, net_no, sa=None, sb=None):
        gen = with_stubs(a, b, sa, sb) if sa and sb else candidates(a, b)
        paths = []
        for path in gen:
            clean = [pt for k, pt in enumerate(path) if k == 0 or pt != path[k - 1]]
            # drop middle points that sit on a straight line (stub + same-direction segment)
            keep = [clean[0]]
            for k in range(1, len(clean) - 1):
                p0, p1, p2 = keep[-1], clean[k], clean[k + 1]
                if not ((abs(p0[0] - p1[0]) < 0.5 and abs(p1[0] - p2[0]) < 0.5) or
                        (abs(p0[1] - p1[1]) < 0.5 and abs(p1[1] - p2[1]) < 0.5)):
                    keep.append(p1)
            keep.append(clean[-1])
            paths.append(keep)
        scored = sorted(((cost(pa, net_no), pa) for pa in paths), key=lambda t: t[0])
        if os.environ.get('FZ_ROUTE_DEBUG') and any('USB1.connector1' == n for n in nets[net_no]):
            for c_, pa in scored[:4]:
                print('DEBUG', round(c_), [(round(x), round(y)) for x, y in pa], file=sys.stderr)
        return scored[0]

    net_of = {}
    for net_no, net in enumerate(nets):
        for node in net:
            net_of[node] = net_no
    all_pins = []                   # every schematic pin end; unconnected pins get net None (always 'other')
    for ref, (part, _, _) in placed.items():
        if ref == 'BB':
            continue
        for cid, xy in part.sch_pins.items():
            all_pins.append((net_of.get(f'{ref}.{cid}'), local(ref, *xy)))
    segs = []

    def is_bus(net_no):
        return bool(ground_bus) and net_no < len(kinds) and kinds[net_no] == 'gnd'

    def draw_path(path, net_no, net_segs):
        """Add a polyline as chained wires; return (first wire idx, last wire idx)."""
        first = prev = None
        for p, q in zip(path, path[1:]):
            idx = new_index()
            items[idx] = ('wire', None)
            segs.append((idx, p, q))
            net_segs.append(len(segs) - 1)
            drawn.append((net_no, p, q))
            if prev is None:
                first = idx
            else:
                link(prev, 'connector1', idx, 'connector0')
            prev = idx
        return first, prev

    def route_bus(net_no, pins):
        """Ground bus for one net, below every ground pin or (when its y is given and is above them all) above;
        False (nothing drawn) if a drop would cross a symbol."""
        lowest = max(pt[1] for *_, pt, _ in pins)
        highest = min(pt[1] for *_, pt, _ in pins)
        by = (ground_bus * G) if not isinstance(ground_bus, bool) else lowest + 2 * G
        if by >= lowest + G - 0.5:
            down = 1                                # bus below: drops go down
        elif by <= highest - G + 0.5:
            down = -1                               # bus above: drops go up
        else:
            warnings.append(f'schematic: ground bus at y={by / G:g} is between ground pins; using the ordinary router')
            return False
        drops = []                                  # (pin, path from the pin to the bus)
        for pin in pins:
            idx, cid, pt, stubs = pin
            dx, dy = round((stubs[1][0] - pt[0]) / G), round((stubs[1][1] - pt[1]) / G)
            if (dx, dy) == (0, down):
                options = [[pt, (pt[0], by)]]
            elif dy == 0:
                options = [[pt, (pt[0] + dx * k * G, pt[1]), (pt[0] + dx * k * G, by)] for k in (2, 1, 3)]
            else:
                return False                        # a ground pin facing away from the bus: ordinary router
            best = min(options, key=lambda pa: cost(pa, net_no))
            if any(seg_cross(p, q) for p, q in zip(best, best[1:])):
                return False
            drops.append((pin, best))
        xs = sorted({round(path[-1][0], 3) for _, path in drops})
        net_segs = []
        bus_ends = {}                               # x -> [(wire idx, connector)] meeting there on the bus
        for a, b in zip(xs, xs[1:]):
            first, last = draw_path([(a, by), (b, by)], net_no, net_segs)
            bus_ends.setdefault(a, []).append((first, 'connector0'))
            bus_ends.setdefault(b, []).append((last, 'connector1'))
        meet = {}                                   # drops ending at the same bus point join each other too
        for (idx, cid, pt, _), path in drops:
            first, last = draw_path(path, net_no, net_segs)
            link(first, 'connector0', idx, cid)
            x = round(path[-1][0], 3)
            for e in bus_ends.get(x, []) + meet.get(x, []):
                link(last, 'connector1', *e)
            meet.setdefault(x, []).append((last, 'connector1'))
        return True

    # bus nets first, then simple nets (fewest pins), so bigger nets route around them
    for net_no, net in sorted(enumerate(nets), key=lambda t: (not is_bus(t[0]), len(t[1]))):
        pins = []
        for node in net:
            ref, cid = node.split('.', 1)
            if ref not in placed or ref == 'BB':
                continue
            part, idx, _ = placed[ref]
            if cid not in part.sch_pins:
                warnings.append(f'{ref}.{cid}: no schematic pin position, not wired in the schematic')
                continue
            pt = local(ref, *part.sch_pins[cid])
            pins.append((idx, cid, pt, stub(ref, pt)))
        if len(pins) < 2:
            continue
        ylim[net_no] = (min(pt[1] for *_, pt, _ in pins), max(pt[1] for *_, pt, _ in pins))
        if is_bus(net_no) and route_bus(net_no, pins):
            continue
        # Prim's MST, edge weight = cost of the best route between the two pins; or a tee into this net's wires
        in_tree = [0]
        net_segs = []                          # indices into segs of this net's wires so far

        def tee_points(j):
            """Points on this net's drawn wires where pin j could join: in line with the pin or its stubs."""
            pts = set()
            px, py = pins[j][2]
            for k in net_segs:
                _, (x1, y1), (x2, y2) = segs[k]
                for sx, sy in [(px, py)] + pins[j][3]:
                    if abs(y1 - y2) < 0.5:                 # horizontal wire: drop onto it from above/below
                        x = min(max(sx, min(x1, x2)), max(x1, x2))
                        pts.add((round(x / G) * G if min(x1, x2) < round(x / G) * G < max(x1, x2) else x, y1))
                    elif abs(x1 - x2) < 0.5:               # vertical wire: come in from the side
                        y = min(max(sy, min(y1, y2)), max(y1, y2))
                        pts.add((x1, round(y / G) * G if min(y1, y2) < round(y / G) * G < max(y1, y2) else y))
            return pts

        def join_at(t):
            """Make t a wire end on this net (splitting the wire it lies inside); return the (idx, connector)
            ends there."""
            ends = []
            for k in list(net_segs):
                idx, a_, b_ = segs[k]
                if abs(a_[0] - t[0]) < 0.5 and abs(a_[1] - t[1]) < 0.5:
                    ends.append((idx, 'connector0'))
                elif abs(b_[0] - t[0]) < 0.5 and abs(b_[1] - t[1]) < 0.5:
                    ends.append((idx, 'connector1'))
            if ends:
                return ends
            for k in net_segs:
                idx, a_, b_ = segs[k]
                if on_seg(t, a_, b_, 0.5):
                    idx2 = new_index()
                    items[idx2] = ('wire', None)
                    far = links.pop((idx, 'connector1'), []) if links is not None else []
                    for o in far:                       # the far end now belongs to the second half
                        links[o] = [(idx2, 'connector1') if e == (idx, 'connector1') else e for e in links[o]]
                    if far:
                        links[(idx2, 'connector1')] = far
                    segs[k] = (idx, a_, t)
                    segs.append((idx2, t, b_))
                    net_segs.append(len(segs) - 1)
                    di = drawn.index((net_no, a_, b_))
                    drawn[di] = (net_no, a_, t)
                    drawn.append((net_no, t, b_))
                    link(idx, 'connector1', idx2, 'connector0')
                    return [(idx, 'connector1'), (idx2, 'connector0')]
            return []

        while len(in_tree) < len(pins):
            options = [((best_path(pins[i][2], pins[j][2], net_no, pins[i][3], pins[j][3])), ('pin', i), j)
                       for i in in_tree for j in range(len(pins)) if j not in in_tree]
            if links is not None:
                options += [(best_path(pins[j][2], t, net_no, pins[j][3], [t]), ('tee', t), j)
                            for j in range(len(pins)) if j not in in_tree for t in tee_points(j)]
            (c, path), (how, at), j = min(options, key=lambda t_: t_[0][0])
            in_tree.append(j)
            b_idx, b_con = pins[j][0], pins[j][1]
            if how == 'pin':
                a_idx, a_con = pins[at][0], pins[at][1]
                start = [(a_idx, a_con)]
                end = [(b_idx, b_con)]
            else:                                    # path runs from pin j to the tee point
                start = [(b_idx, b_con)]
                end = join_at(at)
                a_con = f'a wire at {at}'
            prev = None
            for k, (p, q) in enumerate(zip(path, path[1:])):
                idx = new_index()
                items[idx] = ('wire', None)
                segs.append((idx, p, q))
                net_segs.append(len(segs) - 1)
                drawn.append((net_no, p, q))
                if k == 0:
                    for e in start:
                        link(idx, 'connector0', *e)
                else:
                    link(prev, 'connector1', idx, 'connector0')
                prev = idx
            for e in end:
                link(prev, 'connector1', *e)
            if any(seg_cross(p, q) for p, q in zip(path, path[1:])):
                warnings.append(f'schematic: a wire between {a_con} and {b_con} crosses a symbol')
    # final check: the drawn wires, followed end to end, must connect exactly the pins of each net
    if links is not None:
        wire_idx = {idx for idx, _, _ in segs}
        parent = {}

        def root(x):
            parent.setdefault(x, x)
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x
        for idx in wire_idx:
            parent[root((idx, 'connector0'))] = root((idx, 'connector1'))
        for (a_idx, a_con), others in links.items():
            if a_idx in wire_idx:
                for b in others:
                    parent[root((a_idx, a_con))] = root(b)
        pin_key = {}
        for ref, (part, idx, _) in placed.items():
            if ref != 'BB':
                for cid in part.sch_pins:
                    pin_key[f'{ref}.{cid}'] = (idx, cid)
        groups = {}
        for net_no, net in enumerate(nets):
            for node in net:
                if node in pin_key:
                    groups.setdefault(root(pin_key[node]), set()).add(net_no)
        for net_no, net in enumerate(nets):
            roots = {root(pin_key[n]) for n in net if n in pin_key}
            if len(roots) > 1:
                warnings.append(f'schematic: wiring for [{", ".join(net[:3])}] is broken into {len(roots)} pieces')
        for g, ns in groups.items():
            if len(ns) > 1:
                warnings.append(f'schematic: wiring joins {len(ns)} different nets: {sorted(ns)}')
    # final check: two nets whose wires touch look shorted on the drawing, whatever the netlist says
    touching = set()
    for k, (n1, p, q) in enumerate(drawn):
        for n2, u, v in drawn[k + 1:]:
            if n1 != n2 and (on_seg(p, u, v) or on_seg(q, u, v) or on_seg(u, p, q) or on_seg(v, p, q)):
                touching.add(tuple(sorted((n1, n2))))
    for n1, p, q in drawn:
        if seg_touches_pin(p, q, n1):
            hit = [o for o, pt in all_pins if o != n1 and on_seg(pt, p, q) and pt not in (p, q)]
            if hit:
                touching.add((n1, -1))
    for n1, n2 in sorted(touching):
        if n2 == -1:
            a = ', '.join(nets[n1][:3]) + ('...' if len(nets[n1]) > 3 else '')
            warnings.append(f'schematic: a wire of [{a}] runs over another pin end and looks connected to it')
            continue
        a = ', '.join(nets[n1][:3]) + ('...' if len(nets[n1]) > 3 else '')
        b = ', '.join(nets[n2][:3]) + ('...' if len(nets[n2]) > 3 else '')
        warnings.append(f'schematic: wires of two different nets touch and look SHORTED: [{a}] and [{b}]')
    return segs


def schematic_label(view_el, ref, part, pos, t, spec, value_prop, obstacles=None):
    """Show the part's label on the schematic: its name (R4), value (100Ω) and part number when set, the way
    Fritzing's own example sketches do (titleGeometry + displayKey). Upright symbols get it on their right,
    others above their top-left corner."""
    corners = [(x, y) for x in (0, part.sch_w) for y in (0, part.sch_h)]
    if t:
        corners = [apply(t, x, y) for x, y in corners]
    xs, ys = [pos[0] + x for x, _ in corners], [pos[1] + y for _, y in corners]
    texts = [ref] + ([str(spec['part_number'])] if spec.get('part_number') else []) +         ([str(spec['value'])] if value_prop and spec.get('value') else [])
    lines = len(texts)
    tw, th = 4.2 * max(len(x) for x in texts) + 2, 9 * lines   # label size at fontSize 5 (scene px, 9 = 0.1 in)
    x0, y0, x1, y1 = min(xs), min(ys), max(xs), max(ys)
    w, h = x1 - x0, y1 - y0
    spots = {'above': (x0, y0 - th - 2), 'below': (x0, y1 + 2), 'right': (x1 + 3, (y0 + y1) / 2 - th / 2),
             'left': (x0 - tw - 3, (y0 + y1) / 2 - th / 2)}
    order = ['right', 'left', 'above', 'below'] if h > 1.5 * w else ['above', 'below', 'right', 'left']

    def clashes(lx, ly):
        """Wires and other symbols the label box would sit on."""
        bx0, by0, bx1, by1 = lx - 1, ly - 1, lx + tw + 1, ly + th + 1
        n = 0
        for kind, a, b in obstacles or ():
            if kind == 'seg':
                (px, py), (qx, qy) = a, b
                if min(px, qx) <= bx1 and max(px, qx) >= bx0 and min(py, qy) <= by1 and max(py, qy) >= by0:
                    n += 1
            elif kind == 'box' and a != ref:
                ox0, oy0, ox1, oy1 = b
                if ox0 < bx1 and ox1 > bx0 and oy0 < by1 and oy1 > by0:
                    n += 3
        return n
    # each spot, then slid along the symbol's side and further out in 0.1 in steps: the nearest clear one wins
    cands = []
    for rank, k in enumerate(order):
        bx, by = spots[k]
        along = (1, 0) if k in ('above', 'below') else (0, 1)
        out = {'above': (0, -1), 'below': (0, 1), 'right': (1, 0), 'left': (-1, 0)}[k]
        for o in range(0, 4):
            for a in (0, -1, 1, -2, 2, -3, 3):
                x = bx + a * 9 * along[0] + o * 9 * out[0]
                y = by + a * 9 * along[1] + o * 9 * out[1]
                cands.append((clashes(x, y), o * 2 + abs(a) + rank * 0.5, (x, y)))
    lx, ly = min(cands)[2]
    if spec.get('label_at'):                      # placed by hand: top-left corner on a 0.1 in grid point
        lx, ly = spec['label_at'][0] * 9.0, spec['label_at'][1] * 9.0
    tg = etree.SubElement(view_el, 'titleGeometry', visible='true', x=f'{lx:.4f}', y=f'{ly:.4f}', z='7.00000',
                          xOffset=f'{lx - pos[0]:.4f}', yOffset=f'{ly - pos[1]:.4f}', textColor='#000000',
                          fontSize='5')
    etree.SubElement(tg, 'displayKey', key='')
    if spec.get('part_number'):
        etree.SubElement(tg, 'displayKey', key='part number')
    if value_prop and spec.get('value'):
        etree.SubElement(tg, 'displayKey', key=value_prop)


def build(design, report=None):
    """Return the sketch XML. If `report` is a dict, fill it with 'links', 'placed', 'items' and 'warnings'
    (used by the Fritzing MCP to compute nets and report problems)."""
    warnings = []
    next_index = [5000]

    def new_index():
        next_index[0] += 1
        return str(next_index[0])

    module = etree.Element('module', fritzingVersion='1.0.8', icon='.png')
    views = etree.SubElement(module, 'views')
    etree.SubElement(views, 'view', name='breadboardView', backgroundColor='#ffffff', gridSize='0.1in',
                     showGrid='0', alignToGrid='0', viewFromBelow='0', colorWiresByLength='0')
    etree.SubElement(views, 'view', name='schematicView', backgroundColor='#ffffff', gridSize='0.1in',
                     showGrid='1', alignToGrid='1', viewFromBelow='0')
    etree.SubElement(views, 'view', name='pcbView', backgroundColor='#a0a8b3', gridSize='0.05in',
                     showGrid='1', alignToGrid='1', viewFromBelow='0')
    instances = etree.SubElement(module, 'instances')

    # Fritzing stores every connection in all three views of both items, with view-specific layer names
    # (checked against sketches/core/VoltageRegulator_7800series.fzz, Fritzing 1.0.8). Without the
    # schematic/PCB copies the other views show no ratsnest.
    VIEWS = ('breadboardView', 'schematicView', 'pcbView')

    def layer_of(kind, part, view):
        if kind == 'bb':
            return 'breadboardbreadboard'
        if kind == 'wire':
            return {'breadboardView': 'breadboardWire', 'schematicView': 'schematicTrace',
                    'pcbView': 'copper1trace'}[view]
        return {'breadboardView': part.bb_layer, 'schematicView': part.sch_layer, 'pcbView': part.pcb_layer}[view]

    links = {}      # (modelIndex, connectorId) -> list of (modelIndex, connectorId)
    items = {}      # modelIndex -> (kind, part)

    def link(a_idx, a_con, b_idx, b_con):
        links.setdefault((a_idx, a_con), []).append((b_idx, b_con))
        links.setdefault((b_idx, b_con), []).append((a_idx, a_con))

    def write_connectors(view_el, idx, view):
        kind, part = items[idx]
        conns = etree.SubElement(view_el, 'connectors')
        for (a_idx, a_con), others in links.items():
            if a_idx != idx:
                continue
            c = etree.SubElement(conns, 'connector', connectorId=a_con, layer=layer_of(kind, part, view))
            etree.SubElement(c, 'geometry', x='0', y='0')
            cs = etree.SubElement(c, 'connects')
            for b_idx, b_con in others:
                b_kind, b_part = items[b_idx]
                etree.SubElement(cs, 'connect', connectorId=b_con, modelIndex=b_idx,
                                 layer=layer_of(b_kind, b_part, view))

    bb = Part(design['breadboard'])
    bb_idx = new_index()
    items[bb_idx] = ('bb', bb)
    placed = {'BB': (bb, bb_idx, (0.0, 0.0))}
    order = ['BB']

    xforms = {}     # ref -> rotation transform (breadboard view), see rotation()

    def scene_pin(ref, pin):
        part, _, (ox, oy) = placed[ref]
        px, py = part.pins[pin]
        if ref in xforms:
            px, py = apply(xforms[ref], px, py)
        return ox + px, oy + py

    def hole(ref):
        name, pin = ref.split('.', 1)
        part, idx, _ = placed[name]
        return idx, part.ids[pin], scene_pin(name, pin), part

    # parts: one pin lands in one hole; every other pin that lands on a hole is linked too
    hole_lookup = {}
    for name, (x, y) in bb.pins.items():
        if name == bb.ids.get(name):
            hole_lookup[(round(x, 1), round(y, 1))] = name
    for ref, spec in design.get('parts', {}).items():
        part = Part(spec['fzp'])
        offboard = spec.get('offboard')
        if offboard:
            # beside the board: the named pin sits on grid point `at` (0.1 in units from the board's top-left
            # corner; may be negative or past the edge). Nothing plugs into the breadboard.
            pin = offboard['pin']
            hx, hy = offboard['at'][0] * 9.0, offboard['at'][1] * 9.0
        else:
            pin, target = next(iter(spec['place'].items()))
            _, _, (hx, hy), _ = hole(target)
        deg = int(spec.get('rotate', 0)) % 360
        if deg not in (0, 90, 180, 270):
            raise ValueError(f'{ref}: rotate must be 0, 90, 180 or 270')
        px, py = part.pins[pin]
        if deg:
            xforms[ref] = rotation(deg, part.w, part.h)
            px, py = apply(xforms[ref], px, py)
        origin = (hx - px, hy - py)
        idx = new_index()
        items[idx] = ('part', part)
        placed[ref] = (part, idx, origin)
        order.append(ref)
        for cname, cid in part.ids.items():
            if cname != cid:
                continue
            px_, py_ = scene_pin(ref, cid)
            best = min(hole_lookup.items(), key=lambda kv: (kv[0][0] - px_) ** 2 + (kv[0][1] - py_) ** 2)
            dist = ((best[0][0] - px_) ** 2 + (best[0][1] - py_) ** 2) ** 0.5
            if offboard:
                if dist <= 3.0:
                    warnings.append(f'{ref} is meant to be off the board, but its pin {cid} sits on hole '
                                    f'{best[1][3:]}: move it clear of the breadboard')
                continue
            if dist <= 3.0:
                link(idx, cid, bb_idx, best[1])
            else:
                msg = (f'{ref}.{cid} does not land on a breadboard hole '
                       f'(nearest {best[1]}, {dist:.1f} px away)')
                warnings.append(msg)
                print('warning: ' + msg, file=sys.stderr)

    # wires: collect first so every item's connectors can be written in one pass
    wires = []
    for i, w in enumerate(design.get('wires', [])):
        if isinstance(w['from'], (list, tuple)) or isinstance(w['to'], (list, tuple)):
            continue      # off-board terminals are a bbviz drawing aid, not a Fritzing object
        a_idx, a_con, (ax, ay), _ = hole(w['from'])
        b_idx, b_con, (bx, by), _ = hole(w['to'])
        # optional bend points ('via', in 0.1 in grid units from the board's top-left): a bent wire is a chain
        # of straight wires joined end to end, the way Fritzing stores bendpoints
        pts = [(ax, ay)] + [(vx * 9.0, vy * 9.0) for vx, vy in w.get('via', [])] + [(bx, by)]
        prev = None
        for k, (p, q) in enumerate(zip(pts, pts[1:])):
            idx = new_index()
            items[idx] = ('wire', i)                  # design index, so every segment is "Wire<i+1>"
            if k == 0:
                link(idx, 'connector0', a_idx, a_con)
            else:
                link(prev, 'connector1', idx, 'connector0')
            prev = idx
            wires.append((i, idx, p, q, w.get('color', 'blue')))
        link(prev, 'connector1', b_idx, b_con)

    # schematic wires (optional): design['schematic_nets'] = [["R1.connector0", "Q1.connector0", ...], ...]
    # schematic placement per part: {pin, at: [gx, gy] in 0.1 in grid units, rotate, flip} puts that pin on that
    # grid point; [x, y] is a plain origin in scene px; otherwise a default row
    sch_pos, sch_xf = {}, {}
    for n, ref in enumerate(order):
        spec = (design.get('schematic') or {}).get(ref)
        part = placed[ref][0]
        if isinstance(spec, dict):
            t = transform(spec.get('rotate', 0), spec.get('flip'), part.sch_w, part.sch_h)
            pin = part.ids.get(spec['pin'], spec['pin'])
            if pin not in part.sch_pins:
                raise ValueError(f'{ref}: no schematic pin {spec["pin"]}')
            px, py = part.sch_pins[pin]
            if t:
                px, py = apply(t, px, py)
                sch_xf[ref] = t
            gx, gy = spec['at']
            sch_pos[ref] = (gx * 9.0 - px, gy * 9.0 - py)
        elif spec is not None:
            sch_pos[ref] = (float(spec[0]), float(spec[1]))
        else:
            sch_pos[ref] = (n * 120.0, 0.0)
    sch_wires = []          # (idx, (x, y), (x2, y2)) segments, already linked
    if design.get('schematic_nets'):
        sch_wires = _route_schematic(design['schematic_nets'], placed, sch_pos, new_index, items, link, warnings,
                                     sch_xf, kinds=design.get("schematic_net_kinds"), links=links,
                                     ground_bus=design.get('schematic_ground_bus'))

    # what schematic labels must stay clear of: the routed wires and every symbol's outline
    label_obstacles = [('seg', p, q) for _, p, q in sch_wires]
    for r_, (pt_, _, _) in placed.items():
        if r_ == 'BB' or not pt_.sch_w:
            continue
        tf = sch_xf.get(r_)
        cs = [(x, y) for x in (0, pt_.sch_w) for y in (0, pt_.sch_h)]
        cs = [apply(tf, x, y) if tf else (x, y) for x, y in cs]
        px_, py_ = sch_pos[r_]
        label_obstacles.append(('box', r_, (px_ + min(c[0] for c in cs), py_ + min(c[1] for c in cs),
                                            px_ + max(c[0] for c in cs), py_ + max(c[1] for c in cs))))

    # part instances (breadboard first), each with all three views
    for n, ref in enumerate(order):
        part, idx, (ox, oy) = placed[ref]
        title = 'Breadboard1' if ref == 'BB' else ref
        inst = etree.SubElement(instances, 'instance', moduleIdRef=part.module_id, modelIndex=idx,
                                path=part.fzp_name)
        spec = design.get('parts', {}).get(ref, {})
        prop = VALUE_PROPERTY.get(part.module_id)
        if prop and spec.get('value'):
            v = str(spec['value'])
            etree.SubElement(inst, 'property', name=prop, value=v if v.endswith('Ω') else v + 'Ω')
        if spec.get('part_number'):
            etree.SubElement(inst, 'property', name='part number', value=str(spec['part_number']))
        etree.SubElement(inst, 'title').text = title
        vs = etree.SubElement(inst, 'views')
        kind = items[idx][0]
        for view, pos in (('breadboardView', (ox, oy)),
                          ('schematicView', sch_pos[ref]),
                          ('pcbView', (n * 120.0, 0.0))):
            v = etree.SubElement(vs, view, layer=layer_of(kind, part, view))
            g = etree.SubElement(v, 'geometry', z=f'{1.5 if ref == "BB" else 2.5:.5f}',
                                 x=f'{pos[0]:.4f}', y=f'{pos[1]:.4f}')
            t = xforms.get(ref) if view == 'breadboardView' else sch_xf.get(ref) if view == 'schematicView' else None
            if t:
                m11, m12, m21, m22, m31, m32 = t
                etree.SubElement(g, 'transform', m11=f'{m11:g}', m12=f'{m12:g}', m13='0', m21=f'{m21:g}',
                                 m22=f'{m22:g}', m23='0', m31=f'{m31:.4f}', m32=f'{m32:.4f}', m33='1')
            if view == 'schematicView' and ref != 'BB' and part.sch_w and design.get('schematic_labels', True):
                schematic_label(v, ref, part, pos, t, spec, prop, label_obstacles)
            write_connectors(v, idx, view)

    # breadboard wires (wireFlags 64 = ordinary wire), also listed in all three views like Fritzing does
    for i, idx, (ax, ay), (bx, by), color in wires:
        inst = etree.SubElement(instances, 'instance', moduleIdRef='WireModuleID', modelIndex=idx, path='wire.fzp')
        etree.SubElement(inst, 'title').text = f'Wire{i + 1}'
        vs = etree.SubElement(inst, 'views')
        for view, extras in (('breadboardView', dict(mils='22.2222', color=WIRE_COLORS.get(color, '#418dd9'))),
                             ('schematicView', dict(mils='22.2222', color='#7d7d7d')),
                             ('pcbView', dict(mils='11.1111', color='#000000'))):
            v = etree.SubElement(vs, view, layer=layer_of('wire', None, view))
            etree.SubElement(v, 'geometry', z='3.50000', x=f'{ax:.4f}', y=f'{ay:.4f}', x1='0', y1='0',
                             x2=f'{bx - ax:.4f}', y2=f'{by - ay:.4f}', wireFlags='64')
            etree.SubElement(v, 'wireExtras', opacity='1', banded='0', **extras)
            write_connectors(v, idx, view)

    # schematic wires (wireFlags 128 = schematic trace), format copied from Fritzing's example sketches
    for n, (idx, (ax, ay), (bx, by)) in enumerate(sch_wires):
        inst = etree.SubElement(instances, 'instance', moduleIdRef='WireModuleID', modelIndex=idx, path='wire.fzp')
        etree.SubElement(inst, 'title').text = f'SchWire{n + 1}'
        vs = etree.SubElement(inst, 'views')
        for view, extras in (('breadboardView', dict(mils='22.2222', color='#418dd9')),
                             ('schematicView', dict(mils='9.7222', color='#404040')),
                             ('pcbView', dict(mils='11.1111', color='#f28a00'))):
            v = etree.SubElement(vs, view, layer=layer_of('wire', None, view))
            etree.SubElement(v, 'geometry', z='5.50000', x=f'{ax:.4f}', y=f'{ay:.4f}', x1='0', y1='0',
                             x2=f'{bx - ax:.4f}', y2=f'{by - ay:.4f}', wireFlags='128')
            etree.SubElement(v, 'wireExtras', opacity='1', banded='0', **extras)
            write_connectors(v, idx, view)
    if report is not None:
        # breadboard-view geometry for layout checks: each part's body box (legs excluded, rotation applied),
        # each wire's ends, the board's outline; all in scene px
        bodies = {}
        for ref, (part, _, (ox, oy)) in placed.items():
            if ref == 'BB':
                continue
            corners = [(x, y) for x in (0, part.w) for y in (0, part.h)]
            if ref in xforms:
                corners = [apply(xforms[ref], x, y) for x, y in corners]
            xs, ys = [ox + c[0] for c in corners], [oy + c[1] for c in corners]
            bodies[ref] = (min(xs), min(ys), max(xs), max(ys))
        # bendable leads drawn on the board: (ref, connector id, hole end, body end) in scene px
        leads = []
        for ref, (part, _, (ox, oy)) in placed.items():
            if ref == 'BB':
                continue
            for cid, base in part.leg_base.items():
                tip = part.pins[cid]
                if ref in xforms:
                    tip, base = apply(xforms[ref], *tip), apply(xforms[ref], *base)
                leads.append((ref, cid, (ox + tip[0], oy + tip[1]), (ox + base[0], oy + base[1])))
        report.update(leads=leads, links=links, placed=placed, items=items, warnings=warnings, bb_idx=bb_idx,
                      bodies=bodies, board=(0.0, 0.0, bb.w, bb.h),
                      xforms=xforms,
                      bb_wires=[(i, (ax, ay), (bx, by)) for i, _, (ax, ay), (bx, by), _ in wires])
    return module


def write_fzz(out, xml, report):
    """Write the sketch as a .fzz. Parts that aren't in Fritzing's own library (fzgen's generated headers) go
    in the zip too, named the way Fritzing's .fzpz files name them (part.<file>.fzp, svg.<view>.<file>.svg),
    so the sketch opens on any machine."""
    out = Path(out)
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as z:
        z.writestr(out.stem + '.fz', xml)
        done = set()
        for ref, (part, _, _) in report.get('placed', {}).items():
            if part.folder != 'fzgen' or part.fzp_name in done:
                continue
            done.add(part.fzp_name)
            z.write(part.fzp_file, 'part.' + part.fzp_name)
            for image in sorted(set(etree.parse(str(part.fzp_file)).xpath('//layers/@image'))):
                src = svg_path(part.folder, image)
                if src is not None:
                    z.write(src, 'svg.' + image.replace('/', '.'))
    return out


if __name__ == '__main__':
    design = yaml.safe_load(Path(sys.argv[1]).read_text(encoding='utf-8'))
    out = Path(sys.argv[2])
    report = {}
    xml = etree.tostring(build(design, report), pretty_print=True, xml_declaration=True, encoding='UTF-8')
    write_fzz(out, xml, report)
    print(f'wrote {out} ({len(xml)} bytes of sketch XML)')
