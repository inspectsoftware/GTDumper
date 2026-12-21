"""SQLite (WAL) intelligence store for GTDumper."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from .parsers.items_dat import ItemsDatBundle

FEED_TABLES = ("events", "sprite_diffs", "gamedata_diffs", "item_diffs")

SCHEMA_SQL = """
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    label TEXT NOT NULL,
    source TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    item_count INTEGER DEFAULT 0,
    version INTEGER DEFAULT 0,
    file_path TEXT DEFAULT '',
    meta_json TEXT DEFAULT '{}',
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_snapshots_kind ON snapshots(kind, created_at DESC);

CREATE TABLE IF NOT EXISTS items (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    flags INTEGER NOT NULL,
    action_type INTEGER NOT NULL,
    clothing_type INTEGER NOT NULL,
    collision_type INTEGER NOT NULL,
    rarity INTEGER NOT NULL,
    break_hits INTEGER NOT NULL,
    grow_time INTEGER NOT NULL,
    max_amount INTEGER NOT NULL,
    texture TEXT NOT NULL,
    texture_x INTEGER NOT NULL,
    texture_y INTEGER NOT NULL,
    spread_type INTEGER NOT NULL,
    extra_file TEXT NOT NULL,
    renderer_file TEXT NOT NULL,
    info TEXT NOT NULL,
    recipe_0 INTEGER NOT NULL,
    recipe_1 INTEGER NOT NULL,
    hit_fx_name TEXT NOT NULL,
    hit_fx_duration_ms INTEGER NOT NULL,
    tier TEXT NOT NULL,
    is_null INTEGER NOT NULL,
    is_seed INTEGER NOT NULL,
    full_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_items_name ON items(name);

CREATE TABLE IF NOT EXISTS watches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL,
    channel_id TEXT NOT NULL,
    term TEXT NOT NULL,
    created_at REAL NOT NULL,
    UNIQUE(user_id, term)
);
CREATE INDEX IF NOT EXISTS idx_items_texture ON items(texture);
CREATE INDEX IF NOT EXISTS idx_items_null ON items(is_null);
CREATE INDEX IF NOT EXISTS idx_items_tier ON items(tier);
CREATE INDEX IF NOT EXISTS idx_items_renderer ON items(renderer_file);

CREATE TABLE IF NOT EXISTS item_diffs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    old_snapshot_id INTEGER,
    new_snapshot_id INTEGER,
    item_id INTEGER NOT NULL,
    change_type TEXT NOT NULL,
    item_name TEXT NOT NULL,
    old_name TEXT DEFAULT '',
    changes_json TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_item_diffs_created ON item_diffs(created_at DESC);

CREATE TABLE IF NOT EXISTS cdn_buckets (
    bucket_id TEXT PRIMARY KEY,
    base_url TEXT NOT NULL,
    status TEXT NOT NULL,
    is_live_installer INTEGER DEFAULT 0,
    installer_size INTEGER DEFAULT 0,
    installer_last_modified TEXT DEFAULT '',
    anchor_last_modified TEXT DEFAULT '',
    first_seen_at REAL NOT NULL,
    last_checked_at REAL NOT NULL,
    meta_json TEXT DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS cdn_assets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    bucket_id TEXT NOT NULL,
    asset_path TEXT NOT NULL,
    status_code INTEGER NOT NULL,
    content_length INTEGER DEFAULT 0,
    last_modified TEXT DEFAULT '',
    etag TEXT DEFAULT '',
    sha256 TEXT DEFAULT '',
    local_path TEXT DEFAULT '',
    first_seen_at REAL NOT NULL,
    last_checked_at REAL NOT NULL,
    UNIQUE(bucket_id, asset_path)
);
CREATE INDEX IF NOT EXISTS idx_cdn_assets_bucket ON cdn_assets(bucket_id, status_code);

