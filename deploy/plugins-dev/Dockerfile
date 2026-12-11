FROM zimengxiong/pancakeslicer:latest@sha256:67f224d2f02aff618c589660eea11e1030ed7547d6b4626728dd8ae0ef9ace23 AS published

FROM golang:1.27.2-trixie@sha256:47667934874913a449b96faa7ef4777fa285d9ec29126ee80ed61c45b7cccf0e AS go
ARG TARGETARCH
ARG REVISION=plugins-dev
ENV GOTOOLCHAIN=local
WORKDIR /src/server
COPY server/ ./
RUN --mount=type=cache,target=/root/.cache/go-build \
    CGO_ENABLED=0 GOARCH="$TARGETARCH" go build -trimpath -mod=vendor \
      -ldflags "-s -w -X main.buildRevision=$REVISION -X main.buildImage=pancakeslicer-plugins-dev" \
      -o /out/orca-webapp-server .

FROM node:26-trixie-slim@sha256:e6bedef217677b276c591795e169840edd9096dbf13f29df8ef8d1856b8820bc AS web
WORKDIR /src
COPY web/package.json web/package-lock.json web/
RUN npm ci --prefix web --no-audit --no-fund
COPY LICENSE ./
COPY server/*.json server/
COPY engine/resources/ engine/resources/
COPY web/ web/
RUN npm run build --prefix web
RUN --mount=type=bind,from=published,source=/app/engine/resources/profiles,target=/served/profiles \
    --mount=type=bind,from=published,source=/app/web/third-party-licences.txt,target=/served/third-party-licences.txt \
    set -eu; mkdir /out; cp -a web/dist /out/web; cd /out/web; \
    find . -type f \( -name '*.map' -o -name '*.pdb' -o -name '*.d.ts' -o -name bundle-report.json \) -delete; \
    cp /src/LICENSE licence.txt; \
    { cat third-party-licences.txt; printf '\n\n'; sed -n '/^Native engine, service, fonts and desktop notices$/,$p' /served/third-party-licences.txt; } > /tmp/notices; \
    mv /tmp/notices third-party-licences.txt; rm -f third-party-licences.txt.br third-party-licences.txt.gz; \
    find profiles -type f \( -iname '*.png' -o -iname '*.stl' \) | while read -r asset; do \
      if cmp -s "$asset" "/served/$asset"; then rm "$asset"; fi; \
    done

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
COPY pluginhost/orca/ /app/pluginhost/orca/
COPY pluginhost/pancake_pluginhost/ /app/pluginhost/pancake_pluginhost/
RUN set -eu; rm -f /app/pluginhost/pancake_pluginhost/spike_server.py /app/pluginhost/pancake_pluginhost/static/shell.html; \
    find /app/pluginhost \( -name __pycache__ -o -name '*.pyc' \) -prune -exec rm -rf {} +; \
    /runtime/opt/python/bin/python3 -I -B -c "import sys, orca, pancake_pluginhost; assert '/app/pluginhost' in sys.path, sys.path"

FROM published
USER 0:0
COPY --from=python /runtime/ /
RUN ["/opt/python/bin/python3", "-I", "-B", "-c", "import shutil; shutil.rmtree('/app/web')"]
COPY --from=go /out/orca-webapp-server /app/engine/orca-webapp-server
COPY server/schemas.json /app/engine/schemas.json
COPY server/support-fins/ /app/engine/support-fins/
COPY --from=web /out/web/ /app/web/
COPY --from=python /app/pluginhost/ /app/pluginhost/
RUN ["/opt/python/bin/python3", "-I", "-B", "-c", "import sys, ssl, sqlite3, ctypes, asyncio, json, zipfile, urllib.request, _crypt, numpy, pip, orca, pancake_pluginhost; assert '/app/pluginhost' in sys.path, sys.path; assert ssl.create_default_context().cert_store_stats()['x509_ca'] > 0"]
USER 65532:65532
ENV ORCA_WEB_PYTHON=/opt/python/bin/python3 ORCA_WEB_PLUGINS=1 ORCA_BUILD_IMAGE=pancakeslicer-plugins-dev:local
