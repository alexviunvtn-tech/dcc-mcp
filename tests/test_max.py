import math
"""max plugin without 3ds Max: slot logic as pure functions, bridge commands against a stand-in rt,
the backend against a real socket server running the bridge's respond()."""
import re

from plugins.max.bridge.dccmcp_max.slots import build_manifest, report_all, unique_names


# ---------- slots ----------
def bmp(path, exists=True, uv=1):
    return {"class": "Bitmaptexture", "file": path, "exists": exists, "uv": uv, "props": {}}


def phys(name, **props):
    # a real snapshot lists every property of the class; empty map slots are None
    base = {"base_color": [0.5, 0.5, 0.5], "roughness": 0.4, "roughness_inv": False, "metalness": 0.0,
            "base_color_map": None, "roughness_map": None, "metalness_map": None, "bump_map": None}
    return {"name": name, "class": "PhysicalMaterial", "objects": ["Box001"], "props": {**base, **props}, "subs": []}


def test_physical_with_four_files_is_ok():
    nb = {"class": "Normal_Bump", "file": None, "exists": True, "uv": 1,
          "props": {"normal_map": bmp("C:/t/n.png"), "flipgreen": False}}
    [r] = report_all([phys("Brick", base_color_map=bmp("C:/t/d.png"), roughness_map=bmp("C:/t/r.png"),
                           metalness_map=bmp("C:/t/m.png"), bump_map=nb)], [])
    assert r["verdict"] == "ok", r
    assert r["slots"]["normal"] == {"kind": "file", "file": "C:/t/n.png", "uv": 1, "invert": False,
                                    "colorspace": "sRGB", "max_flip_green": False}
    assert r["slots"]["base_color"] == {"kind": "file", "file": "C:/t/d.png", "uv": 1, "invert": False,
                                        "colorspace": "sRGB"}


def test_glossiness_is_inverted_values_are_kept():
    [r] = report_all([phys("G", roughness_inv=True, roughness_map=bmp("C:/t/g.png"))], [])
    assert r["slots"]["roughness"]["invert"] is True
    assert r["slots"]["metallic"] == {"kind": "value", "value": 0.0}
    assert r["slots"]["normal"] == {"kind": "none"} and r["verdict"] == "warn"


def test_missing_file_and_unknown_class_fail_procedural_alone_is_a_default():
    falloff = {"class": "Falloff", "file": None, "exists": True, "uv": 1, "props": {}}
    a, b, c = report_all([phys("A", base_color_map=bmp("C:/t/x.png", exists=False)),
                          phys("B", roughness_map=falloff),
                          {"name": "C", "class": "WeirdMtl", "objects": [], "props": {"k": 1}, "subs": []}], [])
    assert a["slots"]["base_color"] == {"kind": "missing", "file": "C:/t/x.png"} and a["verdict"] == "fail"
    assert b["slots"]["roughness"] == {"kind": "none"} and b["verdict"] == "warn"
    assert "roughness: Falloff skipped, no image inside it: Blender's default value" in b["problems"]
    assert c["verdict"] == "fail" and c["props"] == ["k"] and "WeirdMtl" in c["problems"][0]


def test_plain_bitmap_in_bump_slot_is_not_a_normal_map():
    [r] = report_all([phys("H", bump_map=bmp("C:/t/h.png"))], [])
    assert r["slots"]["normal"]["kind"] == "file" and r["slots"]["normal"]["bump"] is True and r["verdict"] == "ok"


def test_multisub_empty_slot_and_no_material_warn():
    multi = {"name": "M", "class": "Multimaterial", "objects": ["Wall"], "props": {},
             "subs": [phys("Sub1"), None]}
    reps = report_all([multi], ["Lonely001"])
    assert [r["name"] for r in reps] == ["Sub1", None]
    assert reps[0]["parent"] == "M" and reps[0]["objects"] == ["Wall"]
    assert reps[1]["problems"] == ["no material"] and reps[1]["objects"] == ["Lonely001"]
    assert reps[1]["verdict"] == "warn"


def test_duplicate_material_names_fail():
    reps = report_all([phys("Same"), phys("Same")], [])
    assert all(r["verdict"] == "fail" and any("duplicate" in p for p in r["problems"]) for r in reps)


def test_unique_names_are_safe_and_distinct():
    m = unique_names(["Кирпич", "Бетон", "Wall 01", "Wall_01"])
    assert len(set(m.values())) == 4
    assert all(re.fullmatch(r"[A-Za-z0-9_-]+", v) for v in m.values())
    assert m["Wall 01"] == "Wall_01" and m["Wall_01"] == "Wall_01_2"


def test_manifest_keeps_exact_names_and_drops_bad_slots():
    [r] = report_all([phys("Кирпич", base_color_map=bmp("C:/t/d.png"))], [])
    man = build_manifest([r], [{"fbx": "v003_max_parts/Box001.fbx", "objects": ["Box001"], "materials": ["Кирпич"]}],
                         {("Кирпич", "base_color"): "_______base_color.png"}, "v003_max_tex")
    assert man["contract"] == 1 and man["tex_dir"] == "v003_max_tex"
    assert man["parts"][0]["fbx"] == "v003_max_parts/Box001.fbx"
    assert man["materials"]["Кирпич"]["base_color"] == {"file": "_______base_color.png", "uv": 1, "colorspace": "sRGB"}
    assert man["materials"]["Кирпич"]["roughness"] == {"value": 0.4}
    assert "normal" not in man["materials"]["Кирпич"]


def test_table_out_of_date_fails_instead_of_reading_wrong_props():
    snap = phys("Old")
    del snap["props"]["roughness_inv"]
    [r] = report_all([snap], [])
    assert r["verdict"] == "fail" and "no property roughness_inv" in r["problems"][0]
    assert "roughness_map" in r["props"]


def test_standard_glossiness_value_becomes_roughness():
    snap = {"name": "Std", "class": "Standardmaterial", "objects": [], "subs": [],
            "props": {"diffuse": [1.0, 0.0, 0.0], "diffuseMap": None, "glossiness": 30, "glossinessMap": None,
                      "bumpMap": None, "diffuseMapEnable": True, "glossinessMapEnable": True, "bumpMapEnable": True}}
    [r] = report_all([snap], [])
    assert r["slots"]["roughness"] == {"kind": "value", "value": 0.7}
    assert r["slots"]["metallic"] == {"kind": "value", "value": 0.0}


def test_corona_legacy_mtl_glossiness_becomes_roughness_and_maps_are_read():
    # property names read in 3ds Max 2026 + Corona 14 (Khokhlovsky scene: 153 CoronaLegacyMtl)
    snap = {"name": "Bark", "class": "CoronaLegacyMtl", "objects": [], "subs": [],
            "props": {"colorDiffuse": [0.5, 0.4, 0.3], "texmapDiffuse": bmp("C:/t/d.png"), "texmapOnDiffuse": True,
                      "mapAmountDiffuse": 100.0, "reflectGlossiness": 0.3, "texmapReflectGlossiness": None,
                      "texmapOnReflectGlossiness": True, "mapamountReflectGlossiness": 100.0,
                      "texmapBump": None, "texmapOnBump": True}}
    [r] = report_all([snap], [])
    assert r["verdict"] != "fail"
    assert r["slots"]["base_color"]["kind"] == "file"
    assert r["slots"]["roughness"] == {"kind": "value", "value": 0.7}
    assert r["slots"]["metallic"] == {"kind": "value", "value": 0.0}


def test_map_switched_off_counts_as_no_map():
    [r] = report_all([phys("Off", roughness_map=bmp("C:/t/r.png"), roughness_map_on=False)], [])
    assert r["slots"]["roughness"] == {"kind": "value", "value": 0.4}


# ---------- bridge commands against a stand-in pymxs.runtime ----------
import json  # noqa: E402
import types  # noqa: E402
from pathlib import Path  # noqa: E402

import pytest  # noqa: E402

from plugins.max.bridge.dccmcp_max.commands import Bridge, BridgeError, respond  # noqa: E402


class Name:
    def __init__(self, s): self.s = s
    def __str__(self): return self.s
    def __eq__(self, other): return str(other) == self.s
    def __hash__(self): return hash(self.s)


class Color:
    cls, superclass = "Color", "Value"
    def __init__(self, r, g, b): self.r, self.g, self.b = r, g, b


class Obj:
    """A material, map or node: class name, superclass, properties."""
    def __init__(self, cls, superclass, **props):
        self.cls, self.superclass, self.props = cls, superclass, props

    def __getattr__(self, name):
        try:
            return self.__dict__["props"][name]
        except KeyError:
            raise AttributeError(name) from None


def mat(cls="PhysicalMaterial", name="Brick", **props):
    base = {"name": name, "base_color": Color(255, 0, 0), "roughness": 0.4, "roughness_inv": False,
            "metalness": 0.0, "base_color_map": None, "roughness_map": None, "metalness_map": None, "bump_map": None}
    return Obj(cls, "material", **{**base, **props})


def bitmap(path):
    return Obj("Bitmaptexture", "textureMap", filename=path, coords=Obj("StandardUVGen", "UVGenClass", mapChannel=2))


def node(name, material=None, faces=6):
    return Obj("Editable_Poly", "GeometryClass", name=name, material=material, faces=faces)


