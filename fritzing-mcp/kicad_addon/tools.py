"""KiCad add-on for the Fritzing MCP: start a breadboard sketch from a KiCad design and check the breadboard
against the KiCad nets. Optional: the server registers import_kicad only when FRITZING_MCP_KICAD=1. Sketches
that were imported keep working (pad:N pins, the KiCad check) whenever this folder is present."""
import re
from pathlib import Path

from . import reader

S = None            # the server module, set by bind()


def bind(server):
    global S
    S = server



def leg_connectors(fzp):
    """Connector ids of a part's breadboard legs, left to right (unrotated)."""
    part = S._part(fzp)
    by_id = {}
    for n, (x, y) in part.pins.items():
        cid = part.ids.get(n, n)
        by_id.setdefault(cid, (x, y))
    return [cid for cid, _ in sorted(by_id.items(), key=lambda kv: (kv[1][0], kv[1][1]))]


def kicad_choose(ref, c, override=''):
    """Pick a Fritzing part for one KiCad component. Returns {'fzp', 'pins': {pad: connector}, 'value',
    'part_number', 'how'} or {'skip': reason}."""
    pads = sorted(c['pads'], key=reader.pad_sort_key)
    value, fp = c['value'], c['footprint']
    prefix = re.match(r'[A-Za-z]*', ref).group(0).upper()
    two = [p for p in pads if p in ('1', '2')] == ['1', '2'] and len(pads) == 2
    out = {'value': value, 'footprint': fp}

    def by_legs(fzp, how, pn=''):
        legs = leg_connectors(fzp)
        num = [p for p in pads if p.isdigit()]
        if len(num) != len(legs):
            return None
        return dict(out, fzp=fzp, pins={p: legs[int(p) - 1] for p in num}, part_number=pn, how=how)

    if override:
        if override.lower().endswith('.fzp'):
            if S.fzgen.find_folder(override) is None:
                return {'skip': f'override {override} is not a Fritzing part'}
            got = by_legs(override, f'override: {override}, pad n = leg n from the left')
            return got or {'skip': f'{override} has a different number of legs from {ref}\'s {len(pads)} pads'}
        c = dict(c, fields=dict(c['fields'], MPN=override))
    # 1. a real part number from the table (leg order checked there)
    for text in [c['fields'].get(k, '') for k in ('MPN', 'Manufacturer Part Number', 'Part Number', 'PN')] + [value]:
        key, e = S._pn_lookup(text) if text else (None, None)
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
                    value=reader.resistance(value), how='resistor')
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
        labels = [c['pinfn'].get(str(i)) or reader.short_label(c['pads'].get(str(i)) or '', 8) or f'pin{i}'
                  for i in range(1, n + 1)]
        labels = [re.sub(r'[^A-Za-z0-9_+/-]', '', lab)[:8] or f'pin{i + 1}' for i, lab in enumerate(labels)]
        fzp = S.dips.make_dip(value or ref, labels)
        S._part.cache_clear()
        return dict(out, fzp=fzp, pins={str(i): f'connector{i - 1}' for i in range(1, n + 1)},
                    how=f'generated DIP-{n}')
    # 4. anything else: a breakout module with one pin per net (connectors, modules, SMD-only parts)
    nets = []
    for p in pads:
        n = c['pads'][p]
        if n and n not in nets:
            nets.append(n)
    nets.sort(key=lambda n: 0 if S._GND_NAME.match(n) else 1 if S._POS_NAME.match(n) else 2)   # stable: pad order kept
    if not nets:
        return {'skip': 'no pad is connected to anything'}
    labels = [reader.short_label(n) for n in nets]
    fzp = S.headers.make_header(labels, title=f'{ref} {value}'.strip(), module=f'{ref} {value}'.strip())
    S._part.cache_clear()
    return dict(out, fzp=fzp, pins={p: f'connector{nets.index(c["pads"][p])}' for p in pads if c['pads'][p]},
                how=f'generated breakout module, one pin per net ({", ".join(nets)})')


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
    d = S._sk_dir(sketch)
    if (d / f'{sketch}.yaml').exists() and not overwrite:
        return f'Sketch "{sketch}" already exists. Pick another name or pass overwrite=true.'
    if S.fzgen.find_folder(breadboard) is None:
        return f'No breadboard part {breadboard}. Try search_parts("breadboard").'
    try:
        data = reader.load(path)
    except Exception as e:
        return f'Could not read {path}: {e}'
    overrides = overrides or {}
    parts, lines, skipped = {}, [], []
    for ref in sorted(data['components'], key=reader.pad_sort_key):
        c = data['components'][ref]
        try:
            ch = kicad_choose(ref, c, overrides.get(ref, ''))
        except Exception as e:
            ch = {'skip': f'{type(e).__name__}: {e}'}
        if 'skip' in ch:
            skipped.append(f'{ref} ({c["value"]}): {ch["skip"]}')
            continue
        parts[ref] = {k: v for k, v in ch.items() if v not in ('', None)}
        pads = ', '.join(f'pad {p}={cid}' for p, cid in sorted(ch['pins'].items(), key=lambda kv: reader.pad_sort_key(kv[0])))
        lines.append(f'  {ref} {c["value"]} [{c["footprint"].split(":")[-1]}] -> {ch["fzp"]} ({ch["how"]}); {pads}')
    nets = {n: [f'{r}.{p}' for r, p in m] for n, m in data['nets'].items()}
    design = {'title': Path(path).stem, 'breadboard': breadboard, 'parts': {}, 'wires': [],
              'kicad': {'source': Path(path).name, 'parts': parts, 'nets': nets}}
    S._save(sketch, design)
    out = [f'Created sketch "{sketch}" from {Path(path).name}: {len(parts)} parts to place, {len(nets)} nets.',
           'Parts (KiCad -> Fritzing):'] + lines
    if skipped:
        out += ['Not imported:'] + [f'  {s}' for s in skipped]
    out += ['KiCad nets:'] + [f'  {n}: {" ".join(m)}' for n, m in sorted(nets.items())]
    out.append('Next: add_part(sketch, ref, fzp="", pin="pad:1", hole="..."), then add_wire; show_sketch checks the '
               'breadboard against these nets. Breadboard layout rules: see the README (rails, centre channel).')
    return '\n'.join(out)


