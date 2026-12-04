"""Which file or value feeds each of the four PBR slots of a 3ds Max material. Pure functions, no pymxs:
the bridge turns scene materials into plain snapshots (see commands.py), this module only reads them.

Snapshots:
  MapSnap = {"class", "file": str|None, "exists": bool, "uv": int, "props": {...},
             "placement"?: {coords property: value} (only values that differ from no tiling/offset/rotation)}
  MatSnap = {"name", "class", "objects": [str], "props": {prop: value | MapSnap | None}, "subs": [MatSnap|None],
             "id"?: int (same material instance -> same id, so one material used in many places is one row)}

A class missing from TABLE is never guessed: the report says 'fail' and lists its properties.
Property names of PhysicalMaterial, OpenPBR_Material, PBRMetalRough, Standardmaterial, Multimaterial, Bitmaptexture
and Normal_Bump: confirmed by probe.py on 3ds Max 2026.3.2. VRay rows: from docs only (V-Ray not installed there).
"""
from __future__ import annotations

import re
from dataclasses import dataclass

SLOTS = ("base_color", "roughness", "metallic", "normal", "emission")

# map class -> property holding the image path
FILE_PROPS = {"Bitmaptexture": "filename", "VRayBitmap": "HDRIMapName", "CoronaBitmap": "filename"}
# normal-map wrapper class -> (property with the image map, property "flip green")
NORMAL_WRAPPERS = {"Normal_Bump": ("normal_map", "flipgreen"), "VRayNormalMap": ("normal_map", "flip_green"),
                   "CoronaNormal": ("normalMap", "flipgreen")}
# constant-colour maps: map class -> (colour property, multiplier property); they become plain values
CONST_MAPS = {"CoronaColor": ("color", "multiplier")}
# map class -> property with its UV channel (Bitmaptexture keeps it in coords.mapChannel, read by the bridge)
UV_PROPS = {"CoronaBitmap": "uvwChannel"}
# normal-wrapper switches the manifest does not carry: a warning, not a silent change
NORMAL_UNSUPPORTED = ("flipred", "flip_red", "swap_rg", "swap_red_and_green", "swapRedGreen")
MULTI = "Multimaterial"
# wrapper materials: class -> the property with the material that transfers (the user's choice: the base of a
# layered material, the one a ray switch shows the camera); the rest is reported. Read in 3ds Max 2026 + Corona 14.
LAYERED = {"CoronaLayeredMtl": "baseMtl", "CoronaRaySwitchMtl": "directMtl"}


@dataclass(frozen=True)
class SlotRule:
    map: str | None = None        # property holding the map
    value: str | None = None      # property holding the number/colour used when there is no map
    invert: str | None = None     # property that says the slot stores glossiness...
    invert_if: bool = True        # ...when it has this value
    always_invert: bool = False   # the slot is always glossiness (Standard)
    scale: float = 1.0            # value * scale before use (Standard glossiness is 0..100)
    default: object = None        # used when the class has no such slot at all
    on: str | None = None         # map on/off switch; None: "<map>_on" if the class has it
    alt: str | None = None        # second map property, read when the first is empty
    direct_normal: bool = False   # a plain bitmap in `map` is a normal map (not a height map)
    flip: str | None = None       # "flip green" switch of a direct normal map
    amount: str | None = None     # map strength in % (Corona); below 100 the map is mixed with the value


# emissive materials: class -> (strength property, {property: value that is transferred}); other values warn.
# CoronaLightMtl property names read in 3ds Max 2026 + Corona 14; intensity is W/(sr.m2) = Blender's
# Emission Strength (both 'image' units: radiance 1 renders as 1)
EMISSIVE = {"CoronaLightMtl": ("intensity", {"emitLight": True, "twosidedEmission": False, "directionality": 0.0,
                                             "opacityTexmap": None})}
EMISSIVE_NOTES = {"emitLight": "emitLight off not transferred: in Blender the surface still lights the scene"}