class FakeRt:
    def __init__(self, objects=(), unsaved=False, found=None):
        self.objects, self.unsaved, self.found = list(objects), unsaved, found
        self.calls = []
        self.sessionPaths = types.SimpleNamespace(add=lambda kind, d: self.calls.append(("sessionPaths.add", str(kind), d)))
        self.mapPaths = types.SimpleNamespace(getFullFilePath=self._full)

    def _full(self, p):
        return p if self.found is None or p in self.found else ""

    Name = Name
    def maxVersion(self): return [28000, 0, 0]
    def classOf(self, o): return Name(o.cls)
    def superClassOf(self, o): return Name(o.superclass)
    def getPropNames(self, o): return [Name(k) for k in o.props if k != "name" and not k.startswith("_") and k not in o.props.get("_hidden", ())]
    def getProperty(self, o, n): return o.props[str(n)]
    def getPolygonCount(self, n): return [n.faces, n.faces * 2]
    def getHandleByAnim(self, o):
        self.__dict__.setdefault("anims", {})[id(o)] = o
        return id(o)
    def getAnimByHandle(self, h): return self.anims[h]
    def _mtls(self, o):  # sub-materials in property order; empty entries of a list stay as None
        return [x for v in o.props.values() for x in (v if isinstance(v, list) else [v])
                if (isinstance(x, Obj) and x.superclass == "material") or (x is None and isinstance(v, list))]
    def getNumSubMtls(self, o): return len(self._mtls(o))
    def getSubMtl(self, o, i): return self._mtls(o)[i - 1]
    def _maps(self, o): return [v for v in o.props.values() if isinstance(v, Obj) and v.superclass == "textureMap"]
    def getNumSubTexmaps(self, o): return len(self._maps(o))
    def getSubTexmap(self, o, i): return self._maps(o)[i - 1]
    def getSaveRequired(self): return self.unsaved
    def loadMaxFile(self, path, quiet=False): self.calls.append(("loadMaxFile", path, quiet)); return True
    def saveMaxFile(self, path, quiet=False):
        Path(path).write_text("max", encoding="utf-8")
        self.calls.append(("saveMaxFile", path, quiet))
        return True


def test_respond_checks_token_json_and_command():
    b = Bridge(FakeRt())
    assert respond(b, "t", b"nope") == {"id": None, "ok": False, "error": "request is not a JSON object"}
    assert respond(b, "t", b'{"id": 1, "token": "x", "cmd": "ping"}')["error"] == "bad token"
    r = respond(b, "t", b'{"id": 2, "token": "t", "cmd": "teleport"}')
    assert r == {"id": 2, "ok": False, "error": "unknown command 'teleport'"}
    assert respond(b, "t", b'{"id": 3, "token": "t", "cmd": "ping"}') == {
        "id": 3, "ok": True, "result": {"max": "28000", "window": True}}


def test_open_refuses_unsaved_scene_without_force():
    rt = FakeRt(unsaved=True)
    with pytest.raises(BridgeError, match="unsaved changes"):
        Bridge(rt).handle("open", {"path": "C:/w/v001_house.max"})
    assert not [c for c in rt.calls if c[0] == "loadMaxFile"]
    Bridge(rt).handle("open", {"path": "C:/w/v001_house.max", "force": True})
    assert ("loadMaxFile", "C:/w/v001_house.max", True) in rt.calls


def test_open_adds_search_dirs_and_missing_file_is_reported(tmp_path):
    rt = FakeRt([node("Box001", mat(base_color_map=bitmap("C:/gone/d.png")))], found=set())
    b = Bridge(rt)
    b.handle("open", {"path": "C:/w/v001.max", "search_dirs": ["D:/tex"]})
    assert ("sessionPaths.add", "map", "D:/tex") in rt.calls
    [r] = b.handle("materials", {})["materials"]
    assert r["slots"]["base_color"] == {"kind": "missing", "file": "C:/gone/d.png"} and r["verdict"] == "fail"


def test_materials_groups_objects_converts_colors_reads_files(tmp_path):
    tex = tmp_path / "d.png"
    tex.write_bytes(b"png")
    shared = mat(base_color_map=bitmap(str(tex)))
    rt = FakeRt([node("Box001", shared), node("Box002", shared), node("Lonely"),
                 Obj("Camera", "camera", name="Cam", material=None)])
    reps = Bridge(rt).handle("materials", {})["materials"]
    assert [r["name"] for r in reps] == ["Brick", None]
    assert reps[0]["objects"] == ["Box001", "Box002"] and reps[1]["objects"] == ["Lonely"]
    assert reps[0]["slots"]["base_color"] == {"kind": "file", "file": str(tex), "uv": 2, "invert": False,
                                              "colorspace": "sRGB"}
    only = Bridge(rt).handle("materials", {"objects": ["Box002"]})["materials"]
    assert only[0]["objects"] == ["Box002"] and len(only) == 1


def test_materials_reads_multisub_children():
    multi = Obj("Multimaterial", "material", name="M", materialList=[mat(name="A"), None, mat(name="B")])
    reps = Bridge(FakeRt([node("Wall", multi)])).handle("materials", {})["materials"]
    assert [(r["name"], r["parent"]) for r in reps] == [("A", "M"), ("B", "M")]
    assert reps[0]["slots"]["base_color"] == {"kind": "value", "value": [1.0, 0.0, 0.0]}


def test_info_and_save(tmp_path):
    rt = FakeRt([node("Box001", mat(), faces=12), node("Box002", faces=6)])
    b = Bridge(rt)
    assert b.handle("info", {}) == {"objects": [
        {"name": "Box001", "class": "Editable_Poly", "faces": 12, "material": "Brick"},
        {"name": "Box002", "class": "Editable_Poly", "faces": 6, "material": None}], "total_faces": 18}
    out = tmp_path / "v002_max.max"
    assert b.handle("save", {"path": str(out)}) == {"file": str(out)} and out.exists()


def test_python_returns_result_and_stdout():
    r = Bridge(FakeRt()).handle("python", {"code": "print('hi'); result = rt.maxVersion()[0]"})
    assert r == {"result": 28000, "stdout": "hi\n"}


# ---------- export_pbr ----------
from plugins.max.bridge.dccmcp_max.slots import unique_names as _unique  # noqa: E402


class ExportRt(FakeRt):
    FBXEXP = "FBXEXP"

    def __init__(self, objects, **kw):
        super().__init__(objects, **kw)
        self.selection = [self.objects[-1]]
        self.exported = []

    def FBXExporterSetParam(self, k, v): self.calls.append(("fbx", k, v))
    def select(self, nodes): self.selection = list(nodes)
    def clearSelection(self): self.selection = []

    def exportFile(self, path, flag, selectedOnly=False, using=None):
        assert str(flag) == "noPrompt" and selectedOnly and using == "FBXEXP"
        Path(path).write_text("fbx", encoding="utf-8")
        self.exported.append((path, [n.name for n in self.selection]))
        self.calls.append(("exportFile", path))
        return True


def four_maps(tmp_path, name="Brick"):
    files = {}
    for slot in ("d", "r", "m", "n"):
        files[slot] = tmp_path / "src" / f"{name}_{slot}.png"
        files[slot].parent.mkdir(exist_ok=True)
        files[slot].write_bytes(b"png")
    nb = Obj("Normal_Bump", "textureMap", normal_map=bitmap(str(files["n"])), flipgreen=False)
    return mat(name=name, base_color_map=bitmap(str(files["d"])), roughness_map=bitmap(str(files["r"])),
               metalness_map=bitmap(str(files["m"])), bump_map=nb)


def export_args(tmp_path, **kw):
    w = tmp_path / "work"
    w.mkdir(exist_ok=True)
    return {"json_path": str(w / "v003_max.json"), "fbx_path": str(w / "v003_max.fbx"),
            "parts_dir": str(w / "v003_max_parts"), "tex_dir": str(w / "v003_max_tex"), **kw}


def test_export_object_split_writes_parts_textures_manifest(tmp_path):
    brick = four_maps(tmp_path)
    rt = ExportRt([node("Стена 1", brick), node("Стена 2", brick)])
    before = list(rt.selection)
    args = export_args(tmp_path, split="object")
    r = Bridge(rt).handle("export_pbr", args)
    safe = _unique(["Стена 1", "Стена 2"])
    assert [Path(p).name for p, _ in rt.exported] == [safe["Стена 1"] + ".fbx", safe["Стена 2"] + ".fbx"]
    assert [sel for _, sel in rt.exported] == [["Стена 1"], ["Стена 2"]]
    assert all(Path(p).parent.name == "v003_max_parts" for p, _ in rt.exported)
    assert sorted(p.name for p in Path(args["tex_dir"]).iterdir()) == [
        "Brick_base_color.png", "Brick_metallic.png", "Brick_normal.png", "Brick_roughness.png"]
    man = json.loads(Path(args["json_path"]).read_text(encoding="utf-8"))
    assert man["tex_dir"] == "v003_max_tex" and len(man["parts"]) == 2
    assert man["parts"][0] == {"fbx": f"v003_max_parts/{safe['Стена 1']}.fbx", "objects": ["Стена 1"],
                               "materials": ["Brick"]}
    assert list(man["materials"]) == ["Brick"]
    assert man["materials"]["Brick"]["normal"] == {"file": "Brick_normal.png", "uv": 2, "colorspace": "sRGB",
                                                   "max_flip_green": False}
    assert r == {"parts": 2, "materials": 1, "skipped": [], "baked": 0, "bake_cached": 0, "lights": 0, "cameras": 0,
                 "scene_skipped": [],
                 "files": [args["json_path"]]}
    assert rt.selection == before


def test_export_scene_split_one_fbx(tmp_path):
    rt = ExportRt([node("A", four_maps(tmp_path)), node("B")])
    args = export_args(tmp_path, split="scene")
    r = Bridge(rt).handle("export_pbr", args)
    assert r["files"] == [args["fbx_path"], args["json_path"]]
    assert rt.exported == [(args["fbx_path"], ["A", "B"])]
    man = json.loads(Path(args["json_path"]).read_text(encoding="utf-8"))
    assert man["parts"] == [{"fbx": "v003_max.fbx", "objects": ["A", "B"], "materials": ["Brick"]}]


def test_export_refuses_fail_unless_partial(tmp_path):
    rt = ExportRt([node("A", mat(name="Rough", roughness_map=bitmap("C:/gone/r.png")))], found=set())
    with pytest.raises(BridgeError, match="Rough.*missing"):
        Bridge(rt).handle("export_pbr", export_args(tmp_path))
    assert rt.exported == []
    args = export_args(tmp_path, allow_partial=True)
    r = Bridge(rt).handle("export_pbr", args)
    assert r["skipped"] == ["Rough.roughness: missing C:/gone/r.png"]
    man = json.loads(Path(args["json_path"]).read_text(encoding="utf-8"))
    assert "roughness" not in man["materials"]["Rough"]


