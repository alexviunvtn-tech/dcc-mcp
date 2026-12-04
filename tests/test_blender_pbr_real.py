"""blender.import_pbr / pbr_check in a real Blender: needs the bpy module (pip install bpy), skipped otherwise.

Builds what max.export_pbr would write: FBX parts with a cube, four textures and a manifest.
"""
import json
from pathlib import Path

import pytest

bpy = pytest.importorskip("bpy")

from plugins.blender import runner  # noqa: E402


def png(path: Path) -> None:
    img = bpy.data.images.new(path.stem, 4, 4)
    img.filepath_raw = str(path)
    img.file_format = "PNG"
    img.save()


def cube_fbx(path: Path, obj_name: str, mat_name: str) -> None:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.mesh.primitive_cube_add()
    ob = bpy.context.active_object
    ob.name = obj_name
    ob.data.materials.append(bpy.data.materials.new(mat_name))
    path.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.export_scene.fbx(filepath=str(path), use_selection=True)


@pytest.fixture
def exported(tmp_path):
    """v003 of an asset as max.export_pbr leaves it: two parts sharing material Brick."""
    tex = tmp_path / "v003_max_tex"
    tex.mkdir()
    for slot in ("base_color", "roughness", "metallic", "normal"):
        png(tex / f"Brick_{slot}.png")
    cube_fbx(tmp_path / "v003_max_parts" / "Wall_1.fbx", "Wall_1", "Brick")
    cube_fbx(tmp_path / "v003_max_parts" / "Wall_2.fbx", "Wall_2", "Brick")
    manifest = {"contract": 1, "tex_dir": "v003_max_tex",
                "parts": [{"fbx": "v003_max_parts/Wall_1.fbx", "objects": ["Wall_1"], "materials": ["Brick"]},
                          {"fbx": "v003_max_parts/Wall_2.fbx", "objects": ["Wall_2"], "materials": ["Brick"]}],
                "materials": {"Brick": {
                    "base_color": {"file": "Brick_base_color.png", "uv": 1},
                    "roughness": {"file": "Brick_roughness.png", "uv": 1, "invert": True},
                    "metallic": {"value": 0.25},
                    "normal": {"file": "Brick_normal.png", "uv": 1, "max_flip_green": False}}}}
    path = tmp_path / "v003_max.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    return path, tmp_path / "v004_blender.blend"


def linked_from(inp):
    return inp.links[0].from_node if inp.is_linked else None


def test_import_pbr_builds_principled_and_check_passes(exported):
    manifest, out = exported
    assert runner.import_pbr(str(manifest), str(out)) == {"parts": 2, "materials": 1, "lights": 0, "cameras": 0,
                                                              "empty_slots": [], "warnings": []}
    bpy.ops.wm.open_mainfile(filepath=str(out))
    assert sorted(c.name for c in bpy.context.scene.collection.children) == ["Wall_1", "Wall_2"]
    assert [m.name for m in bpy.data.materials if m.users] == ["Brick"]  # Brick.001 merged
    assert {ob.material_slots[0].material.name for ob in bpy.data.objects if ob.type == "MESH"} == {"Brick"}

    nodes = bpy.data.materials["Brick"].node_tree.nodes
    bsdf = next(n for n in nodes if n.type == "BSDF_PRINCIPLED")
    base = linked_from(bsdf.inputs["Base Color"])
    assert base.type == "TEX_IMAGE" and base.image.colorspace_settings.name == "sRGB"
    inv = linked_from(bsdf.inputs["Roughness"])
    assert inv.type == "INVERT" and linked_from(inv.inputs["Color"]).image.colorspace_settings.name == "Non-Color"
    assert not bsdf.inputs["Metallic"].is_linked and abs(bsdf.inputs["Metallic"].default_value - 0.25) < 1e-6
    nm = linked_from(bsdf.inputs["Normal"])
    assert nm.type == "NORMAL_MAP" and nm.space == "TANGENT"
    assert (linked_from(nm.inputs["Color"]).type == "COMBINE_COLOR") is runner.MAX_NORMAL_DIRECTX

    check = runner.pbr_check()
    assert check["mismatches"] == [], check


