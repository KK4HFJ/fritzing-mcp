"""Read the circuit out of a KiCad project: which parts there are and which pads share a net.

Sources (all KiCad 7-10):
  .kicad_pcb  the board file: every pad records its net, so this is the netlist of the board you actually
              ordered, and it needs no KiCad installed.
  .xml        `kicad-cli sch export netlist --format kicadxml` (also has pin names, e.g. "VBUS").
  .net        `kicad-cli sch export netlist` (default s-expression format; also has pin names).
  .kicad_sch  runs kicad-cli (KICAD_CLI, or found on PATH / the default Windows install) to make the .xml.

Result of load(): {'components': {ref: {'value', 'footprint', 'fields': {}, 'pads': {pad: net}, 'pinfn': {pad: name}}},
                   'nets': {net: [(ref, pad), ...]}}
Net names lose KiCad's leading "/" (sheet path); single-pad nets and "unconnected-..." nets are dropped.
"""
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path


# ---------------------------------------------------------------- s-expressions

def _tokens(text):
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c in '()':
            yield c
            i += 1
        elif c == '"':
            j, buf = i + 1, []
            while j < n and text[j] != '"':
                if text[j] == '\\' and j + 1 < n:
                    j += 1
                buf.append(text[j])
                j += 1
            yield ('str', ''.join(buf))
            i = j + 1
        elif c.isspace():
            i += 1
        else:
            j = i
            while j < n and not text[j].isspace() and text[j] not in '()"':
                j += 1
            yield ('atom', text[i:j])
            i = j


def parse_sexpr(text):
    """'(a "b" (c 1))' -> ['a', 'b', ['c', '1']] (strings and atoms both become str)."""
    stack, cur = [], []
    for t in _tokens(text):
        if t == '(':
            stack.append(cur)
            cur = []
        elif t == ')':
            done, cur = cur, stack.pop()
            cur.append(done)
        else:
            cur.append(t[1])
    return cur[0] if cur else []


def _kids(node, name):
    return [k for k in node[1:] if isinstance(k, list) and k and k[0] == name]


def _kid(node, name):
    k = _kids(node, name)
    return k[0] if k else None


def _val(node, name, default=''):
    k = _kid(node, name)
    return k[1] if k is not None and len(k) > 1 and isinstance(k[1], str) else default


# ---------------------------------------------------------------- readers

_ESCAPES = {'{slash}': '/', '{backslash}': '\\', '{colon}': ':', '{space}': ' ', '{tab}': ' ', '{lt}': '<', '{gt}': '>',
            '{dblquote}': '"', '{quote}': "'", '{comma}': ',', '{brace}': '{', '{return}': ' '}


def _clean_net(name):
    name = (name or '').strip()
    for k, v in _ESCAPES.items():
        name = name.replace(k, v)
    return name[1:] if name.startswith('/') else name


def short_label(net, width=10):
    """Pin label for a net: last sheet-path part; KiCad's automatic 'Net-(D10-Pad2)' / 'Net-(D10-K)' -> 'D10-2' /
    'D10-K'; at most `width` characters."""
    n = net.rsplit('/', 1)[-1] if '/' in net and not net.startswith('Net-(') else net
    m = re.fullmatch(r'(?:unconnected-)?Net-\((.+)\)', n)
    if m:
        n = m.group(1).replace('-Pad', '-')
    return n[:width]


def _finish(components):
    nets = {}
    for ref, c in components.items():
        for pad, net in c['pads'].items():
            if net and not net.lower().startswith('unconnected-'):
                nets.setdefault(net, [])
                if (ref, pad) not in nets[net]:
                    nets[net].append((ref, pad))
    nets = {n: m for n, m in nets.items() if len(m) > 1}
    for c in components.values():
        c['pads'] = {p: (n if n in nets else '') for p, n in c['pads'].items()}
    return {'components': components, 'nets': nets}


def read_pcb(path):
    root = parse_sexpr(Path(path).read_text(encoding='utf-8'))
    comps = {}
    for fp in _kids(root, 'footprint'):
        props = {p[1]: p[2] for p in _kids(fp, 'property') if len(p) > 2}
        # KiCad 5/6 boards keep the reference in fp_text
        for t in _kids(fp, 'fp_text'):
            if len(t) > 2 and t[1] in ('reference', 'value'):
                props.setdefault(t[1].capitalize(), t[2])
        ref = props.get('Reference', '')
        if not ref or ref.startswith('#') or _kid(fp, 'attr') and 'board_only' in _kid(fp, 'attr'):
            continue
        pads, pinfn = {}, {}
        for pad in _kids(fp, 'pad'):
            num = pad[1] if len(pad) > 1 else ''
            if not num:
                continue                                  # mounting holes etc. have no number
            net = _kid(pad, 'net')
            name = _clean_net(net[-1]) if net is not None and len(net) > 1 else ''
            if name and (num not in pads or not pads[num]):
                pads[num] = name
            pads.setdefault(num, '')
            fn = _val(pad, 'pinfunction')
            if fn:
                pinfn[num] = fn
        comps[ref] = {'value': props.get('Value', ''), 'footprint': fp[1] if len(fp) > 1 else '',
                      'fields': {k: v for k, v in props.items() if k not in ('Reference', 'Value')},
                      'pads': pads, 'pinfn': pinfn}
    return _finish(comps)