TABLE: dict[str, dict[str, SlotRule]] = {
    # a pure emitter: no diffuse; shortcut: Principled keeps a faint specular (roughness 1 softens it)
    "CoronaLightMtl": {"base_color": SlotRule(default=[0.0, 0.0, 0.0]), "roughness": SlotRule(default=1.0),
                       "metallic": SlotRule(default=0.0), "normal": SlotRule(),
                       "emission": SlotRule(map="texmap", value="color", on="texmapOn")},
    "PhysicalMaterial": {
        "base_color": SlotRule("base_color_map", "base_color"),
        "roughness": SlotRule("roughness_map", "roughness", invert="roughness_inv"),
        "metallic": SlotRule("metalness_map", "metalness"),
        "normal": SlotRule("bump_map"),
    },
    "VRayMtl": {
        "base_color": SlotRule("texmap_diffuse", "diffuse"),
        "roughness": SlotRule("texmap_reflectionGlossiness", "reflection_glossiness",
                              invert="brdf_useRoughness", invert_if=False),
        "metallic": SlotRule("texmap_metalness", "reflection_metalness"),
        "normal": SlotRule("texmap_bump"),
    },
    "Standardmaterial": {  # these properties are readable but not in getPropNames: the bridge asks for them
        "base_color": SlotRule("diffuseMap", "diffuse", on="diffuseMapEnable"),
        "roughness": SlotRule("glossinessMap", "glossiness", always_invert=True, scale=0.01,
                              on="glossinessMapEnable"),
        "metallic": SlotRule(default=0.0),
        "normal": SlotRule("bumpMap", on="bumpMapEnable"),
    },
    "OpenPBR_Material": {  # the default material of 3ds Max 2026
        "base_color": SlotRule("base_color_map", "base_color"),
        "roughness": SlotRule("specular_roughness_map", "specular_roughness"),
        "metallic": SlotRule("base_metalness_map", "base_metalness"),
        # shortcut: a plain bitmap in geometry_normal_map is taken as a tangent normal map; confirm in the live check
        "normal": SlotRule("geometry_normal_map", alt="bump_map", direct_normal=True),
    },
    "_CoronaPhysicalMtl": {  # what str(classOf CoronaPhysicalMtl) returns; probe on Corona for Max 2026
        "base_color": SlotRule("baseTexmap", "baseColor", on="baseTexmapOn", amount="baseMapAmount"),
        # roughnessMode 0 = roughness (the default of a new material), 1 = glossiness
        "roughness": SlotRule("baseRoughnessTexmap", "baseRoughness", invert="roughnessMode",
                              on="baseRoughnessTexmapOn", amount="baseRoughnessMapAmount"),
        "metallic": SlotRule("metalnessTexmap", "metalnessMode", on="metalnessTexmapOn"),  # mode: 0 dielectric, 1 metal
        "normal": SlotRule("baseBumpTexmap", on="baseBumpTexmapOn"),
    },
    "PBRMetalRough": {
        "base_color": SlotRule("base_color_map", "baseColor"),
        "roughness": SlotRule("roughness_map", "roughness", invert="useGlossiness"),
        "metallic": SlotRule("metalness_map", "metalness"),
        "normal": SlotRule("norm_map", direct_normal=True, flip="normal_flip_green"),
    },
}

BAD = {"missing"}
SOFT = {"none"}


# 2D maps renderMap can turn into a texture: the result depends on UV only, not on geometry or the view
BAKE_2D = {"Bitmaptexture", "CoronaBitmap", "Color_Correction", "CoronaColorCorrect", "CoronaMix", "Mix",
           "CompositeTexturemap", "RGB_Multiply", "output", "Checker", "Gradient", "Gradient_Ramp", "Bricks",
           "CoronaColor"}


def _colorspace(m: dict, linear: bool = False) -> str | None:
    """How Max reads the file: gamma 2.2 or automatic (-1) -> sRGB, 1.0 -> Non-Color, anything else: None."""
    if linear:
        return "Non-Color"
    g = m.get("gamma")
    if g is None or g < 0 or abs(g - 2.2) < 0.05:
        return "sRGB"
    return "Non-Color" if abs(g - 1.0) < 0.05 else None


