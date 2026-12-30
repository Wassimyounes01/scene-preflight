"""Check Scene Preflight on disposable Blender scenes without rendering."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory


HERE = Path(__file__).resolve().parent


def make_scenes(folder):
    import bpy

    if not bpy.app.background or bpy.data.filepath or any(folder.iterdir()):
        raise ValueError("Use a factory background session and an empty temporary folder")
    s = bpy.context.scene
    s.render.engine = 'CYCLES'
    s.cycles.device = 'CPU'
    s.render.resolution_x, s.render.resolution_y = 1080, 1920
    s.render.resolution_percentage = 100
    s.frame_start, s.frame_end = 1, 12
    s.view_settings.exposure = -0.5
    camera = s.camera
    camera.data.dof.use_dof = True
    camera.data.dof.focus_object = s.objects['Cube']
    for frame, focal in ((1, 35), (6, 48)):
        camera.data.lens = focal
        camera.data.keyframe_insert('lens', frame=frame)
    alternate = camera.copy()
    alternate.data = camera.data.copy()
    s.collection.objects.link(alternate)
    s.timeline_markers.new('A', frame=1).camera = camera
    s.timeline_markers.new('B', frame=7).camera = alternate
    cube = s.objects['Cube']
    tex = bpy.data.images.new('Source', width=8, height=8)
    source = folder / 'proof.png'
    tex.filepath_raw = str(source)
    tex.file_format = 'PNG'
    tex.save()
    image = bpy.data.images.load(str(source))
    bpy.data.images.remove(tex)
    graph = cube.active_material.node_tree
    node = graph.nodes.new('ShaderNodeTexImage')
    node.image = image
    graph.links.new(node.outputs['Color'], graph.nodes.get('Principled BSDF').inputs['Base Color'])
    sun = s.objects['Light']
    sun.data.type = 'SUN'
    sun.data.energy = 2.25
    s.use_nodes = True
    tree = s.node_tree
    glow = tree.nodes.new('CompositorNodeGlare')
    glow.glare_type = 'FOG_GLOW'
    glow.inputs['Strength'].default_value = 0.4
    glow.inputs['Threshold'].default_value = 1.25
    layers = next(n for n in tree.nodes if n.type == 'R_LAYERS')
    output = next(n for n in tree.nodes if n.type == 'COMPOSITE')
    tree.links.new(layers.outputs["Image"], glow.inputs["Image"])
    tree.links.new(glow.outputs["Image"], output.inputs["Image"])

    def save(name):
        s.frame_set(1)
        bpy.ops.wm.save_as_mainfile(filepath=str(folder / (name + '.blend')), relative_remap=True)

    save('external')
    image.pack()
    save('packed')
    tiles = bpy.data.images.new('Missing UDIM', width=8, height=8, tiled=True)
    tiles.use_fake_user = True
    tiles.filepath = str(folder / 'map.<UDIM>.png')
    tiles.tiles.new(1002)
    save('tiles')
    bpy.data.images.remove(tiles)
    group = bpy.data.node_groups.new('Lens', 'CompositorNodeTree')
    for direction in ('INPUT', 'OUTPUT'):
        group.interface.new_socket(name='Image', in_out=direction, socket_type='NodeSocketColor')
    start = group.nodes.new('NodeGroupInput')
    end = group.nodes.new('NodeGroupOutput')
    inside = group.nodes.new('CompositorNodeGlare')
    inside.glare_type = 'BLOOM'
    group.links.new(start.outputs[0], inside.inputs['Image'])
    group.links.new(inside.outputs['Image'], end.inputs[0])
    optical = tree.nodes.new('CompositorNodeGroup')
    optical.node_tree = group
    tree.links.new(layers.outputs['Image'], optical.inputs[0])
    tree.links.new(optical.outputs[0], output.inputs['Image'])
    save('nested')
    tree.nodes.remove(optical)
    tree.links.new(glow.outputs["Image"], output.inputs["Image"])
    glow.glare_type = "BLOOM"
    glow.inputs['Strength'].default_value = 0
    save('zero')
    glow.inputs['Strength'].default_value = 0.4
    tree.links.new(glow.outputs["Highlights"], output.inputs["Image"])
    save('highlights')
    tree.links.new(glow.outputs["Image"], output.inputs["Image"])
    glow.mute = True
    save('muted')
    glow.mute = False
    mix = tree.nodes.new("CompositorNodeMixRGB")
    tree.links.new(layers.outputs['Image'], mix.inputs[1])
    tree.links.new(glow.outputs['Image'], mix.inputs[2])
    tree.links.new(mix.outputs['Image'], output.inputs['Image'])
    mix.inputs[0].default_value = 0
    save("bypass")
    mix.inputs[0].default_value = 0.25
    sun.data.use_nodes = True
    emission = next(n for n in sun.data.node_tree.nodes if n.type == 'EMISSION')
    emission.inputs['Strength'].default_value = 0
    camera.data.animation_data_clear()
    alternate.data = camera.data
    save('identical')
    emission.inputs['Strength'].default_value = 1.5
    cube.keyframe_insert("location", frame=1)
    cube.location.x = 0.2
    cube.keyframe_insert("location", frame=12)
    save('move')
    cube.animation_data_clear()
    tree.links.new(layers.outputs["Image"], output.inputs["Image"])
    viewer = next(n for n in tree.nodes if n.type == 'VIEWER')
    tree.links.new(glow.outputs["Image"], viewer.inputs["Image"])
    sun.hide_render = True
    s.render.use_border = True
    s.timeline_markers.clear()
    s.camera = camera
    cube.location.x = 200
    save("invalid")
    s.camera = None
    save("no-camera")


def run_tests(exe):
    if not __debug__:
        raise ValueError("Enable Python assertions when running this test suite")
    base = [exe, '--background', '--factory-startup', '--disable-autoexec', '--threads', '2']

    def run(command, ok):
        result = subprocess.run(command, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=90)
        if (result.returncode == 0) != ok:
            raise AssertionError(result.stdout + result.stderr)

    with TemporaryDirectory(prefix="Scene preflight ") as d:
        folder = Path(d)
        run(base + ['--python-exit-code', '1', '--python', str(Path(__file__).resolve()),
                    '--', '--make', d], True)
        audit = ['--python-exit-code', '1', '--python', str(HERE / 'lookdev.py'), '--']

        def check(scene, label, *options, ok):
            blend = folder / (scene + '.blend')
            path = folder / (label + '.json')
            digest = hashlib.sha256(blend.read_bytes()).hexdigest()
            run(base + [str(blend)] + audit + ['--out', str(path), *options], ok)
            report = json.loads(path.read_text(encoding='utf-8'))
            assert report['passed'] == ok, report['errors']
            assert report['sha256'] == digest == hashlib.sha256(blend.read_bytes()).hexdigest()
            return report

        all_checks = ['--expect', 'cycles,portrait,packed,sun,bloom,motion', '--subject', 'Cube']
        r = check('external', 'prepack', '--expect', 'packed', ok=False)
        assert r['errors'] == ['Unmet expectation packed'] and r['assets'][0]['status'] == 'external'
        (folder / 'proof.png').unlink()
        r = check('external', 'missing', ok=False)
        assert any(err.startswith('Missing images') for err in r['errors'])
        r = check('tiles', 'tiles', ok=False)
        assert any('Missing UDIM' in err for err in r['errors'])
        print('PASS  external resource, missing resource and missing UDIM tiles distinguished')
        r = check('packed', 'good', *all_checks, ok=True)
        assert all(r['facts'].values()) and r['assets'][0]['status'] == 'packed'
        assert [s['frame'] for s in r['samples']] == [0, 3, 5, 6, 9, 11]
        assert r['samples'][0]['camera']['name'] != r['samples'][3]['camera']['name']
        assert r['samples'][0]['camera']['focalMm'] != r['samples'][2]['camera']['focalMm']
        assert r['samples'][0]['bloom'][0]['threshold'] == 1.25
        assert r['samples'][0]['lights'][0]['energy'] == 2.25
        assert r['samples'][0]['exposure'] == -0.5
        assert r['materials'][0]['textures'][0]['name'] == 'proof.png'
        assert r['materials'][0]['shaders'][0]['inputs']['Base Color'] == 'linked'
        assert not r['samples'][0]['subject']['outside']
        print('PASS  packed media, projected subject, camera cuts, lens, lighting, exposure, materials and glow')
        r = check('nested', 'nested', *all_checks, ok=True)
        assert r['samples'][0]['bloom'][0]['kind'] == 'BLOOM'
        print('PASS  active nested bloom found')
        r = check('packed', 'custom', *all_checks, '--frames', '0,5', ok=True)
        assert [s['blenderFrame'] for s in r['samples']] == [1, 6]
        assert r['motion']['cameraChanged'] and r['motion']['movedObjects'] == 0
        print('PASS  explicit frame mapping and lens-only movement')
        for name in ('zero', 'highlights', 'muted', 'bypass'):
            r = check(name, name, '--expect', 'bloom', ok=False)
            assert r['errors'] == ['Unmet expectation bloom']
        print('PASS  zero strength, highlights-only, muted and bypassed nodes rejected')
        r = check('identical', 'identical', *all_checks, ok=False)
        assert r['errors'] == ['Unmet expectation motion', 'Unmet expectation sun']
        assert r['facts']['bloom'] and r['samples'][0]['camera']['focusOn'] == 'Cube'
        r = check('move', 'move', *all_checks, ok=True)
        assert r['motion']['examples'] == ['Cube'] and r['samples'][0]['lights'][0]['emissionStrength'] == [1.5]
        print('PASS  identical cuts and zero-emission Sun rejected, moving object and node-lit Sun detected')
        r = check('invalid', 'bad', *all_checks, ok=False)
        for key in ('portrait', 'sun', 'motion', 'bloom'):
            assert 'Unmet expectation ' + key in r['errors'], r
        assert r['samples'][0]['subject']['outside']
        print('PASS  crop, hidden Sun, static shot, disconnected glow and offscreen subject rejected')
        r = check('no-camera', 'nocam', ok=False)
        assert any(err.startswith('No active camera') for err in r['errors'])
        print('PASS  missing camera rejected')
        r = check('packed', 'no-subject', '--subject', 'Absent', ok=False)
        assert all('Missing or hidden subject' in err for err in r['errors']) and r['errors']
        print('PASS  absent subject rejected')
        report = folder / 'good.json'
        before = report.read_bytes()
        run(base + [str(folder / 'packed.blend')] + audit + ['--out', str(report)], False)
        assert before == report.read_bytes()
        for i, option in enumerate((['--frames', '12'], ['--frames', '0,0'],
                                    ['--frames', '6,2'], ['--expect', 'unknown'])):
            bad = folder / f'invalid-{i}.json'
            run(base + [str(folder / 'packed.blend')] + audit + [*option, '--out', str(bad)], False)
            assert not bad.exists()
        print('PASS  original scenes and report unchanged, invalid frames and unknown checks rejected')


if __name__ == '__main__':
    if '--make' in sys.argv:
        make_scenes(Path(sys.argv[sys.argv.index('--make') + 1]))
    else:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument('--blender', required=True)
        run_tests(parser.parse_args().blender)
