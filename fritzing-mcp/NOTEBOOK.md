# fritzing-mcp engineer's notebook

Goal: let Claude generate working Fritzing projects (breadboard, schematic, PCB) from a short description, and
eventually an MCP server Steve may offer to the community. Plan: claude.ai Project "kicad",
`decisions/2026-12-03-fritzing-mcp-idea.md`. Code lives in `server.py` (the MCP), `..\tools\fzgen\` (sketch
writer) and `..\tools\bbviz\` (earlier breadboard renderer, internal use only because it reuses Fritzing artwork).

**Keep this notebook explanation-ready** (Steve, 2026-12-03: "we will want to explain how we did this"). Every
step: what was tried, what broke, how the cause was found, what fixed it, and how the fix was verified. The
"How it works" section below is the write-up; keep it current as the design changes.

## Current state (2026-12-03)

- Fritzing 1.0.8 installed; headless SVG export proven.
- **MCP server v1** (`server.py`, 9 tools, `README.md`), registered in `kicad-projects\.mcp.json` as `fritzing`,
  used live from Claude Code.
- **Rotation (0/90/180/270) and DIP chips work**, verified in Fritzing's export and in the live GUI (all strips
  green). Contributed and user parts are searchable and placeable. Shorted parts are flagged.
- **2026-12-04:** `import_kicad` (KiCad board/netlist/schematic -> sketch, parts chosen, KiCad check on every
  edit); `sketches/led_usb` is the KiCad LED board as an example; ground bus can sit above the parts; Fritzing
  1.0.8 builds and runs headless on Linux (`tools/build-fritzing-linux.sh`). 22 tests pass.
- Next candidates (older list): schematic placement (and the clipped edge pin), off-board connections (power supply, MCU
  pins), ESP32 DevKitC part (not in Fritzing's library; needs a community `.fzpz`), part-number → package mapping.

## How it works (the explanation)

### The idea
Fritzing has no scripting API, but its sketch file is open: a `.fzz` is a zip holding one XML file (`.fz`) that
lists part instances, their positions and their connections. If a program writes that XML correctly, Fritzing
opens the sketch as if a person had built it, and Fritzing's own command line (`Fritzing.exe -svg <folder>`)
draws the breadboard, schematic and PCB views. So Claude never draws anything itself: it decides *which part
goes in which hole*, and Fritzing does all the drawing. That also settles licensing: images exported by Fritzing
only need "created with Fritzing" credit, while re-using Fritzing's part artwork in our own renderer (bbviz) is
not allowed for publishing.

### The pieces
1. **Parts library** (`C:\Program Files\Fritzing\fritzing-parts`): each part is an `.fzp` (XML: title, properties,
   connectors and which SVG element is each pin) plus SVGs per view. The MCP indexes ~2,100 of them (core,
   contrib, user) for `search_parts`.
2. **fzgen** (`tools\fzgen\fzgen.py`): turns a short YAML description (breadboard, parts with "this pin in that
   hole", wires) into the `.fz` XML. It reads each part's breadboard SVG to know where its pins are, places the
   part so the named pin lands on the named hole, then finds which holes the other pins land on.
3. **MCP server** (`server.py`): the tools Claude calls. The sketch is kept as YAML; every edit re-runs fzgen in
   memory and reports the **nets** (which part pins end up connected), so wiring mistakes show up immediately.
   `render` writes the `.fzz`, runs Fritzing's headless export, converts the SVGs to PNG (resvg) and returns them
   as images, so Claude can *look* at the result.
4. **Verification loop:** Fritzing's own export (does Fritzing agree with our geometry?), the live GUI
   (`tools\screenshot.py` captures just the Fritzing window: are connector ends and strips green, no error
   dialogs?), and Steve's eye on the first examples.

### What we had to learn about the file format (each found by testing, then fixed)
1. **Bendable legs.** Resistors, LEDs and TO-220/TO-92 transistors have rubber-band legs (`legId` in the `.fzp`).
   The hole a part plugs into is at the *free end of the leg*, not at the pin rectangle. Symptom: the FET drew one
   row too low. Found by comparing the render with the intended holes. Fix: use the leg endpoint farther from the
   body centre.
2. **Connections live in all three views.** Fritzing stores every connection three times (breadboard, schematic,
   PCB view), with a different layer name per view (part: `breadboard`/`schematic`/`copper0`; breadboard:
   `breadboardbreadboard`; wire: `breadboardWire`/`schematicTrace`/`copper1trace`). Symptom: breadboard looked
   right but the schematic had no ratsnest lines. Found by diffing against Fritzing's bundled example sketch
   `VoltageRegulator_7800series.fzz`. Fix: write all three.
3. **PCB layer:** the first PCB layer listed in an `.fzp` is often silkscreen; connections must use copper.
4. **Breadboard strips are "buses".** The breadboard `.fzp` lists which holes are electrically joined (`<bus>`:
   each 5-hole column strip, each rail). The MCP's net calculation merges these with the pin-in-hole links and the
   wires (union-find), which is how it knows that R4 and the FET gate are connected.
5. **Rotation is a 2-D matrix.** A rotated part has a `<transform m11 m12 m21 m22 m31 m32>` in its breadboard
   geometry (Qt convention: x' = m11·x + m21·y + m31, y' = m12·x + m22·y + m32). fzgen builds the matrix for
   90/180/270°, applies the *same* matrix to the pin positions to decide where the part must go, and writes it
   into the file. Learned along the way: Fritzing's own rotation centre isn't simply the SVG's centre (its
   rotated-capacitor example implies a different width), but that doesn't matter for correctness, because Fritzing
   places the part by position + matrix exactly as written. It only affects the pivot if someone later rotates the
   part again by hand.
6. **DIP chips need nothing special.** Their pin rows are 0.3 in apart, which is exactly the spacing across the
   breadboard's centre channel (rows E and F), so placing pin 8 in F puts pin 1 in E. What *was* needed: parts
   outside `core` (contrib/user folders), whose SVGs may live in another folder.
7. **Rail gaps.** Breadboard rails skip a hole every few columns (e.g. no 20Y). The error now lists nearby holes.
8. **Schematic layout is ours to choose.** The schematic view only needs a position per part; connections come
   from the breadboard (shown as dashed ratsnest lines). At render time the server orders parts by connectivity
   (start at the leftmost part on the breadboard, then always the part with most connections to those already
   placed), lays them on a grid sized from each symbol's real size, and snaps to Fritzing's 0.1 in schematic grid
   (9 px at Fritzing's 90 px/in). A sketch can pin positions by hand in a `schematic:` section of its YAML.
9. **SVG sizes need care.** Symbol sizes come from each SVG's width/height: units vary (in, mm, px), attributes may
   use single quotes, and plain px means 72 dpi for Illustrator-made files but 90 dpi otherwise (as Fritzing reads
   them). Getting this wrong gave zero or too-small sizes.
10. **Fritzing crops its exports tightly.** The canvas ends exactly at the parts' outlines, so a pin on the edge
   is cut in half. The server grows the canvas by 0.15 in on each side before converting schematic/PCB to PNG.
11. **Drawn schematic wires.** A schematic wire is an ordinary wire object with `wireFlags="128"` (schematic
   trace; 64 = breadboard wire, 4 = PCB trace), drawn 9.72 mil, `#404040`, and like everything else listed in all
   three views. A bent wire is several wires chained end to end (connector1 of one to connector0 of the next).
   Pin attachment points come from each symbol's `terminalId` element (the outer end of the pin line). The router
   tries straight, both L-shapes and detours around the symbols in the way, scores them (symbol crossed 1000, lying
   on another net's wire 500, crossing another net's wire 60, plus length and 5 per bend), connects each net as a
   minimum spanning tree over those scores, and routes small nets first. Fritzing then reports "Routing completed".
