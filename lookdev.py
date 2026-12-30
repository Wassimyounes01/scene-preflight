"""Scene Preflight checks a saved Blender scene in background mode.
Use --python-exit-code 1 and provide a fresh JSON report path with --out.
"""
import argparse
from collections import Counter
import hashlib
import json
import math
from pathlib import Path
import sys

import bpy
from bpy_extras.object_utils import world_to_camera_view
from mathutils import Vector


def vector(values):
    return [round(float(v), 7) for v in values]


def socket_value(node, name):
    socket = node.inputs.get(name)
    if socket is None:
        return None
    if socket.is_linked:
        return "linked"
    value = socket.default_value
    return vector(value) if hasattr(value, "__iter__") or hasattr(value, "__len__") else value


def upstream(tree, output, channel):
    """Walk live socket paths, preserving which output of a group was selected."""
    if not tree:
        return
    pending = [(n.inputs[channel], ()) for n in tree.nodes
               if n.type == output and not n.mute and getattr(n, "is_active_output", True)
               and channel in n.inputs]
    seen = set()
    while pending:
        socket, stack = pending.pop()
        key = (socket.as_pointer(), tuple(n.as_pointer() for n in stack))
        if key in seen:
            continue
        seen.add(key)
        for link in socket.links:
            if not link.is_valid or link.is_muted:
                continue
            node, port = link.from_node, link.from_socket
            if node.mute:
                pending.extend((l.from_socket, stack) for l in node.internal_links if l.to_socket == port)
            elif node.type == 'GROUP' and node.node_tree:
                for dest in node.node_tree.nodes:
                    if dest.type == "GROUP_OUTPUT" and dest.is_active_output:
                        pending.extend((s, stack + (node,)) for s in dest.inputs if s.identifier == port.identifier)
            elif node.type == 'GROUP_INPUT' and stack:
                pending.extend((s, stack[:-1]) for s in stack[-1].inputs if s.identifier == port.identifier)
            else:
                yield node, port
                inputs = node.inputs
                if node.type == "MIX_RGB" and not inputs[0].is_linked:
                    # A disabled glow branch is common when comparing two grades.
                    if inputs[0].default_value == 0:
                        inputs = [inputs[1]]
                    elif inputs[0].default_value == 1 and node.blend_type == "MIX" and not node.use_alpha:
                        inputs = [inputs[2]]
                pending.extend((s, stack) for s in inputs if s.enabled and s.is_linked)


def bloom_nodes(scene):
    if not (scene.render.use_compositing and scene.use_nodes):
        return []
    rows = []
    for node, port in upstream(scene.node_tree, "COMPOSITE", "Image"):
        if node.type != 'GLARE' or node.glare_type not in ('FOG_GLOW', 'BLOOM'):
            continue
        values = {k.lower(): socket_value(node, k) for k in ("Threshold", "Strength", "Size")}
        # Blender 4.5's separate Highlights output contains no glow.
        enabled = (port.name in ('Image', 'Glare') and values['strength'] not in (None, 0)
                   and any(l.is_valid and not l.is_muted for l in node.inputs["Image"].links))
        rows.append(dict(name=node.name, kind=node.glare_type, output=port.name,
                         enabled=enabled, **values))
    return rows


def surface(material, warnings):
    row = dict(name=material.name, users=material.users, shaders=[], textures=[])
    if not material.use_nodes:
        row.update(metallic=material.metallic, roughness=material.roughness)
        return row
    for node, port in upstream(material.node_tree, 'OUTPUT_MATERIAL', 'Surface'):
        if node.type in ('TEX_IMAGE', 'TEX_ENVIRONMENT'):
            if node.image:
                row['textures'].append(dict(name=node.image.name, space=node.image.colorspace_settings.name))
            else:
                warnings.add(f"{material.name} has an unassigned texture at {node.name}")
        if port.type == "SHADER" and node.type != "REROUTE":
            values = {k: socket_value(node, k) for k in
                      ("Base Color", "Metallic", "Roughness", "IOR", "Transmission Weight",
                       "Coat Weight", "Emission Color", "Emission Strength", "Strength") if k in node.inputs}
            row['shaders'].append(dict(type=node.type, inputs=values))
    return row


