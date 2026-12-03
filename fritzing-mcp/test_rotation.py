"""Rotation + DIP test, run in-process: python test_rotation.py. Builds sketches/rot_dip_test and renders it."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import server as S  # noqa: E402

N = 'rot_dip_test'
print(S.create_sketch(N, overwrite=True))
steps = [
    # 555 straddling the channel: Vcc (pin 8, top-left in the breadboard image) in 5F, so GND (pin 1) should be 5E
    ('U1', '555timer.fzp', 'connector7', '5F', '', 0),
    # resistors: horizontal, vertical (90), and 270
    ('R1', 'resistor.fzp', 'connector0', '12J', '10k', 0),
    ('R2', 'resistor.fzp', 'connector0', '12F', '1k', 90),
    ('R3', 'resistor.fzp', 'connector0', '14A', '4.7k', 270),
    # LED upright and rotated 180
    ('LED1', 'LED-generic-5mm_6852162_005.fzp', 'cathode', '18J', '', 0),
    ('LED2', 'LED-generic-5mm_6852162_005.fzp', 'cathode', '20A', '', 180),
    # TO-220 FET rotated 180 (legs up into row A from below), and 90
    ('Q1', 'basic_fet_n.fzp', 'gate', '24A', '', 180),
    ('Q2', 'basic_fet_n.fzp', 'gate', '28H', '', 90),
]
for ref, fzp, pin, hole, val, rot in steps:
    out = S.add_part(N, ref, fzp, pin, hole, val, rot)
print(out)
for o in S.render(N, ['breadboard', 'schematic']):
    print(o if isinstance(o, str) else '<image>')
