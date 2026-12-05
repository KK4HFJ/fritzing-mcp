# Changelog

## 0.1.1 — 2026-12-04

- Server install: a token-guarded streamable HTTP mode, a Dockerfile and compose file, and a CI image build
  that runs the full test suite (with Fritzing rendering) inside the image.
- Published to PyPI (`fritzing-mcp`) and the MCP Registry (`io.github.KK4HFJ/fritzing-mcp`); the Docker image
  defaults to stdio.
- Linux build: the Clipper source is fetched from PyPI directly, checksum pinned.
- CI: secret scan (gitleaks) over the files and the full history.

## 0.1.0 — 2026-12-03

First release.

- Build Fritzing breadboard sketches step by step; Fritzing draws the breadboard, a routed schematic and the
  PCB view, and the result is a normal `.fzz` file.
- Part search over Fritzing's parts, with `part_number` mapping real parts to the same package and leg order.
- Net and breadboard layout checks after every edit; headless rendering through Fritzing's own export.
- `import_kicad` (optional add-on): start from a KiCad design and check the breadboard against KiCad's nets.
