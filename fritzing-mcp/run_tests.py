"""Pass/fail tests for the Fritzing MCP. Plain Python, no pytest needed:

    python run_tests.py            # in-process checks + MCP over stdio (about a minute)
    python run_tests.py --render   # also has Fritzing export the views of a test sketch (slower)

Exit code 0 = all passed. Each test prints PASS/FAIL with the reason. Test sketches are rebuilt from scratch;
the published sketch power_cycler_channel is only read, never changed.
The older scripts (test_client.py, test_rotation.py, test_tidy_layout.py) are demos that print;
this file is the one that checks.
"""
import asyncio
import shutil
import sys
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import server as S  # noqa: E402

TESTS = []


def test(fn):
    TESTS.append(fn)
    return fn


def nets_of(sketch):
    """{frozenset(pins): holes}, warnings, tidy notes."""
    nets, warnings, rep = S._nets(S._load(sketch))
    return {frozenset(p): h for p, h in nets}, warnings, rep['tidy']


def net_with(nets, pin):
    found = [n for n in nets if pin in n]
    assert found, f'no net contains {pin}'
    return found[0]


def hole_of(nets, pin):
    holes = nets[net_with(nets, pin)]
    assert len(holes) == 1, f'{pin}: expected one hole, got {holes}'
    return holes[0]


def fresh(name):
    S.create_sketch(name, overwrite=True)
    return name


def cleanup(*names):
    for n in names:
        shutil.rmtree(HERE / 'sketches' / n, ignore_errors=True)


# ---------------------------------------------------------------- published sketch (read only)

@test
def published_power_cycler_nets():
    nets, warnings, tidy = nets_of('power_cycler_channel')
    want = [
        {'F1.connector0', 'Q1.drain'},
        {'F1.connector1', 'USB1.VBUS_OUT'},
        {'J1.GND', 'Q3.source', 'R1.connector1', 'R5.connector0', 'USB1.connector3'},
        {'J1.PORT1', 'R4.connector1'},
        {'Q1.gate', 'Q2.C', 'R1.connector0'},
        {'Q1.source', 'Q2.E', 'R2.connector1', 'USB1.VBUS_IN'},
        {'Q2.B', 'R2.connector0', 'R3.connector0'},
        {'Q3.drain', 'R3.connector1'},
        {'Q3.gate', 'R4.connector0', 'R5.connector1'},
    ]
    assert set(nets) == {frozenset(w) for w in want}, f'nets changed: {sorted(map(sorted, nets))}'
    assert not warnings, warnings
    assert not tidy, tidy


@test
def published_power_cycler_part_numbers():
    d = S._load('power_cycler_channel')
    for ref, pn in (('Q1', 'SUP70101EL-GE3'), ('Q2', '2N3906'), ('Q3', 'IRL520')):
        assert d['parts'][ref].get('part_number') == pn, ref
        key, e = S._pn_lookup(pn)
        assert e['fzp'] == d['parts'][ref]['fzp'], f'{ref}: {pn} needs {e["fzp"]}'


@test
def schematic_signal_flow():
    d = dict(S._load('power_cycler_channel'))
    d.pop('schematic', None)                                 # the automatic layout, not the hand placement
    nets, _, rep = S._nets(d)
    pos = S._schematic_layout(d, nets, rep)

    def xy(r):
        v = pos[r]
        return (v['at'][0] * S.GRID, v['at'][1] * S.GRID) if isinstance(v, dict) else tuple(v)
    chain = ['J1', 'R4', 'Q3', 'R3', 'Q2', 'Q1', 'F1', 'USB1']
    xs = [xy(r)[0] for r in chain]
    assert xs == sorted(xs) and len(set(xs)) == len(xs), f'chain not left to right: {dict(zip(chain, xs))}'
    # resistors across two pins of one transistor lie flat beside the supply-side pin (Steve's preference)
    for r in ('R2', 'R5'):
        assert isinstance(pos[r], dict) and pos[r]['rotate'] in (0, 180), f'{r} should lie flat'
    assert xy('R1')[1] > xy('Q1')[1], 'pull-down R1 should sit below Q1'
    assert isinstance(pos['R1'], dict) and pos['R1']['rotate'] in (90, 270), 'pull-down R1 should stand up'
    assert pos['Q1'].get('flip') == 'v', 'high-side P-FET Q1 should have its source up'
    assert isinstance(pos['J1'], dict) and pos['J1'].get('flip') == 'h', 'input header should face the circuit'


