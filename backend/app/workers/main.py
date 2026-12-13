import asyncio
import signal

import structlog

from app.core.config import get_settings
from app.core.logging import configure_logging

logger = structlog.get_logger()


async def run_worker() -> None:
    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except NotImplementedError:
            pass  # Windows local dev fallback

    logger.info("worker_started")
    await stop_event.wait()
    logger.info("worker_stopped")


def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level)
    asyncio.run(run_worker())


if __name__ == "__main__":
    main()
