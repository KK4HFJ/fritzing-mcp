# Images for the write-up and the GitHub README

The images show one channel of the USB power cycler (`usb-power-cycler\SPEC-TH.md`): a fail-safe-ON high-side
P-FET switch. Claude built it through the Fritzing MCP on 2026-12-03, and **Fritzing 1.0.8 drew every image**
(exports, or screenshots of the Fritzing window). Credit line to use with them: **"Created with Fritzing"**.
Never use bbviz renders publicly; they reuse Fritzing's part artwork outside Fritzing.

| File | What | Status |
|---|---|---|
| `power-cycler-channel_schematic.png` (2000 × 2000) | Schematic, routed (MCP `render` → `Fritzing.exe -svg` → resvg) | OK to publish |
| `power-cycler-channel_fritzing-gui_schematic.png` (1313 × 1096) | Fritzing window, schematic view, "Routing completed" (`tools\screenshot.py`) | OK to publish |
| `power-cycler-channel_breadboard.png` (2000 × 1629) | Breadboard, tidy layout v2 (export) | OK to publish (Steve, 2026-12-03: "looks good") |
| `power-cycler-channel_fritzing-gui_breadboard.png` (1313 × 1096) | Fritzing window, breadboard view, "Routing completed" | OK to publish (Steve, 2026-12-03) |
| `not-ready\power-cycler-channel_breadboard_v1-messy.png` | First breadboard layout: wires over Q1, crossings, two wires into rail holes under Q1's body (can't be built) | Never publish; kept as the "before" for the write-up |

| `led-usb_breadboard.png`, `led-usb_schematic.png` (1600 px wide) | USB-C LED board (`sketches/led_usb`, imported with the KiCad add-on, KiCad check OK); schematic placed by hand with a ground bus above (export) | Front page (2026-12-04) |
| `power-cycler-clean_schematic.png` (1600 px wide) | Power-cycler channel, schematic placed by hand with a ground bus below (`sketches/power_cycler_clean`, export) | Front page (2026-12-04) |

Source sketch: `..\example\power_cycler_channel.yaml` (the MCP's sketch description) and `.fzz` (opens in Fritzing).

## The circuit

| Ref | Part in Fritzing | Real part (SPEC-TH) | Role |
|---|---|---|---|
| Q1 | Basic FET P-Channel (TO-220) | Vishay SUP70101EL-GE3 | High-side switch; source on VBUS_IN, drain to F1 |
| Q2 | PNP transistor TO-92, E-B-C | 2N3906 | Pulls Q1's gate up to VBUS_IN to turn the port OFF |
| Q3 | Basic FET N-Channel (TO-220) | IRL520 | Driven by the MCU GPIO; turns Q2 on |
| R1 | 10 kΩ | | Holds Q1's gate low → port ON by default (fail-safe) |
| R2 | 10 kΩ | | Keeps Q2 off |
| R3 | 4.7 kΩ | | Q2 base current from Q3 |
| R4 | 100 Ω | | GPIO → Q3 gate |
| R5 | 100 kΩ | | Q3 gate pull-down |
| F1 | Resettable fuse PTC (SparkFun, through-hole) | ~1.1 A hold PTC | Current limit |

Breadboard: VBUS_IN on the top + rail; GND on both − rails, joined at column 30. Two ends are open on purpose and
show red in the Fritzing schematic: F1 pin 2 (VBUS_OUT, to the ESP32 board) and R4 pin 2 (the GPIO input).

## Tool calls (in order)

```
create_sketch("power_cycler_channel", overwrite=true)
add_part Q1 basic_fet_p.fzp  rotate 180            gate in 6F   (legs in row F, body across the channel)
add_part F1 sparkfun-poweric-ptc-pth.fzp           connector0 in 5J
add_part R1 resistor 10k                           connector0 in 6G
add_part Q2 transistor_signal_PNP_TO92_EBC.fzp     E in 12J
add_part R2 resistor 10k                           connector0 in 13I
add_part R3 resistor 4.7k  rotate 90               connector0 in 13G   (across the channel to 13E)
add_part Q3 basic_fet_n.fzp rotate 180             drain in 13A        (drain on R3's column, no jumper)
add_part R4 resistor 100                           connector0 in 14C
add_part R5 resistor 100k                          connector1 in 14D
add_wire 4J→6Y red, 12I→12Y red, 17J→19Y red, 14H→6H orange, 10J→11Z black,
         12B→10B black, 10A→12X black, 30Z→30X black
place_schematic R2 connector1 (10,2) rotate 270    place_schematic Q2 E (14,4)
place_schematic R3 connector0 (10,8) rotate 90     place_schematic R1 connector0 (16,8) rotate 90
place_schematic Q1 gate (18,8) flip v              place_schematic F1 connector0 (21,12) rotate 90
place_schematic Q3 drain (10,14)                   place_schematic R4 connector0 (5,16) rotate 180
place_schematic R5 connector1 (6,16) rotate 270
render(views=[breadboard, schematic], width=2000)
```

After every edit the MCP reported the nets and the layout check. Final state: nets exactly as SPEC-TH, no
warnings; layout notes only "Q2/Q3 cover unused rail holes" and "Q3's tab hangs below the board" (a TO-220 leaning
over the rails). The 12I→12Y / 10J→11Z wires are Steve's fix from his review of the trial: the red wire had crossed
Q2's emitter lead.

Not for publication yet: the PCB view (parts in a row, unrouted).
