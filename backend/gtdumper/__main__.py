"""GTDumper CLI — Power-user command line interface & server runner."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
from pathlib import Path

from aiohttp import web

from .config import Config
from .db import Database
from .parsers.binary_diff import analyze_binary_file, diff_binaries
from .parsers.gamedata import diff_gamedata_dirs
from .parsers.items_dat import diff_items_dat, parse_items_dat
from .parsers.rttex import decode_rttex_file
from .parsers.sprite_diff import diff_rttex_sheets
from .server.app import create_app
from .trackers.items_push import push_items_forever
from .trackers.scheduler import IntelligenceHub


def cmd_serve(args: argparse.Namespace) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    cfg = Config(host=args.host, port=args.port)
    if args.gt_dir:
        cfg.gt_dir = Path(args.gt_dir)
    app = create_app(cfg, start_monitors=not args.no_monitors)
    print(f"GTDumper v2.0.0 running at http://{cfg.host}:{cfg.port}")
    if cfg.gt_dir:
        print(f"Local Growtopia detected: {cfg.gt_dir}")
    web.run_app(app, host=cfg.host, port=cfg.port, print=None)


async def _run_init(cfg: Config, days_back: int, days_forward: int) -> None:
    cfg.ensure_dirs()
    db = Database(cfg.db_path)
    hub = IntelligenceHub(cfg, db)
    try:
        print("[1/3] Syncing local Growtopia installation...")
        loc = await hub.run_local_sync()
        print(f"      items.dat v{loc.get('items_version')} ({loc.get('items_count', 0):,} items), GameData: {loc.get('gamedata_counts')}")

        print("[2/3] Polling live Growtopia telemetry (server_data.php, App Store, Installers, WotD)...")
        tel = await hub.run_telemetry_poll()
        gt1 = tel.get("server_data", {}).get("growtopia1", {})
        win = tel.get("stores", {}).get("windows", {})
        ios = tel.get("stores", {}).get("ios", {})
        det = tel.get("detail", {})
        print(f"      Server: {gt1.get('server')}:{gt1.get('port')} | Online: {det.get('online_user') or 0:,} | WotD: {det.get('wotd_name')}")
        print(f"      iOS: v{ios.get('version')} | Live CDN Bucket: {win.get('cdn_bucket')} ({win.get('last_modified')})")

        print(f"[3/3] Hunting pre-release Akamai CDN buckets & running 32x32 sprite diffs...")
        res = await hub.run_cdn_hunt(days_back=days_back, days_forward=days_forward)
        hunt = res["hunt"]
        print(f"      Probed {hunt['probed_count']} candidate IDs -> Discovered {hunt['discovered_count']} live bucket(s):")
        for b in hunt["discovered"]:
            print(f"        - {b['bucket_id']} [{b['status']}] LM={b['anchor_last_modified']}")
        for rep in res["asset_reports"]:
            unrel = [c for c in rep["new_sprite_diffs"] if c["classification"] == "UNRELEASED_PRE_RELEASE"]
            print(
                f"      Bucket {rep['bucket_id']}: {rep['live_assets_found']} assets found, "
                f"{len(rep['new_sprite_diffs'])} sprite diffs ({len(unrel)} UNRELEASED PRE-RELEASE!), "
                f"{len(rep['new_gamedata_diffs'])} GameData diffs"
            )
    finally:
        db.close()


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="gtdumper",
        description="GTDumper — Next-Gen Growtopia Update Tracker, Pre-Release Item Detector & Code Intelligence",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_serve = sub.add_parser("serve", help="Run the GTDumper Web Command Center & live monitors")
    p_serve.add_argument("--host", default="127.0.0.1")
    p_serve.add_argument("--port", type=int, default=8787)
    p_serve.add_argument("--gt-dir", default="")
    p_serve.add_argument("--no-monitors", action="store_true")

    sub.add_parser("push", help="Watch the local items.dat and push every new version to PUSH_URL")

    p_night = sub.add_parser("night-check", help="Log Growtopia in once, push what it downloads, hibernate if the PC was woken for it")
    p_night.add_argument("--even-if-in-use", action="store_true", help="Run now although someone is using the PC")

    p_init = sub.add_parser("init", help="Bootstrap DB with local install + live telemetry + CDN pre-release hunt")
    p_init.add_argument("--days-back", type=int, default=2)
    p_init.add_argument("--days-forward", type=int, default=1)

    p_items = sub.add_parser("parse-items", help="Decode an items.dat (v1..v27+) file")
    p_items.add_argument("path")
    p_items.add_argument("--out", default="", help="Optional JSON output path")

    p_ditems = sub.add_parser("diff-items", help="Diff two items.dat files")
    p_ditems.add_argument("old")
    p_ditems.add_argument("new")

    p_rttex = sub.add_parser("rttex", help="Convert an .rttex file to PNG")
    p_rttex.add_argument("input")
    p_rttex.add_argument("output", nargs="?", default="")

    p_dspr = sub.add_parser("diff-sprites", help="Pixel-diff two .rttex sprite sheets & detect unreleased items")
    p_dspr.add_argument("old")
    p_dspr.add_argument("new")
    p_dspr.add_argument("--items-dat", default="")

    p_dbin = sub.add_parser("diff-binary", help="Analyze & diff two Growtopia binaries/APKs")
    p_dbin.add_argument("old")
    p_dbin.add_argument("new")

    p_dgd = sub.add_parser("diff-gamedata", help="Semantic diff of two GameData directories")
    p_dgd.add_argument("old_dir")
    p_dgd.add_argument("new_dir")

    args = parser.parse_args(argv)
    cfg = Config()

    if args.cmd == "serve":
        cmd_serve(args)
    elif args.cmd in ("push", "night-check"):
        if not (cfg.push_url and cfg.ingest_key and cfg.gt_dir):
            sys.exit(f"{args.cmd} needs PUSH_URL and INGEST_KEY in .env and a local Growtopia install")
        if args.cmd == "night-check" and sys.platform != "win32":
            sys.exit("night-check only works on Windows")
        cfg.ensure_dirs()
        logging.basicConfig(
            filename=cfg.data_dir / "push.log", level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s"
        )
        if args.cmd == "night-check":
            from .trackers.night_check import run_night_check

            sys.exit(0 if run_night_check(cfg, cfg.gt_dir, args.even_if_in_use) else 1)
        asyncio.run(push_items_forever(cfg, cfg.gt_dir / "cache" / "items.dat"))
    elif args.cmd == "init":
        asyncio.run(_run_init(cfg, args.days_back, args.days_forward))
    elif args.cmd == "parse-items":
        bundle = parse_items_dat(args.path)
        print(
            f"items.dat v{bundle.version}: {bundle.item_count:,} items | "
            f"size={bundle.file_size:,}B | leftover={bundle.leftover_bytes}B | "
            f"null_slots={len(bundle.null_placeholders())} | sha256={bundle.sha256[:16]}"
        )
        if args.out:
            Path(args.out).write_text(
                json.dumps([it.to_full_dict() for it in bundle.items], indent=2), encoding="utf-8"
            )
            print(f"Wrote JSON -> {args.out}")
    elif args.cmd == "diff-items":
        d = diff_items_dat(parse_items_dat(args.old), parse_items_dat(args.new))
        print(json.dumps(d["summary"], indent=2))
    elif args.cmd == "rttex":
        img, info = decode_rttex_file(args.input)
        out = Path(args.output) if args.output else Path(args.input).with_suffix(".png")
        img.save(out, "PNG")
        print(f"Decoded {args.input} ({info.width}x{info.height}, fmt={info.gl_format}) -> {out}")
    elif args.cmd == "diff-sprites":
        cfg.ensure_dirs()
        bundle = parse_items_dat(args.items_dat) if args.items_dat else None
        res = diff_rttex_sheets(
            Path(args.new).name,
            Path(args.old).read_bytes(),
            Path(args.new).read_bytes(),
            cfg.renders_dir,
            items_bundle=bundle,
        )
        print(json.dumps({k: v for k, v in res.items() if k != "changes"}, indent=2))
        print(f"Detected {res['total_changes']} changed cells.")
    elif args.cmd == "diff-binary":
        r1 = analyze_binary_file(args.old)
        r2 = analyze_binary_file(args.new)
        print(json.dumps(diff_binaries(r1, r2)["summary"], indent=2))
    elif args.cmd == "diff-gamedata":
        print(json.dumps(diff_gamedata_dirs(Path(args.old_dir), Path(args.new_dir))["summary"], indent=2))


if __name__ == "__main__":
    main(sys.argv[1:])
