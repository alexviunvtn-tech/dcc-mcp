"""Runs inside Blender, started by backend.py:

    blender -b --factory-startup --python runner.py -- request.json result.json

One request in, one result out. Every call is a fresh Blender, so state lives only in files.
"""
import contextlib
import io
import json
import math
import re
import sys
import traceback
from pathlib import Path

import bpy

# file extension -> operator that imports it into an empty scene
IMPORTERS = {
    ".fbx": "import_scene.fbx", ".glb": "import_scene.gltf", ".gltf": "import_scene.gltf",
    ".obj": "wm.obj_import", ".usd": "wm.usd_import", ".usda": "wm.usd_import", ".usdc": "wm.usd_import",
    ".usdz": "wm.usd_import", ".stl": "wm.stl_import", ".ply": "wm.ply_import",
}
# format -> (operator, default options)
EXPORTERS = {
    "fbx": ("export_scene.fbx", {}),
    "glb": ("export_scene.gltf", {"export_format": "GLB"}),
    "gltf": ("export_scene.gltf", {"export_format": "GLTF_SEPARATE"}),
    "obj": ("wm.obj_export", {}),
    "usd": ("wm.usd_export", {}),
    "stl": ("wm.stl_export", {}),
    "ply": ("wm.ply_export", {}),
}


class Refused(Exception):
    """Expected failure with a message for the model."""


# ---------- PBR from a 3ds Max manifest (plugins/max export_pbr) ----------
# Max writes normal maps DirectX-style (green down), Blender reads OpenGL-style (green up).
# shortcut: assumed from common knowledge, confirm with a test texture in Blender; flip this if bumps look dented.
MAX_NORMAL_DIRECTX = True
INPUTS = {"base_color": "Base Color", "roughness": "Roughness", "metallic": "Metallic", "normal": "Normal",
          "emission": "Emission Color", "emission_strength": "Emission Strength"}
COLOR_SOCKETS = ("Base Color", "Emission Color")


def node_plan(entry, tex_dir):
    """Manifest entry of one material -> what to connect to each Principled BSDF input."""
    plan = {}
    for slot, socket in INPUTS.items():
        rec = entry.get(slot)
        if rec is None:
            continue
        if "value" in rec:
            plan[socket] = {"value": rec["value"]}
            continue
        bump = slot == "normal" and bool(rec.get("bump"))  # a height map: Bump node, not Normal Map
        normal = slot == "normal" and not bump
        # the manifest says how Max read the file; older manifests: sRGB for colour, Non-Color for data
        default = "sRGB" if slot in ("base_color", "emission") else "Non-Color"
        plan[socket] = {"image": str(Path(tex_dir) / rec["file"]), "colorspace": rec.get("colorspace") or default,
                        "invert": bool(rec.get("invert")), "normal": normal, "bump": bump,
                        # a normal map made here from a height map is already in Blender's convention
                        "flip_green": normal and not rec.get("generated")
                        and bool(rec.get("max_flip_green")) != MAX_NORMAL_DIRECTX,
                        "uv": rec.get("uv", 1)}
        for k in ("mix", "strength"):  # map amount below 100%; bump / normal strength
            if k in rec:
                plan[socket][k] = rec[k]
    return plan


def _same_value(a, b):
    a, b = (a if isinstance(a, list) else [a]), (b if isinstance(b, list) else [b])
    return len(a) == len(b) and all(abs(float(x) - float(y)) < 1e-3 for x, y in zip(a, b))