def _walk(m: dict, path: tuple = ()):
    """Every map of the tree, depth first in sub-map order, with its path of getSubTexmap indices (1-based)."""
    yield m, list(path)
    for i, c in enumerate(m.get("children") or [], 1):
        if c:
            yield from _walk(c, path + (i,))


def _map_rec(m: dict, invert: bool, slot: str, source: str = "", linear: bool = False) -> tuple[dict, list[str]]:
    """One slot map -> file (copy as is), bake (renderMap at export), value, missing, or none (a map with no image to use)."""
    if m["class"] in CONST_MAPS and slot != "normal":
        col_prop, mult_prop = CONST_MAPS[m["class"]]
        mult = m["props"].get(mult_prop, 1.0) or 0.0
        rgb = [round(c * mult, 6) for c in m["props"][col_prop]]
        if slot == "base_color":
            return {"kind": "value", "value": rgb}, []
        v = round(sum(rgb) / 3, 6)
        return {"kind": "value", "value": round(1.0 - v, 6) if invert else v}, []
    nodes = [n for n, _ in _walk(m)]
    lost = next((n for n in nodes if n["class"] in FILE_PROPS and not (n.get("file") and n.get("exists"))), None)
    if lost:
        return {"kind": "missing", "file": lost.get("file") or ""}, []
    blocker = next((n["class"] for n in nodes if n["class"] not in BAKE_2D), None)
    if blocker:
        # a map that depends on geometry or view (Falloff, Noise, AO...) cannot be baked over UV: the user's rule
        # is to drop its effect and use the first image inside it, else leave the slot to Blender's default
        what = m["class"] if blocker == m["class"] else f"{m['class']} with {blocker}"
        found = next(((n, p) for n, p in _walk(m) if n["class"] in FILE_PROPS), None)
        if found is None:
            return {"kind": "none"}, [f"{slot}: {what} skipped, no image inside it: Blender's default value"]
        img, path = found
        rec, notes = _map_rec(img, invert, slot, source, linear)
        if rec["kind"] == "bake":
            rec["path"] = path  # the bridge walks getSubTexmap from the slot's map to this image
        name = re.split(r"[\\/]", img["file"])[-1]
        return rec, notes + [f"{slot}: {what} skipped, the image {name} inside it is used"]
    cs = _colorspace(m, linear) if m["class"] in FILE_PROPS else None
    if cs and not m.get("placement"):
        return {"kind": "file", "file": m["file"], "uv": m.get("uv") or 1, "invert": invert, "colorspace": cs}, []
    uv = next((n.get("uv") or 1 for n in nodes if n["class"] in FILE_PROPS), m.get("uv") or 1)
    return {"kind": "bake", "map_class": m["class"], "uv": uv, "invert": invert, "source": source}, []


def _normal_rec(m: dict, source: str, direct: bool = False, flip: bool = False) -> tuple[dict, list[str]]:
    notes = []
    if m["class"] in NORMAL_WRAPPERS:
        map_prop, flip_prop = NORMAL_WRAPPERS[m["class"]]
        on = [p for p in NORMAL_UNSUPPORTED if m["props"].get(p)]
        if on:
            notes.append(f"normal: {', '.join(on)} not transferred")
        inner = m["props"].get(map_prop)
        if not inner:
            return {"kind": "none"}, notes
        # CoronaNormal "add gamma" undoes a 2.2 read: the shader sees the file as linear
        rec, more = _map_rec(inner, False, "normal", source, linear=bool(m["props"].get("addGamma")))
        if rec["kind"] in ("file", "bake"):
            rec["max_flip_green"] = bool(m["props"].get(flip_prop, False))
            if rec["kind"] == "bake":
                rec["inner"] = map_prop
        return rec, notes + more
    rec, more = _map_rec(m, False, "normal", source)
    if rec["kind"] in ("file", "bake"):
        if direct:
            rec["max_flip_green"] = flip
        else:  # a plain or processed image in the bump slot is a height map
            rec["bump"] = True
    return rec, more


