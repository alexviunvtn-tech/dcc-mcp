"""One-off check of what this 3ds Max really has. Run inside Max: Scripting > Run Script... > this file.

Writes work\\dccmcp_max_probe.json in the project folder (or %TEMP%); the max plugin's slot table and bridge are built from it.
Needs nothing from dcc-mcp.
"""
import json
import os
import sys
import tempfile
import traceback

from pymxs import runtime as rt

CLASSES = ["PhysicalMaterial", "VRayMtl", "CoronaPhysicalMtl", "CoronaLegacyMtl", "Standardmaterial",
           "Multimaterial", "Bitmaptexture", "VRayBitmap", "CoronaBitmap", "Normal_Bump", "VRayNormalMap",
           "CoronaNormal", "OSLMap"]


def props_of(name):
    if not hasattr(rt, name):
        return None
    try:
        inst = getattr(rt, name)()
        return {"class": str(rt.classOf(inst)), "props": [str(n) for n in rt.getPropNames(inst)]}
    except Exception as e:  # some classes cannot be created without their renderer active
        return {"error": f"{type(e).__name__}: {e}"}


def main():
    out = {"max_version": [str(v) for v in rt.maxVersion()], "python": sys.version}
    try:
        import PySide6  # noqa: F401
        out["pyside6"] = True
    except Exception as e:
        out["pyside6"] = f"{type(e).__name__}: {e}"
    out["startup_dirs"] = {d: str(rt.getDir(rt.Name(d))) for d in ("userStartupScripts", "startupScripts",
                                                                    "userScripts", "temp")}
    out["fbx_exporter"] = hasattr(rt, "FBXEXP")
    out["name_str"] = str(rt.Name("abc"))
    out["pbr_like_classes"] = sorted({str(c) for c in rt.material.classes if "pbr" in str(c).lower()})
    out["classes"] = {name: props_of(name) for name in CLASSES + out["pbr_like_classes"]}
    try:
        out["bitmap_coords"] = [str(n) for n in rt.getPropNames(rt.Bitmaptexture().coords)]
    except Exception as e:
        out["bitmap_coords"] = f"{type(e).__name__}: {e}"
    try:  # next to the project (its work folder) so Claude can read it; %TEMP% if __file__ is unknown
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "work", "dccmcp_max_probe.json")
        os.makedirs(os.path.dirname(path), exist_ok=True)
    except NameError:
        path = os.path.join(tempfile.gettempdir(), "dccmcp_max_probe.json")
    path = os.path.normpath(path)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print("probe written:", path)


try:
    main()
except Exception:
    print("probe failed:\n" + traceback.format_exc())
