"""Growtopia Multi-Stage Item Effects Extractor & Sorted Showcase GIF Animator (v2).

Parses all 345+ Growtopia `ItemRenderers/*.xml` schemas accurately:
- Square & non-square `textureSize` (`"32"`, `"64"`, `"64,32"`, `"128,128"`)
- `<SpriteAnimation>`, `<SpriteCurveAnimation>`, and `<SpriteSinPulseAnimation>`
- `<RenderRules>` layer ordering, per-layer `offset`, `flip`, `scale`, `onState` filtering,
  and `<ParticleSystemUpdate name="..."/>` stage bindings (`OnPunchStart`, `OnPunchUpdate`,
  `AddClothingParticles`, `OnDamagedTile`, `OnDestroyedTile`, `OnKilled`)
- Renders **all animation stages, punch VFX, passive/aura/trail VFX, and hit/break effects**
  sorted cleanly into labeled panels inside **ONE single synchronized looping GIF**, branded
  with the `Growtopia Uncovered` watermark.
"""

from __future__ import annotations

import io
import math
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Callable

import numpy as np
from PIL import Image, ImageDraw

from .rttex import crop_sprite_cell, guess_cell_size
from .watermark import (
    WATERMARK_INVITE,
    WATERMARK_TITLE,
    _load_font,
    _make_diagonal_stamp,
    _text_size,
    apply_watermark,
)

STAGE_LABELS: dict[str, str] = {
    "OnPunchStart": "Punch FX",
    "OnPunchBegin": "Punch FX",
    "OnPunchUpdate": "Punch Hold FX",
    "OnPunchEnd": "Punch End FX",
    "OnDamagedTile": "Tile-Hit FX",
    "OnDestroyedTile": "Tile-Break FX",
    "AddClothingParticles": "Wearable Particle FX",
    "Update": "Passive Aura / Trail FX",
    "OnEquip": "Equip FX",
    "OnJump": "Jump FX",
    "OnKilled": "Death FX",
    "OnRespawned": "Respawn FX",
    "OnMove": "Move Trail FX",
}

# Back-to-front visual layering order for ALL Growtopia RenderRules
LAYER_ORDER: dict[str, int] = {
    "RenderBehind": 10,
    "RenderBackpack": 20,
    "RenderChestBackItem": 25,
    "RenderBackArm": 28,
    "RenderBackHandItem": 30,
    "RenderShoes": 40,
    "RenderPants": 45,
    "RenderChestItem": 50,
    "RenderShirt": 52,
    "RenderNeck": 55,
    "RenderFaceItem": 57,
    "RenderMask": 58,
    "RenderHair": 60,
    "RenderHat": 65,
    "RenderFrontArm": 68,
    "RenderHandItem": 70,
    "RenderFrontpack": 80,
    "RenderTransform": 82,
    "RenderPet": 85,
    "RenderInFront": 90,
}

WEARABLE_RULES: set[str] = {
    "RenderBehind",
    "RenderBackpack",
    "RenderChestBackItem",
    "RenderBackArm",
    "RenderBackHandItem",
    "RenderShoes",
    "RenderPants",
    "RenderChestItem",
    "RenderShirt",
    "RenderNeck",
    "RenderFaceItem",
    "RenderMask",
    "RenderHair",
    "RenderHat",
    "RenderFrontArm",
    "RenderHandItem",
    "RenderFrontpack",
    "RenderInFront",
}

HAND_SLOT_ORIGINS: dict[str, tuple[int, int]] = {
    "RenderHandItem": (-6, 0),
    "RenderBackHandItem": (12, 5),
}

ARM_OF_HAND_RULE: dict[str, str] = {"RenderHandItem": "arm2Angle", "RenderBackHandItem": "arm1Angle"}
SHOULDERS: dict[str, tuple[int, int]] = {"RenderHandItem": (-7, 2), "RenderBackHandItem": (8, 2)}
SURROUNDING_RULES = ("RenderInFront", "RenderBehind")
FEET_Y = 15
GROUND_CONTACT_PX = 6
ACTION_OF_MODE: dict[str, str] = {"IDLE": "idle", "MOVE": "walk", "PUNCH": "punch"}

ALT_FORM_KEYWORDS: tuple[tuple[str, str], ...] = (
    ("dark", "DARK"),
    ("light", "LIGHT"),
    ("onground", "GROUND"),
    ("noneonground", "GROUND"),
    ("onhover", "HOVER"),
    ("noneonhover", "HOVER"),
    ("inair", "AIR"),
    ("swim", "SWIM"),
    ("sit", "SIT"),
    ("sleep", "SLEEP"),
    ("low", "LOW"),
    ("medium", "MEDIUM"),
    ("high", "HIGH"),
    ("closed", "CLOSED"),
    ("open", "OPEN"),
)


def _extract_variant_from_stopif(node: ET.Element) -> str:
    """Detect style/variant guards like `<StopIf><CompareCustomVariable VariableNameToCompare='Cape_Flowing'>false</CompareCustomVariable></StopIf>`."""
    for ch in node:
        if ch.tag != "StopIf":
            continue
        for cmp in ch.findall("CompareCustomVariable"):
            val = (cmp.text or "").strip().lower()
            vname = (cmp.attrib.get("VariableNameToCompare") or "").strip()
            if val == "false" and vname:
                low = vname.lower()
                if any(skip in low for skip in ("visible", "none", "hide", "disable", "has_", "is_")):
                    continue
                # Normalize `Cape_Flowing` -> `Flowing`, `Feathered_BL` -> `Feathered`
                clean = re.sub(r"^(?:cape|wing|wings|fist|aura|style|variant)_", "", vname, flags=re.I)
                clean = re.sub(r"_(?:bl|br|tl|tr|l|r|left|right|top|bottom|front|back)$", "", clean, flags=re.I)
                if len(clean) >= 3:
                    return clean.upper()[:14]
    return ""


def _parse_int_pair(text: str | None, default: tuple[int, int] = (0, 0)) -> tuple[int, int]:
    if not text:
        return default
    raw = text.strip().replace("f", "").replace("F", "")
    if "," in raw:
        parts = raw.split(",")
        try:
            return int(round(float(parts[0].strip()))), int(round(float(parts[1].strip())))
        except ValueError:
            return default
    try:
        v = int(round(float(raw)))
        return v, v
    except ValueError:
        return default


def _parse_float_pair(text: str | None, default: tuple[float, float] = (1.0, 1.0)) -> tuple[float, float]:
    if not text:
        return default
    raw = text.strip().replace("f", "").replace("F", "")
    if "," in raw:
        parts = raw.split(",")
        try:
            return float(parts[0].strip()), float(parts[1].strip())
        except ValueError:
            return default
    try:
        v = float(raw)
        return v, v
    except ValueError:
        return default


def _parse_tex_size(text: str | None) -> tuple[int, int]:
    w, h = _parse_int_pair(text, (32, 32))
    return max(8, w), max(8, h)


def _crop_rect(sheet: Image.Image, fx: int, fy: int, tw: int, th: int) -> Image.Image:
    x0 = fx * tw
    y0 = fy * th
    x1 = min(x0 + tw, sheet.width)
    y1 = min(y0 + th, sheet.height)
    if x0 < 0 or y0 < 0 or x0 >= sheet.width or y0 >= sheet.height or x1 <= x0 or y1 <= y0:
        return Image.new("RGBA", (tw, th), (0, 0, 0, 0))
    crop = sheet.crop((x0, y0, x1, y1))
    if crop.size != (tw, th):
        out = Image.new("RGBA", (tw, th), (0, 0, 0, 0))
        out.paste(crop, (0, 0))
        return out
    return crop


def _is_non_empty(img: Image.Image, min_pixels: int = 8) -> bool:
    arr = np.array(img)
    return int(np.count_nonzero(arr[:, :, 3] > 8)) >= min_pixels


def _tint_alpha(img: Image.Image, alpha_mult: float) -> Image.Image:
    alpha_mult = max(0.0, min(1.0, alpha_mult))
    if alpha_mult >= 0.99:
        return img
    arr = np.array(img).copy()
    arr[:, :, 3] = (arr[:, :, 3].astype(np.float32) * alpha_mult).astype(np.uint8)
    return Image.fromarray(arr, mode="RGBA")


def _safe_float(text: str | None, default: float = 0.0) -> float:
    if not text:
        return default
    try:
        return float(text.strip().rstrip("fF"))
    except ValueError:
        return default


_RE_TAG = re.compile(r"<([A-Za-z_][\w:.-]*)(\s+[^>]*?)(/?)>")
_RE_ATTR = re.compile(r'([A-Za-z_][\w:.-]*)\s*=\s*("[^"]*"|\'[^\']*\')')


def _parse_xml_lenient(raw: str) -> ET.Element:
    try:
        return ET.fromstring(raw)
    except ET.ParseError:
        # Fix duplicate XML attributes that Ubisoft shipped in a few ItemRenderers
        def dedupe_tag(m: re.Match[str]) -> str:
            tname, body, slash = m.group(1), m.group(2), m.group(3)
            seen: dict[str, str] = {}
            for am in _RE_ATTR.finditer(body):
                seen[am.group(1)] = am.group(2)
            attrs = " ".join(f"{k}={v}" for k, v in seen.items())
            return f"<{tname}" + (f" {attrs}" if attrs else "") + f"{slash}>"

        cleaned = _RE_TAG.sub(dedupe_tag, raw)
        return ET.fromstring(cleaned)


def _keyframe_values(elem: ET.Element, set_name: str) -> list[float]:
    """First component of every value a particle property takes (plain `<Set>` or `<Curve>` keyframes)."""
    values = [_safe_float((s.text or "").split(",")[0]) for s in elem.findall("Set") if s.attrib.get("name") == set_name]
    for curve in elem.findall("Curve"):
        if curve.attrib.get("name") == set_name:
            values += [_safe_float(k.text.split(",")[1]) for k in curve.findall("KeyFrame") if k.text and "," in k.text]
    return values


def _is_particle_visible(p_elem: ET.Element | None) -> bool:
    if p_elem is None:
        return True
    alphas = _keyframe_values(p_elem, "initialAlpha") + _keyframe_values(p_elem, "finalAlpha")
    return not alphas or max(alphas) > 0


