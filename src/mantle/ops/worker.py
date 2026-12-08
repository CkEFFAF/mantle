import asyncio
import logging
import signal
import sys


async def _run() -> None:
    stop = asyncio.Event()
    if sys.platform != "win32":
        asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, stop.set)
    logging.getLogger(__name__).info("Mantle worker ready for shutdown signals")
    await stop.wait()


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    try:
        asyncio.run(_run())
    except KeyboardInterrupt:
        pass
