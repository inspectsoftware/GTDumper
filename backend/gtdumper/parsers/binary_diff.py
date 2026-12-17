"""Binary & Code-Change Intelligence Analyzer for Growtopia Clients (PE / ELF / Mach-O / APK).

Extracts structural binary metadata, section entropy & packer signatures (e.g. Ubisoft's
`.xps0/.xps1/.xps2` XProtect packer on Windows `Growtopia.exe`), ELF/Mach-O symbols,
`On*` Variant RPC handlers, `ITEM_ID_*` constants, `GameData/` references, `action|` handlers,
URLs, and produces structured build-to-build code diffs.
"""

from __future__ import annotations

import hashlib
import math
import re
import struct
import zipfile
from collections import Counter
from pathlib import Path
from typing import Any

RE_ON_RPC = re.compile(rb"\bOn[A-Z][A-Za-z0-9_]{3,60}\b")
RE_ITEM_ID = re.compile(rb"\bITEM_ID_[A-Z0-9_]{2,64}\b")
RE_STR_KEY = re.compile(rb"\[[A-Z][A-Z0-9_]{3,60}\]")
RE_GAMEDATA_REF = re.compile(rb"(?:GameData|game|interface|audio|Shaders)/[A-Za-z0-9_./-]{3,90}")
RE_ACTION_CMD = re.compile(rb"action\|[a-zA-Z0-9_]{2,40}")
RE_URL = re.compile(rb"https?://[A-Za-z0-9._~:/?#\[\]@!$&()*+,;=%-]{8,140}")
RE_CPP_SYMBOL = re.compile(rb"_Z[A-Za-z0-9_]{6,140}")
RE_VERSION = re.compile(rb"\b(?:v?[4-9]\.\d{2}(?:\.\d+)?)\b")


