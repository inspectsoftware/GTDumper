"""Verified Growtopia `items.dat` (v1..v27+) binary decoder, analyzer & diff engine.

Verified directly against live Growtopia v5.63 `items.dat` version 27 (16,580 items,
5,795,521 bytes, 0 leftover bytes).
"""

from __future__ import annotations

import hashlib
import re
import struct
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

XOR_KEY = b"PBG892FXX982ABC*"

ACTION_TYPES: dict[int, str] = {
    0: "Fist",
    1: "Wrench",
    2: "Door",
    3: "Lock",
    4: "Gems",
    5: "Treasure",
    6: "Deadly",
    7: "Trampoline",
    8: "Consumable",
    9: "Gateway",
    10: "Sign",
    11: "SFX Foreground",
    12: "Toggleable",
    13: "Main Door",
    14: "Platform",
    15: "Bedrock",
    16: "Lava",
    17: "Foreground",
    18: "Background",
    19: "Seed",
    20: "Clothes",
    21: "Animated Foreground",
    22: "SFX Background",
    23: "Toggleable Background",
    24: "Bouncy",
    25: "Spike",
    26: "Portal",
    27: "Checkpoint",
    28: "Sheet Music",
    29: "Ice",
    31: "Switcheroo",
    32: "Chest",
    33: "Mailbox",
    34: "Bulletin",
    35: "Event Mystery",
    36: "Random",
    37: "Component",
    38: "Provider",
    39: "Chemical Combiner",
    40: "Achievement",
    41: "Weather Machine",
    42: "Scoreboard",
    43: "Sungate",
    44: "Profile",
    45: "Deadly If On",
    46: "Heart Monitor",
    47: "Donation Box",
    48: "Toybox",
    49: "Mannequin",
    50: "Security Camera",
    51: "Magic Egg",
    52: "Game Resources",
    53: "Game Generator",
    54: "Xenonite",
    55: "Dressup",
    56: "Crystal",
    57: "Burglar",
    58: "Compactor",
    59: "Spotlight",
    60: "Wind",
    61: "Display Block",
    62: "Vending Machine",
    63: "Fish Tank Port",
    64: "Pet Fish",
    65: "Solar Collector",
    66: "Forge",
    67: "Giving Tree",
    68: "Giving Tree Stump",
    69: "Steam Organ",
    70: "Silk Worm",
    71: "Sewing Machine",
    72: "Country Flag",
    73: "Lobster Trap",
    74: "Painting Easel",
    75: "Pet Battle Cage",
    76: "Pet Trainer",
    77: "Steam Engine",
    78: "Lock Bot",
    79: "Weather Special",
    80: "Spirit Storage",
    81: "Display Shelf",
    82: "VIP Entrance",
    83: "Challenge Timer",
    84: "Challenge Flag",
    85: "Fish Mount",
    86: "Portrait",
    87: "Weather Special 2",
    88: "Fossil",
    89: "Fossil Prep Station",
    90: "DNA Machine",
    91: "Blaster",
    92: "Valhowla",
    93: "Chemsynth",
    94: "Chemsynth Tank",
    95: "Storage Box",
    96: "Oven",
    97: "Super Music",
    98: "Geiger Charger",
    99: "Adventure Reset",
    100: "Tomb Robber",
    101: "Faction",
    102: "Red Faction",
    103: "Green Faction",
    104: "Blue Faction",
    105: "Artifact",
    106: "Trampoline Momentum",
    107: "Fish Gotchi Tank",
    108: "Fishing Block",
    109: "Item Sucker",
    110: "Item Planter",
    111: "Robot",
    112: "Command",
    113: "Ticket",
    114: "Stats Block",
    115: "Field Node",
    116: "Ouija Board",
    117: "Architect Machine",
    118: "Starship",
    119: "Auto Delete",
    120: "Green Fountain",
    121: "Auto Action Break",
    122: "Auto Action Harvest",
    123: "Auto Action Harvest Sucker",
    124: "Lightning Cloud",
    125: "Phased Block",
    126: "Mud",
    127: "Root Cutting",
    128: "Password Storage",
    129: "Phased Block 2",
    130: "Bomb",
    131: "Weather Infinity",
    132: "Slime",
    133: "Acid",
    134: "Completionist",
    135: "Punch Toggleable",
    136: "Anzu Block",
    137: "Feeding Block",
    138: "Krankens Block",
    139: "Friends Entrance",
    140: "Pearls",
    141: "Auction Block",
}