@test
def schematic_routing_has_no_false_connections():
    """The automatic power-cycler schematic: no wires of two nets touching (Steve saw VBUS_IN and VBUS_OUT drawn
    shorted), no wire over an unwired pin end, no wire through a symbol; the PTC level with VBUS_OUT."""
    d = dict(S._load('power_cycler_channel'))
    d.pop('schematic', None)
    nets, _, first = S._nets(d)
    d['schematic'] = S._schematic_layout(d, nets, first)
    d['schematic_nets'] = first.get('raw_nets', [])
    d['schematic_net_kinds'] = first.get('raw_kinds', [])
    report = {}
    S.fzgen.build(d, report)
    bad = [w for w in report['warnings'] if w.startswith('schematic:')]
    assert not bad, bad
    placed = report['placed']

    def pin_y(ref, cid):
        part, spec = placed[ref][0], d['schematic'][ref]
        if isinstance(spec, dict):
            t = S.fzgen.transform(spec['rotate'], spec.get('flip'), part.sch_w, part.sch_h)
            ay = S.fzgen.apply(t, *part.sch_pins[spec['pin']])[1]
            return spec['at'][1] * S.GRID - ay + S.fzgen.apply(t, *part.sch_pins[cid])[1]
        return spec[1] + part.sch_pins[cid][1]
    assert abs(pin_y('F1', 'connector1') - pin_y('USB1', 'connector2')) < 1, 'PTC should be level with VBUS_OUT'
    assert abs(pin_y('J1', 'connector4') - pin_y('R4', 'connector1')) < 1, 'PORT1 should be level with R4'


@test
def schematic_ground_bus_and_labels():
    """power_cycler_clean (hand placed, schematic_ground_bus: true, some labels placed by hand): no schematic
    warnings; the file's schematic wiring connects exactly the breadboard nets; every ground pin drops onto one
    horizontal bus below everything else; hand-placed labels land where asked."""
    import tempfile
    d = dict(S._load('power_cycler_clean'))
    nets, _, first = S._nets(d)
    d['schematic'] = S._schematic_layout(d, nets, first)
    d['schematic_nets'] = first.get('raw_nets', [])
    d['schematic_net_kinds'] = first.get('raw_kinds', [])
    report = {}
    from lxml import etree
    root = S.fzgen.build(d, report)
    bad = [w for w in report['warnings'] if w.startswith('schematic:')]
    assert not bad, bad
    with tempfile.TemporaryDirectory() as tmp:
        xml = etree.tostring(root, pretty_print=True, xml_declaration=True, encoding='UTF-8')
        fzz = S.fzgen.write_fzz(Path(tmp) / 'bus.fzz', xml, report)
        got = schematic_nets_in_fzz(fzz)
    want = {frozenset(n) for n in first['raw_nets'] if len(n) > 1}
    assert got == want, f'file nets differ: extra {got - want}, missing {want - got}'
    # the ground net's wires: horizontal ones all on one y, which is below every other schematic wire
    gnd = next(n for n, k in zip(first['raw_nets'], first['raw_kinds']) if k == 'gnd')
    title = {i.get('modelIndex'): i.findtext('title') for i in root.iter('instance')}
    pin_wires, segs = {}, []
    for inst in root.iter('instance'):
        if inst.get('moduleIdRef') != 'WireModuleID':
            continue
        g = inst.find('views/schematicView/geometry')
        if g is None or not int(g.get('wireFlags', '0')) & 128:
            continue
        x, y = float(g.get('x')), float(g.get('y'))
        segs.append((inst.get('modelIndex'), (x + float(g.get('x1')), y + float(g.get('y1'))),
                     (x + float(g.get('x2')), y + float(g.get('y2')))))
        for c in inst.iter('connect'):
            if title.get(c.get('modelIndex')) not in (None,) and 'schematic' in (c.get('layer') or ''):
                pin_wires.setdefault(inst.get('modelIndex'), set()).add(f"{title[c.get('modelIndex')]}.{c.get('connectorId')}")
    gnd_set = set(gnd)
    gnd_idx = {i for i, pins in pin_wires.items() if pins & gnd_set}
    # grow to every wire chained to a ground pin's wire
    ends = {}
    for i, a, b in segs:
        for pt in (a, b):
            ends.setdefault((round(pt[0], 2), round(pt[1], 2)), set()).add(i)
    grow = True
    while grow:
        grow = False
        for i, a, b in segs:
            if i in gnd_idx:
                for pt in (a, b):
                    new = ends[(round(pt[0], 2), round(pt[1], 2))] - gnd_idx
                    if new:
                        gnd_idx |= new
                        grow = True
    # sideways ground pins step 0.1-0.3 in out before dropping; those short pin stubs aren't the bus
    horiz = {round(a[1], 2) for i, a, b in segs if i in gnd_idx and abs(a[1] - b[1]) < 0.5
             and not (i in pin_wires and abs(a[0] - b[0]) <= 3 * 9 + 0.5)}
    assert len(horiz) == 1, f'ground should be one bus, got horizontal runs at {sorted(horiz)}'
    bus_y = horiz.pop()
    others = [max(a[1], b[1]) for i, a, b in segs if i not in gnd_idx]
    assert bus_y > max(others), 'the ground bus should be below every other wire'
    for ref, spec in d['parts'].items():
        if spec.get('label_at'):
            inst = next(i for i in root.iter('instance') if i.findtext('title') == ref)
            tg = inst.find('views/schematicView/titleGeometry')
            assert abs(float(tg.get('x')) - spec['label_at'][0] * 9) < 0.01 and \
                abs(float(tg.get('y')) - spec['label_at'][1] * 9) < 0.01, f'{ref} label not where asked'


