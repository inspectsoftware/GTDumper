"""Semantic GameData, RmlUi, Localization, Renderer, Buffs, BattlePets & IAP parsers/differs."""

from __future__ import annotations

import difflib
import hashlib
import json
import re
import sqlite3
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import yaml

from .item_animator import _parse_int_pair, _parse_tex_size, _parse_xml_lenient

# Regex patterns for RmlUi C++ feature & code-binding extraction
RE_DATA_MODEL = re.compile(r'data-model\s*=\s*"([^"]+)"')
RE_DATA_EVENT = re.compile(r'data-event-([a-zA-Z0-9_-]+)\s*=\s*"([^"]+)"')
RE_DATA_BIND = re.compile(r'\{\{([^}]+)\}\}')
RE_LOCALIZE = re.compile(r"Localize\(\s*['\"]([^'\"]+)['\"]\s*\)")
RE_DATA_IF = re.compile(r'data-(?:if|for|value|class-[a-zA-Z0-9_-]+|attr-[a-zA-Z0-9_-]+)\s*=\s*"([^"]+)"')
RE_TITLE = re.compile(r"<title>([^<]+)</title>", re.IGNORECASE)
RE_LINK = re.compile(r'<link[^>]+href\s*=\s*"([^"]+)"', re.IGNORECASE)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def parse_yaml_config(path: Path) -> dict[str, Any]:
    raw = path.read_text(encoding="utf-8", errors="replace")
    try:
        parsed = yaml.safe_load(raw)
    except Exception:
        parsed = None
    return {
        "name": path.name,
        "sha256": hashlib.sha256(raw.encode("utf-8")).hexdigest(),
        "size": len(raw),
        "raw": raw,
        "data": parsed,
    }


def renderer_cells(root: ET.Element) -> list[list[Any]]:
    """Every `[file, x, y, width, height]` pixel rectangle a renderer draws, animation frames included."""
    cells: list[list[Any]] = []
    sprites: dict[str, tuple[str, int, int]] = {}

    def add(sprite: str, frame: str | None) -> None:
        file, width, height = sprites[sprite]
        x, y = _parse_int_pair(frame, (0, 0))
        cell = [file, x * width, y * height, width, height]
        if cell not in cells:
            cells.append(cell)

    for sp in root.iter("Sprite"):
        name, file = sp.attrib.get("name", ""), sp.attrib.get("fileName", "")
        if name and file and (sp.attrib.get("textureSize") or sp.attrib.get("frame")):
            width, height = _parse_tex_size(sp.attrib.get("textureSize"))
            sprites[name] = (file, width, height)
            add(name, sp.attrib.get("frame"))
    for anim in root.iter("SpriteAnimation"):
        if anim.attrib.get("sprite") in sprites:
            for frame in anim.findall("Frame"):
                add(anim.attrib["sprite"], frame.text)
    return cells


RENDERER_CATEGORIES = ("ItemRenderers", "TileRenderers", "NPCRenderers", "WeatherRenderers", "WorldRenderers")


def parse_renderer_xml(path: Path, category: str = "ItemRenderers") -> dict[str, Any]:
    """Parse any Growtopia *Renderer XML (Item, Tile, NPC, Weather, World)."""
    raw = path.read_text(encoding="utf-8", errors="replace")
    sprites: list[dict[str, Any]] = []
    state_machines: list[dict[str, Any]] = []
    actions: set[str] = set()
    sounds: set[str] = set()
    animations: list[str] = []
    cells: list[list[Any]] = []
    root_tag = ""

    try:
        root = _parse_xml_lenient(raw)
        root_tag = root.tag
        cells = renderer_cells(root)
        for sp in root.iter("Sprite"):
            sprites.append({
                "name": sp.attrib.get("name", ""),
                "file": sp.attrib.get("fileName", ""),
                "texture_size": sp.attrib.get("textureSize", "32"),
                "frame": sp.attrib.get("frame", ""),
            })
        for sm in root.iter("StateMachine"):
            states = [st.attrib.get("name", "") for st in sm.iter("State") if st.attrib.get("name")]
            state_machines.append({
                "name": sm.attrib.get("name", ""),
                "states": states,
            })
        for act in root.iter("IsAction"):
            if act.text and act.text.strip():
                actions.add(act.text.strip())
        for anim in root.iter("Animation"):
            if anim.attrib.get("name"):
                animations.append(anim.attrib["name"])
        for elem in root.iter():
            for attr_val in elem.attrib.values():
                if ".wav" in attr_val.lower() or ".ogg" in attr_val.lower():
                    sounds.add(attr_val)
            if elem.text and (".wav" in elem.text.lower() or ".ogg" in elem.text.lower()):
                sounds.add(elem.text.strip())
    except ET.ParseError:
        pass

    return {
        "name": path.stem,
        "filename": path.name,
        "category": category,
        "root_tag": root_tag,
        "sha256": hashlib.sha256(raw.encode("utf-8")).hexdigest(),
        "size": len(raw),
        "sprites": sprites,
        "state_machines": state_machines,
        "actions": sorted(actions),
        "animations": sorted(set(animations)),
        "sounds": sorted(sounds),
        "cells": cells,
    }


