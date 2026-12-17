# GTDumper — Master Plan & Technical Architecture

> **Next-Gen Growtopia Update Tracker, Pre-Release Item Detector & Feature/Code Intelligence Platform**

---

## 1. Mission & Core Capabilities

**GTDumper** is an autonomous, full-stack Growtopia intelligence engine built to detect **new items before official release**, track **every client/CDN/server update in real time**, and perform **deep semantic feature & code-change analysis** across every surface of the Growtopia ecosystem.

### Ground-Truth Engineering (Verified against Live Growtopia v5.63 / `items.dat` v27)
Every parser, endpoint, and scanner in GTDumper is verified directly against live production Growtopia v5.63 assets rather than outdated legacy assumptions:
- **`items.dat` Version 27** (`16,580+` items, exact 0-leftover binary parse through v25 hit-FX name/duration, v26 flag, and v27 tier string e.g. `"6"` = Immortal tier, plus `null_itemXXXXX` placeholder slot detection).
- **Proton SDK `RTPACK` + `RTTXTR` Textures** (32-byte `RTPACK` zlib wrapper + 124-byte `RTTXTR` header + OpenGL bottom-up RGBA8888/RGB888/RGB565/RGBA4444/RGBA5551 pixel decoding to crisp PNGs).
- **Ubisoft Akamai CDN Architecture (`ubistatic-a.akamaihd.net/0098/<CDN_ID>/`)**:
  - Official installers redirect from `https://growtopiagame.com/Growtopia-Installer.exe` and `https://growtopiagame.com/Growtopia-mac.dmg` via `302` to `https://ubistatic-a.akamaihd.net/0098/<CDN_ID>/GrowtopiaInstaller.exe` and `Growtopia.dmg`.
  - `<CDN_ID>` follows Ubisoft's date-stamped channel schema **`0` + `DDMMYYYY` + `<channel_digit>`** (e.g. `0171220264`, `0171220260`), allowing **proactive discovery of newly uploaded staging / hotfix / pre-release CDN buckets BEFORE `growtopiagame.com` or `server_data.php` points players to them**.
  - Live cache assets sit under `cache/game/*.rttex`, `cache/GameData/**/*`, `cache/interface/**/*`, and `cache/audio/**/*`.
- **GameData & RmlUi Surface (`538+` files)**:
  - `GameData/Configs/*.yaml` (`FeatureEnableFlags.yaml`, `GameplayFeaturesConfig.yaml`, `AuctionSystemConfig.yaml`, `DungeonLeaderboardRewards.yaml`, `Hints.yaml`, `QuestlineRefresher.yaml`, `SeedDiary.yaml`, `WeatherTypes.yaml`, `Notifications.yaml`).
  - `GameData/ItemRenderers/*.xml`, `TileRenderers/*.xml`, `NPCRenderers/*.xml`, `WeatherRenderers/*.xml`, `WorldRenderers/*.xml` (sprite sheet frames, state machines, transitions, actions, particles, sounds).
  - `GameData/SpecialAbilitiesAndBuffs/SpecialAbilitiesAndBuffs.xml` & `GameData/BattlePets/BattlePets.xml`.
  - `GameData/Localization/Localization.xml` (Growtopia color-coded UI/event/feature strings) & `GameData/Localization/file.db` (SQLite chat-filter database with 12,300+ rules).
  - `GameData/UI/**/*.rml` & `.rcss` (RmlUi screens exposing C++ `data-model` bindings, properties, `data-event-*` handlers, and `Localize('[...]')` keys).
  - `interface/iapFallbacks.json` & `interface/currencies.json` (upcoming store packs, pricing tiers, Royal Grow Pass, Voucher Dayz bundles).
  - `cache/player_tribute.dat` (Hall of Fame / Tribute / Epic Player roster).