# ---------------------------------------------------------------- layout check

@test
def tidy_layout_is_clean():
    import test_tidy_layout  # noqa: F401  builds pc_tidy_trial
    nets, warnings, tidy = nets_of('pc_tidy_trial')
    assert not warnings, warnings
    assert not tidy, tidy
    assert frozenset({'Q3.drain', 'R3.connector1'}) in nets
    cleanup('pc_tidy_trial')


@test
def layout_flags_problems():
    n = fresh('t_layout')
    S.add_part(n, 'R1', 'resistor.fzp', 'connector0', '5J')
    S.add_part(n, 'R2', 'resistor.fzp', 'connector0', '5J')          # same hole as R1
    S.add_part(n, 'R3', 'resistor.fzp', 'connector0', '20G', '', 90)   # rotated across the channel: fine
    _, warnings, _ = nets_of(n)
    assert any('5J' in w and 'more than one part pin' in w for w in warnings), warnings
    cleanup(n)


# ---------------------------------------------------------------- placement and rotation

@test
def rotation_and_dip_placement():
    import test_rotation  # noqa: F401  builds rot_dip_test
    nets, warnings, _ = nets_of('rot_dip_test')
    expect = {
        'U1.connector7': '5F', 'U1.Ground': '5E', 'U1.Trigger': '6E', 'U1.Output': '7E', 'U1.Reset': '8E',
        'U1.Discharge': '6F', 'U1.Threshold': '7F', 'U1.connector4': '8F',   # 555 straddles the channel
        'R1.connector1': '16J',                                               # 0.4 in horizontal
        'R2.connector1': '12D',                                               # rotated 90: down across the channel
        'LED1.cathode': '18J', 'LED1.anode': '19J',
        'LED2.cathode': '20A', 'LED2.anode': '19A',                           # 180: mirrored
        'Q1.gate': '24A', 'Q1.drain': '23A', 'Q1.source': '22A',              # 180: leg order reversed
    }
    for pin, hole in expect.items():
        got = [h for net, hs in nets.items() if pin in net for h in hs]
        assert hole in got, f'{pin}: expected in {hole}, nets give {got}'
    # deliberate in this sketch: R3 in one strip, Q2 standing in one column
    assert sorted(w.split()[0] for w in warnings if 'shorted' in w) == ['Q2', 'R3'], warnings
    cleanup('rot_dip_test')


@test
def error_paths_explain():
    n = fresh('t_errors')
    out = S.add_part(n, 'R1', 'resistor.fzp', 'nope', '5A')
    assert 'nope' in out and 'Traceback' not in out, out
    out = S.add_part(n, 'R1', 'resistor.fzp', 'connector0', '99Q')
    assert '99Q' in out, out
    out = S.add_wire(n, '1A', '8X')
    assert 'gaps' in out or 'No hole' in out, out
    out = S.add_part(n, 'R1', 'no_such_part.fzp', 'connector0', '5A')
    assert 'Traceback' not in out, out
    assert 'No parts match' in S.search_parts('zzqqxx-nothing')
    cleanup(n)


