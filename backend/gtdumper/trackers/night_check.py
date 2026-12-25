"""Wakes with the PC, logs the real Growtopia client in once so it downloads new files, pushes them and hibernates again."""

from __future__ import annotations

import asyncio
import ctypes
import logging
import re
import subprocess
import time
from ctypes import wintypes
from datetime import datetime, timezone
from pathlib import Path

from ..config import Config
from .items_push import push_once

log = logging.getLogger("gtdumper.night")

GAME_EXE = "Growtopia.exe"
LOGGED_IN = "EnterGame: Entering game"
PLAY_BUTTON_X, PLAY_BUTTON_Y = 0.5, 0.54

LOGIN_ATTEMPTS = 2
LOGIN_TIMEOUT_S = 45
RETRY_PAUSE_S = 60
START_SCREEN_DELAY_S = 6
CLOSE_TIMEOUT_S = 15
NETWORK_TIMEOUT_S = 90
PUSH_ATTEMPTS = 3
JUST_WOKEN_S = 300
AWAY_AFTER_S = 1800

WM_CLOSE = 0x0010
WM_MOUSEMOVE, WM_LBUTTONDOWN, WM_LBUTTONUP = 0x0200, 0x0201, 0x0202
MK_LBUTTON = 0x0001
ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001

RESUME_EVENTS = (
    "*[System[(Provider[@Name='Microsoft-Windows-Power-Troubleshooter'] and EventID=1)"
    " or (Provider[@Name='Microsoft-Windows-Kernel-Power'] and EventID=107)]]"
)


class _LastInput(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]


def seconds_since_input() -> float:
    info = _LastInput(ctypes.sizeof(_LastInput), 0)
    if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
        return 0.0
    return ((ctypes.windll.kernel32.GetTickCount() - info.dwTime) & 0xFFFFFFFF) / 1000


def parse_event_time(event_xml: str) -> datetime | None:
    found = re.search(r"SystemTime=['\"](\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)", event_xml)
    return datetime.fromisoformat(found[1]).replace(tzinfo=timezone.utc) if found else None


def seconds_since_resume() -> float | None:
    query = subprocess.run(
        ["wevtutil", "qe", "System", f"/q:{RESUME_EVENTS}", "/c:1", "/rd:true", "/f:xml"],
        capture_output=True, text=True, errors="replace", creationflags=subprocess.CREATE_NO_WINDOW,
    )
    resumed_at = parse_event_time(query.stdout)
    return (datetime.now(timezone.utc) - resumed_at).total_seconds() if resumed_at else None


def woken_without_user(since_resume: float | None, since_input: float) -> bool:
    return since_resume is not None and since_resume < JUST_WOKEN_S and since_input >= since_resume


def log_of_session(log_text: str, launched_at: datetime) -> str:
    """The game's log, or nothing while the file still belongs to an earlier session."""
    first = re.match(r"\[(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)", log_text)
    started_at = datetime.fromisoformat(first[1]) if first else None
    return log_text if started_at and started_at >= launched_at.replace(microsecond=0) else ""


