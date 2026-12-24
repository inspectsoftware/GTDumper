"""Weather machine backgrounds by item id. Machines without a `WeatherRenderers` XML have their layout compiled into the
game, so `SCENES` rebuilds those from the shipped artwork."""

from __future__ import annotations

from typing import Any

from .weather_renderer import FRAME_MS, FRAMES, Context, Layer, Swarm, Weather

WEATHER_MACHINE_ACTIONS = frozenset({41, 81, 89, 134})
RENDERER_BY_ITEM = {14598: "WeatherRenderers/NeptunesAtlantis.xml", 14802: "WeatherRenderers/PinuskisPetalPurrfectHaven.xml"}

LOOP_MS = FRAMES * FRAME_MS
BLACK = (0.0, 0.0, 0.0)
NIGHT = (0.25, 0.28, 0.5)


def _layer(file: str, offset: tuple[float, float], alignment: str, context: Context, width: float = 0.0,
           tint: tuple[float, ...] = (), additive: bool = False) -> Layer:
    return Layer(file, offset, (1.0, 1.0), (0, 0), alignment, additive, 0.0, tint, context, width)


def _sky(file: str) -> Layer:
    return _layer(file, (0.0, 1.0), "DOWN_LEFT", Context(fit_sprite=file, stretch=True))


def _band(file: str, bottom: float, parallax: float = 0.0, width: float = 1.0, left: float = 0.0,
          tint: tuple[float, ...] = ()) -> Layer:
    return _layer(file, (left, bottom), "DOWN_LEFT", Context(parallax=parallax), width, tint)


def _prop(file: str, x: float, y: float, width: float, parallax: float = 0.0,
          tint: tuple[float, ...] = (), additive: bool = False) -> Layer:
    return _layer(file, (x, y), "CENTER", Context(parallax=parallax, wrap=False), width, tint, additive)


def _hills(suffix: str = "", prefix: str = "", tint: tuple[float, ...] = ()) -> tuple[Layer, ...]:
    return (
        _band(f"{prefix}hills3{suffix}", 1.0, 0.2, tint=tint),
        _band(f"{prefix}hills2{suffix}", 1.2, 0.5, tint=tint),
        _band(f"{prefix}hills1{suffix}", 1.05, 0.9, tint=tint),
    )


def _clouds(tint: tuple[float, ...] = ()) -> tuple[Layer, ...]:
    return (_prop("cloud", 0.3, 0.2, 0.2, 0.1, tint), _prop("cloud", 0.62, 0.12, 0.13, 0.05, tint))


STARS = Swarm("stars", 16, ((0, 0), (1, 0), (2, 0), (3, 0), (0, 1), (1, 1), (2, 1)), count=45, size=0.022, reach=0.75, twinkle=True)
SNOW = Swarm("particles", 32, ((7, 4), (8, 4)), count=70, size=0.03, fall=1)