# ---------------------------------------------------------------- part numbers

@test
def part_number_table_matches_legs():
    for key, e in S._pn_table().items():
        if e.get('fzp'):
            assert S._leg_order(e['fzp']) == [p.upper() for p in e['pins']], \
                f'{key}: {e["fzp"]} legs {S._leg_order(e["fzp"])} != {e["pins"]}'


@test
def part_number_lookup():
    assert S._pn_lookup('IRLZ44NPBF')[0] == 'IRLZ44N'
    assert S._pn_lookup('2N3904BU')[0] == '2N3904'
    assert S._pn_lookup('LM7805')[0] == 'L7805'
    assert S._pn_lookup('NE555')[0] is None
    assert 'No Fritzing part' in S.part_number('2N7000')
    assert '2N7000' in S.search_parts('2N7000')


@test
def add_part_refuses_wrong_leg_order():
    n = fresh('t_pn')
    out = S.add_part(n, 'Q1', 'sparkfun-discretesemi-mosfet-nchannel-pth.fzp', 'D', '10J', part_number='2N7000')
    assert 'not the matching part' in out, out
    out = S.add_part(n, 'U1', 'sparkfun-poweric-v_reg_78xx-sink.fzp', 'IN', '10J', part_number='L7805CV')
    assert 'v_reg_78xx-side' in out, out
    assert 'Q1' not in S._load(n).get('parts', {})
    out = S.add_part(n, 'Q2', 'transistor_signal_NPN_TO92_EBC.fzp', 'E', '10J', part_number='2N3904BU')
    assert '[2N3904BU]' in out, out
    cleanup(n)


# ---------------------------------------------------------------- generated parts

@test
def make_dip_pin_positions():
    fz = S.make_dip('NE555', ['GND', 'TRIG', 'OUT', 'RESET', 'CTRL', 'THR', 'DIS', 'VCC']).split(':')[0]
    n = fresh('t_dip')
    S.add_part(n, 'U1', fz, 'connector0', '10E')
    nets, warnings, _ = nets_of(n)
    want = {'GND': '10E', 'TRIG': '11E', 'OUT': '12E', 'RESET': '13E',
            'CTRL': '13F', 'THR': '12F', 'DIS': '11F', 'VCC': '10F'}
    for name, hole in want.items():
        assert hole_of(nets, f'U1.{name}') == hole, f'{name} not in {hole}'
    assert not warnings, warnings
    cleanup(n)


@test
def make_dip_rejects_and_repeats():
    assert 'even number' in S.make_dip('X', pins=7)
    assert 'even number' in S.make_dip('X', pins=2)
    assert 'label' in S.make_dip('X', ['A', '', 'C', 'D'])
    fz = S.make_dip('L293D', ['EN12', '1A', '1Y', 'GND', 'GND', '2Y', '2A', 'VCC2',
                              'EN34', '3A', '3Y', 'GND', 'GND', '4Y', '4A', 'VCC1']).split(':')[0]
    n = fresh('t_dip_rep')
    S.add_part(n, 'U1', fz, 'connector0', '5E')
    out = S.add_wire(n, 'U1.GND', '5Z')
    assert 'connector3' in out and 'give the connector id' in out, out
    out = S.add_wire(n, 'U1.connector3', '9X')
    assert 'U1.connector3' in out, out
    cleanup(n)


@test
def make_header_module():
    fz = S.make_header(['GND', 'VBUS_IN', 'VBUS_OUT', 'GND'], 'test', 'Test module').split(':')[0]
    part = S._part(fz)
    assert 'GND' in part.ambiguous and 'VBUS_IN' in part.pins


# ---------------------------------------------------------------- MCP over stdio

@test
def mcp_stdio_lists_tools():
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    async def run(kicad):
        # the MCP client passes only a minimal environment to the server; keep FRITZING_* settings
        import os
        env = {k: v for k, v in os.environ.items() if k != 'FRITZING_MCP_KICAD'}
        if kicad:
            env['FRITZING_MCP_KICAD'] = '1'
        params = StdioServerParameters(command=sys.executable, args=[str(HERE / 'server.py')], env=env)
        async with stdio_client(params) as (r, w), ClientSession(r, w) as s:
            await s.initialize()
            names = {t.name for t in (await s.list_tools()).tools}
            res = await s.call_tool('part_number', {'part_number': 'TIP120'})
            return names, res.content[0].text
    names, text = asyncio.run(run(False))
    want = {'search_parts', 'part_info', 'part_number', 'create_sketch', 'add_part', 'add_wire', 'remove',
            'place_schematic', 'place_offboard', 'make_header', 'make_dip', 'show_sketch', 'list_sketches', 'render'}
    assert want <= names, f'missing tools: {want - names}'
    assert 'import_kicad' not in names, 'KiCad add-on is opt-in: import_kicad must be off by default'
    assert 'basic_power_transistor_npn' in text, text
    names_k, _ = asyncio.run(run(True))
    assert names_k == names | {'import_kicad'}, names_k ^ names


