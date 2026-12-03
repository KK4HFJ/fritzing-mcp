"""Off-board wiring trial on a copy of power_cycler_channel (python test_offboard.py): USB-B in, USB-A out and the
controller (any ESP32, via J_CTRL) as labelled breakout modules beside the breadboard. Prints the nets and the
layout check; renders breadboard + schematic."""
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import server as S  # noqa: E402

N = 'pc_offboard_trial'
(HERE / 'sketches' / N).mkdir(parents=True, exist_ok=True)
shutil.copy(HERE / 'sketches' / 'power_cycler_channel' / 'power_cycler_channel.yaml', HERE / 'sketches' / N / f'{N}.yaml')


def fzp_of(msg):
    return msg.split(':', 1)[0]


# the real board: kicad-projects/usb-passthrough (rev A), J3 = GND, VBUS_IN, VBUS_OUT, GND
usb = fzp_of(S.make_header(['GND', 'VBUS_IN', 'VBUS_OUT', 'GND'], 'usb-passthrough rev A: USB-B in (hub), USB-A out (ESP32)',
                           'USB pass-through (B in hub, A out ESP32)'))
ctrl = fzp_of(S.make_header(['GND', '3V3', 'SDA', 'SCL', 'PORT1', 'PORT2', 'PORT3', 'PORT4', 'PORT5', 'ALERT1', 'ALERT2'],
                            'J_CTRL: controller (any ESP32)', 'Any ESP32 (controller, J_CTRL)', pins_edge='top'))

# move the PTC down one row (5I-7I) so VBUS_OUT can leave column 7 upwards without crossing it
print(S.add_part(N, 'F1', 'sparkfun-poweric-ptc-pth.fzp', 'connector0', '5I').splitlines()[0])
for kw in (dict(ref='USB1', fzp=usb, pin='VBUS_OUT', x=7, y=-2),
           dict(ref='J1', fzp=ctrl, pin='GND', x=17, y=26)):
    out = S.place_offboard(N, **kw)
    if 'OFF THE BOARD' not in out:
        print(out)

# Only VBUS is switched; D+/D- and GND pass straight through on the USB board (as on the hand-drawn schematic)
wires = [
    ('USB1.connector0', '6Z', 'black', None),     # board GND (J3 pin 1) -> top - rail
    ('USB1.VBUS_IN', '7Y', 'red', None),          # hub 5 V -> top + rail (VBUS_IN)
    ('7J', 'USB1.VBUS_OUT', 'red', None),         # PTC output (VBUS_OUT) -> USB-A
    ('J1.PORT1', '18A', 'yellow', None),           # controller PORT1 -> R4 (GPIO input)
    ('J1.GND', '18X', 'black', None),             # controller GND -> bottom - rail
]
for a, b, c, via in wires:
    out = S.add_wire(N, a, b, c, via)
print(out[out.find('Nets'):])
for o in S.render(N, ['breadboard', 'schematic'], 1600):
    print(o if isinstance(o, str) else '<image>')
