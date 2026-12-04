from dcc_mcp.contract import Ctx, OpResult, OpSpec

RANK = {"ok": 0, "warn": 1, "fail": 2}


def run(ctx: Ctx, params: dict) -> OpResult:
    m = ctx.session.call("materials", params)
    worst = max((r["verdict"] for r in m["materials"]), key=RANK.get, default="ok")
    bad = [f"{r['name']}: {', '.join(r['problems'])}" for r in m["materials"] if r["verdict"] != "ok"]
    return OpResult(worst, metrics=m, notes="; ".join(bad))


SPEC = OpSpec(
    key="max.materials", backend="max", run=run, kind="check", needs=frozenset({"ui"}), featured=True,
    summary=("Per material in the open scene: class, objects, and what feeds base_color / roughness / metallic / "
             "normal (file with path and UV channel, value, map to bake, missing file). A map that depends on geometry "
             "(Falloff, Noise, AO...) is skipped: the first image inside it is used, else Blender's default. Verdict ok / warn / "
             "fail; unknown material classes fail with their property names instead of being guessed."),
    params_schema={"type": "object", "additionalProperties": False,
                   "properties": {"objects": {"type": "array", "items": {"type": "string"}}}},
)