CLOTHING_TYPES: dict[int, str] = {
    0: "None / Hat",
    1: "Shirt",
    2: "Pants",
    3: "Shoes / Feet",
    4: "Face / Mask",
    5: "Hand",
    6: "Back / Wings",
    7: "Hair",
    8: "Neck",
    9: "Artifact / Ances",
}

COLLISION_TYPES: dict[int, str] = {
    0: "None",
    1: "Solid",
    2: "Platform (One-Way)",
    3: "Entrance / Gateway",
    4: "Toggleable",
    5: "Horizontal One-Way",
    6: "VIP / Conditional",
    7: "Waterfall",
}

TIER_NAMES: dict[str, str] = {
    "": "Standard",
    "1": "Common",
    "2": "Uncommon",
    "3": "Rare",
    "4": "Epic",
    "5": "Legendary",
    "6": "Immortal",
}

FLAG_BITS: list[tuple[int, str]] = [
    (1 << 0, "FLIPPABLE"),
    (1 << 1, "EDITABLE"),
    (1 << 2, "SEEDLESS"),
    (1 << 3, "PERMANENT"),
    (1 << 4, "DROPLESS"),
    (1 << 5, "NO_SELF"),
    (1 << 6, "NO_SHADOW"),
    (1 << 7, "LOCK_OWNER"),
    (1 << 8, "BETA"),
    (1 << 9, "AUTO_PICKUP"),
    (1 << 10, "MOD_FLAG"),
    (1 << 11, "RANDOM_GROW"),
    (1 << 12, "PUBLIC"),
    (1 << 13, "FOREGROUND"),
    (1 << 14, "HOLIDAY"),
    (1 << 15, "UNTRADEABLE"),
]

NULL_ITEM_RE = re.compile(r"^null_item\d+(?:\s+Seed)?$", re.IGNORECASE)


def decrypt_item_name(raw: bytes, item_id: int) -> str:
    klen = len(XOR_KEY)
    return bytes(b ^ XOR_KEY[(i + item_id) % klen] for i, b in enumerate(raw)).decode(
        "utf-8", errors="replace"
    )


def decode_flags(flags: int) -> list[str]:
    return [label for bit, label in FLAG_BITS if flags & bit]


@dataclass
class ItemRecord:
    id: int
    flags: int
    action_type: int
    hit_sound_type: int
    name: str
    texture: str
    texture_hash: int
    item_kind: int
    val1: int
    texture_x: int
    texture_y: int
    spread_type: int
    is_stripey_wallpaper: int
    collision_type: int
    break_hits: int
    reset_time: int
    clothing_type: int
    rarity: int
    max_amount: int
    extra_file: str
    extra_file_hash: int
    audio_volume: int
    pet_name: str
    pet_prefix: str
    pet_suffix: str
    pet_ability: str
    seed_base: int
    seed_overlay: int
    tree_base: int
    tree_leaves: int
    seed_color: int
    seed_overlay_color: int
    ingredient: int
    grow_time: int
    fx_flags: int
    is_rayman: int
    extra_options: str
    texture2: str
    extra_options2: str
    punch_options: str = ""
    val3: int = 0
    body_parts_hex: str = ""
    light_range: int = 0
    val4: int = 0
    can_sit: int = 0
    chair_texture: str = ""
    renderer_file: str = ""
    extra_flags: int = 0
    renderer_hash: int = 0
    v19_hex: str = ""
    v20_byte: int = 0
    v21_byte: int = 0
    info: str = ""
    recipe_0: int = 0
    recipe_1: int = 0
    v24_byte: int = 0
    hit_fx_name: str = ""
    hit_fx_duration_ms: int = 0
    v26_byte: int = 0
    tier: str = ""

    @property
    def is_null_placeholder(self) -> bool:
        return bool(NULL_ITEM_RE.match(self.name))

    @property
    def is_seed(self) -> bool:
        return self.action_type == 19 or (self.id > 0 and self.id % 2 == 1 and self.name.endswith(" Seed"))

    def to_summary_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "flags": self.flags,
            "flag_names": decode_flags(self.flags),
            "action_type": self.action_type,
            "action_name": ACTION_TYPES.get(self.action_type, f"Type {self.action_type}"),
            "clothing_type": self.clothing_type,
            "clothing_name": CLOTHING_TYPES.get(self.clothing_type, f"Slot {self.clothing_type}")
            if self.action_type == 20
            else "",
            "collision_type": self.collision_type,
            "collision_name": COLLISION_TYPES.get(self.collision_type, f"Col {self.collision_type}"),
            "rarity": self.rarity,
            "break_hits": self.break_hits,
            "grow_time": self.grow_time,
            "max_amount": self.max_amount,
            "texture": self.texture,
            "texture_x": self.texture_x,
            "texture_y": self.texture_y,
            "spread_type": self.spread_type,
            "extra_file": self.extra_file,
            "renderer_file": self.renderer_file,
            "info": self.info,
            "recipe": [self.recipe_0, self.recipe_1] if (self.recipe_0 or self.recipe_1) else [],
            "hit_fx_name": self.hit_fx_name,
            "hit_fx_duration_ms": self.hit_fx_duration_ms,
            "tier": self.tier,
            "tier_name": TIER_NAMES.get(self.tier, f"Tier {self.tier}" if self.tier else "Standard"),
            "is_null_placeholder": self.is_null_placeholder,
            "is_seed": self.is_seed,
        }

    def to_full_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d.update({
            "flag_names": decode_flags(self.flags),
            "action_name": ACTION_TYPES.get(self.action_type, f"Type {self.action_type}"),
            "clothing_name": CLOTHING_TYPES.get(self.clothing_type, f"Slot {self.clothing_type}")
            if self.action_type == 20
            else "",
            "collision_name": COLLISION_TYPES.get(self.collision_type, f"Col {self.collision_type}"),
            "tier_name": TIER_NAMES.get(self.tier, f"Tier {self.tier}" if self.tier else "Standard"),
            "is_null_placeholder": self.is_null_placeholder,
            "is_seed": self.is_seed,
        })
        return d