@test
def mcp_http_needs_token():
    """HTTP mode (FRITZING_MCP_TRANSPORT=http): refuses to start without a token; 401 without or with a wrong
    token; a foreign Host header is refused; with the token an MCP client lists the tools."""
    import os, socket, subprocess, time, urllib.request, urllib.error
    from mcp import ClientSession
    from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client
    base = {k: v for k, v in os.environ.items() if not k.startswith('FRITZING_MCP_')}
    base['FRITZING_MCP_TRANSPORT'] = 'http'
    r = subprocess.run([sys.executable, str(HERE / 'server.py')], env=base, capture_output=True, text=True, timeout=60)
    assert r.returncode != 0 and 'FRITZING_MCP_TOKEN' in r.stderr, (r.returncode, r.stderr[-300:])
    with socket.socket() as so:
        so.bind(('127.0.0.1', 0))
        port = so.getsockname()[1]
    token = 'test-token-0123456789abcdef'
    env = dict(base, FRITZING_MCP_TOKEN=token, FRITZING_MCP_PORT=str(port))
    proc = subprocess.Popen([sys.executable, str(HERE / 'server.py')], env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    url = f'http://127.0.0.1:{port}/mcp'
    try:
        for _ in range(100):
            try:
                socket.create_connection(('127.0.0.1', port), timeout=0.2).close()
                break
            except OSError:
                time.sleep(0.1)

        def status(headers):
            req = urllib.request.Request(url, data=b'{}', method='POST', headers=dict(
                {'content-type': 'application/json', 'accept': 'application/json, text/event-stream'}, **headers))
            try:
                with urllib.request.urlopen(req, timeout=10) as resp:
                    return resp.status
            except urllib.error.HTTPError as e:
                return e.code
        assert status({}) == 401
        assert status({'authorization': 'Bearer wrong-token-0123456789abcdef'}) == 401
        assert status({'authorization': f'Bearer {token}', 'host': 'evil.example'}) in (400, 403, 421), \
            'foreign Host header must be refused'

        async def run():
            client = create_mcp_http_client(headers={'authorization': f'Bearer {token}'})
            async with client, streamable_http_client(url, http_client=client) as (rd, wr), ClientSession(rd, wr) as se:
                await se.initialize()
                return {t.name for t in (await se.list_tools()).tools}
        names = asyncio.run(run())
        assert {'add_part', 'render', 'show_sketch'} <= names and 'import_kicad' not in names, names
    finally:
        proc.terminate()
        proc.wait(timeout=10)


# ---------------------------------------------------------------- KiCad add-on (kicad_addon/)

KICAD_LED = HERE / 'tests' / 'test-led.kicad_pcb'      # Steve's USB-C LED test board (KiCad 10, ordered from PCBWay)


def build_led_breadboard(n):
    """The LED board laid out on the half breadboard through the tools (as in sketches/led_usb)."""
    out = S._kicad().import_kicad(n, str(KICAD_LED), overwrite=True)
    assert out.startswith('Created'), out
    for kw in [dict(ref='J1', pin='pad:A12', hole='3J'), dict(ref='R1', pin='pad:1', hole='4G', rotate=90),
               dict(ref='R2', pin='pad:1', hole='5G', rotate=90), dict(ref='R3', pin='pad:1', hole='6G', rotate=90),
               dict(ref='D1', pin='pad:1', hole='8E')]:
        r = S.add_part(n, fzp='', **kw)
        assert r.startswith('Sketch'), r
    for a, b, col, via in [('3F', '3E', 'black', None), ('3D', '5D', 'black', None), ('5C', '6C', 'black', None),
                           ('6B', '8B', 'black', None), ('4A', '9A', 'yellow', [[5, 17], [9, 17]])]:
        r = S.add_wire(n, a, b, col, via)
        assert r.startswith('Sketch'), r
    return r


@test
def schematic_ground_bus_above():
    """sketches/led_usb (ground bus y given above every ground pin): no schematic warnings and the file's schematic
    wiring connects exactly the breadboard nets; the ground net gets one horizontal wire at the bus y."""
    import tempfile
    from lxml import etree
    d = dict(S._load('led_usb'))
    assert d['schematic_ground_bus'] == 5, d.get('schematic_ground_bus')
    nets, _, first = S._nets(d)
    d['schematic'] = S._schematic_layout(d, nets, first)
    d['schematic_nets'] = first.get('raw_nets', [])
    d['schematic_net_kinds'] = first.get('raw_kinds', [])
    report = {}
    root = S.fzgen.build(d, report)
    bad = [w for w in report['warnings'] if w.startswith('schematic:')]
    assert not bad, bad
    with tempfile.TemporaryDirectory() as tmp:
        xml = etree.tostring(root, pretty_print=True, xml_declaration=True, encoding='UTF-8')
        got = schematic_nets_in_fzz(S.fzgen.write_fzz(Path(tmp) / 'above.fzz', xml, report))
    want = {frozenset(n) for n in first['raw_nets'] if len(n) > 1}
    assert got == want, f'file nets differ: extra {got - want}, missing {want - got}'
    ys = []
    for inst in root.iter('instance'):
        g = inst.find('views/schematicView/geometry')
        if inst.get('moduleIdRef') == 'WireModuleID' and g is not None and int(g.get('wireFlags', '0')) & 128:
            y1, y2 = float(g.get('y')) + float(g.get('y1')), float(g.get('y')) + float(g.get('y2'))
            ys.append(min(y1, y2))
    assert ys, 'no schematic wires'
    top = min(ys)
    assert all(y >= top for y in ys), 'a schematic wire sits above the ground bus'


@test
def kicad_board_file_reader():
    """The .kicad_pcb reader: parts, values, footprints, and nets from the pads (duplicate USB-C pads included)."""
    d = S._kicad().reader.load(KICAD_LED)
    c = d['components']
    assert sorted(c) == ['D1', 'J1', 'R1', 'R2', 'R3'], sorted(c)
    assert c['R1']['value'] == '1k' and c['D1']['footprint'].startswith('LED_SMD:'), c['R1']
    nets = {n: sorted(m) for n, m in d['nets'].items()}
    assert nets == {'VBUS': [('J1', 'A9'), ('J1', 'B9'), ('R1', '1')], 'LED_A': [('D1', '2'), ('R1', '2')],
                    'CC1': [('J1', 'A5'), ('R2', '1')], 'CC2': [('J1', 'B5'), ('R3', '1')],
                    'GND': [('D1', '1'), ('J1', 'A12'), ('J1', 'B12'), ('J1', 'SH'), ('R2', '2'), ('R3', '2')]}, nets
    assert [S._kicad().reader.resistance(v) for v in ('4K7', '100R', '10kΩ', '2M2', '5.1k')] == \
        ['4.7k', '100', '10k', '2.2M', '5.1k']


@test
def kicad_import_chooses_parts():
    """import_kicad: resistors -> resistor.fzp, LED -> 5 mm LED with KiCad pin 1 = cathode, the USB-C receptacle ->
    a generated breakout module with one pin per net, ground and power first."""
    n = 't_kicad_parts'
    try:
        S._kicad().import_kicad(n, str(KICAD_LED), overwrite=True)
        k = S._load(n)['kicad']
        assert k['parts']['R1']['fzp'] == 'resistor.fzp' and k['parts']['R1']['value'] == '1k'
        d1 = k['parts']['D1']
        part = S._part(d1['fzp'])
        assert part.ids['cathode'] == d1['pins']['1'] and part.ids['anode'] == d1['pins']['2'], d1
        j1 = S._part(k['parts']['J1']['fzp'])
        names = [next(nm for nm, i in j1.ids.items() if i == f'connector{x}' and nm != i) for x in range(4)]
        assert names == ['GND', 'VBUS', 'CC1', 'CC2'], names
        assert k['parts']['J1']['pins']['A9'] == k['parts']['J1']['pins']['B9'] == 'connector1'
    finally:
        cleanup(n)


@test
def kicad_check_finds_problems():
    """The KiCad check: OK for the finished LED breadboard; a missing jumper shows as NOT CONNECTED, a wrong one
    as SHORT; unplaced parts are listed."""
    n = 't_kicad_check'
    try:
        S._kicad().import_kicad(n, str(KICAD_LED), overwrite=True)
        assert 'not placed yet: D1, J1, R1, R2, R3' in S.show_sketch(n)
        out = build_led_breadboard(n)
        assert 'OK: every KiCad net is connected' in out, out
        out = S.remove(n, 'Wire4')                       # GND jumper to the LED cathode
        assert 'NOT CONNECTED: KiCad net GND' in out, out
        out = S.add_wire(n, '8C', '4C', 'red')           # LED cathode strip to LED_A: wrong
        assert 'SHORT: KiCad nets GND, LED_A' in out or 'SHORT: KiCad nets LED_A, GND' in out, out
        assert 'no connected KiCad pad "9"' in S.add_part(n, 'R1', '', 'pad:9', '4G')   # explained
    finally:
        cleanup(n)


def render_check():
    n = fresh('t_render')
    fz = S.make_dip('NE555', ['GND', 'TRIG', 'OUT', 'RESET', 'CTRL', 'THR', 'DIS', 'VCC']).split(':')[0]
    S.add_part(n, 'U1', fz, 'connector0', '10E')
    out = S.render(n)
    text = [o for o in out if isinstance(o, str)]
    assert any('exit code 0' in t for t in text), text
    for view in ('breadboard', 'schematic'):
        png = HERE / 'sketches' / n / f'{n}_{view}.png'
        assert png.exists() and png.stat().st_size > 5000, png
    cleanup(n)


def schematic_nets_in_fzz(path):
    """Schematic connectivity read back from a written .fzz (Fritzing's own file), as sets of 'Ref.connectorN'."""
    import zipfile
    from lxml import etree
    z = zipfile.ZipFile(path)
    root = etree.fromstring(z.read(next(n for n in z.namelist() if n.endswith('.fz'))))
    title, parent, wires = {}, {}, set()

    def f(x):
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    for inst in root.iter('instance'):
        idx = inst.get('modelIndex')
        title[idx] = inst.findtext('title')
        if inst.get('moduleIdRef') == 'WireModuleID':
            wires.add(idx)
            parent[f((idx, 'connector0'))] = f((idx, 'connector1'))
        sv = inst.find('views/schematicView')
        for c in (sv.iter('connector') if sv is not None else ()):
            for cn in c.iter('connect'):
                if 'schematic' in (cn.get('layer') or ''):
                    parent[f((idx, c.get('connectorId')))] = f((cn.get('modelIndex'), cn.get('connectorId')))
    groups = {}
    for idx, con in list(parent):
        if idx not in wires and title.get(idx) not in (None, 'Breadboard1'):
            groups.setdefault(f((idx, con)), set()).add(f'{title[idx]}.{con}')
    return {frozenset(g) for g in groups.values() if len(g) > 1}


def schematic_file_matches_nets():
    """Render the power cycler with the automatic layout (tees and all) and read the file back: the schematic
    wiring Fritzing will load must connect exactly the breadboard nets."""
    import yaml
    n = 't_schfile'
    (HERE / 'sketches' / n).mkdir(parents=True, exist_ok=True)
    d = S._load('power_cycler_channel')
    d.pop('schematic', None)
    (HERE / 'sketches' / n / f'{n}.yaml').write_text(yaml.safe_dump(d, sort_keys=False, allow_unicode=True),
                                                    encoding='utf-8')
    out = [o for o in S.render(n, ['schematic']) if isinstance(o, str)]
    assert 'Warnings' not in out[0], out[0]
    want = {frozenset(r) for r in S._nets(S._load(n))[2]['raw_nets']}
    got = schematic_nets_in_fzz(HERE / 'sketches' / n / f'{n}.fzz')
    assert got == want, f'missing {[sorted(x) for x in want - got]}, extra {[sorted(x) for x in got - want]}'
    cleanup(n)


def main():
    tests = list(TESTS)
    if '--render' in sys.argv:
        tests += [render_check, schematic_file_matches_nets]
    failed = 0
    for fn in tests:
        try:
            fn()
            print(f'PASS  {fn.__name__}')
        except Exception as e:  # noqa: BLE001
            failed += 1
            print(f'FAIL  {fn.__name__}: {e}')
            if '-v' in sys.argv:
                traceback.print_exc()
    print(f'\n{len(tests) - failed}/{len(tests)} passed')
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