def test_fbx_params_set_before_export(tmp_path):
    rt = ExportRt([node("A", mat())])
    Bridge(rt).handle("export_pbr", export_args(tmp_path, split="scene"))
    names = [c[:3] if c[0] == "fbx" else c[0] for c in rt.calls]
    first_export = names.index("exportFile")
    assert ("fbx", "EmbedTextures", True) in names[:first_export]
    assert ("fbx", "ASCII", False) in names[:first_export]


# ---------- install / start ----------
from plugins.max.install import install  # noqa: E402


def test_install_copies_bridge_and_writes_ms_stub(tmp_path):
    scripts, startup = tmp_path / "scripts", tmp_path / "scripts" / "startup"
    (Path(__file__).resolve().parent.parent / "plugins/max/bridge/dccmcp_max/__pycache__").mkdir(exist_ok=True)
    install(scripts, startup)
    install(scripts, startup)  # again: no error
    pkg = scripts / "dccmcp" / "dccmcp_max"
    assert (pkg / "commands.py").exists() and (pkg / "slots.py").exists() and (pkg / "server.py").exists()
    assert not (pkg / "__pycache__").exists()
    assert (startup / "dccmcp_bridge.ms").exists()


def test_start_without_pymxs_returns_none():
    import plugins.max.bridge.dccmcp_max as bridge_pkg
    assert bridge_pkg.start() is None


# ---------- backend over a real socket, and through the core ----------
import socket  # noqa: E402
import threading  # noqa: E402

import yaml  # noqa: E402

from dcc_mcp.assets import AssetStore  # noqa: E402
from dcc_mcp.registry import Registry  # noqa: E402
from dcc_mcp.runner import Runner  # noqa: E402
from plugins.max import register  # noqa: E402
from plugins.max.backend import MaxBackend, MaxError  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


class FakeMax:
    """Socket server speaking the bridge protocol, backed by a real Bridge over a stand-in rt."""

    def __init__(self, rt, state_path, token="tok"):
        self.bridge, self.token, self.state_path, self.conns = Bridge(rt), token, state_path, []
        self.srv = socket.create_server(("127.0.0.1", 0))
        threading.Thread(target=self._serve, daemon=True).start()

    def publish(self):
        self.state_path.write_text(json.dumps({"port": self.srv.getsockname()[1], "token": self.token}))

    def _serve(self):
        while True:
            try:
                conn, _ = self.srv.accept()
            except OSError:
                return
            self.conns.append(conn)
            threading.Thread(target=self._client, args=(conn,), daemon=True).start()

    def _client(self, conn):
        try:
            for line in conn.makefile("rb"):
                conn.sendall(json.dumps(respond(self.bridge, self.token, line)).encode() + b"\n")
        except OSError:
            return

    def die(self):
        self.srv.close()
        for c in self.conns:
            c.shutdown(socket.SHUT_RDWR)
            c.close()


def test_backend_connects_and_reports_errors(tmp_path):
    fake = FakeMax(FakeRt(), tmp_path / "state.json")
    fake.publish()
    b = MaxBackend({"state_file": str(tmp_path / "state.json")}, launch=lambda argv: pytest.fail("launched"))
    assert b.start("live")["version"] == "28000"
    with pytest.raises(MaxError, match="unknown command 'teleport'"):
        b.call("teleport")
    events = []
    b.subscribe(lambda e, d: events.append(e))
    fake.die()
    assert b.health() is False and events == ["lost"]


def test_backend_launches_max_when_no_bridge_answers(tmp_path):
    exe = tmp_path / "3dsmax.exe"
    exe.write_text("")
    fake = FakeMax(FakeRt(), tmp_path / "state.json")
    launched = []
    b = MaxBackend({"state_file": str(tmp_path / "state.json"), "exe": str(exe), "start_timeout": 5},
                   launch=lambda argv: (launched.append(argv), fake.publish()))
    b.start("live")
    assert launched == [[str(exe)]]


def test_backend_refuses_headless_wrong_token_and_missing_exe(tmp_path):
    with pytest.raises(ValueError, match="live"):
        MaxBackend({}).start("headless")
    fake = FakeMax(FakeRt(), tmp_path / "state.json", token="other")
    fake.state_path.write_text(json.dumps({"port": fake.srv.getsockname()[1], "token": "stale"}))
    b = MaxBackend({"state_file": str(fake.state_path), "exe": str(tmp_path / "nope.exe")})
    with pytest.raises(MaxError, match="not found"):
        b.start("live")


def test_raw_python_only_when_allowed():
    reg = Registry()
    register(reg, {})
    assert "max.python" not in reg.ops
    assert {"max.open", "max.info", "max.materials", "max.export_pbr", "max.save"} <= set(reg.ops)
    reg = Registry()
    register(reg, {"allow_raw": True})
    assert "max.python" in reg.ops


@pytest.fixture
def max_runner(tmp_path):
    def make(rt, source="house.max"):
        fake = FakeMax(rt, tmp_path / "state.json")
        fake.publish()
        reg = Registry()
        register(reg, {"state_file": str(tmp_path / "state.json")})
        src = tmp_path / source
        src.write_text("scene", encoding="utf-8")
        assets = AssetStore(tmp_path / "work")
        assets.import_file("house", src)
        return Runner(reg, assets)
    return make


def test_export_reports_json_last_and_tex_dir_names(max_runner, tmp_path):
    r = max_runner(ExportRt([node("A", four_maps(tmp_path))]))
    assert r.run_op("max.open", "house")["status"] == "ok"
    rep = r.run_op("max.export_pbr", "house", {"split": "object"})
    assert rep["status"] == "ok", rep
    assert r.assets.info("house")["versions"] == ["v001_house.max", "v002_max.json"]
    assert (tmp_path / "work/house/v002_max_tex/Brick_base_color.png").exists()
    assert (tmp_path / "work/house/v002_max_parts/A.fbx").exists()


def test_export_partial_warns_and_materials_check_fails(max_runner):
    r = max_runner(ExportRt([node("A", mat(name="Rough", roughness_map=bitmap("C:/gone/r.png")))], found=set()))
    assert r.run_op("max.materials", "house")["status"] == "fail"
    assert r.run_op("max.export_pbr", "house")["status"] == "fail"
    rep = r.run_op("max.export_pbr", "house", {"allow_partial": True})
    assert rep["status"] == "warn" and rep["metrics"]["skipped"] == ["Rough.roughness: missing C:/gone/r.png"]


def test_open_rejects_non_max_file(max_runner):
    rep = max_runner(FakeRt(), source="house.fbx").run_op("max.open", "house")
    assert rep["status"] == "fail" and "opens .max" in rep["notes"]


def test_save_writes_next_max_version(max_runner):
    r = max_runner(FakeRt())
    assert r.run_op("max.save", "house")["status"] == "ok"
    assert r.assets.info("house")["versions"][-1] == "v002_max.max"


def test_example_recipe_is_valid():
    from plugins.blender import register as register_blender
    reg = Registry()
    register(reg, {})
    register_blender(reg, {})
    reg.add_recipe("max_to_blender", yaml.safe_load(
        (ROOT / "plugins/max/examples/max_to_blender.yaml").read_text(encoding="utf-8")))


# ---------- final review fixes ----------
def test_same_material_instance_in_two_places_is_one_row():
    glass = phys("Glass")
    glass["id"] = 7
    m1 = {"name": "M1", "class": "Multimaterial", "objects": ["A"], "props": {}, "subs": [glass], "id": 1}
    m2 = {"name": "M2", "class": "Multimaterial", "objects": ["B"], "props": {}, "subs": [dict(glass)], "id": 2}
    reps = report_all([m1, m2], [])
    assert [r["name"] for r in reps] == ["Glass"]
    assert reps[0]["objects"] == ["A", "B"] and not any("duplicate" in p for p in reps[0]["problems"])


def test_manifest_leaves_out_duplicate_names():
    a, b = phys("Same"), phys("Same")
    a["id"], b["id"] = 1, 2
    reps = report_all([a, b], [])
    assert all(r["verdict"] == "fail" for r in reps)
    assert build_manifest(reps, [], {}, "t")["materials"] == {}


def test_missing_file_hints_search_dirs():
    [r] = report_all([phys("A", base_color_map=bmp("tex/d.png", exists=False))], [])
    assert "search_dirs" in r["problems"][0]


def test_tiling_and_normal_swaps_warn():
    tiled = {**bmp("C:/t/d.png"), "placement": {"U_Tiling": 4.0}}
    nb = {"class": "Normal_Bump", "file": None, "exists": True, "uv": 1,
          "props": {"normal_map": bmp("C:/t/n.png"), "flipgreen": False, "swap_rg": True}}
    [r] = report_all([phys("T", base_color_map=tiled, bump_map=nb)], [])
    assert r["verdict"] == "warn" and r["slots"]["base_color"]["kind"] == "bake"  # tiling is baked now
    assert any("normal" in p and "swap_rg" in p for p in r["problems"])


def test_bridge_merges_shared_submaterial(tmp_path):
    glass = mat(name="Glass")
    rt = FakeRt([node("A", Obj("Multimaterial", "material", name="M1", materialList=[glass])),
                 node("B", glass)])
    reps = Bridge(rt).handle("materials", {})["materials"]
    assert [(r["name"], r["objects"]) for r in reps] == [("Glass", ["A", "B"])] and reps[0]["verdict"] != "fail"


def test_bridge_reads_tiling_and_finds_existing_absolute_file(tmp_path):
    tex = tmp_path / "d.png"
    tex.write_bytes(b"png")
    b = bitmap(str(tex))
    b.props["coords"].props.update(U_Tiling=4.0, V_Tiling=1.0, U_Offset=0.0, V_Offset=0.0, W_Angle=0.0)
    rt = FakeRt([node("A", mat(base_color_map=b))], found=set())  # Max's search returns "" but the file exists
    [r] = Bridge(rt).handle("materials", {})["materials"]
    assert r["slots"]["base_color"]["kind"] == "bake"  # found on disk, tiled: baked with its tiling
    assert not any("missing" in p for p in r["problems"])