@dataclass
class ItemsDatBundle:
    version: int
    item_count: int
    sha256: str
    proton_hash: int
    file_size: int
    leftover_bytes: int
    items: list[ItemRecord] = field(default_factory=list)
    by_id: dict[int, ItemRecord] = field(default_factory=dict)

    def null_placeholders(self) -> list[ItemRecord]:
        return [it for it in self.items if it.is_null_placeholder and not it.is_seed]

    def sprite_usage_map(self) -> dict[str, dict[tuple[int, int], list[ItemRecord]]]:
        """Map texture basename -> {(tx, ty): [ItemRecord, ...]}."""
        usage: dict[str, dict[tuple[int, int], list[ItemRecord]]] = {}
        for it in self.items:
            if not it.texture:
                continue
            sheet = Path(it.texture).name.lower()
            usage.setdefault(sheet, {}).setdefault((it.texture_x, it.texture_y), []).append(it)
            if it.texture2:
                sheet2 = Path(it.texture2).name.lower()
                usage.setdefault(sheet2, {}).setdefault((it.texture_x, it.texture_y), []).append(it)
        return usage


def proton_hash(data: bytes) -> int:
    """Growtopia's native RTPack/Proton 32-bit unsigned file hash."""
    h = 0x55555555
    for b in data:
        h = (((h >> 27) & 0xFFFFFFFF) + ((h << 5) & 0xFFFFFFFF) + b) & 0xFFFFFFFF
    return h


def _read_u16_str(buf: bytes, off: int) -> tuple[str, int]:
    n = struct.unpack_from("<H", buf, off)[0]
    return buf[off + 2 : off + 2 + n].decode("utf-8", errors="replace"), off + 2 + n


def _read_u16_bytes(buf: bytes, off: int) -> tuple[bytes, int]:
    n = struct.unpack_from("<H", buf, off)[0]
    return buf[off + 2 : off + 2 + n], off + 2 + n


