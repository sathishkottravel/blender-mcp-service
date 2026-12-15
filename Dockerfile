# Blender + Blender Lab MCP image, for local use (the chat agent connects with
# `docker exec`). Dockerfile.cloudrun builds FROM this image and adds the chat
# agent for Cloud Run; build this one first:
#   docker build -t blender-mcp-service .
#   docker build -f Dockerfile.cloudrun -t sceneforge-chat-agent .
FROM ubuntu:24.04

ENV DEBIAN_FRONTEND=noninteractive
ENV LIBGL_ALWAYS_SOFTWARE=1
ENV GALLIUM_DRIVER=llvmpipe
ENV PYTHONUNBUFFERED=1

RUN apt-get update && apt-get install -y --no-install-recommends \
    xvfb \
    xauth \
    xz-utils \
    libgl1 \
    libegl1 \
    libgl1-mesa-dri \
    libglu1-mesa \
    libxi6 \
    libxxf86vm1 \
    libxfixes3 \
    libxrender1 \
    libxkbcommon0 \
    libxkbcommon-x11-0 \
    libsm6 \
    libice6 \
    libx11-xcb1 \
    libwayland-client0 \
    libwayland-cursor0 \
    libwayland-egl1 \
    libdecor-0-0 \
    mesa-utils \
    python3 \
    python3-requests \
    tini \
    curl \
    ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# Official Blender build from blender.org (Ubuntu's package lacks USD support)
ARG BLENDER_VERSION=5.3.1
RUN BLENDER_SERIES="${BLENDER_VERSION%.*}" \
    && curl -fL "https://download.blender.org/release/Blender${BLENDER_SERIES}/blender-${BLENDER_VERSION}-linux-x64.tar.xz" \
    | tar -xJ -C /opt \
    && ln -s "/opt/blender-${BLENDER_VERSION}-linux-x64/blender" /usr/local/bin/blender

WORKDIR /app

# --- Community "MCP for Blender" add-on (ahujasid), replaced by Blender Lab's below ---
# RUN curl -fL \
#     https://raw.githubusercontent.com/ahujasid/mcp-for-blender/main/addon.py \
#     -o /app/blender_mcp.py

COPY startup.py test_mcp.py test_lab_mcp.py /app/

RUN mkdir -p /output


RUN apt-get update && apt-get install -y python3-venv git

# --- Community "MCP for Blender" MCP server, replaced by Blender Lab's below ---
# RUN python3 -m venv /opt/mcp
#
# RUN /opt/mcp/bin/pip install mcp-for-blender

# --- Official Blender Lab MCP (https://projects.blender.org/lab/blender_mcp) ---
# Pinned release tag; change with --build-arg BLENDER_MCP_REF=<tag|commit|branch>
# (e.g. --build-arg BLENDER_MCP_REF=v1.0.2)
ARG BLENDER_MCP_REF=v1.0.3
RUN git clone https://projects.blender.org/lab/blender_mcp.git /opt/blender_mcp \
    && git -C /opt/blender_mcp checkout --detach "${BLENDER_MCP_REF}"

# Blender add-on (extension id "mcp"): build the zip, then install and enable it
# in the user_default repository (saved in the user preferences).
RUN mkdir -p /tmp/blender_ext \
    && blender --command extension build \
        --source-dir /opt/blender_mcp/addon/blender_mcp_addon \
        --output-dir /tmp/blender_ext \
    && blender --command extension install-file \
        -r user_default --enable /tmp/blender_ext/*.zip \
    && rm -rf /tmp/blender_ext

# MCP stdio server ("blender-mcp", entry point blmcp:main) in its own venv,
# so it can't clash with the community package of the same command name.
RUN python3 -m venv /opt/blender-lab-mcp \
    && /opt/blender-lab-mcp/bin/pip install --no-cache-dir /opt/blender_mcp/mcp

ENTRYPOINT ["/usr/bin/tini", "--"]

# --- Old CMD: --factory-startup ignores the installed and enabled extension ---
# CMD ["xvfb-run", "-a", "-s", "-screen 0 1280x720x24", "blender", "--factory-startup", "--python", "/app/startup.py"]

# --online-mode: the Blender Lab bridge refuses to start without online access.
CMD ["xvfb-run", "-a", "-s", "-screen 0 1280x720x24", "blender", "--online-mode", "--python", "/app/startup.py"]