def test_pbr_check_catches_wrong_colorspace_and_missing_texture(exported):
    manifest, out = exported
    runner.import_pbr(str(manifest), str(out))
    bpy.ops.wm.open_mainfile(filepath=str(out))
    bsdf = next(n for n in bpy.data.materials["Brick"].node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    linked_from(bsdf.inputs["Base Color"]).image.colorspace_settings.name = "Non-Color"
    (manifest.parent / "v003_max_tex" / "Brick_metallic.png").unlink()  # not used: metallic is a value
    (manifest.parent / "v003_max_tex" / "Brick_roughness.png").unlink()
    check = runner.pbr_check()
    assert "Brick.Base Color: expected sRGB, got Non-Color" in check["mismatches"]
    assert any("Brick.Roughness: image file missing" in m for m in check["mismatches"])


def test_material_missing_from_manifest_is_a_warning(exported):
    manifest, out = exported
    data = json.loads(manifest.read_text(encoding="utf-8"))
    data["materials"] = {}
    manifest.write_text(json.dumps(data), encoding="utf-8")
    r = runner.import_pbr(str(manifest), str(out))
    assert r["warnings"] == ["material Brick is not in the manifest"] and r["materials"] == 0


def manifest_of(tmp_path, parts, materials):
    data = {"contract": 1, "tex_dir": "tex", "materials": materials,
            "parts": [{"fbx": f"parts/{o}.fbx", "objects": [o], "materials": [m]} for o, m in parts]}
    (tmp_path / "tex").mkdir(exist_ok=True)
    for o, m in parts:
        cube_fbx(tmp_path / "parts" / f"{o}.fbx", o, m)
    path = tmp_path / "v002_max.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def roughness_of(ob_name):
    mat = bpy.data.objects[ob_name].material_slots[0].material
    bsdf = next(n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    return mat.name, round(bsdf.inputs["Roughness"].default_value, 3)


def test_real_dot_suffix_names_are_not_mixed_up(tmp_path):
    """Wood on two parts plus a different, real Wood.001: Blender's own .001 renaming must not swap them."""
    manifest = manifest_of(tmp_path, [("O1", "Wood"), ("O2", "Wood"), ("O3", "Wood.001")],
                           {"Wood": {"roughness": {"value": 0.1}}, "Wood.001": {"roughness": {"value": 0.9}}})
    out = tmp_path / "v003_blender.blend"
    assert runner.import_pbr(str(manifest), str(out))["warnings"] == []
    bpy.ops.wm.open_mainfile(filepath=str(out))
    assert [roughness_of(o) for o in ("O1", "O2", "O3")] == [("Wood", 0.1), ("Wood", 0.1), ("Wood.001", 0.9)]
    assert runner.pbr_check()["mismatches"] == []


def test_only_dot_suffix_name_on_two_parts(tmp_path):
    manifest = manifest_of(tmp_path, [("O1", "Wood.001"), ("O2", "Wood.001")],
                           {"Wood.001": {"roughness": {"value": 0.3}}})
    out = tmp_path / "v003_blender.blend"
    assert runner.import_pbr(str(manifest), str(out)) == {"parts": 2, "materials": 1, "lights": 0, "cameras": 0,
                                                              "empty_slots": [], "warnings": []}
    bpy.ops.wm.open_mainfile(filepath=str(out))
    assert [roughness_of(o) for o in ("O1", "O2")] == [("Wood.001", 0.3), ("Wood.001", 0.3)]



def test_bump_height_map_and_manifest_colorspace(tmp_path):
    (tmp_path / "tex").mkdir()
    png(tmp_path / "tex" / "h.png")
    png(tmp_path / "tex" / "r.png")
    manifest = manifest_of(tmp_path, [("O1", "Bumpy")], {"Bumpy": {
        "roughness": {"file": "r.png", "uv": 1, "colorspace": "sRGB"},
        "normal": {"file": "h.png", "uv": 1, "colorspace": "sRGB", "bump": True}}})
    out = tmp_path / "v003_blender.blend"
    runner.import_pbr(str(manifest), str(out))
    bpy.ops.wm.open_mainfile(filepath=str(out))
    bsdf = next(n for n in bpy.data.materials["Bumpy"].node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    nm = linked_from(bsdf.inputs["Normal"])  # the height map arrives converted to a normal map
    assert nm.type == "NORMAL_MAP" and "v003_blender_tex" in linked_from(nm.inputs["Color"]).image.filepath
    assert linked_from(bsdf.inputs["Roughness"]).image.colorspace_settings.name == "sRGB"
    assert runner.pbr_check()["mismatches"] == []


def test_lights_go_to_a_lights_collection(exported):
    manifest, out = exported
    man = json.loads(manifest.read_text(encoding="utf-8"))
    move = [[1, 0, 0, 1.0], [0, 1, 0, 2.0], [0, 0, 1, 2.4], [0, 0, 0, 1]]
    man["lights"] = [
        {"name": "Strip", "type": "AREA", "shape": "RECTANGLE", "size": [0.02, 2.3], "power": 0.72, "on": True,
         "color": [1.0, 0.5, 0.25], "visible": {"camera": True, "glossy": True, "transmission": False},
         "matrix": move},
        {"name": "Bulb", "type": "POINT", "radius": 0.005, "power": 0.1, "on": False, "color": [1, 1, 1],
         "visible": {"camera": False, "glossy": True, "transmission": True}, "matrix": move},
        {"name": "Sun", "type": "SUN", "angle": 0.01, "power": 250.0, "on": True, "color": [1, 0.9, 0.8],
         "visible": {"camera": True, "glossy": True, "transmission": True}, "matrix": move}]
    manifest.write_text(json.dumps(man), encoding="utf-8")
    assert runner.import_pbr(str(manifest), str(out))["lights"] == 3
    coll = bpy.data.collections["Lights"]
    assert coll.name in [c.name for c in bpy.context.scene.collection.children]
    strip, bulb = coll.objects["Strip"], coll.objects["Bulb"]
    assert (strip.data.type, strip.data.shape) == ("AREA", "RECTANGLE")
    assert (round(strip.data.size, 4), round(strip.data.size_y, 4)) == (0.02, 2.3)
    assert round(strip.data.energy, 4) == 0.72 and list(strip.data.color) == pytest.approx([1.0, 0.5, 0.25])
    assert list(strip.matrix_world.translation) == pytest.approx([1.0, 2.0, 2.4])
    assert (strip.visible_camera, strip.visible_glossy, strip.visible_transmission) == (True, True, False)
    assert bulb.data.type == "POINT" and round(bulb.data.shadow_soft_size, 4) == 0.005
    assert bulb.hide_render and not bulb.visible_camera
    sun = coll.objects["Sun"]
    assert sun.data.type == "SUN" and round(sun.data.angle, 4) == 0.01 and round(sun.data.energy, 1) == 250.0


def sky_seen(direction):
    """Render 4x4 pixels of the world alone, camera looking straight 'up', 'down' or 'side'."""
    import math
    import numpy as np
    sc = bpy.context.scene
    for ob in list(sc.objects):
        ob.hide_render = True
    cam = bpy.data.objects.new("probe", bpy.data.cameras.new("probe"))
    sc.collection.objects.link(cam)
    cam.data.lens = 500
    cam.rotation_euler = {"up": (math.pi, 0, 0), "down": (0, 0, 0), "side": (math.pi / 2, 0, 0)}[direction]
    sc.camera = cam
    sc.render.engine = "CYCLES"
    sc.cycles.samples = 4
    sc.cycles.use_denoising = False
    sc.view_settings.view_transform = "Standard"
    sc.render.resolution_x = sc.render.resolution_y = 4
    sc.render.resolution_percentage = 100
    bpy.ops.render.render()
    viewer = bpy.data.images["Render Result"]
    path = str(Path(bpy.app.tempdir) / "sky_probe.exr")
    sc.render.image_settings.file_format = "OPEN_EXR"
    viewer.save_render(filepath=path)
    img = bpy.data.images.load(path)
    px = np.array(img.pixels[:]).reshape(4, 4, 4)[..., :3].mean(axis=(0, 1))
    bpy.data.images.remove(img)
    bpy.data.objects.remove(cam)
    return px.tolist()


def test_sky_becomes_the_world(exported):
    manifest, out = exported
    man = json.loads(manifest.read_text(encoding="utf-8"))
    man["sky"] = {"type": "gradient", "zenith": [2.0, 1.0, 0.5], "horizon": [1.0, 1.0, 1.0],
                  "ground": [0.1, 0.2, 0.3], "blur": 0.3}
    manifest.write_text(json.dumps(man), encoding="utf-8")
    runner.import_pbr(str(manifest), str(out))
    assert "dccmcp_sky" in bpy.context.scene.world
    assert sky_seen("up") == pytest.approx([2.0, 1.0, 0.5], abs=0.03)
    assert sky_seen("down") == pytest.approx([0.1, 0.2, 0.3], abs=0.03)
    assert sky_seen("side") == pytest.approx([1.0, 1.0, 1.0], abs=0.1)


def test_cameras_keep_max_horizontal_fov_and_render_size(exported):
    import math
    from bpy_extras.object_utils import world_to_camera_view
    from mathutils import Vector
    manifest, out = exported
    man = json.loads(manifest.read_text(encoding="utf-8"))
    # camera at (0, -5, 1.5) looking along +Y (Max rows: x=(1,0,0), y=(0,0,1), z=(0,-1,0))
    look_y = [[1, 0, 0, 0.0], [0, 0, -1, -5.0], [0, 1, 0, 1.5], [0, 0, 0, 1]]
    man["cameras"] = [{"name": "Cam_Wide", "fov": 90.0, "clip": None, "matrix": look_y},
                      {"name": "Cam_Close", "fov": 60.0, "clip": [0.1, 50.0], "matrix": look_y}]
    man["render"] = {"width": 2000, "height": 1500, "pixel_aspect": 1.0, "camera": "Cam_Close"}
    manifest.write_text(json.dumps(man), encoding="utf-8")
    assert runner.import_pbr(str(manifest), str(out))["cameras"] == 2
    sc = bpy.context.scene
    assert sc.camera.name == "Cam_Close" and sc.camera.name in bpy.data.collections["Cameras"].objects
    assert (sc.render.resolution_x, sc.render.resolution_y) == (2000, 1500)
    cam = sc.camera
    assert (round(cam.data.clip_start, 4), round(cam.data.clip_end, 4)) == (0.1, 50.0)
    # a point on the edge of Max's horizontal FOV lands on the frame edge in Blender
    edge = Vector((10 * math.tan(math.radians(30)), 5.0, 1.5))
    assert world_to_camera_view(sc, cam, edge).x == pytest.approx(1.0, abs=1e-4)
    wide = bpy.data.objects["Cam_Wide"]
    assert world_to_camera_view(sc, wide, Vector((10.0, 5.0, 1.5))).x == pytest.approx(1.0, abs=1e-4)


def test_emission_strength_one_renders_radiance_one(exported):
    import math
    import numpy as np
    manifest, out = exported
    man = json.loads(manifest.read_text(encoding="utf-8"))
    man["materials"]["Brick"] = {"base_color": {"value": [0.0, 0.0, 0.0]}, "roughness": {"value": 1.0},
                                 "metallic": {"value": 0.0}, "emission": {"value": [1.0, 0.5, 0.25]},
                                 "emission_strength": {"value": 2.0}}
    manifest.write_text(json.dumps(man), encoding="utf-8")
    runner.import_pbr(str(manifest), str(out))
    assert runner.pbr_check()["mismatches"] == []
    sc = bpy.context.scene
    sc.world = None
    wall = bpy.data.objects["Wall_1"]
    for ob in sc.objects:
        ob.hide_render = ob is not wall
    cam = bpy.data.objects.new("probe", bpy.data.cameras.new("probe"))
    sc.collection.objects.link(cam)
    cam.data.lens = 300
    cam.location = wall.matrix_world.translation + wall.matrix_world.to_3x3() @ __import__("mathutils").Vector((0, 0, 6))
    cam.rotation_euler = (wall.matrix_world.translation - cam.location).to_track_quat("-Z", "Y").to_euler()
    sc.camera = cam
    sc.render.engine, sc.cycles.samples, sc.cycles.use_denoising = "CYCLES", 4, False
    sc.view_settings.view_transform = "Standard"
    sc.render.resolution_x = sc.render.resolution_y = 4
    sc.render.resolution_percentage = 100
    bpy.ops.render.render()
    path = str(Path(bpy.app.tempdir) / "emit_probe.exr")
    sc.render.image_settings.file_format = "OPEN_EXR"
    bpy.data.images["Render Result"].save_render(filepath=path)
    img = bpy.data.images.load(path)
    px = np.array(img.pixels[:]).reshape(4, 4, 4)[1:3, 1:3, :3].mean(axis=(0, 1))
    assert px.tolist() == pytest.approx([2.0, 1.0, 0.5], abs=0.02)


def test_fbx_placeholder_for_an_empty_sub_material_is_not_a_warning(tmp_path):
    cube_fbx(tmp_path / "v003_max_parts" / "Pot.fbx", "Pot", "Material #2 Slot #4")
    man = {"contract": 1, "tex_dir": "v003_max_tex", "multis": ["Material #2"],
           "parts": [{"fbx": "v003_max_parts/Pot.fbx", "objects": ["Pot"], "materials": []}], "materials": {}}
    path = tmp_path / "v003_max.json"
    path.write_text(json.dumps(man), encoding="utf-8")
    r = runner.import_pbr(str(path), str(tmp_path / "v004_blender.blend"))
    assert r["warnings"] == [] and r["empty_slots"] == ["Material #2 Slot #4"]


def test_map_amount_and_bump_strength(exported):
    manifest, out = exported
    man = json.loads(manifest.read_text(encoding="utf-8"))
    brick = man["materials"]["Brick"]
    brick["roughness"]["mix"] = {"amount": 0.35, "value": 0.2}
    brick["base_color"]["mix"] = {"amount": 0.25, "value": [0.1, 0.2, 0.3]}
    brick["normal"] = {"file": "Brick_normal.png", "uv": 1, "bump": True, "strength": -0.1}
    manifest.write_text(json.dumps(man), encoding="utf-8")
    runner.import_pbr(str(manifest), str(out))
    assert runner.pbr_check()["mismatches"] == []
    got = runner.read_material(bpy.data.materials["Brick"])
    assert got["Roughness"]["mix"] == pytest.approx(0.35) and got["Roughness"]["invert"] is True
    assert got["Base Color"]["mix"] == pytest.approx(0.25)
    nm = next(n for n in bpy.data.materials["Brick"].node_tree.nodes if n.type == "NORMAL_MAP")
    assert nm.inputs["Strength"].default_value == pytest.approx(0.1)  # negative: the height is inverted instead


def ramp_png(path: Path, w=16, h=8) -> None:
    """Height rising left to right: the normal must lean left (-X) and stay level in Y."""
    img = bpy.data.images.new(path.stem, w, h)
    px = []
    for _y in range(h):
        for x in range(w):
            v = x / (w - 1)
            px += [v, v, v, 1.0]
    img.pixels = px
    img.filepath_raw = str(path)
    img.file_format = "PNG"
    img.save()


def test_height_map_becomes_a_normal_map(exported):
    import numpy as np
    manifest, out = exported
    ramp_png(manifest.parent / "v003_max_tex" / "Brick_height.png")
    man = json.loads(manifest.read_text(encoding="utf-8"))
    man["materials"]["Brick"]["normal"] = {"file": "Brick_height.png", "uv": 1, "bump": True, "strength": 0.3}
    manifest.write_text(json.dumps(man), encoding="utf-8")
    runner.import_pbr(str(manifest), str(out))
    assert runner.pbr_check()["mismatches"] == []
    got = runner.read_material(bpy.data.materials["Brick"])["Normal"]
    assert got["normal"] is True and got["bump"] is False and got["colorspace"] == "Non-Color"
    made = Path(got["image"])
    assert made.exists() and made.parent == out.parent / f"{out.stem}_tex"
    img = bpy.data.images.load(str(made), check_existing=False)
    img.colorspace_settings.name = "Non-Color"
    px = np.array(img.pixels[:]).reshape(img.size[1], img.size[0], -1)
    mid = px[4, 4:12, :3].mean(axis=0)
    assert mid[0] < 0.45 and abs(mid[1] - 0.5) < 0.02 and mid[2] > 0.5  # leans -X, level in Y, faces +Z
    nm = next(n for n in bpy.data.materials["Brick"].node_tree.nodes if n.type == "NORMAL_MAP")
    assert nm.inputs["Strength"].default_value == pytest.approx(0.3)
    assert not any(n.type in ("BUMP", "COMBINE_COLOR") for n in bpy.data.materials["Brick"].node_tree.nodes)
