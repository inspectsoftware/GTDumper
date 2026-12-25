# Architecture

GTDumper is a Python server with a React UI. The Discord bot and the optional desktop window use the same server and database.

```mermaid
flowchart LR
  exe["GTDumper.exe (optional)"] -->|starts, shows| srv["aiohttp server :8787"]
  ui["React UI"] <-->|REST, /ws/events| srv
  srv --> sched["scheduler loops"]
  sched --> cdn["cdn_hunter"] -->|probe builds| akamai["Akamai CDN"]
  sched --> tel["telemetry"] -->|poll| gt["server_data.php, stores"]
  sched --> loc["local_watcher"] -->|read| client["Growtopia install"]
  cdn --> parsers["parsers"]
  loc --> parsers
  parsers --> db["SQLite and rendered PNGs in data/"]
  tel --> db
  db --> bot["Discord bot, webhooks"]
  push["gtdumper push (your PC)"] -->|items.dat, cache files| srv
```

## Layout

| Path | Contents |
| --- | --- |
| `backend/gtdumper/parsers/` | File formats: `items.dat`, `.rttex`, GameData, binaries, and the sprite diff and renderers |
| `backend/gtdumper/trackers/` | Background scans, client extraction, hotfix diffs, health checks and the pusher |
| `backend/gtdumper/alerts/` | Leak list, recaps, watchlists, Discord bot and webhooks |
| `backend/gtdumper/server/` | REST API, WebSocket feed and hosting of the built UI |
| `backend/gtdumper/db.py` | SQLite schema and queries |
| `backend/gtdumper/maintenance.py` | Daily backup and cleanup |
| `frontend/src/` | `App.tsx` is the shell; `views/` has one file per screen |
| `desktop/` | Rust WebView2 window that starts and stops the server |
| `data/` | Created at runtime: database, archived files, rendered images, backups |

## How a leak is found

1. `cdn_hunter` follows the official installer link to the live build ID. IDs are an upload date typed by hand plus one digit (`0171220264`, `181220260`, `1712020261`), so it also probes the known spellings of the dates around today. A few IDs follow no date at all; add those under custom buckets in the **watchers** view.
2. For each build it finds, it downloads changed sprite sheets and GameData. It also asks for the next sheet number, such as `tiles_page19`, to catch new pages.
3. `sprite_diff` compares each sheet with the local install or the last copy seen, one cell at a time (32×32 pixels for most sheets).
4. A new cell that no item in `items.dat` uses is stored as `UNRELEASED_PRE_RELEASE`.
5. `alerts/leaks.py` merges repeats, joins icons with their sheet and groups related art, sounds and renderers into probable items.

Whether a leak is released is worked out when it is read, not stored. A new `items.dat` therefore marks old leaks as released without a migration.

## File formats

- **`items.dat`**: versions 1 to 27, read to the last byte. Later versions add hit effects (25) and the tier string (27).
- **`.rttex`**: a 32-byte `RTPACK` zlib wrapper around an `RTTXTR` texture with a 124-byte header. Pixels are stored bottom-up as RGBA8888, RGB888, RGB565, RGBA4444 or RGBA5551.
- **GameData**: YAML configs, renderer XML, buffs, battle pets, localization, RmlUi screens and the SQLite chat filter.
- **Binaries**: PE, Mach-O, and the ELF library inside Android APKs.

## Where `items.dat` comes from

The game server sends `items.dat` only to a logged-in client, so there is no public URL for it. GTDumper reads it from your Growtopia install. A hosted server gets it from `python -m gtdumper push` on a PC with the game, or from the bot's `/items-upload` command.

## Database

| Table | Contents |
| --- | --- |
| `items`, `item_diffs` | Decoded items and changes between versions |
| `snapshots` | Archived captures with hashes |
| `cdn_buckets`, `cdn_assets` | Builds found on the CDN and their files |
| `sprite_diffs`, `gamedata_diffs`, `binary_reports` | Changes in art, game data and client builds |
| `telemetry_logs`, `tribute_snapshots` | Server and store history, player tribute lists |
| `events` | The feed shown in the UI and sent to webhooks |
| `watches`, `settings` | Discord watchlists, saved settings and bot cursors |

The bot reads these tables from a saved position, so a restart does not post the same find twice.

## Access

Without `INGEST_KEY` every endpoint is open, so keep the server on `127.0.0.1`. Requests from other websites are rejected by their `Origin`, and a loopback server answers only to `localhost`, `127.0.0.1` and `::1`, so a page open in your browser cannot reach it. With a key, requests that change something need `Authorization: Bearer <key>`, and the UI asks for the key the first time it is needed.
