# fritzing-mcp

An MCP server that lets Claude (or any MCP client) build **Fritzing** breadboard sketches step by step. Claude
picks parts and puts each pin in a breadboard hole, and **Fritzing draws the result**: the breadboard, a
routed schematic and the PCB view. Claude never draws anything itself. It writes a normal `.fzz` file that
opens in Fritzing as if you had built it by hand.

Status: **working proof of concept** (December 2026). Tested on Windows 11 with Fritzing 1.0.8, used live from
Claude Code, and on Linux (Ubuntu 24.04) with Fritzing 1.0.8 built from source by
[`tools/build-fritzing-linux.sh`](tools/build-fritzing-linux.sh). Not yet tested on macOS.

![Schematic drawn by Fritzing from a sketch Claude built through this MCP](fritzing-mcp/docs/images/power-cycler-channel_schematic.png)

*Created with Fritzing.* One channel of a USB power cycler (fail-safe-ON high-side P-FET switch), built
entirely through the MCP tools. More pictures, and every tool call used: [`fritzing-mcp/docs/images/`](fritzing-mcp/docs/images/).

## What it does

- **Parts:** searches Fritzing's ~2,100 core, contrib and user parts. `part_number` maps real parts (2N3904,
  IRL520, L7805, LM317...) to a Fritzing part with the same package **and the same leg order**. It refuses
  lookalikes whose legs are in a different order.
- **Building:** places a part by putting one of its pins in a hole (with rotation), adds jumper wires (bent if
  needed), and handles parts that sit off the board (modules, controller headers).
- **Making parts:** generates DIP ICs (`make_dip`), labelled pin headers and breakout modules (`make_header`)
  and a radial PTC (`make_ptc`). They are packed inside the `.fzz`, so the sketch opens anywhere.
- **Checking:** after every edit it reports the **nets** (which pins are connected) plus a breadboard layout
  check. The check warns when something can't be built (a part body over a hole something needs). It also
  notes things that read badly: wires over parts or leads, crossings, wires that look connected but aren't.
- **Schematic:** lays parts out as signal flow (input left, output right, pull-ups above, pull-downs below),
  routes real schematic wires with tees, adds labels, and checks that no two nets look shorted. You can
  also place symbols by hand (`place_schematic`).
- **Rendering:** writes the `.fzz`, runs Fritzing's own headless export (`Fritzing.exe -svg`), and returns PNGs
  so Claude can look at the result.

Full tool list, placement rules and limits: [`fritzing-mcp/README.md`](fritzing-mcp/README.md).
How it works and everything we learned about the `.fzz` format (written to be explained):
[`fritzing-mcp/NOTEBOOK.md`](fritzing-mcp/NOTEBOOK.md).

## Layout

| Path | What |
|---|---|
| `fritzing-mcp/server.py` | The MCP server (stdio) |
| `fritzing-mcp/part_numbers.yaml` | Real part number → Fritzing part, with leg order |
| `fritzing-mcp/run_tests.py` | Pass/fail tests (no pytest needed) |
| `fritzing-mcp/sketches/` | Example and test sketches (`.yaml` source + `.fzz`) |
| `tools/fzgen/` | YAML → `.fzz` writer the server uses, plus the DIP/header/PTC part generators |
| `tools/svg2png.py`, `tools/screenshot.py` | SVG → PNG (resvg); capture a single window (Windows) to check the Fritzing GUI |

The server finds fzgen as `../tools/fzgen`, so keep the two folders side by side.

## Requirements

- **Fritzing 1.0.8**, installed by you (fritzing.org). This project does not include or redistribute Fritzing.
- Python 3.12 with: `mcp` (2.x), `lxml`, `svgelements`, `pyyaml`, `resvg-py`

```
python -m pip install "mcp>=2" lxml svgelements pyyaml resvg-py
```

Defaults assume Windows (`C:\Program Files\Fritzing\Fritzing.exe`). Override with environment variables:
`FRITZING_EXE`, `FRITZING_PARTS` (the `fritzing-parts` folder), `FRITZING_SKETCHES` (where sketches are kept).

## Use with Claude Code

From the folder you want to use it in:

```
claude mcp add fritzing -s project -- python /path/to/fritzing-mcp/fritzing-mcp/server.py
```

That writes a project-scoped `.mcp.json`. Claude Code asks you to approve the server on the next start, and
the tools appear as `mcp__fritzing__*`. Then ask Claude for a circuit, e.g. *"build an LED with a 330 Ω
resistor on a half breadboard and render it"*.

## Tests

```
cd fritzing-mcp
python run_tests.py            # 16 checks
python run_tests.py --render   # 18: also has Fritzing export sketches and reads the written file back
python test_client.py          # drives the server over stdio, like an MCP client
```

## Limits

- The schematic router is a simple scored router: good on small circuits, untested on large ones.
- PCB view: parts are placed in a row, no traces yet.
- Breadboard check gap: a wire bend or end resting on an unused hole of another net, or under a standing part,
  isn't flagged yet.
- Only Fritzing's `Half_breadboard_v2` has been exercised much.

## Licence and credits

- Code: **GPL-3.0** (see `LICENSE`), the same licence as Fritzing.
- Images in this repo were drawn by Fritzing (exports or screenshots of the Fritzing window): **Created with
  Fritzing**. Fritzing's part artwork is CC BY-SA 3.0. The Fritzing FAQ asks that its part graphics not be
  used in other software, which is why this project only ever lets Fritzing itself draw them.
- Not affiliated with or endorsed by Fritzing / Friends-of-Fritzing.

By Steve Spence, KK4HFJ, built with Claude.