def _slot(name: str, rule: SlotRule, props: dict) -> tuple[dict, list[str]]:
    m = props.get(rule.map) if rule.map else None
    if m and not props.get(rule.on or f"{rule.map}_on", True):  # map switched off in the material editor
        m = None
    source, direct = rule.map, rule.direct_normal and m is not None
    if not m and rule.alt and props.get(f"{rule.alt}_on", True):
        m, source = props.get(rule.alt), rule.alt
    invert = rule.always_invert or (rule.invert is not None and bool(props.get(rule.invert)) == rule.invert_if)
    if m:
        notes = []
        amount = props.get(rule.amount) if rule.amount else None
        if isinstance(amount, (int, float)) and abs(amount - 100.0) > 1e-6:
            notes.append(f"{name}: map amount {amount:g}% (mixed with the value) not transferred")
        if name == "normal":
            flip = bool(props.get(rule.flip)) if rule.flip else False
            rec, more = _normal_rec(m, source, direct, flip)
        else:
            rec, more = _map_rec(m, invert, name, source)
        return rec, notes + more
    if name == "normal":
        return {"kind": "none"}, []
    if rule.value is None:
        return {"kind": "value", "value": rule.default}, []
    v = props[rule.value]
    if isinstance(v, (int, float)):
        v = v * rule.scale
        v = round(1.0 - v, 6) if invert else v
    return {"kind": "value", "value": v}, []


def table_props(rule: SlotRule) -> list[str]:
    """Properties a rule reads; the bridge asks Max for each even if getPropNames does not list it."""
    return [p for p in (rule.map, rule.value, rule.invert, rule.on, rule.alt, rule.flip, rule.amount) if p]


def _report(snap: dict, parent: str | None) -> dict:
    rep = {"name": snap["name"], "class": snap["class"], "objects": list(snap["objects"]), "parent": parent,
           "id": snap.get("id"), "mat_id": snap.get("mat_id", snap.get("id")), "slots": {}, "verdict": "ok",
           "problems": []}
    table = TABLE.get(snap["class"])
    if table is None:
        rep.update(verdict="fail", props=sorted(snap["props"]),
                   problems=[f"unknown material class {snap['class']}: add it to the slot table"])
        return rep
    props = snap["props"]
    absent = [p for rule in table.values() for p in table_props(rule) if p not in props]
    if absent:  # the table does not match this Max: say so instead of reading wrong properties
        rep.update(verdict="fail", props=sorted(props),
                   problems=[f"slot table out of date for {snap['class']}: no property {', '.join(absent)}"])
        return rep
    notes = []
    for name, rule in table.items():
        rec, lost = _slot(name, rule, props)
        rep["slots"][name] = rec
        notes += lost
        if rec["kind"] == "missing":
            rep["problems"].append(f"{name}: missing {rec['file']} (if the file is on disk, reopen with "
                                   "max.open search_dirs: [its folder])")
        elif rec["kind"] in BAD | SOFT:
            rep["problems"].append(f"{name}: {rec['kind']} {rec.get('map_class') or ''}".rstrip())
    if snap["class"] in EMISSIVE:
        strength, plain = EMISSIVE[snap["class"]]
        rep["emission_strength"] = props[strength]
        notes += [EMISSIVE_NOTES.get(p, f"{p} not transferred") for p, ok in plain.items() if props.get(p) != ok]
    rep["problems"] += notes
    kinds = {r["kind"] for r in rep["slots"].values()}
    rep["verdict"] = "fail" if kinds & BAD else "warn" if kinds & SOFT or notes else "ok"
    return rep


def _layered(snap: dict, parent: str | None) -> dict:
    base = snap["base"]
    if base is None or base["class"] in LAYERED or base["class"] == MULTI:
        why = "has no base material" if base is None else f"base material {base['class']} is not supported"
        return {"name": snap["name"], "class": snap["class"], "objects": list(snap["objects"]), "parent": parent,
                "id": snap.get("id"), "mat_id": snap.get("id"), "slots": {}, "verdict": "fail",
                "problems": [f"{snap['class']} {why}"]}
    # the wrapper's name and identity (the FBX names faces after it), the base material's slots and properties
    rep = _report({**base, "name": snap["name"], "objects": snap["objects"], "id": snap.get("id"),
                   "mat_id": base.get("id")}, parent)
    rep["class"] = snap["class"]
    if snap["notes"]:
        rep["problems"] += snap["notes"]
        if rep["verdict"] == "ok":
            rep["verdict"] = "warn"
    return rep