def _particle_scale(p_elem: ET.Element | None) -> float:
    if p_elem is None:
        return 1.0
    scales = _keyframe_values(p_elem, "initialScale")
    for rnd in p_elem.findall("Random"):
        if rnd.attrib.get("name") == "initialScale":
            scales.append(_safe_float((rnd.attrib.get("max") or "").split(",")[0], 1.0))
    return max(0.4, min(2.0, max(scales, default=1.0)))


_RE_Z_ROTATION = re.compile(r"\s*(-?\d+(?:\.\d+)?)\s*,\s*0\s*,\s*0\s*,\s*1\s*")


def _states_held_in(root: ET.Element, mode: str) -> dict[str, str]:
    """The one value every state machine of a renderer rests in while the item is in `mode`."""
    held: dict[str, str] = {}
    for machine in root.iter("StateMachine"):
        name = machine.attrib.get("name", "").lower()
        values = [st.attrib["name"].lower() for st in machine.iter("State") if st.attrib.get("name")]
        if values:
            held[name] = min(values, key=lambda value: _state_rank(name, value, mode))
    return held


def _state_holds(state: str, held: dict[str, str]) -> bool:
    tokens = _state_tokens(state)
    return not tokens or any(held.get(machine) == value for machine, value in tokens)


def _parse_arm_pose(root: ET.Element, mode: str, held: dict[str, str]) -> dict[str, Any]:
    """Arm angles (clockwise degrees, 0 hangs down) and which arms cover the held item."""
    pose: dict[str, Any] = {"arm1Angle": 0.0, "arm2Angle": 0.0}

    def walk(node: ET.Element) -> None:
        actions = node.attrib.get("onAction", "").lower()
        if actions and ACTION_OF_MODE[mode] not in actions.split("|"):
            return
        if not _state_holds(node.attrib.get("onState", ""), held) or node.find("StopIf") is not None:
            return
        if node.tag == "AvatarTransform":
            settings = {s.attrib.get("name"): (s.text or "").strip() for s in node.findall("Set")}
            if settings.get("armName") in pose and settings.get("armAngle"):
                pose[settings["armName"]] = _safe_float(settings["armAngle"])
        for child in node:
            walk(child)

    for rule in root.iterfind("RenderRules/Update"):
        walk(rule)

    options: dict[str, str] = {}
    for group in root.iterfind(".//RenderOptions/*"):
        if _state_holds(group.attrib.get("overrideOnState", ""), held):
            options.update({s.attrib.get("name", ""): (s.text or "").strip().lower() for s in group.iter("Set")})
    pose["front_arm_covers_item"] = options.get("RenderFrontArmInTheFront") == "true"
    pose["back_arm_covers_item"] = options.get("RenderBackArmInTheFront") == "true"
    return pose


def _turn(x: float, y: float, degrees: float) -> tuple[float, float]:
    """Rotate a screen vector (y down) clockwise."""
    cos, sin = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
    return x * cos - y * sin, x * sin + y * cos


def _hand_placement(
    rule: ET.Element,
    transforms: tuple[ET.Element, ...],
    sprite_offset: tuple[int, int],
    arm_pose: dict[str, Any],
    mode: str,
    held: dict[str, str],
) -> tuple[int, int, float]:
    """Where a hand sprite sits relative to the avatar center, and its clockwise angle, once it follows the arm.

    A punching item is not turned: its art already points at the target on the right.
    """
    shoulder_x, shoulder_y = SHOULDERS[rule.tag]
    slot_x, slot_y = HAND_SLOT_ORIGINS[rule.tag]
    slot = rule.attrib.get("value", "")
    grip = _parse_float_pair(slot, (slot_x - shoulder_x, slot_y - shoulder_y)) if "," in slot else (slot_x - shoulder_x, slot_y - shoulder_y)
    aims_at_target = mode == "PUNCH"
    angle = 0.0 if aims_at_target or slot == "useWorldPos" else arm_pose[ARM_OF_HAND_RULE[rule.tag]]
    dx, dy = _turn(*grip, angle)
    x, y = shoulder_x + dx, shoulder_y + dy
    for transform in transforms:
        if not _state_holds(transform.attrib.get("onState", ""), held):
            continue
        if transform.tag == "Translate":
            dx, dy = _turn(*_parse_float_pair(transform.text, (0.0, 0.0)), angle)
            x, y = x + dx, y + dy
        elif not aims_at_target and (rotation := _RE_Z_ROTATION.fullmatch(transform.text or "")):
            turn = float(rotation[1])
            angle = turn if transform.attrib.get("forceValue") == "true" else angle + turn
    dx, dy = _turn(*sprite_offset, angle)
    return round(x + dx), round(y + dy), angle % 360


def _surroundings_stand_on_ground(rules: ET.Element) -> bool:
    """True if a sprite around the avatar rests its bottom edge on the anchor, which then has to be the ground."""
    surroundings = [rule for rule in rules if rule.tag in SURROUNDING_RULES]
    if any(rule.attrib.get("value") == "playerCenter" for rule in surroundings):
        return False
    return any(
        sprite.attrib.get("alignment") == "DOWN_CENTER"
        and 0 <= _parse_int_pair(sprite.attrib.get("offset"), (0, 0))[1] <= GROUND_CONTACT_PX
        for rule in surroundings
        for sprite in rule.iter("SpriteRender")
    )


def parse_item_renderer_full(xml_path: Path) -> dict[str, Any]:
    """Deep-parse any Growtopia `ItemRenderer` XML across all 345+ variants."""
    raw = xml_path.read_text(encoding="utf-8", errors="replace")
    root = _parse_xml_lenient(raw)

    # 1. Sprites map: name -> {file, tw, th, frame}
    sprites: dict[str, dict[str, Any]] = {}
    for sp in root.iter("Sprite"):
        sname = sp.attrib.get("name", "")
        if not sname:
            continue
        tw, th = _parse_tex_size(sp.attrib.get("textureSize"))
        sprites[sname] = {
            "name": sname,
            "file": sp.attrib.get("fileName", ""),
            "tw": tw,
            "th": th,
            "size": max(tw, th),
            "frame": _parse_int_pair(sp.attrib.get("frame"), (0, 0)),
        }

    # 2. Sprite frame animations & curve/pulse animations (preserving <SequenceAnimation playOnState> inheritance!)
    animations: list[dict[str, Any]] = []
    pulse_sprites: set[str] = set()

    def _walk_anims(node: ET.Element, inherited_state: str = "") -> None:
        for child in node:
            cur_state = child.attrib.get("playOnState") or inherited_state
            if child.tag == "SpriteAnimation":
                frames = [_parse_int_pair(f.text, (0, 0)) for f in child.findall("Frame") if f.text and "," in f.text]
                if frames:
                    anim_time = int(_safe_float(child.attrib.get("animTime"), 600.0))
                    animations.append({
                        "name": child.attrib.get("name", ""),
                        "sprite": child.attrib.get("sprite", ""),
                        "play_on_state": cur_state,
                        "anim_time_ms": max(150, anim_time),
                        "is_loop": child.attrib.get("isLoop", "true").lower() == "true",
                        "frames": frames,
                    })
            elif child.tag in ("SpriteCurveAnimation", "SpriteSinPulseAnimation"):
                sp_ref = child.attrib.get("sprite", "")
                if sp_ref:
                    pulse_sprites.add(sp_ref)
            else:
                _walk_anims(child, cur_state)

    anims_root = root.find(".//Animations")
    if anims_root is not None:
        _walk_anims(anims_root)
    else:
        for anim in root.iter("SpriteAnimation"):
            frames = [_parse_int_pair(f.text, (0, 0)) for f in anim.findall("Frame") if f.text and "," in f.text]
            if frames:
                animations.append({
                    "name": anim.attrib.get("name", ""),
                    "sprite": anim.attrib.get("sprite", ""),
                    "play_on_state": anim.attrib.get("playOnState", ""),
                    "anim_time_ms": max(150, int(_safe_float(anim.attrib.get("animTime"), 600.0))),
                    "is_loop": anim.attrib.get("isLoop", "true").lower() == "true",
                    "frames": frames,
                })

    # 3. RenderOptions
    render_options: dict[str, str] = {}
    for ro in root.iter("RenderOptions"):
        for s in ro.iter("Set"):
            k = s.attrib.get("name", "")
            if k:
                render_options[k] = (s.text or "").strip()

    # 4. Collect RenderRules: walk recursively propagating <Group onState="..."> AND <StopIf> style/variant guards!
    render_layers: list[dict[str, Any]] = []
    ps_stage_from_rules: dict[str, tuple[str, str]] = {}
    held_states = {mode: _states_held_in(root, mode) for mode in ACTION_OF_MODE}
    arm_poses = {mode: _parse_arm_pose(root, mode, held) for mode, held in held_states.items()}
    rr = root.find("RenderRules")
    if rr is not None:
        grounded = _surroundings_stand_on_ground(rr)

        def _walk_rule(
            node: ET.Element,
            rule: ET.Element,
            inherited_state: str = "",
            inherited_variant: str = "",
            hand_transforms: tuple[ET.Element, ...] = (),
        ) -> None:
            rtag = rule.tag
            local_variant = _extract_variant_from_stopif(node) or inherited_variant
            for ch in node:
                cur_state = ch.attrib.get("onState") or ch.attrib.get("onAction") or inherited_state
                if ch.tag == "ParticleSystemUpdate":
                    ps_name = ch.attrib.get("name", "")
                    if ps_name:
                        ps_stage_from_rules.setdefault(ps_name, (rtag, cur_state))
                elif ch.tag in ("Translate", "Rotate"):
                    hand_transforms += (ch,)
                elif ch.tag == "SpriteRender":
                    sname = ch.attrib.get("name", "")
                    if sname and sname in sprites:
                        fx, fy = _parse_int_pair(ch.attrib.get("flip"), (0, 0))
                        ox, oy = _parse_int_pair(ch.attrib.get("offset"), (0, 0))
                        sx, sy = _parse_float_pair(ch.attrib.get("scale"), (1.0, 1.0))
                        align = (
                            ch.attrib.get("alignmentRight")
                            or ch.attrib.get("alignment")
                            or ch.attrib.get("alignmentLeft")
                            or "CENTER"
                        ).upper()
                        placements: dict[str, tuple[int, int, float]] = {}
                        if rtag in HAND_SLOT_ORIGINS:
                            placements = {
                                mode: _hand_placement(rule, hand_transforms, (ox, oy), arm_poses[mode], mode, held_states[mode])
                                for mode in ACTION_OF_MODE
                            }
                            ox, oy, _ = placements["IDLE"]
                        elif rtag in SURROUNDING_RULES and grounded:
                            oy += FEET_Y
                        render_layers.append({
                            "rule": rtag,
                            "order": LAYER_ORDER.get(rtag, 50),
                            "sprite": sname,
                            "offset": (ox, oy),
                            "placements": placements,
                            "flip_x": fx != 0,
                            "flip_y": fy != 0,
                            "scale": (max(0.25, min(2.5, sx)), max(0.25, min(2.5, sy))),
                            "on_state": cur_state,
                            "alignment": align,
                            "variant": local_variant,
                        })
                elif ch.tag != "StopIf":
                    _walk_rule(ch, rule, cur_state, local_variant, hand_transforms)

        for rule in rr:
            _walk_rule(rule, rule, rule.attrib.get("onState", ""))
    render_layers.sort(key=lambda ly: ly["order"])

    # 5. ParticleSystems (enriched with RenderRules stage triggers!)
    particles: list[dict[str, Any]] = []
    for ps in root.iter("ParticleSystem"):
        pname = ps.attrib.get("name", "")
        stage = ps.attrib.get("updateStage", "")
        state = ps.attrib.get("updateState", "")
        if not stage and pname in ps_stage_from_rules:
            stage, rule_state = ps_stage_from_rules[pname]
            if not state:
                state = rule_state
        secondary = ps.attrib.get("secondary", "")
        p_sets: dict[str, str] = {}
        e_sets: dict[str, str] = {}
        p_elem = ps.find("Particle")
        spawned = [secondary] if secondary else []
        if p_elem is not None:
            spawned += [(n.text or "").strip() for n in p_elem.iterfind("OnFinish/ParticleSystemName")]
            for s in p_elem.findall("Set"):
                if "name" in s.attrib:
                    p_sets[s.attrib["name"]] = (s.text or "").strip()
        aims_at_target = p_elem is not None and any(v.attrib.get("source") == "targetPos" for v in p_elem.iter("VectorTo"))
        e_elem = ps.find("Emitter")
        if e_elem is not None:
            for s in e_elem.findall("Set"):
                if "name" in s.attrib:
                    e_sets[s.attrib["name"]] = (s.text or "").strip()
        particles.append({
            "name": pname,
            "stage": stage,
            "state": state,
            "secondary": secondary,
            "spawns": spawned,
            "attachment": e_elem.attrib.get("attachment", "") if e_elem is not None else "",
            "aims_at_target": aims_at_target,
            "visible": _is_particle_visible(p_elem),
            "scale": _particle_scale(p_elem),
            "sprite": p_sets.get("sprite", ""),
            "is_beam": p_sets.get("isBeamParticle", "").lower() == "true",
            "blending": p_sets.get("blendingMode", ""),
            "use_gravity": p_sets.get("useGravity", "").lower() == "true",
            "rot_rate": _safe_float(p_sets.get("initialRotationRate"), 0.0),
            "offset": _parse_int_pair(e_sets.get("offset"), (0, 0)),
            "count": e_sets.get("particlesPerEmission", "1"),
        })

    # 6. StateMachines
    states: list[str] = []
    for st in root.iter("State"):
        if st.attrib.get("name") and st.attrib["name"] not in states:
            states.append(st.attrib["name"])

    return {
        "filename": xml_path.name,
        "sprites": sprites,
        "animations": animations,
        "pulse_sprites": sorted(pulse_sprites),
        "render_options": render_options,
        "particles": particles,
        "render_layers": render_layers,
        "arm_poses": arm_poses,
        "states": states,
    }