def parse_special_abilities(path: Path) -> list[dict[str, Any]]:
    raw = path.read_text(encoding="utf-8", errors="replace")
    buffs: list[dict[str, Any]] = []
    try:
        root = ET.fromstring(raw)
        for node in root:
            params: dict[str, str] = {}
            for child in node:
                if child.tag == "Set" and "name" in child.attrib:
                    val = (child.text or "").strip().strip('"')
                    params[child.attrib["name"]] = val
                else:
                    params[child.tag] = (child.text or "").strip()
            buffs.append({
                "tag": node.tag,
                "type": node.attrib.get("Type", ""),
                "id": node.attrib.get("Name", node.attrib.get("Id", "")),
                "display_name": params.get("name", node.attrib.get("Name", "")),
                "description": params.get("description", params.get("buffsPopupDescription", "")),
                "icon": params.get("icon", ""),
                "params": params,
            })
    except ET.ParseError:
        pass
    return buffs


def parse_battle_pets(path: Path) -> list[dict[str, Any]]:
    raw = path.read_text(encoding="utf-8", errors="replace")
    pets: list[dict[str, Any]] = []
    try:
        root = ET.fromstring(raw)
        for node in root.iter():
            if node.tag.lower() in ("pet", "battlepet", "petdata"):
                entry: dict[str, Any] = dict(node.attrib)
                for child in node:
                    if list(child):
                        entry[child.tag] = [dict(c.attrib, _text=(c.text or "").strip()) for c in child]
                    else:
                        entry[child.tag] = (child.text or "").strip() or dict(child.attrib)
                pets.append(entry)
        if not pets:
            # Generic fallback: capture top-level children
            for child in root:
                entry = {"tag": child.tag, **child.attrib}
                for sub in child:
                    if sub.tag == "Set" and "name" in sub.attrib:
                        entry[sub.attrib["name"]] = (sub.text or "").strip().strip('"')
                    elif sub.text and sub.text.strip():
                        entry[sub.tag] = sub.text.strip()
                    elif sub.attrib:
                        entry[sub.tag] = dict(sub.attrib)
                pets.append(entry)
    except ET.ParseError:
        pass
    return pets


def parse_localization_xml(path: Path) -> dict[str, str]:
    raw = path.read_text(encoding="utf-8", errors="replace")
    # Localization.xml contains HTML entity `&nbsp;` which isn't valid XML without a DTD
    sanitized = raw.replace("&nbsp;", "&#160;")
    strings: dict[str, str] = {}
    try:
        root = ET.fromstring(sanitized)
        for s in root.iter("String"):
            sid = s.attrib.get("id", "")
            if sid:
                strings[sid] = (s.text or "").strip()
    except ET.ParseError:
        for m in re.finditer(r'<String\s+id="([^"]+)">(.*?)</String>', raw, re.DOTALL):
            strings[m.group(1)] = m.group(2).strip()
    return strings


def parse_chat_filter_db(path: Path) -> dict[str, Any]:
    """Inspect Growtopia's `Localization/file.db` SQLite chat filter database."""
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        cur = con.cursor()
        total = cur.execute('SELECT COUNT(*) FROM "words"').fetchone()[0]
        by_locale = dict(
            cur.execute('SELECT locale, COUNT(*) FROM "words" GROUP BY locale ORDER BY COUNT(*) DESC').fetchall()
        )
        by_category = dict(
            cur.execute('SELECT categories, COUNT(*) FROM "words" GROUP BY categories ORDER BY COUNT(*) DESC').fetchall()
        )
        variables = dict(cur.execute("SELECT Name, Value FROM variables").fetchall())
        return {
            "sha256": sha256_file(path),
            "total_rules": total,
            "by_locale": by_locale,
            "by_category": by_category,
            "variables": variables,
        }
    finally:
        con.close()