def compare(name, actual, expected):
    """Differences between what is connected (read_material) and what the manifest asked for (node_plan)."""
    out = []
    for socket, want in expected.items():
        got = actual.get(socket)
        where = f"{name}.{socket}"
        if "value" in want:
            if not got or "value" not in got:
                out.append(f"{where}: expected value {want['value']}, got {'nothing' if not got else 'an image'}")
            elif not _same_value(got["value"], want["value"]):
                out.append(f"{where}: expected value {want['value']}, got {got['value']}")
            continue
        file = Path(want["image"]).name
        if not got or not got.get("image"):
            out.append(f"{where}: expected image {file}, got nothing")
            continue
        if Path(got["image"]).name != file:
            out.append(f"{where}: expected image {file}, got {Path(got['image']).name}")
        if got.get("colorspace") != want["colorspace"]:
            out.append(f"{where}: expected {want['colorspace']}, got {got.get('colorspace')}")
        if bool(got.get("invert")) != want["invert"]:
            out.append(f"{where}: expected invert {want['invert']}, got {bool(got.get('invert'))}")
        if bool(got.get("normal")) != want["normal"]:
            out.append(f"{where}: expected Normal Map node {want['normal']}, got {bool(got.get('normal'))}")
        if bool(got.get("bump")) != bool(want.get("bump")):
            out.append(f"{where}: expected Bump node {bool(want.get('bump'))}, got {bool(got.get('bump'))}")
        if "mix" in want and not _same_value(got.get("mix", 1.0), want["mix"]["amount"]):
            out.append(f"{where}: expected map amount {want['mix']['amount']}, got {got.get('mix', 1.0)}")
    return out


def op(path):
    module, name = path.split(".")
    try:
        operator = getattr(getattr(bpy.ops, module), name)
        operator.get_rna_type()  # bpy.ops returns unknown operators lazily; fail early with a clear message
    except (AttributeError, KeyError) as e:
        raise Refused(f"this Blender ({bpy.app.version_string}) has no operator bpy.ops.{path}") from e
    return operator


def load(path):
    """Open a .blend, or import a mesh file into an empty scene."""
    if path is None:
        bpy.ops.wm.read_factory_settings(use_empty=True)
        return
    ext = Path(path).suffix.lower()
    if ext == ".blend":
        bpy.ops.wm.open_mainfile(filepath=path)
        return
    if ext not in IMPORTERS:
        raise Refused(f"Blender cannot open {ext} files (works: .blend {' '.join(sorted(IMPORTERS))}); "
                      "run the step on an earlier version: name@vNNN")
    bpy.ops.wm.read_factory_settings(use_empty=True)
    op(IMPORTERS[ext])(filepath=path)


def info():
    scene = bpy.context.scene
    items, triangles = [], 0
    for ob in scene.objects:
        item = {"name": ob.name, "type": ob.type, "dimensions": [round(v, 4) for v in ob.dimensions]}
        if ob.type == "MESH":
            mesh = ob.data
            tris = sum(len(p.vertices) - 2 for p in mesh.polygons)  # base mesh, modifiers not applied
            item.update(vertices=len(mesh.vertices), faces=len(mesh.polygons), triangles=tris,
                        uv_layers=[uv.name for uv in mesh.uv_layers],
                        materials=[m.name for m in mesh.materials if m])
            triangles += tris
        items.append(item)
    return {"blender": bpy.app.version_string, "objects": len(items), "triangles": triangles,
            "unit_scale": scene.unit_settings.scale_length, "items": items[:500]}


def frame_scene(scene):
    """Add a camera that sees every mesh, and a sun if there is no light."""
    from mathutils import Vector

    meshes = [o for o in scene.objects if o.type == "MESH"]
    if not meshes:
        raise Refused("nothing to render: the scene has no mesh objects")
    points = [o.matrix_world @ Vector(corner) for o in meshes for corner in o.bound_box]
    lo = Vector([min(p[i] for p in points) for i in range(3)])
    hi = Vector([max(p[i] for p in points) for i in range(3)])
    center, radius = (lo + hi) / 2, max((hi - lo).length / 2, 1e-4)

    cam_data = bpy.data.cameras.new("dccmcp_camera")
    cam = bpy.data.objects.new("dccmcp_camera", cam_data)
    scene.collection.objects.link(cam)
    distance = radius / math.sin(cam_data.angle / 2) * 1.1  # the bounding sphere fits the view
    cam.location = center + Vector((1.0, -1.0, 0.7)).normalized() * distance
    cam.rotation_euler = (center - cam.location).to_track_quat("-Z", "Y").to_euler()
    cam_data.clip_start, cam_data.clip_end = distance / 1000, distance + radius * 4
    scene.camera = cam

    if not any(o.type == "LIGHT" for o in scene.objects):
        sun = bpy.data.objects.new("dccmcp_sun", bpy.data.lights.new("dccmcp_sun", "SUN"))
        sun.rotation_euler = (math.radians(50), 0.0, math.radians(30))
        scene.collection.objects.link(sun)


