"""Fold the off-board trial into the published power_cycler_channel sketch (python apply_offboard.py).
Same steps as test_offboard.py, on the real sketch: the usb-passthrough board (rev A, header GND, VBUS_IN,
VBUS_OUT, GND) and the controller (any ESP32, J_CTRL) as off-board modules. Backup of the sketch before this:
snapshots/power_cycler_channel-pre-offboard-20261203/. Run once on that backup state (it doesn't undo itself)."""
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import server as S  # noqa: E402

N = 'power_cycler_channel'


def fzp_of(msg):
    return msg.split(':', 1)[0]


usb = fzp_of(S.make_header(['GND', 'VBUS_IN', 'VBUS_OUT', 'GND'],
                           'usb-passthrough rev A: USB-B in (hub), USB-A out (ESP32)',
                           'USB pass-through (B in hub, A out ESP32)'))
ctrl = fzp_of(S.make_header(['GND', '3V3', 'SDA', 'SCL', 'PORT1', 'PORT2', 'PORT3', 'PORT4', 'PORT5', 'ALERT1', 'ALERT2'],
                            'J_CTRL: controller (any ESP32)', 'Any ESP32 (controller, J_CTRL)', pins_edge='top'))

# PTC down one row (5I-7I) so VBUS_OUT can leave column 7 upwards without crossing it
print(S.add_part(N, 'F1', 'sparkfun-poweric-ptc-pth.fzp', 'connector0', '5I').splitlines()[0])
print(S.place_offboard(N, 'USB1', usb, 'VBUS_OUT', 7, -2).splitlines()[0])
print(S.place_offboard(N, 'J1', ctrl, 'GND', 17, 26).splitlines()[0])

# Only VBUS is switched; D+/D- and GND pass straight through on the USB board
for a, b, c in [
    ('USB1.connector3', '10Z', 'black'),   # board GND (J3 pin 4) -> top - rail; pin 4 keeps the schematic uncrossed
    ('USB1.VBUS_IN', '7Y', 'red'),         # hub 5 V -> top + rail (VBUS_IN)
    ('7J', 'USB1.VBUS_OUT', 'red'),        # PTC output (VBUS_OUT) -> USB-A
    ('J1.PORT1', '18A', 'yellow'),          # controller PORT1 -> R4
    ('J1.GND', '18X', 'black'),            # controller GND -> bottom - rail
]:
    out = S.add_wire(N, a, b, c)
print(out[out.find('Nets'):])

# schematic: USB module top right (VBUS_IN level with the VBUS_IN line), controller bottom right (GND on the GND line)
print(S.place_schematic(N, 'USB1', 'connector1', 26, 4).splitlines()[0])
print(S.place_schematic(N, 'J1', 'connector0', 27, 20).splitlines()[0])