def parse_rml_ui_file(path: Path, base_dir: Path) -> dict[str, Any]:
    """Extract C++ data-models, event handlers, bindings & localization keys from RmlUi `.rml` files."""
    raw = path.read_text(encoding="utf-8", errors="replace")
    rel = path.relative_to(base_dir).as_posix()
    title_m = RE_TITLE.search(raw)
    models = sorted(set(RE_DATA_MODEL.findall(raw)))
    events = sorted(set(f"{evt}:{handler}" for evt, handler in RE_DATA_EVENT.findall(raw)))
    bindings = sorted(set(b.strip() for b in RE_DATA_BIND.findall(raw)))
    loc_keys = sorted(set(RE_LOCALIZE.findall(raw)))
    directives = sorted(set(RE_DATA_IF.findall(raw)))
    links = sorted(set(RE_LINK.findall(raw)))

    return {
        "path": rel,
        "name": path.stem,
        "group": path.parent.name,
        "title": title_m.group(1).strip() if title_m else path.stem,
        "sha256": hashlib.sha256(raw.encode("utf-8")).hexdigest(),
        "size": len(raw),
        "data_models": models,
        "event_handlers": events,
        "bindings": bindings,
        "localization_keys": loc_keys,
        "directives": directives[:40],
        "links": links,
    }


def parse_iap_fallbacks(path: Path) -> list[dict[str, Any]]:
    raw = path.read_text(encoding="utf-8", errors="replace")
    data = json.loads(raw)
    return data if isinstance(data, list) else [data]


def scan_gamedata_root(gt_root: Path, cache_overlay: Path | None = None) -> dict[str, Any]:
    """Scan a complete Growtopia root (merging optional `cache/` overlay) into a structured intelligence snapshot."""
    gd_base = gt_root / "GameData"
    gd_cache = (cache_overlay / "GameData") if cache_overlay else (gt_root / "cache" / "GameData")
    iface_base = gt_root / "interface"
    iface_cache = (cache_overlay / "interface") if cache_overlay else (gt_root / "cache" / "interface")

    def collect_files(base: Path, overlay: Path | None, sub: str, pattern: str = "*") -> dict[str, tuple[Path, str]]:
        found: dict[str, tuple[Path, str]] = {}
        for origin, root in (("base", base / sub), ("cache", overlay / sub if overlay else None)):
            if root is None or not root.exists():
                continue
            for p in sorted(root.rglob(pattern)):
                if p.is_file():
                    rel = p.relative_to(root).as_posix()
                    found[rel] = (p, origin)
        return found

    # 1. Configs (YAML)
    configs: dict[str, Any] = {}
    for rel, (p, origin) in collect_files(gd_base, gd_cache, "Configs", "*.yaml").items():
        cfg = parse_yaml_config(p)
        cfg["origin"] = origin
        configs[rel] = cfg

    # 2. Renderers across all 5 renderer categories
    renderers: dict[str, list[dict[str, Any]]] = {}
    for cat in RENDERER_CATEGORIES:
        entries: list[dict[str, Any]] = []
        for rel, (p, origin) in collect_files(gd_base, gd_cache, cat, "*.xml").items():
            rec = parse_renderer_xml(p, category=cat)
            rec["origin"] = origin
            entries.append(rec)
        renderers[cat] = entries

    # 3. Special Abilities & Buffs
    buffs: list[dict[str, Any]] = []
    buff_files = collect_files(gd_base, gd_cache, "SpecialAbilitiesAndBuffs", "*.xml")
    for rel, (p, _origin) in buff_files.items():
        buffs.extend(parse_special_abilities(p))

    # 4. Battle Pets
    battle_pets: list[dict[str, Any]] = []
    bp_files = collect_files(gd_base, gd_cache, "BattlePets", "*.xml")
    for rel, (p, _origin) in bp_files.items():
        battle_pets.extend(parse_battle_pets(p))

    # 5. Localization XML & SQLite Chat Filter
    localization: dict[str, str] = {}
    loc_files = collect_files(gd_base, gd_cache, "Localization", "*.xml")
    for rel, (p, _origin) in loc_files.items():
        localization.update(parse_localization_xml(p))

    chat_filter: dict[str, Any] = {}
    db_files = collect_files(gd_base, gd_cache, "Localization", "*.db")
    for rel, (p, _origin) in db_files.items():
        try:
            chat_filter = parse_chat_filter_db(p)
        except Exception:
            pass

    # 6. RmlUi Screens & C++ Data-Models
    ui_screens: list[dict[str, Any]] = []
    ui_root_base = gd_base / "UI"
    for rel, (p, origin) in collect_files(gd_base, gd_cache, "UI", "*.rml").items():
        base_ref = (gd_cache / "UI") if origin == "cache" else ui_root_base
        screen = parse_rml_ui_file(p, base_ref)
        screen["origin"] = origin
        ui_screens.append(screen)

    # 7. IAP Fallbacks & Currencies
    iap_packs: list[dict[str, Any]] = []
    for p_cand in (iface_cache / "iapFallbacks.json", iface_base / "iapFallbacks.json"):
        if p_cand.exists():
            try:
                iap_packs = parse_iap_fallbacks(p_cand)
                break
            except Exception:
                pass

    currencies: Any = None
    for p_cand in (iface_cache / "currencies.json", iface_base / "currencies.json"):
        if p_cand.exists():
            try:
                currencies = json.loads(p_cand.read_text(encoding="utf-8", errors="replace"))
                break
            except Exception:
                pass

    # 8. Inventory hashes of all GameData + Shaders + audio files for exact change tracking
    file_manifest: dict[str, dict[str, Any]] = {}
    for folder_name in ("GameData", "Shaders", "audio", "interface"):
        for origin, root in (
            ("base", gt_root / folder_name),
            ("cache", (cache_overlay / folder_name) if cache_overlay else (gt_root / "cache" / folder_name)),
        ):
            if root is None or not root.exists():
                continue
            for p in root.rglob("*"):
                if p.is_file():
                    rel = f"{folder_name}/{p.relative_to(root).as_posix()}"
                    st = p.stat()
                    file_manifest[rel] = {
                        "size": st.st_size,
                        "mtime": int(st.st_mtime),
                        "origin": origin,
                    }

    return {
        "configs": configs,
        "renderers": renderers,
        "buffs": buffs,
        "battle_pets": battle_pets,
        "localization": localization,
        "chat_filter": chat_filter,
        "ui_screens": ui_screens,
        "iap_packs": iap_packs,
        "currencies": currencies,
        "manifest_count": len(file_manifest),
        "counts": {
            "configs": len(configs),
            "item_renderers": len(renderers.get("ItemRenderers", [])),
            "tile_renderers": len(renderers.get("TileRenderers", [])),
            "npc_renderers": len(renderers.get("NPCRenderers", [])),
            "weather_renderers": len(renderers.get("WeatherRenderers", [])),
            "world_renderers": len(renderers.get("WorldRenderers", [])),
            "buffs": len(buffs),
            "battle_pets": len(battle_pets),
            "localization_keys": len(localization),
            "ui_screens": len(ui_screens),
            "iap_packs": len(iap_packs),
        },
    }


