"""3ds Max lights, environment and cameras -> records for blender.import_pbr. Pure functions, no pymxs.

Facts this rests on (checked, not assumed):
- CoronaLight.shape 0..3 = sphere, rectangle, disk, cylinder; sphere/disk radius = width, rectangle = width x height
  (gizmo sizes measured in 3ds Max 2026 + Corona 14).
- A CoronaLight emits along its local -Z, like a Blender area light (targeted light measured in Max).
- intensityUnits 0 is W/(sr.m2), Corona's 'image' units (Chaos docs, Corona Light page).
- Blender 5.2 Cycles renders a light of power pi * L * area (m2) at radiance L (measured: rectangle, disk, point).
- VRayLight.type 0 plane, 1 dome, 2 sphere, 3 mesh, 4 disc, 5 cylinder, 6 spot; size0/size1 are half-lengths
  along X/Y, size0 the sphere/disc radius; it emits along local -Z (gizmos and a targeted light measured in
  Max 2026 + V-Ray 7.5). normalizeColor 0 = Default (image): color x multiplier is the visible surface value
  (Chaos docs, Plane/Disc/Sphere/Cylinder Light page), the same meaning as Corona's image units.
- VRaySun's direction is its node's rotation (local +Z points at the sun), not its position (measured on VRaySky).
"""
from __future__ import annotations

import math

METERS = {"millimeters": 0.001, "centimeters": 0.01, "meters": 1.0, "kilometers": 1000.0,
          "inches": 0.0254, "feet": 0.3048, "miles": 1609.344}
SHAPES = {0: "sphere", 1: "rectangle", 2: "disk", 3: "cylinder"}
VRAY_TYPES = {0: "plane", 1: "dome", 2: "sphere", 3: "mesh", 4: "disc", 5: "cylinder", 6: "spot"}
SUN_DEG = 0.53  # the sun's angular diameter; VRaySun.size_multiplier scales it
# shortcut: VRaySun strength is not measured (a V-Ray render needs the Chaos licence online); clear-sky direct
# sun is roughly 7x the sky's horizontal irradiance. Measure with a render if the sun's brightness ever matters.
SUN_PER_SKY = 7.0


def meters_per_unit(system_type: str, system_scale: float) -> float:
    if system_type.lower() not in METERS:
        raise ValueError(f"unknown system unit {system_type!r}")
    return METERS[system_type.lower()] * system_scale


def blender_matrix(rows: list, m: float) -> list:
    """Blender's matrix columns are Max's transform rows; the translation goes to meters."""
    return [[rows[0][i], rows[1][i], rows[2][i], rows[3][i] * m] for i in range(3)] + [[0, 0, 0, 1]]


def light_rec(name: str, cls: str, props: dict, rows: list, m: float) -> tuple[dict | None, list[str]]:
    """props: the light's properties (colours as 0..1 lists); rows: Max transform rows 1-4; m: meters per unit."""
    if cls == "VRayLight":
        return _vray_light(name, props, rows, m)
    if cls == "VRaySun":
        return _vray_sun(name, props, rows, m)
    if cls != "CoronaLight":
        return None, [f"light {name}: class {cls} not transferred"]
    shape = SHAPES.get(props["shape"], f"shape {props['shape']}")
    if shape not in ("sphere", "rectangle", "disk"):
        return None, [f"light {name}: {shape} shape has no Blender light, not transferred"]
    if props["intensityUnits"] != 0:
        return None, [f"light {name}: intensity units {props['intensityUnits']} (not W/(sr.m2)) not transferred"]
    warns = []
    if props["colorMode"] != 0:
        warns.append(f"light {name}: colorMode {props['colorMode']} not transferred, the color swatch is used")
    if props["twosidedEmission"] and shape != "sphere":
        warns.append(f"light {name}: two-sided emission not transferred, Blender emits one side")
    if props["directionality"]:
        warns.append(f"light {name}: directionality {props['directionality']} not transferred")
    if props["iesOn"] and props.get("iesFile"):  # switched on with no file: Corona has no profile to use
        ies = str(props["iesFile"]).replace("\\", "/").rsplit("/", 1)[-1]
        warns.append(f"light {name}: IES profile {ies} not transferred")
    if props["texmap"] is not None:
        warns.append(f"light {name}: texmap not transferred")

    visible = {"camera": bool(props["visibleDirectly"]), "glossy": bool(props["visibleRefl"]),
               "transmission": bool(props["visibleRefr"])}
    return _area_rec(name, props["on"], props["color"], props["intensity"], shape,
                     props["width"] * m, props["height"] * m, visible, rows, m), warns


def _area_rec(name, on, color, radiance, shape, w, h, visible, rows, m) -> dict:
    """shape sphere/disk: w is the radius (m); rectangle: w x h (m). Power = pi * radiance * emitting area."""
    rec = {"name": name, "on": bool(on),
           # Max stores colours scene-linear (gamma only changes the picker's display; measured with renderMap)
           "color": list(color), "visible": visible, "matrix": blender_matrix(rows, m)}
    if shape == "sphere":
        rec.update(type="POINT", radius=w)
        area = 4 * math.pi * w * w
    elif shape == "rectangle":
        rec.update(type="AREA", shape="RECTANGLE", size=[w, h])
        area = w * h
    else:
        rec.update(type="AREA", shape="DISK", size=[2 * w, 2 * w])
        area = math.pi * w * w
    rec["power"] = math.pi * radiance * area
    return rec