CREATE TABLE IF NOT EXISTS sprite_diffs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    bucket_id TEXT DEFAULT '',
    sheet_name TEXT NOT NULL,
    tx INTEGER NOT NULL,
    ty INTEGER NOT NULL,
    cell_size INTEGER NOT NULL,
    classification TEXT NOT NULL,
    changed_pixels INTEGER NOT NULL,
    old_pixels INTEGER NOT NULL,
    new_pixels INTEGER NOT NULL,
    matched_items_json TEXT DEFAULT '[]',
    old_png TEXT DEFAULT '',
    new_png TEXT DEFAULT '',
    diff_png TEXT DEFAULT '',
    side_by_side_png TEXT DEFAULT '',
    old_sha256 TEXT DEFAULT '',
    new_sha256 TEXT DEFAULT '',
    created_at REAL NOT NULL,
    UNIQUE(sheet_name, tx, ty, old_sha256, new_sha256)
);
CREATE INDEX IF NOT EXISTS idx_sprite_diffs_cls ON sprite_diffs(classification, created_at DESC);

CREATE TABLE IF NOT EXISTS gamedata_diffs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT NOT NULL,
    category TEXT NOT NULL,
    asset_path TEXT NOT NULL,
    change_type TEXT NOT NULL,
    summary TEXT NOT NULL,
    semantic_json TEXT DEFAULT '{}',
    unified_diff TEXT DEFAULT '',
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_gamedata_diffs_created ON gamedata_diffs(created_at DESC);

CREATE TABLE IF NOT EXISTS telemetry_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    channel TEXT NOT NULL,
    online_users INTEGER DEFAULT 0,
    maint_active INTEGER DEFAULT 0,
    maint_message TEXT DEFAULT '',
    server_ip TEXT DEFAULT '',
    server_port INTEGER DEFAULT 0,
    meta_hash TEXT DEFAULT '',
    ios_version TEXT DEFAULT '',
    live_cdn_bucket TEXT DEFAULT '',
    wotd_name TEXT DEFAULT '',
    wotd_url TEXT DEFAULT '',
    payload_json TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_telemetry_created ON telemetry_logs(created_at DESC);