def kicad_pin(design, ref, pin):
    """'pad:2' on an imported part -> its Fritzing connector id; anything else unchanged."""
    if not pin.lower().startswith('pad:'):
        return pin
    k = design.get('kicad', {}).get('parts', {}).get(ref)
    if not k:
        raise ValueError(f'{ref} was not imported from KiCad, so it has no KiCad pads; use its pin names.')
    pad = pin.split(':', 1)[1].strip()
    if pad not in k['pins']:
        raise ValueError(f'{ref} has no connected KiCad pad "{pad}". Pads: {", ".join(sorted(k["pins"], key=reader.pad_sort_key))}')
    return k['pins'][pad]


def kicad_check(design, nets):
    """Compare the breadboard nets with the KiCad nets. Returns report lines."""
    k = design.get('kicad')
    if not k:
        return []
    placed = design.get('parts', {})
    conn_net = {}                                  # (ref, connector) -> breadboard net index
    for i, (pins, _) in enumerate(nets):
        for pinstr in pins:
            ref, name = pinstr.split('.', 1)
            part = S._part(placed[ref]['fzp']) if ref in placed else None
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
    todo = [r for r in sorted(k['parts'], key=reader.pad_sort_key) if r not in placed]
    lines = [f'KiCad check against {k.get("source", "the KiCad design")}:']
    lines += problems
    if todo:
        lines.append(f'  not placed yet: {", ".join(todo)}')
    if not problems and not todo:
        lines.append(f'  OK: every KiCad net is connected on the breadboard and nothing else is ({len(want)} nets).')
    elif not problems:
        lines.append('  no wrong connections so far.')
    return lines