def render(output, width=1024, height=1024, engine="BLENDER_WORKBENCH", transparent=False):
    scene = bpy.context.scene
    if scene.camera is None:
        frame_scene(scene)
    if scene.world is None:  # an imported mesh comes without one; EEVEE and Cycles would render on black
        scene.world = bpy.data.worlds.new("dccmcp_world")
        scene.world.color = (0.8, 0.8, 0.8)
    r = scene.render
    r.engine = engine
    r.resolution_x, r.resolution_y, r.resolution_percentage = width, height, 100
    r.film_transparent = transparent
    r.image_settings.file_format = "PNG"
    r.filepath = output
    bpy.ops.render.render(write_still=True)
    return {"file": output, "engine": engine, "size": [width, height]}


def build_material(mat, plan, uv_names):
    """Replace the material's nodes with a Principled BSDF fed as node_plan says."""
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    out.location = (400, 0)
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    y = 400
    for socket, spec in plan.items():
        inp = bsdf.inputs[socket]
        if "value" in spec:
            v = spec["value"]
            if socket in COLOR_SOCKETS:
                inp.default_value = (*v[:3], 1.0) if isinstance(v, list) else (v, v, v, 1.0)
            elif socket != "Normal":
                inp.default_value = float(v)
            continue
        tex = nt.nodes.new("ShaderNodeTexImage")
        tex.location, y = (-900, y), y - 300
        tex.image = bpy.data.images.load(spec["image"], check_existing=True)
        tex.image.colorspace_settings.name = spec["colorspace"]
        uv = uv_names[spec["uv"] - 1] if 0 < spec["uv"] <= len(uv_names) else None
        if uv and spec["uv"] > 1:
            uv_node = nt.nodes.new("ShaderNodeUVMap")
            uv_node.uv_map = uv
            nt.links.new(uv_node.outputs["UV"], tex.inputs["Vector"])
        src = tex.outputs["Color"]
        if spec["invert"]:
            inv = nt.nodes.new("ShaderNodeInvert")
            nt.links.new(src, inv.inputs["Color"])
            src = inv.outputs["Color"]
        if spec.get("mix"):  # Max: amount * map + (1 - amount) * value
            mix = nt.nodes.new("ShaderNodeMix")
            mix.data_type = "RGBA"
            mix.inputs["Factor"].default_value = spec["mix"]["amount"]
            a = next(i for i in mix.inputs if i.name == "A" and i.type == "RGBA")
            v = spec["mix"]["value"]
            a.default_value = (*v[:3], 1.0) if isinstance(v, list) else (v, v, v, 1.0)
            nt.links.new(src, next(i for i in mix.inputs if i.name == "B" and i.type == "RGBA"))
            src = next(o for o in mix.outputs if o.type == "RGBA")
        if spec["normal"]:
            if spec["flip_green"]:  # G -> 1 - G
                sep, comb = nt.nodes.new("ShaderNodeSeparateColor"), nt.nodes.new("ShaderNodeCombineColor")
                sub = nt.nodes.new("ShaderNodeMath")
                sub.operation, sub.inputs[0].default_value = "SUBTRACT", 1.0
                nt.links.new(src, sep.inputs["Color"])
                nt.links.new(sep.outputs["Red"], comb.inputs["Red"])
                nt.links.new(sep.outputs["Green"], sub.inputs[1])
                nt.links.new(sub.outputs["Value"], comb.inputs["Green"])
                nt.links.new(sep.outputs["Blue"], comb.inputs["Blue"])
                src = comb.outputs["Color"]
            nm = nt.nodes.new("ShaderNodeNormalMap")
            nm.space = "TANGENT"
            if "strength" in spec:
                nm.inputs["Strength"].default_value = spec["strength"]
            if uv:
                nm.uv_map = uv
            nt.links.new(src, nm.inputs["Color"])
            src = nm.outputs["Normal"]
        nt.links.new(src, inp)