def test_export_refuses_duplicate_object_names(tmp_path):
    rt = ExportRt([node("Box001", mat(name="A")), node("Box001", mat(name="B"))])
    with pytest.raises(BridgeError, match="Box001"):
        Bridge(rt).handle("export_pbr", export_args(tmp_path, allow_partial=True))
    assert rt.exported == []


def test_textures_embedded_only_for_scene_split(tmp_path):
    rt = ExportRt([node("A", mat())])
    Bridge(rt).handle("export_pbr", export_args(tmp_path, split="object"))
    assert ("fbx", "EmbedTextures", False) in rt.calls
    rt = ExportRt([node("A", mat())])
    Bridge(rt).handle("export_pbr", export_args(tmp_path))  # default: one FBX for the scene
    assert ("fbx", "EmbedTextures", True) in rt.calls and len(rt.exported) == 1


def test_startup_stub_is_ascii_and_finds_scripts_at_run_time(tmp_path):
    install(tmp_path / "Пользователь" / "scripts", tmp_path / "s" / "startup")
    stub = (tmp_path / "s" / "startup" / "dccmcp_bridge.ms").read_bytes()
    assert stub.isascii() and b"getDir #userScripts" in stub and b"dccmcp_max.start()" in stub


# ---------- classes confirmed by probe.py on 3ds Max 2026.3.2 ----------
def openpbr(name="O", **props):
    base = {"base_color": [0.8, 0.8, 0.8], "specular_roughness": 0.3, "base_metalness": 0.0,
            "base_color_map": None, "specular_roughness_map": None, "base_metalness_map": None,
            "geometry_normal_map": None, "bump_map": None}
    return {"name": name, "class": "OpenPBR_Material", "objects": ["A"], "props": {**base, **props}, "subs": []}


def test_openpbr_plain_bitmap_in_geometry_normal_is_a_normal_map():
    [r] = report_all([openpbr(base_color_map=bmp("C:/t/d.png"), specular_roughness_map=bmp("C:/t/r.png"),
                              geometry_normal_map=bmp("C:/t/n.png"))], [])
    assert r["verdict"] == "ok", r
    assert r["slots"]["roughness"]["invert"] is False and r["slots"]["metallic"] == {"kind": "value", "value": 0.0}
    assert r["slots"]["normal"] == {"kind": "file", "file": "C:/t/n.png", "uv": 1, "invert": False,
                                    "colorspace": "sRGB", "max_flip_green": False}


def test_openpbr_height_in_bump_slot_is_not_a_normal_map():
    [r] = report_all([openpbr(bump_map=bmp("C:/t/h.png"))], [])
    assert r["slots"]["normal"]["kind"] == "file" and r["slots"]["normal"]["bump"] is True


def test_pbr_metal_rough_glossiness_and_green_flip():
    snap = {"name": "P", "class": "PBRMetalRough", "objects": [], "subs": [],
            "props": {"baseColor": [1.0, 1.0, 1.0], "base_color_map": None, "roughness": 0.5,
                      "roughness_map": bmp("C:/t/g.png"), "useGlossiness": True, "metalness": 1.0,
                      "metalness_map": None, "norm_map": bmp("C:/t/n.png"), "normal_flip_green": True}}
    [r] = report_all([snap], [])
    assert r["slots"]["roughness"]["invert"] is True
    assert r["slots"]["normal"]["max_flip_green"] is True and r["verdict"] == "ok"


def test_standard_map_switched_off_by_its_enable_flag():
    snap = {"name": "S", "class": "Standardmaterial", "objects": [], "subs": [],
            "props": {"diffuse": [1.0, 0.0, 0.0], "diffuseMap": bmp("C:/t/d.png"), "diffuseMapEnable": False,
                      "glossiness": 30, "glossinessMap": None, "glossinessMapEnable": True,
                      "bumpMap": None, "bumpMapEnable": True}}
    [r] = report_all([snap], [])
    assert r["slots"]["base_color"] == {"kind": "value", "value": [1.0, 0.0, 0.0]}


def test_bridge_reads_props_max_does_not_list(tmp_path):
    """Standardmaterial's diffuseMap / glossinessMap / bumpMap are readable but not in getPropNames."""
    tex = tmp_path / "d.png"
    tex.write_bytes(b"png")
    std = Obj("Standardmaterial", "material", name="Std", diffuse=Color(255, 255, 255), diffuseMap=bitmap(str(tex)),
              diffuseMapEnable=True, glossiness=50, glossinessMap=None, glossinessMapEnable=True, bumpMap=None,
              bumpMapEnable=True, _hidden=("diffuseMap", "glossinessMap", "bumpMap", "diffuseMapEnable",
                                           "glossinessMapEnable", "bumpMapEnable"))
    [r] = Bridge(FakeRt([node("A", std)])).handle("materials", {})["materials"]
    assert r["slots"]["base_color"]["kind"] == "file" and r["slots"]["roughness"] == {"kind": "value", "value": 0.5}
    assert not any("out of date" in p for p in r["problems"])


def test_unreadable_property_does_not_break_the_report():
    """Live 3ds Max 2026: reading Bitmaptexture.bitmap for a lost file raises 'Error opening bitmap'."""
    class Raising(FakeRt):
        def getProperty(self, o, n):
            if str(n) == "bitmap":
                raise RuntimeError("MAXScript exception raised.\n-- Runtime error: Error opening bitmap")
            return super().getProperty(o, n)
    lost = bitmap("C:/gone.png")
    lost.props["bitmap"] = None
    [r] = Bridge(Raising([node("A", mat(base_color_map=lost))], found=set())).handle("materials", {})["materials"]
    assert r["slots"]["base_color"] == {"kind": "missing", "file": "C:/gone.png"}


def test_merged_rows_keep_problems_of_every_place():
    """Live: Brick on a box and in a Multi/Sub with an empty slot lost the empty-slot warning when merged."""
    brick = phys("Brick", bump_map={"class": "Normal_Bump", "file": None, "exists": True, "uv": 1,
                                    "props": {"normal_map": bmp("C:/t/n.png"), "flipgreen": False}})
    brick["id"] = 5
    multi = {"name": "M", "class": "Multimaterial", "objects": ["Teapot"], "props": {}, "subs": [brick, None], "id": 6}
    [r] = report_all([brick, multi], [])
    assert r["objects"] == ["Box001", "Teapot"]
    assert any("empty sub-material slot 2" in p for p in r["problems"]) and r["verdict"] == "warn"


# ---------- Corona (probe on 3ds Max 2026 + Corona, 2026-12-04) ----------
def corona(name="C", **props):
    base = {"baseColor": [0.5, 0.5, 0.5], "baseTexmap": None, "baseTexmapOn": True, "baseMapAmount": 100.0,
            "baseRoughness": 0.25, "baseRoughnessTexmap": None, "baseRoughnessTexmapOn": True,
            "baseRoughnessMapAmount": 100.0, "roughnessMode": 0, "metalnessMode": 0, "metalnessTexmap": None,
            "metalnessTexmapOn": True, "baseBumpTexmap": None, "baseBumpTexmapOn": True}
    return {"name": name, "class": "_CoronaPhysicalMtl", "objects": ["A"], "props": {**base, **props}, "subs": []}


def cbmp(path, uv=1):
    return {"class": "CoronaBitmap", "file": path, "exists": True, "uv": uv, "props": {}}


def test_corona_physical_four_slots_and_corona_normal():
    cn = {"class": "CoronaNormal", "file": None, "exists": True, "uv": 1,
          "props": {"normalMap": cbmp("C:/t/n.png"), "flipgreen": True, "flipred": False, "swapRedGreen": False}}
    [r] = report_all([corona(baseTexmap=cbmp("C:/t/d.png"), baseRoughnessTexmap=bmp("C:/t/r.png"),
                             metalnessTexmap=bmp("C:/t/m.png"), metalnessMode=1, baseBumpTexmap=cn)], [])
    assert r["verdict"] == "ok", r
    assert r["slots"]["roughness"]["invert"] is False
    assert r["slots"]["normal"] == {"kind": "file", "file": "C:/t/n.png", "uv": 1, "invert": False,
                                    "colorspace": "sRGB", "max_flip_green": True}


def test_corona_glossiness_mode_and_metal_value():
    [r] = report_all([corona(roughnessMode=1, baseRoughness=0.8, metalnessMode=1)], [])
    assert r["slots"]["roughness"] == {"kind": "value", "value": 0.2}
    assert r["slots"]["metallic"] == {"kind": "value", "value": 1}


def test_map_amount_below_100_mixes_the_map_with_the_value():
    [r] = report_all([corona(baseTexmap=cbmp("C:/t/d.png"), baseMapAmount=60.0, baseColor=[0.2, 0.4, 0.6])], [])
    assert r["slots"]["base_color"]["mix"] == {"amount": 0.6, "value": [0.2, 0.4, 0.6]}
    man = build_manifest([r], [], {(r["name"], "base_color"): "d.png"}, "tex")
    assert man["materials"][r["name"]]["base_color"]["mix"] == {"amount": 0.6, "value": [0.2, 0.4, 0.6]}


def test_corona_color_map_is_a_value():
    col = {"class": "CoronaColor", "file": None, "exists": True, "uv": 1,
           "props": {"color": [1.0, 0.5, 0.0], "multiplier": 1.0}}
    grey = {"class": "CoronaColor", "file": None, "exists": True, "uv": 1,
            "props": {"color": [0.4, 0.4, 0.4], "multiplier": 0.5}}
    [r] = report_all([corona(baseTexmap=col, baseRoughnessTexmap=grey)], [])
    assert r["slots"]["base_color"] == {"kind": "value", "value": [1.0, 0.5, 0.0]}
    assert r["slots"]["roughness"] == {"kind": "value", "value": 0.2}