- **Live Infrastructure & Store Channels**:
  - `https://www.growtopia1.com/growtopia/server_data.php` & `growtopia2.com` (`server`, `port`, `loginurl`, `maint` flips, `meta` rotation, and **staging/beta servers**: `beta_server` = `grow-main-test`, `beta2_server` = `grow-release-test`, `beta3_server` = `grow-live-test`).
  - `https://www.growtopiagame.com/detail` (real-time online player count + World of the Day map image).
  - Apple iTunes Lookup API (`id=590495115`) & Google Play metadata (`com.rtsoft.growtopia`).
  - Windows `Growtopia.exe` (PE + `.xps` XProtect packer detection), macOS Mach-O (`Growtopia.dmg`), and Android APK (`libgrowtopia.so` ARM64 ELF) binary diffing.

---

## 2. How Pre-Release Item Detection Works (Multi-Layer Pipeline)

Instead of waiting for an official patch announcement or a final `items.dat` update, GTDumper runs **six independent early-warning detectors** simultaneously:

1. **Pre-Release Akamai CDN Bucket Hunter**:
   - Continuously resolves the active CDN Content ID from `growtopiagame.com/Growtopia-Installer.exe` (`302 Location`).
   - Probes candidate upcoming/parallel bucket IDs (`0 + DDMMYYYY + 0..9` across `[today - 3d .. today + 3d]`, plus sequential offsets & custom watchlists) using lightweight async `HEAD` checks against known anchor files (`cache/GameData/Configs/FeatureEnableFlags.yaml`, `cache/game/tiles_page18.rttex`, `GrowtopiaInstaller.exe`).
   - Whenever a **new or unannounced CDN bucket** responds `200 OK` (or an existing bucket's `Last-Modified` / `Content-Length` / `ETag` mutates), GTDumper automatically snapshots and diffs it.

2. **Pixel-Level Sprite Sheet Diff & Unmapped Cell Radar**:
   - Monitors every high-churn sprite sheet (`tiles_page1..25`, `player_cosmetics1..10`, `player_feet1..25`, `player_hair1..25`, `player_handitem1..25`, `player_longhanditem1..10`, `player_hat1..25`, `player_mask1..25`, `player_neck1..25`, `player_pants1..25`, `player_shirt1..25`, `player_wings1..25`, `player_chestitem1..10`, `particles1..25`, `particles_large1..25`, `interface/large/*`, `p_*.rttex`) — including **probing N+1 sheet numbers** (e.g. `tiles_page19.rttex`, `player_cosmetics5.rttex`) to catch brand-new pages the second Ubisoft uploads them!
   - Decodes old vs new `.rttex` sheets into RGBA matrices and compares every **32×32 tile cell** (with smart non-transparent bounding-box & pixel-delta analysis).
   - Cross-references every changed/added `(sheet, tx, ty)` cell against the current `items.dat`:
     - **NEW CELL + NOT IN `items.dat`** -> Tagged **`UNRELEASED_PRE_RELEASE`** (highest priority leak alert!) with cropped 4× nearest-neighbor PNG preview + diff heatmap!
     - **EXISTING CELL CHANGED** -> Tagged **`SPRITE_MODIFIED`** with side-by-side before/after PNGs.
     - **UNMAPPED CELL AUDIT** -> Even on a single snapshot, scans every sprite sheet for non-empty cells that no `items.dat` entry references yet (uncovering hidden/unreleased assets already sitting in the client!).

3. **`items.dat` v27 Placeholder & Structural Mutation Detector**:
   - Tracks all `null_itemXXXXX` reserved placeholder IDs; flags the instant a placeholder flips to a real name, texture, or renderer.
   - Performs deep field-by-field diffs across all 45+ binary fields (name, rarity, actionType, clothingType, editableType/flags, texture coords, growTime, breakHits, hitFX/v25, Immortal/collection tier v27, custom XML renderer, recipe, description).
   - Detects newly appended item IDs and seed/block pairs.

4. **Custom Renderer & Particle Leak Detector (`GameData/*Renderers/*.xml`)**:
   - Detects newly uploaded `ItemRenderers`, `TileRenderers`, `NPCRenderers`, `WeatherRenderers`, and `WorldRenderers` XML files on CDN or in client drops — extracting exact item/NPC/weather names, sprite sheet frame coordinates, state machines, animation actions, particles, and sound effects even before `items.dat` exposes them.

5. **Feature, Localization & IAP Leak Detector**:
   - Diffs `Localization.xml` (catching new event titles, quest descriptions, item/feature announcements), `FeatureEnableFlags.yaml` / `GameplayFeaturesConfig.yaml` (catching dark-launched feature flags), `SpecialAbilitiesAndBuffs.xml`, `BattlePets.xml`, `iapFallbacks.json` (upcoming store bundles/prices), and `UI/**/*.rml` (new RmlUi screens & C++ `data-model`s!).

6. **Binary & Code-Change Intelligence Engine**:
   - Inspects Windows PE (`Growtopia.exe`), Android APK (`libgrowtopia.so` ELF), and macOS Mach-O binaries: headers, section tables, entropy/packer signatures (`.xps`), imports/exports, demangled C++ symbols, `On*` NetMessage/Variant RPC handlers, `ITEM_ID_*` constants, `STR_*` localization references, URLs, and protocol strings — diffing any two builds to expose engine/feature code changes.

---

## 3. System Architecture

```
C:\Users\iso\Desktop\GTDumper\
├── MASTER_PLAN.md                 # This master architecture specification
├── run.ps1 / start.bat            # One-click launch scripts
├── backend/
│   └── gtdumper/
│       ├── __init__.py
│       ├── __main__.py            # CLI entry point (init, serve, scan-cdn, diff-*, etc.)
│       ├── config.py              # Paths, polling intervals, CDN seeds, webhook settings
│       ├── db.py                  # SQLite (WAL) schema, migrations, typed query repository
│       ├── parsers/
│       │   ├── items_dat.py       # Verified items.dat v1..v27+ decoder, serializer & differ
│       │   ├── rttex.py           # Verified RTPACK+RTTXTR -> RGBA/PNG decoder & cropper
│       │   ├── sprite_diff.py     # 32x32 grid pixel differ, unmapped-cell radar, heatmap PNGs
│       │   ├── gamedata.py        # Semantic XML/YAML/SQLite/JSON/RmlUi parsers & differs
│       │   ├── tribute.py         # player_tribute.dat parser & differ
│       │   └── binary_diff.py     # PE / ELF / Mach-O / APK code, symbol & string differ
│       ├── trackers/
│       │   ├── telemetry.py       # server_data.php (gt1/gt2 + beta), /detail, App Store, Play, Installers
│       │   ├── cdn_hunter.py      # Akamai 0098/<ID> bucket discovery, N+1 sheet prober & sync
│       │   ├── local_watcher.py   # Local %LOCALAPPDATA%\Growtopia snapshot & live change watcher
│       │   └── scheduler.py       # Async background orchestration & live event emission
│       ├── alerts/
│       │   └── webhooks.py        # Discord rich-embed (with PNG sprite attachments) + generic webhooks
│       └── server/
│           ├── app.py             # aiohttp REST API + WebSocket hub + static frontend host
│           └── routes.py          # All API endpoints, file upload diff studio, PNG sprite streaming
├── frontend/                      # React 19 + TypeScript + Vite + Tailwind CSS Command Center
│   ├── package.json
│   ├── vite.config.ts
│   └── src/
│       ├── App.tsx                # Shell, navigation, live WS toast & status bar
│       ├── api/client.ts          # Typed REST + auto-reconnecting WebSocket client
│       ├── utils/gtColor.tsx      # Native Growtopia `2color`` text renderer
│       └── views/
│           ├── OverviewView.tsx       # Command Center, live telemetry, WotD, beta servers, stream
│           ├── PreReleaseView.tsx     # Leak Radar: CDN buckets, unreleased sprites, null_items
│           ├── ItemsView.tsx          # 16,580+ item explorer, sprite previews, v27 inspector, diffs
│           ├── SpritesView.tsx        # Interactive RTTEX sheet viewer + unmapped grid + diff inspector
│           ├── FeaturesCodeView.tsx   # Feature flags, RmlUi C++ models/hooks, binary/APK code diff
│           ├── GameDataView.tsx       # Renderers, Buffs, BattlePets, Localization, IAP, Tribute
│           ├── TelemetryView.tsx      # Server history, player count chart, store versions, WotD
│           ├── DiffStudioView.tsx     # Upload & diff any items.dat, RTTEX, GameData, or binary
│           └── AutomationView.tsx     # Watcher controls, Discord webhooks, changelog exports
└── data/                          # Runtime persistent state (gitignored)
    ├── gtdumper.db                # SQLite WAL intelligence database
    ├── snapshots/                 # Archived items.dat, CDN sheets, GameData snapshots
    └── renders/                   # Cached decoded PNG sheets, cropped icons & diff heatmaps
```

---

## 4. Database Schema (SQLite WAL)

| Table | Purpose |
|---|---|
| `snapshots` | Indexed captures (`local_install`, `cdn_bucket`, `items_dat`, `binary`, `manual`) with metadata & hashes |
| `items` | Latest & historical decoded `items.dat` v27 records (all 45+ fields indexed by ID, name, texture, tier, renderer) |
| `item_diffs` | Field-by-field change history (`ADDED`, `REMOVED`, `UN_NULLED`, `RENAMED`, `MODIFIED`) between snapshots |
| `cdn_buckets` | Discovered Akamai `0098/<ID>` buckets (`LIVE`, `STAGING`, `HISTORICAL`), timestamps, asset counts |
| `cdn_assets` | Per-bucket tracked files (path, ETag, `Last-Modified`, `Content-Length`, SHA-256, local cached path) |
| `sprite_diffs` | Detected cell-level sprite changes (`UNRELEASED_PRE_RELEASE`, `NEW_SPRITE`, `MODIFIED_SPRITE`, `UNMAPPED_HIDDEN`) with cropped PNG & heatmap paths |
| `gamedata_diffs` | Semantic diffs across Configs, Renderers, Buffs, BattlePets, Localization, Chat Filter, RmlUi, IAP, Audio, Shaders |
| `code_features` | Extracted RmlUi models/events, feature flags, and binary/APK symbols, `On*` RPCs, `ITEM_ID_*` constants |
| `telemetry_logs` | Time-series snapshots of `server_data.php`, beta servers, maintenance status, online count, WotD, App Store/Play/Installer versions |
| `tribute_snapshots` | `player_tribute.dat` rosters & diffs |
| `events` | Unified live intelligence feed (`LEAK`, `CRITICAL`, `FEATURE`, `UPDATE`, `INFO`) streamed via WebSocket & webhooks |
| `settings` | Persisted watcher intervals, webhook URLs, alert filters, custom CDN probe patterns |

---

## 5. Verification & Proof-of-Power Plan

1. **Real Data Bootstrap**: Automatically ingest the installed `%LOCALAPPDATA%\Growtopia` (Nov 26, 2026 baseline — `items.dat` v27 with 16,580 items + 538 GameData files + sprite sheets) AND live Akamai CDN (`0171220264` & `0171220260`, Dec 17, 2026!) + live `server_data.php` + live iOS App Store v5.63 + live `/detail` WotD!
2. **Live Pre-Release Sprite Diff Proof**: Execute pixel-level sprite diffing between the local Nov 26 `tiles_page18.rttex` (18,729 B) and live Dec 17 CDN `tiles_page18.rttex` (27,322 B) — proving real unreleased/newly-added item sprites are automatically detected, cropped, rendered, and flagged before `items.dat` updates!
3. **Full Backend & Parser Verification**: Automated pytest/verification suite covering `items.dat` v27 (0 leftover bytes across 16,580 items), `RTPACK+RTTXTR` PNG decoding, sprite diffing, GameData XML/YAML/RmlUi/SQLite/IAP parsing, `player_tribute.dat`, PE/ELF/Mach-O binary analyzer, CDN hunter, REST API, and WebSocket streaming.
4. **Full Frontend Production Build & Live End-to-End Test**: Build React + TypeScript + Tailwind production bundle cleanly (`tsc` + `vite build`), start the integrated server, verify every API endpoint and rendered view against live ingested data.