def summarize_item_effects(
    item: dict[str, Any] | None,
    renderer_data: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a crisp, human-readable list of all visual/gameplay effects an item has."""
    effects: list[str] = []
    tags: list[str] = []

    if item:
        if item.get("hit_fx_name"):
            dur = int(item.get("hit_fx_duration_ms") or 0)
            effects.append(f"**Hit FX:** `{item['hit_fx_name']}`" + (f" ({dur / 1000:.1f}s)" if dur else ""))
            tags.append("Hit FX")
        if item.get("extra_file") and (".wav" in item["extra_file"].lower() or ".ogg" in item["extra_file"].lower()):
            effects.append(f"**Custom Audio:** `{Path(item['extra_file']).name}`")
            tags.append("Custom SFX")
        if int(item.get("light_range") or 0) > 0:
            effects.append(f"**Light Source:** emits light (range {item['light_range']})")
            tags.append("Light")
        if int(item.get("is_rayman") or 0) > 0:
            effects.append("**Multi-Tile Punch (Rayman-style)**")
            tags.append("Multi-Punch")
        if int(item.get("can_sit") or 0) > 0:
            effects.append("**Sittable / Chair**")
        if item.get("punch_options"):
            effects.append(f"**Punch Options:** `{item['punch_options'][:100]}`")
        if item.get("extra_options"):
            effects.append(f"**Extra Options:** `{item['extra_options'][:100]}`")

    if renderer_data:
        opts = renderer_data.get("render_options") or {}
        if opts.get("IsCar", "").lower() == "true" or opts.get("IsRv", "").lower() == "true":
            effects.append("**Vehicle / Car Mount** (custom driving animation)")
            tags.append("Vehicle")
        elif opts.get("IsRidingBird", "").lower() == "true":
            effects.append("**Mount / Riding Effect**")
            tags.append("Mount")
        if opts.get("HasDeathParticles", "").lower() == "true" or opts.get("HideAngelOnDeath", "").lower() == "true":
            effects.append("**Custom Death Effect**")
            tags.append("Death FX")
        if opts.get("IgnoreDefaultDestroyedTileEffect", "").lower() == "true":
            effects.append("**Custom Tile-Break Effect**")
            tags.append("Break FX")
        if renderer_data.get("pulse_sprites"):
            effects.append(f"**Glow / Pulse Animation:** {len(renderer_data['pulse_sprites'])} layer(s)")
            tags.append("Glow Pulse")

        ps_groups: dict[str, list[str]] = {}
        for ps in renderer_data.get("particles") or []:
            stage = ps.get("stage") or ""
            state = ps.get("state") or ""
            if state and stage in ("AddClothingParticles", "Update", ""):
                short_state = state.split(".")[-1]
                label = f"{short_state} Particle FX"
            else:
                label = STAGE_LABELS.get(stage, stage or "Secondary FX")
            desc_parts = [ps["name"].replace("ps_", "")]
            if ps.get("is_beam"):
                desc_parts.append("beam")
            if ps.get("use_gravity"):
                desc_parts.append("burst/shrapnel")
            if ps.get("blending") == "ADDITIVE":
                desc_parts.append("glow")
            ps_groups.setdefault(label, []).append(" · ".join(desc_parts))

        for label, items_desc in list(ps_groups.items())[:6]:
            effects.append(f"**{label}:** {', '.join(items_desc[:3])}")
            tags.append(label)

        states = renderer_data.get("states") or []
        if states:
            effects.append(f"**Animation States:** `{'`, `'.join(states[:8])}`")

    return {
        "has_effects": bool(effects),
        "effects": effects[:10],
        "tags": list(dict.fromkeys(tags))[:8],
        "summary": "\n".join(f"• {e}" for e in effects[:8]) if effects else "Standard item (no custom renderer or special FX).",
    }


def _state_tokens(state: str) -> list[tuple[str, str]]:
    """Split `Action.Idle|Action.Walk` into lowercase `(state_machine, value)` pairs."""
    pairs = [t.strip().lower().rpartition(".") for t in state.split("|") if t.strip()]
    return [(machine, value) for machine, _, value in pairs]


def _is_resting(value: str) -> bool:
    return value in ("no", "false", "off", "idle") or value.startswith("none")


def _is_punching(machine: str, value: str) -> bool:
    return "punch" in machine + value and not _is_resting(value)


def _is_outside_punch(state: str) -> bool:
    """True for states that also (or only) run while not punching, e.g. `Punch.No` or `IDLE|WALK|PUNCH`."""
    tokens = _state_tokens(state)
    return any("punch" in m + v for m, v in tokens) and not all(_is_punching(m, v) for m, v in tokens)


def _classify_particle(ps: dict[str, Any]) -> str:
    """Bucket a particle system into PUNCH, BREAK, or VFX."""
    stage = (ps.get("stage") or "").lower()
    state = (ps.get("state") or "").lower()
    name = (ps.get("name") or "").lower()
    if any(k in stage for k in ("destroyed", "damaged", "killed")) or any(
        k in name for k in ("break", "destroy", "shrapnel", "explosion", "hit_", "death", "kill")
    ):
        return "BREAK"
    if _is_outside_punch(state):
        return "VFX"
    if "punch" in stage or "punch" in state or any(k in name for k in ("punch", "muzzle", "laser", "beam", "slash")):
        return "PUNCH"
    return "VFX"


def split_particles(
    particles: list[dict[str, Any]],
    sprites: dict[str, dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Sort drawable particle systems into `(punch, vfx, break)`; systems spawned by a punch stay with the punch."""
    by_name = {ps["name"]: ps for ps in particles}
    groups: dict[str, list[dict[str, Any]]] = {"PUNCH": [], "VFX": [], "BREAK": []}
    punch_children: set[str] = set()
    for ps in particles:
        if _classify_particle(ps) == "PUNCH":
            punch_children.update(n for n in ps["spawns"] if n in by_name and not by_name[n]["stage"])
    for ps in particles:
        if ps["sprite"] in sprites and ps["name"] not in punch_children:
            groups[_classify_particle(ps)].append(ps)
    return groups["PUNCH"], groups["VFX"], groups["BREAK"]


PUNCH_STAGE_ORDER = ("onpunchbegin", "onpunchstart", "", "onpunchstop", "onpunchend")


def plan_punch_fx(
    punch_ps: list[dict[str, Any]],
    particles: list[dict[str, Any]],
    sprites: dict[str, dict[str, Any]],
) -> dict[str, list[dict[str, Any]]]:
    """Assign every punch particle system one role in the sequence muzzle -> beam/projectile -> impact -> trail."""
    by_name = {ps["name"]: ps for ps in particles}
    plan: dict[str, list[dict[str, Any]]] = {"muzzle": [], "beam": [], "projectile": [], "impact": [], "trail": [], "burst": []}

    def add(role: str, ps: dict[str, Any], limit: int) -> None:
        seen = {p["sprite"] for p in plan[role]}
        if ps["visible"] and ps["sprite"] in sprites and ps["sprite"] not in seen and len(seen) < limit:
            plan[role].append(ps)

    def stage_rank(ps: dict[str, Any]) -> int:
        stage = ps["stage"].lower()
        return PUNCH_STAGE_ORDER.index(stage if stage in PUNCH_STAGE_ORDER else "")

    for ps in sorted(punch_ps, key=stage_rank):
        if ps["is_beam"]:
            add("beam", ps, 2)
        elif ps["attachment"].startswith("targetPos"):
            add("impact", ps, 3)
        elif ps["aims_at_target"] or ps["attachment"] == "contextRotation":
            add("projectile", ps, 3)
        elif any(ps["name"] in other["spawns"] for other in punch_ps):
            continue
        else:
            add("muzzle", ps, 2)
        for child in ps["spawns"]:
            if child in by_name:
                add("trail" if child == ps["secondary"] else "burst", by_name[child], 1)
    return plan


def _scale_sprite(img: Image.Image, factor: float, max_side: int) -> Image.Image:
    factor = min(factor, max_side / max(img.width, img.height))
    return img.resize(
        (max(2, round(img.width * factor)), max(2, round(img.height * factor))), Image.Resampling.NEAREST
    )


def _paste_centered(tile: Image.Image, img: Image.Image, cx: float, cy: float) -> None:
    layer = Image.new("RGBA", tile.size, (0, 0, 0, 0))
    layer.paste(img, (round(cx - img.width / 2), round(cy - img.height / 2)))
    tile.alpha_composite(layer)


def make_punch_renderer(
    draw_actor: Callable[[int, int, int], Image.Image],
    plan: dict[str, list[dict[str, Any]]],
    grab: Callable[[str, tuple[int, int] | None], Image.Image | None],
    anim_by_sprite: dict[str, list[dict[str, Any]]],
) -> Callable[[int, int, int, int], tuple[Image.Image, str]]:
    """Play one punch per loop: wind-up, muzzle flash, shot crossing to the target, impact, then settling debris.

    `draw_actor(frame, width, height)` draws the item; it gets the left half when there are effects to show.
    """
    has_fx = any(plan.values())
    travels = bool(plan["projectile"])
    fire_frame = 2
    hit_frame = fire_frame + (4 if travels else 1)
    actor_frames: list[Image.Image] = []

    def sprite_at(ps: dict[str, Any], f_idx: int, factor: float, max_side: int) -> Image.Image | None:
        anims = anim_by_sprite.get(ps["sprite"])
        img = grab(ps["sprite"], anims[0]["frames"][f_idx % len(anims[0]["frames"])] if anims else None)
        if img is None or not _is_non_empty(img, min_pixels=4):
            return None
        return _scale_sprite(img, factor * ps["scale"], max_side)

    def render(f_idx: int, total: int, pw: int, ph: int) -> tuple[Image.Image, str]:
        actor_w = pw // 2 if has_fx else pw
        if not actor_frames:
            actor_frames.extend(draw_actor(i, actor_w, ph) for i in range(total))
        tile = Image.new("RGBA", (pw, ph), (0, 0, 0, 0))
        tile.alpha_composite(actor_frames[f_idx], (0, 0))
        if not has_fx:
            return tile, "PUNCH FX"

        muzzle_x = max((bb[2] for bb in (im.getbbox() for im in actor_frames) if bb), default=actor_w)
        target_x = pw - 34
        mid_y = ph / 2

        def lane_y(index: int, count: int) -> float:
            return mid_y + (index - (count - 1) / 2) * 30

        for i, ps in enumerate(plan["muzzle"]):
            age = f_idx - fire_frame
            if 0 <= age < 3 and (img := sprite_at(ps, f_idx, 2, 52)) is not None:
                _paste_centered(tile, _tint_alpha(img, (0.8, 1.0, 0.5)[age]), muzzle_x + 8, lane_y(i, len(plan["muzzle"])))

        for i, ps in enumerate(plan["beam"]):
            age = f_idx - fire_frame
            if 0 <= age < 5 and (img := sprite_at(ps, f_idx, 2, 64)) is not None:
                beam = img.resize((target_x - muzzle_x, img.height), Image.Resampling.NEAREST)
                beam = _tint_alpha(beam, (0.7, 1.0, 1.0, 0.8, 0.4)[age])
                _paste_centered(tile, beam, (muzzle_x + target_x) / 2, lane_y(i, len(plan["beam"])))

        for i, ps in enumerate(plan["projectile"]):
            age = f_idx - fire_frame
            if 0 <= age <= hit_frame - fire_frame and (img := sprite_at(ps, f_idx, 2, 52)) is not None:
                progress = age / (hit_frame - fire_frame)
                _paste_centered(
                    tile, img, muzzle_x + 14 + (target_x - muzzle_x - 14) * progress, lane_y(i, len(plan["projectile"]))
                )

        for i, ps in enumerate(plan["impact"]):
            age = f_idx - hit_frame - i * 2
            if 0 <= age < 3 and (img := sprite_at(ps, f_idx, 2, 60)) is not None:
                _paste_centered(tile, _tint_alpha(img, (1.0, 1.0, 0.5)[age]), target_x, mid_y)

        for ps in plan["trail"]:
            for k in range(5):
                age = f_idx - fire_frame - 1 - k // 2
                if 0 <= age < 6 and (img := sprite_at(ps, k, 2, 28)) is not None:
                    sway = math.sin((age + k) * 1.1) * 4
                    x = muzzle_x + 10 + (target_x - muzzle_x - 16) * k / 4 + sway
                    _paste_centered(tile, _tint_alpha(img, 1.0 - age / 6), x, mid_y + 6 + age * 7)

        for ps in plan["burst"]:
            age = f_idx - hit_frame
            if 0 <= age < 5 and (img := sprite_at(ps, f_idx, 2, 28)) is not None:
                faded = _tint_alpha(img, 1.0 - age / 5)
                for k in range(5):
                    angle = k / 5 * math.tau + 0.4
                    dist = 8 + age * 6
                    _paste_centered(
                        tile, faded, target_x + math.cos(angle) * dist, mid_y + math.sin(angle) * dist + age * age
                    )

        return tile, "PUNCH FX"

    return render


def _layer_matches_mode(layer: dict[str, Any], mode: str) -> bool:
    """Honor RenderRules `onState` so Idle/Moving/Punch layers don't collide on top of each other."""
    os_val = (layer.get("on_state") or "").lower()
    if not os_val:
        return True
    tokens = _state_tokens(os_val)
    if mode != "PUNCH" and all(_is_punching(m, v) for m, v in tokens):
        return False
    if mode == "PUNCH":
        if all("punch" in m and _is_resting(v) for m, v in tokens):
            return False
        if any(k in os_val for k in ("punch", "attack", "fire", "action")):
            return True
        if any(k in os_val for k in ("idle", "sleep", "punch.no")):
            return False
        return True
    if mode == "MOVE":
        if any(k in os_val for k in ("move", "moving", "walk", "jump", "fall", "dance", "fly")):
            return True
        if "idle" in os_val and "light" not in os_val:
            return False
        return True
    # IDLE / default mode
    if any(k in os_val for k in ("idle", "equip", "default", "punch.no", "off")):
        return True
    if any(k in os_val for k in ("punch.yes", "moving", "jump", "fall", "sleep")):
        return False
    return True


RESTING_STATE_PREFERENCE = ("idle", "none", "no", "false", "off", "equip", "default", "onground", "both", "right")
ACTIVE_STATE_WORDS: dict[str, tuple[str, ...]] = {
    "IDLE": (),
    "MOVE": ("move", "moving", "walk", "horizontal", "jump", "fall", "fly"),
    "PUNCH": ("punch", "attack", "fire"),
}


def _state_rank(machine: str, value: str, mode: str) -> int:
    """Lower is a better fit for `mode`; ties keep the XML order."""
    if mode == "PUNCH" and _is_punching(machine, value):
        return -1
    if any(word in value for word in ACTIVE_STATE_WORDS[mode]):
        return -1
    for rank, word in enumerate(RESTING_STATE_PREFERENCE):
        if value == word or (word in ("idle", "none") and value.startswith(word)):
            return rank
    busy = any(word in value for word in ("punch", "dance", "walk", "move", "zombie", "yes", "true"))
    return len(RESTING_STATE_PREFERENCE) + busy


def _is_dying_or_zombie(state: str) -> bool:
    tokens = _state_tokens(state)
    return bool(tokens) and all(
        any(word in machine + value for word in ("dying", "death", "zombie", "infected")) and not _is_resting(value)
        for machine, value in tokens
    )


def _resolve_states(layers: list[dict[str, Any]], mode: str) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """Layers that may show in `mode`, and the one value each of their state machines is held in."""
    living = [ly for ly in layers if not _is_dying_or_zombie(ly.get("on_state") or "")] or layers
    candidates = [ly for ly in living if _layer_matches_mode(ly, mode)] or living[:3]
    values: dict[str, list[str]] = {}
    for ly in candidates:
        for machine, value in _state_tokens(ly.get("on_state") or ""):
            values.setdefault(machine, []).append(value)
    return candidates, {m: min(vals, key=lambda v: _state_rank(m, v, mode)) for m, vals in values.items()}


def is_punch_anim(anim: dict[str, Any]) -> bool:
    text = (anim["name"] + anim["play_on_state"]).lower()
    if "punch.no" in anim["play_on_state"].lower():
        return False
    return any(k in text for k in ("punch.yes", "a_punch", "attack", "fire", "shoot")) or any(
        _is_punching(machine, value) for machine, value in _state_tokens(anim["play_on_state"])
    )


def move_label(anim: dict[str, Any]) -> str:
    """Panel caption for a movement animation, e.g. `JUMP`; one shared by several states is named after its movement."""
    values = [value for _, value in _state_tokens(anim["play_on_state"])]
    moving = [value for value in values if any(word in value for word in ACTIVE_STATE_WORDS["MOVE"])]
    return ((moving or values)[-1:] or [anim["name"].replace("a_", "")])[0].upper()


def select_active_layers(layers: list[dict[str, Any]], mode: str) -> list[dict[str, Any]]:
    """Layers visible in `mode`, with every state machine held in exactly one state."""
    candidates, current = _resolve_states(layers, mode)
    active = []
    for ly in candidates:
        tokens = _state_tokens(ly.get("on_state") or "")
        if not tokens or any(current[machine] == value for machine, value in tokens):
            active.append(ly)
    return active


def select_state_anims(
    anims: list[dict[str, Any]], layers: list[dict[str, Any]], mode: str
) -> list[dict[str, Any]]:
    """Drop animations of states the visible layers are not in; without this, jump frames play on walk layers."""
    _, current = _resolve_states(layers, mode)

    def plays(anim: dict[str, Any]) -> bool:
        tokens = [(m, v) for m, v in _state_tokens(anim["play_on_state"]) if m in current]
        return not tokens or any(current[m] == v for m, v in tokens)

    return [a for a in anims if plays(a)] or anims


def _aligned_top_left(ox: int, oy: int, w: int, h: int, alignment: str) -> tuple[int, int]:
    """Exact Growtopia SpriteRender alignment anchor math (verified against wing & 2-piece board XMLs)."""
    al = (alignment or "CENTER").upper()
    if "LEFT" in al:
        x0 = ox
    elif "RIGHT" in al:
        x0 = ox - w
    else:
        x0 = ox - w // 2

    if "UPPER" in al or al.startswith("UP_"):
        y0 = oy
    elif "DOWN" in al or "BOTTOM" in al:
        y0 = oy - h
    else:
        y0 = oy - h // 2
    return x0, y0


def layer_placement(layer: dict[str, Any], mode: str) -> tuple[int, int, float]:
    """Offset from the avatar center and clockwise angle of a layer in `mode`."""
    return (layer.get("placements") or {}).get(mode) or (*layer["offset"], 0.0)


def place_sprite(
    img: Image.Image, ox: int, oy: int, alignment: str, angle: float
) -> tuple[Image.Image, int, int]:
    """Turn a sprite around its anchor point and return it with its top-left corner."""
    x0, y0 = _aligned_top_left(ox, oy, img.width, img.height, alignment)
    if not angle:
        return img, x0, y0
    dx, dy = _turn(x0 + img.width / 2 - ox, y0 + img.height / 2 - oy, angle)
    turned = img.rotate(-angle, resample=Image.Resampling.NEAREST, expand=True)
    return turned, round(ox + dx - turned.width / 2), round(oy + dy - turned.height / 2)


def _compose_layers_native(
    layers: list[dict[str, Any]],
    sprites: dict[str, dict[str, Any]],
    grab: Callable[[str, tuple[int, int] | None], Image.Image | None],
    overrides: dict[str, tuple[int, int]],
    pulse_sprites: set[str],
    phase: float,
    mode: str,
    fallback_img: Image.Image | None = None,
) -> tuple[Image.Image, int, int, tuple[int, int, int, int]] | None:
    """Compose active RenderRules layers in native Growtopia world coordinates.

    Returns `(comp_img, min_x, min_y, world_visible_bbox)` where `world_visible_bbox`
    is `(wx0, wy0, wx1, wy1)` of actual non-empty pixels in world space.
    """
    active = select_active_layers(layers, mode)

    seen_pet_wearable: dict[str, str] = {}
    deduped: list[dict[str, Any]] = []
    for ly in active:
        spn = ly["sprite"]
        prev_rule = seen_pet_wearable.get(spn)
        if prev_rule and prev_rule != ly["rule"] and (prev_rule == "RenderPet" or ly["rule"] == "RenderPet"):
            continue
        seen_pet_wearable[spn] = ly["rule"]
        deduped.append(ly)
    active = deduped

    has_wearable = any(ly["rule"] in WEARABLE_RULES for ly in active)
    has_pet = any(ly["rule"] == "RenderPet" for ly in active)

    sprite_flips: dict[str, set[bool]] = {}
    for ly in active:
        sprite_flips.setdefault(ly["sprite"], set()).add(bool(ly["flip_x"]))

    drawn: list[tuple[Image.Image, int, int]] = []
    for ly in active:
        sname = ly["sprite"]
        sp_img = grab(sname, overrides.get(sname))
        if sp_img is None or not _is_non_empty(sp_img, min_pixels=4):
            continue
        if ly["flip_x"]:
            sp_img = sp_img.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
        if ly["flip_y"]:
            sp_img = sp_img.transpose(Image.Transpose.FLIP_TOP_BOTTOM)

        sx, sy = ly.get("scale", (1.0, 1.0))
        if abs(sx - 1.0) > 0.05 or abs(sy - 1.0) > 0.05:
            nw = max(4, int(round(sp_img.width * sx)))
            nh = max(4, int(round(sp_img.height * sy)))
            sp_img = sp_img.resize((nw, nh), Image.Resampling.NEAREST)

        if sname in pulse_sprites:
            alpha_p = 0.45 + 0.55 * (0.5 + 0.5 * math.sin(phase * math.tau))
            sp_img = _tint_alpha(sp_img, alpha_p)

        ox, oy, angle = layer_placement(ly, mode)
        align = ly.get("alignment") or "CENTER"

        if has_wearable and has_pet and ly["rule"] == "RenderPet" and ox == 0 and oy == 0:
            ox, oy = 74, -22

        if len(sprite_flips.get(sname, set())) == 2 and align == "CENTER" and ox == 0:
            ox = (-sp_img.width // 2 + 2) if not ly["flip_x"] else (sp_img.width // 2 - 2)

        drawn.append(place_sprite(sp_img, ox, oy, align, angle))

    if not drawn:
        if fallback_img is not None and _is_non_empty(fallback_img, min_pixels=4):
            drawn = [(fallback_img, 0, 0)]
        else:
            return None

    min_x = min(x0 for _, x0, _ in drawn)
    max_x = max(x0 + im.width for im, x0, _ in drawn)
    min_y = min(y0 for _, _, y0 in drawn)
    max_y = max(y0 + im.height for im, _, y0 in drawn)

    bw = max(1, max_x - min_x)
    bh = max(1, max_y - min_y)
    comp = Image.new("RGBA", (bw, bh), (0, 0, 0, 0))
    for im, x0, y0 in drawn:
        comp.alpha_composite(im, (x0 - min_x, y0 - min_y))

    vis = comp.getbbox()
    if not vis:
        return None
    world_vis = (min_x + vis[0], min_y + vis[1], min_x + vis[2], min_y + vis[3])
    return comp, min_x, min_y, world_vis


def _compute_locked_bounds(
    layers: list[dict[str, Any]],
    sprites: dict[str, dict[str, Any]],
    grab: Callable[[str, tuple[int, int] | None], Image.Image | None],
    override_frames: list[dict[str, tuple[int, int]]],
    mode: str,
    fallback_img: Image.Image | None = None,
) -> tuple[int, int, int, int] | None:
    """Compute ONE stable union world bounding box across all animation frames of a panel.

    Eliminates per-frame zoom popping (e.g. 2x <-> 1x when wings spread) and anchor jitter!
    """
    ux0 = uy0 = 10**9
    ux1 = uy1 = -(10**9)
    seen_ov: set[tuple[tuple[str, tuple[int, int]], ...]] = set()
    samples = override_frames or [{}]
    for ov in samples:
        sig = tuple(sorted(ov.items()))
        if sig in seen_ov:
            continue
        seen_ov.add(sig)
        res = _compose_layers_native(layers, sprites, grab, ov, set(), 0.0, mode, fallback_img=fallback_img)
        if res is None:
            continue
        _, _, _, (wx0, wy0, wx1, wy1) = res
        ux0 = min(ux0, wx0)
        uy0 = min(uy0, wy0)
        ux1 = max(ux1, wx1)
        uy1 = max(uy1, wy1)
    if ux0 >= ux1 or uy0 >= uy1:
        return None
    return (ux0 - 2, uy0 - 2, ux1 + 2, uy1 + 2)


def _compose_layers_onto_tile(
    layers: list[dict[str, Any]],
    sprites: dict[str, dict[str, Any]],
    grab: Callable[[str, tuple[int, int] | None], Image.Image | None],
    overrides: dict[str, tuple[int, int]],
    pulse_sprites: set[str],
    phase: float,
    mode: str,
    tile_w: int,
    tile_h: int,
    scale: int,
    fallback_img: Image.Image | None = None,
    locked_bounds: tuple[int, int, int, int] | None = None,
) -> Image.Image:
    """Render an item's RenderRules layers cleanly centered inside a showcase tile with locked scale & anchor."""
    native = _compose_layers_native(layers, sprites, grab, overrides, pulse_sprites, phase, mode, fallback_img=fallback_img)
    if native is None:
        return Image.new("RGBA", (tile_w, tile_h), (0, 0, 0, 0))
    comp, min_x, min_y, (wx0, wy0, wx1, wy1) = native

    if locked_bounds is not None:
        bx0, by0, bx1, by1 = locked_bounds
    else:
        bx0, by0, bx1, by1 = wx0 - 2, wy0 - 2, wx1 + 2, wy1 + 2

    bw = max(1, bx1 - bx0)
    bh = max(1, by1 - by0)
    framed = Image.new("RGBA", (bw, bh), (0, 0, 0, 0))
    dx = min_x - bx0
    dy = min_y - by0
    # Safe paste if a frame slightly exceeds locked bounds
    sx0 = max(0, -dx)
    sy0 = max(0, -dy)
    sx1 = min(comp.width, bw - dx)
    sy1 = min(comp.height, bh - dy)
    if sx1 > sx0 and sy1 > sy0:
        framed.alpha_composite(comp.crop((sx0, sy0, sx1, sy1)), (max(0, dx), max(0, dy)))

    # Constant crisp nearest-neighbor scaling inside tile_w x tile_h
    fit_scale = min(scale, max(1, (tile_w - 6) // bw), max(1, (tile_h - 6) // bh))
    if bw * fit_scale > tile_w - 6 or bh * fit_scale > tile_h - 6:
        ratio = min((tile_w - 6) / bw, (tile_h - 6) / bh)
        scaled = framed.resize((max(4, int(round(bw * ratio))), max(4, int(round(bh * ratio)))), Image.Resampling.NEAREST)
    else:
        scaled = framed.resize((bw * fit_scale, bh * fit_scale), Image.Resampling.NEAREST)
    out = Image.new("RGBA", (tile_w, tile_h), (0, 0, 0, 0))
    out.alpha_composite(scaled, ((tile_w - scaled.width) // 2, (tile_h - scaled.height) // 2))
    return out


def _render_showcase_board_gif(
    title: str,
    stages: list[dict[str, Any]],
    num_frames: int = 12,
    frame_ms: int = 125,
) -> bytes:
    """Assemble sorted stage panels into ONE crisp, dark-obsidian, watermarked looping GIF (up to 9 panels)."""
    stages = stages[:9]
    n = len(stages)
    if n <= 3:
        cols, rows = n, 1
    elif n == 4:
        cols, rows = 2, 2
    elif n <= 6:
        cols, rows = 3, 2
    else:
        cols, rows = 3, 3

    panel_w = 224
    panel_h = 156
    label_h = 22
    cell_w = panel_w
    cell_h = panel_h + label_h
    gap = 10
    pad_x = 14
    header_h = 34 if title else 12
    footer_h = 44

    board_w = max(300, pad_x * 2 + cols * cell_w + (cols - 1) * gap)
    board_h = header_h + rows * cell_h + (rows - 1) * gap + 12 + footer_h

    f_hdr = _load_font(14, bold=True)
    f_lbl = _load_font(11, bold=True)
    f_wm_title = _load_font(13, bold=True)
    f_wm_inv = _load_font(10, bold=False)

    # Pre-render static chrome + subtle diagonal watermark once for speed & zero shimmer!
    base_bg = Image.new("RGBA", (board_w, board_h), (11, 15, 23, 255))
    diag = _make_diagonal_stamp(board_w, board_h - footer_h, title_size=14, invite_size=9, alpha=22)
    base_bg.alpha_composite(diag, (0, 0))

    draw_bg = ImageDraw.Draw(base_bg)
    if title:
        tw, th = _text_size(draw_bg, title[:42], f_hdr)
        draw_bg.text(((board_w - tw) // 2, (header_h - th) // 2 + 1), title[:42], font=f_hdr, fill=(238, 244, 250, 235))

    # Draw subtle panel boxes
    panel_rects: list[tuple[int, int]] = []
    for idx in range(n):
        r = idx // cols
        c = idx % cols
        # Center last row if partially filled
        items_in_row = min(cols, n - r * cols)
        row_total_w = items_in_row * cell_w + (items_in_row - 1) * gap
        row_x0 = (board_w - row_total_w) // 2
        px = row_x0 + c * (cell_w + gap)
        py = header_h + r * (cell_h + gap)
        panel_rects.append((px, py))
        draw_bg.rounded_rectangle(
            [px, py, px + cell_w, py + cell_h],
            radius=8,
            fill=(16, 22, 34, 215),
            outline=(46, 58, 78, 190),
            width=1,
        )
        draw_bg.line([(px + 8, py + panel_h), (px + cell_w - 8, py + panel_h)], fill=(46, 58, 78, 130), width=1)

    # Clean Growtopia Uncovered footer bar
    fy = board_h - footer_h
    draw_bg.rectangle([0, fy, board_w, board_h], fill=(8, 11, 18, 235))
    draw_bg.line([(12, fy), (board_w - 12, fy)], fill=(255, 255, 255, 34), width=1)
    wtw, wth = _text_size(draw_bg, WATERMARK_TITLE, f_wm_title)
    wiw, _ = _text_size(draw_bg, WATERMARK_INVITE, f_wm_inv)
    draw_bg.text(((board_w - wtw) // 2, fy + 6), WATERMARK_TITLE, font=f_wm_title, fill=(240, 245, 250, 205))
    draw_bg.text(((board_w - wiw) // 2, fy + 10 + wth), WATERMARK_INVITE, font=f_wm_inv, fill=(180, 205, 225, 180))

    gif_frames: list[Image.Image] = []
    for f_idx in range(num_frames):
        frame = base_bg.copy()
        d = ImageDraw.Draw(frame)
        for s_idx, st in enumerate(stages):
            px, py = panel_rects[s_idx]
            img_frame, sub_label = st["render"](f_idx, num_frames, panel_w, panel_h)
            frame.alpha_composite(img_frame, (px, py))
            lbl = sub_label or st["label"]
            bb = d.textbbox((0, 0), lbl, font=f_lbl)
            lw, lh = bb[2] - bb[0], bb[3] - bb[1]
            accent = st.get("accent", (195, 210, 228, 225))
            d.text((px + (cell_w - lw) // 2 - bb[0], py + panel_h + (label_h - lh) // 2 - bb[1]), lbl, font=f_lbl, fill=accent)
        gif_frames.append(frame.convert("RGB").convert("P", palette=Image.Palette.ADAPTIVE, colors=255))

    buf = io.BytesIO()
    gif_frames[0].save(
        buf,
        format="GIF",
        save_all=True,
        append_images=gif_frames[1:],
        duration=[frame_ms] * num_frames,
        loop=0,
        optimize=False,
    )
    return buf.getvalue()


def render_renderer_gif(
    renderer_data: dict[str, Any],
    load_sheet: Callable[[str], Image.Image | None],
    scale: int = 3,
    item_title: str = "",
    fallback_item: dict[str, Any] | None = None,
) -> tuple[bytes, int] | None:
    """Render a sorted multi-stage showcase GIF covering all item animations, punch VFX, passive VFX & break FX!"""
    sprites = renderer_data.get("sprites") or {}
    animations = renderer_data.get("animations") or []
    render_layers = renderer_data.get("render_layers") or []
    particles = renderer_data.get("particles") or []
    pulse_sprites = set(renderer_data.get("pulse_sprites") or [])

    if not sprites:
        return None

    primary_layers = [ly for ly in render_layers if ly["sprite"] in sprites]
    if not primary_layers:
        first_name = next(iter(sprites))
        primary_layers = [{
            "rule": "Default",
            "order": 50,
            "sprite": first_name,
            "offset": (0, 0),
            "flip_x": False,
            "flip_y": False,
            "scale": (1.0, 1.0),
            "on_state": "",
            "alignment": "CENTER",
            "variant": "",
        }]
    primary_names = {ly["sprite"] for ly in primary_layers}

    # Partition layers cleanly by form/version so Pet, Transform, Style Variants & Wearable NEVER hide each other!
    wearable_layers = [ly for ly in primary_layers if ly["rule"] not in ("RenderPet", "RenderTransform")]
    pet_layers = [ly for ly in primary_layers if ly["rule"] == "RenderPet"]
    transform_layers = [ly for ly in primary_layers if ly["rule"] == "RenderTransform"]
    # When a sprite only exists in RenderPet AND RenderChestItem with mutually exclusive onState (Slayer7sNevermore), don't duplicate it!
    if pet_layers and wearable_layers:
        pet_sps = {ly["sprite"] for ly in pet_layers}
        wear_sps = {ly["sprite"] for ly in wearable_layers}
        if pet_sps == wear_sps:
            pet_layers = []

    has_dual_pet = bool(wearable_layers and pet_layers)
    has_transform = bool(transform_layers)
    base_layers = wearable_layers or primary_layers

    # Detect customizable multi-style variants (`InfinityCAPE.xml`, `WingsOfInfinity.xml`, etc.)
    variant_names = list(dict.fromkeys(ly.get("variant", "") for ly in base_layers if ly.get("variant")))
    has_variants = len(variant_names) >= 2

    sheet_cache: dict[str, Image.Image | None] = {}

    def get_sheet(file_ref: str) -> Image.Image | None:
        clean_ref = file_ref.strip().replace("\\", "/").lstrip("/")
        key = clean_ref.lower()
        if key not in sheet_cache:
            sheet_cache[key] = load_sheet(clean_ref)
        return sheet_cache[key]

    fallback_img: Image.Image | None = None
    if fallback_item and fallback_item.get("texture"):
        fb_sh = get_sheet(str(fallback_item["texture"]))
        if fb_sh is not None:
            cs = guess_cell_size(str(fallback_item["texture"]), fb_sh.width, fb_sh.height)
            fallback_img = _crop_rect(fb_sh, int(fallback_item.get("texture_x") or 0), int(fallback_item.get("texture_y") or 0), cs, cs)

    def grab(sp_name: str, frame_xy: tuple[int, int] | None = None) -> Image.Image | None:
        sp = sprites.get(sp_name)
        if not sp:
            return None
        fref = sp.get("file") or ""
        if not fref:
            return fallback_img
        sh = get_sheet(fref)
        if sh is None:
            return None
        fx, fy = frame_xy if frame_xy is not None else sp["frame"]
        return _crop_rect(sh, fx, fy, sp["tw"], sp["th"])

    anim_by_sprite: dict[str, list[dict[str, Any]]] = {}
    for a in animations:
        anim_by_sprite.setdefault(a["sprite"], []).append(a)

    idle_anims = [
        a for a in animations
        if a["sprite"] in primary_names
        and any(k in (a["name"] + a["play_on_state"]).lower() for k in ("idle", "equip", "blink", "sleep", "punch.no"))
    ]
    move_anims = [
        a for a in animations
        if a["sprite"] in primary_names
        and any(k in (a["name"] + a["play_on_state"]).lower() for k in ("move", "walk", "jump", "fall", "dance", "fly"))
    ]
    punch_anims = [
        a for a in animations
        if a["sprite"] in primary_names
        and is_punch_anim(a)
    ]
    other_primary = [a for a in animations if a["sprite"] in primary_names and a not in idle_anims and a not in move_anims and a not in punch_anims]
    if not idle_anims and other_primary:
        idle_anims = other_primary

    move_anims = select_state_anims(move_anims, base_layers, "MOVE")

    # Detect alternate form/mode states (e.g. AnomalyAura Dark vs Light; CloakofChaos Ground vs Hover; Beatmaster Low/Med/High)
    alt_form_anims: dict[str, list[dict[str, Any]]] = {}
    for a in animations:
        if a["sprite"] not in primary_names:
            continue
        ps_low = (a["play_on_state"] or "").lower()
        for kw, lbl in ALT_FORM_KEYWORDS:
            if kw in ps_low:
                alt_form_anims.setdefault(lbl, []).append(a)
                break
    # Only promote alt forms if >= 2 distinct forms exist (e.g., DARK + LIGHT or GROUND + HOVER)
    has_alt_forms = len(alt_form_anims) >= 2 and not has_variants

    punch_ps, vfx_ps, break_ps = split_particles(particles, sprites)

    stages: list[dict[str, Any]] = []

    idle_by_sp: dict[str, list[tuple[tuple[int, int], str]]] = {}
    idle_anims_sorted = sorted(
        idle_anims,
        key=lambda a: (0 if "idle" in a["name"].lower() or "equip" in a["name"].lower() else 1 if "blink" in a["name"].lower() else 2),
    )
    for a in idle_anims_sorted:
        raw_st = a["play_on_state"].split(".")[-1] if a["play_on_state"] else a["name"].replace("a_", "")
        lbl = raw_st.upper()[:14]
        if lbl in ("YES", "NO", "TRUE", "FALSE", "DEFAULT", ""):
            lbl = "IDLE"
        reps = 2 if len(a["frames"]) == 1 and len(idle_anims_sorted) > 1 else 1
        bucket = idle_by_sp.setdefault(a["sprite"], [])
        for _ in range(reps):
            for fxy in a["frames"]:
                bucket.append((fxy, f"IDLE · {lbl}" if lbl not in ("IDLE", "EQUIP") else lbl))

    num_frames = 12

    # -------- STAGE GROUP A: CUSTOMIZABLE MULTI-STYLE VARIANTS (Cloak of Infinity, Wings of Infinity, etc.) --------
    if has_variants:
        shared_ly = [ly for ly in base_layers if not ly.get("variant")]
        idle_ovs = [{spn: seq[i % len(seq)][0] for spn, seq in idle_by_sp.items()} for i in range(num_frames)]
        for vname in variant_names[:4]:
            v_layers = shared_ly + [ly for ly in base_layers if ly.get("variant") == vname]
            v_bounds = _compute_locked_bounds(v_layers, sprites, grab, idle_ovs, "IDLE", fallback_img=fallback_img)
            def _make_var_renderer(v_ly: list[dict[str, Any]], v_lbl: str, lb: tuple[int, int, int, int] | None):
                def _r(f_idx: int, total: int, pw: int, ph: int) -> tuple[Image.Image, str]:
                    phase = f_idx / max(1, total)
                    ov = {spn: seq[f_idx % len(seq)][0] for spn, seq in idle_by_sp.items()}
                    im = _compose_layers_onto_tile(
                        v_ly, sprites, grab, ov, pulse_sprites, phase, "IDLE", pw, ph, scale,
                        fallback_img=fallback_img, locked_bounds=lb,
                    )
                    return im, f"STYLE · {v_lbl}"
                return _r
            stages.append({"label": f"STYLE · {vname}", "accent": (160, 225, 255, 230), "render": _make_var_renderer(v_layers, vname, v_bounds)})

    # -------- STAGE GROUP B: ALTERNATE FORM STATES (Dark/Light, Ground/Hover, Low/Med/High) --------
    elif has_alt_forms:
        for flbl, fanims in list(alt_form_anims.items())[:4]:
            f_by_sp: dict[str, list[tuple[int, int]]] = {}
            for a in fanims:
                for fxy in a["frames"]:
                    f_by_sp.setdefault(a["sprite"], []).append(fxy)
            f_state_tokens = {a["play_on_state"].lower() for a in fanims if a["play_on_state"]}
            f_layers = [
                ly for ly in base_layers
                if not ly.get("on_state") or any(st in ly["on_state"].lower() or ly["on_state"].lower() in st for st in f_state_tokens)
            ] or base_layers
            f_ovs = [{spn: seq[i % len(seq)] for spn, seq in f_by_sp.items()} for i in range(num_frames)]
            f_bounds = _compute_locked_bounds(f_layers, sprites, grab, f_ovs, "IDLE", fallback_img=fallback_img)
            def _make_form_renderer(fl: list[dict[str, Any]], fsp: dict[str, list[tuple[int, int]]], lbl_f: str, lb: tuple[int, int, int, int] | None):
                def _r(f_idx: int, total: int, pw: int, ph: int) -> tuple[Image.Image, str]:
                    phase = f_idx / max(1, total)
                    ov = {spn: seq[f_idx % len(seq)] for spn, seq in fsp.items()}
                    im = _compose_layers_onto_tile(
                        fl, sprites, grab, ov, pulse_sprites, phase, "IDLE", pw, ph, scale,
                        fallback_img=fallback_img, locked_bounds=lb,
                    )
                    return im, f"FORM · {lbl_f}"
                return _r
            stages.append({"label": f"FORM · {flbl}", "accent": (160, 225, 255, 230), "render": _make_form_renderer(f_layers, f_by_sp, flbl, f_bounds)})

    # -------- STAGE GROUP C: STANDARD WEARABLE / IDLE PANEL (separated cleanly from Pet & Transform!) --------
    else:
        wear_label = "WINGS / WEARABLE" if has_dual_pet else ("NORMAL FORM" if has_transform else "IDLE")
        idle_ovs = [{spn: seq[i % len(seq)][0] for spn, seq in idle_by_sp.items()} for i in range(num_frames)]
        idle_bounds = _compute_locked_bounds(base_layers, sprites, grab, idle_ovs, "IDLE", fallback_img=fallback_img)
        def render_idle(f_idx: int, total: int, pw: int, ph: int) -> tuple[Image.Image, str]:
            phase = f_idx / max(1, total)
            ov: dict[str, tuple[int, int]] = {}
            sub = wear_label
            for spn, seq in idle_by_sp.items():
                fxy, s_lbl = seq[f_idx % len(seq)]
                ov[spn] = fxy
                if wear_label == "IDLE" and sub == "IDLE" and s_lbl != "IDLE":
                    sub = s_lbl
            im = _compose_layers_onto_tile(
                base_layers, sprites, grab, ov, pulse_sprites, phase, "IDLE", pw, ph, scale,
                fallback_img=fallback_img, locked_bounds=idle_bounds,
            )
            return im, sub

        stages.append({"label": wear_label, "accent": (160, 225, 255, 230), "render": render_idle})

    # -------- DEDICATED PET FORM PANEL (when item has BOTH wearable AND floating companion pet!) --------
    if has_dual_pet:
        pet_sps_set = {ly["sprite"] for ly in pet_layers}
        pet_idle_anims = [a for a in idle_anims if a["sprite"] in pet_sps_set] or [a for a in animations if a["sprite"] in pet_sps_set]
        pet_seq_by_sp: dict[str, list[tuple[int, int]]] = {}
        for a in pet_idle_anims:
            if "punch.yes" in (a["play_on_state"] or "").lower() and len(pet_idle_anims) > 1:
                continue
            for fxy in a["frames"]:
                pet_seq_by_sp.setdefault(a["sprite"], []).append(fxy)
        pet_ovs = [{spn: seq[i % len(seq)] for spn, seq in pet_seq_by_sp.items()} for i in range(num_frames)]
        pet_bounds = _compute_locked_bounds(pet_layers, sprites, grab, pet_ovs, "IDLE")

        def render_pet_form(f_idx: int, total: int, pw: int, ph: int) -> tuple[Image.Image, str]:
            phase = f_idx / max(1, total)
            ov = {spn: seq[f_idx % len(seq)] for spn, seq in pet_seq_by_sp.items()}
            im = _compose_layers_onto_tile(
                pet_layers, sprites, grab, ov, pulse_sprites, phase, "IDLE", pw, ph, scale, locked_bounds=pet_bounds
            )
            bob = int(round(math.sin(phase * math.tau) * 4))
            shifted = Image.new("RGBA", (pw, ph), (0, 0, 0, 0))
            shifted.alpha_composite(im, (0, max(-8, min(8, bob))))
            return shifted, "PET FORM"

        stages.append({"label": "PET FORM", "accent": (125, 211, 252, 235), "render": render_pet_form})

    # -------- DEDICATED TRANSFORM / MORPH FORM PANEL (BoneBike, MaverickArmor, Edward, etc.) --------
    if has_transform:
        tf_sps_set = {ly["sprite"] for ly in transform_layers}
        tf_anims = [a for a in animations if a["sprite"] in tf_sps_set]
        tf_seq_by_sp: dict[str, list[tuple[int, int]]] = {}
        for a in tf_anims:
            for fxy in a["frames"]:
                tf_seq_by_sp.setdefault(a["sprite"], []).append(fxy)
        tf_ovs = [{spn: seq[i % len(seq)] for spn, seq in tf_seq_by_sp.items()} for i in range(num_frames)]
        tf_bounds = _compute_locked_bounds(transform_layers, sprites, grab, tf_ovs, "IDLE")

        def render_transform_form(f_idx: int, total: int, pw: int, ph: int) -> tuple[Image.Image, str]:
            phase = f_idx / max(1, total)
            ov = {spn: seq[f_idx % len(seq)] for spn, seq in tf_seq_by_sp.items()}
            im = _compose_layers_onto_tile(
                transform_layers, sprites, grab, ov, pulse_sprites, phase, "IDLE", pw, ph, scale, locked_bounds=tf_bounds
            )
            return im, "TRANSFORM FORM"

        stages.append({"label": "TRANSFORM FORM", "accent": (216, 180, 254, 235), "render": render_transform_form})

    # -------- STAGE: MOVE / JUMP / DANCE (when present) --------
    if move_anims:
        move_by_sp: dict[str, list[tuple[tuple[int, int], str]]] = {}
        for a in move_anims:
            lbl = move_label(a)[:14]
            for fxy in a["frames"]:
                move_by_sp.setdefault(a["sprite"], []).append((fxy, lbl))
        move_sps_set = set(move_by_sp.keys())
        move_layers = [ly for ly in base_layers if ly["sprite"] in move_sps_set] or base_layers
        if has_variants and variant_names:
            shared_ly = [ly for ly in move_layers if not ly.get("variant")]
            move_layers = shared_ly + [ly for ly in move_layers if ly.get("variant") == variant_names[0]]
        move_ovs = [
            {
                **{spn: seq[i % len(seq)][0] for spn, seq in idle_by_sp.items()},
                **{spn: seq[i % len(seq)][0] for spn, seq in move_by_sp.items()},
            }
            for i in range(num_frames)
        ]
        move_bounds = _compute_locked_bounds(move_layers, sprites, grab, move_ovs, "MOVE", fallback_img=fallback_img)

        def render_move(f_idx: int, total: int, pw: int, ph: int) -> tuple[Image.Image, str]:
            phase = f_idx / max(1, total)
            ov: dict[str, tuple[int, int]] = {}
            sub = "MOVE"
            for spn, seq in idle_by_sp.items():
                ov[spn] = seq[f_idx % len(seq)][0]
            for spn, seq in move_by_sp.items():
                fxy, s_lbl = seq[f_idx % len(seq)]
                ov[spn] = fxy
                sub = s_lbl
            im = _compose_layers_onto_tile(
                move_layers, sprites, grab, ov, pulse_sprites, phase, "MOVE", pw, ph, scale,
                fallback_img=fallback_img, locked_bounds=move_bounds,
            )
            bob = int(round(math.sin(phase * math.tau) * 5))
            shifted = Image.new("RGBA", (pw, ph), (0, 0, 0, 0))
            shifted.alpha_composite(im, (0, max(-10, min(10, bob))))
            return shifted, "MOVE" if sub == "MOVE" else f"MOVE · {sub}"

        stages.append({"label": "MOVE / ACTION", "accent": (134, 239, 172, 230), "render": render_move})

    # -------- STAGE: PUNCH / ACTION + PUNCH VFX (when present) --------
    if punch_anims or punch_ps:
        punch_by_sp: dict[str, list[tuple[int, int]]] = {}
        for a in punch_anims:
            for fxy in a["frames"]:
                punch_by_sp.setdefault(a["sprite"], []).append(fxy)
        punch_actor_layers = (
            pet_layers
            if (has_dual_pet and any(ly["sprite"] in punch_by_sp for ly in pet_layers))
            else base_layers
        )
        if has_variants and variant_names:
            shared_ly = [ly for ly in punch_actor_layers if not ly.get("variant")]
            punch_actor_layers = shared_ly + [ly for ly in punch_actor_layers if ly.get("variant") == variant_names[0]]
        punch_ovs = [
            {
                **{spn: seq[i % len(seq)][0] for spn, seq in idle_by_sp.items()},
                **{spn: seq[i % len(seq)] for spn, seq in punch_by_sp.items()},
            }
            for i in range(num_frames)
        ]
        punch_bounds = _compute_locked_bounds(punch_actor_layers, sprites, grab, punch_ovs, "PUNCH", fallback_img=fallback_img)

        def draw_punch_actor(f_idx: int, w: int, h: int) -> Image.Image:
            return _compose_layers_onto_tile(
                punch_actor_layers, sprites, grab, punch_ovs[f_idx], pulse_sprites, f_idx / num_frames, "PUNCH", w, h, scale,
                fallback_img=fallback_img, locked_bounds=punch_bounds,
            )

        render_punch = make_punch_renderer(
            draw_punch_actor, plan_punch_fx(punch_ps, particles, sprites), grab, anim_by_sprite
        )
        stages.append({"label": "PUNCH FX", "accent": (253, 186, 116, 235), "render": render_punch})

    # -------- STAGE 4: PASSIVE VFX / AURA / TRAIL PARTICLES (when present) --------
    if vfx_ps:
        def render_vfx(f_idx: int, total: int, pw: int, ph: int) -> tuple[Image.Image, str]:
            tile = Image.new("RGBA", (pw, ph), (0, 0, 0, 0))
            cx, cy = pw // 2, ph // 2
            for idx_p, ps in enumerate(vfx_ps[:4]):
                sp_name = ps["sprite"]
                p_anims = anim_by_sprite.get(sp_name)
                fxy = p_anims[0]["frames"][f_idx % len(p_anims[0]["frames"])] if p_anims else None
                p_img = grab(sp_name, fxy)
                if p_img is None or not _is_non_empty(p_img, min_pixels=4):
                    continue
                p_sc = _scale_sprite(p_img, 2, 72)
                # Emit 3 orbiting / drifting particles smoothly across the loop
                for k in range(3):
                    t = ((f_idx / max(1, total)) + k / 3.0 + idx_p * 0.17) % 1.0
                    alpha = math.sin(t * math.pi)
                    part = _tint_alpha(p_sc, 0.25 + 0.75 * alpha)
                    if abs(ps.get("rot_rate", 0)) > 1:
                        part = part.rotate(-int(t * 360), resample=Image.Resampling.NEAREST, expand=True)
                    ang = (idx_p * 1.4 + k * 2.1 + t * 2.5)
                    rad = 18 + int(t * 28)
                    ox = cx + int(math.cos(ang) * rad) - part.width // 2
                    oy = cy + int(math.sin(ang) * (rad * 0.65)) - part.height // 2
                    if 0 <= ox <= pw - part.width and 0 <= oy <= ph - part.height:
                        tile.alpha_composite(part, (ox, oy))
            return tile, "VFX / TRAIL"

        stages.append({"label": "VFX / TRAIL", "accent": (196, 181, 253, 235), "render": render_vfx})

    # -------- STAGE 5: TILE-HIT / TILE-BREAK / DEATH FX (when present) --------
    if break_ps:
        # Resolve secondary trail sprite if any break particle spawns a trail (e.g. ps_explosionTrail)
        ps_by_name = {ps["name"]: ps for ps in particles}
        break_sprites: list[tuple[str, bool]] = []
        for ps in break_ps:
            break_sprites.append((ps["sprite"], bool(ps.get("use_gravity"))))
            sec = ps.get("secondary")
            if sec and sec in ps_by_name and ps_by_name[sec].get("sprite") in sprites:
                break_sprites.append((ps_by_name[sec]["sprite"], False))

        def render_break(f_idx: int, total: int, pw: int, ph: int) -> tuple[Image.Image, str]:
            tile = Image.new("RGBA", (pw, ph), (0, 0, 0, 0))
            cx, cy = pw // 2, ph // 2 - 4
            t = (f_idx % total) / max(1, total - 1)  # 0.0 -> 1.0 explosion arc

            # Draw faint target tile outline at center on early frames
            if t < 0.25:
                d = ImageDraw.Draw(tile)
                d.rectangle([cx - 18, cy - 18, cx + 18, cy + 18], outline=(120, 140, 170, int(140 * (1 - t * 4))), width=2)

            # Simulate 6 radial shrapnel/hit particles + secondary smoke trails
            primary_sp, uses_grav = break_sprites[0]
            p_anims = anim_by_sprite.get(primary_sp)
            for k in range(6):
                fxy = p_anims[0]["frames"][(f_idx + k) % len(p_anims[0]["frames"])] if p_anims else None
                p_img = grab(primary_sp, fxy)
                if p_img is None or not _is_non_empty(p_img, min_pixels=4):
                    continue
                p_sc = _scale_sprite(p_img, 2, 64)
                p_sc = p_sc.rotate(int(t * 240 * (1 if k % 2 == 0 else -1)), resample=Image.Resampling.NEAREST, expand=True)
                p_sc = _tint_alpha(p_sc, max(0.0, 1.0 - max(0.0, (t - 0.65) / 0.35)))
                ang = (k / 6.0) * math.tau + 0.35
                dist = 8 + t * 48
                grav_y = (t * t * 30) if uses_grav else 0
                px = cx + int(math.cos(ang) * dist) - p_sc.width // 2
                py = cy + int(math.sin(ang) * dist + grav_y) - p_sc.height // 2
                if 0 <= px <= pw - p_sc.width and 0 <= py <= ph - p_sc.height:
                    tile.alpha_composite(p_sc, (px, py))

            # Optional secondary trail/ring sprite
            if len(break_sprites) > 1:
                sec_sp = break_sprites[1][0]
                s_img = grab(sec_sp, None)
                if s_img is not None and _is_non_empty(s_img, min_pixels=4):
                    s_sc = _scale_sprite(s_img, 2, 72)
                    s_sc = _tint_alpha(s_sc, math.sin(t * math.pi) * 0.75)
                    tile.alpha_composite(s_sc, ((pw - s_sc.width) // 2, (ph - s_sc.height) // 2))

            return tile, "BREAK / HIT FX"

        stages.append({"label": "BREAK / HIT FX", "accent": (251, 113, 133, 235), "render": render_break})

    # Only produce a GIF if we actually have animation or multiple forms/stages (> 1 panel)
    has_idle_multi = any(len(seq) > 1 for seq in idle_by_sp.values())
    has_anim_frames = len(stages) > 1 or has_idle_multi or bool(move_anims) or bool(punch_anims) or bool(punch_ps) or bool(vfx_ps) or bool(break_ps) or bool(pulse_sprites)
    if not has_anim_frames:
        return None

    num_frames = 12
    title = item_title or Path(renderer_data.get("filename") or "Item").stem
    gif_bytes = _render_showcase_board_gif(title, stages, num_frames=num_frames, frame_ms=130)
    return gif_bytes, num_frames


def render_standard_item_gif(
    item: dict[str, Any],
    load_sheet: Callable[[str], Image.Image | None],
    scale: int = 4,
) -> tuple[bytes, int] | None:
    """Fallback GIF animator for non-XML multi-frame items (animated foregrounds, toggleables, wearables)."""
    tex = item.get("texture") or ""
    if not tex:
        return None
    sh = load_sheet(tex)
    if sh is None:
        return None
    cs = guess_cell_size(tex, sh.width, sh.height)
    tx, ty = int(item.get("texture_x") or 0), int(item.get("texture_y") or 0)
    spread = int(item.get("spread_type") or 0)
    action = int(item.get("action_type") or 0)

    span = 1
    if action == 21:  # Animated Foreground
        span = 4
    elif spread in (5, 7, 9):
        span = {5: 2, 7: 3, 9: 4}[spread]
    elif action == 20 and Path(tex).name.lower().startswith("player_") and "_icon" not in tex.lower():
        span = 2

    if span <= 1:
        return None

    raw_frames: list[Image.Image] = []
    for dx in range(span):
        if (tx + dx + 1) * cs > sh.width:
            break
        crop = crop_sprite_cell(sh, tx + dx, ty, cell_size=cs, scale=1)
        if _is_non_empty(crop):
            raw_frames.append(crop)

    if len(raw_frames) < 2:
        return None
    first_arr = np.array(raw_frames[0])
    if not any(np.any(np.array(fr) != first_arr) for fr in raw_frames[1:]):
        return None

    pad = 8
    w, h = cs + pad * 2, cs + pad * 2
    prepared: list[Image.Image] = []
    for fr in raw_frames:
        canvas = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        canvas.alpha_composite(fr, (pad, pad))
        up = canvas.resize((w * scale, h * scale), Image.Resampling.NEAREST)
        wm = apply_watermark(up, is_gif_frame=True)
        prepared.append(wm.convert("RGB").convert("P", palette=Image.Palette.ADAPTIVE, colors=255))

    buf = io.BytesIO()
    prepared[0].save(
        buf,
        format="GIF",
        save_all=True,
        append_images=prepared[1:],
        duration=[240] * len(prepared),
        loop=0,
        optimize=False,
    )
    return buf.getvalue(), len(prepared)
