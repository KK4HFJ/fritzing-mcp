"""Trial of a tidy breadboard layout for the power-cycler channel, run in-process (python test_tidy_layout.py).
The layout check in show_sketch is the judge: no WARNINGS, and as few TIDINESS notes as possible."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import server as S  # noqa: E402

N = 'pc_tidy_trial'
S.create_sketch(N, overwrite=True)
parts = [
    # Q1 P-FET upside down with its legs in row F: the body lies across the channel over bottom columns 3-7,
    # so no rail hole is hidden. 180 deg reverses the leg order: gate 6F, drain 5F, source 4F.
    ('Q1', 'basic_fet_p.fzp', 'gate', '6F', '', 180),
    ('F1', 'sparkfun-poweric-ptc-pth.fzp', 'connector0', '5J', '', 0),      # drain -> PTC -> VBUS_OUT (7J)
    ('R1', 'resistor.fzp', 'connector0', '6G', '10k', 0),                  # gate -> GND (column 10)
    ('Q2', 'transistor_signal_PNP_TO92_EBC.fzp', 'E', '12J', '', 0),       # E 12J, B 13J, C 14J
    ('R2', 'resistor.fzp', 'connector0', '13I', '10k', 0),                 # base -> VBUS (column 17)
    ('R3', 'resistor.fzp', 'connector0', '13G', '4.7k', 90),               # base -> across the channel to 13E
    # Q3 legs in row A, body below over the bottom rails; drain on column 13 = R3's lower end, no jumper
    ('Q3', 'basic_fet_n.fzp', 'drain', '13A', '', 180),                    # gate 14A, drain 13A, source 12A
    ('R4', 'resistor.fzp', 'connector0', '14C', '100', 0),                 # gate -> GPIO (column 18, open)
    ('R5', 'resistor.fzp', 'connector1', '14D', '100k', 0),                # gate -> GND (column 10)
]
for ref, fzp, pin, hole, val, rot in parts:
    out = S.add_part(N, ref, fzp, pin, hole, val, rot)
wires = [
    ('4J', '6Y', 'red'),        # Q1 source -> VBUS
    ('12I', '12Y', 'red'),      # Q2 emitter -> VBUS; leans left, clear of Q2's E lead (Steve's fix)
    ('17J', '19Y', 'red'),      # R2 -> VBUS
    ('14H', '6H', 'orange'),    # Q2 collector -> Q1 gate, on its own row
    ('10J', '11Z', 'black'),    # R1 -> GND (top); one hole left to free 12Y for the red wire (Steve's fix)
    ('12B', '10B', 'black'),    # Q3 source -> column 10
    ('10A', '12X', 'black'),    # column 10 -> GND (bottom)
    ('30Z', '30X', 'black'),    # join the two GND rails
    # rail holes are offset from the columns: hole c+2 sits most nearly in line with column c
]
for a, b, c in wires:
    out = S.add_wire(N, a, b, c)
print(out)
