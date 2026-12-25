"""Tests for punch FX sequencing, state selection and hand item placement."""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from gtdumper.parsers.item_animator import (
    FEET_Y,
    HAND_SLOT_ORIGINS,
    is_punch_anim,
    layer_placement,
    make_punch_renderer,
    move_label,
    parse_item_renderer_full,
    place_sprite,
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

PLANTED_SWORD_XML = """<ItemRenderer>
  <Data>
    <Sprite name="s_sword" fileName="game/a.rttex" textureSize="64,32" frame="0,0"/>
    <Sprite name="s_shards" fileName="game/a.rttex" textureSize="32" frame="1,0"/>
    <StateMachines>
      <StateMachine name="Motion">
        <States><State name="Idle"/><State name="Move"/><State name="Punch"/></States>
      </StateMachine>
    </StateMachines>
    <Animations>
      <SpriteAnimation name="a_swing" sprite="s_sword" playOnState="Motion.Move|Motion.Punch"><Frame>7,13</Frame></SpriteAnimation>
    </Animations>
    <RenderOptions>
      <Default><Set name="RenderFrontArmInTheFront">true</Set></Default>
      <Override overrideOnState="Motion.Idle"><Set name="RenderBackArmInTheFront">true</Set></Override>
    </RenderOptions>
  </Data>
  <RenderRules>
    <RenderHandItem value="6,7.5">
      <Rotate onState="Motion.Idle">20,0,0,1</Rotate>
      <Translate onState="Motion.Idle">-2,3,0</Translate>
      <SpriteRender name="s_sword"/>
    </RenderHandItem>
    <Update>
      <Group onState="Motion.Idle">
        <AvatarTransform class="ArmAngle"><Set name="armName">arm1Angle</Set><Set name="armAngle">110</Set></AvatarTransform>
        <AvatarTransform class="ArmAngle"><Set name="armName">arm2Angle</Set><Set name="armAngle">-110</Set></AvatarTransform>
      </Group>
      <AvatarTransform class="ArmAngle" onAction="JUMP|FALL">
        <Set name="armName">arm2Angle</Set><Set name="armAngle">-140</Set>
      </AvatarTransform>
    </Update>
    <RenderInFront>
      <SpriteRender name="s_shards" alignment="DOWN_CENTER"/>
    </RenderInFront>
  </RenderRules>
</ItemRenderer>"""

COLORS = {"s_flash": (255, 0, 0, 255), "s_shot": (0, 255, 0, 255), "s_hit": (0, 0, 255, 255)}


def _parse_sample(xml: str = RENDERER_XML) -> dict:
    with tempfile.TemporaryDirectory() as td:
        path = Path(td) / "Sample.xml"
        path.write_text(xml, encoding="utf-8")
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


def test_planted_sword_follows_the_arms() -> None:
    data = _parse_sample(PLANTED_SWORD_XML)
    sword = next(ly for ly in data["render_layers"] if ly["sprite"] == "s_sword")

    blade_left_of_grip = Image.new("RGBA", (64, 32), (0, 0, 0, 0))
    blade_left_of_grip.paste((255, 0, 0, 255), (13, 14, 33, 18))
    turned, x0, y0 = place_sprite(blade_left_of_grip, *layer_placement(sword, "IDLE")[:2], "CENTER", layer_placement(sword, "IDLE")[2])
    left, top, right, bottom = turned.getbbox()
    assert bottom - top == 20 and right - left == 4, "the resting sword must stand upright"
    assert abs(y0 + bottom - FEET_Y) <= 1, "its tip must touch the ground"
    assert abs(x0 + (left + right) / 2) <= 2, "it must stand in front of the avatar"

    assert layer_placement(sword, "MOVE")[2] == layer_placement(sword, "PUNCH")[2] == 0
    idle, move = data["arm_poses"]["IDLE"], data["arm_poses"]["MOVE"]
    assert (idle["arm1Angle"], idle["arm2Angle"]) == (110, -110), idle
    assert idle["back_arm_covers_item"] and idle["front_arm_covers_item"], idle
    assert (move["arm1Angle"], move["arm2Angle"]) == (0, 0), move
    assert move["front_arm_covers_item"] and not move["back_arm_covers_item"], move


def test_sprites_resting_on_the_anchor_stand_on_the_ground() -> None:
    shards = next(ly for ly in _parse_sample(PLANTED_SWORD_XML)["render_layers"] if ly["sprite"] == "s_shards")
    assert tuple(shards["offset"]) == (0, FEET_Y), shards
    centered = PLANTED_SWORD_XML.replace("<RenderInFront>", '<RenderInFront value="playerCenter">')
    shards = next(ly for ly in _parse_sample(centered)["render_layers"] if ly["sprite"] == "s_shards")
    assert tuple(shards["offset"]) == (0, 0), shards


def test_animation_shared_by_moving_and_punching() -> None:
    swing = _parse_sample(PLANTED_SWORD_XML)["animations"][0]
    assert is_punch_anim(swing)
    assert move_label(swing) == "MOVE"
    assert not is_punch_anim({"name": "a_rest", "play_on_state": "Punch.No"})


if __name__ == "__main__":
    test_punch_effects_play_in_order()
    test_only_one_state_per_machine_is_drawn()
    test_hand_items_use_their_translate()
    test_planted_sword_follows_the_arms()
    test_sprites_resting_on_the_anchor_stand_on_the_ground()
    test_animation_shared_by_moving_and_punching()
    print("PASS: punch sequence, state selection and hand placement")