def diff_yaml_objects(old_obj: Any, new_obj: Any, prefix: str = "") -> list[dict[str, Any]]:
    """Recursively diff two parsed YAML/JSON structures."""
    diffs: list[dict[str, Any]] = []
    if isinstance(old_obj, dict) and isinstance(new_obj, dict):
        for k in sorted(set(old_obj.keys()) | set(new_obj.keys()), key=str):
            path = f"{prefix}.{k}" if prefix else str(k)
            if k not in old_obj:
                diffs.append({"path": path, "type": "ADDED", "old": None, "new": new_obj[k]})
            elif k not in new_obj:
                diffs.append({"path": path, "type": "REMOVED", "old": old_obj[k], "new": None})
            elif old_obj[k] != new_obj[k]:
                diffs.extend(diff_yaml_objects(old_obj[k], new_obj[k], path))
    elif old_obj != new_obj:
        diffs.append({"path": prefix or "$", "type": "MODIFIED", "old": old_obj, "new": new_obj})
    return diffs


def diff_text_unified(old_text: str, new_text: str, filename: str, max_lines: int = 200) -> str:
    lines = list(
        difflib.unified_diff(
            old_text.splitlines(),
            new_text.splitlines(),
            fromfile=f"a/{filename}",
            tofile=f"b/{filename}",
            lineterm="",
        )
    )
    if len(lines) > max_lines:
        lines = lines[:max_lines] + [f"... ({len(lines) - max_lines} more diff lines truncated)"]
    return "\n".join(lines)