def test_bridge_reads_corona_bitmap_uv_and_scale(tmp_path):
    tex = tmp_path / "d.png"
    tex.write_bytes(b"png")
    class P3:
        cls, superclass = "Point3", "Value"
        def __init__(self, x, y, z): self.x, self.y, self.z = x, y, z
    cb = Obj("CoronaBitmap", "textureMap", filename=str(tex), uvwChannel=2, uvwScale=P3(4, 4, 1),
             uvwOffset=P3(0, 0, 0), wAngle=0.0)
    m = Obj("_CoronaPhysicalMtl", "material", name="C", **corona()["props"])
    m.props["baseTexmap"] = cb
    [r] = Bridge(FakeRt([node("A", m)])).handle("materials", {})["materials"]
    assert r["slots"]["base_color"]["uv"] == 2 and r["slots"]["base_color"]["kind"] == "bake"  # scaled: baked


def test_rename_duplicates_exports_unique_names_and_restores_them(tmp_path):
    a, b, shared = mat(name="Same"), mat(name="Same"), mat(name="Shared")
    multi = Obj("Multimaterial", "material", name="M", materialList=[mat(name="Same"), shared])
    rt = ExportRt([node("Box", a), node("Box", b), node("Wall", shared), node("Pot", multi)])
    args = export_args(tmp_path, rename_duplicates=True, split="object")
    r = Bridge(rt).handle("export_pbr", args)
    assert [Path(p).name for p, _ in rt.exported] == ["Box.fbx", "Box_2.fbx", "Wall.fbx", "Pot.fbx"]
    man = json.loads(Path(args["json_path"]).read_text(encoding="utf-8"))
    assert sorted(man["materials"]) == ["Same", "Same_2", "Same_3", "Shared"]
    assert r["renamed"] == {"materials": 2, "objects": 1}
    # the scene in the window is left as it was
    assert [n.name for n in rt.objects] == ["Box", "Box", "Wall", "Pot"]
    assert [a.name, b.name, multi.materialList[0].name, shared.name] == ["Same", "Same", "Same", "Shared"]


# ---------- textures from the shader: copy when exact, bake with renderMap otherwise ----------
def leaf(path, gamma=2.2, uv=1, exists=True, cls="Bitmaptexture", placement=None):
    s = {"class": cls, "file": path, "exists": exists, "uv": uv, "props": {}, "gamma": gamma, "children": []}
    if placement:
        s["placement"] = placement
    return s


def tree(cls, *children):
    return {"class": cls, "file": None, "exists": False, "uv": 1, "props": {}, "children": list(children)}


def test_colorspace_follows_max_gamma():
    [r] = report_all([phys("G", base_color_map=leaf("C:/t/d.png", 2.2), roughness_map=leaf("C:/t/r.png", 1.0),
                           metalness_map=leaf("C:/t/m.png", -1.0))], [])
    assert r["slots"]["base_color"]["colorspace"] == "sRGB"
    assert r["slots"]["roughness"]["colorspace"] == "Non-Color"
    assert r["slots"]["metallic"]["colorspace"] == "sRGB"  # -1: Max picks by file type, 8-bit -> sRGB


def test_unusual_gamma_tiling_and_2d_trees_are_baked():
    [r] = report_all([phys("B", base_color_map=leaf("C:/t/d.png", 5.0),
                           roughness_map=tree("Color_Correction", leaf("C:/t/r.png", uv=2)),
                           metalness_map=leaf("C:/t/m.png", placement={"U_Tiling": 4.0}))], [])
    assert r["slots"]["base_color"] == {"kind": "bake", "map_class": "Bitmaptexture", "uv": 1, "invert": False,
                                        "source": "base_color_map"}
    assert r["slots"]["roughness"]["kind"] == "bake" and r["slots"]["roughness"]["uv"] == 2
    assert r["slots"]["metallic"]["kind"] == "bake"
    assert r["verdict"] == "warn" and not any("U_Tiling" in p for p in r["problems"])  # warn: no normal


def test_geometry_maps_give_way_to_the_image_inside_missing_leaves_fail():
    [r] = report_all([phys("N", base_color_map=tree("CoronaMix", tree("falloff"), leaf("C:/t/a.png")),
                           roughness_map=tree("Color_Correction", leaf("C:/t/gone.png", exists=False)))], [])
    assert r["slots"]["base_color"] == {"kind": "file", "file": "C:/t/a.png", "uv": 1, "invert": False,
                                        "colorspace": "sRGB"}
    assert "base_color: CoronaMix with falloff skipped, the image a.png inside it is used" in r["problems"]
    assert r["slots"]["roughness"] == {"kind": "missing", "file": "C:/t/gone.png"} and r["verdict"] == "fail"


def test_image_inside_a_procedural_that_needs_baking_keeps_its_path():
    tiled = leaf("C:/t/r.png", placement={"U_Tiling": 4.0})
    [r] = report_all([phys("N", roughness_map=tree("Noise", leaf("C:/t/a.png", exists=True, cls="Bitmaptexture",
                                                                 gamma=1.0), tree("Mix", None, tiled)))], [])
    rec = r["slots"]["roughness"]
    assert rec["kind"] == "file" and rec["file"] == "C:/t/a.png" and rec["colorspace"] == "Non-Color"
    [r] = report_all([phys("N", roughness_map=tree("Noise", tree("Mix", None, tiled)))], [])
    rec = r["slots"]["roughness"]
    assert rec["kind"] == "bake" and rec["path"] == [1, 2] and rec["source"] == "roughness_map"
    assert rec["map_class"] == "Bitmaptexture"


def test_normal_inside_noise_keeps_flip_green():
    cn = {"class": "CoronaNormal", "file": None, "exists": True, "uv": 1, "children": [],
          "props": {"normalMap": tree("Mix", leaf("C:/t/n.png", gamma=1.0), tree("Noise")), "flipgreen": True,
                    "addGamma": False}}
    [r] = report_all([phys("N", bump_map=cn)], [])
    assert r["slots"]["normal"]["file"] == "C:/t/n.png" and r["slots"]["normal"]["max_flip_green"] is True


def test_height_map_in_bump_slot_becomes_bump():
    [r] = report_all([phys("H", bump_map=leaf("C:/t/h.png"))], [])
    assert r["slots"]["normal"] == {"kind": "file", "file": "C:/t/h.png", "uv": 1, "invert": False,
                                    "colorspace": "sRGB", "bump": True}
    [b] = report_all([phys("H2", bump_map=tree("Color_Correction", leaf("C:/t/h.png")))], [])
    assert b["slots"]["normal"]["kind"] == "bake" and b["slots"]["normal"]["bump"] is True


def test_corona_normal_add_gamma_reads_the_file_as_linear():
    cn = {"class": "CoronaNormal", "file": None, "exists": True, "uv": 1, "children": [],
          "props": {"normalMap": leaf("C:/t/n.png", 2.2), "flipgreen": False, "addGamma": True}}
    [r] = report_all([corona(baseBumpTexmap=cn)], [])
    assert r["slots"]["normal"]["colorspace"] == "Non-Color" and r["slots"]["normal"]["kind"] == "file"


def test_manifest_carries_colorspace_bump_and_baked_files():
    [r] = report_all([phys("M", base_color_map=leaf("C:/t/d.png", 5.0), bump_map=leaf("C:/t/h.png", 1.0))], [])
    man = build_manifest([r], [], {("M", "base_color"): "M_base_color.png", ("M", "normal"): "M_normal.png"}, "t")
    assert man["materials"]["M"]["base_color"] == {"file": "M_base_color.png", "uv": 1, "colorspace": "sRGB"}
    assert man["materials"]["M"]["normal"] == {"file": "M_normal.png", "uv": 1, "colorspace": "Non-Color",
                                               "bump": True}



def test_export_bakes_with_rendermap_at_bake_size(tmp_path):
    tex = tmp_path / "d.png"
    tex.write_bytes(b"png")
    tiled = bitmap(str(tex))
    tiled.props["coords"].props.update(U_Tiling=4.0)
    cc = Obj("Color_Correction", "textureMap", map=bitmap(str(tex)))
    rt = ExportRt([node("A", mat(name="Wall", base_color_map=tiled, roughness_map=cc))])
    baked = []
    def render_map(m, size=None, fileName=None, display=True):
        Path(fileName).write_bytes(b"baked")
        baked.append((m.cls, int(size.x), Path(fileName).name))
        return "bm"
    rt.renderMap, rt.save, rt.close = render_map, (lambda bm: True), (lambda bm: None)
    rt.Point2 = lambda x, y: types.SimpleNamespace(x=x, y=y)
    args = export_args(tmp_path, bake_size=8192)
    r = Bridge(rt).handle("export_pbr", args)
    assert sorted(b[:2] for b in baked) == [("Bitmaptexture", 8192), ("Color_Correction", 8192)]
    assert {"Wall_base_color.png", "Wall_roughness.png"} <= {f.name for f in Path(args["tex_dir"]).iterdir()}
    man = json.loads(Path(args["json_path"]).read_text(encoding="utf-8"))
    assert man["materials"]["Wall"]["roughness"] == {"file": "Wall_roughness.png", "uv": 2, "colorspace": "sRGB"}
    assert r["baked"] == 2


