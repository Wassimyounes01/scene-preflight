![Scene Preflight](assets/cover.svg)

# Scene Preflight

**Check a Blender scene before spending time on a render.** Find missing textures, an offscreen subject, a hidden Sun or a glow node that never reaches the compositor output. Get a JSON report with the source file’s SHA-256 fingerprint and the frames that were checked.

**[Download ZIP](../../releases/download/v1.0.0/scene-preflight-1.0.0.zip)** &nbsp; · &nbsp; [SHA-256](../../releases/download/v1.0.0/SHA256SUMS.txt) &nbsp; · &nbsp; [Release notes](../../releases/tag/v1.0.0)

**Background mode** · **No renders** · **No changes saved to your scene** · **Tested with Blender 4.5.9**

## Will the product stay in frame?

A camera circles a perfume bottle. At frame 0 the label is centered, but by frame 11 the bottle is outside the shot. Choose `Bottle` as the subject and sample both frames. The report identifies the failed framing check so you can fix the camera path before rendering the sequence.

- **Client handoff** — Require packed assets. Look for missing textures before passing the file to another artist.
- **Lighting review** — Require a visible Sun and a connected glow effect. Catch a disabled light or a disconnected effect even when the scene opens normally.

> [!TIP]
> Try [the delivery check](#check-a-delivery-brief) on a copy of a trusted scene. Replace `Bottle` with the exact object name.

An object can be in frame and still be hidden behind another object. Review a rendered preview for visibility and appearance.

## Catch a square export setting on a vertical campaign

A chat assistant can specify a vertical video in the shot list. An artist opening a square project template can still inherit its old render dimensions.

**Worked example** — Take a saved test scene with a camera, square pixels, no render border and output set to 1080 × 1080. Require `--expect portrait`. The report should flag the aspect ratio. Change the output to 1080 × 1920 at full scale, save the scene and run again with a fresh report filename.

**What you gain** — Check the effective width and height before queueing a whole sequence. The portrait check should now pass. Render a preview to confirm the new crop still suits the composition.

**When to keep it simple** — For one still, checking the settings by hand may be faster. The audit cannot judge the artwork.

[Compare related tools](../../../genesis-suite/blob/codex/initial-release/TOOLS.md) · [Test against your current workflow](../../../genesis-suite/blob/codex/initial-release/WORKFLOWS.md)

## Run your first check

Save `lookdev.py` next to a trusted, saved `shot.blend`. Open a terminal in that folder. The commands below assume `blender` is on your PATH. You can use the full path to the Blender executable instead.

```sh
blender --background --factory-startup --disable-autoexec shot.blend --python-exit-code 1 --python lookdev.py -- --out audit.json
```

Open **audit.json**. Start with `passed`, `errors` and `warnings`. Expand `samples` for camera settings, light energy, exposure and active glow paths. The report also lists render settings, materials, external assets and motion evidence.

Every run needs a **new JSON filename**. Keep the standalone `--` before the audit options. Blender uses the earlier arguments to open the scene and run the script.

## Check a delivery brief

Suppose your shot needs a vertical Cycles render, packed assets and a moving subject named `Bottle`. This example checks a 12-frame range starting at the scene’s first frame.

```sh
blender --background --factory-startup --disable-autoexec shot.blend --python-exit-code 1 --python lookdev.py -- --out delivery.json --subject Bottle --expect cycles,portrait,packed,motion --frames 0,5,11
```

**Subject framing** and **motion** are separate checks. The framing test follows Bottle. Camera movement or any eligible object moving can satisfy the motion check. Review `motion.examples` if the brief specifically requires Bottle to move.

| Expectation | What satisfies it |
| --- | --- |
| `cycles` | Cycles is the active render engine. |
| `portrait` | The effective output is exactly 9∶16 with square pixels and no render border. |
| `packed` | All inventoried resources are packed, or none require packing. |
| `sun` | At least one sampled frame has an enabled Sun on a renderable layer. |
| `bloom` | An active Bloom or Fog Glow path reaches the composite output in a sample. |
| `motion` | The camera’s optical state or a sampled object transform changes. |

Choose only the requirements in your brief. Without `--expect`, the report still records all six facts. A false optional fact alone does not fail the audit.

## Read a failed report

For a scene whose only issue is an external image, adding `--expect packed` produces a result like this excerpt.

```json
{
  "passed": false,
  "errors": ["Unmet expectation packed"],
  "assets": [
    {"kind": "images", "name": "label.png", "status": "external", "source": "FILE"}
  ]
}
```

An **external** asset was found on disk. A **missing** resource fails the audit even without a packing requirement. Missing cameras and missing, hidden or wholly offscreen named subjects also fail. Partial cropping raises a warning.

With `--python-exit-code 1`, a failed check returns a nonzero exit code after writing the report. Invalid options, unsupported subjects or an existing output path can stop the script before a report is written. In automation, require a successful process and a fresh report with `passed` set to `true`.

## Coverage and limits

- **Timing.** By default the script samples the first, middle and last frames of each shot defined by camera markers. `--frames` replaces that list with sorted, unique, zero-based offsets. Offset 0 means the scene’s start frame. A sample can miss a change between frames.
- **Geometry.** Subject bounds support mesh, text, curve and surface objects under perspective or orthographic cameras. They approximate framing. Check occlusion, deformation, instances and the final image separately.
- **Shading.** The script traces connected nodes and reads settings. A valid bloom path alone cannot establish visible glow. Check complete image sequences, UDIM sets and linked resources separately.
- **Privacy.** The report contains file, scene, object and asset names. Review it before sharing. Use trusted local files only. The script performs no upload.

## Run the fixture suite

Use Python 3.11 or newer and Blender 4.5. The tests create temporary scenes from Blender’s factory startup file, check expected successes and failures and compare scene fingerprints. They need no project files or renders.

```sh
python -B test_lookdev.py --blender blender
```

The suite includes camera cuts, animated lenses, hidden lighting, missing texture tiles, nested compositor groups, disabled glow, invalid frame lists and report overwrite protection.
