"""Commands the DCC-MCP backend sends into 3ds Max. Runs inside Max on the Qt main thread.

No Qt or pymxs imports here: `rt` (pymxs.runtime) is passed in, so tests can use a stand-in.
"""
from __future__ import annotations

import contextlib
import hashlib
import hmac
import io
import json
import math
import os
import shutil
import struct
import sys
import tempfile
import zlib
import traceback
from pathlib import Path

from . import lights, slots


class BridgeError(Exception):
    """Expected failure with a message for the model (unsaved scene, unknown object...)."""


def state_file() -> Path:
    """Where the bridge publishes {port, token, pid, max}; plugins/max/backend.py has the same rule."""
    if sys.platform == "win32":
        return Path(os.environ["LOCALAPPDATA"]) / "Autodesk" / "3dsMax" / "dccmcp_bridge.json"
    return Path.home() / ".dccmcp" / "max_bridge.json"


def respond(bridge: "Bridge", token: str, line: bytes) -> dict:
    """One request line -> one response dict. Never raises."""
    try:
        req = json.loads(line)
        rid = req.get("id")
    except (ValueError, AttributeError):
        return {"id": None, "ok": False, "error": "request is not a JSON object"}
    # trust boundary: max.python runs any code, so only the backend that read our token gets in
    if not hmac.compare_digest(str(req.get("token", "")), token):
        return {"id": rid, "ok": False, "error": "bad token"}
    try:
        return {"id": rid, "ok": True, "result": bridge.handle(req.get("cmd", ""), req.get("args") or {})}
    except BridgeError as e:
        return {"id": rid, "ok": False, "error": str(e)}
    except Exception as e:  # a Max or script error must not kill the bridge
        return {"id": rid, "ok": False, "error": f"{type(e).__name__}: {e}",
                "trace": traceback.format_exc(limit=5)}


def _plain(value):
    try:
        json.dumps(value)
        return value
    except (TypeError, ValueError):
        return repr(value)


# coords properties of a bitmap and their "nothing changed" values; anything else is reported, not transferred
PLACEMENT = {"U_Tiling": 1.0, "V_Tiling": 1.0, "U_Offset": 0.0, "V_Offset": 0.0, "U_Angle": 0.0, "V_Angle": 0.0,
             "W_Angle": 0.0, "U_Mirror": False, "V_Mirror": False}


# maps that keep placement in their own properties (not in coords): property -> "nothing changed" value
# GeometryClass objects with no mesh of their own: light/camera targets, particle emitters (the user does not want
# particles in Blender); shortcut: a fixed list, add a class here when a scene brings another emitter
NOT_GEOMETRY = {"Targetobject", "PF_Source", "Spray", "Snow", "Blizzard", "PArray", "PCloud", "SuperSpray", "tyFlow"}

PLACEMENT_OWN = {"CoronaBitmap": {"uvwScale": [1.0, 1.0, 1.0], "uvwOffset": [0.0, 0.0, 0.0], "uAngle": 0.0, "wAngle": 0.0}}


def png_first_red(path) -> int | None:
    """Red byte of the first pixel of an 8-bit PNG (any filter: the first pixel of a row is stored as is)."""
    try:
        data = Path(path).read_bytes()
        if data[:8] != b"\x89PNG\r\n\x1a\n" or data[24] != 8:
            return None
        idat, pos = b"", 8
        while pos < len(data):
            n = struct.unpack(">I", data[pos:pos + 4])[0]
            if data[pos + 4:pos + 8] == b"IDAT":
                idat += data[pos + 8:pos + 8 + n]
            pos += 12 + n
        return zlib.decompress(idat)[1]  # [0] is the row's filter byte
    except Exception:
        return None


def grey_png(path: Path, value: int = 128) -> None:
    """A 4x4 grey PNG: the test image for measuring how Max reads files."""
    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
    raw = b"".join(b"\x00" + bytes([value]) * 12 for _ in range(4))
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 4, 4, 8, 2, 0, 0, 0))
                     + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


