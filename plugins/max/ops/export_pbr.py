from dcc_mcp.contract import Ctx, OpResult, OpSpec


def run(ctx: Ctx, params: dict) -> OpResult:
    manifest, fbx = ctx.new_version_path("json"), ctx.new_version_path("fbx")  # same version number
    m = ctx.session.call("export_pbr", {
        "json_path": str(manifest.resolve()), "fbx_path": str(fbx.resolve()),
        "parts_dir": str(manifest.with_name(manifest.stem + "_parts").resolve()),
        "tex_dir": str(manifest.with_name(manifest.stem + "_tex").resolve()), **params})
    files = m.pop("files")
    problems = m["skipped"] + m["scene_skipped"]
    return OpResult("warn" if problems else "ok", metrics=m, files=files, notes="; ".join(problems))


SPEC = OpSpec(
    key="max.export_pbr", backend="max", run=run, needs=frozenset({"ui"}), featured=True,
    summary=("Export the open scene for Blender: one FBX (split 'scene', default) or FBX per object "
             "('object'), copies of the base_color / roughness / metallic / normal textures, and a manifest "
             "(.json, the asset's newest version) for blender.import_pbr. Refuses if max.materials would fail, "
             "unless allow_partial: true (then those slots are skipped and listed). rename_duplicates: true renames duplicate "
             "material and object names (Name_2...) during the export and restores them afterwards. "
             "Lights go into the manifest (CoronaLight: sphere, rectangle, disk; VRayLight: plane, sphere, disc; "
             "VRaySun as a sun lamp, strength estimated), and a CoronaSky or VRaySky environment as a "
             "zenith / horizon / ground gradient measured from Max; cameras (horizontal FOV, clipping), the render size and "
             "the active camera (the camera viewport's, else the first); particle emitters and light targets are not "
             "exported. Baked maps are cached per asset (bake_cache): an unchanged map is not baked again."),
    params_schema={"type": "object", "additionalProperties": False, "properties": {
        "split": {"enum": ["object", "scene"], "default": "scene"},
        "objects": {"type": "array", "items": {"type": "string"}},
        "allow_partial": {"type": "boolean", "default": False},
        "bake_size": {"type": "integer", "minimum": 256, "maximum": 8192, "default": 4096,
                      "description": "pixels of maps baked with renderMap (tiled, processed or unusual-gamma slots)"},
        "rename_duplicates": {"type": "boolean", "default": False,
                              "description": "give duplicate material/object names _2, _3 for this export only"}}},
)
