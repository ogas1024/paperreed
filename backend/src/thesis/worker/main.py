from __future__ import annotations

import logging
import signal
import time
from types import FrameType

logger = logging.getLogger("thesis.worker")
_running = True


def _handle_stop(_signum: int, _frame: FrameType | None) -> None:
    global _running
    _running = False


def run() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    signal.signal(signal.SIGTERM, _handle_stop)
    signal.signal(signal.SIGINT, _handle_stop)
    logger.info("Worker scaffold started (Slice 1 task dispatch loop will attach here).")
    while _running:
        time.sleep(2.0)
    logger.info("Worker stopped cleanly.")


if __name__ == "__main__":
    run()
