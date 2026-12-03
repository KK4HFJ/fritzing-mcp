#!/usr/bin/env bash
# Build Fritzing 1.0.8 from source on Linux, headless, for the Fritzing MCP's render step (servers, CI, cloud
# workspaces). Tested 2026-12-03 on Ubuntu 24.04 x86_64 (2 cores, 7 GB RAM: about 20 minutes).
#
# Why conda-forge: Fritzing 1.0.8 needs Qt 6.5.3 to 6.10.x; Ubuntu 24.04 ships 6.4.2. conda-forge has Qt 6.10.2
# with headers, plus libgit2, quazip, Boost headers and ngspice. Clipper 6.4.2 comes from the pyclipper source
# package (it vendors clipper.cpp), svgpp 1.3.1 from GitHub.
#
# Fritzing's .pri scripts look for each library at a fixed path next to the source tree; this script puts links
# there instead of editing Fritzing. Result: $ROOT/fritzing-install/fritzing-headless, usable as FRITZING_EXE.
#
# usage: ROOT=/opt/fz ./build-fritzing-linux.sh
set -euo pipefail
ROOT=${ROOT:-$HOME/fritzing-build}
APP_COMMIT=5aa56a5          # fritzing-app commit of the 1.0.8 release (2026-07-28)
PARTS_COMMIT=27535f2        # fritzing-parts used by 1.0.8
QT=6.10.2
mkdir -p "$ROOT" && cd "$ROOT"

# 1. sources
[ -d fritzing-app ] || git clone https://github.com/fritzing/fritzing-app.git
git -C fritzing-app checkout -q "$APP_COMMIT"
[ -d fritzing-parts ] || git clone https://github.com/fritzing/fritzing-parts.git
git -C fritzing-parts checkout -q "$PARTS_COMMIT"
[ -d svgpp-1.3.1 ] || git clone -q --depth 1 --branch v1.3.1 https://github.com/svgpp/svgpp.git svgpp-1.3.1

# 2. toolchain + libraries from conda-forge (micromamba, no root needed)
if [ ! -x mamba/bin/micromamba ]; then
  mkdir -p mamba && curl -sL https://conda.anaconda.org/conda-forge/linux-64/micromamba-2.10.0-0.tar.bz2 \
    | tar xj -C mamba bin/micromamba
fi
export MAMBA_ROOT_PREFIX=$ROOT/mamba/root
E=$MAMBA_ROOT_PREFIX/envs/fz
[ -d "$E" ] || mamba/bin/micromamba create -y -n fz -c conda-forge "qt6-main=$QT" "qt6-serialport=$QT" \
  libgit2 quazip libboost-headers ngspice zlib libgl-devel libegl-devel cxx-compiler make pkg-config

# 3. Clipper 6.4.2 as a shared library (Fritzing links -lpolyclipping)
C=$ROOT/Clipper1-6.4.2
if [ ! -f "$C/lib/libpolyclipping.so" ]; then
  mkdir -p dl "$C/include/polyclipping" "$C/lib"
  # the pyclipper source archive straight from PyPI (pip download would try to compile Cython just to read
  # the package metadata, which fails on a machine without a system C compiler); checksum pinned
  python3 - <<'PY'
import hashlib, json, urllib.request
sd = [u for u in json.load(urllib.request.urlopen('https://pypi.org/pypi/pyclipper/1.3.0.post6/json'))['urls']
      if u['packagetype'] == 'sdist'][0]
data = urllib.request.urlopen(sd['url']).read()
if hashlib.sha256(data).hexdigest() != '42bff0102fa7a7f2abdd795a2594654d62b786d0c6cd67b72d469114fdeb608c':
    raise SystemExit('pyclipper source archive checksum mismatch')
open('dl/pyclipper-1.3.0.post6.tar.gz', 'wb').write(data)
PY
  (cd dl && tar xzf pyclipper-1.3.0.post6.tar.gz)
  cp dl/pyclipper-1.3.0.post6/src/clipper.hpp "$C/include/polyclipping/"
  "$E/bin/x86_64-conda-linux-gnu-g++" -O2 -fPIC -shared -I"$C/include/polyclipping" \
    dl/pyclipper-1.3.0.post6/src/clipper.cpp -o "$C/lib/libpolyclipping.so"
fi

# 4. put the libraries where Fritzing's detect scripts look (pri/*detect.pri)
QZ=$ROOT/quazip-$QT-1.4intuisphere; mkdir -p "$QZ/include"
ln -sfn "$(ls -d "$E"/include/QuaZip-Qt6-*)" "$QZ/include/QuaZip-Qt6-1.4"; ln -sfn "$E/lib" "$QZ/lib"
mkdir -p libgit2-1.7.1 ngspice-42
ln -sfn "$E/include" libgit2-1.7.1/include; ln -sfn "$E/lib" libgit2-1.7.1/lib; ln -sfn "$E/include" ngspice-42/include

# 5. build (conda's quazip uses QTextCodec, hence Qt Core5Compat)
export PATH=$E/bin:$PATH LC_ALL=C.UTF-8
mkdir -p fzbuild && cd fzbuild
qmake6 ../fritzing-app/phoenix.pro CONFIG+=release boost_root="$E/include" QT+=core5compat \
  QMAKE_CXX="$E/bin/x86_64-conda-linux-gnu-g++" QMAKE_CC="$E/bin/x86_64-conda-linux-gnu-gcc" \
  QMAKE_LINK="$E/bin/x86_64-conda-linux-gnu-g++"
make -f Makefile.Release -j"$(nproc)"
cd ..

# 6. install layout: parts next to the executable, like the Windows install; parts database; headless wrapper
I=$ROOT/fritzing-install; mkdir -p "$I"
ln -sfn "$ROOT/fzbuild/Fritzing" "$I/Fritzing"; ln -sfn "$ROOT/fritzing-parts" "$I/fritzing-parts"
for d in sketches translations help; do ln -sfn "$ROOT/fritzing-app/$d" "$I/$d"; done
cat > "$I/fritzing-headless" <<EOF
#!/bin/sh
# Fritzing 1.0.8 built from source (fritzing-app $APP_COMMIT, Qt $QT), run without a display.
export QT_QPA_PLATFORM=offscreen LC_ALL=C.UTF-8
exec "$I/Fritzing" "\$@"
EOF
chmod +x "$I/fritzing-headless"
QT_QPA_PLATFORM=offscreen "$I/Fritzing" -db "$I/fritzing-parts/parts.db" > /dev/null 2>&1
echo
echo "Done. For the Fritzing MCP:"
echo "  export FRITZING_EXE=$I/fritzing-headless FRITZING_PARTS=$I/fritzing-parts"