def _upstream(node):
    """The node feeding an Invert / Normal Map / G-flip on the way to the image."""
    sock = {"COMBINE_COLOR": "Red", "MATH": 1, "BUMP": "Height"}.get(node.type, "Color")
    if node.type == "MIX":  # map amount: the image comes in on B
        inp = next(i for i in node.inputs if i.name == "B" and i.type == "RGBA")
        return inp.links[0].from_node if inp.is_linked else None
    if node.type == "COMBINE_COLOR":
        node = node.inputs["Red"].links[0].from_node if node.inputs["Red"].is_linked else None
        sock = "Color"
    inp = node.inputs[sock] if node is not None else None
    return inp.links[0].from_node if inp is not None and inp.is_linked else None


def read_material(mat):
    """What is connected to the four Principled BSDF inputs, in node_plan's shape (None: nothing)."""
    nodes = mat.node_tree.nodes if mat.node_tree else []
    bsdf = next((n for n in nodes if n.type == "BSDF_PRINCIPLED"), None)
    out = {}
    for socket in INPUTS.values():
        if bsdf is None:
            out[socket] = None
            continue
        inp = bsdf.inputs[socket]
        if not inp.is_linked:
            v = inp.default_value
            out[socket] = None if socket == "Normal" else {
                "value": [round(c, 6) for c in v[:3]] if socket in COLOR_SOCKETS else round(float(v), 6)}
            continue
        node, invert, normal, bump, mix = inp.links[0].from_node, False, False, False, None
        while node is not None and node.type != "TEX_IMAGE":
            invert |= node.type == "INVERT"
            normal |= node.type == "NORMAL_MAP"
            bump |= node.type == "BUMP"
            if node.type == "MIX":
                mix = round(node.inputs["Factor"].default_value, 6)
            node = (_upstream(node) if node.type in ("INVERT", "NORMAL_MAP", "COMBINE_COLOR", "SEPARATE_COLOR", "BUMP",
                                                     "MIX") else None)
        image = node.image if node is not None else None
        out[socket] = {"image": bpy.path.abspath(image.filepath) if image else None,
                       "colorspace": image.colorspace_settings.name if image else None,
                       "invert": invert, "normal": normal, "bump": bump, **({"mix": mix} if mix is not None else {})}
    return out


def height_to_normal(src, dst, invert=False):
    """A tangent-space normal map (OpenGL, Blender's convention) from a height map, tiling at the edges.
    shortcut: the slope scale is a convention: the 99th-percentile slope becomes 45 degrees; the material's
    Normal Map Strength (from the manifest) sets the look and stays editable."""
    import numpy as np
    img = bpy.data.images.load(str(src), check_existing=False)
    img.colorspace_settings.name = "Non-Color"  # a height map is data
    (w, h), channels = img.size, img.channels
    px = np.array(img.pixels[:], dtype=np.float32).reshape(h, w, channels)
    bpy.data.images.remove(img)
    height = px[..., :3].mean(axis=2) if channels >= 3 else px[..., 0]
    if invert:
        height = -height
    dx = (np.roll(height, -1, axis=1) - np.roll(height, 1, axis=1)) / 2  # rows run bottom-up: +V is up
    dy = (np.roll(height, -1, axis=0) - np.roll(height, 1, axis=0)) / 2
    k = 1.0 / max(float(np.percentile(np.hypot(dx, dy), 99)), 1e-6)
    n = np.dstack([-dx * k, -dy * k, np.ones_like(height)])
    n /= np.linalg.norm(n, axis=2, keepdims=True)
    rgba = np.dstack([n * 0.5 + 0.5, np.ones_like(height)]).astype(np.float32)
    out = bpy.data.images.new(Path(dst).stem, w, h, alpha=False)
    out.colorspace_settings.name = "Non-Color"
    out.pixels.foreach_set(rgba.ravel())
    out.filepath_raw = str(dst)
    out.file_format = "PNG"
    Path(dst).parent.mkdir(parents=True, exist_ok=True)
    out.save()
    bpy.data.images.remove(out)