def diff_chat_filter_dbs(old_db: Path, new_db: Path, max_words: int = 120) -> dict[str, Any]:
    """Compare two Growtopia `Localization/file.db` SQLite chat filter databases word-by-word."""
    def _load(p: Path) -> dict[tuple[str, str], str]:
        con = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
        try:
            rows = con.execute('SELECT word, locale, categories FROM "words"').fetchall()
            return {(str(w), str(loc)): str(cat or "") for w, loc, cat in rows}
        finally:
            con.close()

    old_w = _load(old_db)
    new_w = _load(new_db)
    added = sorted((w, loc, new_w[(w, loc)]) for (w, loc) in new_w if (w, loc) not in old_w)
    removed = sorted((w, loc, old_w[(w, loc)]) for (w, loc) in old_w if (w, loc) not in new_w)

    lines: list[str] = [f"# Chat Filter DB Diff (+{len(added)} added / -{len(removed)} removed)"]
    for w, loc, cat in added[:max_words]:
        lines.append(f"+ [{loc}] {w}  ({cat})")
    if len(added) > max_words:
        lines.append(f"+ ... ({len(added) - max_words} more added)")
    for w, loc, cat in removed[:max_words]:
        lines.append(f"- [{loc}] {w}  ({cat})")
    if len(removed) > max_words:
        lines.append(f"- ... ({len(removed) - max_words} more removed)")

    return {
        "added_count": len(added),
        "removed_count": len(removed),
        "added": [{"word": w, "locale": loc, "category": cat} for w, loc, cat in added[:80]],
        "removed": [{"word": w, "locale": loc, "category": cat} for w, loc, cat in removed[:80]],
        "unified_diff": "\n".join(lines),
    }


def diff_gamedata_dirs(old_dir: Path, new_dir: Path) -> dict[str, Any]:
    """Compare two GameData directories and produce both file-level and semantic diffs."""
    old_files = {p.relative_to(old_dir).as_posix(): p for p in old_dir.rglob("*") if p.is_file()}
    new_files = {p.relative_to(new_dir).as_posix(): p for p in new_dir.rglob("*") if p.is_file()}

    added: list[dict[str, Any]] = []
    removed: list[dict[str, Any]] = []
    modified: list[dict[str, Any]] = []

    for rel in sorted(set(old_files) | set(new_files)):
        op = old_files.get(rel)
        np_ = new_files.get(rel)
        if op is None and np_ is not None:
            entry: dict[str, Any] = {"path": rel, "size": np_.stat().st_size, "sha256": sha256_file(np_)}
            if np_.suffix.lower() == ".xml" and "Renderers" in rel:
                entry["parsed"] = parse_renderer_xml(np_, category=rel.split("/")[0])
            elif np_.suffix.lower() == ".rml":
                entry["parsed"] = parse_rml_ui_file(np_, new_dir)
            added.append(entry)
        elif np_ is None and op is not None:
            removed.append({"path": rel, "size": op.stat().st_size, "sha256": sha256_file(op)})
        elif op is not None and np_ is not None:
            oh = sha256_file(op)
            nh = sha256_file(np_)
            if oh != nh:
                mod: dict[str, Any] = {
                    "path": rel,
                    "old_size": op.stat().st_size,
                    "new_size": np_.stat().st_size,
                    "old_sha256": oh,
                    "new_sha256": nh,
                }
                ext = np_.suffix.lower()
                if ext in (".yaml", ".yml"):
                    o_cfg = parse_yaml_config(op)
                    n_cfg = parse_yaml_config(np_)
                    mod["semantic_diff"] = diff_yaml_objects(o_cfg["data"], n_cfg["data"])
                    mod["unified_diff"] = diff_text_unified(o_cfg["raw"], n_cfg["raw"], rel)
                elif ext == ".db" and rel.lower().endswith("file.db"):
                    try:
                        cf_diff = diff_chat_filter_dbs(op, np_)
                        mod["chat_filter_diff"] = cf_diff
                        mod["unified_diff"] = cf_diff["unified_diff"]
                    except Exception:
                        pass
                elif ext in (".xml", ".rml", ".rcss", ".json", ".txt", ".glsl", ".hlsl", ".vert", ".frag"):
                    ot = op.read_text(encoding="utf-8", errors="replace")
                    nt = np_.read_text(encoding="utf-8", errors="replace")
                    mod["unified_diff"] = diff_text_unified(ot, nt, rel)
                    if ext == ".xml" and rel.endswith("Localization.xml"):
                        ol = parse_localization_xml(op)
                        nl = parse_localization_xml(np_)
                        mod["localization_diff"] = {
                            "added": {k: nl[k] for k in nl if k not in ol},
                            "removed": {k: ol[k] for k in ol if k not in nl},
                            "changed": {k: {"old": ol[k], "new": nl[k]} for k in nl if k in ol and ol[k] != nl[k]},
                        }
                modified.append(mod)

    return {
        "summary": {
            "added": len(added),
            "removed": len(removed),
            "modified": len(modified),
            "total_old": len(old_files),
            "total_new": len(new_files),
        },
        "added": added,
        "removed": removed,
        "modified": modified,
    }