12. **Good schematics need deliberate placement.** Automatic grid placement plus routing is electrically correct
   but unreadable on a real circuit (power cycler channel: long detours, a wire through a symbol). Fix, as a person
   would do it: `place_schematic` puts a chosen pin of a symbol on a 0.1 in grid point, with rotation and/or a
   mirror (`flip` v/h; e.g. the P-FET symbol draws drain on top, a high-side switch wants source on top). Because
   symbol pins sit on the 0.1 in grid, pins placed on the same row or column get straight wires. Rotation and flip
   are one 2-D matrix (rotation, then mirror about the symbol's centre) written into the schematic geometry.
   The router also learned two readability rules from this circuit: a wire must not pass over another net's pin
   end (it looks connected: 500), and should not hug a symbol's edge (20).
13. **A breadboard picture can be correct and still unreadable, or even unbuildable.** The checker separates
   "can't be built" (a body over a hole something needs; Fritzing doesn't object, a real breadboard does) from
   "reads badly" (wires over bodies, crossings, a wire passing over a hole in use by another net, parts over rails
   or off the board, slanted rail jumpers). Practical layout rules that came out of it: lay TO-220s across the
   centre channel instead of over the rails; put a part's pin on the column another part already uses instead of
   adding a jumper; give a long jumper a row of its own; on this board use rail hole c+2 for column c, unless
   that wire would cross a part's lead: then lean the other way (Steve's review: a wire over a transistor
   lead is a problem for a hand builder even when it's the same net).

14. **A schematic reads as a schematic only when ground is a bus.** Joining every net as a minimum spanning
   tree (shortest links between pins) is electrically right but draws ground as a staircase of short wires at
   different heights, which is what made the published power-cycler schematic look amateur next to a hand
   drawing (Steve: "looked like it was drawn by a 12 year old"). Fix: an opt-in ground bus
   (`schematic_ground_bus: true` in the sketch, or a y in 0.1 in grid units): one horizontal line below the
   circuit, every ground pin dropping straight down onto it (a sideways pin steps 0.1-0.3 in out first), routed
   before the other nets so they keep clear of it. If a drop would cross a symbol the net falls back to the
   ordinary router. Labels that the automatic placer can't fit beside their own part (a long part number in a
   tight layout) can be pinned by hand: `place_schematic(..., label_x, label_y)` / `label_at` in the part.

### Tools we built along the way
- `tools\svg2png.py`: SVG → PNG with resvg (needs `dpi=96` for SVGs sized in pt/in/mm).
- `tools\screenshot.py`: capture one window (not the whole screen) so Claude can check a GUI privately.
- `fritzing-mcp\test_client.py`: drives the server over stdio exactly like Claude Code; regression test.
- `fritzing-mcp\test_rotation.py`: rotation + DIP test sketch.

## Files

| Path | What |
|---|---|
| `server.py` | The MCP server (9 tools) |
| `README.md` | Tools, setup, limits |
| `test_client.py`, `test_rotation.py` | Tests (stdio regression; rotation + DIP) |
| `sketches\<name>\` | Each sketch: `.yaml` (source), `.fzz`, exported SVG/PNG |
| `cache\parts_index.json` | Parts index (rebuilt when the parts folders change) |
| `..\tools\fzgen\fzgen.py`, `README.md` | YAML → `.fzz` writer and its format notes |
| `..\tools\fzgen\examples\` | Gate driver example, Fritzing exports, before-fix copies |
| `..\tools\screenshot.py`, `..\tools\svg2png.py` | Window capture, SVG → PNG |

## Log

### 2026-12-03

- **Priority change** (Steve, via the Claude app follow-up 4): Fritzing MCP first; power cycler and its sims in
  the background. Solderwright dropped (paid, cloud-hosted).
- **Fritzing 1.0.8 installed** from Steve's MSI (signature checked: Fritzing GmbH, valid). `C:\Program Files\Fritzing`.
- **Headless proof:** `-h` prints help; `-svg <folder>` on `VoltageRegulator_7800series.fzz` wrote breadboard,
  schematic and PCB SVGs in ~5 s, exit 0.
- **fzgen first run** (install's parts): Fritzing opened and exported it, but (a) the FET sat one row low (legs in
  row I, not J) and (b) the schematic had no ratsnest.
  - Cause (a): bendable-leg parts plug in by the leg's free end; fzgen used the pin rectangle's centre.
  - Cause (b): compared with `VoltageRegulator_7800series.fz`: Fritzing writes every connection in all three
    views with view-specific layers; fzgen wrote only the breadboard view.
  - Fixed both, plus PCB connections on `copper0` (not the first-listed layer, often silkscreen). Re-export:
    FET in 20J–22J, R4 16H–20H, R5 20G–24G, wires correct; schematic ratsnest shows the gate net (FET 1, R4, R5) and
    the source net (FET 3, R5). **Steve opened it in the GUI: opened cleanly, all green, ratsnest shown.**
  - Same output with the `tools\bbviz\fritzing-parts` git clone.
- Not done yet from the proof list: `-port` HTTP test, a hand-edited `.fzz` (fzgen output covers authoring).
- **Window screenshot tool** `tools\screenshot.py` (captures one window via PrintWindow) so Claude can check the
  Fritzing GUI itself. First tried a full-screen capture: it worked but picked up browser tabs and mail, so the
  capture was deleted and replaced by the one-window tool.
- **Steve: "start building the MCP".** Built `server.py` on the `mcp` 2.3.0 SDK (`MCPServer`; 2.x renamed FastMCP,
  and the client result field is `is_error`). Tools: search_parts, part_info, create_sketch, add_part, add_wire,
  remove, show_sketch, list_sketches, render. Sketch source of truth = YAML in `sketches\<name>\`.
  - fzgen change: `build(design, report=None)` now returns links/placed/warnings so the server can compute nets
    (union-find over the parts' `<bus>` definitions, breadboard strips included, plus wires and pin-in-hole links).
  - Parts index: 1,796 core `.fzp`, those with a breadboard image indexed; cached JSON.
  - `test_client.py` over stdio: rebuilt the gate driver with the tools; nets correct at every step
    (gate + R4 + R5; source + R5 to the Z rail; drain and R4's far end alone, as intended); render returned both PNGs
    (identical to the verified export). Error paths checked: bad pin, bad hole, bad colour → clear messages;
    two parts in one hole and a pin off the board → warnings.
  - Registered project-scoped: `claude mcp add fritzing -s project -- <python> <server.py>` → `.mcp.json`.
- **Live test after restart** (server approved, tools loaded as `mcp__fritzing__*`): built `sketches\led_demo`
  (red 5 mm LED 15J/16J, R1 330 Ω 16H–20H, red wire 20I→21Y (+ rail), black 15I→15Z (− rail)) using only the
  tools. Nets correct at each step; render correct (bands orange-orange-brown; Z = top row/blue line = −,
  Y = second row/red line = +). Found: (1) asking for rail hole 20Y gave a generic error; rails have gaps. Fixed:
  the error now lists the nearest holes in that row. (2) Fritzing's schematic export clips the rightmost pin at
  the image edge (cosmetic; revisit with schematic placement).
- **Rotation and DIP (Steve: "do 1").**
  - Looked first: DIP chips exist in core (555timer, LM358, L293D, 4060, 24LC01...). No ESP32 DevKitC in core or
    contrib (only a Heltec LoRa 32, Adafruit Feathers/QT Py, HUZZAH ESP8266) → DevKitC deferred.
  - Rotation format taken from the reference sketch's rotated capacitor: `<transform>` inside the breadboard
    `<geometry>`. Wrote `rotation()`/`apply()` in fzgen; placement now applies the matrix to pins.
  - Checked my rotation centre against Fritzing's capacitor: height matched (43.44 px), width did not (Fritzing
    implies 30.3 px, the SVG is 17.7 px). Reasoned that it can't affect correctness (position + matrix are applied
    as written) and proved it by rendering, below.
  - Parts outside `core`: `find_folder()` searches core/contrib/user; SVG looked up in the part's folder, then
    core/contrib/user. Index now ~2,100 parts, contrib/user marked in search results.
  - Server: `add_part(..., rotate=0/90/180/270)`, rotation shown in the summary, instructions updated.
  - `test_rotation.py` → `sketches\rot_dip_test`: 555 with pin 8 in 5F straddles to 5E–8E (all 8 pins on holes);
    resistor at 0°, 90° (12F across the channel to 12D) and 270° (14A–14E); LED at 0° and 180°; TO-220 FET at 180°
    (legs up into 22A–24A) and 90° (28F–28H). Fritzing's export matches every predicted hole.
  - Same test exposed that R3 (14A–14E) and Q2 (28F–28H) were rotated onto a single strip, i.e. shorted. Nets showed
    it, but only implicitly → added an explicit warning "X is shorted: ... same net". No false alarms on led_demo
    or test_gate_driver.
  - **Live GUI check with screenshot.py:** rot_dip_test opened cleanly, "Routing completed", every strip holding
    a pin highlighted green (Fritzing recognises all connections, rotated parts included).
  - Regression: `test_client.py` still passes; its breadboard PNG is byte-identical to the verified export.
  - The running Claude Code session still uses the old server process; the new tools (rotate, contrib parts,
    shorted warning, rail-gap hint) take effect after `/mcp` reconnect or a restart.

- **Schematic layout (Steve: "1").**
  - Clipping first: measured `led_demo_schematic.svg`: content bounds right edge 167.334 = canvas width 167.334, so
    Fritzing's export canvas stops exactly at the outlines (not a PNG-conversion bug). Fix: `_padded_svg()` adds
    0.15 in on every side before resvg; applied to schematic and PCB PNGs (breadboard unchanged).
  - fzgen: `Part.sch_w/sch_h` from the schematic SVG; design may carry `schematic: {ref: [x, y]}` used for the
    schematic geometry (else the old 120 px row).
  - First size check gave 0 for resistor/555/FET (single-quoted SVG attributes) and 0.15 in for the LED (px read at
    90 dpi; it's an Illustrator file → 72 dpi, giving 0.19 × 0.31 in, matching the rendered size). Fixed both.
    Sizes now: resistor 0.41 × 0.09, LED 0.19 × 0.31, 555 0.9 × 1.2, FET 0.44 × 0.41, electrolytic 0.21 × 0.31 in.
  - Server `_schematic_layout()`: connectivity-ordered grid (described in "How it works" #8). First version used one
    cell width (largest symbol) for every column → small parts spread out next to a 555; changed to per-column
    widths.
  - Results: gate driver → R4, Q3, R5 side by side with short ratsnest lines; led_demo → LED next to R1, R1's pin 2
    no longer cut; rot_dip_test → tidy 4-column grid, shorted R3/Q2 visibly loop on themselves.
  - Regression: `test_client.py` passes; breadboard PNG still byte-identical to the verified export.
  - Not done: drawn schematic wires (still ratsnest), smarter flow (inputs left, outputs right, power top/bottom).
- **Drawn schematic wires (Steve: "1").**
  - Format copied from the reference sketch: 45 wires with `wireFlags="128"` = schematic traces; mils 9.7222,
    colour #404040; chained wires for bends.
  - fzgen: `Part.sch_pins` (terminal-element centres; units: svgelements gives 96/in for physical units, px files
    72 or 90 as before) and `_route_schematic()`; design key `schematic_nets`. Server passes every net between two
    or more parts (`report['raw_nets']`); `render(schematic_wires=false)` keeps the old ratsnest-only output.
  - v1 router (MST on distance, L-shape with the corner crossing fewer symbols): LED circuit fine, but in the gate
    driver the gate→R5 wire ran straight through the FET symbol, because *both* L corners crossed it.
  - v2: candidate routes include detours above/below/left/right of the symbols in the way; scored; MST over route
    cost. Result: no symbol crossed, but the gate net's detour (under the FET) crossed the source net's wire.
  - v3: +60 per crossing of another net's wire, and nets routed smallest first (the 2-pin source net goes first,
    the 3-pin gate net then detours over the top). Result: no crossings at all; reads R4 → gate → (over the top) R5,
    source → (bottom) R5's other end.
  - **GUI check:** opened in Fritzing, switched to the schematic view with PowerShell
    (`WScript.Shell.AppActivate` + `SendKeys('^3')`, Fritzing's Ctrl+3 = Schematic), captured with screenshot.py:
    **"Routing completed"**, connected pin ends green, the intentionally open ones (R4 pin 1, FET drain) red.
  - Regression: `test_client.py` passes; breadboard PNG byte-identical (schematic wires don't show there).
  - rot_dip_test: R1–R2 drawn; shorted R3/Q2 are single-part nets, left as Fritzing's ratsnest (visible flag).

- **Real circuit: power-cycler channel (Steve: "1"; images to be used in the public write-up and GitHub README).**
  - Parts found with search_parts: basic_fet_p (Q1, stands in for SUP70101EL), transistor_signal_PNP_TO92_EBC
    (2N3906 is E-B-C), basic_fet_n (Q3, IRL520), sparkfun-poweric-ptc-pth (F1), resistors.
  - `part_info` **crashed** on the SparkFun PTC: its breadboard SVG uses single-quoted attributes (same class of
    bug as the schematic sizes). Fixed in fzgen; part_info/add_part now return a message instead of crashing.
    Sweep over all 2,171 indexed parts: 2,106 load, 65 don't: 49 are Fritzing's *generated* generic parts (DIP ICs,
    pin headers: artwork made at run time, no SVG file), 15 have missing image files, 1 other. Pin headers matter
    → open item.
  - Rails measured from the breadboard part: top Z (y=9, blue line) = −, Y = +; bottom X (next to the blue line)
    = −, W = +. Rail holes skip columns 8, 14, 20, 26.
  - Built through the live MCP after a `/mcp` reconnect (the session had the pre-fix server): Q1 3J–5J, Q2 9J–11J,
    F1 4G–6G, R1 3H–7H, R2 10H–14H, R3 rotated 90° 10G across the channel to 10E, Q3 rotated 180° legs 14A–16A,
    R4 16C–20C, R5 12E–16E; 9 wires (VBUS to Y, GND to Z/X, rails joined at 29). Each step's net list checked;
    final nets match SPEC-TH exactly (VBUS_IN, Q1 gate, Q2 base, Q3 drain, Q3 gate, GND, output), open ends
    VBUS_OUT (F1 pin 2) and GPIO (R4 pin 2) as intended, no warnings. Breadboard render correct.
  - Automatic schematic: correct but unreadable, router warned of a wire through a symbol → built
    `place_schematic` (+ rotate/flip in fzgen, lesson 12). Trial on a copy (`sketches\pc_trial`):
    - v1: my pin choices were wrong for R2/R4/R5 (assumed connector0 = the "first" end; the net list says
      otherwise) → lesson: read the nets, don't assume. Also VBUS ran through Q2's base pin end (looked connected).
    - v2: pins from the net list + pin-touch penalty → readable, mirrors the hand drawing; one VBUS link hugged the
      transistor's edge (tie between two equal-cost routes).
    - v3: edge-hugging penalty → clean. Gate driver regression unchanged.
  - After another `/mcp` reconnect: placed the nine symbols on the real sketch with the live `place_schematic`
    tool (same coordinates as v3) and rendered breadboard/schematic/PCB at 2000 px. Schematic identical in layout to
    the trial, no warnings. PCB view: parts in a row with ratsnest only → not publishable yet.
  - GUI check: opened in Fritzing; breadboard and schematic both "Routing completed"; schematic pin ends green,
    only the intentional open ends (VBUS_OUT, GPIO) red. Lessons: a first Ctrl+3 didn't arrive (Fritzing not yet
    focused) → now retried until the window title says "[Schematic View]"; **Ctrl+0 in Fritzing 1.0.8 is the
    Welcome tab, not Fit in Window** (it overwrote the breadboard screenshot; deleted).
  - **Publication set** in `docs\images\` (Steve: "use the images from this for the public write up and github
    readme"): exported breadboard (2000 × 1763) and schematic (2000 × 2000), plus the Fritzing-window schematic
    screenshot; `docs\images\README.md` records provenance, the parts table, every tool call and the credit line
    ("Created with Fritzing"). Source sketch copied to `docs\example\` (.yaml + .fzz). Trial copy deleted.
  - **Steve: the breadboard image is still messy; don't use it yet.** Moved to `docs\images\not-ready\`. What's
    wrong: wires cross Q1's body (two red VBUS wires, the black GND wire), the long orange collector→gate jumper
    runs along row I under three other wire ends, both TO-220s cover rail holes and Q3 hangs below the board.
    Cause: the MCP checks electrical correctness only; nothing scores how a breadboard *looks*. (bbviz had a rule
    against leads in holes under another part's body; fzgen/the MCP don't yet.) Publishable now: the schematic
    export and the Fritzing-window schematic screenshot.
- **Breadboard tidiness rules (Steve: "yes, do the breadboard tidiness rules").**
  - fzgen reports breadboard geometry: each part's body box (legs excluded, rotation applied), each wire's ends,
    the board outline.
  - Server `_layout_check()` runs with every net calculation. Two levels:
    - **WARNING, can't be built:** a part's body sits over a hole another pin or wire end needs.
    - **TIDINESS:** wire over a part body; wires crossing; a wire passing over a hole in use by *another* net (looks
      connected); a part covering rail holes; a part hanging off the board; a rail jumper that slants, with the
      free rail hole most nearly in line suggested.
  - First run on the published power-cycler layout found **two can't-build errors**: the VBUS wire (5Y) and the
    GND wire (7Z) go into rail holes underneath Q1's body. Plus every mess Steve saw. First version also flagged
    wires passing holes on their *own* net (harmless) → filtered with the net union-find.
  - Re-layout trial (`test_tidy_layout.py` → `sketches\pc_tidy_trial`): TO-220 Q1 turned 180° with its legs in
    row F, body lying across the channel (no rail hole hidden); Q3 drain on R3's column (no jumper);
    collector→gate jumper alone on row H; GND through column 10 top and bottom. Nets identical to SPEC-TH, no
    warnings.
  - Rail jumpers still slanted: measured the board: rail hole n is at x = 17 + 9(n−3) px, column c at
    13.6 + 9(c−1) px, so rails are offset 3.4 px (0.04 in) and rail hole c+2 is most nearly above column c (if it
    isn't one of the gaps 8/14/20/26). Added the slant note with that suggestion; applying it straightened the
    wires. Remaining notes: Q2 and Q3 cover unused rail holes, Q3's tab hangs below the board (normal for a
    TO-220 leaning over the rails).
  - Regression: `test_client.py` passes, gate-driver breadboard PNG byte-identical.
  - **Steve's review of the trial:** "if I was building this by hand, the red wire crossing over the left leg of
    the transistor would be an issue for me. I'd move the top of the black wire one hole to the left, exposing a
    hole for the top of the red wire to move one hole left as well."
    - Why the checker missed it: I had exempted holes on the wire's own net ("can't mislead"). True electrically,
      wrong physically: a wire over a lead is in the builder's way whatever the net.
    - Fix: fzgen now reports each bendable lead (hole end + body end, rotation applied); the checker flags a wire
      running over any lead ("Wire2 runs over the E lead of Q2"). Same-net holes stay exempt (a lead in the way is
      the lead check's job), duplicate hole/lead notes merged.
    - The slant rule had *caused* the problem (it pushed the red wire to 13Y, the most in-line hole, across the
      lead). Now it only suggests rail holes whose straight wire would be clean (no body, lead, wire crossing or
      other-net hole in the way) and stays quiet if the current hole is already the best clean one.
    - Steve's fix applied (black 10J→11Z, red 12I→12Y): clean (only the rail-cover/hang notes). Probe with only the
      red moved: the checker reports "Wire5 passes over hole 12Y (used by Wire2): looks connected", i.e. exactly
      Steve's reason for moving the black wire first.
    - Lesson for the write-up: a hand builder's eye caught what the geometry rules allowed; the rule set grew from
      his review. Keep asking Steve to look before publishing.
  - **Rebuilt `power_cycler_channel` through the live MCP** after `/mcp`: create_sketch(overwrite), 9 add_part,
    8 add_wire, 9 place_schematic, render at 2000 px. Every step's summary showed nets + layout check; final: nets
    = SPEC-TH, no warnings, only the rail-cover/hang notes. Schematic identical to the approved one.
  - GUI check: the old version was still open in Fritzing, so the copy in `docs\example\` was opened (different
    path → Fritzing loads it fresh; the old window can't be confused with it). Breadboard view opened at 334%,
    every used strip green, "Routing completed"; schematic (Ctrl+3, retried until the title said so) "Routing
    completed", only VBUS_OUT and GPIO ends red.
  - `docs\images\` refreshed: schematic export + GUI schematic (approved earlier); new breadboard export (2000 ×
    1629) + GUI breadboard screenshot marked **pending Steve's OK**; first layout kept as
    `not-ready\power-cycler-channel_breadboard_v1-messy.png` (the write-up's "before"). README there lists every
    tool call of the rebuild.

- **Off-board wiring (Steve: "we missed something on one of the to do lists? like off board wiring").**
  - Controller choice drove a spec change first (logged in the usb-power-cycler notebook): Steve's boards are a
    30-pin classic and 44-pin S3s, most ESP32 boards don't fit a breadboard with both sides reachable, end users
    will have anything → the cycler gets a generic 11-pin J_CTRL header, and the Fritzing sketch shows "any ESP32".
    A community DevKitC part (vanepp, forum thread 17213) was downloaded, inspected (safe zip, 38 generic pins, GND
    bussed, no licence) and parked in `parts-incoming\esp32-devkitc-v4\` with a README.
  - **Generated parts.** Fritzing's own pin headers are generated at run time (their fzp is cached in
    `%APPDATA%\Fritzing\Fritzing\partfactory\...` but not their SVGs). Instead fzgen now makes its own parts:
    `tools\fzgen\headers.py` writes a 1×N 0.1 in header (fzp + breadboard/schematic/PCB SVG; schematic shows a
    labelled, numbered box; PCB pads 0.038 in drill). With `module="name"` the breadboard view is a small breakout
    board with the name printed and labelled pins along one edge (`pins_edge` bottom/top); it sizes itself to its
    text (first version clipped a long name and overlapped labels on a 3-pin board).
  - fzgen: second parts root `tools\fzgen\generated\` (folder `fzgen`); `fzp_path()`/`svg_path()` search both;
    `write_fzz()` packs non-library parts into the .fzz as `part.<file>.fzp` + `svg.<view>.<file>.svg` (the .fzpz
    naming). **Verified: Fritzing 1.0.8 loads a generated part from inside the .fzz** (export shows it).
  - Schematic router fixes found with the header: (1) a wire ran along the column of pin ends, looking like it
    joined GND/3V3/SDA/SCL: the pin-touch penalty only knew pins of routed nets → now every pin of every part;
    (2) no way out of a pin row → candidates may first step 2 grid out of each pin (stubs) before turning.
    Approved power-cycler schematic re-rendered: unchanged.
  - **Off-board placement:** `place_offboard` (pin on a grid point beside the board; warns if it lands on a hole),
    wires to part pins (`J1.OFF1`, checked), `add_wire(via=[[x, y], ...])` bent wires (a chain of straight wires,
    every segment named Wire<i>), `make_header(labels, title, module, pins_edge)` tool.
  - Layout check additions: off-board parts don't get "hangs off the board"; a wire may cross the body of the part
    it plugs into (pins sit inside a connector's outline); **parts overlapping each other** (found when two USB
    modules overlapped in a render; no false alarms on the other sketches).
  - SparkFun USB parts: wires appeared to meet the connectors in the wrong place. Checked: svgelements applies the
    SVG's translate() groups correctly; SparkFun's drawing simply puts VBUS/GND/D+ on the connector's rear edge and
    D− elsewhere. Not a bug, but unusable for a tidy picture (D− on the far side).
  - Layout trials (`test_offboard.py` → `sketches\pc_offboard_trial`): separate USB-B/USB-A modules always forced
    the D+/D− pair to cross the output's power wires. Resolution, matching Steve's hand schematic ("D+, D− pass
    straight through (not shown). Only VBUS is switched"): one **USB pass-through board** module (GND, VBUS_IN,
    VBUS_OUT; D± and GND joined on it). PTC moved to 5I–7I so VBUS_OUT leaves 7J upwards. Controller module "Any
    ESP32 (controller, J_CTRL)" below the board, right of Q3's tab; OFF1 → R4's free end, GND → bottom − rail.
    Nets correct, no warnings, only the rail notes. Regression passes. Awaiting Steve's review.

- **Repeated pin names (back on the MCP after the usb-passthrough board).** The real pass-through board's header
  is GND, VBUS_IN, VBUS_OUT, GND. `make_header` used to refuse repeated labels, and fzgen's pin table mapped a
  name to one connector, so a repeated name would silently pick the last pin. Now: repeated labels are allowed;
  fzgen keeps such names out of the name lookup (`Part.ambiguous` = name -> connector ids); every "no pin"
  error says e.g. `pin name "GND" is used by 2 pins (connector0, connector3); give the connector id instead`.
  Regression `test_client.py` passes. *Live MCP needs `/mcp` to pick this up.*
- **Off-board trial rebuilt with the real board** (`test_offboard.py`): module "USB pass-through (B in hub, A out
  ESP32)" with pins GND, VBUS_IN, VBUS_OUT, GND; `USB1.connector0` -> 6Z, VBUS_IN -> 7Y, 7J -> VBUS_OUT; second
  GND left unused (pin 1 carries ground). Nets as intended. The layout check notes Q2 (TO-92) and Q3 (TO-220)
  bodies drawn over rail holes, and Q3 drawn past the board edge; the published `power_cycler_channel`
  reports the same, so they predate this change (images Steve approved). To decide: whether that rule should
  ignore parts that stand up off the board.

- **Off-board modules folded into the published `power_cycler_channel`** (Steve approved the trial picture:
  "1"). Backup first: `snapshots/power_cycler_channel-pre-offboard-20261203/`. Script `apply_offboard.py`
  (reproducible from that backup). Auto-placed schematic read badly: VBUS_IN and VBUS_OUT left the USB module
  on the same vertical line (looked joined), and the controller's GND wire ran across the PTC's pin end. Fixes:
  the breadboard ground wire now uses the module's pin 4 (`USB1.connector3` -> 10Z) instead of pin 1, so the
  schematic pins read VBUS_IN, VBUS_OUT, GND top to bottom; `place_schematic` USB1 connector1 at (26, 4) (level
  with the VBUS_IN line) and J1 connector0 at (27, 20) (on the GND line). Result: no crossings, no false joins.
  Breadboard and schematic PNGs re-exported in `sketches/power_cycler_channel/` (Steve to look; the README
  images in `docs/images/` are still the earlier approved ones).
- Steve asked what the green two-pin rectangle at I5-I7 is: F1, the PTC fuse. The SparkFun part's breadboard
  image is a green footprint, not a polyfuse. Item added: a better-looking PTC part.
- **Layout check: parts that stand up.** "Covers rail holes" and "hangs off the board" no longer apply to parts
  whose bendable legs all leave one side of the body (`_stands_up`: TO-92, TO-220, LEDs, radial caps), because
  Fritzing draws them lying down but they stand above the holes. Axial parts (resistors) and modules are still
  checked; "can't be built" (body over a hole something needs) still applies to every part. Checked:
  Q1/Q2/Q3 standing, R1/R3/F1/USB1 flat; all sketches now tidy-clean; a tall flat module over the rails is still
  flagged (16 rail holes + hangs off); test_client / test_rotation / test_tidy_layout run clean (they print,
  they don't assert: worth adding asserts).

- **Part numbers -> packages, with pin order** (`part_number` tool, `part_numbers.yaml`). Fritzing's generic
  parts carry no part numbers, and matching the package isn't enough: several lookalikes have their legs in a
  different order from the real part, so a breadboard built from the picture would be wired wrong. Found by
  reading each part's breadboard legs left to right (fzgen pin positions): SparkFun TO-92 MOSFET D-S-G (2N7000 is
  S-G-D, BS170 D-G-S); SparkFun 78xx "sink", "--to-220", "to-92" GND-IN-OUT (a 7805 is IN-GND-OUT; only "78xx-side"
  matches); SparkFun 317 "sink" ADJ-IN-OUT (LM317 is ADJ-OUT-IN; "317-sink_1" matches). Real pinouts checked from
  LCSC listings (EasyEDA symbol + footprint pad numbers) via pcbparts, not from memory: 2N3904 onsemi E-B-C,
  2N3906 E-B-C, BC547 C-B-E, 2N7000 S-G-D, BS170 D-G-S, IRL520 / IRLZ44N / SUP70101EL G-D-S, TIP120 B-C-E,
  L7805 IN-GND-OUT, LM317 ADJ-OUT-IN. **Makers differ:** a JSMSEMI 2N3904 listing shows C-B-E, so every answer
  says to check the datasheet of the part in hand. The tool re-checks each table entry against the Fritzing
  part's legs every time (all 11 entries match). `add_part(part_number=...)` records the number (shown by
  show_sketch) and refuses a mismatch, e.g. 2N7000 on the SparkFun FET, or L7805 on the "78xx-sink" part.
  2N7000 and BS170 have no matching Fritzing part: they need generated parts (the "create parts" item).
  `search_parts` shows the table entry first when the query is a known part number. The published
  `power_cycler_channel` now records Q1 SUP70101EL-GE3, Q2 2N3906, Q3 IRL520 (all three generic parts confirmed
  right). Tests run clean. *Live MCP needs `/mcp` for the new tool.*
- Steve: building a W5500 Lite module for KiCad with a 3D model "was a nightmare". Noted as a first candidate
  for the "create parts for Fritzing and KiCad" item.
- **Generic DIP ICs** (`make_dip` tool, `tools/fzgen/dips.py`). Fritzing's generic IC / mystery part has no
  SVG files (drawn at run time), so make_dip writes an ordinary part like make_header does: dark body with the
  chip name, notch left, pin-1 dot; schematic box with pin numbers and names; 0.1 in PCB pads (pin 1 square).
  Pin order is the real top view (1..N/2 along the bottom left to right, the rest back along the top), so pin 1
  in row E puts the top row in F. Tested: NE555 at 10E (GND 10E, CTRL 13F, VCC 10F as on a real 555), 74HC595
  DIP16, L293D with four GND pins (asks for the connector id), odd pin count refused. Fritzing opened and exported
  both views (`render`), images checked. Tests run clean. *Live MCP needs `/mcp` for make_dip and part_number.*
- **Pass/fail tests** (`run_tests.py`, plain Python asserts, pytest isn't installed). 14 checks: the published
  power_cycler_channel nets (exact), no warnings/tidiness and part numbers; tidy trial clean; double-booked hole
  flagged; rotation/DIP holes (555 GND 5E, 180-degree FET legs reversed, LED mirrored, rotated resistor across
  the channel); error paths explain instead of crashing; part-number table vs. real legs, lookup and add_part
  refusal; make_dip hole positions, bad pin counts, repeated GND; make_header; the server over stdio lists all 14
  tools. `--render` also has Fritzing export a test sketch. **Bug found by the new render check:** rendering a
  sketch with a single part crashed (`max()` of an empty column in the automatic schematic grid: one part gave a
  two-column row). Fixed by capping the row width at the part count; no change for 2+ parts. 14/14 pass.
- **Signal-flow schematic layout** (automatic placement in `render`, replaces the connectivity grid).
  Power nets (on a rail, or named VCC/VBUS/3V3/GND...) are not signal paths. Inputs = parts with a pin like
  GPIO/OFF1/IN/EN/TRIG on a signal net, outputs = parts whose signal pins are all like OUT/VBUS_OUT/TX. Column =
  steps from an input (breadth first), outputs at the right; parts carrying the signal on sit on one baseline,
  side parts tied to + go above, to GND below; unconnected groups get their own band underneath. Two-pin parts
  are turned so wiring runs straight (previous-stage pin on the left; side parts stand up, signal end toward the
  baseline; the rotation is chosen by testing where the pin lands, not assumed). One-sided connectors are mirrored
  to face the circuit (input header pins right, output pins left). Hand placement still wins.
  Trial on power_cycler_channel with the hand placement removed (`sketches/flow_trial`): J1 -> R4 -> Q3 -> R3 ->
  Q2 -> Q1 -> F1 -> USB1 left to right, R2 above Q2, R5/R1 standing below to the GND line; readable with no hand
  placement. Three renders to get there: v1 resistors backwards (wires looped over), v2 J1 pins facing away.
  New test `schematic_signal_flow`; 15/15 pass. Published sketch unchanged (keeps its hand placement).
- **Schematic layout refinements after Steve's review of `flow_trial_schematic.png`** ("the resistor above the
  transistor is awkwardly placed"; "I still would have made it horizontal"; final: "there we go, i like it").
  - A resistor across two pins of one transistor (R2 base-emitter on Q2, R5 gate-source on Q3) now lies **flat**
    at the height of the transistor's supply-side pin, 0.2 in beside it: that end joins straight, the other end
    drops to the signal wire. **Steve's preferred style.** (First try put the body over the transistor: sign error.)
  - Other pull-ups/pull-downs (R1, Q1 gate to GND) stand vertical, lined up under/over the pin they connect to,
    0.2 in from their own stage (not from the tallest part in the row).
  - Transistors with 3-4 pins are mirrored top to bottom when that puts the supply pin up and the ground pin down
    (Q1, the high-side P-FET, now has its source up: removed a VBUS wire that looped under the GND line).
  - Router: nets carry a kind (pos/gnd/sig); a supply wire dipping below its pins or a ground wire rising above
    them costs 4 per px. (Didn't fix the loop on its own: the router joins pin to pin only, it can't tee into a
    wire already drawn. Possible later improvement.)
  - No router warnings; tests updated (`schematic_signal_flow` checks R2/R5 flat, R1 upright, Q1 flipped). 15/15.
- **False connections in the automatic schematic (Steve: "the schematic shows vbus in and vbus out shorted").**
  In `flow_trial_schematic.png` the VBUS_IN wire ended exactly on the corner of the PTC -> VBUS_OUT wire: drawn as
  a junction, so the two nets looked shorted (the netlist was right). Fixes in the router (`tools/fzgen/fzgen.py`):
  - a wire end on another net's wire, or another net's wire end on this wire: cost 2000 (was not checked);
  - a wire over another pin's end (incl. unwired pins, e.g. USB1 pin 1 GND): cost 500 -> 2000;
  - pins try stubs of 0.2, 0.1 and 0.3 in before turning, so neighbouring pins (VBUS_IN / VBUS_OUT) don't share
    one vertical (the clean route wasn't even a candidate before);
  - **final check after routing**: any two nets touching -> warning "look SHORTED"; a wire over a pin end ->
    warning. So it can't pass silently again. `crosses a symbol` warning now only for real symbol crossings.
  - `FZ_ROUTE_DEBUG=1` prints the best candidate routes for a USB1.connector1 net (kept for debugging).
- Steve: "lower ptc so it's horizontal with vbus out": a two-pin baseline part feeding an output connector now
  moves to that connector pin's height (exact, since SparkFun's PTC pins are ~1 px off the grid). Done.
- Steve: "lower the esp32 a bit so off1 lines up with the resistor instead of doglegging": an input connector in
  the first column now moves up/down so its signal pin is level with the two-pin part it feeds (J1 OFF1 -> R4
  straight). The connector moves, not the chain. Done; checked in the routing test.
- New test `schematic_routing_has_no_false_connections` (no schematic warnings, PTC level with VBUS_OUT). 16/16.
  The published power_cycler_channel (hand placed) re-rendered with the new router: no warnings.
- **Schematic labels** (Steve: "will you add component names and values?"). fzgen writes Fritzing's
  `titleGeometry` + `displayKey` (format copied from Fritzing's own TrafficLight.fzz): name (`""` key), part number
  (instance property `part number`, from add_part's part_number) and value (`resistance`). Placement: four spots
  (above/below/right/left; upright symbols try right first), each slid along the side and outward in 0.1 in steps;
  the nearest spot clear of wires and other symbols wins. Published power_cycler_channel: all labels beside their
  parts, none on a wire. flow_trial: R5 (squeezed between the OFF1 and GND wires) gets its label just below the GND
  wire, clear but one wire away. `design['schematic_labels'] = False` turns labels off. 16/16 tests.
- **OFF1-OFF5 renamed PORT1-PORT5** (Steve: "what does OFF1-5 mean on the esp32? not a common esp32
  designator" -> "port 1-5, and then the gpio # when we have it"). They were the controller header's signal names
  (OFFn = turn USB port n off, HIGH = off), not ESP32 pins. New J_CTRL header `fzgen_header_1x11_657606cf.fzp`;
  published power_cycler_channel, flow_trial, ptc_trial, apply_offboard.py, test_offboard.py, run_tests.py
  updated; `PORT\d+` added to the signal-flow input names. Backup:
  `snapshots/power_cycler_channel-pre-port-rename-20261203/`. **To do: replace PORTn with the GPIO numbers once
  Steve picks the ESP32 board** (and update usb-power-cycler SPEC-TH, which still says OFF1-OFF5).
- **Yellow PTC part** (`make_ptc`, `tools/fzgen/radial.py`): radial polyfuse drawn as a yellow disc standing on two
  leads 0.2 in apart, marking printed (e.g. "1.1A"), same pin ids as SparkFun's PTC (drop-in). Parts can carry
  `<tag>standing</tag>` so the layout check knows they stand up (no rail-cover / hangs-off notes).
- **Searching for a clean breadboard with the yellow PTC** (Steve: "search for a clean breadboard arrangement").
  Scripted search over F1 position, USB board x, and the four corner wires, judged by the layout check, nets
  required identical to the published sketch. Search 1 (issues only): clean but long wires. Search 2 (issues, then
  wire length): USB board at x=10, F1 5J-7J, short wires, 0 issues, but VBUS_OUT's bend sat on the VBUS_IN wire:
  looked joined. **New layout check:** two wires of different nets within 4 px (~0.04 in) -> "nearly touches ...
  looks connected". Published sketch passes it. Search 3 running with the new check.
- **Schematic router: tees** (Steve: "start on the router"). A pin may now join its net by a tee into a wire of
  that net already drawn, not only pin to pin; the wire is split at the tee so the ends meet as Fritzing needs.
  New final check: drawn wiring followed end to end must give exactly the nets (warns "broken into N pieces" /
  "joins different nets"). New test `schematic_file_matches_nets` (with `--render`) reads the written .fzz back and
  compares its schematic connectivity with the breadboard nets; proven to catch faults (detaching any one of the
  33 schematic wires is caught 33/33). 17/17 tests pass. flow_trial and published schematics re-rendered, no
  warnings. Backup of the old router: `%TEMP%/fzgen_pre_tee.py` (temporary).
- **PTC search 3** (with the near-touch check): same layout as search 2 but VBUS_IN -> 9Y; 0 issues reported.
  Looking at the render: the VBUS_IN wire ends under the PTC disc's edge, and VBUS_OUT's bend sits on a + rail hole
  (VBUS_IN net) so it looks plugged in. **Checker gap:** a wire bend or end resting on an unused hole of another
  net, or under a standing part's drawing, isn't flagged. Published sketch not changed; waiting for Steve.
- **Decision (Steve, 2026-12-03): keep the SparkFun PTC in the published power_cycler_channel**; the yellow PTC
  (`make_ptc`) is for new sketches only. PTC search closed; `sketches/ptc_trial` kept as a reference only.
  Checker gap (wire bend/end on another net's unused hole, or under a standing part) stays an open item.

### 2026-12-03 (Claude app session, after the GitHub release)

- **Clean schematic for the power cycler** (Steve: the Fritzing schematic "looked like it was drawn by a 12 year
  old"; the schemdraw drawing in `usb-power-cycler\docs` read much better). What made it read badly: PORT1 ran
  from J1 (bottom right) round the whole left edge to R4; VBUS_OUT climbed back up from the PTC; R2 looped over
  the top to Q2's emitter so there was no VBUS rail; ground was three short wires at three heights; R5's ground
  end hung below the ground line.
- Done in the Claude app's Linux workspace, not on the PC: Fritzing isn't there, but this repo's own code is.
  The `fritzing-parts` library at the same commit as Fritzing 1.0.8 (27535f2) was fetched sparsely, the server
  imported without calling Fritzing, and `work/sch_preview.py` (Claude app scratch, not in the repo) redrew the
  schematic from the written `.fz` (each symbol's SVG at its geometry + transform, plus the wires) as a check.
  First proved against Fritzing's own export of `power_cycler_channel`: same wires, same symbols, same labels.
  (The preview redraws Fritzing artwork outside Fritzing: internal check only, never published.)
- New layout, by hand with `place_schematic` coordinates (sketch **`power_cycler_clean`**, a copy of the
  published one; breadboard unchanged): VBUS_IN rail along the top from R2 through Q2's emitter to Q1's source
  and down into USB1; control left to right (J1 PORT1 -> R4 -> Q3 -> R3 -> Q2 -> Q1); power path Q1 -> F1 ->
  USB1 VBUS_OUT straight across; J1 mirrored on the left with PORT1 level with R4; R2 flat beside Q2 (Steve's
  style); R5 and R1 hanging down to ground.
  - Tries: v1 R2 looped (its VBUS end and Q2's emitter at different heights); v2 R5 flat on the ground line
    forced J1's ground to run a second parallel line under it -> R5 vertical; ground still a staircase -> bus.
- **fzgen: ground bus** (`schematic_ground_bus`, see "How it works" #14) and **hand-placed labels**
  (`label_at` / `place_schematic(label_x, label_y)`). Both opt-in: every existing sketch builds byte-identical
  .fz XML before and after (power_cycler_channel, flow_trial, ptc_trial, pc_offboard_trial, led_demo,
  test_gate_driver, hdr_test). Labels moved by hand on the clean sketch: Q1, F1, R1, R5, Q3.
- New test `schematic_ground_bus_and_labels`: no schematic warnings, the written file's schematic wiring equals
  the nets, ground is one bus below every other wire, hand-placed labels land where asked. In the Linux
  workspace 14 of the 16 in-process checks pass; the other two need Fritzing itself (rotation render, MCP over
  stdio with the installed parts) and must be run on the PC.
- `hdr_test`'s generated header (`fzgen_header_1x11_3d79ec35`) was missing from `tools\fzgen\generated`, so the
  sketch couldn't rebuild from a fresh clone; restored from inside its own .fzz.
- **To do on the PC:** open `sketches\power_cycler_clean\power_cycler_clean.fzz` in Fritzing (check "Routing
  completed", junction dots, J1's text readable when mirrored), run `python run_tests.py --render`, and if Steve
  likes it, make it the published schematic (README images) in place of `power_cycler_channel`'s.

### 2026-12-04 (Claude app session): Fritzing built from source on Linux

- **Why:** the Claude app's cloud workspace had no Fritzing, so the clean schematic could only be checked with a
  home-made preview, and two tests couldn't run. Steve: "Dont you have access to the fritzing source code on
  github? You could compile your own version and use the mcp code to run it". Yes.
- **How** (now `tools\build-fritzing-linux.sh`, Ubuntu 24.04, 2 cores, about 20 minutes):
  - Source: `fritzing-app` at 5aa56a5 (the commit in the 1.0.8 MSI's file name) and `fritzing-parts` 27535f2.
  - Blocker: Fritzing 1.0.8 requires Qt 6.5.3 to 6.10.x (`phoenix.pro`), Ubuntu 24.04 has 6.4.2, and
    download.qt.io is not reachable from the workspace. conda-forge is: micromamba + Qt **6.10.2** (the newest in
    range that also has qt6-serialport), libgit2, quazip, Boost headers, ngspice, zlib, GL headers.
  - Clipper 6.4.2 taken from the pyclipper source package (it vendors clipper.cpp) and built as
    libpolyclipping.so; svgpp 1.3.1 from GitHub.
  - Fritzing's `pri/*detect.pri` scripts look for each library at a fixed path beside the source tree; links put
    them there, no Fritzing file edited.
  - Snags: conda's quazip is built with QTextCodec, so `QT+=core5compat` on the qmake line; zlib.h and GL/gl.h
    were missing until zlib and libgl-devel were added.
  - Install layout like Windows: `fritzing-parts` next to the executable, `Fritzing -db .../parts.db` once
    (5 s, 16.7 MB), and a wrapper `fritzing-headless` that sets `QT_QPA_PLATFORM=offscreen`. The MCP uses it via
    `FRITZING_EXE` / `FRITZING_PARTS`; nothing in server.py changed.
- **Check against the PC:** the published `power_cycler_channel.fzz` exported here gives the same three files
  as Fritzing on Windows: breadboard and PCB identical in size, schematic differing only in 19 transform lines
  of mirrored labels (about 0.5 px, font metrics: different fonts on Linux).
- **Tests:** all 18 pass here with `--render` after one test fix: `mcp_stdio_lists_tools` started the server
  with the MCP client's minimal default environment, so FRITZING_PARTS never reached it (it passed on the PC only
  because the Windows defaults are right there). It now passes the environment through.
- **`power_cycler_clean` rendered by Fritzing** for the first time: as intended (junction dots on the tees, one
  ground bus, J1 mirrored with readable text, labels beside their parts). Its .fzz content is identical to the
  copy on the PC.
- Quirk seen, not fixed: Fritzing draws a junction dot at the corner where a wire leaves one of the generated
  header parts (J1 GND, USB1 VBUS_IN) although only two wires meet there. Not the stub length (tried 0.2 in:
  no change, and it moved USB1's ground drop into VBUS_IN's column, so reverted). Probably how the generated
  header's pin shape overlaps the wire end; to look at in headers.py.
- Fritzing tries fritzing.org and blog.fritzing.org at start-up (update check, news); the workspace blocks them,
  no effect on exports.

### 2026-12-04 (Claude app session): KiCad import

- **Why:** Steve's pipeline is KiCad for boards and 3D renders (the LED USB board went to PCBWay that way); what
  KiCad doesn't make is a breadboard picture for Instructables and social posts. So the MCP reads the KiCad design
  and checks the breadboard against it.
- **Reading KiCad** (`kicad_import.py`, a small s-expression parser, no KiCad needed):
  - `.kicad_pcb`: every pad carries its net name, so the board file alone gives parts, values, footprints, nets.
  - Netlists from `kicad-cli sch export netlist`: `--format kicadxml` (`.xml`) and the default s-expression
    (`.net`). `.kicad_sch` is exported to XML with kicad-cli when it is installed.
  - Checked on KiCad's own pic_programmer demo (63 parts): board file, XML and s-expression give the same nets.
  - Net names: leading `/` dropped, escapes (`{slash}` and friends) undone; module pin labels shortened
    (`pic_sockets/VCC_PIC` -> `VCC_PIC`, `Net-(D10-Pad2)` -> `D10-2`).
- **Choosing parts** (`_kicad_choose` in server.py): part-number table, then R / LED / D / C (polarised by
  footprint) / RV trimmer / L inductor / DIP-N generated DIP, else a generated breakout module, one pin per net,
  ground and power first. KiCad conventions used: LED and diode pin 1 = cathode, polarised capacitor pin 1 = +,
  pot pin 2 = wiper.
- **Not guessed:** TO-92/TO-220 parts with no known part number (BC237, BC307 in the demo) become modules;
  pin orders differ by maker, so a wrong guess would make a picture that looks right and isn't.
- **The check:** each edit's summary compares breadboard nets with KiCad nets: NOT CONNECTED, SHORT, EXTRA, not
  placed yet, or OK. Pins are addressed as `pad:N`.
- **led_usb example:** the LED board laid out on the half breadboard (USB-C as a 4-pin module, CC resistors
  across the channel, LED upright, anode jumper under the board). KiCad check OK. First schematic was the
  automatic layout (a tall column with long runs); hand-placed instead, with a new option: a ground bus *above*
  the parts (`schematic_ground_bus: 5` when every ground pin is lower), because J1's GND pin is its top pin and a
  bus below made ground cross VBUS and both CC lines. Result: no crossings.
- Lesson: the generated header symbol's pins are on the **left** unflipped; `flip="h"` puts them on the right.
- Tests: `kicad_board_file_reader`, `kicad_import_chooses_parts`, `kicad_check_finds_problems`,
  `schematic_ground_bus_above`; 22/22 with `--render` on the Linux build.

### 2026-12-04 (Claude app session): v0.1.0 public release prep

- Steve: release the original scope publicly, KiCad as an optional module. KiCad code moved to `kicad_addon/`
  (`reader.py` = the old kicad_import.py, `tools.py` = part choice, import_kicad, the check). The server keeps
  three hooks (`pad:N` pins, the check, loading on first use) and registers `import_kicad` only with
  `FRITZING_MCP_KICAD=1`. A sketch imported from KiCad still opens if the folder is deleted (check skipped,
  with a note). Test `mcp_stdio_lists_tools` now proves the tool is absent by default and present when on.
- Repo tidy: removed the one-off trial scripts and sketches (`apply_offboard.py`, `test_offboard.py`,
  `pc_offboard_trial`, `ptc_trial`, `flow_trial`, `hdr_test`), fzgen's before-fix copies, and generated parts no
  committed sketch uses; added `requirements.txt`; setup docs made generic (no paths from Steve's PC).
- Front page: the led_usb breadboard + schematic lead, the clean power-cycler schematic below.

### 2026-12-04 (Claude app session): server install

- **HTTP mode** (`FRITZING_MCP_TRANSPORT=http`): streamable HTTP for a server next to n8n. Refuses to start without
  `FRITZING_MCP_TOKEN` (24+ characters); every request needs `Authorization: Bearer <token>` (constant-time
  compare); binds 127.0.0.1 unless told otherwise; the SDK's Host-header (DNS rebinding) check stays on, with
  `FRITZING_MCP_ALLOWED_HOSTS` for Docker service names. Test `mcp_http_needs_token`: no token -> refuses to start;
  no or wrong token -> 401; foreign Host -> refused; with the token a real MCP client lists the tools. 23 tests.
- **Docker image**: stage one runs `tools/build-fritzing-linux.sh` unchanged; stage two keeps only a run-time
  conda environment (Qt 6.10.2 and friends, no compilers) plus Fritzing and its parts. Checked here without Docker:
  the build environment moved aside, Fritzing rendered led_usb with only the run-time libraries (RPATH points into
  the build tree, which doesn't exist in the image, so the loader falls back to `LD_LIBRARY_PATH`).
- **CI** (`.github/workflows/image.yml`): build, run the whole test suite inside the image with rendering, then
  publish `ghcr.io/kk4hfj/fritzing-mcp`. First run failed: the build script fetched the Clipper source with
  `pip download`, which compiles Cython just to read pyclipper's metadata and fails in a container without a
  system C compiler (it worked in the Claude workspace only because that has gcc). Now the source archive comes
  straight from PyPI with its SHA-256 pinned.
- **Secret scan** (`.github/workflows/secrets.yml`, `.gitleaks.toml`): gitleaks over files and full history on every
  push, with extra rules for Tailscale keys and addresses, Hostinger server names, public IPv4 addresses and n8n
  webhook URLs. The rule file is exempt from its own scan (its comments name the ranges).
- Deployment lives in KK4HFJ/agent-stack (this image + agent browser + headless KiCad behind one gate, on the
  tailnet only).

### 2026-12-04: PC switched to the GitHub clone

- Claude Code (PC) compared its `kicad-projects\fritzing-mcp` with GitHub `main` (4af38a9) before changing
  anything. GitHub had all of the PC's 2026-12-03 code plus the overnight work; the PC-only items were older
  wording and local material (trial sketches and scripts, cache, parts-incoming, snapshots).
- Steve approved; the PC now uses `kicad-projects\fritzing-mcp-repo` (upstream GitHub). Local trial files are
  kept out of git with `.git/info/exclude`. `.mcp.json` points at the clone's `server.py`. 23/23 tests pass on
  Windows with `--render`; after `/mcp` the live server lists `led_usb`, so the PC runs the GitHub copy.
- Backup: `snapshots\pre-github-sync-20261204.zip` (old folder + old tools\fzgen). Steve OK'd removing the old
  `kicad-projects\fritzing-mcp` folder.

### 2026-12-04: PyPI package and MCP Registry entry (v0.1.1, not published yet)

Steve: "Yes to all" to packaging for PyPI, a v0.1.1 with registry metadata, and announcement drafts for review.

- **Packaging without moving files.** `pyproject.toml` maps `fritzing-mcp/` to the `fritzing_mcp` package and
  `tools/fzgen/` to `fritzing_mcp.fzgen`, so the checkout layout, `python fritzing-mcp/server.py`, the Docker
  image and every doc link stay as they were. `setup.py` only keeps `run_tests.py` and `test_*.py` out of the
  wheel.
- **Two ways to import.** `server.py` sets `INSTALLED = bool(__package__)`. Installed, it uses package imports
  (`from .fzgen import ...`, `from .kicad_addon import tools`); in a checkout it still puts `tools/fzgen` on
  `sys.path`. The fzgen generators try `from . import fzgen` first and fall back to `import fzgen`.
- **Where an installed copy writes.** site-packages may be read-only, so sketches, generated parts and the parts
  index go to a per-user folder: `~/.local/share/fritzing-mcp` (`XDG_DATA_HOME`), `%LOCALAPPDATA%\fritzing-mcp`,
  `~/Library/Application Support/fritzing-mcp`, or `FRITZING_MCP_DATA`. A checkout keeps writing beside
  `server.py`. Found and fixed on the way: the cache folder was made with `mkdir(exist_ok=True)`, which fails when
  the parent doesn't exist yet; now `parents=True`.
- **Command:** `fritzing-mcp` (and `python -m fritzing_mcp`) call the new `main()`.
- **Tested:** wheel installed into a clean venv and driven over stdio from outside the repo with a fresh `HOME`:
  16 tools with `FRITZING_MCP_KICAD=1`, `part_number`, `search_parts` (index built in the data folder),
  `make_header` (part written to the data folder), `render` with real Fritzing. `twine check` passes. Repo
  suite still 23/23 with `--render`.
- **Docker image** now defaults to stdio (`docker run -i --rm -v fz:/data ghcr.io/kk4hfj/fritzing-mcp`) and
  carries the `io.modelcontextprotocol.server.name` label the registry checks; `docker-compose.yml` and
  agent-stack's compose set `FRITZING_MCP_TRANSPORT=http`.
- **`server.json`** lists both the PyPI package and the GHCR image. The registry limits `description` to 100
  characters.
- **`publish.yml`** runs by hand only: checks pyproject, server.json and the `v` tag agree, builds and
  installs the wheel, publishes to PyPI by trusted publishing (environment `pypi`, no token stored), then
  publishes `server.json` with `mcp-publisher login github-oidc`.
- **Published 2026-12-04** (Steve: "publish 0.1.1"): main fast-forwarded, tag `v0.1.1` (n8n), image build and
  in-image tests passed, then `publish.yml`: PyPI `fritzing-mcp 0.1.1` (wheel + sdist) and MCP Registry
  `io.github.KK4HFJ/fritzing-mcp` 0.1.1 (PyPI + GHCR packages). `pip install fritzing-mcp` checked from real PyPI.
  Two snags: (1) the first `publish.yml` failed its own check: `git fetch --tags` errors when the run starts on
  the tag, because the tag is already checked out. Fixed: run from main; the check only confirms the tag exists, and
  the PyPI and registry jobs check out the tag. (2) PyPI refused the token until the pending trusted publisher was
  added on pypi.org (done in Steve's browser at his request). The n8n tag flow now records the tagger as the
  KK4HFJ no-reply address; v0.1.0 and v0.1.1 keep the old one (Steve: fine).

## Open items

- Layout check: flag a wire bend or end resting on an unused hole of another net, or under a standing part's drawing.

Done: MCP v1 + live use; rotation, DIP, contrib parts; schematic placement + drawn wires; labelled headers and
modules; off-board parts and wires; tidiness rules + approved power-cycler images; ESP32 as "any ESP32" via the
J_CTRL module (no DevKitC part needed); repeated pin names.

- [x] Off-board modules (real pass-through board, any-ESP32 controller) folded into `power_cycler_channel`,
      schematic placed by hand. Steve to look at the new PNGs before they replace the README images.
- [x] Layout check ignores rail cover / off-board for parts that stand up (TO-92, TO-220, LEDs).
- [ ] Live MCP: `/mcp` reconnect to pick up repeated pin names, the standing-part rule, `part_number` and `make_dip` (done 2026-12-03); again for the one-part render fix and the signal-flow layout.
- [ ] Better-looking PTC fuse part (SparkFun's breadboard image is a green footprint).
- [x] Tests: `run_tests.py` (14 pass/fail checks).
- [x] Part number -> Fritzing part with the same package and leg order (`part_number`, 11 parts).
- [ ] Grow the part-number table as parts come up; generated TO-92 MOSFET parts for 2N7000 (S-G-D) and
      BS170 (D-G-S).
- [x] Generic DIP ICs: `make_dip`.
- [ ] **Create parts for Fritzing and KiCad**: moving to a **separate project** (Steve, 2026-12-04); not part
      of this repo. Original note (2026-12-03, "add to our list of things to build"): make
      our own parts (symbol/footprint/3D for KiCad; fzp + breadboard/schematic/PCB SVGs for Fritzing) for
      things the libraries lack or get wrong, e.g. the usb-passthrough board as a Fritzing module, a real PTC,
      TO-92 MOSFETs in the right leg order, Steve's W5500 Lite module (he built the KiCad one by hand).
- [x] Signal-flow automatic schematic layout (Steve approved the flow_trial result, 2026-12-03).
- [ ] Router: let a wire tee into an already-drawn wire of the same net (fewer detours).
- [x] PyPI + MCP Registry: v0.1.1 published 2026-12-04.
- [ ] Public write-up + GitHub README images from `power_cycler_channel` (Fritzing exports only, "created with
      Fritzing" credit; never bbviz renders).
- [x] KiCad import (`import_kicad`) and the KiCad check.
- [ ] KiCad import: TO-92 transistors by part number; more footprints (TO-220 regulators, crystals, buttons).
- [ ] Optional: `-port` server test on 127.0.0.1 (binds all interfaces; never allow public networks).
- [ ] Licensing: bbviz renders internal-only; Fritzing's own exports need "created with Fritzing" credit.