def normals_from_heights(manifest, root, output):
    """The user's rule: no bump in Blender. Every height map in a normal slot becomes a normal map, written next to
    the .blend (<blend>_tex/); the manifest entry is rewritten to point at it."""
    made = {}
    for entry in manifest["materials"].values():
        rec = entry.get("normal")
        if not rec or not rec.get("bump") or "file" not in rec:
            continue
        src = Path(root) / manifest["tex_dir"] / rec["file"]
        invert = rec.get("strength", 1.0) < 0
        key = (str(src), invert)
        if key not in made:
            # the export names it <material>_normal already; _inv when the height had to be inverted
            dst = Path(output).with_name(Path(output).stem + "_tex") / f"{src.stem}{'_inv' * invert}.png"
            height_to_normal(src, dst, invert)
            made[key] = str(dst)
        new = {k: v for k, v in rec.items() if k != "bump"}
        new.update(file=made[key], colorspace="Non-Color", generated=True)
        if "strength" in new:
            new["strength"] = abs(new["strength"])
        entry["normal"] = new
    return len(made)


def empty_slot_of(name, multis):
    """True for the FBX's '<multi> Slot #<id>' stand-in (Blender adds .001... when several objects carry one)."""
    m = re.fullmatch(r"(.*) Slot #\d+(\.\d{3})?", name)
    return bool(m) and m.group(1) in multis


def import_pbr(manifest_path, output):
    """Import every FBX part of a max.export_pbr manifest and rebuild its materials; save as output."""
    manifest = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    if manifest.get("contract") != 1:
        raise Refused(f"{Path(manifest_path).name} is not a manifest from max.export_pbr (contract 1)")
    root = Path(manifest_path).parent
    bpy.ops.wm.read_factory_settings(use_empty=True)
    normals_from_heights(manifest, root, output)
    scene = bpy.context.scene
    known, warnings, keep, real = set(manifest["materials"]), set(), {}, {}
    multis, empty_slots = set(manifest.get("multis", [])), set()

    def park(tag):
        """Give every material a throwaway name, so the next FBX's materials keep their exact names."""
        for i, m in enumerate(list(bpy.data.materials)):
            real.setdefault(m, m.name)
            m.name = f"__dccmcp_{tag}_{i}"

    for n, part in enumerate(manifest["parts"]):
        park(n)
        before = set(bpy.data.objects)
        # custom properties off: Max object user properties can trip the importer (an assert on their type)
        op("import_scene.fbx")(filepath=str(root / part["fbx"]), use_custom_props=False)
        coll = bpy.data.collections.new(Path(part["fbx"]).stem)
        scene.collection.children.link(coll)
        for ob in set(bpy.data.objects) - before:
            for c in list(ob.users_collection):
                c.objects.unlink(ob)
            coll.objects.link(ob)
            for slot in ob.material_slots:
                m = slot.material
                if m is None or m in real:
                    continue
                if m.name not in known and empty_slot_of(m.name, multis):
                    empty_slots.add(m.name)  # the FBX's stand-in for faces whose ID has no sub-material in Max
                elif m.name not in known:
                    warnings.add(f"material {m.name} is not in the manifest")
                elif m.name in keep:  # the same material came with an earlier part
                    slot.material = keep[m.name]
                else:
                    keep[m.name] = m
    for m in [m for m in bpy.data.materials if m.users == 0]:  # duplicates replaced above
        real.pop(m, None)
        bpy.data.materials.remove(m)
    park("end")
    for name, m in keep.items():
        m.name = name
    for m, name in real.items():
        if m not in keep.values():
            m.name = name

    for name, entry in manifest["materials"].items():
        mat = keep.get(name)
        if mat is None:
            warnings.add(f"material {name} from the manifest is on no imported object")
            continue
        users = [ob for ob in bpy.data.objects if any(s.material == mat for s in ob.material_slots)]
        uv_names = [uv.name for uv in users[0].data.uv_layers] if users else []
        plan = node_plan(entry, root / manifest["tex_dir"])
        build_material(mat, plan, uv_names)
        mat["dccmcp_pbr"] = json.dumps(plan)
    for img in [i for i in bpy.data.images if i.users == 0]:  # the FBX's embedded copies: keep the .blend small
        bpy.data.images.remove(img)
    lights = manifest.get("lights", [])
    if lights:
        add_lights(scene, lights)
    if manifest.get("sky"):
        add_sky(scene, manifest["sky"])
    cameras = manifest.get("cameras", [])
    if cameras:
        add_cameras(scene, cameras, manifest["render"])
    bpy.ops.wm.save_as_mainfile(filepath=output)
    return {"parts": len(manifest["parts"]), "materials": len(keep), "lights": len(lights),
            "cameras": len(cameras), "empty_slots": sorted(empty_slots), "warnings": sorted(warnings)}


