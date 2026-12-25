# GTDumper

GTDumper watches Growtopia for new content and shows you what changed, often before it is announced. It compares sprite sheets, `items.dat`, game data and client builds, then reports the differences in a local web UI and, if you want, in Discord.

![Overview: event feed and unreleased sprites](docs/images/overview.png)

| Leak radar | Sprite sheets | Items |
| --- | --- | --- |
| ![Leak radar](docs/images/radar.png) | ![Sprite sheet viewer](docs/images/sprites.png) | ![Item browser](docs/images/items.png) |

## What it does

- **Finds unreleased sprites.** Compares each sprite sheet cell by cell and flags new art that no item in `items.dat` uses yet. Related art is grouped into probable items, and a leak is marked as released once its item ships.
- **Watches the CDN.** Looks for new Growtopia builds on the public download servers, including ones the official site does not link to yet.
- **Reads `items.dat`** (versions 1 to 27): search every item, compare two versions, and see reserved `null_item` slots get filled.
- **Tracks game data.** Diffs feature flags, item, tile and weather renderers, localization, store packs and UI screens.
- **Compares client builds** for Windows, macOS and Android: new strings, symbols, RPC handlers and item constants.
- **Follows the live game.** Server status, maintenance, players online, World of the Day and store versions.
- **Renders items.** Animated previews, punch effects, weather machines and avatars wearing any combination of items.
- **Sums up each update** in a recap you can share as an image or Markdown.

## Quick start

You need [Python](https://www.python.org/) 3.13 or newer and [Bun](https://bun.sh/) to build the UI. Commands are for PowerShell on Windows.

```powershell
git clone https://github.com/inspectsoftware/uncoverbot.git
cd uncoverbot

python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r backend/requirements.txt

cd frontend
bun install
bun run build
cd ..

$env:PYTHONPATH = "backend"
python -m gtdumper init
python -m gtdumper serve
```

Open <http://127.0.0.1:8787>. `init` does the first scan and takes a minute or two. After that, `serve` keeps scanning in the background.

On macOS or Linux, activate with `source .venv/bin/activate` and use `export PYTHONPATH=backend`.

**Install Growtopia on the same machine for the best results.** GTDumper reads your installed copy as the baseline to compare against. Without it, there is no `items.dat` and few sprite sheets to check, so few leaks are found. The folder is detected automatically; set `GTDUMPER_GT_DIR` if yours is elsewhere.

The first scan only sets the baseline. New finds appear as the game changes.

### Desktop app (Windows, optional)

A small window around the same UI that starts and stops the server for you. It needs [Rust](https://rustup.rs/), and Python with the packages above on your `PATH`.

```powershell
cd desktop
cargo build --release
cd ..
Copy-Item desktop\target\release\GTDumper.exe .
.\run.ps1
```

`.\run.ps1 -WebOnly` runs the web UI without the window.

### Keyboard

| Key | Action |
| --- | --- |
| `1` to `9`, `0` | Switch view |
| `Ctrl+K` | Search items, sheets and commands |
| `F2` / `F3` / `F4` / `F5` | CDN hunt / full sweep / telemetry / local sync |
| `Alt+←` / `Alt+→` | Back / forward |

## Command line

Set `PYTHONPATH` to `backend` first, as above.

| Command | Does |
| --- | --- |
| `python -m gtdumper init` | Sync the local install, poll the servers and scan the CDN once |
| `python -m gtdumper serve --port 8787` | Run the web UI, API and background scans |
| `python -m gtdumper parse-items items.dat --out items.json` | Decode `items.dat` to JSON |
| `python -m gtdumper diff-items old.dat new.dat` | Summarize what changed between two versions |
| `python -m gtdumper rttex sheet.rttex out.png` | Convert a sprite sheet to PNG |
| `python -m gtdumper diff-sprites old.rttex new.rttex --items-dat items.dat` | Compare two sprite sheets |
| `python -m gtdumper diff-binary old.apk new.apk` | Compare two client builds |
| `python -m gtdumper diff-gamedata old_dir new_dir` | Compare two `GameData` folders |
| `python -m gtdumper push` | Send your local `items.dat` and cache changes to a hosted server |
| `python -m gtdumper night-check` | Windows: log Growtopia in once, push the new files, and hibernate again if a scheduled task woke the PC |

## Discord bot

1. Create an application with a bot in the [Discord Developer Portal](https://discord.com/developers/applications).
2. Invite it with the `bot` and `applications.commands` scopes. Give it permission to view channels, send messages, embed links, attach files and mention everyone. `/roles` also needs Manage Roles.
3. Create a category with these text channels: `item-leaks`, `sprites`, `code-diffs`, `gamedata`, `items-info`, `servers-status`. Posts for a missing channel go to `items-info`.
4. Copy `.env.example` to `.env`, fill in `DISCORD_BOT_TOKEN` and `DISCORD_CATEGORY_ID`, and restart `serve`.

> [!WARNING]
> High-priority alerts mention `@everyone`. Leave out the Mention Everyone permission if you don't want that.

Run only one server per bot token, or every find is posted twice. Images carry the Growtopia Uncovered watermark and Discord invite; change both in [`watermark.py`](backend/gtdumper/parsers/watermark.py).

| Commands | For |
| --- | --- |
| `/leaks`, `/priority`, `/buckets`, `/hunt` | Current leaks, top finds, CDN builds, scan now |
| `/item`, `/showitem`, `/animate`, `/wear`, `/sound` | Look up and preview items |
| `/howtoget`, `/recipe`, `/unlocks`, `/lifecycle` | How to get an item, splicing, trade unlocks, history |
| `/sheet`, `/sprite`, `/showcase` | Sprite sheets and cells |
| `/recap`, `/compare`, `/dossiers` | Updates, `items.dat` versions, upcoming features |
| `/watch`, `/unwatch`, `/watches` | Personal alerts for an item, sheet or keyword |
| `/status`, `/roles`, `/items-upload` | Server status, ping roles, load a newer `items.dat` |

For plain alerts without a bot, add a Discord or JSON webhook in the **watchers** view.

## Hosting it

The `Dockerfile` builds the UI and server. Keep `/app/data` on a volume.

```bash
docker build -t gtdumper .
docker run -d -p 8787:8787 -v gtdumper-data:/app/data -e INGEST_KEY=your-long-random-secret gtdumper
```

> [!IMPORTANT]
> Always set `INGEST_KEY` on a server others can reach. Without it, anyone can change settings, start scans and upload files. With it, visitors can only read.

A server has no Growtopia install, so it cannot get `items.dat` by itself. On a PC with the game, set `PUSH_URL` to your server's address and `INGEST_KEY` to the same secret in `.env`, then run `python -m gtdumper push`.

All settings are described in [`.env.example`](.env.example). Scan intervals, webhooks, backups and cleanup are in the **watchers** view.

## Development

Run `python -m gtdumper serve`, then `bun run dev` in `frontend/` for a UI with hot reload on port 5173.

Each test is a script:

```powershell
python backend/tests/test_leaks.py
```

`test_core.py` and `test_item_animator.py` need a Growtopia install. `test_core.py` also uses the live servers, needs a finished `init`, and fails when there are no unreleased sprites to find.

[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) explains how the parts fit together. Bug reports and pull requests are welcome.

## License

The code is under the [MIT License](LICENSE). Growtopia artwork, including the art in the screenshots, is not covered by it.

## Disclaimer

This is an unofficial fan project. It is not affiliated with or endorsed by Ubisoft or Growtopia. Growtopia and its artwork belong to their owners. Unreleased content can change or never ship.
