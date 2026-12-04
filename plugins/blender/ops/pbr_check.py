from dcc_mcp.contract import Ctx, OpResult, OpSpec


def run(ctx: Ctx, params: dict) -> OpResult:
    m = ctx.session.call("pbr_check", ctx.input_path)
    return OpResult("fail" if m["mismatches"] else "ok", metrics=m, notes="; ".join(m["mismatches"]))


SPEC = OpSpec(
    key="blender.pbr_check", backend="blender", run=run, kind="check", needs=frozenset({"bpy"}),
    summary=("For each material set up by blender.import_pbr: what is really connected to Base Color / "
             "Roughness / Metallic / Normal (image, color space, invert, normal map) and whether it matches the "
             "manifest; missing image files count as mismatches. Fails on any mismatch."),
    params_schema={"type": "object", "additionalProperties": False},
)
