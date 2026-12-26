"""Titik masuk mandiri: ``python -m PyroUbot``.

Di dalam bot utama (``main.py``), PyroUbot dijalankan lewat
``PyroUbot.runtime.start()``.
"""

import asyncio
import signal

# uvloop hanya dipasang saat PyroUbot jalan mandiri. Saat ikut bot utama,
# event loop sudah dibuat oleh python-telegram-bot dan policy tidak diubah.
try:
    import uvloop

    uvloop.install()
except Exception:  # noqa: BLE001 - uvloop opsional (mis. Windows/Termux)
    pass

from PyroUbot import runtime  # noqa: E402


async def main() -> None:
    await runtime.start()
    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except (NotImplementedError, RuntimeError):
            continue
    await stop_event.wait()
    await runtime.stop()


if __name__ == "__main__":
    asyncio.run(main())