def read_netlist_sexpr(path):
    root = parse_sexpr(Path(path).read_text(encoding='utf-8'))
    comps = {}
    for comp in _kids(_kid(root, 'components') or [], 'comp'):
        fields = {}
        for f in _kids(_kid(comp, 'fields') or [], 'field'):
            nm = _val(f, 'name')
            if nm:
                fields[nm] = f[-1] if isinstance(f[-1], str) else ''
        for p in _kids(comp, 'property'):
            fields.setdefault(_val(p, 'name'), _val(p, 'value'))
        comps[_val(comp, 'ref')] = {'value': _val(comp, 'value'), 'footprint': _val(comp, 'footprint'),
                                    'fields': fields, 'pads': {}, 'pinfn': {}}
    for net in _kids(_kid(root, 'nets') or [], 'net'):
        name = _clean_net(_val(net, 'name'))
        for node in _kids(net, 'node'):
            ref, pin = _val(node, 'ref'), _val(node, 'pin')
            if ref in comps:
                comps[ref]['pads'][pin] = name
                fn = _val(node, 'pinfunction')
                if fn and fn != '~':
                    comps[ref]['pinfn'][pin] = fn
    return _finish(comps)


def read_netlist_xml(path):
    from lxml import etree
    root = etree.parse(str(path)).getroot()
    comps = {}
    for comp in root.iter('comp'):
        fields = {f.get('name'): (f.text or '') for f in comp.iter('field')}
        for p in comp.iter('property'):
            fields.setdefault(p.get('name'), p.get('value') or '')
        comps[comp.get('ref')] = {'value': comp.findtext('value') or '', 'footprint': comp.findtext('footprint') or '',
                                  'fields': fields, 'pads': {}, 'pinfn': {}}
    for net in root.iter('net'):
        name = _clean_net(net.get('name'))
        for node in net.iter('node'):
            ref, pin = node.get('ref'), node.get('pin')
            if ref in comps:
                comps[ref]['pads'][pin] = name
                fn = node.get('pinfunction')
                if fn and fn != '~':
                    comps[ref]['pinfn'][pin] = fn
    return _finish(comps)


def find_kicad_cli():
    for cand in (os.environ.get('KICAD_CLI'), shutil.which('kicad-cli'),
                 os.path.expandvars(r'%LOCALAPPDATA%\Programs\KiCad\10.0\bin\kicad-cli.exe'),
                 r'C:\Program Files\KiCad\10.0\bin\kicad-cli.exe', r'C:\Program Files\KiCad\9.0\bin\kicad-cli.exe'):
        if cand and Path(cand).is_file():
            return cand
    return None


def load(path):
    path = Path(path)
    if not path.is_file():
        raise ValueError(f'No file {path}')
    suffix = path.suffix.lower()
    if suffix == '.kicad_pcb':
        return read_pcb(path)
    if suffix == '.xml':
        return read_netlist_xml(path)
    if suffix == '.net':
        return read_netlist_sexpr(path)
    if suffix == '.kicad_sch':
        cli = find_kicad_cli()
        if not cli:
            raise ValueError('kicad-cli not found (set KICAD_CLI). Pass the .kicad_pcb instead, or a netlist made '
                             'with: kicad-cli sch export netlist --format kicadxml -o board.xml board.kicad_sch')
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / 'netlist.xml'
            r = subprocess.run([cli, 'sch', 'export', 'netlist', '--format', 'kicadxml', '-o', str(out), str(path)],
                               capture_output=True, text=True, timeout=120)
            if r.returncode or not out.exists():
                raise ValueError(f'kicad-cli failed: {(r.stderr or r.stdout).strip()[:400]}')
            return read_netlist_xml(out)
    raise ValueError('Give a .kicad_pcb, .kicad_sch, or a KiCad netlist (.xml or .net).')


# ---------------------------------------------------------------- helpers for mapping

def resistance(value):
    """KiCad resistor value -> Fritzing style: '4K7' -> '4.7k', '100R' -> '100', '10kΩ' -> '10k'."""
    v = str(value).strip().replace('Ω', '').replace('ohm', '').replace('Ohm', '').strip()
    m = re.fullmatch(r'(\d+)([RrKkMm])(\d+)', v)
    if m:
        unit = {'r': '', 'k': 'k', 'm': 'M'}[m.group(2).lower()]
        return f'{m.group(1)}.{m.group(3)}{unit}'
    m = re.fullmatch(r'([\d.]+)\s*([RrKkMm]?)', v)
    if m:
        unit = {'': '', 'r': '', 'k': 'k', 'm': 'M'}[m.group(2).lower()]
        return f'{m.group(1)}{unit}'
    return v


def pad_sort_key(pad):
    m = re.fullmatch(r'([A-Za-z]*)(\d+)', pad)
    return (m.group(1), int(m.group(2))) if m else (pad, 0)
