"""SVG -> PNG with resvg (pip package resvg-py; no Cairo or other DLLs needed on Windows).

Usage: python svg2png.py <in.svg> [out.png] [--width PX | --zoom N]
Default: out.png next to the input, 1500 px wide, white background.
"""
import argparse
from pathlib import Path

import resvg_py

ap = argparse.ArgumentParser()
ap.add_argument('svg')
ap.add_argument('png', nargs='?')
size = ap.add_mutually_exclusive_group()
size.add_argument('--width', type=int)
size.add_argument('--zoom', type=float)
ap.add_argument('--background', default='#ffffff')
a = ap.parse_args()

src = Path(a.svg)
out = Path(a.png) if a.png else src.with_suffix('.png')
kw = {'zoom': a.zoom} if a.zoom else {'width': a.width or 1500}
# dpi must be set: with resvg-py's default dpi=0, SVGs sized in pt/in/mm (e.g. matplotlib/schemdraw output)
# fail with "SVG has an invalid size".
data = resvg_py.svg_to_bytes(svg_path=str(src), background=a.background, dpi=96.0, **kw)
out.write_bytes(bytes(data))
print(f'{out} ({len(data)} bytes)')