def add_cameras(scene, cameras, render):
    """Manifest cameras into a 'Cameras' collection; Max's FOV is horizontal, so the sensor fits horizontally."""
    from mathutils import Matrix
    coll = bpy.data.collections.new("Cameras")
    scene.collection.children.link(coll)
    for rec in cameras:
        data = bpy.data.cameras.new(rec["name"])
        data.sensor_fit = "HORIZONTAL"
        data.angle_x = math.radians(rec["fov"])
        if rec["clip"]:
            data.clip_start, data.clip_end = rec["clip"]
        else:  # no clipping in Max: Blender always clips, so a wide range
            data.clip_start, data.clip_end = 0.01, 10000.0
        ob = bpy.data.objects.new(rec["name"], data)
        coll.objects.link(ob)
        ob.matrix_world = Matrix(rec["matrix"])
    scene.render.resolution_x, scene.render.resolution_y = render["width"], render["height"]
    scene.render.resolution_percentage = 100
    scene.render.pixel_aspect_x, scene.render.pixel_aspect_y = render["pixel_aspect"], 1.0
    scene.camera = coll.objects[render["camera"]]


def add_sky(scene, sky):
    """World = the manifest's gradient: ground below the horizon, horizon -> zenith above it (radiance values)."""
    world = scene.world or bpy.data.worlds.new("World")
    scene.world = world
    world.use_nodes = True
    nt = world.node_tree
    nt.nodes.clear()
    z = nt.nodes.new("ShaderNodeSeparateXYZ")
    nt.links.new(nt.nodes.new("ShaderNodeTexCoord").outputs["Generated"], z.inputs[0])  # view direction

    def mix(fac, a, b):
        m = nt.nodes.new("ShaderNodeMix")
        m.data_type = "RGBA"
        nt.links.new(fac, m.inputs["Factor"])
        for name, v in (("A", a), ("B", b)):
            sock = next(i for i in m.inputs if i.name == name and i.type == "RGBA")
            if isinstance(v, list):
                sock.default_value = (*v, 1.0)
            else:
                nt.links.new(v, sock)
        return next(o for o in m.outputs if o.type == "RGBA")

    def ramp(lo, hi):
        r = nt.nodes.new("ShaderNodeMapRange")
        r.interpolation_type = "SMOOTHSTEP"
        nt.links.new(z.outputs["Z"], r.inputs["Value"])
        r.inputs["From Min"].default_value, r.inputs["From Max"].default_value = lo, hi
        return r.outputs["Result"]

    # shortcut: Corona's own falloff curves are not public: linear in sin(elevation) above the horizon, and the
    # horizon blur as a band of 0.25 * blur below it; the three colours themselves are Max's own values
    above = mix(ramp(0.0, 1.0), sky["horizon"], sky["zenith"])
    color = mix(ramp(-0.25 * max(sky["blur"], 0.01), 0.0), sky["ground"], above)
    bg = nt.nodes.new("ShaderNodeBackground")
    nt.links.new(color, bg.inputs["Color"])
    nt.links.new(bg.outputs[0], nt.nodes.new("ShaderNodeOutputWorld").inputs["Surface"])
    world["dccmcp_sky"] = json.dumps(sky)