SCENES: dict[int, tuple[Layer | Swarm, ...]] = {
    932: (_sky("b_skybg"), _prop("sun", 0.8, 0.2, 0.17), *_clouds(), *_hills()),
    934: (_sky("night_back"), STARS, _prop("moon", 0.8, 0.2, 0.17), *_hills(tint=BLACK)),
    946: (_sky("desert_sky"), _band("desert_hills", 1.1, 0.4)),
    984: (
        _sky("city_sky"), _band("city_skyline", 1.0, 0.3, 0.56),
        _band("city_clouds1", 0.4, 0.4), _band("city_clouds2", 0.34, 0.6), _band("city_clouds3", 0.26, 0.8),
        Swarm("particles", 32, ((1, 3),), count=60, size=0.06, fall=6),
    ),
    1210: (
        _sky("evil_sky"), _prop("moon", 0.22, 0.22, 0.17), _prop("spook_house", 0.68, 0.5, 0.4, 0.2),
        _band("field_back", 0.97, 0.5, 1.2), _band("field_front", 1.03, 0.9),
        Swarm("particles", 32, ((3, 3), (4, 3)), count=7, size=0.06, drift=1, reach=0.5),
    ),
    1364: (_sky("b_skybg"), _band("snowy_hill", 1.0, 0.3), _band("snow_clouds1", 0.11, 0.5), SNOW),
    1750: (_sky("warp_back"), Swarm("stars", 16, ((1, 0), (2, 0), (3, 0), (1, 1)), count=90, size=0.02, drift=-3)),
    2744: (_sky("b_skybg"), *_hills(), Swarm("particles", 32, ((9, 7),), count=30, size=0.08, fall=2)),
    3252: (_sky("night_back"), STARS, _prop("moon", 0.8, 0.2, 0.17), _band("snowy_hill", 1.0, 0.3, tint=NIGHT), SNOW),
    3534: (_sky("night_back"), STARS, _prop("moon", 0.5, 0.33, 0.33), _prop("sky_wlf", 0.5, 0.42, 0.5), *_hills(tint=BLACK)[1:]),
    4242: (_sky("sky_pg"), _band("hills3_pg", 0.85, 0.2), _band("hills2_pg", 1.05, 0.5), _band("hills1_pg", 1.02, 0.9)),
    4776: (
        _sky("jungle_sky"), _band("jungle_hills", 1.1, 0.2), _prop("jungle_zigarat", 0.45, 0.55, 0.32, 0.3),
        _band("jungle_hills2", 1.15, 0.5), _prop("jungle_tree", 0.14, 0.55, 0.3, 0.8), _prop("jungle_tree02", 0.86, 0.55, 0.36, 0.8),
        _band("jungle_forground", 1.02, 1.0),
    ),
    4892: (
        _sky("b_skybg"), *_hills(prefix="b_"),
        *(_prop(f"Balloon_0{n}", x, y, 0.09, 0.3) for n, x, y in (
            (1, 0.12, 0.3), (2, 0.3, 0.16), (3, 0.46, 0.36), (4, 0.62, 0.14), (5, 0.77, 0.32), (6, 0.9, 0.18))),
    ),
    5112: (
        _sky("autumnsunset"), *_hills(tint=(1.0, 0.6, 0.35)), _band("autumn_front", 1.02, 1.0),
        Swarm("particles", 32, ((1, 5), (2, 5), (3, 5), (4, 5)), count=20, size=0.055, fall=1, drift=1),
    ),
    5654: (
        _sky("a_heartbg"),
        *(Swarm(f"w_heart_0{n}", 120, ((0, 0),), count=5, size=0.03 + 0.012 * n, fall=-1) for n in range(1, 7)),
    ),
    5716: (_sky("b_skybg"), *_clouds(), *_hills(prefix="green_")),
    7644: (
        _sky("mtn_sky"), _prop("mtn_3", 0.47, 0.6, 1.0, 0.2), _prop("mtn_2", 0.84, 0.47, 0.42, 0.4),
        _band("haze", 1.08, 0.5, tint=(1.0, 1.0, 1.0, 0.5)), _prop("mtn_1", 0.72, 0.77, 0.5, 0.7),
        _band("haze", 1.15, 0.9, tint=(1.0, 1.0, 1.0, 0.5)),
    ),
    8836: (_sky("night_back"), STARS, *_hills(tint=BLACK)[1:]),
    8896: (
        _sky("night_back"), STARS, Swarm("particles", 32, ((3, 2),), count=8, size=0.06, fall=2, drift=-2, reach=0.7, turn=45),
        _band("hills3", 0.87, 0.3, tint=BLACK), _band("hills2", 1.4, 0.5, tint=BLACK),
    ),
    10286: (
        _sky("b_skybg"), _band("hills3_growtopia", 1.1, 0.2), _band("hills2_growtopia", 1.2, 0.5), _band("hills1_growtopia", 1.02, 0.9),
    ),
    11880: (
        _sky("bg_cin_sky"), _band("bg_cin_sunhouses3", 1.0), _band("bg_cin_houses2", 1.35, 0.3),
        _band("bg_cin_houses1", 1.95, 0.7),
    ),
    12054: (_sky("bg_nb_sky"), _band("bg_nb_layer3", 1.0), _band("bg_nb_layer1", 1.3, 0.2), _band("bg_nb_layer2", 1.0, 0.4)),
    12056: (
        _sky("bg_stp_sky"), _band("bg_stp_layer4", 1.17), _band("bg_stp_layer3", 1.27, 0.2),
        _band("bg_stp_layer2_1", 1.7, 0.5), _band("bg_stp_layer1", 1.32, 0.9),
    ),
    12408: (
        _sky("bg_dm_sky"), _band("bg_dm_layer4", 1.05), _band("bg_dm_layer3", 1.3, 0.2),
        _band("bg_dm_layer2", 1.3, 0.5, 1.5), _band("bg_dm_layer1", 1.45, 0.9, 1.5),
    ),
    12844: (
        _sky("bg_mg_sky"), _band("bg_mg_layer3", 1.05), _band("bg_mg_layer2_1", 1.8, 0.4), _band("bg_mg_layer1", 1.55, 0.9),
    ),
    13004: (
        _band("bg_cir_layer8", 1.0, 0.1, 0.5625),
        _prop("bg_cir_layer7", 0.52, 0.26, 0.28, 0.2), _prop("bg_cir_layer4", 0.24, 0.3, 0.3, 0.3),
        _prop("bg_cir_layer3", 0.8, 0.25, 0.32, 0.3), _prop("bg_cir_layer5", 0.68, 0.68, 0.3, 0.4),
        _prop("bg_cir_layer6", 0.34, 0.7, 0.32, 0.4),
        _prop("bg_cir_layer1", 0.25, 0.5, 0.5), _prop("bg_cir_layer2", 0.75, 0.5, 0.5),
    ),
    13070: (
        _sky("bg_lnynn_sky"), _prop("bg_lnynn_cloud3", 0.2, 0.15, 0.4, 0.1), _prop("bg_lnynn_cloud1", 0.8, 0.28, 0.5, 0.1),
        _band("bg_lnynn_layer3", 1.05, 0.2, 1.3), _prop("bg_lnynn_layer2", 0.5, 0.55, 0.95, 0.4),
        _band("bg_lnynn_layer1", 1.15, 0.8, 1.3),
    ),
    13640: (
        _sky("bg_rlm_sky"), _band("bg_rlm_layer8", 1.0, 0.1), _band("bg_rlm_layer7", 0.3, 0.2), _band("bg_rlm_layer5", 1.0, 0.2),
        _band("bg_rlm_layer6", 0.24, 0.3), _prop("bg_rlm_layer3", 0.5, 0.5, 0.42, 0.4), _prop("bg_rlm_layer2", 0.8, 0.45, 0.35, 0.5),
        _band("bg_rlm_layer1", 1.1, 0.9),
    ),
    13690: (
        _sky("bg_bh_sky"), _prop("bg_bh_sta", 0.5, 0.5, 1.1), _prop("bg_bh_ring2-4", 0.5, 0.5, 0.62), _prop("bg_bh_ring3", 0.5, 0.5, 0.46),
        _prop("bg_bh_ring1", 0.5, 0.5, 0.33), _prop("bg_bh_pivot", 0.5, 0.5, 0.28), _prop("bg_bh_hal", 0.5, 0.5, 0.6),
    ),
    14032: (_sky("b_skybg"), *_hills(), Swarm("particles", 32, ((12, 1), (13, 1), (14, 1), (10, 4)), count=40, size=0.05, fall=2)),
    14094: (
        _sky("bg_hhvn_sky"), _band("bg_hhvn_layer4", 0.92, 0.1), _band("bg_hhvn_car_b", 0.375, 0.1),
        _band("bg_hhvn_layer3", 0.885, 0.2, left=-0.18), _band("bg_hhvn_layer2", 1.13, 0.4),
        _band("bg_hhvn_car_a", 0.504, 0.5), _band("bg_hhvn_layer1", 1.33, 0.9, left=-0.05),
    ),
}

