# Fritzing MCP: tools, setup, limits

An MCP server that lets Claude build Fritzing breadboard sketches step by step and have **Fritzing itself** draw
them (breadboard, schematic with ratsnest, PCB). Sketches are stored as YAML (same format as `tools\fzgen` and
`tools\bbviz`) and turned into `.fzz` files by `tools\fzgen\fzgen.py`.

Example (built entirely through these tools; images by Fritzing): `docs\images\` and `docs\example\`.

## Tools

| Tool | What it does |
|---|---|
| `search_parts(query, limit)` | Search Fritzing's core, contrib and user parts (title, family, package, tags, properties, file name) |
| `part_number(part_number)` | Real part number (2N3904, IRLZ44NPBF, L7805CV...) -> the Fritzing part with the same package **and the same leg order**, re-checked against the part's legs; `part_numbers.yaml`. `add_part(..., part_number=)` records it and refuses a lookalike whose legs are in a different order |
| `make_dip(chip, labels, pins)` | Any DIP IC (4-64 pins, 0.3 in) with the chip name printed on it and named pins in real top-view order (pin 1 bottom left); place with `add_part(pin="connector0", hole="<col>E")`. Fritzing's own generic IC is drawn at run time and can't be used |
| `part_info(fzp)` | Properties, pins (id / name, bendable legs), pin offsets in holes; hole naming for breadboards |
| `create_sketch(name, breadboard, title, overwrite)` | New sketch, default `Half_breadboard_v2.fzp` |
| `add_part(sketch, ref, fzp, pin, hole, value, rotate)` | Put a part's pin in a hole (e.g. `20J`), optionally rotated; other pins follow the part's shape |
| `add_wire(sketch, from_, to, color)` | Jumper between holes (`22I`, rail `25Z`) or to a part pin (`R1.connector0`) |
| `remove(sketch, item)` | Remove a part (`R4`) or wire (`Wire2`) |
| `place_schematic(sketch, ref, pin, x, y, rotate, flip, reset, label_x, label_y)` | Place a schematic symbol by hand: pin on a 0.1 in grid point, rotated/mirrored; optionally pin its label's top-left corner to a grid point |
| `show_sketch(sketch)` | Parts, wires, **nets** (which part pins connect through strips/wires) and warnings |
| `list_sketches()` | Saved sketches |
| `render(sketch, views, width, schematic_wires)` | Write the `.fzz` (schematic laid out as signal flow: inputs left, outputs right, pull-ups above, pull-downs below; then wired), run `Fritzing.exe -svg`, return PNGs (images) and paths |

Every editing tool returns the updated net list, so mistakes (a pin alone on a strip, two parts in one hole, a pin
off the board) show up immediately.

## KiCad add-on (optional, off by default)

For boards designed in KiCad: KiCad stays the tool for the board and its 3D renders, and this makes the matching
breadboard picture (for a build guide or a post) and checks it against the KiCad nets. It lives in `kicad_addon/`,
needs no extra Python packages, and is switched on with **`FRITZING_MCP_KICAD=1`**, which adds one tool:

| Tool | What it does |
|---|---|
| `import_kicad(sketch, path, breadboard, overrides, overwrite)` | New sketch from a KiCad design (`.kicad_pcb`, netlist `.net`/`.xml`, or `.kicad_sch` via `kicad-cli`): picks a Fritzing part for every component, maps KiCad pads to its legs, and from then on checks the breadboard against the KiCad nets |


1. `import_kicad("led_usb", "test-led.kicad_pcb")` reads the parts and nets. A board file needs no KiCad install
   (the pads carry net names); a `.kicad_sch` is exported with `kicad-cli` (found via `KICAD_CLI`, PATH or the
   usual Windows KiCad 9/10 folders).
2. Part choice, in order: a part-number match (`part_numbers.yaml`, by MPN field or value); resistors
   (value cleaned: `4K7` -> 4.7k); LEDs (5 mm, KiCad pin 1 = cathode); diodes; capacitors (electrolytic when the
   footprint says polarised, KiCad pin 1 = +); trimmer pots `RV*` (pin 2 = wiper); inductors `L*`; DIP-N
   footprints -> a generated DIP with the KiCad pin names; anything else (USB-C, D-sub, TO-92 transistors without a
   part number...) -> a generated breakout module with one pin per net, ground and power first. `overrides`
   (`{"Q1": "transistor_npn_TO92_EBC.fzp"}`) picks a part by hand.
3. Place with `add_part(sketch, ref, fzp="", pin="pad:1", hole="8E")`; `pad:N` also works in wires
   (`R1.pad:2`).
4. Every edit appends a **KiCad check**: `NOT CONNECTED` (a KiCad net split on the breadboard), `SHORT` (two
   KiCad nets joined), `EXTRA`, `not placed yet`, or `OK: every KiCad net is connected ... (N nets)`.

Example: `sketches/led_usb` (the USB-C LED board) passes the check, with a hand-placed schematic and a ground bus
above the parts.

## Setup

- Needs Fritzing 1.0.8 and Python 3.12+ with the packages in `../requirements.txt`
  (`python -m pip install -r requirements.txt`).
- Register with your MCP client; for Claude Code: `claude mcp add fritzing -s project -- python <path>/server.py`
  (writes a project-scoped `.mcp.json`; Claude Code asks you to approve the server on the next start).
- Environment: `FRITZING_EXE` (default `C:\Program Files\Fritzing\Fritzing.exe`), `FRITZING_PARTS` (its
  `fritzing-parts` folder), `FRITZING_SKETCHES` (default `sketches/` here), `FRITZING_MCP_KICAD=1` for the
  KiCad add-on.
- Files: sketches in `sketches\<name>\` (`.yaml` source, `.fzz`, exported SVG/PNG); parts index cached in
  `cache\parts_index.json` (rebuilt when the parts folder changes).
- Test without Claude: `python test_client.py` (starts the server over stdio, rebuilds the gate driver, renders,
  then checks error paths).

## Placement

- `add_part(..., rotate=0|90|180|270)`: clockwise, as Fritzing's Rotate 90° Clockwise. The pin you name lands in
  the hole you name; the others follow the rotated shape.
- DIP chips (555timer, LM358, L293D, ...) straddle the centre channel unrotated: put the top pin row in F
  (e.g. pin 8 of a 555 in 5F puts pin 1 in 5E).
- Parts from Fritzing's `contrib` and `user` folders are searchable and placeable (marked in search results).
- **Schematic:** at render time parts are laid out on a grid in connectivity order (connected parts side by
  side), sized from each symbol and snapped to the 0.1 in grid. Override per part with `schematic: {R1: [x, y]}`
  (Fritzing px, 90 per inch) in the sketch YAML. Schematic/PCB PNGs get a 0.15 in margin because Fritzing's
  export crops pins on the edge.
- **Schematic wires:** `render` draws real schematic wires for every net between parts (Fritzing then shows
  "Routing completed"): straight, L-shaped or detouring around symbols, avoiding symbols and other nets' wires.
  `render(schematic_wires=false)` leaves Fritzing's dashed ratsnest lines instead.
- **Ground bus:** `schematic_ground_bus: true` in the sketch YAML (or a y in 0.1 in grid units) draws ground as
  one horizontal bus below the circuit with every ground pin dropping onto it, as hand-drawn schematics do.
  A y above every ground pin puts the bus on top instead, with ground rising to it. Examples:
  `sketches\power_cycler_clean` (below), `sketches\led_usb` (above).
- Warnings: pin off the holes, two part pins in one hole, a part shorted (pins on the same strip or net).
- **Breadboard layout check** (every edit): WARNING when a part's body covers a hole something else needs (can't be built); TIDINESS notes for wires over part bodies, crossing wires, a wire passing over another net's hole, parts over rail holes or off the board, and slanted rail jumpers (with the in-line rail hole suggested; on Half_breadboard_v2 that's rail hole c+2 for column c).

## Limits (next steps)

- Schematic wires are routed by a simple scored router; fine for small circuits, untested on big ones. PCB
  placement is still a plain row (no PCB traces).
- No ESP32 DevKitC in Fritzing's library; use `make_header(..., module=...)` for an "any ESP32" controller
  module instead.
- KiCad import: transistors, regulators and other 3-leg parts become breakout modules unless their part number
  is in `part_numbers.yaml` or given in `overrides` (pin orders vary too much to guess). Pads with no net are
  left off modules.
- Search is word matching. Real part numbers go through `part_number` (`part_numbers.yaml`, 11 parts so far).
- Layout check gap: a wire bend or end resting on an unused hole of another net, or under a standing part,
  isn't flagged yet.

Images exported by Fritzing: credit "created with Fritzing" if shared. bbviz renders (Fritzing artwork drawn by
our own code) are internal-only.

### Linux / headless

No Linux download needed: `tools/build-fritzing-linux.sh` builds Fritzing 1.0.8 from source (Qt from
conda-forge, no root) and makes a `fritzing-headless` wrapper. Then
`FRITZING_EXE=<root>/fritzing-install/fritzing-headless FRITZING_PARTS=<root>/fritzing-install/fritzing-parts`.

## Tests

`python run_tests.py` (add `--render` to have Fritzing export test sketches and to read the written file back and check its schematic wiring against the nets): 22 pass/fail checks with `--render`, no pytest needed. They cover the published sketch's nets, layout warnings, rotation and DIP placement, error messages, the part-number table against the parts' real legs, `make_dip`/`make_header`, schematic routing (ground bus below and above), the KiCad reader, part choice and net check, and the server over stdio. The `test_*.py` scripts are print-only demos.