def resources(warnings):
    for kind in ('images', 'fonts', 'sounds', 'movieclips', 'libraries', 'volumes', 'cache_files'):
        for item in getattr(bpy.data, kind, []):
            source = getattr(item, 'source', None)
            path = getattr(item, 'filepath', '')
            if source in ('GENERATED', 'VIEWER') or path == '<builtin>':
                continue
            packed = bool(getattr(item, 'packed_file', None) or getattr(item, 'packed_files', []))
            if source in ('SEQUENCE', 'TILED') or getattr(item, "is_sequence", False):
                warnings.add(f"Check the complete sequence or tile set for {item.name} separately")
            if packed:
                status = "packed"
            elif source == 'TILED' and any(p in path for p in ('<UDIM>', '<UVTILE>')):
                pattern = bpy.path.abspath(path, library=getattr(item, 'library', None))
                files = []
                for tile in item.tiles:
                    v, u = divmod(tile.number - 1001, 10)
                    files.append(Path(pattern.replace('<UDIM>', str(tile.number))
                                      .replace('<UVTILE>', f"u{u + 1}_v{v + 1}")))
                status = "external-tiles" if files and all(f.is_file() for f in files) else "missing"
            else:
                absolute = bpy.path.abspath(path, library=getattr(item, 'library', None))
                status = "external" if path and Path(absolute).is_file() else "missing"
            yield dict(kind=kind, name=item.name, status=status, source=source)


def renderable(scene):
    """Directly linked objects in at least one enabled render layer."""
    def visit(layer):
        if layer.exclude or layer.collection.hide_render:
            return
        yield from (o for o in layer.collection.objects if not o.hide_render)
        for child in layer.children:
            yield from visit(child)
    return {o.name: o for layer in scene.view_layers if layer.use for o in visit(layer.layer_collection)}


def light_info(obj):
    data = obj.data
    row = dict(name=obj.name, type=data.type, energy=data.energy, color=vector(data.color),
               exposure=getattr(data, 'exposure', 0.0), shadows=data.use_shadow,
               position=vector(obj.matrix_world.translation), nodeShading=data.use_nodes)
    if data.type == 'SUN':
        ray = obj.matrix_world.to_quaternion() @ Vector((0, 0, -1))
        row.update(direction=vector(ray), angleDegrees=math.degrees(data.angle))
    if data.type == 'AREA':
        row.update(shape=data.shape, size=data.size)
    if data.use_nodes:
        row["emissionStrength"] = [socket_value(n, "Strength") for n, _ in
                                   upstream(data.node_tree, "OUTPUT_LIGHT", "Surface") if n.type == 'EMISSION']
    row['enabled'] = bool(data.energy > 0 and max(data.color) > 0 and any(row.get('emissionStrength', [1])))
    return row


def camera_info(camera):
    data = camera.data
    dof = data.dof
    distance = dof.focus_distance
    if dof.focus_object:
        target = dof.focus_object.matrix_world
        if dof.focus_subtarget and dof.focus_object.type == 'ARMATURE':
            bone = dof.focus_object.pose.bones.get(dof.focus_subtarget)
            if bone:
                target = target @ bone.matrix
        delta = target.translation - camera.matrix_world.translation
        distance = abs(delta.dot(camera.matrix_world.to_quaternion() @ Vector((0, 0, -1))))
    return dict(name=camera.name, type=data.type, focalMm=data.lens, orthoScale=data.ortho_scale,
                sensor=[data.sensor_fit, data.sensor_width, data.sensor_height],
                shift=[data.shift_x, data.shift_y], near=data.clip_start, far=data.clip_end,
                pose=[vector(row) for row in camera.matrix_world],
                dof=dof.use_dof, fStop=dof.aperture_fstop, focusDistance=distance,
                focusOn=dof.focus_object.name if dof.focus_object else None)


