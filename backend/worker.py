"""Run durable background services without an HTTP server."""
import asyncio
import logging
import signal

logger = logging.getLogger(__name__)
_sweep_task = None


async def sweep():
    from backend import reminders, recovery
    from backend.coordination import default_worker_id, record_heartbeat
    from backend.store import Session

    worker_id = default_worker_id("sweep")
    while True:
        try:
            await asyncio.to_thread(reminders.advance)
            await recovery.recover_pending()
            await asyncio.to_thread(record_heartbeat, Session, worker_id, "sweep", "ok")
        except Exception as error:
            logger.warning("Worker sweep failed (%s)", type(error).__name__)
            try:
                await asyncio.to_thread(record_heartbeat, Session, worker_id, "sweep", "error",
                                        {"error": type(error).__name__})
            except Exception:
                logger.warning("Worker heartbeat unavailable")
        await asyncio.sleep(15)


def start_sweep():
    global _sweep_task
    if _sweep_task is None or _sweep_task.done():
        _sweep_task = asyncio.create_task(sweep())


async def stop_sweep():
    global _sweep_task
    if _sweep_task is not None:
        _sweep_task.cancel()
        await asyncio.gather(_sweep_task, return_exceptions=True)
        _sweep_task = None


async def main():
    from backend.config import get_settings
    from backend.main import lifespan

    if get_settings().process_role != "worker":
        raise RuntimeError("Set PROCESS_ROLE=worker for the worker entry point")
    shutdown = asyncio.Event()
    loop = asyncio.get_running_loop()
    for signum in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, lambda *_: loop.call_soon_threadsafe(shutdown.set))
    async with lifespan(None):
        await shutdown.wait()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
