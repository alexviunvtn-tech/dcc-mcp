"""CoronaLight -> manifest light record, pure (no 3ds Max)."""
import math

import pytest

from plugins.max.bridge.dccmcp_max.lights import light_rec, meters_per_unit

IDENTITY = [[1, 0, 0], [0, 1, 0], [0, 0, 1], [0, 0, 0]]


def corona(**kw):
    base = {"on": True, "shape": 0, "width": 5.0, "height": 5.0, "intensity": 35.0, "intensityUnits": 0,
            "colorMode": 0, "color": [1.0, 1.0, 1.0], "visibleDirectly": True, "visibleRefl": True,
            "visibleRefr": False, "twosidedEmission": False, "directionality": 0.0, "iesOn": False, "iesFile": "", "texmap": None}
    return {**base, **kw}


def test_sphere_is_point_light_with_radius_and_power_pi_l_area():
    rec, warns = light_rec("Bulb", "CoronaLight", corona(), IDENTITY, 0.001)
    assert warns == []
    assert rec["type"] == "POINT" and rec["radius"] == pytest.approx(0.005)
    # measured in Blender 5.2 Cycles: P = pi * radiance * emitting area renders the light at radiance 1:1
    assert rec["power"] == pytest.approx(math.pi * 35 * 4 * math.pi * 0.005 ** 2)
    assert rec["visible"] == {"camera": True, "glossy": True, "transmission": False} and rec["on"] is True


def test_rectangle_and_disk_are_area_lights():
    rect, _ = light_rec("Strip", "CoronaLight", corona(shape=1, width=20.0, height=2300.0, intensity=5.0),
                        IDENTITY, 0.001)
    assert (rect["type"], rect["shape"]) == ("AREA", "RECTANGLE")
    assert rect["size"] == pytest.approx([0.02, 2.3])
    assert rect["power"] == pytest.approx(math.pi * 5 * 0.02 * 2.3)
    disk, _ = light_rec("Spot", "CoronaLight", corona(shape=2, width=10.0), IDENTITY, 0.001)
    assert (disk["type"], disk["shape"]) == ("AREA", "DISK") and disk["size"] == pytest.approx([0.02, 0.02])
    assert disk["power"] == pytest.approx(math.pi * 35 * math.pi * 0.01 ** 2)


def test_matrix_columns_are_max_rows_translation_in_meters():
    rows = [[0, -1, 0], [0, 0, 1], [-1, 0, 0], [1000, 2000, -500]]
    rec, _ = light_rec("L", "CoronaLight", corona(), rows, 0.001)
    assert rec["matrix"] == [[0, 0, -1, 1.0], [-1, 0, 0, 2.0], [0, 1, 0, -0.5], [0, 0, 0, 1]]


def test_color_swatch_is_already_linear():
    # Max stores colours scene-linear; gamma only changes how the colour picker displays them
    # (renderMap of a 128-grey swatch returns 128 in an HDR bitmap, measured in 3ds Max 2026)
    rec, _ = light_rec("L", "CoronaLight", corona(color=[1.0, 0.5, 0.0]), IDENTITY, 1.0)
    assert rec["color"] == [1.0, 0.5, 0.0]


def test_unsupported_kinds_are_skipped_with_a_reason():
    rec, warns = light_rec("Tube", "CoronaLight", corona(shape=3), IDENTITY, 1.0)
    assert rec is None and warns == ["light Tube: cylinder shape has no Blender light, not transferred"]
    rec, warns = light_rec("Lm", "CoronaLight", corona(intensityUnits=1), IDENTITY, 1.0)
    assert rec is None and warns == ["light Lm: intensity units 1 (not W/(sr.m2)) not transferred"]
    rec, warns = light_rec("Sun", "VRaySun", {}, IDENTITY, 1.0)
    assert rec is None and warns == ["light Sun: class VRaySun not transferred"]


