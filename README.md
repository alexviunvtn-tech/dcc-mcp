# DCC-MCP

One [MCP](https://modelcontextprotocol.io) server for DCC programs. The core knows nothing about any program: each program is a plugin in `plugins/`, and new operations and recipes are added as files, without touching the core.

Four plugins ship with it:

- **Krita** — through a small bridge that runs inside an open Krita window. Tested with Krita 5.3.2.1 and 5.3.4.1 on Windows.
- **Blender** — in the background: every call is its own `blender -b`, so nothing needs installing in Blender. Tested with Blender 5.2.2 LTS on Windows: import and export in all seven formats, renders in Workbench and EEVEE.
- **CapCut** (desktop) — edits CapCut's draft files while the project is closed: no window to drive, no account. Tested with CapCut 9.8.0 on Windows: clips, images, audio, text, cuts, speed, position, transitions, filters, effects and animations, each opened in CapCut afterwards.
- **3ds Max** — through a bridge inside an open 3ds Max window. Its job is getting a scene into Blender with materials that look right: one FBX, the base color / roughness / metallic / normal textures, lights, sky and cameras, and a manifest from which Blender rebuilds every material. Tested with 3ds Max 2026.3.2 on two real interior scenes: one in Corona 14 (924 objects, 6.7 million polygons, 404 materials, 96 lights) and one in V-Ray 7.5 (2,109 objects, 118 materials, 3 cameras; V-Ray lights, sun and sky added for the test).

```
MCP client ──stdio──> dcc_mcp (core) ─┬─> plugins/krita/backend.py ──TCP 127.0.0.1──> dccmcp_bridge (inside Krita) ──> Krita Python API
                                      ├─> plugins/blender/backend.py ──blender -b --python runner.py──> bpy
                                      ├─> plugins/capcut/backend.py ──JSON──> CapCut draft folders (CapCut closed)
                                      └─> plugins/max/backend.py ──TCP 127.0.0.1──> dccmcp_max (inside 3ds Max) ──> pymxs
```

What the core gives every plugin:

- **Assets with versions.** `import_asset` copies a file into `work/<name>/v001_...`. Every operation that writes produces the next version (`v002_krita.kra`, `v003_krita.png`...) and a log entry in `asset.json`. Older versions stay; pass `name@v002` to work from one. A step that writes several files (an FBX and its manifest) writes them under one number, and `name@v002` means the last of them.
- **Recipes.** A YAML list of steps that run in order, with parameters and `on_fail: stop | warn`.
- **Sessions.** Starts the program or attaches to a running one, notices when it is gone and restarts it on the next call.
- **A fixed tool list.** The model sees about ten tools. New operations are reached through `run_operation`, so the list does not grow with every plugin.

## Why a core?

A core pays off when you use more than one program, or the same steps again and again. For one program used now and then, a plain MCP server for that program is simpler.

What it buys you:

- **Pipelines across programs.** One recipe can run a mesh through a sculpting tool, a UV tool and a painting tool. Each step reads the asset's latest version and writes the next one, so the model does not pass file paths between separate servers.
- **The same result every time.** A recipe is a fixed list of steps with parameters, so twenty files get the same treatment instead of whatever the model improvises for each.
- **History you can roll back.** The original is never overwritten; every step is a new version with its parameters and metrics in the log.
- **Plumbing written once.** Parameter checks, restarting a crashed program, refusing a second call while one runs, and readable errors live in the core, so a new plugin is a connection plus thin operations.

What it costs:

- **One process.** A broken plugin or recipe can stop the server for every program.
- **One more step for the model.** Most operations go through `run_operation`, so the model has to look them up with `list_operations` and `describe_operation` first.
- **One Python for all plugins.** If one program's library needs an older Python, every plugin runs on it.
- **Disk space.** Each version is a full copy of the file.

## Requirements

- Python 3.11 or newer
- Krita 5.x with Python plugins enabled (the default build has them), for the Krita plugin
- Blender 4.2 or newer, for the Blender plugin
- CapCut desktop and `ffprobe` from [ffmpeg](https://ffmpeg.org), for the CapCut plugin
- 3ds Max 2026 (it brings Python 3.11 and PySide6), for the 3ds Max plugin; Corona or V-Ray if the scene uses them (the trial is enough: Max must load their materials, nothing is rendered)
- An MCP client, for example Claude Desktop

## Install

```
git clone https://github.com/alexviunvtn-tech/dcc-mcp
cd dcc-mcp
python -m pip install mcp pyyaml jsonschema pytest
python -m pytest
```

Put the bridge into Krita. Close Krita first, then:

```
python -m plugins.krita.install
```

This copies the bridge to Krita's `pykrita` folder and enables it in `kritarc` (the old file is kept as `kritarc.bak`). If the bridge does not answer after Krita starts, enable **DCC-MCP Bridge** in *Settings → Configure Krita → Python Plugin Manager* and restart Krita.

Check `dcc_mcp.toml`: `[krita] exe` must point to your Krita binary.

Put the bridge into 3ds Max. Close Max first, then:

```
python -m plugins.max.install
```

This copies the bridge to your user `scripts\dccmcp` folder and a one-line starter to `scripts\startup`. When Max starts, the MAXScript Listener says `DCC-MCP bridge listening on port ...`. `[max] exe` in `dcc_mcp.toml` must point to `3dsmax.exe`.

## Connect to Claude Desktop

Add to `mcpServers` in `claude_desktop_config.json`:

```json
"dcc-mcp": {
  "command": "C:\\Path\\To\\python.exe",
  "args": ["C:\\Path\\To\\dcc-mcp\\run_server.py"]
}
```

Use the full path to the Python you installed the packages into. Restart the client completely.

## First run

1. `start_session(backend="krita")` — starts Krita, or attaches to the one already open.
2. `import_asset(name="test", path="C:\\images\\any.png")`, then `krita_open(asset="test")` — the file opens in the window; the reply has its layer tree.
3. `run_operation(key="krita.layer", asset="test", params={"action": "add", "name": "Ink"})` — a new layer on top.
4. `krita_save(asset="test", params={"format": "png"})` — `work/test/v002_krita.png`.
5. `asset_history(asset="test")` — versions and the log of steps.

Or as a recipe: `run_recipe(name="krita_export", asset="test")` opens the asset and saves a layered `.kra` and a flat `.png`. The recipe lives in `plugins/krita/examples/`; copy it into `recipes/` to use it (every recipe in `recipes/` is checked at startup, so a recipe for a disabled plugin would stop the server).

## Workflows

You talk to Claude in plain words; it picks the tools and runs them in order. You do not type tool names. Every workflow below is the same shape: a file goes in as an **asset**, each step writes the next **version** of it into `work/<asset>/` (`v001_...`, `v002_...`), and `asset.json` there logs every step. Your original file is never changed.

The server starts even if some programs are not installed: a plugin needs its program only when you use it.

### 3ds Max scene → Blender

**Once:** install the bridge (`python -m plugins.max.install`), set `[max] exe` and `[blender] exe` in `dcc_mcp.toml`. Max can be open or closed; Claude starts it if needed.

**Say:** *"Import D:\scenes\house.max as house and bring it into Blender."*

What happens:

1. `import_asset` copies the scene to `work/house/v001_house.max`.
2. `max_open` opens that copy in the Max window.
3. `max_materials` reports, per material, what feeds base color, roughness, metallic and normal, and what will not transfer.
4. `max_export_pbr` writes one FBX, the textures (copied, or baked by Max where Max changes them), lights, sky, cameras and the manifest.
5. `blender_import_pbr` builds the `.blend`: every material rebuilt from the manifest, lights in a `Lights` collection, cameras in `Cameras`, the sky as the World.
6. `blender.pbr_check` compares what is connected in Blender with what the manifest asked for.

**You get** in `work/house/`: `v002_max.fbx` and `v002_max.json` with the `v002_max_tex/` folder, and `v003_blender.blend` with `v003_blender_tex/` (normal maps made from height maps) — open the `.blend` in Blender. Claude also tells you what did not transfer (for example an IES profile or a material class the plugin does not know).

**After you change the scene:** save it in Max and say *"Import it again as house and bring it into Blender."* Maps that did not change come from the bake cache, so a repeat is much faster.

**As one step:** copy `plugins/max/examples/max_to_blender.yaml` into `recipes/`, then say *"Run the max_to_blender recipe on house."*

### Check a model, convert it and render a preview (Blender)

**Say:** *"Import D:\models\chair.fbx as chair. Check it has fewer than 50,000 triangles, save it as GLB and render a preview."*

`blender.info` lists objects, triangles, UV layers and materials and fails above the limit; `blender.export` writes `v002_blender.glb`; `blender.render` writes `v003_blender.png` (it places a camera and a light if the scene has none). The recipe `plugins/blender/examples/blender_preview.yaml` does the same in one step.

### Edit an image (Krita)

**Once:** `python -m plugins.krita.install`, Krita closed while it runs; set `[krita] exe`.

**Say:** *"Open D:\images\poster.png in Krita as poster, add a layer called Ink on top and save it as PNG and KRA."*

The image opens in the Krita window, where you can keep working by hand. Each save is a new version: `v002_krita.png`, `v003_krita.kra`.

### Put a rough cut together (CapCut)

**Once:** in each draft you edit, add one text layer by hand, and apply by hand every transition or effect you want Claude to use: new items are copied from ones CapCut wrote.

**Say:** *"In the CapCut draft Trip, put D:\clips\a.mp4 and D:\clips\b.mp4 on the timeline, add the title 'Day 1' over the first clip and save."*

The project must be closed in CapCut while Claude edits it; open it afterwards to watch and export. Every save backs up the old files to `<draft>/.dccmcp_backup/`.

### Go back

*"Show the history of house"* lists every version and step. *"Bring house@v002 into Blender again"* works from an older version (`@v002` is the manifest that version wrote); nothing is deleted.

## Tools

`list_operations`, `describe_operation`, `run_operation`, `list_recipes`, `run_recipe`, `start_session`, `stop_session`, `session_status`, `import_asset`, `asset_history`, plus a plugin's most used operations as their own tools (`krita_open`, `krita_action`, `krita_save`, `blender_info`, `blender_export`, `blender_render`, `capcut_read`, `capcut_add`, `capcut_text`, `capcut_edit`, `capcut_apply`, `capcut_save`, `max_open`, `max_materials`, `max_export_pbr`, `blender_import_pbr`).

## Krita operations

| Key | What it does |
| --- | --- |
| `krita.open` | Open an asset version in the window and make it the working document |
| `krita.new` | New canvas: size, color model, depth, profile, resolution |
| `krita.info` | Document properties, selection and the layer tree |
| `krita.layer` | Add (paint, group, vector, filter, fill), delete, rename, move, duplicate, merge down, set opacity/blend/visibility/locks, activate |
| `krita.filter` | Apply a filter with its settings to a layer or the selection |
| `krita.action` | Trigger any menu command or tool by its action name |
| `krita.catalog` | What this Krita has: actions, filters, brush presets, color models, profiles |
| `krita.save` | Save the next version: `kra` keeps everything; `psd`, `png`, `jpg`, `tif`, `exr`, `tga`, `webp`, `jxl` are exports |
| `krita.python` | Any Python inside Krita with the full API. Off unless `allow_raw = true` |

For a new canvas with nothing to import, import `plugins/krita/blank.png` (1×1) as the asset, run `krita.new`, then `krita.save` on that asset.

## Blender operations

Each step reads the asset's current version: a `.blend` opens; `fbx`, `obj`, `glb`/`gltf`, `usd`, `stl` and `ply` are imported into an empty scene. Set `[blender] exe` in `dcc_mcp.toml`; nothing else to install.

| Key | What it does |
| --- | --- |
| `blender.info` | Objects with type, size, vertices, faces, triangles, UV layers, materials, plus totals. A check: fails above `max_triangles` |
| `blender.save` | Save as a `.blend`: the next version |
| `blender.export` | Export the next version: `glb` (default), `gltf`, `fbx`, `obj`, `usd`, `stl`, `ply`. `options` go to the exporter as keyword arguments |
| `blender.render` | PNG preview: the next version. Without a camera one is placed to see every mesh, plus a sun if there is no light. Workbench by default; `BLENDER_EEVEE` or `CYCLES` on request |
| `blender.import_pbr` | Read a `max.export_pbr` manifest: import the FBX, rebuild every material as a Principled BSDF, add lights, sky and cameras; save the next `.blend` |
| `blender.pbr_check` | A check: what is really connected to each material, compared with what the manifest asked for |
| `blender.python` | Any bpy script, then the scene is saved as the next `.blend`. Off unless `allow_raw = true` |

![Suzanne rendered by blender.render with EEVEE](docs/blender_render_example.png)

*`blender.render` with `engine: BLENDER_EEVEE` on a scene with no camera or light: both were placed automatically.*

Recipe example: `plugins/blender/examples/blender_preview.yaml` — polycount check, `.blend`, GLB, preview PNG. Copy it into `recipes/` to use it. A rendered PNG is a version too, and Blender cannot open it, so put renders last or run the next step on `name@vNNN`.

## CapCut operations

CapCut keeps every project as a folder of JSON files. The plugin edits them while the project is closed; you open it in CapCut to see the result and export. Drafts are named by their folder, and no `asset` is needed. Edits stay in memory until `capcut.save`.

| Key | What it does |
| --- | --- |
| `capcut.list` | Drafts, newest first: length, tracks, CapCut version, whether it is open in CapCut |
| `capcut.read` | The timeline: tracks and every segment with its id, file or text, times, speed, volume, position, effects |
| `capcut.add` | Put a video, image or audio file on the timeline; without `track` it goes on the first track of its type with room |
| `capcut.text` | A text layer; font and style are copied from a text layer already in this or another draft |
| `capcut.edit` | `move`, `trim`, `split`, `delete`, or `set` scale, position, rotation, opacity, volume, speed, visibility |
| `capcut.effects` | Transitions, filters, video effects and animations that `capcut.apply` can use |
| `capcut.apply` | Put one of them on a segment by name; a transition goes at the end of the segment, before the next clip |
| `capcut.validate` | Duplicate ids, missing materials or files, overlaps, gaps on the main track that CapCut would close |
| `capcut.save` | Back up, then write the draft. Refuses while the draft is open in CapCut, while CapCut runs, or if `capcut.validate` finds issues; `force=true` skips the last two |
| `capcut.discard` | Drop unsaved edits |
| `capcut.raw` | Deep-merge any JSON into the draft. Off unless `allow_raw = true` |

How it stays compatible with a format nobody documents:

- **It writes where CapCut reads.** From 9.x the timeline is `Timelines/<main_timeline_id>/draft_content.json`; the root `draft_content.json` and both `template-2.tmp` are copies, and all four are written.
- **New files are registered.** A clip whose file is missing from the project's media pool (`draft_meta_info.json` and `draft_virtual_store.json`) is dropped by CapCut without a word when the project opens.
- **New things are copied from real ones.** Segments, text styles, transitions, filters, effects and animations are cloned from ones CapCut wrote, in this draft or another. So add one text layer and one audio clip by hand once, and apply by hand every effect you want the model to use: effects are CapCut catalogue downloads that the plugin cannot fetch.
- **Every save is undoable.** The files it overwrites go to `<draft>/.dccmcp_backup/<time>/` first.

## 3ds Max operations

| Key | What it does |
| --- | --- |
| `max.open` | Open a `.max` version in the window. `search_dirs`: extra folders where Max looks for textures with broken paths |
| `max.info` | Objects with class, faces and material |
| `max.materials` | A check: for every material, what feeds base color, roughness, metallic and normal, and what will not transfer |
| `max.export_pbr` | The scene for Blender: one FBX (`split: object` for one per object), the four textures per material, lights, sky, cameras and the manifest (`.json`, the asset's newest version) |
| `max.save` | Save the next `.max` version |
| `max.python` | Any Python with pymxs inside Max. Off unless `allow_raw = true` |

The flow: `import_asset(name="house", path="D:\\scenes\\house.max")`, `max_open`, `max_materials`, `max_export_pbr` (with `allow_partial: true, rename_duplicates: true` for a real scene), `blender_import_pbr`, then `run_operation(key="blender.pbr_check", asset="house")`. As a recipe: `plugins/max/examples/max_to_blender.yaml`.

### 3ds Max → Blender: what transfers

FBX on its own loses Max materials: Blender gets a plain colour or the wrong texture. Here Max says what feeds each slot, and Blender builds the material from that, so nothing is guessed on either side.

- **Materials.** Physical, OpenPBR, PBR Metal/Rough, Standard, Multi/Sub-Object; Corona: CoronaPhysicalMtl, CoronaLegacyMtl (the old CoronaMtl: glossiness becomes roughness; diffuse level and bump amount are not transferred), CoronaLayeredMtl (its base material), CoronaRaySwitchMtl (the material the camera sees), CoronaLightMtl (emission: colour or texture, strength = Corona intensity); V-Ray: VRayMtl, VRayBlendMtl (its base material), VRayLightMtl (emission). Property names were read from the installed renderers, not taken from docs. An unknown class is reported with its property names, never guessed.
- **Textures.** A plain image is copied as it is. Anything Max changes on the way (tiling, Color Correction, Mix, Composite, an unusual gamma) is baked by Max itself with `renderMap` (`bake_size`, 4096 by default). Glossiness is inverted to roughness. A map at less than 100% (V-Ray's map multipliers, Corona's map amounts) is mixed with the slot's value in the same proportion as in Max.
- **Colour space, measured.** How Max reads each image depends on the scene's colour mode and the map's own settings (in an Unmanaged scene Max uses the bytes as they are, whatever the gamma says). So before the export Max reads a grey test image with the same class and settings as each map, and the image goes to Blender as sRGB or Non-Color accordingly. How `renderMap` writes baked files is measured the same way.
- **Normal, never bump.** A normal map anywhere in the bump slot wins, and a height map beside it is dropped. A height map alone is turned into a tangent-space normal map by `blender.import_pbr` (written next to the `.blend`, in `<blend>_tex/`). The slope scale of that conversion is a convention (the steepest 1% of slopes become 45 degrees); the bump amount from Max becomes the Normal Map node's Strength, which you can change in Blender. Normal maps keep their flip-green setting.
- **Maps that depend on geometry or view** (Falloff, Noise, Cellular, Dent, Triplanar, Corona AO) cannot be baked over UV. Their effect is dropped and the first image inside them is used, or Blender's default if there is none; each case is in the report.
- **Bake cache.** Baked maps are kept in `work/<asset>/bake_cache`. An unchanged map (same map tree, same source files, same size) is not baked again: on the test scene a repeat export went from about 5 minutes to under 2.
- **Lights.** CoronaLight spheres, rectangles and disks go to a `Lights` collection with size, colour, visibility and power. Corona's default unit is W/(sr·m²), its "image" units; Blender's power for the same radiance is π × intensity × emitting area in m², checked by rendering in Blender 5.2. IES profiles, directionality and cylinder lights are reported, not transferred. VRayLight planes, spheres and discs transfer the same way: `size0`/`size1` are half-lengths (measured), V-Ray's Default (image) units mean the same as Corona's (Chaos docs); Invisible and Affect reflections become the light's camera and glossy visibility. Dome, mesh, cylinder and spot lights and other units are reported, not transferred.
- **Sun.** A VRaySun becomes a Blender sun lamp with its exact direction and angular size. Its strength is an estimate (7× the sky's horizontal irradiance, not measured: a V-Ray test render needs the Chaos licence online), and the export says so.
- **Sky.** A CoronaSky or VRaySky environment becomes Blender's World: the zenith, horizon and ground colours are read from what Max evaluates, not from a formula; a VRaySky is probed together with the scene's VRaySun. The sky's change with azimuth is averaged; the CoronaSun direction is not transferred.
- **Cameras.** Every camera goes to a `Cameras` collection with its position, horizontal field of view (what Max's `fov` always is) and clipping, plus the render size and the active camera. Camera modifiers (Camera Correction...) are dropped; Physical camera lens shift and tilt are reported.
- **Not exported:** particle emitters, light and camera targets, objects without faces.
- **Names.** `rename_duplicates: true` gives clashing material and object names `_2`, `_3` for the export only and restores them afterwards; the scene in the window is left as it was.
- **Colour values.** In 3ds Max's Gamma and Unmanaged colour modes, colour values reach the renderer as stored (gamma only changes how the picker shows them), the same space Blender uses. An OCIO colour mode is reported.

Every export ends with a list of what did not transfer. Nothing is written back into the `.max` file.

## Security

- The bridge listens on `127.0.0.1` only, on a port the OS picks. Every request must carry a token that Krita writes to `krita/dccmcp_bridge.json` in your user profile; it changes on every Krita start.
- The 3ds Max bridge works the same way: `127.0.0.1` only, a token in `%LOCALAPPDATA%\Autodesk\3dsMax\dccmcp_bridge.json` that changes on every Max start.
- `krita.python`, `blender.python` and `max.python` run any code the model sends. They are off by default; turn them on in `dcc_mcp.toml` only if you want that.
- Asset names are checked so files stay inside the work folder; CapCut draft names must be folders directly inside CapCut's drafts folder.
- The CapCut plugin writes into CapCut's own project folders. It backs up every file first and refuses to write while the project is open in CapCut.

## Extending

- **Operation:** a file in `plugins/<program>/ops/` with `SPEC = OpSpec(...)` and one line in the plugin's `register`. For Krita, the logic goes into a `cmd_<name>` method of `bridge/dccmcp_bridge/commands.py` and the op only forwards (`forward("<name>")`); run the installer again afterwards. Try the idea through `krita.python` first.
- **Recipe:** a file in `recipes/<name>.yaml`, see `plugins/krita/examples/krita_export.yaml`.
- **Program:** a folder `plugins/<name>/` with a backend that follows `dcc_mcp/contract.py` and a `register(registry, cfg)` function, then the name in `plugins` in `dcc_mcp.toml`. Plugins may import only the core, never each other; `tests/test_architecture.py` checks this.

## Limits

- Krita works only with an open window (`live`); there is no headless mode yet.
- Blender works only in the background: no live window yet, and every call starts Blender again, which costs a few seconds.
- The model gets JSON back, not a picture of the canvas.
- CapCut: the project must be closed; no new projects (make one in CapCut); only effects you have applied by hand once; Pro effects still need Pro to export. Tested on 9.8.0 only, and CapCut 10.x is reported to reject drafts written by other tools.
- 3ds Max works only with an open window (`live`), on Windows. Tested with 3ds Max 2026.3.2, Corona 14 and V-Ray 7.50.02. VRayLightMtl strength and VRayLight units follow the V-Ray docs and are not measured; VRaySun strength is an estimate.
- An older V-Ray scene asks two questions when it opens (newer V-Ray features, Irradiance map → Brute force); answer No, they only concern V-Ray rendering.
- Max → Blender: a long export can outlast the client's wait for an answer. It still finishes and is logged; `asset_history` shows the result.
- Windows is the tested platform. The code has Linux paths for the bridge and installer, but they are untested.

## License

Apache License 2.0, see [LICENSE](LICENSE).