def _vray_light(name, props, rows, m):
    kind = VRAY_TYPES.get(props["type"], f"type {props['type']}")
    if kind not in ("plane", "sphere", "disc"):
        return None, [f"light {name}: VRayLight {kind} has no Blender light, not transferred"]
    if props["normalizeColor"] != 0:
        return None, [f"light {name}: units {props['normalizeColor']} (not Default (image)) not transferred"]
    warns = []
    if props["color_mode"] != 0:
        warns.append(f"light {name}: color_mode {props['color_mode']} not transferred, the color swatch is used")
    if props["DoubleSided"] and kind != "sphere":
        warns.append(f"light {name}: two-sided emission not transferred, Blender emits one side")
    if props["lightDistribution"]:
        warns.append(f"light {name}: directional {props['lightDistribution']} not transferred")
    if props["texmap"] is not None and props["texmap_on"] and kind != "sphere":
        warns.append(f"light {name}: texmap not transferred")
    for p in ("diffuse", "specular"):
        if not props[f"affect_{p}"]:
            warns.append(f"light {name}: affect {p} off not transferred")
    # Chaos docs: Invisible hides the surface from the camera and refractions, Affect reflections from reflections
    visible = {"camera": not props["invisible"], "glossy": bool(props["affect_reflections"]),
               "transmission": not props["invisible"]}
    shape = {"plane": "rectangle", "disc": "disk"}.get(kind, kind)
    return _area_rec(name, props["on"], props["color"], props["multiplier"], shape,
                     (2 if kind == "plane" else 1) * props["size0"] * m,  # plane: half-length; else radius
                     2 * props["size1"] * m, visible, rows, m), warns


def _vray_sun(name, props, rows, m):
    warns = [f"light {name}: VRaySun strength estimated as {SUN_PER_SKY:g}x the sky's irradiance, not measured"]
    if props["color_mode"] != 0:
        warns.append(f"light {name}: color_mode {props['color_mode']} not transferred, filter_Color is used")
    for p in ("diffuse", "specular"):
        if not props[f"affect_{p}"]:
            warns.append(f"light {name}: affect {p} off not transferred")
    return {"name": name, "type": "SUN", "on": bool(props["enabled"]), "color": list(props["filter_Color"]),
            "power": SUN_PER_SKY * props["sky_irradiance"] * props["intensity_multiplier"],
            "angle": math.radians(SUN_DEG * props["size_multiplier"]),
            "visible": {"camera": not props["invisible"], "glossy": True, "transmission": True},
            "matrix": blender_matrix(rows, m)}, warns


def sky_from_probe(grid: list, blur: float, layout: str = "up") -> dict:
    """grid: renderMap of the environment into an HDR bitmap, pixels as 0..255-scale rgb (255 = 1.0 linear).
    renderMap looks straight up: the centre is the zenith, the middle of each edge the horizon, the corners
    below it (measured on CoronaSky with red zenith / green horizon). So the values are Max's own, not a formula.
    shortcut: zenith / horizon / ground only, a sky that changes with azimuth (a sun) is averaged away."""
    n = len(grid)
    mid, last = n // 2, n - 1

    def avg(points):
        return [sum(grid[y][x][c] for y, x in points) / len(points) / 255 for c in range(3)]

    if layout == "latlong":  # VRaySky: rows run zenith -> horizon (middle) -> nadir, columns are azimuth
        row = lambda y: [(y, x) for x in range(n)]  # noqa: E731
        return {"type": "gradient", "zenith": avg(row(0)), "horizon": avg(row(mid - 1)), "ground": avg(row(last)),
                "blur": blur}
    return {"type": "gradient", "zenith": avg([(mid, mid)]),
            "horizon": avg([(0, mid), (last, mid), (mid, 0), (mid, last)]),
            "ground": avg([(0, 0), (0, last), (last, 0), (last, last)]), "blur": blur}


def sky_irradiance(grid: list) -> float:
    """Horizontal irradiance of a lat-long probe (rows zenith -> nadir), in the probe's 0..1 units, rgb mean."""
    n = len(grid)
    d_el, d_az = math.pi / n, 2 * math.pi / n
    e = 0.0
    for y, row in enumerate(grid):
        el = math.pi / 2 - (y + 0.5) * d_el
        if el > 0:
            e += sum(sum(px) / 3 for px in row) / 255 * math.sin(el) * math.cos(el) * d_el * d_az
    return e


# Physical camera settings Blender's camera has no exact match for (Max's % units are not Blender's shift)
CAMERA_UNSUPPORTED = ("horizontal_shift", "vertical_shift", "horizontal_tilt_correction", "vertical_tilt_correction")


def camera_rec(name: str, cls: str, props: dict, rows: list, m: float) -> tuple[dict | None, list[str]]:
    """props.fov is always the horizontal FOV in degrees (Autodesk docs); for a Physical camera Max computes it
    from focal length, film width, zoom and lens breathing (measured). A camera looks along local -Z with +Y up
    in both programs, so the matrix converts like a light's."""
    if not isinstance(props.get("fov"), (int, float)):
        return None, [f"camera {name}: class {cls} has no fov, not transferred"]
    warns = []
    if props.get("orthoProjection"):
        warns.append(f"camera {name}: orthographic projection not transferred, perspective used")
    for p in CAMERA_UNSUPPORTED:
        if props.get(p):
            warns.append(f"camera {name}: {p} {props[p]} not transferred")
    if props.get("clipManually"):
        clip = [props["nearclip"] * m, props["farclip"] * m]
    elif props.get("clip_on"):
        clip = [props["clip_near"] * m, props["clip_far"] * m]
    else:
        clip = None
    return {"name": name, "fov": float(props["fov"]), "clip": clip,
            "matrix": blender_matrix(rows, m)}, warns