def test_unchanged_maps_come_from_the_bake_cache(tmp_path):
    tex = tmp_path / "d.png"
    tex.write_bytes(b"png")
    cc = Obj("Color_Correction", "textureMap", map=bitmap(str(tex)), saturation=0.0)
    rt = ExportRt([node("A", mat(name="Wall", roughness_map=cc))])
    baked = []
    def render_map(m, size=None, fileName=None, display=True):
        Path(fileName).write_bytes(b"baked%d" % len(baked))
        baked.append(Path(fileName).name)
        return "bm"
    rt.renderMap, rt.save, rt.close = render_map, (lambda bm: True), (lambda bm: None)
    rt.Point2 = lambda x, y: types.SimpleNamespace(x=x, y=y)
    first = Bridge(rt).handle("export_pbr", export_args(tmp_path))
    assert (first["baked"], first["bake_cached"]) == (1, 0)
    args = export_args(tmp_path, json_path=str(tmp_path / "work/v005_max.json"),
                       tex_dir=str(tmp_path / "work/v005_max_tex"))
    again = Bridge(rt).handle("export_pbr", args)
    assert (again["baked"], again["bake_cached"]) == (0, 1) and len(baked) == 1
    assert (Path(args["tex_dir"]) / "Wall_roughness.png").read_bytes() == b"baked0"
    # anything that changes the map tree, the bake size or a source file bakes again
    cc.props["saturation"] = 0.5
    assert Bridge(rt).handle("export_pbr", export_args(tmp_path))["baked"] == 1
    assert Bridge(rt).handle("export_pbr", export_args(tmp_path, bake_size=2048))["baked"] == 1
    import os
    os.utime(tex, (1, 1))
    assert Bridge(rt).handle("export_pbr", export_args(tmp_path))["baked"] == 1


def test_bake_size_is_checked(tmp_path):
    with pytest.raises(BridgeError, match="bake_size"):
        Bridge(ExportRt([node("A", mat())])).handle("export_pbr", export_args(tmp_path, bake_size=100000))


# ---------- lights and things that are not geometry ----------
def P3(x, y, z):
    return types.SimpleNamespace(x=x, y=y, z=z)


def corona_light(name, **props):
    base = {"on": True, "shape": 1, "width": 20.0, "height": 2300.0, "intensity": 5.0, "intensityUnits": 0,
            "colorMode": 0, "color": Color(255, 255, 255), "visibleDirectly": True, "visibleRefl": True,
            "visibleRefr": True, "twosidedEmission": False, "directionality": 0.0, "iesOn": False, "texmap": None}
    tm = types.SimpleNamespace(row1=P3(1, 0, 0), row2=P3(0, 1, 0), row3=P3(0, 0, 1), row4=P3(1000, 0, 2400))
    return Obj("CoronaLight", "light", name=name, transform=tm, _hidden=("transform",), **{**base, **props})


def test_export_skips_light_targets_and_particle_sources(tmp_path):
    rt = ExportRt([node("A"), Obj("Targetobject", "GeometryClass", name="Corona Light007.Target", material=None),
                   Obj("PF_Source", "GeometryClass", name="PF Source 001", material=None)])
    rt.units = types.SimpleNamespace(SystemType=Name("millimeters"), SystemScale=1.0)
    Bridge(rt).handle("export_pbr", export_args(tmp_path, split="scene"))
    assert rt.exported[0][1] == ["A"]


def test_export_writes_lights_to_manifest(tmp_path):
    rt = ExportRt([node("A"), corona_light("Strip"), corona_light("Tube", shape=3)])
    rt.units = types.SimpleNamespace(SystemType=Name("millimeters"), SystemScale=1.0)
    args = export_args(tmp_path, split="scene")
    r = Bridge(rt).handle("export_pbr", args)
    man = json.loads(Path(args["json_path"]).read_text(encoding="utf-8"))
    [light] = man["lights"]
    assert light["name"] == "Strip" and light["type"] == "AREA" and light["matrix"][2][3] == pytest.approx(2.4)
    assert r["lights"] == 1 and r["scene_skipped"] == [
        "light Tube: cylinder shape has no Blender light, not transferred"]
    assert rt.exported[0][1] == ["A"]


