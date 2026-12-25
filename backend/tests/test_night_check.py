"""Tests for the nightly game login: when it runs, when it hibernates, and what it pushes."""

from __future__ import annotations

import asyncio
import sys
import tempfile
from contextlib import ExitStack
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from aiohttp import web

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from gtdumper.config import Config
from gtdumper.trackers import items_push, night_check

LAUNCH = datetime(2026, 12, 25, 13, 20, 29, 400000)


def test_only_this_sessions_log_counts() -> None:
    old = "[2026-12-25 12:59:08.144] [info] " + night_check.LOGGED_IN
    new = "[2026-12-25 13:20:29.100] [info] " + night_check.LOGGED_IN
    assert night_check.log_of_session(old, LAUNCH) == ""
    assert night_check.log_of_session("", LAUNCH) == ""
    assert night_check.log_of_session(new, LAUNCH) == new


def _launches_and_clicks(log_written_after: str) -> tuple[bool, list[str]]:
    steps: list[str] = []

    class Game:
        pid = 1

        def __init__(self, *_args: object, **_kw: object) -> None:
            steps.append("launch")

        def poll(self) -> None:
            return None

    def read_log(_path: Path) -> str:
        done = steps[-1:] == [log_written_after]
        return f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {night_check.LOGGED_IN if done else ''}"

    clock = iter(range(0, 10_000, 2))
    with ExitStack() as patches:
        for target, name, fake in (
            (night_check.subprocess, "Popen", Game),
            (night_check.time, "sleep", lambda _s: None),
            (night_check.time, "monotonic", lambda: next(clock)),
            (night_check, "_read_log", read_log),
            (night_check, "_window_of", lambda _pid: 7),
            (night_check, "_click_play", lambda _hwnd: steps.append("click")),
            (night_check, "_close", lambda _game: steps.append("close")),
        ):
            patches.enter_context(patch.object(target, name, fake))
        return night_check.refresh_game_files(Path(".")), steps


def test_play_is_clicked_once_per_launch() -> None:
    assert _launches_and_clicks(log_written_after="never") == (False, ["launch", "click", "close"] * 2)


def test_login_is_seen_even_if_the_log_arrives_when_the_game_closes() -> None:
    assert _launches_and_clicks(log_written_after="close") == (True, ["launch", "click", "close"])


def test_resume_event_time_is_read() -> None:
    event = "<Event><System><TimeCreated SystemTime='2026-12-25T01:00:07.1234567Z'/></System></Event>"
    assert night_check.parse_event_time(event) == datetime(2026, 12, 25, 1, 0, 7, tzinfo=timezone.utc)
    assert night_check.parse_event_time("") is None


def _run(since_resume: float | None, inputs: list[float], game_open: bool = False, crash: bool = False) -> tuple[bool, bool]:
    checked: list[bool] = []
    commands: list[list[str]] = []

    def check(*_args: object) -> bool:
        checked.append(True)
        if crash:
            raise RuntimeError("the game crashed")
        return True

    readings = iter(inputs)
    with ExitStack() as patches:
        for name, fake in {
            "seconds_since_resume": lambda: since_resume,
            "seconds_since_input": lambda: next(readings),
            "game_is_running": lambda: game_open,
            "_check": check,
        }.items():
            patches.enter_context(patch.object(night_check, name, fake))
        patches.enter_context(patch.object(night_check, "ctypes"))
        patches.enter_context(patch.object(night_check.subprocess, "CREATE_NO_WINDOW", 0, create=True))
        patches.enter_context(patch.object(night_check.subprocess, "run", lambda cmd, **_kw: commands.append(cmd)))
        try:
            night_check.run_night_check(Config(gt_dir=None), Path("."))
        except RuntimeError:
            assert crash
    return bool(checked), ["shutdown", "/h"] in commands


def test_runs_and_hibernates_only_when_nobody_is_there() -> None:
    checks_and_hibernates, checks_only, skips = (True, True), (True, False), (False, False)
    assert _run(20, [9000, 9060]) == checks_and_hibernates
    assert _run(20, [9000, 9060], crash=True) == checks_and_hibernates
    assert _run(20, [9000, -1]) == checks_only, "someone came during the check"
    assert _run(20, [5]) == skips, "someone woke the PC and is using it"
    assert _run(7200, [30]) == skips, "someone is using the PC"
    assert _run(None, [7200, 7260]) == checks_only, "the PC was left on"
    assert _run(20, [9000], game_open=True) == skips


async def _push_three_times(cfg: Config, items: Path, statuses: list[int]) -> tuple[list[bool], list[str]]:
    received: list[str] = []

    async def accept(request: web.Request) -> web.Response:
        await request.read()
        received.append(request.path.rsplit("/", 1)[-1])
        return web.json_response({"ok": True}, status=statuses.pop(0) if statuses else 200)

    app = web.Application()
    app.router.add_post("/api/ingest/{kind}", accept)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    cfg.push_url = f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}"
    results = [await items_push.push_once(cfg, items) for _ in range(3)]
    await runner.cleanup()
    return results, received


def test_push_once_retries_failures_and_never_repeats() -> None:
    with tempfile.TemporaryDirectory() as td:
        cfg = Config(root_dir=Path(td), gt_dir=None, ingest_key="k")
        cfg.ensure_dirs()
        cache = Path(td) / "gt" / "cache"
        (cache / "game").mkdir(parents=True)
        (cache / "game" / "tiles_page18.rttex").write_bytes(b"sheet")
        (cache / "items.dat").write_bytes(b"items data")
        with patch.object(items_push, "SETTLE_S", 0):
            results, received = asyncio.run(_push_three_times(cfg, cache / "items.dat", [500]))
        assert results == [False, True, True]
        assert received == ["items-dat", "cache-bundle", "items-dat"], received


if __name__ == "__main__":
    test_only_this_sessions_log_counts()
    test_play_is_clicked_once_per_launch()
    test_login_is_seen_even_if_the_log_arrives_when_the_game_closes()
    test_resume_event_time_is_read()
    test_runs_and_hibernates_only_when_nobody_is_there()
    test_push_once_retries_failures_and_never_repeats()
    print("PASS: the night check runs, pushes and hibernates only when it should")