def optical_state(camera):
    # Identical camera cuts, names and disabled focus settings are not movement.
    size = camera["orthoScale"] if camera["type"] == "ORTHO" else (camera["focalMm"], camera["sensor"])
    focus = (camera["fStop"], camera["focusDistance"]) if camera["dof"] else None
    return (camera["pose"], camera["type"], camera["shift"], size, focus)


def subject_box(scene, camera, obj):
    if camera.data.type not in ('PERSP', 'ORTHO') or obj.type not in ('MESH', 'FONT', 'CURVE', 'SURFACE'):
        raise ValueError("Use a bounded mesh, text or curve under a perspective or orthographic camera")
    pts = [world_to_camera_view(scene, camera, obj.matrix_world @ Vector(corner)) for corner in obj.bound_box]
    x, y, z = zip(*pts)
    outside = (max(x) < 0 or min(x) > 1 or max(y) < 0 or min(y) > 1
               or max(z) < camera.data.clip_start or min(z) > camera.data.clip_end)
    clipped = (min(x) < 0 or max(x) > 1 or min(y) < 0 or max(y) > 1
               or min(z) < camera.data.clip_start or max(z) > camera.data.clip_end)
    return dict(name=obj.name, normalizedLTRB=vector([min(x), 1 - max(y), max(x), 1 - min(y)]),
                depth=vector([min(z), max(z)]), outside=outside, cropped=clipped)