def parse_items_dat_bytes(data: bytes) -> ItemsDatBundle:
    """Parse raw `items.dat` bytes (versions 1 through 27+)."""
    if len(data) < 6:
        raise ValueError("items.dat too short (< 6 bytes)")

    ver, count = struct.unpack_from("<HI", data, 0)
    off = 6
    items: list[ItemRecord] = []
    by_id: dict[int, ItemRecord] = {}

    for idx in range(count):
        item_id, flags, action_type, hit_sound = struct.unpack_from("<IHBB", data, off)
        off += 8
        if item_id != idx:
            raise ValueError(
                f"items.dat v{ver} parse desync at index {idx}: read item_id={item_id} at offset {off - 8}"
            )
        raw_name, off = _read_u16_bytes(data, off)
        name = decrypt_item_name(raw_name, item_id) if ver >= 11 else raw_name.decode("utf-8", "replace")
        texture, off = _read_u16_str(data, off)
        (
            texture_hash,
            item_kind,
            val1,
            tx,
            ty,
            spread_type,
            stripey,
            coll_type,
            break_hits,
            reset_time,
            clothing_type,
            rarity,
            max_amount,
        ) = struct.unpack_from("<IBiBBBBBBIBhB", data, off)
        off += 23
        extra_file, off = _read_u16_str(data, off)
        extra_file_hash, audio_volume = struct.unpack_from("<II", data, off)
        off += 8
        pet_name, off = _read_u16_str(data, off)
        pet_prefix, off = _read_u16_str(data, off)
        pet_suffix, off = _read_u16_str(data, off)
        pet_ability, off = _read_u16_str(data, off)
        (
            seed_base,
            seed_overlay,
            tree_base,
            tree_leaves,
            seed_color,
            seed_overlay_color,
            ingredient,
            grow_time,
        ) = struct.unpack_from("<BBBBIIII", data, off)
        off += 20
        fx_flags, is_rayman = struct.unpack_from("<HH", data, off)
        off += 4
        extra_options, off = _read_u16_str(data, off)
        texture2, off = _read_u16_str(data, off)
        extra_options2, off = _read_u16_str(data, off)
        off += 80  # reserved[80]

        punch_options = ""
        val3 = 0
        body_parts_hex = ""
        light_range = 0
        val4 = 0
        can_sit = 0
        chair_texture = ""
        renderer_file = ""
        extra_flags = 0
        renderer_hash = 0
        v19_hex = ""
        v20_byte = 0
        v21_byte = 0
        info = ""
        recipe_0 = 0
        recipe_1 = 0
        v24_byte = 0
        hit_fx_name = ""
        hit_fx_duration_ms = 0
        v26_byte = 0
        tier = ""

        if ver >= 11:
            punch_options, off = _read_u16_str(data, off)
        if ver >= 12:
            val3 = struct.unpack_from("<I", data, off)[0]
            off += 4
            body_parts_hex = data[off : off + 9].hex()
            off += 9
        if ver >= 13:
            light_range = struct.unpack_from("<I", data, off)[0]
            off += 4
        if ver >= 14:
            val4 = struct.unpack_from("<I", data, off)[0]
            off += 4
        if ver >= 15:
            can_sit = data[off]
            off += 1 + 24  # 6 x 4B chair coords/offsets
            chair_texture, off = _read_u16_str(data, off)
        if ver >= 16:
            renderer_file, off = _read_u16_str(data, off)
        if ver >= 17:
            extra_flags = struct.unpack_from("<I", data, off)[0]
            off += 4
        if ver >= 18:
            renderer_hash = struct.unpack_from("<I", data, off)[0]
            off += 4
        if ver >= 19:
            v19_hex = data[off : off + 9].hex()
            off += 9
        if ver >= 20:
            v20_byte = data[off]
            off += 1
        if ver >= 21:
            v21_byte = data[off]
            off += 1
        if ver >= 22:
            info, off = _read_u16_str(data, off)
        if ver >= 23:
            recipe_0, recipe_1 = struct.unpack_from("<HH", data, off)
            off += 4
        if ver >= 24:
            v24_byte = data[off]
            off += 1
        if ver >= 25:
            hit_fx_name, off = _read_u16_str(data, off)
            hit_fx_duration_ms = struct.unpack_from("<I", data, off)[0]
            off += 4
        if ver >= 26:
            v26_byte = data[off]
            off += 1
        if ver >= 27:
            tier, off = _read_u16_str(data, off)

        rec = ItemRecord(
            id=item_id,
            flags=flags,
            action_type=action_type,
            hit_sound_type=hit_sound,
            name=name,
            texture=texture,
            texture_hash=texture_hash,
            item_kind=item_kind,
            val1=val1,
            texture_x=tx,
            texture_y=ty,
            spread_type=spread_type,
            is_stripey_wallpaper=stripey,
            collision_type=coll_type,
            break_hits=break_hits,
            reset_time=reset_time,
            clothing_type=clothing_type,
            rarity=rarity,
            max_amount=max_amount,
            extra_file=extra_file,
            extra_file_hash=extra_file_hash,
            audio_volume=audio_volume,
            pet_name=pet_name,
            pet_prefix=pet_prefix,
            pet_suffix=pet_suffix,
            pet_ability=pet_ability,
            seed_base=seed_base,
            seed_overlay=seed_overlay,
            tree_base=tree_base,
            tree_leaves=tree_leaves,
            seed_color=seed_color,
            seed_overlay_color=seed_overlay_color,
            ingredient=ingredient,
            grow_time=grow_time,
            fx_flags=fx_flags,
            is_rayman=is_rayman,
            extra_options=extra_options,
            texture2=texture2,
            extra_options2=extra_options2,
            punch_options=punch_options,
            val3=val3,
            body_parts_hex=body_parts_hex,
            light_range=light_range,
            val4=val4,
            can_sit=can_sit,
            chair_texture=chair_texture,
            renderer_file=renderer_file,
            extra_flags=extra_flags,
            renderer_hash=renderer_hash,
            v19_hex=v19_hex,
            v20_byte=v20_byte,
            v21_byte=v21_byte,
            info=info,
            recipe_0=recipe_0,
            recipe_1=recipe_1,
            v24_byte=v24_byte,
            hit_fx_name=hit_fx_name,
            hit_fx_duration_ms=hit_fx_duration_ms,
            v26_byte=v26_byte,
            tier=tier,
        )
        items.append(rec)
        by_id[item_id] = rec

    return ItemsDatBundle(
        version=ver,
        item_count=count,
        sha256=hashlib.sha256(data).hexdigest(),
        proton_hash=proton_hash(data),
        file_size=len(data),
        leftover_bytes=len(data) - off,
        items=items,
        by_id=by_id,
    )