def _read_log(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def game_is_running() -> bool:
    listing = subprocess.run(
        ["tasklist", "/fi", f"imagename eq {GAME_EXE}", "/nh"],
        capture_output=True, text=True, errors="replace", creationflags=subprocess.CREATE_NO_WINDOW,
    )
    return GAME_EXE.lower() in listing.stdout.lower()


def _window_of(pid: int) -> int | None:
    user32 = ctypes.windll.user32
    found: list[int] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def visit(hwnd: int, _param: int) -> bool:
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(wintypes.HWND(hwnd)):
            found.append(hwnd)
        return not found

    user32.EnumWindows(visit, 0)
    return found[0] if found else None


def _click_play(hwnd: int) -> None:
    user32 = ctypes.windll.user32
    area = wintypes.RECT()
    user32.GetClientRect(wintypes.HWND(hwnd), ctypes.byref(area))
    x, y = int(area.right * PLAY_BUTTON_X), int(area.bottom * PLAY_BUTTON_Y)
    point = wintypes.LPARAM((y << 16) | x)
    for message, buttons in ((WM_MOUSEMOVE, 0), (WM_LBUTTONDOWN, MK_LBUTTON), (WM_LBUTTONUP, 0)):
        user32.PostMessageW(wintypes.HWND(hwnd), message, wintypes.WPARAM(buttons), point)
        time.sleep(0.12)


def _close(game: subprocess.Popen[bytes]) -> None:
    hwnd = _window_of(game.pid)
    if hwnd:
        ctypes.windll.user32.PostMessageW(wintypes.HWND(hwnd), WM_CLOSE, 0, 0)
    try:
        game.wait(CLOSE_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        game.terminate()


def _log_in_once(gt_dir: Path) -> bool:
    launched_at = datetime.now()

    def logged_in() -> bool:
        return LOGGED_IN in log_of_session(_read_log(gt_dir / "log.txt"), launched_at)

    game = subprocess.Popen([str(gt_dir / GAME_EXE)], cwd=gt_dir)
    deadline = time.monotonic() + LOGIN_TIMEOUT_S
    window_seen_at: float | None = None
    clicked = False
    try:
        while time.monotonic() < deadline and game.poll() is None and not logged_in():
            time.sleep(0.5)
            hwnd = _window_of(game.pid)
            if clicked or not hwnd:
                continue
            window_seen_at = window_seen_at or time.monotonic()
            if time.monotonic() - window_seen_at >= START_SCREEN_DELAY_S:
                _click_play(hwnd)
                clicked = True
    finally:
        _close(game)
    return logged_in()


def refresh_game_files(gt_dir: Path) -> bool:
    for attempt in range(1, LOGIN_ATTEMPTS + 1):
        if attempt > 1:
            time.sleep(RETRY_PAUSE_S)
        if _log_in_once(gt_dir):
            log.info("Growtopia logged in on attempt %d", attempt)
            return True
        log.warning("Growtopia did not log in (attempt %d of %d)", attempt, LOGIN_ATTEMPTS)
    return False


async def _wait_for_network() -> bool:
    deadline = time.monotonic() + NETWORK_TIMEOUT_S
    while time.monotonic() < deadline:
        try:
            _reader, writer = await asyncio.wait_for(asyncio.open_connection("www.growtopia1.com", 443), 5)
            writer.close()
            return True
        except (OSError, asyncio.TimeoutError):
            await asyncio.sleep(2)
    return False


async def _push(config: Config, items_path: Path) -> bool:
    for _ in range(PUSH_ATTEMPTS):
        if await push_once(config, items_path):
            return True
        await asyncio.sleep(5)
    return False


def _check(config: Config, gt_dir: Path) -> bool:
    if not asyncio.run(_wait_for_network()):
        log.warning("night check: no internet connection")
        return False
    logged_in = refresh_game_files(gt_dir)
    pushed = asyncio.run(_push(config, gt_dir / "cache" / "items.dat"))
    log.info("night check finished: logged in=%s, pushed=%s", logged_in, pushed)
    return logged_in and pushed


def run_night_check(config: Config, gt_dir: Path, even_if_in_use: bool = False) -> bool:
    since_resume, since_input = seconds_since_resume(), seconds_since_input()
    woken = woken_without_user(since_resume, since_input)
    log.info("night check: resumed %s s ago, last input %.0f s ago, woken=%s", since_resume, since_input, woken)
    if not (woken or even_if_in_use or since_input >= AWAY_AFTER_S):
        log.info("night check skipped: the PC is in use")
        return True
    if game_is_running():
        log.info("night check skipped: Growtopia is already open")
        return True
    started = time.monotonic()
    ctypes.windll.user32.SetProcessDPIAware()
    ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)
    try:
        return _check(config, gt_dir)
    finally:
        ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS)
        nobody_came = seconds_since_input() >= time.monotonic() - started
        if woken and nobody_came:
            log.info("night check: hibernating again")
            subprocess.run(["shutdown", "/h"], creationflags=subprocess.CREATE_NO_WINDOW)
