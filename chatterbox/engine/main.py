"""Entry point. Starts the engine server and, unless --headless, a native desktop window around it.

Resource notes: a single uvicorn worker on loopback, no polling loops, logging at WARNING
by default. The engine is idle unless events arrive, so it stays out of the game's way.
"""

from __future__ import annotations

import argparse
import logging
import threading
import time

import uvicorn

from engine.app import create_app
from engine.paths import DEFAULT_CONFIG


def _wait_until_up(server: uvicorn.Server, timeout: float = 10.0) -> float:
    """Wait for uvicorn's own `started` flag. No HTTP client: the engine never imports one (see tests/test_isolation.py)."""
    t0 = time.time()
    while time.time() - t0 < timeout:
        if server.started:
            return time.time() - t0
        time.sleep(0.02)
    raise RuntimeError(f"engine did not start within {timeout}s")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="chatterbox")
    parser.add_argument("--config", default=str(DEFAULT_CONFIG))
    parser.add_argument("--headless", action="store_true", help="serve only; do not open a desktop window")
    parser.add_argument("--port", type=int, default=None)
    parser.add_argument("--log-level", default="warning")
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=args.log_level.upper(), format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    app = create_app(args.config, port=args.port)
    cfg = app.state.engine.config_mgr.config
    host, port = cfg.app.host, app.state.engine.port
    url = f"http://{host}:{port}"

    server = uvicorn.Server(
        uvicorn.Config(app, host=host, port=port, log_level=args.log_level, loop="asyncio")
    )

    if args.headless:
        print(f"CHATTERBOX engine (headless) at {url}")
        try:
            server.run()
        except KeyboardInterrupt:
            # Ctrl+C on Windows surfaces here after uvicorn's own shutdown (seen on the validation run);
            # the open session is recovered as paused on the next start, so there is nothing to do.
            pass
        print("CHATTERBOX engine stopped")
        return 0

    thread = threading.Thread(target=server.run, name="engine-server", daemon=True)
    thread.start()
    took = _wait_until_up(server)
    print(f"CHATTERBOX engine up in {took * 1000:.0f} ms at {url}")

    try:
        import webview  # pywebview: optional dependency, Windows uses the built-in Edge WebView2
    except ImportError:
        print(
            "pywebview not installed; open the URL above in a browser (pip install chatterbox-engine[desktop])"
        )
        thread.join()
        return 0

    webview.create_window(
        "CHATTERBOX", url, width=1440, height=900, min_size=(1024, 640), background_color="#0d0f14"
    )
    webview.start()
    server.should_exit = True
    thread.join(timeout=5)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
