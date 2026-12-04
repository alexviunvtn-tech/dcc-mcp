from dcc_mcp.contract import Ctx, OpResult, OpSpec


def run(ctx: Ctx, params: dict) -> OpResult:
    if ctx.input_path is None or ctx.input_path.suffix.lower() != ".json":
        name = ctx.input_path.name if ctx.input_path else "nothing"
        return OpResult("fail", notes=f"blender.import_pbr reads the manifest (.json) that max.export_pbr writes; "
                                      f"this version is {name}: run max.export_pbr first")
    out = ctx.new_version_path("blend")
    m = ctx.session.call("import_pbr", ctx.input_path, out)
    return OpResult("warn" if m.get("warnings") else "ok", metrics=m, files=[str(out)],
                    notes="; ".join(m.get("warnings", [])))


SPEC = OpSpec(
    key="blender.import_pbr", backend="blender", run=run, needs=frozenset({"bpy"}), featured=True,
    summary=("Import a max.export_pbr manifest (the asset's .json version): every FBX part into its own "
             "collection, then rebuild each material as Principled BSDF with base color (sRGB), roughness, "
             "metallic (Non-Color), normal (Normal Map node) from the manifest. Lights from the manifest go into "
             "a 'Lights' collection, its sky becomes the World, cameras go into a 'Cameras' collection with the render size and active camera. Saves the next .blend version."),
    params_schema={"type": "object", "additionalProperties": False},
)
