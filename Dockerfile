# Fritzing MCP server with a headless Fritzing 1.0.8 built from source.
# Default: stdio, so an MCP client can run it directly:  docker run -i --rm -v fz:/data ghcr.io/kk4hfj/fritzing-mcp
# Server install (e.g. next to n8n): FRITZING_MCP_TRANSPORT=http plus FRITZING_MCP_TOKEN; publish port 8765 on
# 127.0.0.1 or a private Docker network only (see docker-compose.yml). Images it renders: credit "Created with Fritzing".
#
#   docker build -t fritzing-mcp .          (about 30 minutes: Fritzing is compiled in the first stage)

# ---- stage 1: build Fritzing (tools/build-fritzing-linux.sh, unchanged) and collect what it needs at run time
FROM ubuntu:24.04 AS build
RUN apt-get update && apt-get install -y --no-install-recommends \
        git curl bzip2 ca-certificates python3-pip \
    && rm -rf /var/lib/apt/lists/*
COPY tools/build-fritzing-linux.sh /tmp/build-fritzing-linux.sh
RUN ROOT=/opt/fz PIP_BREAK_SYSTEM_PACKAGES=1 bash /tmp/build-fritzing-linux.sh
# run-time libraries only (no compilers), same Qt as the build
RUN MAMBA_ROOT_PREFIX=/opt/fz/mamba/root /opt/fz/mamba/bin/micromamba create -y -p /opt/rt -c conda-forge \
        "qt6-main=6.10.2" "qt6-serialport=6.10.2" libgit2 quazip ngspice zlib libgl libegl fontconfig \
    && cp /opt/fz/Clipper1-6.4.2/lib/libpolyclipping.so /opt/rt/lib/ \
    && MAMBA_ROOT_PREFIX=/opt/fz/mamba/root /opt/fz/mamba/bin/micromamba clean -a -y
RUN mkdir -p /opt/fritzing \
    && cp /opt/fz/fzbuild/Fritzing /opt/fritzing/ \
    && cp -r /opt/fz/fritzing-parts /opt/fritzing/fritzing-parts \
    && for d in sketches translations help; do cp -r "/opt/fz/fritzing-app/$d" /opt/fritzing/; done

# ---- stage 2: run time
FROM ubuntu:24.04
# MCP Registry ownership label (must match "name" in server.json)
LABEL io.modelcontextprotocol.server.name="io.github.KK4HFJ/fritzing-mcp"
RUN apt-get update && apt-get install -y --no-install-recommends \
        python3 python3-venv fonts-dejavu-core ca-certificates \
    && rm -rf /var/lib/apt/lists/*
COPY --from=build /opt/rt /opt/rt
COPY --from=build /opt/fritzing /opt/fritzing
ENV LD_LIBRARY_PATH=/opt/rt/lib QT_PLUGIN_PATH=/opt/rt/lib/qt6/plugins QT_QPA_PLATFORM=offscreen LC_ALL=C.UTF-8
RUN printf '#!/bin/sh\n# Fritzing 1.0.8 built from source, run without a display.\nexec /opt/fritzing/Fritzing "$@"\n' \
        > /opt/fritzing/fritzing-headless \
    && chmod +x /opt/fritzing/fritzing-headless \
    && if ldd /opt/fritzing/Fritzing | grep 'not found'; then echo 'missing libraries' >&2; exit 1; fi

COPY requirements.txt /app/requirements.txt
RUN python3 -m venv /opt/venv && /opt/venv/bin/pip install --no-cache-dir -r /app/requirements.txt
COPY fritzing-mcp /app/fritzing-mcp
COPY tools /app/tools
# the server writes its parts index (fritzing-mcp/cache) and generated parts (tools/fzgen/generated) next to the code
RUN useradd -m -u 10001 fz && mkdir -p /data/sketches && chown -R fz /app /data
USER fz
ENV FRITZING_EXE=/opt/fritzing/fritzing-headless \
    FRITZING_PARTS=/opt/fritzing/fritzing-parts \
    FRITZING_SKETCHES=/data/sketches \
    FRITZING_MCP_TRANSPORT=stdio \
    FRITZING_MCP_HOST=0.0.0.0 \
    FRITZING_MCP_PORT=8765
VOLUME /data
EXPOSE 8765
CMD ["/opt/venv/bin/python", "/app/fritzing-mcp/server.py"]