class Bridge:
    COMMANDS = ("ping", "open", "info", "materials", "export_pbr", "save", "python")

    def __init__(self, rt) -> None:
        self.rt = rt
        self._decodes = {}  # (map class, its read settings) -> measured decode, for this session

    def _probe(self) -> Path:
        path = Path(tempfile.gettempdir()) / "dccmcp_grey128.png"
        if not path.exists():
            grey_png(path)
        return path

    def _decode(self, cls: str, snap: dict) -> float | None:
        """Max's own value for a grey-128 test image read with this map's settings, / 128: 1.0 = the bytes as
        they are, ~0.43 = sRGB decoded. Measured on a new map of the same class, the scene's maps are not touched."""
        props = snap["props"]
        key = (cls, snap.get("gamma"), props.get("color_space"))
        if key not in self._decodes:
            self._decodes[key] = None
            try:
                probe, rt = str(self._probe()), self.rt
                if cls == "Bitmaptexture":
                    m = rt.Bitmaptexture(filename=probe)
                    g = snap.get("gamma")
                    if g is not None and g > 0 and abs(g - 2.2) > 0.05:  # a per-file gamma override
                        m.bitmap = rt.openBitMap(probe, gamma=g)
                elif cls == "VRayBitmap":
                    m = rt.VRayBitmap(HDRIMapName=probe, color_space=props["color_space"], gamma=props["gamma"])
                elif cls == "CoronaBitmap":
                    m = rt.CoronaBitmap(filename=probe, gamma=props["gamma"])
                else:
                    return None
                bm = rt.renderMap(m, into=rt.bitmap(4, 4, hdr=True), display=False)
                try:
                    self._decodes[key] = round(float(rt.getPixels(bm, rt.Point2(1, 1), 1)[0].r) / 128.0, 3)
                finally:
                    rt.close(bm)
            except Exception:
                pass  # no measurement: slots falls back to the gamma rule
        return self._decodes[key]

    def _bake_colorspace(self) -> str:
        """How renderMap writes a baked 8-bit file in this scene: a grey-128 swatch is written as 128 (the value as
        it is: Non-Color) or as 186 (gamma 2.2 encoded: sRGB)."""
        try:
            c = self.rt.Checker()
            c.color1 = c.color2 = self.rt.color(128, 128, 128)
            path = Path(tempfile.gettempdir()) / "dccmcp_bake_probe.png"
            bm = self.rt.renderMap(c, size=self.rt.Point2(4, 4), fileName=str(path), display=False)
            try:
                self.rt.save(bm)
            finally:
                self.rt.close(bm)
            red = png_first_red(path)
        except Exception:
            red = None
        return "Non-Color" if red is not None and abs(red - 128) <= 3 else "sRGB"

    def handle(self, cmd: str, args: dict):
        if cmd not in self.COMMANDS:
            raise BridgeError(f"unknown command {cmd!r}")
        return getattr(self, "cmd_" + cmd)(**args)

    # --- reading the scene ---
    def _cls(self, o) -> str:
        return str(self.rt.classOf(o))

    def _super(self, o) -> str:
        return str(self.rt.superClassOf(o))

    def _meshes(self) -> list:
        return [n for n in self.rt.objects if self._super(n) == "GeometryClass" and self._cls(n) not in NOT_GEOMETRY]

    def _geometry(self, names: list[str] | None = None) -> list:
        # an object without faces has nothing to transfer (the FBX drops its material, which then looks missing)
        nodes = [n for n in self._meshes() if self.rt.getPolygonCount(n)[0] > 0]
        if names is not None:
            unknown = set(names) - {n.name for n in nodes}
            if unknown:
                raise BridgeError(f"no geometry objects named {sorted(unknown)}")
            nodes = [n for n in nodes if n.name in names]
        return nodes

    def _value(self, v, depth: int):
        if v is None or isinstance(v, (bool, int, float, str)):
            return v
        cls = self._cls(v)
        if cls == "Color":
            return [round(v.r / 255, 6), round(v.g / 255, 6), round(v.b / 255, 6)]
        if cls == "Point3":
            return [round(float(v.x), 6), round(float(v.y), 6), round(float(v.z), 6)]
        if self._super(v) == "textureMap":
            return self._map(v, depth) if depth > 0 else {"class": self._cls(v), "file": None, "exists": False,
                                                           "uv": 1, "props": {}}
        return repr(v)

    def _props(self, o, depth: int) -> dict:
        out = {}
        for n in self.rt.getPropNames(o):
            try:
                out[str(n)] = self._value(self.rt.getProperty(o, n), depth)
            except Exception:  # e.g. Bitmaptexture.bitmap of a lost file: Max tries to load it and raises
                out[str(n)] = None
        return out

    def _map(self, m, depth: int) -> dict:
        cls = self._cls(m)
        snap = {"class": cls, "file": None, "exists": False, "uv": 1, "props": self._props(m, depth - 1)}
        if cls in slots.FILE_PROPS:
            path = self.rt.getProperty(m, slots.FILE_PROPS[cls]) or ""
            # Max's own search (map paths, scene folder) first; an absolute path it did not report still counts
            full = (self.rt.mapPaths.getFullFilePath(path) or path) if path else ""
            snap.update(file=full or path, exists=bool(full) and os.path.isfile(full))
        if cls == "Bitmaptexture":
            try:  # how Max reads the file: 2.2 sRGB, 1.0 linear (an override in Bitmap Parameters)
                snap["gamma"] = float(m.bitmap.gamma)
            except Exception:
                snap["gamma"] = None
        elif cls == "CoronaBitmap":
            snap["gamma"] = snap["props"].get("gamma")  # -1: automatic
        if cls in slots.FILE_PROPS and snap["exists"]:
            snap["decode"] = self._decode(cls, snap)
        if depth > -3:  # whole map tree, for deciding what renderMap can bake
            snap["children"] = [self._map(c, depth - 1) if c is not None else None for c in
                                (self.rt.getSubTexmap(m, i) for i in range(1, int(self.rt.getNumSubTexmaps(m)) + 1))]
        if cls in slots.UV_PROPS and isinstance(snap["props"].get(slots.UV_PROPS[cls]), int):
            snap["uv"] = snap["props"][slots.UV_PROPS[cls]]
        own = {p: snap["props"][p] for p, d in PLACEMENT_OWN.get(cls, {}).items()
               if p in snap["props"] and snap["props"][p] != d}
        if own:
            snap["placement"] = own
        coords = getattr(m, "coords", None) if cls not in PLACEMENT_OWN else None
        if coords is not None:
            if getattr(coords, "mapChannel", None):
                snap["uv"] = int(coords.mapChannel)
            placement = {p: getattr(coords, p, d) for p, d in PLACEMENT.items()}
            placement = {p: v for p, v in placement.items() if isinstance(v, (int, float)) and abs(v - PLACEMENT[p]) > 1e-6}
            if placement:
                snap["placement"] = placement
        return snap

    def _material(self, mat, objects: list[str]) -> dict:
        snap = {"name": str(mat.name), "class": self._cls(mat), "objects": objects, "props": {}, "subs": [],
                "id": int(self.rt.getHandleByAnim(mat))}  # same instance in two Multi/Subs -> one report row
        if snap["class"] == slots.MULTI:
            snap["subs"] = [None if s is None else self._material(s, objects)
                            for s in self.rt.getProperty(mat, "materialList")]
            return snap
        if snap["class"] in slots.LAYERED:
            keep = slots.LAYERED[snap["class"]]
            base = self.rt.getProperty(mat, self.rt.Name(keep))
            snap["base"] = None if base is None else self._material(base, objects)
            snap["notes"] = self._wrapper_notes(mat, snap["class"], keep, base)
            return snap
        snap["props"] = self._props(mat, 2)
        for rule in slots.TABLE.get(snap["class"], {}).values():
            for p in slots.table_props(rule):
                if p not in snap["props"]:  # e.g. Standardmaterial.diffuseMap: readable, not listed
                    try:
                        snap["props"][p] = self._value(self.rt.getProperty(mat, self.rt.Name(p)), 2)
                    except Exception:
                        pass  # truly absent: the report says the table is out of date
        return snap

    def _wrapper_notes(self, mat, cls: str, keep: str, base) -> list[str]:
        """What a wrapper material has besides the material that transfers."""
        get = lambda p: self.rt.getProperty(mat, self.rt.Name(p))  # noqa: E731
        if cls == "CoronaLayeredMtl":
            on = list(get("layersOn"))
            n = sum(1 for i, layer in enumerate(get("Layers")) if layer is not None and on[i])
            return [f"{n} layer(s) of {cls} not transferred, only its base material"] if n else []
        if cls == "VRayBlendMtl":
            on = list(get("coatMtl_enable"))
            n = sum(1 for i, coat in enumerate(get("coatMtl")) if coat is not None and on[i])
            return [f"{n} coat material(s) of {cls} not transferred, only its base material"] if n else []
        same = lambda m: base is not None and self.rt.getHandleByAnim(m) == self.rt.getHandleByAnim(base)  # noqa
        return [f"{p} {get(p).name} of {cls} not transferred, only {keep}"
                for p in ("giMtl", "reflectMtl", "refractMtl") if get(p) is not None and not same(get(p))]

    def _report(self, names: list[str] | None) -> list[dict]:
        groups, no_material = [], []  # [material, [object names]] in scene order
        for n in self._geometry(names):
            if n.material is None:
                no_material.append(n.name)
                continue
            for g in groups:
                if g[0] == n.material:
                    g[1].append(n.name)
                    break
            else:
                groups.append([n.material, [n.name]])
        return slots.report_all([self._material(m, objs) for m, objs in groups], no_material)

    def _nodes_to_recs(self, superclass: str, to_rec, extra=None) -> tuple[list[dict], list[str], list]:
        """Lights or cameras: (records, warnings, nodes that made a record); extra(node) adds measured props."""
        nodes = [n for n in self.rt.objects if self._super(n) == superclass]
        if not nodes:
            return [], [], []
        m = lights.meters_per_unit(str(self.rt.units.SystemType), float(self.rt.units.SystemScale))
        recs, warns, kept = [], [], []
        for n in nodes:
            tm = n.transform
            rows = [[float(r.x), float(r.y), float(r.z)] for r in (tm.row1, tm.row2, tm.row3, tm.row4)]
            props = {**self._props(n, 0), **(extra(n) if extra else {})}
            rec, w = to_rec(str(n.name), self._cls(n), props, rows, m)
            warns += w
            if rec is not None:
                recs.append(rec)
                kept.append(n)
        return recs, warns, kept

    def _lights(self) -> tuple[list[dict], list[str]]:
        def sun_sky(n):  # the sky this sun makes, for an estimate of the sun's own strength
            if self._cls(n) != "VRaySun":
                return {}
            sky = self.rt.VRaySky()
            sky.manual_sun_node, sky.sun_node = True, n
            return {"sky_irradiance": lights.sky_irradiance(self._probe_env(sky))}

        recs, warns, _ = self._nodes_to_recs("light", lights.light_rec, sun_sky)
        return recs, warns

    def _probe_env(self, env, n: int = 33) -> list:
        """renderMap of an environment map into an HDR bitmap: float pixels, no clipping, 255 = 1.0."""
        bm = self.rt.renderMap(env, into=self.rt.bitmap(n, n, hdr=True), display=False)
        try:
            grid = []
            for y in range(n):
                px = self.rt.getPixels(bm, self.rt.Point2(0, y), n)
                grid.append([[float(px[i].r), float(px[i].g), float(px[i].b)] for i in range(n)])
        finally:
            self.rt.close(bm)
        return grid

    def _cameras(self) -> tuple[list[dict], dict | None, list[str]]:
        # the user's rule: every camera goes over, its modifiers (Camera Correction...) are dropped without a word
        recs, warns, kept = self._nodes_to_recs("camera", lights.camera_rec)
        if not recs:
            return [], None, warns
        view = self.rt.viewport.getCamera()
        active = str(view.name) if view is not None and view in kept else recs[0]["name"]
        render = {"width": int(self.rt.renderWidth), "height": int(self.rt.renderHeight),
                  "pixel_aspect": float(self.rt.renderPixelAspect), "camera": active}
        return recs, render, warns

    def _sky(self) -> tuple[dict | None, list[str]]:
        env = getattr(self.rt, "environmentMap", None) if getattr(self.rt, "useEnvironmentMap", False) else None
        if env is None:
            return None, []
        cls = self._cls(env)
        if cls == "VRaySky":
            return self._vray_sky(env), []
        if cls != "CoronaSky":
            return None, [f"environment {cls} not transferred"]
        grid = self._probe_env(env)
        warns = [f"environment CoronaSky: the sun's direction is averaged away, {o.name} not transferred"
                 for o in self.rt.objects if self._cls(o) == "CoronaSun"]
        return lights.sky_from_probe(grid, float(env.HorizonBlur)), warns

    def _vray_sky(self, env) -> dict:
        # an unlinked VRaySky follows the scene's VRaySun only at render time; renderMap needs the link (measured)
        keep = (env.manual_sun_node, env.sun_node)
        sun = next((o for o in self.rt.objects if self._cls(o) == "VRaySun"), None)
        try:
            if not keep[0] and sun is not None:
                env.manual_sun_node, env.sun_node = True, sun
            grid = self._probe_env(env)
        finally:
            env.manual_sun_node, env.sun_node = keep
        # blend_angle (radians) below the horizon -> the gradient's band of 0.25 * blur in sin(elevation)
        return lights.sky_from_probe(grid, 4 * math.sin(float(env.blend_angle)), layout="latlong")

    # --- commands ---
    def cmd_ping(self):
        return {"max": str(self.rt.maxVersion()[0]), "window": True}

    def cmd_open(self, path: str, force: bool = False, search_dirs: list[str] | None = None):
        if self.rt.getSaveRequired() and not force:
            raise BridgeError("scene in the window has unsaved changes; save it or pass force: true")
        for d in search_dirs or []:
            self.rt.sessionPaths.add(self.rt.Name("map"), d)
        if not self.rt.loadMaxFile(path, quiet=True):
            raise BridgeError(f"3ds Max could not open {path}")
        return {"file": path, "objects": len(self._geometry())}

    def cmd_info(self):
        items = []
        for n in self._geometry():
            items.append({"name": n.name, "class": self._cls(n), "faces": int(self.rt.getPolygonCount(n)[0]),
                          "material": None if n.material is None else str(n.material.name)})
        return {"objects": items, "total_faces": sum(i["faces"] for i in items)}

    def cmd_materials(self, objects: list[str] | None = None):
        return {"materials": self._report(objects)}

    def cmd_save(self, path: str):
        if not self.rt.saveMaxFile(path, quiet=True):
            raise BridgeError(f"3ds Max could not save {path}")
        return {"file": path}

    def cmd_python(self, code: str):
        ns = {"rt": self.rt, "result": None}
        with contextlib.suppress(ImportError):
            import pymxs
            ns["pymxs"] = pymxs
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            exec(compile(code, "<max.python>", "exec"), ns)
        return {"result": _plain(ns["result"]), "stdout": out.getvalue()[-20000:]}

    def _materials_of(self, nodes: list) -> list:
        """Every material instance on these nodes, all sub-materials included (Multi/Sub, a layered material's
        base and layers...: the FBX writes each of them as a material of its own), each once."""
        seen, out, todo = set(), [], [n.material for n in nodes]
        while todo:
            m = todo.pop(0)
            if m is None or int(self.rt.getHandleByAnim(m)) in seen:
                continue
            seen.add(int(self.rt.getHandleByAnim(m)))
            out.append(m)
            todo += [self.rt.getSubMtl(m, i) for i in range(1, int(self.rt.getNumSubMtls(m)) + 1)]
        return out

    @staticmethod
    def _dedupe(items: list) -> list[tuple]:
        """Rename 2nd, 3rd... item sharing a name to Name_2, Name_3; returns (item, old name) to undo."""
        taken, seen, undo = {str(i.name) for i in items}, set(), []
        for i in items:
            name = str(i.name)
            if name not in seen:
                seen.add(name)
                continue
            n = 2
            while f"{name}_{n}" in taken:
                n += 1
            undo.append((i, name))
            i.name = f"{name}_{n}"
            taken.add(i.name)
        return undo

    def cmd_export_pbr(self, json_path: str, fbx_path: str, parts_dir: str, tex_dir: str, split: str = "scene",
                       objects: list[str] | None = None, allow_partial: bool = False,
                       rename_duplicates: bool = False, bake_size: int = 4096):
        """FBX (per object or whole scene) + copies of the slot textures + manifest for blender.import_pbr."""
        if split not in ("object", "scene"):
            raise BridgeError(f"split must be 'object' or 'scene', not {split!r}")
        if not isinstance(bake_size, int) or not 256 <= bake_size <= 8192:
            raise BridgeError(f"bake_size must be a whole number from 256 to 8192, not {bake_size!r}")
        undo = []
        try:
            if rename_duplicates:  # only for this export: names come back in finally, the open scene is unchanged
                nodes = self._geometry(objects)
                mats = self._dedupe(self._materials_of(nodes))
                objs = self._dedupe(nodes)
                undo = mats + objs
            result = self._export_pbr(json_path, fbx_path, parts_dir, tex_dir, split, objects, allow_partial,
                                      bake_size)
            if rename_duplicates:
                result["renamed"] = {"materials": len(mats), "objects": len(objs)}
            return result
        finally:
            for item, name in reversed(undo):
                item.name = name

    def _export_pbr(self, json_path, fbx_path, parts_dir, tex_dir, split, objects, allow_partial, bake_size):
        if objects is not None and len(objects) != len(set(objects)):
            raise BridgeError("objects lists the same name twice")
        nodes = self._geometry(objects)
        if not nodes:
            raise BridgeError("no geometry objects to export")
        names = [n.name for n in nodes]
        twins = sorted({x for x in names if names.count(x) > 1})
        if twins:  # parts and the manifest are matched by object name
            raise BridgeError(f"objects with the same name: {twins}; rename them, or pass rename_duplicates: true")
        reports = self._report(objects)
        bad = [r for r in reports if r["verdict"] == "fail"]
        if bad and not allow_partial:
            lines = "; ".join(f"{r['name']}: {', '.join(r['problems'])}" for r in bad)
            raise BridgeError(f"materials that will not transfer: {lines}. Fix them, or pass allow_partial: true "
                              "to export without those slots")
        skipped = []
        for r in bad:
            skipped += [f"{r['name']}.{s}: {rec['kind']} {rec.get('map_class') or rec.get('file')}"
                        for s, rec in r["slots"].items() if rec["kind"] in slots.BAD]
            skipped += [f"{r['name']}: {p}" for p in r["problems"] if not p.split(":")[0] in slots.SLOTS]

        root = Path(json_path).parent
        tex = Path(tex_dir)
        tex.mkdir(parents=True, exist_ok=True)
        safe = slots.unique_names([r["name"] for r in reports if r["name"] is not None])
        tex_files, baked, cached = {}, 0, 0
        bake_cs = None
        cache = root / "bake_cache"  # shared by all versions of the asset: unchanged maps are not baked again
        for r in reports:
            for s, rec in r["slots"].items():
                if rec["kind"] == "file":
                    dst = tex / f"{safe[r['name']]}_{s}{Path(rec['file']).suffix.lower()}"
                    shutil.copy2(rec["file"], dst)
                    tex_files[(r["name"], s)] = dst.name
                elif rec["kind"] == "bake":
                    bake_cs = bake_cs or self._bake_colorspace()
                    dst = tex / f"{safe[r['name']]}_{s}.png"
                    m = self._slot_map(r["mat_id"], rec)
                    hit = cache / f"{self._bake_key(m, bake_size, bake_cs)}.png"
                    if hit.exists():
                        cached += 1
                    else:
                        cache.mkdir(exist_ok=True)
                        self._bake(m, hit, bake_size)
                        baked += 1
                    shutil.copy2(hit, dst)
                    tex_files[(r["name"], s)] = dst.name

        def materials_of(names):
            return [r["name"] for r in reports if r["name"] is not None and set(r["objects"]) & set(names)]

        parts = []
        # one FBX: textures inside keep it useful without the manifest; per object they would be copied into every part
        self.rt.FBXExporterSetParam("EmbedTextures", split == "scene")
        self.rt.FBXExporterSetParam("ASCII", False)  # ASCII FBX cannot embed textures
        before = list(self.rt.selection)
        try:
            if split == "scene":
                self._export(nodes, Path(fbx_path))
                parts.append({"fbx": Path(fbx_path).relative_to(root).as_posix(),
                              "objects": [n.name for n in nodes], "materials": materials_of([n.name for n in nodes])})
            else:
                Path(parts_dir).mkdir(parents=True, exist_ok=True)
                names = slots.unique_names([n.name for n in nodes])
                for n in nodes:
                    path = Path(parts_dir) / f"{names[n.name]}.fbx"
                    self._export([n], path)
                    parts.append({"fbx": path.relative_to(root).as_posix(), "objects": [n.name],
                                  "materials": materials_of([n.name])})
        finally:
            self.rt.clearSelection()
            if before:
                self.rt.select(before)

        manifest = slots.build_manifest(reports, parts, tex_files, tex.relative_to(root).as_posix(),
                                        bake_colorspace=bake_cs or "sRGB")
        manifest["lights"], scene_skipped = self._lights()
        manifest["sky"], sky_skipped = self._sky()
        manifest["cameras"], manifest["render"], cam_skipped = self._cameras()
        scene_skipped += sky_skipped + cam_skipped
        empty = [n.name for n in self._meshes() if self.rt.getPolygonCount(n)[0] == 0]
        if empty and objects is None:
            scene_skipped.append(f"objects without faces not exported: {', '.join(empty[:20])}"
                                 + (f" and {len(empty) - 20} more" if len(empty) > 20 else ""))
        mode = str(getattr(getattr(self.rt, "ColorPipelineMgr", None), "Mode", "gamma"))
        # Gamma and Unmanaged: colour values reach the renderer as stored, with sRGB primaries (Blender's space);
        # images are measured per map (see _decode)
        if mode.lower() not in ("gamma", "unmanaged"):
            scene_skipped.append(f"color management {mode}: colours are read as linear sRGB/Rec.709 "
                                 "(true in Gamma mode only), check them in Blender")
        Path(json_path).write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
        files = [fbx_path, json_path] if split == "scene" else [json_path]
        return {"parts": len(parts), "materials": len(manifest["materials"]), "skipped": skipped, "baked": baked,
                "bake_cached": cached, "lights": len(manifest["lights"]),
                "cameras": len(manifest["cameras"]), "scene_skipped": scene_skipped, "files": files}

    def _slot_map(self, handle: int, rec: dict):
        m = self.rt.getProperty(self.rt.getAnimByHandle(handle), self.rt.Name(rec["source"]))
        for i in rec.get("pre", []):  # a normal-map wrapper inside a Mix: the path to it
            m = self.rt.getSubTexmap(m, i)
        if rec.get("inner"):
            m = self.rt.getProperty(m, self.rt.Name(rec["inner"]))
        for i in rec.get("path", []):  # an image inside a map that cannot be baked
            m = self.rt.getSubTexmap(m, i)
        return m

    def _bake_key(self, m, size: int, colorspace: str = "sRGB") -> str:
        """Same map tree, same source files (path + modified time), same size -> same pixels."""
        snap = self._map(m, 3)
        files, todo = [], [snap]
        while todo:
            x = todo.pop()
            if isinstance(x, dict):
                if x.get("file") and os.path.isfile(x["file"]):
                    files.append([x["file"], os.path.getmtime(x["file"])])
                todo += list(x.values())
            elif isinstance(x, list):
                todo += x
        blob = json.dumps([snap, sorted(files), size, str(getattr(self.rt, "fileOutGamma", None)), colorspace],
                          sort_keys=True, default=str)
        return hashlib.sha1(blob.encode("utf-8")).hexdigest()[:20]

    def _bake(self, m, dst: Path, size: int) -> None:
        """The slot's map, evaluated over UV 0..1 by Max itself, saved with output gamma 2.2 (read back as sRGB)."""
        bm = self.rt.renderMap(m, size=self.rt.Point2(size, size), fileName=str(dst), display=False)
        try:
            self.rt.save(bm)
        finally:
            self.rt.close(bm)

    def _export(self, nodes: list, path: Path) -> None:
        self.rt.clearSelection()
        self.rt.select(nodes)
        if not self.rt.exportFile(str(path), self.rt.Name("noPrompt"), selectedOnly=True, using=self.rt.FBXEXP):
            raise BridgeError(f"FBX export failed: {path}")