CREATE TABLE IF NOT EXISTS tribute_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sha256 TEXT NOT NULL,
    total_players INTEGER NOT NULL,
    added_json TEXT DEFAULT '[]',
    removed_json TEXT DEFAULT '[]',
    all_players_json TEXT NOT NULL,
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS binary_reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    label TEXT NOT NULL,
    filename TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    file_size INTEGER NOT NULL,
    format TEXT NOT NULL,
    packer TEXT NOT NULL,
    report_json TEXT NOT NULL,
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    severity TEXT NOT NULL,
    category TEXT NOT NULL,
    title TEXT NOT NULL,
    summary TEXT NOT NULL,
    payload_json TEXT DEFAULT '{}',
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_events_created ON events(created_at DESC);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    updated_at REAL NOT NULL
);
"""


class Database:
    """Thread-safe SQLite repository for all GTDumper intelligence."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.executescript(SCHEMA_SQL)
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # ---------------- Settings ----------------
    def get_setting(self, key: str, default: Any = None) -> Any:
        with self._lock:
            row = self._conn.execute("SELECT value_json FROM settings WHERE key = ?", (key,)).fetchone()
            return json.loads(row["value_json"]) if row else default

    def set_setting(self, key: str, value: Any) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO settings(key, value_json, updated_at) VALUES(?,?,?) "
                "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at",
                (key, json.dumps(value), time.time()),
            )
            self._conn.commit()

    def get_all_settings(self) -> dict[str, Any]:
        with self._lock:
            rows = self._conn.execute("SELECT key, value_json FROM settings").fetchall()
            return {r["key"]: json.loads(r["value_json"]) for r in rows}

    def rows_after(self, table: str, after_id: int, limit: int = 100) -> list[dict[str, Any]]:
        if table not in FEED_TABLES:
            raise ValueError(f"unknown table {table}")
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM {table} WHERE id > ? ORDER BY id LIMIT ?", (after_id, limit)
            ).fetchall()
        return [dict(r) for r in rows]

    # ---------------- Events ----------------
    def add_event(
        self,
        severity: str,
        category: str,
        title: str,
        summary: str,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        now = time.time()
        payload_obj = payload or {}
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO events(severity, category, title, summary, payload_json, created_at) VALUES(?,?,?,?,?,?)",
                (severity, category, title, summary, json.dumps(payload_obj), now),
            )
            self._conn.commit()
            eid = cur.lastrowid
        return {
            "id": eid,
            "severity": severity,
            "category": category,
            "title": title,
            "summary": summary,
            "payload": payload_obj,
            "created_at": now,
        }

    def list_events(self, limit: int = 100, severity: str | None = None, category: str | None = None) -> list[dict[str, Any]]:
        q = "SELECT * FROM events WHERE 1=1"
        params: list[Any] = []
        if severity:
            q += " AND severity = ?"
            params.append(severity)
        if category:
            q += " AND category = ?"
            params.append(category)
        q += " ORDER BY created_at DESC LIMIT ?"
        params.append(limit)
        with self._lock:
            rows = self._conn.execute(q, params).fetchall()
        return [
            {
                "id": r["id"],
                "severity": r["severity"],
                "category": r["category"],
                "title": r["title"],
                "summary": r["summary"],
                "payload": json.loads(r["payload_json"]),
                "created_at": r["created_at"],
            }
            for r in rows
        ]

    # ---------------- Snapshots & Items ----------------
    def record_snapshot(
        self,
        kind: str,
        label: str,
        source: str,
        sha256: str,
        item_count: int = 0,
        version: int = 0,
        file_path: str = "",
        meta: dict[str, Any] | None = None,
    ) -> int:
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO snapshots(kind, label, source, sha256, item_count, version, file_path, meta_json, created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?)",
                (kind, label, source, sha256, item_count, version, file_path, json.dumps(meta or {}), time.time()),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def get_latest_snapshot(self, kind: str) -> dict[str, Any] | None:
        with self._lock:
            r = self._conn.execute(
                "SELECT * FROM snapshots WHERE kind = ? ORDER BY created_at DESC LIMIT 1", (kind,)
            ).fetchone()
            if not r:
                return None
            d = dict(r)
            d["meta"] = json.loads(d.pop("meta_json"))
            return d

    def list_snapshots(self, kind: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        q = "SELECT * FROM snapshots"
        params: list[Any] = []
        if kind:
            q += " WHERE kind = ?"
            params.append(kind)
        q += " ORDER BY created_at DESC LIMIT ?"
        params.append(limit)
        with self._lock:
            rows = self._conn.execute(q, params).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["meta"] = json.loads(d.pop("meta_json"))
            out.append(d)
        return out

    def upsert_items_bundle(self, bundle: ItemsDatBundle) -> None:
        """Replace the active indexed items table with a freshly parsed `ItemsDatBundle`."""
        rows = [
            (
                it.id,
                it.name,
                it.flags,
                it.action_type,
                it.clothing_type,
                it.collision_type,
                it.rarity,
                it.break_hits,
                it.grow_time,
                it.max_amount,
                it.texture,
                it.texture_x,
                it.texture_y,
                it.spread_type,
                it.extra_file,
                it.renderer_file,
                it.info,
                it.recipe_0,
                it.recipe_1,
                it.hit_fx_name,
                it.hit_fx_duration_ms,
                it.tier,
                1 if it.is_null_placeholder else 0,
                1 if it.is_seed else 0,
                json.dumps(it.to_full_dict()),
            )
            for it in bundle.items
        ]
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM items")
            self._conn.executemany(
                """
                INSERT INTO items(
                    id, name, flags, action_type, clothing_type, collision_type, rarity,
                    break_hits, grow_time, max_amount, texture, texture_x, texture_y, spread_type,
                    extra_file, renderer_file, info, recipe_0, recipe_1, hit_fx_name,
                    hit_fx_duration_ms, tier, is_null, is_seed, full_json
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                rows,
            )

    def suggest_items(self, typed: str, limit: int) -> list[tuple[int, str]]:
        """Real items whose name contains `typed` (names starting with it first) or whose id starts with it."""
        escaped = typed.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, name FROM items WHERE is_null = 0 AND is_seed = 0 "
                "AND (name LIKE :any ESCAPE '\\' OR (:typed GLOB '[0-9]*' AND CAST(id AS TEXT) LIKE :start ESCAPE '\\')) "
                "ORDER BY CAST(id AS TEXT) = :typed DESC, name LIKE :start ESCAPE '\\' DESC, id DESC LIMIT :limit",
                {"any": f"%{escaped}%", "start": f"{escaped}%", "typed": typed, "limit": limit},
            ).fetchall()
        return [(int(r["id"]), r["name"]) for r in rows]

    def sheet_names(self) -> list[str]:
        """Every sprite sheet known from items, CDN buckets and recorded changes, without the extension."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT texture AS name FROM items WHERE texture != '' UNION SELECT sheet_name FROM sprite_diffs "
                "UNION SELECT asset_path FROM cdn_assets WHERE status_code = 200 AND asset_path LIKE '%.rttex'"
            ).fetchall()
        return sorted({Path(r["name"].replace("\\", "/")).stem for r in rows})

    def add_watch(self, user_id: str, channel_id: str, term: str) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO watches(user_id, channel_id, term, created_at) VALUES(?, ?, ?, ?) "
                "ON CONFLICT(user_id, term) DO UPDATE SET channel_id = excluded.channel_id",
                (user_id, channel_id, term, time.time()),
            )

    def remove_watch(self, user_id: str, term: str) -> bool:
        with self._lock, self._conn:
            return self._conn.execute("DELETE FROM watches WHERE user_id = ? AND term = ?", (user_id, term)).rowcount > 0

    def list_watches(self, user_id: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM watches WHERE ? IS NULL OR user_id = ? ORDER BY created_at", (user_id, user_id)
            ).fetchall()
        return [dict(r) for r in rows]

    def last_row_id(self, table: str) -> int:
        if table not in FEED_TABLES:
            raise ValueError(f"unknown table {table}")
        with self._lock:
            return int(self._conn.execute(f"SELECT COALESCE(MAX(id), 0) FROM {table}").fetchone()[0])

    def query_items(
        self,
        q: str = "",
        filter_mode: str = "all",
        texture: str = "",
        limit: int = 60,
        offset: int = 0,
        hide_seeds: bool = False,
    ) -> dict[str, Any]:
        where = ["1=1"]
        params: list[Any] = []
        if q:
            if q.isdigit():
                where.append("(id = ? OR name LIKE ?)")
                params.extend([int(q), f"%{q}%"])
            else:
                where.append("(name LIKE ? OR info LIKE ? OR renderer_file LIKE ? OR hit_fx_name LIKE ?)")
                like = f"%{q}%"
                params.extend([like, like, like, like])
        if hide_seeds:
            where.append("is_seed = 0")
        if texture:
            where.append("texture LIKE ?")
            params.append(f"%{texture}%")
        if filter_mode == "null":
            where.append("is_null = 1 AND is_seed = 0")
        elif filter_mode == "immortal":
            where.append("tier != ''")
        elif filter_mode == "renderer":
            where.append("renderer_file != ''")
        elif filter_mode == "hit_fx":
            where.append("hit_fx_name != ''")
        elif filter_mode == "newest":
            pass
        elif filter_mode == "clothing":
            where.append("action_type = 20")

        where_sql = " AND ".join(where)
        order = "id DESC" if filter_mode == "newest" else "id ASC"
        with self._lock:
            total = self._conn.execute(f"SELECT COUNT(*) FROM items WHERE {where_sql}", params).fetchone()[0]
            rows = self._conn.execute(
                f"SELECT full_json FROM items WHERE {where_sql} ORDER BY {order} LIMIT ? OFFSET ?",
                params + [limit, offset],
            ).fetchall()
        return {
            "total": total,
            "limit": limit,
            "offset": offset,
            "items": [json.loads(r["full_json"]) for r in rows],
        }

    def get_item(self, item_id: int) -> dict[str, Any] | None:
        with self._lock:
            r = self._conn.execute("SELECT full_json FROM items WHERE id = ?", (item_id,)).fetchone()
            return json.loads(r["full_json"]) if r else None

    def get_items_stats(self) -> dict[str, Any]:
        with self._lock:
            total = self._conn.execute("SELECT COUNT(*) FROM items").fetchone()[0]
            nulls = self._conn.execute("SELECT COUNT(*) FROM items WHERE is_null = 1 AND is_seed = 0").fetchone()[0]
            renderers = self._conn.execute("SELECT COUNT(*) FROM items WHERE renderer_file != ''").fetchone()[0]
            tiered = self._conn.execute("SELECT COUNT(*) FROM items WHERE tier != '' AND is_seed = 0").fetchone()[0]
            hit_fx = self._conn.execute("SELECT COUNT(*) FROM items WHERE hit_fx_name != ''").fetchone()[0]
            max_id = self._conn.execute("SELECT MAX(id) FROM items").fetchone()[0] or 0
            textures = self._conn.execute("SELECT COUNT(DISTINCT texture) FROM items WHERE texture != ''").fetchone()[0]
        return {
            "total": total,
            "null_placeholders": nulls,
            "custom_renderers": renderers,
            "tiered_immortal": tiered,
            "hit_fx_items": hit_fx,
            "max_id": max_id,
            "distinct_textures": textures,
        }

    def record_item_diffs(self, old_snap_id: int | None, new_snap_id: int | None, diff_report: dict[str, Any]) -> int:
        now = time.time()
        rows: list[tuple[Any, ...]] = []
        for bucket_key in ("added", "removed", "un_nulled", "renamed", "modified"):
            for entry in diff_report.get(bucket_key, []):
                rows.append((
                    old_snap_id,
                    new_snap_id,
                    entry["id"],
                    entry["change_type"],
                    entry.get("new_name") or entry.get("name") or entry.get("item", {}).get("name", ""),
                    entry.get("old_name", ""),
                    json.dumps(entry),
                    now,
                ))
        if not rows:
            return 0
        with self._lock:
            self._conn.executemany(
                "INSERT INTO item_diffs(old_snapshot_id, new_snapshot_id, item_id, change_type, item_name, old_name, changes_json, created_at) "
                "VALUES(?,?,?,?,?,?,?,?)",
                rows,
            )
            self._conn.commit()
        return len(rows)

    def list_item_diffs(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM item_diffs ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
        return [
            {
                "id": r["id"],
                "item_id": r["item_id"],
                "change_type": r["change_type"],
                "item_name": r["item_name"],
                "old_name": r["old_name"],
                "details": json.loads(r["changes_json"]),
                "created_at": r["created_at"],
            }
            for r in rows
        ]

    # ---------------- CDN Buckets & Assets ----------------
    def upsert_cdn_bucket(
        self,
        bucket_id: str,
        base_url: str,
        status: str,
        is_live_installer: bool = False,
        installer_size: int = 0,
        installer_last_modified: str = "",
        anchor_last_modified: str = "",
        meta: dict[str, Any] | None = None,
    ) -> bool:
        """Insert or update a discovered CDN bucket; returns True if newly discovered."""
        now = time.time()
        with self._lock:
            existing = self._conn.execute("SELECT bucket_id FROM cdn_buckets WHERE bucket_id = ?", (bucket_id,)).fetchone()
            is_new = existing is None
            self._conn.execute(
                """
                INSERT INTO cdn_buckets(
                    bucket_id, base_url, status, is_live_installer, installer_size,
                    installer_last_modified, anchor_last_modified, first_seen_at, last_checked_at, meta_json
                ) VALUES(?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(bucket_id) DO UPDATE SET
                    status=excluded.status,
                    is_live_installer=excluded.is_live_installer,
                    installer_size=CASE WHEN excluded.installer_size > 0 THEN excluded.installer_size ELSE cdn_buckets.installer_size END,
                    installer_last_modified=CASE WHEN excluded.installer_last_modified != '' THEN excluded.installer_last_modified ELSE cdn_buckets.installer_last_modified END,
                    anchor_last_modified=CASE WHEN excluded.anchor_last_modified != '' THEN excluded.anchor_last_modified ELSE cdn_buckets.anchor_last_modified END,
                    last_checked_at=excluded.last_checked_at,
                    meta_json=excluded.meta_json
                """,
                (
                    bucket_id,
                    base_url,
                    status,
                    1 if is_live_installer else 0,
                    installer_size,
                    installer_last_modified,
                    anchor_last_modified,
                    now,
                    now,
                    json.dumps(meta or {}),
                ),
            )
            self._conn.commit()
            return is_new

    def list_cdn_buckets(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT b.*,
                       (SELECT COUNT(*) FROM cdn_assets a WHERE a.bucket_id = b.bucket_id AND a.status_code = 200) AS asset_count
                FROM cdn_buckets b
                ORDER BY b.is_live_installer DESC, b.last_checked_at DESC
                """
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["meta"] = json.loads(d.pop("meta_json"))
            d["is_live_installer"] = bool(d["is_live_installer"])
            out.append(d)
        return out

    def upsert_cdn_asset(
        self,
        bucket_id: str,
        asset_path: str,
        status_code: int,
        content_length: int = 0,
        last_modified: str = "",
        etag: str = "",
        sha256: str = "",
        local_path: str = "",
    ) -> dict[str, Any]:
        """Track a CDN asset and return mutation info (`is_new`, `changed`, `previous`)."""
        now = time.time()
        with self._lock:
            prev = self._conn.execute(
                "SELECT * FROM cdn_assets WHERE bucket_id = ? AND asset_path = ?",
                (bucket_id, asset_path),
            ).fetchone()
            prev_d = dict(prev) if prev else None
            changed = False
            if prev_d:
                if (
                    (content_length and prev_d["content_length"] and content_length != prev_d["content_length"])
                    or (last_modified and prev_d["last_modified"] and last_modified != prev_d["last_modified"])
                    or (sha256 and prev_d["sha256"] and sha256 != prev_d["sha256"])
                ):
                    changed = True

            self._conn.execute(
                """
                INSERT INTO cdn_assets(
                    bucket_id, asset_path, status_code, content_length, last_modified,
                    etag, sha256, local_path, first_seen_at, last_checked_at
                ) VALUES(?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(bucket_id, asset_path) DO UPDATE SET
                    status_code=excluded.status_code,
                    content_length=CASE WHEN excluded.content_length > 0 THEN excluded.content_length ELSE cdn_assets.content_length END,
                    last_modified=CASE WHEN excluded.last_modified != '' THEN excluded.last_modified ELSE cdn_assets.last_modified END,
                    etag=CASE WHEN excluded.etag != '' THEN excluded.etag ELSE cdn_assets.etag END,
                    sha256=CASE WHEN excluded.sha256 != '' THEN excluded.sha256 ELSE cdn_assets.sha256 END,
                    local_path=CASE WHEN excluded.local_path != '' THEN excluded.local_path ELSE cdn_assets.local_path END,
                    last_checked_at=excluded.last_checked_at
                """,
                (bucket_id, asset_path, status_code, content_length, last_modified, etag, sha256, local_path, now, now),
            )
            self._conn.commit()
        return {"is_new": prev_d is None, "changed": changed, "previous": prev_d}

    def known_asset_paths(self) -> set[str]:
        with self._lock:
            return {r[0] for r in self._conn.execute("SELECT DISTINCT asset_path FROM cdn_assets")}

    def list_cdn_assets(self, bucket_id: str | None = None, only_200: bool = True) -> list[dict[str, Any]]:
        q = "SELECT * FROM cdn_assets WHERE 1=1"
        params: list[Any] = []
        if bucket_id:
            q += " AND bucket_id = ?"
            params.append(bucket_id)
        if only_200:
            q += " AND status_code = 200"
        q += " ORDER BY last_checked_at DESC, asset_path ASC"
        with self._lock:
            return [dict(r) for r in self._conn.execute(q, params).fetchall()]

    # ---------------- Sprite Diffs ----------------
    def record_sprite_diffs(self, bucket_id: str, diff_report: dict[str, Any]) -> list[dict[str, Any]]:
        now = time.time()
        inserted: list[dict[str, Any]] = []
        old_sha = diff_report.get("old_sha256", "")
        new_sha = diff_report.get("new_sha256", "")
        with self._lock:
            for c in diff_report.get("changes", []):
                try:
                    cur = self._conn.execute(
                        """
                        INSERT INTO sprite_diffs(
                            bucket_id, sheet_name, tx, ty, cell_size, classification,
                            changed_pixels, old_pixels, new_pixels, matched_items_json,
                            old_png, new_png, diff_png, side_by_side_png, old_sha256, new_sha256, created_at
                        ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                        """,
                        (
                            bucket_id,
                            c["sheet_name"],
                            c["tx"],
                            c["ty"],
                            c["cell_size"],
                            c["classification"],
                            c["changed_pixels"],
                            c["old_non_empty_pixels"],
                            c["new_non_empty_pixels"],
                            json.dumps(c.get("matched_items", [])),
                            c.get("old_png", ""),
                            c.get("new_png", ""),
                            c.get("diff_png", ""),
                            c.get("side_by_side_png", ""),
                            old_sha,
                            new_sha,
                            now,
                        ),
                    )
                    item = dict(c)
                    item["id"] = cur.lastrowid
                    item["bucket_id"] = bucket_id
                    item["created_at"] = now
                    inserted.append(item)
                except sqlite3.IntegrityError:
                    # Already recorded for this exact (sheet, tx, ty, old_sha, new_sha)
                    continue
            self._conn.commit()
        return inserted

    def list_sprite_diffs(
        self,
        classification: str | None = None,
        sheet_name: str | None = None,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        q = "SELECT * FROM sprite_diffs WHERE 1=1"
        params: list[Any] = []
        if classification:
            q += " AND classification = ?"
            params.append(classification)
        if sheet_name:
            q += " AND sheet_name = ?"
            params.append(sheet_name)
        q += " ORDER BY created_at DESC, sheet_name ASC, ty ASC, tx ASC LIMIT ?"
        params.append(limit)
        with self._lock:
            rows = self._conn.execute(q, params).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["matched_items"] = json.loads(d.pop("matched_items_json"))
            out.append(d)
        return out

    # ---------------- GameData Diffs ----------------
    def record_gamedata_diff(
        self,
        source: str,
        category: str,
        asset_path: str,
        change_type: str,
        summary: str,
        semantic: dict[str, Any] | None = None,
        unified_diff: str = "",
    ) -> int | None:
        with self._lock:
            seen = self._conn.execute(
                "SELECT 1 FROM gamedata_diffs WHERE asset_path = ? AND unified_diff = ? LIMIT 1",
                (asset_path, unified_diff),
            ).fetchone()
            if seen:
                return None
            cur = self._conn.execute(
                "INSERT INTO gamedata_diffs(source, category, asset_path, change_type, summary, semantic_json, unified_diff, created_at) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (source, category, asset_path, change_type, summary, json.dumps(semantic or {}), unified_diff, time.time()),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def list_gamedata_diffs(self, category: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        q = "SELECT * FROM gamedata_diffs WHERE 1=1"
        params: list[Any] = []
        if category:
            q += " AND category = ?"
            params.append(category)
        q += " ORDER BY created_at DESC LIMIT ?"
        params.append(limit)
        with self._lock:
            rows = self._conn.execute(q, params).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["semantic"] = json.loads(d.pop("semantic_json"))
            out.append(d)
        return out

    # ---------------- Telemetry ----------------
    def record_telemetry(self, snapshot: dict[str, Any]) -> int:
        sd = snapshot.get("server_data") or {}
        g1 = sd.get("growtopia1") or {}
        g2 = sd.get("growtopia2") or {}
        gt1 = g1 if (g1.get("ok") and g1.get("server")) else (g2 if g2.get("server") else g1)
        detail = snapshot.get("detail", {})
        ios = snapshot.get("stores", {}).get("ios", {})
        win = snapshot.get("stores", {}).get("windows", {})
        with self._lock:
            cur = self._conn.execute(
                """
                INSERT INTO telemetry_logs(
                    channel, online_users, maint_active, maint_message, server_ip, server_port,
                    meta_hash, ios_version, live_cdn_bucket, wotd_name, wotd_url, payload_json, created_at
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    "full",
                    int(detail.get("online_user") or 0),
                    1 if gt1.get("maint_active") else 0,
                    gt1.get("maint_message", ""),
                    gt1.get("server", ""),
                    int(gt1.get("port") or 0),
                    gt1.get("meta", ""),
                    ios.get("version", ""),
                    win.get("cdn_bucket", ""),
                    detail.get("wotd_name", ""),
                    detail.get("wotd_url", ""),
                    json.dumps(snapshot),
                    time.time(),
                ),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def get_latest_telemetry(self) -> dict[str, Any] | None:
        with self._lock:
            r = self._conn.execute("SELECT * FROM telemetry_logs ORDER BY created_at DESC LIMIT 1").fetchone()
            if not r:
                return None
            return {
                "id": r["id"],
                "created_at": r["created_at"],
                **json.loads(r["payload_json"]),
            }

    def list_telemetry_history(self, limit: int = 120) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, online_users, maint_active, maint_message, server_ip, server_port, meta_hash, "
                "ios_version, live_cdn_bucket, wotd_name, wotd_url, created_at FROM telemetry_logs "
                "ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def telemetry_series(self, hours: float = 24, points: int = 288, now: float | None = None) -> list[dict[str, Any]]:
        """Player counts over the last `hours`, newest first, averaged into at most `points` equal time slots."""
        end = now or time.time()
        slot_s = max(1.0, hours * 3600 / points)
        with self._lock:
            rows = self._conn.execute(
                "SELECT MAX(id) AS id, CAST(ROUND(AVG(online_users)) AS INTEGER) AS online_users, "
                "MAX(maint_active) AS maint_active, MAX(created_at) AS created_at FROM telemetry_logs "
                "WHERE created_at > ? AND created_at <= ? AND online_users > 0 "
                "GROUP BY CAST((created_at - ?) / ? AS INTEGER) ORDER BY created_at DESC",
                (end - hours * 3600, end, end - hours * 3600, slot_s),
            ).fetchall()
        return [dict(r) for r in rows]

    # ---------------- Tribute & Binaries ----------------
    def record_tribute(self, parsed: dict[str, Any], added: list[str], removed: list[str]) -> int:
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO tribute_snapshots(sha256, total_players, added_json, removed_json, all_players_json, created_at) "
                "VALUES(?,?,?,?,?,?)",
                (
                    parsed["sha256"],
                    parsed["total_players"],
                    json.dumps(added),
                    json.dumps(removed),
                    json.dumps(parsed["all_players"]),
                    time.time(),
                ),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def get_latest_tribute(self) -> dict[str, Any] | None:
        with self._lock:
            r = self._conn.execute("SELECT * FROM tribute_snapshots ORDER BY created_at DESC LIMIT 1").fetchone()
            if not r:
                return None
            return {
                "id": r["id"],
                "sha256": r["sha256"],
                "total_players": r["total_players"],
                "added": json.loads(r["added_json"]),
                "removed": json.loads(r["removed_json"]),
                "all_players": json.loads(r["all_players_json"]),
                "created_at": r["created_at"],
            }

    def record_binary_report(self, label: str, report: dict[str, Any]) -> int:
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO binary_reports(label, filename, sha256, file_size, format, packer, report_json, created_at) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (
                    label,
                    report["filename"],
                    report["sha256"],
                    report["file_size"],
                    report["header"].get("format", "UNKNOWN"),
                    report["header"].get("packer", "Unknown"),
                    json.dumps(report),
                    time.time(),
                ),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def list_binary_reports(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM binary_reports ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["report"] = json.loads(d.pop("report_json"))
            out.append(d)
        return out