FRAME_SIZES = {"bg_bh_pivot": (498, 498), "bg_bh_hal": (995, 416)}
SLIDES = {"bg_hhvn_car_a": 1, "bg_hhvn_car_b": -1}
SPINS = {"bg_bh_ring1": 1, "bg_bh_ring2-4": -1, "bg_bh_ring3": 1}


def is_weather_machine(item: dict[str, Any]) -> bool:
    return int(item.get("action_type") or 0) in WEATHER_MACHINE_ACTIONS and "weather machine" in str(item.get("name") or "").lower()


def weather_renderer_file(item: dict[str, Any]) -> str:
    extra = str(item.get("extra_file") or "")
    return extra if "WeatherRenderers/" in extra else RENDERER_BY_ITEM.get(int(item["id"]), "")


def built_in_weather(item: dict[str, Any]) -> Weather | None:
    layers = SCENES.get(int(item["id"]))
    if not layers:
        return None
    names = dict.fromkeys(layer.sprite for layer in layers)
    return Weather(
        name=str(item["name"]),
        sprites={n: {"file": f"game/{n}.rttex", "size": FRAME_SIZES.get(n), "frame": (0, 0)} for n in names},
        motions={
            **{n: [("pos.x", LOOP_MS, lambda phase, way=way: way * phase)] for n, way in SLIDES.items() if n in names},
            **{n: [("rotation", LOOP_MS, lambda phase, way=way: way * 360 * phase)] for n, way in SPINS.items() if n in names},
        },
        layers=list(layers),
    )