def test_features_blender_lights_lack_are_warned_not_dropped():
    rec, warns = light_rec("L", "CoronaLight", corona(shape=1, twosidedEmission=True, directionality=0.5,
                                                      iesOn=True, iesFile="C:/ies/51.ies", colorMode=1, texmap={"class": "Bitmaptexture"}),
                           IDENTITY, 1.0)
    assert rec is not None
    assert warns == ["light L: colorMode 1 not transferred, the color swatch is used",
                     "light L: two-sided emission not transferred, Blender emits one side",
                     "light L: directionality 0.5 not transferred",
                     "light L: IES profile 51.ies not transferred",
                     "light L: texmap not transferred"]


def test_off_light_is_kept_but_off():
    rec, _ = light_rec("L", "CoronaLight", corona(on=False), IDENTITY, 1.0)
    assert rec["on"] is False


def test_meters_per_unit():
    assert meters_per_unit("millimeters", 1.0) == 0.001
    assert meters_per_unit("centimeters", 2.0) == 0.02
    assert meters_per_unit("inches", 1.0) == pytest.approx(0.0254)
    with pytest.raises(ValueError, match="unknown system unit"):
        meters_per_unit("cubits", 1.0)


def test_ies_switched_on_without_a_file_is_no_profile():
    _, warns = light_rec("L", "CoronaLight", corona(iesOn=True, iesFile=""), IDENTITY, 1.0)
    assert warns == []


# ---------- environment ----------
from plugins.max.bridge.dccmcp_max.lights import sky_from_probe  # noqa: E402


def probe(zenith, horizon, ground, n=5):
    """renderMap of an environment map: centre = zenith, middle of the edges = horizon, corners = ground."""
    g = [[horizon] * n for _ in range(n)]
    for y, x in ((0, 0), (0, n - 1), (n - 1, 0), (n - 1, n - 1)):
        g[y][x] = ground
    g[n // 2][n // 2] = zenith
    return g


def test_sky_gradient_comes_from_what_max_evaluates():
    rec = sky_from_probe(probe([255, 255, 255], [510, 255, 0], [25.5, 25.5, 25.5]), blur=0.3)
    assert rec == {"type": "gradient", "zenith": pytest.approx([1.0, 1.0, 1.0]),
                   "horizon": pytest.approx([2.0, 1.0, 0.0]), "ground": pytest.approx([0.1, 0.1, 0.1]),
                   "blur": 0.3}


# ---------- cameras ----------
from plugins.max.bridge.dccmcp_max.lights import camera_rec  # noqa: E402


def test_camera_keeps_horizontal_fov_matrix_and_manual_clipping():
    rows = [[1, 0, 0], [0, 0, 1], [0, -1, 0], [1000, -3000, 1500]]
    rec, warns = camera_rec("Cam", "Targetcamera", {"fov": 60.0, "clipManually": True, "nearclip": 100.0,
                                                    "farclip": 50000.0, "orthoProjection": False}, rows, 0.001)
    assert warns == []
    assert rec == {"name": "Cam", "fov": 60.0, "clip": pytest.approx([0.1, 50.0]),
                   "matrix": [[1, 0, 0, 1.0], [0, 0, -1, -3.0], [0, 1, 0, 1.5], [0, 0, 0, 1]]}


def test_physical_camera_clip_and_what_is_not_transferred():
    rec, warns = camera_rec("Phys", "Physical", {"fov": 54.1, "clip_on": True, "clip_near": 10.0, "clip_far": 1e5,
                                                 "horizontal_shift": 5.0, "vertical_shift": 0.0,
                                                 "horizontal_tilt_correction": 0.0, "vertical_tilt_correction": 0.2},
                            IDENTITY, 0.001)
    assert rec["fov"] == 54.1 and rec["clip"] == pytest.approx([0.01, 100.0])
    assert warns == ["camera Phys: horizontal_shift 5.0 not transferred",
                     "camera Phys: vertical_tilt_correction 0.2 not transferred"]
    rec, warns = camera_rec("Top", "Freecamera", {"fov": 45.0, "orthoProjection": True, "clipManually": False},
                            IDENTITY, 1.0)
    assert rec["clip"] is None and warns == ["camera Top: orthographic projection not transferred, perspective used"]


def test_camera_without_fov_is_skipped():
    rec, warns = camera_rec("Odd", "AlembicCamera", {}, IDENTITY, 1.0)
    assert rec is None and warns == ["camera Odd: class AlembicCamera has no fov, not transferred"]
