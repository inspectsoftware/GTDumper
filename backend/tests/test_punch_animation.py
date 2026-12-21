"""Tests for punch FX sequencing, state selection and hand item placement."""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from gtdumper.parsers.item_animator import (
    HAND_SLOT_ORIGINS,
    make_punch_renderer,
    parse_item_renderer_full,
    plan_punch_fx,
    select_active_layers,
    split_particles,
)

RENDERER_XML = """<ItemRenderer>
  <Data>
    <Sprite name="s_hand" fileName="game/a.rttex" textureSize="32" frame="0,0"/>
    <Sprite name="s_flash" fileName="game/a.rttex" textureSize="32" frame="1,0"/>
    <Sprite name="s_shot" fileName="game/a.rttex" textureSize="32" frame="2,0"/>
    <Sprite name="s_hit" fileName="game/a.rttex" textureSize="32" frame="3,0"/>
    <ParticleSystems>
      <ParticleSystem name="ps_hit" updateState="Punch.Yes">
        <Emitter attachment="targetPos"/>
        <Particle><Set name="sprite">s_hit</Set></Particle>
      </ParticleSystem>
      <ParticleSystem name="ps_shot" updateState="Punch.Yes">
        <Emitter attachment="contextRotation"/>
        <Particle><Set name="sprite">s_shot</Set></Particle>
      </ParticleSystem>
      <ParticleSystem name="ps_flash" updateState="Punch.Yes">
        <Emitter attachment="handspotRoot"/>
        <Particle><Set name="sprite">s_flash</Set></Particle>
      </ParticleSystem>
    </ParticleSystems>
  </Data>
  <RenderRules>
    <RenderHandItem>
      <Translate>3,4</Translate>
      <SpriteRender name="s_hand"/>
    </RenderHandItem>
  </RenderRules>
</ItemRenderer>"""

COLORS = {"s_flash": (255, 0, 0, 255), "s_shot": (0, 255, 0, 255), "s_hit": (0, 0, 255, 255)}


def _parse_sample() -> dict:
    with tempfile.TemporaryDirectory() as td:
        path = Path(td) / "Sample.xml"
        path.write_text(RENDERER_XML, encoding="utf-8")
        return parse_item_renderer_full(path)


def _colors_shown(tile: Image.Image) -> set[str]:
    return {name for name, rgba in COLORS.items() if any(px[:3] == rgba[:3] and px[3] for _, px in tile.getcolors(10**6))}


def test_punch_effects_play_in_order() -> None:
    data = _parse_sample()
    punch, _, _ = split_particles(data["particles"], data["sprites"])
    plan = plan_punch_fx(punch, data["particles"], data["sprites"])
    assert [ps["sprite"] for ps in plan["muzzle"]] == ["s_flash"], plan
    assert [ps["sprite"] for ps in plan["projectile"]] == ["s_shot"], plan
    assert [ps["sprite"] for ps in plan["impact"]] == ["s_hit"], plan

    render = make_punch_renderer(
        lambda _frame, w, h: Image.new("RGBA", (w, h)),
        plan,
        lambda name, _frame: Image.new("RGBA", (32, 32), COLORS[name]),
        {},
    )
    shown = [_colors_shown(render(i, 12, 224, 156)[0]) for i in range(12)]
    assert shown[0] == set(), "the loop must start with a clean wind-up"
    first = {name: next(i for i, s in enumerate(shown) if name in s) for name in COLORS}
    assert first["s_flash"] <= first["s_shot"] < first["s_hit"], first
    assert all("s_flash" not in s for s in shown if "s_hit" in s), shown


def test_only_one_state_per_machine_is_drawn() -> None:
    layers = [
        {"sprite": name, "rule": "RenderHandItem", "on_state": state}
        for name, state in (("base", ""), ("rest", "Punch.No"), ("hit", "Punch.Yes"), ("left", "Facing.Left"), ("right", "Facing.Right"))
    ]
    idle = {ly["sprite"] for ly in select_active_layers(layers, "IDLE")}
    punch = {ly["sprite"] for ly in select_active_layers(layers, "PUNCH")}
    assert "rest" in idle and "hit" not in idle, idle
    assert "hit" in punch and "rest" not in punch, punch
    assert "base" in idle & punch
    assert len(idle & {"left", "right"}) == 1, idle


def test_hand_items_use_their_translate() -> None:
    layer = next(ly for ly in _parse_sample()["render_layers"] if ly["sprite"] == "s_hand")
    ox, oy = HAND_SLOT_ORIGINS["RenderHandItem"]
    assert tuple(layer["offset"]) == (ox + 3, oy + 4), layer


if __name__ == "__main__":
    test_punch_effects_play_in_order()
    test_only_one_state_per_machine_is_drawn()
    test_hand_items_use_their_translate()
    print("PASS: punch sequence, state selection and hand placement")
