#!/bin/bash
set -e

PROFILE_DIR=${CHROME_PROFILE_DIR:-/browser/profile}
CDP_PORT=${CDP_PORT:-9222}
CHROME_CDP_PORT=${CHROME_CDP_PORT:-9223}
VNC_PORT=${VNC_PORT:-5900}
NOVNC_PORT=${NOVNC_PORT:-7900}
RESOLUTION=${RESOLUTION:-1440x900x24}
CHROME_HEADLESS=${CHROME_HEADLESS:-false}
CHROME_HEADLESS_FALLBACK=${CHROME_HEADLESS_FALLBACK:-true}

if [ -z "${CHROME_BIN:-}" ]; then
    for candidate in /usr/local/bin/cdp-chromium /usr/bin/chromium /usr/bin/chromium-browser /usr/bin/google-chrome /opt/google/chrome/chrome chromium; do
        if command -v "$candidate" >/dev/null 2>&1 || [ -x "$candidate" ]; then
            CHROME_BIN="$candidate"
            break
        fi
    done
fi
CHROME_BIN=${CHROME_BIN:-chromium}

mkdir -p "$PROFILE_DIR"
rm -f /tmp/.X99-lock /tmp/.X11-unix/X99
rm -f "$PROFILE_DIR"/Singleton*

cleanup() {
    echo "Shutting down browser services..."
    kill $(jobs -p) 2>/dev/null || true
    wait || true
    exit 0
}
trap cleanup SIGTERM SIGINT
trap 'kill $(jobs -p) 2>/dev/null || true' EXIT

Xvfb :99 -screen 0 "$RESOLUTION" +extension RANDR &
sleep 1

CHROME_PID=""
CHROME_MODE="headed"

start_chromium() {
    CHROME_MODE="$1"
    shift
    echo "Starting Chromium: mode=$CHROME_MODE bin=$CHROME_BIN profile=$PROFILE_DIR cdp=$CHROME_CDP_PORT"
    DISPLAY=:99 "$CHROME_BIN" \
        --no-sandbox \
        --disable-setuid-sandbox \
        --disable-seccomp-filter-sandbox \
        --no-zygote \
        --disable-gpu \
        --disable-software-rasterizer \
        --disable-dev-shm-usage \
        --disable-crash-reporter \
        --disable-crashpad \
        --disable-breakpad \
        --disable-background-networking \
        --disable-component-update \
        --disable-default-apps \
        --disable-extensions \
        --disable-sync \
        --metrics-recording-only \
        --ozone-platform=x11 \
        --remote-debugging-address=0.0.0.0 \
        --remote-debugging-port="$CHROME_CDP_PORT" \
        --remote-allow-origins=* \
        --user-data-dir="$PROFILE_DIR" \
        --window-size=1440,900 \
        --start-maximized \
        --no-first-run \
        --no-default-browser-check \
        --password-store=basic \
        --lang=zh-CN \
        "$@" \
        about:blank &
    CHROME_PID=$!
}

wait_for_cdp() {
    for _ in $(seq 1 30); do
        if curl -fsS "http://localhost:$CHROME_CDP_PORT/json/version" >/dev/null 2>&1; then
            return 0
        fi
        if ! kill -0 "$CHROME_PID" 2>/dev/null; then
            return 1
        fi
        sleep 1
    done
    return 1
}

stop_chromium() {
    if [ -n "${CHROME_PID:-}" ]; then
        kill "$CHROME_PID" 2>/dev/null || true
        wait "$CHROME_PID" 2>/dev/null || true
    fi
}

fatal_cdp() {
    echo "FATAL: Chromium CDP did not become ready within 30s" >&2
    exit 1
}

if [ "$CHROME_HEADLESS" = "true" ]; then
    start_chromium "headless" --headless=new
else
    start_chromium "headed"
fi

if ! wait_for_cdp; then
    if [ "$CHROME_HEADLESS" != "true" ] && [ "$CHROME_HEADLESS_FALLBACK" = "true" ]; then
        echo "WARN: Chromium headed mode did not become ready; retrying headless CDP mode" >&2
        stop_chromium
        start_chromium "headless-fallback" --headless=new
        if ! wait_for_cdp; then
            echo "WARN: Chromium headless CDP mode did not become ready; retrying single-process mode" >&2
            stop_chromium
            start_chromium "headless-single-process" --headless=new --single-process --disable-features=VizDisplayCompositor
            if ! wait_for_cdp; then
                fatal_cdp
            fi
        fi
    else
        echo "WARN: Chromium initial mode did not become ready; retrying single-process mode" >&2
        stop_chromium
        start_chromium "headless-single-process" --headless=new --single-process --disable-features=VizDisplayCompositor
        if ! wait_for_cdp; then
            fatal_cdp
        fi
    fi
fi

CDP_PORT="$CDP_PORT" CHROME_CDP_PORT="$CHROME_CDP_PORT" python - <<'PY' &
import asyncio
import os


def rewrite_host_header(header_block: bytes) -> bytes:
    host = f"Host: localhost:{os.environ['CHROME_CDP_PORT']}".encode()
    lines = header_block.split(b"\r\n")
    rewritten = []
    replaced = False
    for line in lines:
        if line.lower().startswith(b"host:"):
            rewritten.append(host)
            replaced = True
        else:
            rewritten.append(line)
    if not replaced and len(rewritten) > 1:
        rewritten.insert(1, host)
    return b"\r\n".join(rewritten)


async def pipe(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        while True:
            data = await reader.read(65536)
            if not data:
                break
            writer.write(data)
            await writer.drain()
    finally:
        writer.close()


async def handle_client(
    client_reader: asyncio.StreamReader,
    client_writer: asyncio.StreamWriter,
) -> None:
    upstream_reader, upstream_writer = await asyncio.open_connection(
        "127.0.0.1",
        int(os.environ["CHROME_CDP_PORT"]),
    )
    header_block = await client_reader.readuntil(b"\r\n\r\n")
    upstream_writer.write(rewrite_host_header(header_block))
    await upstream_writer.drain()
    await asyncio.gather(
        pipe(client_reader, upstream_writer),
        pipe(upstream_reader, client_writer),
    )


async def main() -> None:
    server = await asyncio.start_server(
        handle_client,
        "0.0.0.0",
        int(os.environ["CDP_PORT"]),
    )
    async with server:
        await server.serve_forever()


asyncio.run(main())
PY

x11vnc -display :99 -forever -nopw -quiet -rfbport "$VNC_PORT" -localhost &
websockify --web /usr/share/novnc "$NOVNC_PORT" "localhost:$VNC_PORT" &

echo "Browser ready: CDP=$CDP_PORT ChromiumCDP=$CHROME_CDP_PORT VNC=$VNC_PORT noVNC=$NOVNC_PORT"

wait -n
exit $?