def sample_frames(scene, frames):
    count = scene.frame_end - scene.frame_start + 1
    if frames is not None:
        selected = [int(i) for i in frames.split(',')]
        if selected != sorted(set(selected)) or selected[0] < 0 or selected[-1] >= count:
            raise ValueError(f"Expected sorted, unique edit frames between 0 and {count - 1}")
        return selected
    cuts = sorted({0, count} | {m.frame - scene.frame_start for m in scene.timeline_markers
                               if m.camera and scene.frame_start < m.frame <= scene.frame_end})
    return sorted({i for a, b in zip(cuts, cuts[1:]) for i in (a, (a + b) // 2, b - 1)})


def inspect(scene, args):
    r = scene.render
    errors, warnings = set(), set()
    if any(o.is_instancer for o in scene.objects):
        warnings.add("Inspect instanced geometry, lights and materials separately from direct scene objects")
    with Path(bpy.data.filepath).open('rb') as file:
        digest = hashlib.file_digest(file, 'sha256').hexdigest()
    assets = list(resources(warnings))
    for asset in assets:
        if asset['status'] == 'missing':
            errors.add(f"Missing {asset['kind']} source for {asset['name']}")
    settings = scene.view_settings
    world = scene.world
    backgrounds = [socket_value(n, "Strength") for n, _ in upstream(world.node_tree, "OUTPUT_WORLD", "Surface")
                   if n.type == "BACKGROUND"] if world and world.use_nodes else []
    samples, first_pose, changed, seen_materials = [], {}, set(), set()
    first_camera = None
    camera_changed = False
    for offset in sample_frames(scene, args.frames):
        scene.frame_set(scene.frame_start + offset)
        dg = bpy.context.evaluated_depsgraph_get()
        objects = renderable(scene)
        lights = []
        for name, original in objects.items():
            obj = original.evaluated_get(dg)
            if obj.type == 'LIGHT':
                lights.append(light_info(obj))
            if obj.type in ('CAMERA', 'EMPTY', 'ARMATURE', 'LIGHT', 'SPEAKER'):
                continue
            seen_materials.update(slot.material for slot in original.material_slots if slot.material)
            pose = tuple(round(v, 6) for row in obj.matrix_world for v in row)
            if first_pose.setdefault(name, pose) != pose:
                changed.add(name)
        row = dict(frame=offset, blenderFrame=scene.frame_current, lights=lights,
                   exposure=settings.exposure, gamma=settings.gamma, bloom=bloom_nodes(scene))
        samples.append(row)
        if not scene.camera or scene.camera.type != "CAMERA":
            errors.add(f"No active camera at frame {offset}")
            continue
        camera = scene.camera.evaluated_get(dg)
        row['camera'] = camera_info(camera)
        state = optical_state(row['camera'])
        first_camera = first_camera or state
        camera_changed |= state != first_camera
        if args.subject:
            if args.subject not in objects:
                errors.add(f"Missing or hidden subject {args.subject} at frame {offset}")
                continue
            box = subject_box(scene, camera, objects[args.subject].evaluated_get(dg))
            row["subject"] = box
            if box["outside"]:
                errors.add(f"Subject outside camera at frame {offset}")
            elif box['cropped']:
                warnings.add(f"Subject bounds cross a frame or clipping plane at frame {offset}")

    materials = [surface(m, warnings) for m in sorted(seen_materials, key=lambda m: m.name)]
    if not seen_materials:
        warnings.add("No assigned materials found on direct render objects")
    if r.use_border or scene.frame_step != 1:
        warnings.add("Check render border and frame step against the delivery")
    width = r.resolution_x * r.resolution_percentage // 100
    height = r.resolution_y * r.resolution_percentage // 100
    if width < 1 or height < 1:
        errors.add("Empty output dimensions")
    facts = dict(
        cycles=r.engine == 'CYCLES',
        portrait=width * 16 == height * 9 and r.pixel_aspect_x == r.pixel_aspect_y and not r.use_border,
        packed=all(a['status'] == 'packed' for a in assets),
        sun=any(l['type'] == 'SUN' and l['enabled']
                for row in samples for l in row['lights']),
        bloom=any(g["enabled"] for row in samples for g in row["bloom"]),
        motion=bool(camera_changed or changed),
    )
    for criterion in args.expect.split(',') if args.expect else []:
        if criterion not in facts:
            raise ValueError("Unknown expectation " + criterion)
        if not facts[criterion]:
            errors.add(f"Unmet expectation {criterion}")
    quality = {}
    if r.engine == 'CYCLES':
        c = scene.cycles
        quality = dict(device=c.device, samples=c.samples, denoise=c.use_denoising,
                       noiseThreshold=c.adaptive_threshold if c.use_adaptive_sampling else None,
                       maxBounces=c.max_bounces)
    return dict(schema="blender-lookdev-v1", blender=bpy.app.version_string, scene=scene.name,
                file=Path(bpy.data.filepath).name, sha256=digest, facts=facts, passed=not errors,
                errors=sorted(errors), warnings=sorted(warnings), assets=assets,
                objects=Counter(o.type for o in scene.objects), materials=materials,
                color=dict(view=settings.view_transform, look=settings.look, world=world.name if world else None,
                           backgroundStrength=backgrounds),
                render=dict(engine=r.engine, quality=quality, width=width, height=height, percent=r.resolution_percentage,
                            fps=r.fps / r.fps_base, first=scene.frame_start, last=scene.frame_end,
                            step=scene.frame_step, motionBlur=r.use_motion_blur, shutter=r.motion_blur_shutter),
                motion=dict(cameraChanged=camera_changed, movedObjects=len(changed), examples=sorted(changed)[:12]),
                samples=samples)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--out', type=Path, required=True, help='New .json file in an existing directory')
    p.add_argument('--expect', default='', help='Choose any of cycles,portrait,packed,sun,bloom,motion')
    p.add_argument('--frames', help='Increasing comma-separated edit offsets from frame_start')
    p.add_argument('--subject', help='Project this object in all selected frames')
    if '--' not in sys.argv:
        raise ValueError("Insert -- between lookdev.py and the audit arguments")
    args = p.parse_args(sys.argv[sys.argv.index('--') + 1:])
    if not bpy.data.filepath or not bpy.app.background:
        raise ValueError("Open a saved local .blend in background mode")
    if args.out.suffix.lower() != '.json' or args.out.exists():
        raise ValueError("Choose a new .json path for this inspection")
    report = inspect(bpy.context.scene, args)
    payload = json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False)
    with args.out.open('x', encoding='utf-8', newline='\n') as f:
        f.write(payload + '\n')
    print("LOOKDEV", json.dumps(report['facts']), "samples", len(report['samples']),
          "warnings", len(report['warnings']), flush=True)
    if report['errors']:
        raise RuntimeError(" | ".join(report['errors'][:10]))


if __name__ == "__main__":
    main()