class SkyRt(ExportRt):
    """renderMap of an environment: zenith in the centre, horizon at the edge middles, ground in the corners."""
    def __init__(self, objects, env, use=True):
        super().__init__(objects)
        self.environmentMap, self.useEnvironmentMap = env, use
        self.Point2 = lambda x, y: types.SimpleNamespace(x=x, y=y)

    def bitmap(self, w, h, hdr=False):
        assert hdr
        return types.SimpleNamespace(n=w)

    def renderMap(self, m, into=None, display=True):
        n = into.n
        c = lambda v: types.SimpleNamespace(r=v, g=v, b=v)
        corners = {(0, 0), (0, n - 1), (n - 1, 0), (n - 1, n - 1)}
        into.rows = [[c(510) if (y, x) == (n // 2, n // 2) else c(25.5) if (y, x) in corners else c(255)
                      for x in range(n)] for y in range(n)]
        return into

    def getPixels(self, bm, p, count): return bm.rows[int(p.y)][int(p.x):int(p.x) + count]
    def close(self, bm): pass


def test_export_writes_corona_sky_as_gradient(tmp_path):
    rt = SkyRt([node("A")], Obj("CoronaSky", "textureMap", HorizonBlur=0.3, intensityMultiplier=1.5))
    args = export_args(tmp_path)
    r = Bridge(rt).handle("export_pbr", args)
    sky = json.loads(Path(args["json_path"]).read_text(encoding="utf-8"))["sky"]
    assert sky == {"type": "gradient", "zenith": [2.0, 2.0, 2.0], "horizon": [1.0, 1.0, 1.0],
                   "ground": [0.1, 0.1, 0.1], "blur": 0.3}
    assert r["scene_skipped"] == []


def test_sky_with_a_sun_or_other_environment_is_reported(tmp_path):
    sun = Obj("CoronaSun", "light", name="Sun", transform=corona_light("x").transform, _hidden=("transform",))
    rt = SkyRt([node("A"), sun], Obj("CoronaSky", "textureMap", HorizonBlur=0.3))
    rt.units = types.SimpleNamespace(SystemType=Name("millimeters"), SystemScale=1.0)
    r = Bridge(rt).handle("export_pbr", export_args(tmp_path))
    assert "environment CoronaSky: the sun's direction is averaged away, Sun not transferred" in r["scene_skipped"]
    rt = SkyRt([node("A")], Obj("Bitmaptexture", "textureMap", filename="C:/hdri.exr"))
    args = export_args(tmp_path)
    r = Bridge(rt).handle("export_pbr", args)
    assert r["scene_skipped"] == ["environment Bitmaptexture not transferred"]
    assert json.loads(Path(args["json_path"]).read_text(encoding="utf-8"))["sky"] is None
    rt = SkyRt([node("A")], None)
    assert Bridge(rt).handle("export_pbr", export_args(tmp_path))["scene_skipped"] == []


class VRaySkyRt(SkyRt):
    """renderMap of VRaySky is lat-long (measured): sky 2.0 above the horizon row, 1.0 on it, ground 0.1 below."""
    def __init__(self, objects, env):
        super().__init__(objects, env)
        self.units = types.SimpleNamespace(SystemType=Name("millimeters"), SystemScale=1.0)
        self.linked = []

    def VRaySky(self):
        return Obj("VRaySky", "textureMap", manual_sun_node=False, sun_node=None, blend_angle=0.1)

    def renderMap(self, m, into=None, display=True):
        self.linked.append((m.cls, m.manual_sun_node, getattr(m.sun_node, "name", None)))
        n = into.n
        c = lambda v: types.SimpleNamespace(r=v, g=v, b=v)  # noqa: E731
        into.rows = [[c(510 if y < n // 2 else 255 if y == n // 2 else 25.5) for _ in range(n)] for y in range(n)]
        return into


def vray_sun(name="Sun"):
    tm = types.SimpleNamespace(row1=P3(1, 0, 0), row2=P3(0, 1, 0), row3=P3(0, 0, 1), row4=P3(0, 0, 1000))
    return Obj("VRaySun", "light", name=name, transform=tm, _hidden=("transform",), enabled=True,
               intensity_multiplier=1.0, size_multiplier=1.0, filter_Color=Color(255, 255, 255), color_mode=0,
               invisible=False, affect_diffuse=True, affect_specular=True)


def test_export_writes_vray_sky_linked_to_the_scene_sun_and_the_sun(tmp_path):
    from plugins.max.bridge.dccmcp_max.lights import sky_irradiance
    sun = vray_sun()
    env = Obj("VRaySky", "textureMap", manual_sun_node=False, sun_node=None, blend_angle=0.1)
    rt = VRaySkyRt([node("A"), sun], env)
    args = export_args(tmp_path)
    r = Bridge(rt).handle("export_pbr", args)
    man = json.loads(Path(args["json_path"]).read_text(encoding="utf-8"))
    assert man["sky"] == {"type": "gradient", "zenith": [2.0, 2.0, 2.0], "horizon": [2.0, 2.0, 2.0],
                          "ground": [0.1, 0.1, 0.1], "blur": pytest.approx(4 * math.sin(0.1))}
    # V-Ray links an unlinked VRaySky to the scene's sun only at render time: the probe links it, then restores
    assert ("VRaySky", True, "Sun") in rt.linked and (env.manual_sun_node, env.sun_node) == (False, None)
    [light] = man["lights"]
    grid = [[[510 if y < 16 else 255 if y == 16 else 25.5] * 3] * 33 for y in range(33)]
    assert light["type"] == "SUN" and light["power"] == pytest.approx(7 * sky_irradiance(grid))
    assert r["scene_skipped"] == ["light Sun: VRaySun strength estimated as 7x the sky's irradiance, not measured"]


def camera(name, cls="Targetcamera", **props):
    base = {"fov": 60.0, "clipManually": False, "nearclip": 1.0, "farclip": 1000.0, "orthoProjection": False}
    return Obj(cls, "camera", name=name, transform=corona_light("x").transform, _hidden=("transform",),
               **{**base, **props})


def test_export_writes_cameras_render_size_and_active_camera(tmp_path):
    rt = ExportRt([node("A"), camera("Cam_Wide"), camera("Cam_Close", fov=30.0)])
    rt.units = types.SimpleNamespace(SystemType=Name("millimeters"), SystemScale=1.0)
    rt.renderWidth, rt.renderHeight, rt.renderPixelAspect = 2000, 1500, 1.0
    rt.viewport = types.SimpleNamespace(getCamera=lambda: rt.objects[2])
    args = export_args(tmp_path)
    r = Bridge(rt).handle("export_pbr", args)
    man = json.loads(Path(args["json_path"]).read_text(encoding="utf-8"))
    assert [c["name"] for c in man["cameras"]] == ["Cam_Wide", "Cam_Close"] and man["cameras"][1]["fov"] == 30.0
    assert man["render"] == {"width": 2000, "height": 1500, "pixel_aspect": 1.0, "camera": "Cam_Close"}
    assert r["cameras"] == 1 + 1 and rt.exported[0][1] == ["A"]


def test_no_viewport_camera_means_the_first_camera_is_active(tmp_path):
    rt = ExportRt([node("A"), camera("C1"), camera("C2")])
    rt.units = types.SimpleNamespace(SystemType=Name("meters"), SystemScale=1.0)
    rt.renderWidth, rt.renderHeight, rt.renderPixelAspect = 800, 600, 1.0
    rt.viewport = types.SimpleNamespace(getCamera=lambda: None)
    args = export_args(tmp_path)
    Bridge(rt).handle("export_pbr", args)
    assert json.loads(Path(args["json_path"]).read_text(encoding="utf-8"))["render"]["camera"] == "C1"


# ---------- CoronaLayeredMtl: the base material only ----------
def layered(name, base, layers=1):
    return Obj("CoronaLayeredMtl", "material", name=name, baseMtl=base,
               Layers=[mat(name=f"layer{i}") for i in range(layers)] + [None] * (10 - layers),
               layersOn=[True] * 10, mixmaps=[None] * 10)


def test_layered_material_takes_slots_of_its_base_under_its_own_name(tmp_path):
    brick = four_maps(tmp_path, name="BaseBrick")
    rt = ExportRt([node("Wall", layered("CRN.stone", brick, layers=2))])
    [r] = Bridge(rt).handle("materials", {})["materials"]
    assert r["name"] == "CRN.stone" and r["class"] == "CoronaLayeredMtl" and r["verdict"] == "warn"
    assert r["slots"]["base_color"]["kind"] == "file"
    assert r["problems"] == ["2 layer(s) of CoronaLayeredMtl not transferred, only its base material"]
    args = export_args(tmp_path)
    Bridge(rt).handle("export_pbr", args)
    man = json.loads(Path(args["json_path"]).read_text(encoding="utf-8"))
    assert list(man["materials"]) == ["CRN.stone"]
    assert man["materials"]["CRN.stone"]["base_color"]["file"] == "CRN_stone_base_color.png"


def test_layered_base_is_baked_from_the_base_material(tmp_path):
    tex = tmp_path / "d.png"
    tex.write_bytes(b"png")
    cc = Obj("Color_Correction", "textureMap", map=bitmap(str(tex)))
    rt = ExportRt([node("Wall", layered("L", mat(name="B", roughness_map=cc), layers=0))])
    baked = []
    rt.renderMap = lambda m, size=None, fileName=None, display=True: (Path(fileName).write_bytes(b"x"),
                                                                       baked.append(m.cls))[1] or "bm"
    rt.save, rt.close = (lambda bm: True), (lambda bm: None)
    rt.Point2 = lambda x, y: types.SimpleNamespace(x=x, y=y)
    r = Bridge(rt).handle("export_pbr", export_args(tmp_path))
    assert baked == ["Color_Correction"] and r["baked"] == 1


def test_layered_without_base_fails():
    [r] = Bridge(ExportRt([node("Wall", layered("L", None))])).handle("materials", {})["materials"]
    assert r["verdict"] == "fail" and r["problems"] == ["CoronaLayeredMtl has no base material"]


def test_tiled_image_inside_noise_is_baked_alone(tmp_path):
    tex = tmp_path / "r.png"
    tex.write_bytes(b"png")
    tiled = bitmap(str(tex))
    tiled.props["coords"].props.update(U_Tiling=4.0)
    rt = ExportRt([node("A", mat(name="N", roughness_map=Obj("Noise", "textureMap", map1=tiled)))])
    baked = []
    rt.renderMap = lambda m, size=None, fileName=None, display=True: (Path(fileName).write_bytes(b"x"),
                                                                       baked.append(m))[1] or "bm"
    rt.save, rt.close = (lambda bm: True), (lambda bm: None)
    rt.Point2 = lambda x, y: types.SimpleNamespace(x=x, y=y)
    r = Bridge(rt).handle("export_pbr", export_args(tmp_path))
    assert baked == [tiled] and r["baked"] == 1 and r["skipped"] == []


# ---------- CoronaLightMtl: emission ----------
def light_mtl(name="Lamp", **props):
    base = {"intensity": 15.0, "texmapOn": True, "texmap": None, "color": [1.0, 0.5, 0.25], "emitLight": True,
            "twosidedEmission": False, "directionality": 0.0, "opacityTexmap": None}
    return {"name": name, "class": "CoronaLightMtl", "objects": ["Bulb"], "props": {**base, **props}, "subs": []}


def test_light_material_is_black_emitter_with_color_and_strength():
    [r] = report_all([light_mtl()], [])
    assert r["slots"]["base_color"] == {"kind": "value", "value": [0.0, 0.0, 0.0]}
    assert r["slots"]["emission"] == {"kind": "value", "value": [1.0, 0.5, 0.25]}
    assert r["emission_strength"] == 15.0 and r["verdict"] == "warn"  # warn: no normal map
    man = build_manifest([r], [], {}, "tex")
    assert man["materials"]["Lamp"]["emission_strength"] == {"value": 15.0}
    assert man["materials"]["Lamp"]["emission"]["value"] == [1.0, 0.5, 0.25]


def test_light_material_texmap_replaces_color_and_unsupported_is_warned():
    [r] = report_all([light_mtl(texmap=bmp("C:/t/screen.png"), emitLight=False, opacityTexmap=bmp("C:/t/o.png"))],
                     [])
    assert r["slots"]["emission"]["kind"] == "file" and r["slots"]["emission"]["file"] == "C:/t/screen.png"
    assert "emitLight off not transferred: in Blender the surface still lights the scene" in r["problems"]
    assert "opacityTexmap not transferred" in r["problems"]


def test_ocio_color_management_is_reported(tmp_path):
    rt = ExportRt([node("A")])
    rt.ColorPipelineMgr = types.SimpleNamespace(Mode=Name("ocio_default"))
    r = Bridge(rt).handle("export_pbr", export_args(tmp_path))
    assert r["scene_skipped"] == ["color management ocio_default: colours are read as linear sRGB/Rec.709 "
                                  "(true in Gamma mode only), check them in Blender"]
    rt.ColorPipelineMgr = types.SimpleNamespace(Mode=Name("gamma"))
    assert Bridge(rt).handle("export_pbr", export_args(tmp_path))["scene_skipped"] == []


# ---------- leftovers from the li-kit run ----------
def test_rename_duplicates_reaches_materials_inside_layered_materials(tmp_path):
    # the FBX writes a layered material's base and layers as materials of their own: their names must be unique too
    used = mat(name="CRN.Material #41")
    wrapper = layered("CRN.barx_01", mat(name="CRN.Material #41"), layers=0)
    rt = ExportRt([node("Line", used), node("Bar", wrapper)])
    names = []
    real_export = rt.exportFile
    def export(path, flag, selectedOnly=False, using=None):
        names.extend([str(used.name), str(wrapper.baseMtl.name)])
        return real_export(path, flag, selectedOnly=selectedOnly, using=using)
    rt.exportFile = export
    Bridge(rt).handle("export_pbr", export_args(tmp_path, rename_duplicates=True))
    assert names == ["CRN.Material #41", "CRN.Material #41_2"]
    assert wrapper.baseMtl.name == "CRN.Material #41"  # restored after the export


def test_objects_without_faces_are_not_exported(tmp_path):
    rt = ExportRt([node("A", mat(name="M1")), node("Empty", mat(name="M2"), faces=0)])
    args = export_args(tmp_path)
    r = Bridge(rt).handle("export_pbr", args)
    assert rt.exported[0][1] == ["A"] and "objects without faces not exported: Empty" in r["scene_skipped"]
    assert list(json.loads(Path(args["json_path"]).read_text(encoding="utf-8"))["materials"]) == ["M1"]


def test_manifest_lists_multi_sub_names_for_the_fbx_slot_placeholders(tmp_path):
    multi = Obj("Multimaterial", "material", name="Material #2", materialList=[mat(name="A"), None])
    rt = ExportRt([node("Wall", multi)])
    args = export_args(tmp_path)
    Bridge(rt).handle("export_pbr", args)
    assert json.loads(Path(args["json_path"]).read_text(encoding="utf-8"))["multis"] == ["Material #2"]


def test_ray_switch_takes_the_material_seen_by_the_camera():
    direct, gi = mat(name="Wall paint"), mat(name="tuong")
    rs = Obj("CoronaRaySwitchMtl", "material", name="RS", giMtl=gi, reflectMtl=direct, refractMtl=direct,
             directMtl=direct, giMtlOn=True, reflectMtlOn=True, refractMtlOn=True, directMtlOn=True)
    [r] = Bridge(ExportRt([node("Wall", rs)])).handle("materials", {})["materials"]
    assert r["name"] == "RS" and r["class"] == "CoronaRaySwitchMtl" and r["slots"]["base_color"]["kind"] == "value"
    assert r["problems"] == ["normal: none", "giMtl tuong of CoronaRaySwitchMtl not transferred, only directMtl"]



# ---------- V-Ray (property names read in 3ds Max 2026 + V-Ray 7.50.02) ----------
def vray(name="V", **props):
    base = {"Diffuse": [0.5, 0.5, 0.5], "texmap_diffuse": None, "texmap_diffuse_on": True,
            "texmap_diffuse_multiplier": 100.0, "reflection_glossiness": 0.8, "texmap_reflectionGlossiness": None,
            "texmap_reflectionGlossiness_on": True, "texmap_reflectionGlossiness_multiplier": 100.0,
            "brdf_useRoughness": False, "reflection_metalness": 0.0, "texmap_metalness": None,
            "texmap_metalness_on": True, "texmap_metalness_multiplier": 100.0, "texmap_bump": None,
            "texmap_bump_on": True, "texmap_bump_multiplier": 30.0}
    return {"name": name, "class": "VRayMtl", "objects": ["Box"], "props": {**base, **props}, "subs": []}


def test_vray_glossiness_map_at_35_percent_mixes_with_the_inverted_value():
    [r] = report_all([vray(texmap_reflectionGlossiness=bmp("C:/t/g.png"), texmap_reflectionGlossiness_multiplier=35.0)],
                     [])
    rec = r["slots"]["roughness"]
    assert rec["invert"] is True and rec["mix"] == {"amount": 0.35, "value": pytest.approx(0.2)}
    assert r["slots"]["base_color"] == {"kind": "value", "value": [0.5, 0.5, 0.5]}


def test_vray_bump_multiplier_is_the_strength():
    nm = {"class": "VRayNormalMap", "file": None, "exists": True, "uv": 1, "children": [],
          "props": {"normal_map": bmp("C:/t/n.png"), "flip_green": False, "flip_red": False,
                    "swap_red_and_green": False, "normal_map_multiplier": 0.5, "bump_map": None,
                    "map_rotation": 0.0, "apply_gamma": False}}
    [r] = report_all([vray(texmap_bump=nm, texmap_bump_multiplier=80.0)], [])
    assert r["slots"]["normal"]["strength"] == pytest.approx(0.4) and "bump" not in r["slots"]["normal"]
    [r] = report_all([vray(texmap_bump=bmp("C:/t/h.png"), texmap_bump_multiplier=-10.0)], [])
    assert r["slots"]["normal"]["bump"] is True and r["slots"]["normal"]["strength"] == pytest.approx(-0.1)


def test_vray_light_material_is_emission():
    lm = {"name": "Screen", "class": "VRayLightMtl", "objects": ["TV"], "subs": [],
          "props": {"color": [1.0, 1.0, 1.0], "multiplier": 2.5, "texmap": bmp("C:/t/tv.png"), "texmap_on": True,
                    "twoSided": False, "compensate_exposure": False, "opacity_texmap": None}}
    [r] = report_all([lm], [])
    assert r["slots"]["emission"]["file"] == "C:/t/tv.png" and r["emission_strength"] == 2.5


def test_vray_blend_material_takes_its_base_and_reports_coats():
    coat = mat(name="Coat")
    blend = Obj("VRayBlendMtl", "material", name="Blend", baseMtl=mat(name="Base"),
                coatMtl=[coat, None, None], coatMtl_enable=[True, True, True])
    [r] = Bridge(ExportRt([node("Wall", blend)])).handle("materials", {})["materials"]
    assert r["name"] == "Blend" and r["class"] == "VRayBlendMtl"
    assert "1 coat material(s) of VRayBlendMtl not transferred, only its base material" in r["problems"]


def test_colorspace_comes_from_what_max_measures():
    # decode = Max's value for a grey-128 test image / 128: 1 means Max uses the bytes as they are
    raw = dict(bmp("C:/t/d.png"), decode=1.0, gamma=2.2)
    srgb = dict(bmp("C:/t/d.png"), decode=0.43, gamma=1.0)
    odd = dict(bmp("C:/t/d.png"), decode=0.7)
    [r] = report_all([phys("A", base_color_map=raw, roughness_map=srgb, metalness_map=odd)], [])
    assert r["slots"]["base_color"]["colorspace"] == "Non-Color"
    assert r["slots"]["roughness"]["colorspace"] == "sRGB"
    assert r["slots"]["metallic"]["kind"] == "bake"


def test_baked_maps_carry_the_measured_colorspace():
    [r] = report_all([phys("A", base_color_map=tree("Color_Correction", bmp("C:/t/d.png")))], [])
    man = build_manifest([r], [], {("A", "base_color"): "A_base_color.png"}, "tex", bake_colorspace="Non-Color")
    assert man["materials"]["A"]["base_color"]["colorspace"] == "Non-Color"


# ---------- measuring how Max reads and writes colours ----------
from plugins.max.bridge.dccmcp_max.commands import png_first_red  # noqa: E402


def grey_png(path, value, rgba=False):
    import struct
    import zlib
    def chunk(t, data):
        return struct.pack(">I", len(data)) + t + data + struct.pack(">I", zlib.crc32(t + data) & 0xffffffff)
    px = bytes([value, value, value] + ([255] if rgba else [])) * 2
    raw = b"".join(b"\x01" + px[:len(px) // 2] + bytes(len(px) // 2) for _ in range(2))  # filter Sub on each row
    hdr = struct.pack(">IIBBBBB", 2, 2, 8, 6 if rgba else 2, 0, 0, 0)
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", hdr) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def test_png_first_red_reads_the_first_pixel(tmp_path):
    grey_png(tmp_path / "a.png", 186)
    grey_png(tmp_path / "b.png", 128, rgba=True)
    assert png_first_red(tmp_path / "a.png") == 186 and png_first_red(tmp_path / "b.png") == 128
    (tmp_path / "c.png").write_bytes(b"not a png")
    assert png_first_red(tmp_path / "c.png") is None


class MeasureRt(ExportRt):
    """renderMap of the grey-128 test image returns `seen`; a baked grey-128 swatch is written as `written`."""
    def __init__(self, objects, seen, written):
        super().__init__(objects)
        self.seen, self.written = seen, written
        self.Point2 = lambda x, y: types.SimpleNamespace(x=x, y=y)
        self.color = lambda r, g, b: Color(r, g, b)
    def Bitmaptexture(self, filename=None): return Obj("Bitmaptexture", "textureMap", filename=filename)
    def Checker(self): return Obj("Checker", "textureMap")
    def bitmap(self, w, h, hdr=False): return types.SimpleNamespace(v=None)
    def renderMap(self, m, size=None, fileName=None, into=None, display=True):
        if fileName:
            grey_png(Path(fileName), self.written)
            return "bm"
        into.v = self.seen
        return into
    def getPixels(self, bm, p, n): return [Color(bm.v, bm.v, bm.v)]
    def save(self, bm): return True
    def close(self, bm): pass


def test_unmanaged_max_reads_images_raw_and_writes_bakes_raw(tmp_path):
    tex = tmp_path / "d.png"
    tex.write_bytes(b"png")
    cc = Obj("Color_Correction", "textureMap", map=bitmap(str(tex)))
    rt = MeasureRt([node("A", mat(name="W", base_color_map=bitmap(str(tex)), roughness_map=cc))], seen=128.0,
                   written=128)
    args = export_args(tmp_path)
    Bridge(rt).handle("export_pbr", args)
    w = json.loads(Path(args["json_path"]).read_text(encoding="utf-8"))["materials"]["W"]
    assert w["base_color"]["colorspace"] == "Non-Color" and w["roughness"]["colorspace"] == "Non-Color"


def test_gamma_max_reads_images_as_srgb_and_writes_bakes_srgb(tmp_path):
    tex = tmp_path / "d.png"
    tex.write_bytes(b"png")
    cc = Obj("Color_Correction", "textureMap", map=bitmap(str(tex)))
    rt = MeasureRt([node("A", mat(name="W", base_color_map=bitmap(str(tex)), roughness_map=cc))], seen=55.4,
                   written=186)
    args = export_args(tmp_path)
    Bridge(rt).handle("export_pbr", args)
    w = json.loads(Path(args["json_path"]).read_text(encoding="utf-8"))["materials"]["W"]
    assert w["base_color"]["colorspace"] == "sRGB" and w["roughness"]["colorspace"] == "sRGB"


# ---------- user's rules: cameras with modifiers stay out; a normal map wins over a height bump ----------
def test_camera_modifiers_are_dropped_the_camera_is_kept(tmp_path):
    corrected = camera("Cam_Corrected")
    corrected.modifiers = [types.SimpleNamespace(name="Camera Correction")]
    rt = ExportRt([node("A"), camera("Cam_Plain"), corrected])
    rt.units = types.SimpleNamespace(SystemType=Name("millimeters"), SystemScale=1.0)
    rt.renderWidth, rt.renderHeight, rt.renderPixelAspect = 800, 600, 1.0
    rt.viewport = types.SimpleNamespace(getCamera=lambda: corrected)
    args = export_args(tmp_path)
    r = Bridge(rt).handle("export_pbr", args)
    man = json.loads(Path(args["json_path"]).read_text(encoding="utf-8"))
    assert [c["name"] for c in man["cameras"]] == ["Cam_Plain", "Cam_Corrected"]
    assert man["render"]["camera"] == "Cam_Corrected" and r["scene_skipped"] == []


def test_normal_map_inside_a_mix_wins_over_the_height_map():
    nb = {"class": "Normal_Bump", "file": None, "exists": True, "uv": 1, "children": [bmp("C:/t/n.png")],
          "props": {"normal_map": bmp("C:/t/n.png"), "flipgreen": False, "bump_map": bmp("C:/t/h.png")}}
    mix = tree("Mix", bmp("C:/t/h2.png"), nb)
    [r] = report_all([phys("A", bump_map=mix)], [])
    rec = r["slots"]["normal"]
    assert rec["file"] == "C:/t/n.png" and "bump" not in rec and rec["max_flip_green"] is False
    assert not [p for p in r["problems"] if p.startswith("normal:") and p != "normal: none"]


def test_height_map_alone_stays_a_bump():
    [r] = report_all([phys("A", bump_map=bmp("C:/t/h.png"))], [])
    assert r["slots"]["normal"]["bump"] is True


def test_normal_wrapper_without_an_image_does_not_count():
    empty = {"class": "VRayNormalMap", "file": None, "exists": True, "uv": 1, "children": [],
             "props": {"normal_map": dict(bmp(""), exists=False, file=""), "flip_green": False}}
    mix = tree("Mix", bmp("C:/t/h.png"), empty)
    [r] = report_all([phys("A", bump_map=mix)], [])
    assert r["slots"]["normal"]["kind"] != "missing"