def add_lights(scene, lights):
    """Manifest lights (max.export_pbr, already in meters and Blender watts) into one 'Lights' collection."""
    from mathutils import Matrix  # only inside Blender: the tests' stand-in bpy has no mathutils
    coll = bpy.data.collections.new("Lights")
    scene.collection.children.link(coll)
    for rec in lights:
        data = bpy.data.lights.new(rec["name"], rec["type"])
        if rec["type"] == "AREA":
            data.shape = rec["shape"]
            data.size, data.size_y = rec["size"]
        elif rec["type"] == "SUN":
            data.angle = rec["angle"]  # power is the sun's strength, W/m2
        else:
            data.shadow_soft_size = rec["radius"]
        data.energy, data.color = rec["power"], rec["color"]
        ob = bpy.data.objects.new(rec["name"], data)
        coll.objects.link(ob)
        ob.matrix_world = Matrix(rec["matrix"])
        ob.visible_camera = rec["visible"]["camera"]
        ob.visible_glossy = rec["visible"]["glossy"]
        ob.visible_transmission = rec["visible"]["transmission"]
        ob.hide_render = not rec["on"]


def pbr_check():
    """Compare every material imported by import_pbr with what its manifest asked for."""
    mats, mismatches = {}, []
    for mat in bpy.data.materials:
        if "dccmcp_pbr" not in mat:
            continue
        actual = mats[mat.name] = read_material(mat)
        mismatches += compare(mat.name, actual, json.loads(mat["dccmcp_pbr"]))
        for socket, got in actual.items():
            if got and got.get("image") and not Path(got["image"]).exists():
                mismatches.append(f"{mat.name}.{socket}: image file missing {got['image']}")
    if not mats:
        mismatches.append("no material was set up by blender.import_pbr; run it on a max.export_pbr manifest first")
    return {"materials": mats, "mismatches": mismatches}


def plain(value):
    try:
        json.dumps(value)
        return value
    except (TypeError, ValueError):
        return repr(value)


def handle(req):
    cmd, args, output = req["cmd"], req.get("args") or {}, req.get("output")
    if cmd == "ping":
        return {"version": bpy.app.version_string}
    if cmd == "import_pbr":  # its input is a .json manifest, not something load() opens
        return import_pbr(req["input"], output)
    load(req.get("input"))
    if cmd == "pbr_check":
        return pbr_check()
    if cmd == "info":
        return info()
    if cmd == "save":
        bpy.ops.wm.save_as_mainfile(filepath=output)
        return {"file": output}
    if cmd == "export":
        fmt = args["format"]
        if fmt not in EXPORTERS:
            raise Refused(f"unknown export format {fmt!r}; works: {', '.join(EXPORTERS)}")
        path, defaults = EXPORTERS[fmt]
        op(path)(filepath=output, **{**defaults, **(args.get("options") or {})})
        return {"file": output, "format": fmt}
    if cmd == "render":
        return render(output, **args)
    if cmd == "python":
        ns = {"bpy": bpy, "result": None}
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            exec(compile(args["code"], "<blender.python>", "exec"), ns)
        bpy.ops.wm.save_as_mainfile(filepath=output)
        return {"result": plain(ns["result"]), "stdout": out.getvalue()[-20000:], "file": output}
    raise Refused(f"unknown command {cmd!r}")


def main():
    req_path, res_path = sys.argv[sys.argv.index("--") + 1:][:2]
    try:
        reply = {"ok": True, "result": handle(json.loads(Path(req_path).read_text(encoding="utf-8")))}
    except Refused as e:
        reply = {"ok": False, "error": str(e)}
    except Exception as e:  # operator errors arrive as RuntimeError with Blender's message
        reply = {"ok": False, "error": f"{type(e).__name__}: {e}", "trace": traceback.format_exc(limit=5)}
    Path(res_path).write_text(json.dumps(reply, default=repr), encoding="utf-8")


if __name__ == "__main__":
    main()
