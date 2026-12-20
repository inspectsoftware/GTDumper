"""Silent single-instance Windows background launcher for `gtdumper push`."""

from __future__ import annotations

import ctypes
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))


def acquire_single_instance_mutex(name: str = "Global\\GTDumperItemsPushDaemon") -> int | None:
    if sys.platform != "win32":
        return 1
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.CreateMutexW(None, False, name)
    if not handle:
        return None
    # ERROR_ALREADY_EXISTS = 183
    if kernel32.GetLastError() == 183:
        kernel32.CloseHandle(handle)
        return None
    return int(handle)


def main() -> None:
    mutex = acquire_single_instance_mutex()
    if mutex is None:
        return
    from gtdumper.__main__ import main as cli_main

    cli_main(["push"])


if __name__ == "__main__":
    main()
