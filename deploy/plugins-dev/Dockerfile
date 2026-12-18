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

FROM ubuntu:26.10@sha256:262df65c0ec6bf8d9dcc87454f4330a05fae4b97825f45854af3b136666584c2 AS toolbox
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
      bash coreutils findutils grep sed gawk diffutils ripgrep git curl ca-certificates file unzip zip procps \
      tar gzip xz-utils bzip2 patch jq less libgl1 libx11-6 libcairo2 \
    && rm -rf /var/lib/apt/lists/*
RUN --mount=type=bind,from=published,source=/,target=/published \
    set -eu; out=/toolbox; mkdir -p "$out/usr/bin"; \
    norm() { g=$(realpath -ms "$1"); case "$g" in /bin/*|/sbin/*|/lib/*|/lib64/*) echo "/usr$g" ;; *) echo "$g" ;; esac; }; \
    put() { g=$(norm "$1"); if [ -e "/published$g" ] || [ -L "/published$g" ]; then return 0; fi; if [ -e "$g" ] || [ -L "$g" ]; then [ -e "$out$g" ] || [ -L "$out$g" ] || cp -a --parents "$g" "$out"; fi; }; \
    chain() { f=$(norm "$1"); n=0; while [ "$n" -lt 16 ]; do put "$f"; [ -L "$f" ] || break; l=$(readlink "$f"); case "$l" in /*) f=$(norm "$l") ;; *) f="$(dirname "$f")/$l" ;; esac; n=$((n+1)); done; }; \
    pkgs="libgl1 libglvnd0 libglx0 libx11-6 libx11-data libcairo2 libmagic-mgc git-man"; \
    for cmd in bash sh ls cat cp mv rm mkdir rmdir ln chmod chown touch head tail wc sort uniq cut tr tee date env sleep du df stat basename dirname \
               realpath readlink mktemp nproc id whoami uname timeout nohup comm paste split od yes expr seq md5sum sha256sum base64 printf test true false \
               find xargs grep egrep fgrep sed awk gawk diff cmp rg git curl file unzip zip tar gzip gunzip xz bzip2 patch jq less ps kill pgrep pkill which; do \
      p=$(command -v "$cmd" 2>/dev/null) || { echo "toolbox: no $cmd"; continue; }; \
      case "$p" in /*) ;; *) continue ;; esac; \
      chain "$p"; \
      t=$(readlink -f "$p"); pkg=$(dpkg -S "$t" 2>/dev/null | head -n1 | cut -d: -f1 | cut -d, -f1 || true); \
      [ -z "$pkg" ] || pkgs="$pkgs $pkg"; \
    done; \
    for pkg in $(printf '%s\n' $pkgs | sort -u); do \
      dpkg-query -L "$pkg" >/dev/null 2>&1 || continue; \
      dpkg-query -L "$pkg" | while IFS= read -r f; do \
        case "$f" in /usr/share/man/*|/usr/share/info/*|/usr/share/locale/*|/usr/share/lintian/*|/usr/share/doc/*) continue ;; esac; \
        if [ -f "$f" ] || [ -L "$f" ]; then chain "$f"; fi; \
      done; \
      if [ -f "/usr/share/doc/$pkg/copyright" ]; then put "/usr/share/doc/$pkg/copyright"; fi; \
    done; \
    find "$out" -type f \( -perm -u+x -o -name '*.so*' \) -print0 | xargs -0 -r -n 50 ldd 2>/dev/null | awk '/=> \// {print $3}' | sort -u | while read -r lib; do \
      chain "$lib"; put "$(readlink -f "$lib")"; \
    done; \
    find "$out" -type f -size +64k -print0 | xargs -0 -r sha256sum | sort | awk '{ if ($1 == h) print keep, $2; else { h = $1; keep = $2 } }' | while read -r keep dup; do \
      ln -f "$keep" "$dup"; \
    done; \
    [ -e "$out/usr/bin/sh" ] || ln -s bash "$out/usr/bin/sh"; \
    rm -rf "$out/bin"; ln -s usr/bin "$out/bin"; \
    test -x "$out/usr/bin/bash"; test -e "$out/usr/lib/$(uname -m)-linux-gnu/libGL.so.1"; { test -e "$out/usr/lib/$(uname -m)-linux-gnu/libcairo.so.2" || test -e "/published/usr/lib/$(uname -m)-linux-gnu/libcairo.so.2"; }; ! test -e "$out/usr/lib/$(uname -m)-linux-gnu/libc.so.6"; \
    chroot_ok=1; for t in ls cat grep sed awk find git curl; do [ -e "$out/usr/bin/$t" ] || { echo "toolbox: missing $t"; chroot_ok=0; }; done; [ "$chroot_ok" = 1 ]
RUN mkdir -p /toolbox/usr/lib/locale && cp -a /usr/lib/locale/C.utf8 /toolbox/usr/lib/locale/ && test -e /toolbox/usr/lib/locale/C.utf8/LC_CTYPE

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
COPY --from=toolbox /toolbox/ /
RUN ["/opt/python/bin/python3", "-I", "-B", "-c", "import sys, ssl, sqlite3, ctypes, asyncio, json, zipfile, urllib.request, _crypt, numpy, pip, orca, pancake_pluginhost; assert '/app/pluginhost' in sys.path, sys.path; assert ssl.create_default_context().cert_store_stats()['x509_ca'] > 0"]
RUN ["/usr/bin/bash", "-c", "set -e; for t in sh ls grep sed awk find rg git curl file unzip jq ps; do command -v $t >/dev/null || { echo missing $t; exit 1; }; done; git --version; curl --version | head -1"]
USER 65532:65532
ENV ORCA_WEB_PYTHON=/opt/python/bin/python3 ORCA_WEB_PLUGINS=1 ORCA_BUILD_IMAGE=pancakeslicer-plugins-dev:local