def _flatten(snap: dict, parent: str | None, out: list) -> None:
    if snap["class"] in LAYERED:
        out.append(_layered(snap, parent))
        return
    if snap["class"] != MULTI:
        out.append(_report(snap, parent))
        return
    start = len(out)
    empty = [i + 1 for i, s in enumerate(snap["subs"]) if s is None]
    for sub in snap["subs"]:
        if sub is not None:
            _flatten({**sub, "objects": list(snap["objects"])}, snap["name"], out)
    for rep in out[start:]:
        if empty:  # faces with those IDs come out without a material
            rep["problems"].append(f"{snap['name']}: empty sub-material slot {', '.join(map(str, empty))}")
            if rep["verdict"] == "ok":
                rep["verdict"] = "warn"


def report_all(snaps: list[dict], no_material: list[str]) -> list[dict]:
    flat: list[dict] = []
    for snap in snaps:
        _flatten(snap, None, flat)
    out, by_id = [], {}
    for rep in flat:  # one material instance used in several places: one row, all its objects
        first = by_id.get(rep["id"]) if rep["id"] is not None else None
        if first is None:
            out.append(rep)
            by_id[rep["id"]] = rep
        else:
            first["objects"] += [o for o in rep["objects"] if o not in first["objects"]]
            first["problems"] += [p for p in rep["problems"] if p not in first["problems"]]
            first["verdict"] = max(first["verdict"], rep["verdict"], key=("ok", "warn", "fail").index)
    names = [r["name"] for r in out]
    for rep in out:
        if names.count(rep["name"]) > 1:
            rep["problems"].append(f"duplicate material name {rep['name']!r}: rename one, or export with rename_duplicates: true")
            rep["verdict"] = "fail"
    if no_material:
        out.append({"name": None, "class": None, "objects": list(no_material), "parent": None, "slots": {},
                    "verdict": "warn", "problems": ["no material"]})
    return out


def unique_names(names: list[str]) -> dict[str, str]:
    """Original name -> file-safe name, distinct even on a case-insensitive file system."""
    used, out = set(), {}
    for name in names:
        base = re.sub(r"[^A-Za-z0-9_-]", "_", name) or "_"
        safe, n = base, 1
        while safe.lower() in used:
            n += 1
            safe = f"{base}_{n}"
        used.add(safe.lower())
        out[name] = safe
    return out


def build_manifest(reports: list[dict], parts: list[dict], tex_files: dict[tuple[str, str], str],
                   tex_dir: str) -> dict:
    """The file blender.import_pbr reads. Slots that cannot transfer are left out."""
    materials = {}
    names = [r["name"] for r in reports]
    for rep in reports:
        if rep["name"] is None or not rep["slots"] or names.count(rep["name"]) > 1:
            continue  # two different materials with one name: Blender keeps the FBX ones and warns
        entry = {}
        for slot, rec in rep["slots"].items():
            if rec["kind"] == "value":
                entry[slot] = {"value": rec["value"]}
            elif rec["kind"] in ("file", "bake") and (rep["name"], slot) in tex_files:
                # renderMap writes with output gamma 2.2: a baked file is always read back as sRGB
                e = {"file": tex_files[(rep["name"], slot)], "uv": rec["uv"],
                     "colorspace": rec.get("colorspace") or "sRGB"}
                if rec["invert"]:
                    e["invert"] = True
                for k in ("max_flip_green", "bump"):
                    if k in rec:
                        e[k] = rec[k]
                entry[slot] = e
        if "emission_strength" in rep:
            entry["emission_strength"] = {"value": rep["emission_strength"]}
        materials[rep["name"]] = entry
    # the FBX names faces whose ID has no sub-material "<multi> Slot #<id>": blender.import_pbr knows them by this
    multis = sorted({r["parent"] for r in reports if r.get("parent")})
    return {"contract": 1, "tex_dir": tex_dir, "parts": parts, "materials": materials, "multis": multis}