def _shannon_entropy(data: bytes) -> float:
    if not data:
        return 0.0
    # Sample up to 256 KB evenly for fast entropy calculation on huge sections
    if len(data) > 262144:
        step = max(1, len(data) // 262144)
        sample = data[::step]
    else:
        sample = data
    counts = Counter(sample)
    total = len(sample)
    ent = 0.0
    for c in counts.values():
        p = c / total
        ent -= p * math.log2(p)
    return round(ent, 3)


def _parse_pe(data: bytes) -> dict[str, Any]:
    pe_off = struct.unpack_from("<I", data, 0x3C)[0]
    if data[pe_off : pe_off + 4] != b"PE\x00\x00":
        return {"format": "MZ_UNKNOWN"}
    machine, num_sections, timestamp, _, _, opt_size, chars = struct.unpack_from("<HHIIIHH", data, pe_off + 4)
    arch = {0x8664: "x86_64", 0x014C: "x86", 0xAA64: "ARM64"}.get(machine, f"0x{machine:04X}")
    sec_off = pe_off + 24 + opt_size
    sections: list[dict[str, Any]] = []
    sec_names: list[str] = []
    for i in range(num_sections):
        o = sec_off + i * 40
        if o + 40 > len(data):
            break
        name = data[o : o + 8].rstrip(b"\x00").decode("ascii", errors="replace")
        vsize, vaddr, rsize, rptr = struct.unpack_from("<4I", data, o + 8)
        ent = _shannon_entropy(data[rptr : rptr + rsize]) if rsize > 0 and rptr + rsize <= len(data) else 0.0
        sec_names.append(name)
        sections.append({
            "name": name,
            "virtual_size": vsize,
            "virtual_addr": f"0x{vaddr:X}",
            "raw_size": rsize,
            "entropy": ent,
        })

    packer = "None / Unpacked"
    if any(n.startswith(".xps") for n in sec_names):
        packer = "Ubisoft XProtect / XPS Packer (.xps0/.xps1/.xps2)"
    elif any("vmp" in n.lower() for n in sec_names):
        packer = "VMProtect"
    elif any("upx" in n.lower() for n in sec_names):
        packer = "UPX"
    elif any("themida" in n.lower() or "winlice" in n.lower() for n in sec_names):
        packer = "Themida / WinLicense"
    elif any(s["entropy"] >= 7.6 and s["raw_size"] > 1_000_000 for s in sections):
        packer = "High-Entropy Packed / Encrypted"

    return {
        "format": "PE",
        "arch": arch,
        "timestamp": timestamp,
        "packer": packer,
        "section_count": len(sections),
        "sections": sections,
    }


def _parse_elf(data: bytes) -> dict[str, Any]:
    ei_class = data[4]  # 1 = 32-bit, 2 = 64-bit
    endian = "<" if data[5] == 1 else ">"
    e_machine = struct.unpack_from(f"{endian}H", data, 18)[0]
    arch = {183: "ARM64 (AArch64)", 40: "ARM32", 62: "x86_64", 3: "x86"}.get(e_machine, f"ELF-{e_machine}")
    return {
        "format": "ELF64" if ei_class == 2 else "ELF32",
        "arch": arch,
        "packer": "Unpacked Native ELF (Full Strings/Symbols Available)",
        "sections": [],
    }


def _parse_macho(data: bytes) -> dict[str, Any]:
    magic = struct.unpack_from("<I", data, 0)[0]
    if magic in (0xBEBAFECA, 0xCAFEBABE):
        return {
            "format": "Mach-O Universal (FAT)",
            "arch": "x86_64 + ARM64",
            "packer": "Unpacked macOS Universal Binary",
            "sections": [],
        }
    return {
        "format": "Mach-O 64-bit",
        "arch": "ARM64 / x86_64",
        "packer": "Unpacked macOS Binary",
        "sections": [],
    }


def _extract_code_signals(data: bytes) -> dict[str, list[str]]:
    def uniq(pat: re.Pattern[bytes], limit: int = 1000) -> list[str]:
        found = sorted({m.decode("ascii", errors="ignore") for m in pat.findall(data)})
        return found[:limit]

    urls = [
        u
        for u in uniq(RE_URL, 300)
        if not any(noise in u.lower() for noise in ("w3.org", "schemas.microsoft", "digicert", "verisign", "sectigo"))
    ]
    return {
        "on_rpcs": uniq(RE_ON_RPC, 800),
        "item_ids": uniq(RE_ITEM_ID, 2000),
        "loc_keys": uniq(RE_STR_KEY, 1000),
        "gamedata_refs": uniq(RE_GAMEDATA_REF, 1500),
        "action_cmds": uniq(RE_ACTION_CMD, 500),
        "urls": urls[:200],
        "cpp_symbols": uniq(RE_CPP_SYMBOL, 1500),
        "version_hints": uniq(RE_VERSION, 30),
    }


def analyze_binary_bytes(data: bytes, filename: str = "binary") -> dict[str, Any]:
    """Analyze raw PE, ELF, Mach-O, or Android APK bytes."""
    sha = hashlib.sha256(data).hexdigest()
    apk_meta: dict[str, Any] | None = None
    target_bytes = data
    target_name = filename

    # If Android APK (ZIP archive), automatically inspect inner `libgrowtopia.so` & assets
    if data[:4] == b"PK\x03\x04":
        import io

        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            names = zf.namelist()
            so_candidates = [
                n for n in names if n.endswith("libgrowtopia.so") or ("growtopia" in n.lower() and n.endswith(".so"))
            ]
            # Prefer arm64-v8a
            so_candidates.sort(key=lambda n: (0 if "arm64" in n else 1, n))
            apk_assets = [n for n in names if n.startswith("assets/")]
            apk_meta = {
                "total_entries": len(names),
                "native_libs": [n for n in names if n.endswith(".so")],
                "asset_count": len(apk_assets),
                "gamedata_assets": [n for n in apk_assets if "GameData" in n][:100],
            }
            if so_candidates:
                target_name = so_candidates[0]
                target_bytes = zf.read(target_name)

    if target_bytes[:2] == b"MZ" and len(target_bytes) > 0x40:
        header = _parse_pe(target_bytes)
    elif target_bytes[:4] == b"\x7fELF":
        header = _parse_elf(target_bytes)
    elif target_bytes[:4] in (b"\xcf\xfa\xed\xfe", b"\xfe\xed\xfa\xcf", b"\xca\xfe\xba\xbe", b"\xbe\xba\xfe\xca"):
        header = _parse_macho(target_bytes)
    else:
        header = {"format": "RAW", "arch": "Unknown", "packer": "Unknown", "sections": []}

    signals = _extract_code_signals(target_bytes)
    signal_counts = {k: len(v) for k, v in signals.items()}

    return {
        "filename": filename,
        "analyzed_target": target_name,
        "file_size": len(data),
        "target_size": len(target_bytes),
        "sha256": sha,
        "overall_entropy": _shannon_entropy(target_bytes),
        "header": header,
        "apk_meta": apk_meta,
        "signal_counts": signal_counts,
        "signals": signals,
    }


def analyze_binary_file(path: str | Path) -> dict[str, Any]:
    p = Path(path)
    return analyze_binary_bytes(p.read_bytes(), filename=p.name)


def diff_binaries(old_report: dict[str, Any], new_report: dict[str, Any]) -> dict[str, Any]:
    """Compare two analyzed Growtopia client binaries and surface every code/feature change."""
    signal_diffs: dict[str, dict[str, list[str]]] = {}
    summary: dict[str, dict[str, int]] = {}

    for key in ("on_rpcs", "item_ids", "loc_keys", "gamedata_refs", "action_cmds", "urls", "cpp_symbols"):
        oset = set(old_report.get("signals", {}).get(key, []))
        nset = set(new_report.get("signals", {}).get(key, []))
        added = sorted(nset - oset)
        removed = sorted(oset - nset)
        signal_diffs[key] = {"added": added, "removed": removed}
        summary[key] = {"added": len(added), "removed": len(removed)}

    old_secs = {s["name"]: s for s in old_report.get("header", {}).get("sections", [])}
    new_secs = {s["name"]: s for s in new_report.get("header", {}).get("sections", [])}
    section_changes: list[dict[str, Any]] = []
    for name in sorted(set(old_secs) | set(new_secs)):
        os_ = old_secs.get(name)
        ns_ = new_secs.get(name)
        if os_ is None and ns_ is not None:
            section_changes.append({"name": name, "type": "ADDED", "new": ns_})
        elif ns_ is None and os_ is not None:
            section_changes.append({"name": name, "type": "REMOVED", "old": os_})
        elif os_ and ns_ and (os_["virtual_size"] != ns_["virtual_size"] or os_["raw_size"] != ns_["raw_size"]):
            section_changes.append({
                "name": name,
                "type": "RESIZED",
                "vsize_delta": ns_["virtual_size"] - os_["virtual_size"],
                "rsize_delta": ns_["raw_size"] - os_["raw_size"],
                "old": os_,
                "new": ns_,
            })

    return {
        "old_file": old_report.get("filename"),
        "new_file": new_report.get("filename"),
        "size_delta": new_report.get("file_size", 0) - old_report.get("file_size", 0),
        "old_sha256": old_report.get("sha256"),
        "new_sha256": new_report.get("sha256"),
        "packer_old": old_report.get("header", {}).get("packer"),
        "packer_new": new_report.get("header", {}).get("packer"),
        "section_changes": section_changes,
        "summary": summary,
        "diffs": signal_diffs,
    }
