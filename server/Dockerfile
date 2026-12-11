# PancakeSlicer self-hosted image: web UI + Go service + headless engine in one container.
# Build context is desktop/build after `desktop/scripts/stage-ci.py --os linux` (engine-linux-<arch>/, named by
# --build-arg ENGINE, and web/, with the matching source archive at engine-linux-<arch>/source.tar.gz). Runs as UID/GID 65532; state lives in /data.
FROM ubuntu:26.10@sha256:262df65c0ec6bf8d9dcc87454f4330a05fae4b97825f45854af3b136666584c2 AS runtime-libraries
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends ca-certificates ffmpeg nodejs util-linux libstdc++6 libgcc-s1 zlib1g libva2 libva-drm2 libexpat1 libx11-6 libjpeg-turbo8 libfontconfig1 liblzma5 && rm -rf /var/lib/apt/lists/*
ARG ENGINE
COPY ${ENGINE}/nonplanar_slice_tool /tmp/tool
RUN set -eu; stdbuf_library=$(dpkg-query -L gnu-coreutils | sed -n "/\/libstdbuf\.so$/p"); test -n "$stdbuf_library"; mkdir -p /runtime/usr/bin; cp -L /usr/bin/gnustdbuf /runtime/usr/bin/stdbuf; cp -L /usr/bin/ffmpeg /runtime/usr/bin/ffmpeg; cp -L /usr/bin/node /usr/bin/prlimit /runtime/usr/bin/; cp -L --parents /usr/share/doc/ffmpeg/copyright /usr/share/doc/nodejs/copyright /usr/share/doc/util-linux/copyright /runtime; cp -L --parents "$stdbuf_library" /usr/share/doc/gnu-coreutils/copyright /runtime; ldd /tmp/tool /usr/bin/ffmpeg /usr/bin/node /usr/bin/prlimit /usr/bin/gnustdbuf "$stdbuf_library" > /tmp/dependencies; ! grep 'not found' /tmp/dependencies;  awk '/=> \// {print $3} /^[[:space:]]*\/.*ld-linux/ {print $1}' /tmp/dependencies | sort -u | while read library; do cp -L --parents "$library" /runtime; package=$(dpkg-query -S "$(readlink -f "$library")" | sed -n '1s/:.*//p'); cp -L --parents "/usr/share/doc/$package/copyright" /runtime; done
# Ubuntu Node loads these builtins from disk.
RUN mkdir -p /runtime/usr/share/nodejs \
    && cp -a /usr/share/nodejs/acorn /usr/share/nodejs/acorn-walk \
      /usr/share/nodejs/balanced-match /usr/share/nodejs/brace-expansion /usr/share/nodejs/llhttp \
      /usr/share/nodejs/minimatch /usr/share/nodejs/undici /usr/share/nodejs/undici-types /runtime/usr/share/nodejs/ \
    && cp -L --parents /usr/share/doc/node-acorn/copyright /usr/share/doc/node-balanced-match/copyright \
      /usr/share/doc/node-brace-expansion/copyright /usr/share/doc/node-llhttp/copyright \
      /usr/share/doc/node-minimatch/copyright /usr/share/doc/node-undici/copyright /runtime
