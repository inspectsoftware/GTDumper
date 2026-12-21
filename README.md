# GTDumper v2.0 — Next-Gen Growtopia Update, Pre-Release Item & Code Intelligence Engine

> **Detect new Growtopia items BEFORE official release, hunt unannounced Ubisoft Akamai CDN buckets, decode `items.dat` v27, convert `RTPACK/RTTXTR` sheets with 32×32 pixel diffing, inspect RmlUi C++ models & feature flags, diff binaries/APKs, and stream live telemetry + Discord alerts.**

---

## Quick Start (Native Desktop GUI)

1. **Double-click `GTDumper.exe`** right in `C:\Users\iso\Desktop\GTDumper` (or run `.\run.ps1`)!
   - Opens a standalone native Windows dark-mode Desktop GUI window (Edge WebView2, no console window needed).
   - Automatically starts and stops the local intelligence backend when you open/close the window.
   - Use **`Ctrl+K`** anywhere to quick-jump across views, search all 16,580+ items, open any `.rttex` sprite sheet, or trigger a live CDN scan.
   - Use **`Alt+←` / `Alt+→`** or the top breadcrumb bar to navigate back & forward smoothly.

### Headless / CLI Mode

```powershell
$env:PYTHONPATH = "C:\Users\iso\Desktop\GTDumper\backend"
python -m gtdumper init                # Sync local install + live telemetry + Akamai CDN hunt
.\run.ps1 -WebOnly                     # Serve Web UI only at http://127.0.0.1:8787
```

---

## Key Capabilities

1. **Pre-Release Akamai CDN Bucket Hunter (`0098/0DDMMYYYY[0-9]`)**
   - Automatically tracks `growtopiagame.com/Growtopia-Installer.exe` & `Growtopia-mac.dmg` `302` redirects to resolve live Ubisoft Akamai bucket IDs.
   - Proactively probes unannounced/staging date-channel buckets (e.g. discovering `0171220260` uploaded AFTER `0171220264`) and N+1 sprite sheet pages (`tiles_page19.rttex`, `player_cosmetics5.rttex`, etc.).
2. **Pixel-Level 32×32 Pre-Release Sprite Diff & Unmapped Radar**
   - Decodes Growtopia's `RTPACK` + `RTTXTR` textures natively to PNG.
   - Compares every 32×32 (or 64×64) sprite cell against local baselines & previous CDN snapshots, cross-referencing `items.dat` v27.
   - The radar lists each leak once, keeps particle effects apart, marks leaks that shipped ("released as X, 2 days later") and groups related art into probable items with a confidence score.
   - Any brand-new cell not referenced in `items.dat` is flagged **`UNRELEASED_PRE_RELEASE`** with cropped 4× nearest-neighbor PNG previews, before/after views, and diff heatmaps!
3. **Verified `items.dat` v1–v27+ Parser & Placeholder Tracker**
   - 0-leftover binary decode of live Growtopia v5.63 `items.dat` v27 (16,580+ items, including v25 Hit FX, v27 Immortal tier tags, XML custom renderers, recipes, flags).
   - Tracks reserved `null_itemXXXXX` placeholder slots and alerts the moment any slot flips.
4. **Features & Code Changes Intelligence**
   - Semantic YAML feature-flag diffs (`FeatureEnableFlags.yaml`, `GameplayFeaturesConfig.yaml`, `AuctionSystemConfig.yaml`, `SeedDiary.yaml`, `WeatherTypes.yaml`, etc.).
   - RmlUi C++ `data-model`, expression binding & `data-event-*` hook extractor across all UI screens.
   - Static PE / ELF (`libgrowtopia.so` inside Android `.apk`) / Mach-O binary analyzer & code-change differ (packer detection, section entropy, `On*` RPC handlers, `ITEM_ID_*` constants, C++ symbols, `action|` commands, URLs).
5. **GameData Deep Intelligence**
   - Custom XML Renderers (`ItemRenderers`, `TileRenderers`, `NPCRenderers`, `WeatherRenderers`, `WorldRenderers`), `SpecialAbilitiesAndBuffs.xml`, `BattlePets.xml`, `Localization.xml` (with native Growtopia color-code rendering!), `Localization/file.db` SQLite chat filter DB, `iapFallbacks.json`, and `player_tribute.dat`.
6. **Live Telemetry & Automation**
   - Continuous polling of `growtopia1.com` & `growtopia2.com` `server_data.php` (maintenance alerts, `meta` hash rotation, and all 3 beta/staging servers: `grow-main-test`, `grow-release-test`, `grow-live-test`), online player count, World of the Day, and iOS/Android/Windows/macOS release channels.
   - Real-time WebSocket feed + Discord Rich Embed webhooks with cropped PNG sprite attachments + Markdown changelog exporter.
   - Hotfix files the running game downloads into its cache are diffed and alerted on. An alert goes to the owner when the PC pusher, telemetry or CDN hunt goes quiet, and again when it recovers.
7. **Items, Updates & Versions**
   - Item pages with animated preview, how to get it, price, leak-to-release timeline and splice tree, plus a trade unlock calendar and feature dossiers.
   - One recap per game update (page, shareable PNG, Markdown and a Discord post), and a comparison of any two archived `items.dat` versions.
   - Previews for item, tile, NPC, world and weather renderers.
8. **Storage & Backups**
   - A daily compressed database backup in `data/backups`, followed by cleanup of old CDN copies, old before/heatmap images and dense telemetry. Limits and a manual run are in the **watchers** view.

### Discord commands added with these

| Command | Does |
| --- | --- |
| `/leaks` | Leaks by state (unreleased, items, released, particles) and sheet, with page buttons |
| `/watch`, `/unwatch`, `/watches` | Personal alerts for an item, sheet or keyword; only you are pinged |
| `/compare` | Differences between two archived `items.dat` versions |
| `/recap` | The recap and image of a game update |

Item, sheet and version options autocomplete as you type.

---

## Power-User CLI Commands

```powershell
$env:PYTHONPATH = "C:\Users\iso\Desktop\GTDumper\backend"

python -m gtdumper init                                # Local sync + telemetry + CDN pre-release hunt
python -m gtdumper serve --port 8787                   # Start Web UI + API + WebSockets + Watchers
python -m gtdumper parse-items <items.dat> [--out out.json]
python -m gtdumper diff-items <old.dat> <new.dat>
python -m gtdumper rttex <sheet.rttex> [out.png]
python -m gtdumper diff-sprites <old.rttex> <new.rttex> --items-dat <items.dat>
python -m gtdumper diff-binary <old.apk|exe> <new.apk|exe>
python -m gtdumper diff-gamedata <old_dir> <new_dir>
```

See [MASTER_PLAN.md](./MASTER_PLAN.md) for the complete architecture specification.