def parse_items_dat(path: str | Path) -> ItemsDatBundle:
    return parse_items_dat_bytes(Path(path).read_bytes())


DIFF_FIELDS = [
    "name",
    "flags",
    "action_type",
    "clothing_type",
    "collision_type",
    "rarity",
    "break_hits",
    "grow_time",
    "max_amount",
    "texture",
    "texture_x",
    "texture_y",
    "spread_type",
    "extra_file",
    "renderer_file",
    "info",
    "recipe_0",
    "recipe_1",
    "hit_fx_name",
    "hit_fx_duration_ms",
    "tier",
    "extra_options",
    "extra_options2",
    "punch_options",
    "light_range",
    "extra_flags",
]


def diff_items_dat(old: ItemsDatBundle, new: ItemsDatBundle) -> dict[str, Any]:
    """Perform a complete structural diff between two `items.dat` bundles."""
    added: list[dict[str, Any]] = []
    removed: list[dict[str, Any]] = []
    un_nulled: list[dict[str, Any]] = []
    renamed: list[dict[str, Any]] = []
    modified: list[dict[str, Any]] = []

    all_ids = sorted(set(old.by_id.keys()) | set(new.by_id.keys()))
    for iid in all_ids:
        o = old.by_id.get(iid)
        n = new.by_id.get(iid)
        if o is None and n is not None:
            added.append({
                "id": iid,
                "change_type": "ADDED",
                "item": n.to_summary_dict(),
            })
        elif n is None and o is not None:
            removed.append({
                "id": iid,
                "change_type": "REMOVED",
                "item": o.to_summary_dict(),
            })
        elif o is not None and n is not None:
            changes: dict[str, dict[str, Any]] = {}
            for fld in DIFF_FIELDS:
                ov = getattr(o, fld)
                nv = getattr(n, fld)
                if ov != nv:
                    changes[fld] = {"old": ov, "new": nv}
            if not changes:
                continue

            if o.is_null_placeholder and not n.is_null_placeholder:
                un_nulled.append({
                    "id": iid,
                    "change_type": "UN_NULLED",
                    "old_name": o.name,
                    "new_name": n.name,
                    "changes": changes,
                    "item": n.to_summary_dict(),
                })
            elif "name" in changes:
                renamed.append({
                    "id": iid,
                    "change_type": "RENAMED",
                    "old_name": o.name,
                    "new_name": n.name,
                    "changes": changes,
                    "item": n.to_summary_dict(),
                })
            else:
                modified.append({
                    "id": iid,
                    "change_type": "MODIFIED",
                    "name": n.name,
                    "changes": changes,
                    "item": n.to_summary_dict(),
                })

    return {
        "old_meta": {
            "version": old.version,
            "item_count": old.item_count,
            "sha256": old.sha256,
            "proton_hash": old.proton_hash,
        },
        "new_meta": {
            "version": new.version,
            "item_count": new.item_count,
            "sha256": new.sha256,
            "proton_hash": new.proton_hash,
        },
        "summary": {
            "added": len(added),
            "removed": len(removed),
            "un_nulled": len(un_nulled),
            "renamed": len(renamed),
            "modified": len(modified),
            "version_changed": old.version != new.version,
            "count_delta": new.item_count - old.item_count,
        },
        "added": added,
        "removed": removed,
        "un_nulled": un_nulled,
        "renamed": renamed,
        "modified": modified,
    }