RUN node -e 'const [major, minor] = process.versions.node.split(".").map(Number); if (major < 20 || major === 20 && minor < 10) process.exit(1)'
RUN mkdir -p /runtime/tmp /runtime/data /runtime/etc/ssl/certs && chmod 1777 /runtime/tmp && chown 65532:65532 /runtime/data && cp /etc/ssl/certs/ca-certificates.crt /runtime/etc/ssl/certs/ && cp -r /etc/fonts /runtime/etc/ && printf 'nonroot:x:65532:65532:nonroot:/data:/sbin/nologin\n' > /runtime/etc/passwd && printf 'nonroot:x:65532:\n' > /runtime/etc/group && printf 'hosts: files dns\n' > /runtime/etc/nsswitch.conf && ln -s /app/engine/orca-webapp-server /runtime/usr/bin/pancakeslicer
FROM ubuntu:26.10@sha256:262df65c0ec6bf8d9dcc87454f4330a05fae4b97825f45854af3b136666584c2 AS python
ARG TARGETARCH
ARG PYTHON_VERSION=3.12.16
ARG PYTHON_RELEASE=20261124
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends ca-certificates curl && rm -rf /var/lib/apt/lists/*
RUN set -eu; \
    case "$TARGETARCH" in \
      arm64) triple=aarch64-unknown-linux-gnu; multiarch=aarch64-linux-gnu; sum=518e24b37e356775d82d5609cd9d48e27e211381a39ae416381ba696bf76c25c ;; \
      amd64) triple=x86_64-unknown-linux-gnu; multiarch=x86_64-linux-gnu; sum=7e1adaea26c959d13aa1120be1ae62a1ea1bb52adcb382679fffe9217e22adff ;; \
      *) echo "No Python build for TARGETARCH=$TARGETARCH" >&2; exit 1 ;; \
    esac; \
    curl -fsSL --retry 5 -o /tmp/python.tar.gz \
      "https://github.com/astral-sh/python-build-standalone/releases/download/$PYTHON_RELEASE/cpython-$PYTHON_VERSION%2B$PYTHON_RELEASE-$triple-install_only_stripped.tar.gz"; \
    echo "$sum  /tmp/python.tar.gz" | sha256sum -c -; \
    mkdir -p /runtime/opt /runtime/etc/ssl; tar -xzf /tmp/python.tar.gz -C /runtime/opt; rm /tmp/python.tar.gz; \
    cd /runtime/opt/python; \
    rm -rf lib/libpython3.12.so.1.0 lib/libpython3.so lib/libtcl* lib/libtk* lib/tcl* lib/tk* lib/itcl* lib/thread* \
      lib/python3.12/lib-dynload/_tkinter*.so lib/python3.12/tkinter lib/python3.12/turtledemo \
      lib/python3.12/idlelib lib/python3.12/test bin/idle3 bin/idle3.12; \
    printf '/app/pluginhost\n' > lib/python3.12/site-packages/pancake.pth; \
    ./bin/python3 -m pip install --no-cache-dir --disable-pip-version-check --no-compile numpy==2.5.5; \
    for library in libpthread.so.0 libdl.so.2 librt.so.1 libutil.so.1 libcrypt.so.1; do \
      cp -L --parents "/usr/lib/$multiarch/$library" /runtime; \
      package=$(dpkg-query -S "$(readlink -f "/usr/lib/$multiarch/$library")" | sed -n '1s/:.*//p'); \
      cp -L --parents "/usr/share/doc/$package/copyright" /runtime; \
    done; \
    ln -s certs/ca-certificates.crt /runtime/etc/ssl/cert.pem
COPY --from=pluginhost orca/ /app/pluginhost/orca/
COPY --from=pluginhost pancake_pluginhost/ /app/pluginhost/pancake_pluginhost/
RUN set -eu; rm -f /app/pluginhost/pancake_pluginhost/spike_server.py /app/pluginhost/pancake_pluginhost/static/shell.html; \
    find /app/pluginhost \( -name __pycache__ -o -name '*.pyc' \) -prune -exec rm -rf {} +; \
    /runtime/opt/python/bin/python3 -I -B -c "import sys, orca, pancake_pluginhost; assert '/app/pluginhost' in sys.path, sys.path"
FROM scratch
ARG VERSION=dev
ARG REVISION=unknown
ARG SOURCE_SHA256=
LABEL org.opencontainers.image.title="PancakeSlicer" org.opencontainers.image.description="PancakeSlicer web UI, service and non-planar slicing engine" org.opencontainers.image.licenses="AGPL-3.0-only" org.opencontainers.image.url="https://hub.docker.com/r/zimengxiong/pancakeslicer" org.opencontainers.image.version="${VERSION}" org.opencontainers.image.revision="${REVISION}"
ARG ENGINE
COPY --from=runtime-libraries /runtime/ /
COPY --from=python /runtime/ /
COPY ${ENGINE}/ /app/engine/
COPY web/ /app/web/
COPY --from=python /app/pluginhost/ /app/pluginhost/
RUN ["/opt/python/bin/python3", "-I", "-B", "-c", "import sys, ssl, sqlite3, ctypes, asyncio, json, zipfile, urllib.request, _crypt, numpy, pip, orca, pancake_pluginhost; assert '/app/pluginhost' in sys.path, sys.path; assert ssl.create_default_context().cert_store_stats()['x509_ca'] > 0"]
USER 65532:65532
WORKDIR /app
ENV PATH=/usr/bin:/bin HOME=/data TZ=UTC ORCA_WEB_PYTHON=/opt/python/bin/python3 ORCA_WEB_LISTEN=0.0.0.0:6868 ORCA_WEB_DATA_DIR=/data/library ORCA_WEB_JOB_ROOT=/data/jobs ORCA_WEB_STATIC=/app/web ORCA_WEB_TOOL=/app/engine/nonplanar_slice_tool ORCA_WEB_SUPPORT_FINS_NODE=/usr/bin/node ORCA_WEB_SUPPORT_FINS_CLI=/app/engine/support-fins/support-fins.mjs ORCA_WEB_RESOURCES=/app/engine/resources ORCA_WEB_SURFACE_MANIFEST=/app/engine/surface-manifest.json ORCA_WEB_ARTIFACT_QUALIFICATION=/app/engine/artifact-qualification.ready ORCA_WEB_SOURCE_ARCHIVE=/app/engine/source.tar.gz ORCA_WEB_SOURCE_URL= ORCA_BUILD_SOURCE_SHA256=${SOURCE_SHA256} ORCA_BUILD_IMAGE=zimengxiong/pancakeslicer:${VERSION}
EXPOSE 6868
VOLUME ["/data"]
ENTRYPOINT ["/app/engine/orca-webapp-server"]
