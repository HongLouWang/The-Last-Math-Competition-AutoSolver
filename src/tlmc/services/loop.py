"""Long-running loop with graceful shutdown and error back-off."""

from __future__ import annotations

import logging
import signal
import threading
from collections.abc import Callable

log = logging.getLogger(__name__)
MAX_BACKOFF_S = 300.0
DEFAULT_INTERVAL_S = 60.0


def install_stop_handlers(stop: threading.Event) -> None:
    def _handler(signum, _frame):
        log.info("received signal %s, stopping after the current tick", signum)
        stop.set()

    signal.signal(signal.SIGTERM, _handler)
    signal.signal(signal.SIGINT, _handler)


def run_loop(
    name: str,
    tick: Callable[[], object],
    interval_s: Callable[[], float],
    stop: threading.Event,
    backoff_base: float = 5.0,
    heartbeat_fn: Callable[[], None] | None = None,
) -> None:
    failures = 0
    while not stop.is_set():
        if heartbeat_fn is not None:
            try:
                heartbeat_fn()
            except Exception:  # noqa: BLE001 - heartbeat errors must never kill the loop
                log.exception("%s heartbeat failed", name)
        try:
            tick()
            failures = 0
        except Exception:  # noqa: BLE001 - PostgreSQL/Redis outages must not kill the service
            failures += 1
            log.exception("%s tick failed (%d in a row)", name, failures)
        if failures:
            delay = min(MAX_BACKOFF_S, backoff_base * 2 ** min(failures, 6))
        else:
            try:
                delay = interval_s()
            except Exception:  # noqa: BLE001 - e.g. config.json temporarily invalid
                log.exception("%s: could not compute interval", name)
                delay = DEFAULT_INTERVAL_S
        stop.wait(delay)
