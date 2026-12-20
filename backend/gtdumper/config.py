"""Configuration & path layout for GTDumper."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        key, sep, value = line.partition("=")
        if sep and not key.lstrip().startswith("#"):
            os.environ.setdefault(key.strip(), value.strip())


load_dotenv(Path(__file__).resolve().parents[2] / ".env")


def detect_growtopia_dir() -> Path | None:
    """Locate the local Growtopia installation directory on Windows/macOS/Linux."""
    env_override = os.environ.get("GTDUMPER_GT_DIR")
    if env_override:
        p = Path(env_override)
        if p.exists():
            return p

    candidates: list[Path] = []
    local_app = os.environ.get("LOCALAPPDATA")
    if local_app:
        candidates.append(Path(local_app) / "Growtopia")
    home = Path.home()
    candidates.extend([
        home / "AppData" / "Local" / "Growtopia",
        home / "Library" / "Application Support" / "Growtopia",
        Path("/Applications/Growtopia.app/Contents/Resources"),
    ])
    for c in candidates:
        if c.exists():
            return c
    return None


@dataclass
class Config:
    root_dir: Path = field(default_factory=lambda: Path(__file__).resolve().parents[2])
    gt_dir: Path | None = field(default_factory=detect_growtopia_dir)
    host: str = "127.0.0.1"
    port: int = 8787
    # Background watcher defaults (seconds)
    telemetry_interval_s: int = 120
    cdn_hunt_interval_s: int = 300
    local_watch_interval_s: int = 30
    # Network settings
    user_agent: str = "UbiServices_SDK_2022.Release.9_PC64_ansi_static"
    browser_ua: str = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    http_timeout_s: float = 15.0
    cdn_concurrency: int = 16
    discord_bot_token: str = field(default_factory=lambda: os.environ.get("DISCORD_BOT_TOKEN", ""))
    discord_category_id: str = field(default_factory=lambda: os.environ.get("DISCORD_CATEGORY_ID", ""))
    discord_priority_channel_id: str = field(default_factory=lambda: os.environ.get("DISCORD_PRIORITY_CHANNEL_ID", ""))
    discord_ping_user_id: str = field(default_factory=lambda: os.environ.get("DISCORD_PING_USER_ID", ""))
    discord_poll_interval_s: int = 20
    ingest_key: str = field(default_factory=lambda: os.environ.get("INGEST_KEY", ""))
    push_url: str = field(default_factory=lambda: os.environ.get("PUSH_URL", ""))
    auto_extract_clients: bool = field(
        default_factory=lambda: os.environ.get("AUTO_EXTRACT_CLIENTS", "").lower() in ("1", "true", "yes")
    )

    @property
    def data_dir(self) -> Path:
        return self.root_dir / "data"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "gtdumper.db"

    @property
    def snapshots_dir(self) -> Path:
        return self.data_dir / "snapshots"

    @property
    def renders_dir(self) -> Path:
        return self.data_dir / "renders"

    @property
    def frontend_dist_dir(self) -> Path:
        return self.root_dir / "frontend" / "dist"

    def ensure_dirs(self) -> None:
        for d in (
            self.data_dir,
            self.snapshots_dir,
            self.snapshots_dir / "items",
            self.snapshots_dir / "cdn",
            self.snapshots_dir / "local",
            self.snapshots_dir / "uploads",
            self.renders_dir,
            self.renders_dir / "sheets",
            self.renders_dir / "icons",
            self.renders_dir / "diffs",
            self.renders_dir / "wotd",
        ):
            d.mkdir(parents=True, exist_ok=True)


DEFAULT_CONFIG = Config()
