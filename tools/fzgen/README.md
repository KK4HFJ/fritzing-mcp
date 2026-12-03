# fzgen: Fritzing sketches from YAML (proof of concept, 2026-12-03)

The first piece of the Claude-driven Fritzing MCP. It writes a real `.fzz` sketch that Fritzing opens, so Fritzing itself draws the breadboard, schematic and PCB views. Fritzing's own output only needs "created with Fritzing" credit, unlike bbviz renders.

Written in the Claude app (Linux); **tested and fixed on the PC with Fritzing 1.0.8, 2026-12-03**: `examples\gate_driver.fzz`
opens cleanly in the GUI (Steve checked), every leg and wire end is green, the schematic shows the ratsnest, and
`Fritzing.exe -svg <folder>` exports all three views headless (`examples\export\`).

## Use

```powershell
$env:FRITZING_PARTS = "<Fritzing install>\fritzing-parts"   # preferred: the parts that ship with 1.0.8
# or: $env:FRITZING_PARTS = "..\bbviz\fritzing-parts"      # the git clone (newer; module IDs should match)
python fzgen.py examples\gate_driver.yaml examples\gate_driver.fzz
```

## What it writes

- A `<module>` with the three `<views>` and one `<instance>` per part, the breadboard and each wire.
- **Breadboard view:** every part is placed so its named pin lands in the named hole. Each other pin is snapped to the nearest hole within 3 px (resistor leads are 36.8 px apart, holes 36). Connections are written **on both sides**, as in Fritzing's own example sketches.
- **Schematic and PCB views:** parts are lined up 120 px apart, unwired. Fritzing should show ratsnest lines from the breadboard connections.
- **Units:** Fritzing scene px = 90 per inch. Part SVGs are scaled per file: sizes in in/mm convert directly; unitless or px sizes get their DPI guessed (72, 90 or 96) from pin spacing. Half_breadboard_v2 turned out to be 90 dpi, and the old halfBreadboard 72.
- **Resistor values** go in the `resistance` property (`100` → `100Ω`).
- Off-board wire ends (`[x, y]` in bbviz YAML) are skipped; they're a drawing aid, not a Fritzing object.

## Example

`examples\gate_driver.yaml`: the Q3 gate driver on Half_breadboard_v2. The FET's legs are in row J (the top row on this board), so its body leans over the top rail, and R4/R5/wires sit in rows G–I and the lower block. This board's hole names are `pin<col><row>`, e.g. `pin20J`, with rails `W/X` at the bottom and `Y/Z` at the top.

## Fixes made on the PC (2026-12-03)

1. **Bendable legs.** Parts whose breadboard pins have a `legId` (resistors, LEDs, the TO-220 FET...) plug in by the
   *free end of the leg*, not the pin rectangle. fzgen used the pin centre, so the FET sat one row low (legs in row I
   instead of J). Now: for a leg, the endpoint farther from the body centre; otherwise the `terminalId` element, else
   the pin. No `<leg>` elements are written; Fritzing uses the legs as drawn in the part SVG.
2. **Connections in all three views.** Fritzing's own sketches list every connection in the breadboard, schematic
   *and* PCB view of both items, with view-specific layer names (part: `breadboard`/`schematic`/`copper0`; breadboard:
   `breadboardbreadboard` in every view; wire: `breadboardWire`/`schematicTrace`/`copper1trace`). fzgen wrote only
   the breadboard view, so the schematic had no ratsnest. Wires and the breadboard now also carry all three views.
3. **PCB layer:** the first PCB layer in a `.fzp` is often silkscreen; connections now use `copper0`.

Not needed so far: `<boards>`, `<project_properties>`, `<leg>`. Before-fix copies: `fzgen-before-fix.py.txt`,
`examples\before-fix_gate_driver.fzz`, `examples\export\before-fix_*.png`.

## Known unknowns (original list; 1, 2 and 4 answered yes after the fixes)

1. Does Fritzing 1.0.8 open the file without complaint, and do the parts sit in the right holes?
2. Are the connections live (green connector ends, wires attached), and does the schematic show the ratsnest?
3. Does it need things we left out: `<leg>` elements for bendable-leg parts (resistor, LED), `<boards>`, `<project_properties>`, z-order, or schematic and PCB connector entries?
4. Does `Fritzing.exe -svg <folder>` export it headless?
