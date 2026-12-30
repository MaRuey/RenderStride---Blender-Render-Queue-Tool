# SPDX-License-Identifier: GPL-3.0-or-later
"""Runs only inside Blender. Emits machine-readable progress after each write."""
import json
import os
import sys
import time
import traceback
import bpy
import uuid
import zlib

PREFIX = 'BRQ_EVENT '
def emit(kind, **data):
    try:
        print(PREFIX + json.dumps(dict(kind=kind, **data), ensure_ascii=True), flush=True)
    except Exception:
        # Monitoring output must never cancel a successful render/write callback.
        pass

def completion(config, verified, count):
    path=config.get('completion_file')
    if not path:return
    temporary=path+'.tmp'
    try:
        with open(temporary,'w',encoding='utf-8') as stream:
            json.dump(dict(token=config.get('completion_token'),verified=verified,count=count,
                           start=int(config['start']),end=int(config['end'])),stream)
        os.replace(temporary,path)
    except Exception:
        try:os.unlink(temporary)
        except Exception:pass

def report_settings(scene, unavailable_engine=False):
    try:
        render = scene.render
        engine = render.engine
        samples = adaptive = None
        try:
            if engine == 'CYCLES':
                samples = scene.cycles.samples
                adaptive = scene.cycles.use_adaptive_sampling
            elif engine.startswith('BLENDER_EEVEE'):
                samples = scene.eevee.taa_render_samples
            elif 'octane' in engine.lower():
                octane = getattr(scene, 'octane', None)
                graph = getattr(octane, 'kernel_node_graph_property', None)
                tree = getattr(graph, 'node_tree', None)
                if tree is not None:
                    for node in tree.nodes:
                        if node.type != 'OUTPUT' and 'output' not in node.bl_idname.lower():
                            continue
                        for socket in node.inputs:
                            if socket.is_linked:
                                kernel = socket.links[0].from_node
                                for setting in kernel.inputs:
                                    if setting.name.lower().replace('.', '').strip() in {'max samples', 'maximum samples'}:
                                        if not setting.is_linked:
                                            samples = getattr(setting, 'default_value', None)
                                        break
                                break
                        if samples is not None:
                            break
                elif graph is None and octane is not None:
                    samples = getattr(octane, 'max_samples', None)
        except Exception:
            samples = adaptive = None
        emit('render_settings', engine=engine or '無法辨識', samples=samples,
             adaptive=adaptive, scene=scene.name, camera=scene.camera.name if scene.camera else '',
             width=render.resolution_x, height=render.resolution_y, scale=render.resolution_percentage,
             fps=render.fps / render.fps_base, start=scene.frame_start, end=scene.frame_end,
             step=scene.frame_step, format=render.image_settings.file_format,
             color_mode=render.image_settings.color_mode, output=render.filepath,
             transparent=render.film_transparent, border=render.use_border,
             layers='、'.join(layer.name for layer in scene.view_layers if layer.use),
             engine_unavailable=unavailable_engine and 'octane' not in engine.lower())
    except Exception:
        # Inspection is informational and must not change the render outcome.
        pass


class PreflightError(RuntimeError):
    pass


def png_intact(stream):
    if stream.read(8) != b'\x89PNG\r\n\x1a\n':
        return False
    has_data = False
    while True:
        header = stream.read(8)
        if len(header) != 8:
            return False
        size = int.from_bytes(header[:4], 'big')
        kind = header[4:]
        crc = zlib.crc32(kind)
        remaining = size
        while remaining:
            block = stream.read(min(remaining, 1024 * 1024))
            if not block:
                return False
            crc = zlib.crc32(block, crc)
            remaining -= len(block)
        if stream.read(4) != crc.to_bytes(4, 'big'):
            return False
        if kind == b'IDAT':
            has_data = True
        if kind == b'IEND':
            return size == 0 and has_data


def valid_image(path):
    # Permission and I/O errors must never be treated as corruption.
    with open(path, 'rb') as stream:
        if not stream.read(1):
            return False
        stream.seek(0)
        ext = os.path.splitext(path)[1].lower()
        if ext == '.png' and not png_intact(stream):
            return False
        if ext in ('.jpg', '.jpeg'):
            if os.fstat(stream.fileno()).st_size < 4:
                return False
            stream.seek(-2, 2)
            if stream.read() != b'\xff\xd9':
                return False
    try:
        image = bpy.data.images.load(path, check_existing=False)
    except RuntimeError as exc:
        raise PreflightError(f'Cannot verify image. Check or move this file: {path}') from exc
    try:
        if min(image.size) <= 0:
            raise PreflightError(f'Cannot decode image. Check or move this file: {path}')
        return True
    finally:
        bpy.data.images.remove(image)


def plan_frames(scene, config):
    mode = config.get('output_mode', 'protect')
    ranges, keep, replace = [], [], []
    last_scan = time.monotonic()
    for frame in range(scene.frame_start, scene.frame_end+1):
        if time.monotonic() - last_scan >= 2:
            emit('scan', frame=frame)
            last_scan = time.monotonic()
        path = scene.render.frame_path(frame=frame)
        if os.path.normcase(os.path.normpath(os.path.dirname(path))) != os.path.normcase(os.path.normpath(config['output'])):
            raise PreflightError(f'Unsafe output path: {path}')
        if os.path.lexists(path):
            if os.path.islink(path) or not os.path.isfile(path):
                raise PreflightError(f'Unsafe output path: {path}')
            if mode == 'repair' and valid_image(path):
                keep.append((frame, path))
                continue
            if mode not in ('repair', 'restart'):
                raise PreflightError(f'Output exists. Use Resume / repair or change the output folder: {path}')
            replace.append(path)
        if ranges and ranges[-1][1] == frame - 1:
            ranges[-1][1] = frame
        else:
            ranges.append([frame, frame])
    if replace and not config.get('overwrite_confirmed'):
        raise PreflightError('Overwrite confirmation required. Choose overwrite or a new output folder.')
    return ranges, keep


def main():
    args = sys.argv[sys.argv.index('--') + 1:]
    config = json.loads(args[0])
    scene = bpy.context.scene
    if config.get('mode') == 'thumbnail':
        image = bpy.data.images.load(config['source'], check_existing=False)
        try:
            w, h = image.size
            factor = min(1.0, 320 / max(w, 1), 220 / max(h, 1))
            image.scale(max(1, round(w * factor)), max(1, round(h * factor)))
            image.file_format = 'PNG'
            image.filepath_raw = config['thumbnail']
            if config['source'].lower().endswith('.exr'):
                image.save_render(config['thumbnail'], scene=scene)
            else:
                image.save()
        finally:
            bpy.data.images.remove(image)
        return
    if config.get('mode') == 'render_settings':
        report_settings(scene, config.get('use_octane') is True)
        return
    if config.get('mode') == 'inspect':
        emit('range', start=scene.frame_start, end=scene.frame_end, fps=scene.render.fps/scene.render.fps_base)
        return
    if config.get('use_octane') and 'octane' not in scene.render.engine.lower():
        raise PreflightError('Octane required. Check your licensed plugin and scene render engine.')
    if not scene.camera and not (scene.render.use_sequencer and scene.sequence_editor):
        raise PreflightError('No active camera. Set the scene camera and save the project.')
    if scene.render.use_multiview:
        raise PreflightError('Multiview needs separate output checks. Use a single view for this queue.')
    scene.frame_start = int(config['start'])
    scene.frame_end = int(config['end'])
    scene.frame_step = 1
    output = config['output']
    # Blender versions with path templates interpret braces even in directory names.
    if '{' in output or '}' in output:
        scene.render.filepath = os.path.join(output.replace('{','{{').replace('}','}}'), 'frame_####')
        resolved = os.path.dirname(scene.render.frame_path(frame=scene.frame_start))
        if os.path.normcase(os.path.normpath(resolved)) != os.path.normcase(os.path.normpath(output)):
            scene.render.filepath = os.path.join(output, 'frame_####')
    else:
        scene.render.filepath = os.path.join(output, 'frame_####')
    scene.render.use_file_extension = True
    # Image sequences allow exact per-frame completion and recovery.
    if scene.render.image_settings.file_format in {'FFMPEG', 'AVI_JPEG', 'AVI_RAW'}:
        raise PreflightError('Please save the blend file with PNG / JPEG / OpenEXR image output, not video.')
    scene.render.use_overwrite = config.get('overwrite_confirmed') is True
    scene.render.use_placeholder = False
    original = scene.frame_start, scene.frame_end
    ranges, kept = plan_frames(scene, config)
    written = {frame for frame, path in kept}
    for pos in range(0, len(kept), 20):
        emit('preserved', frames=kept[pos:pos+20])
    render_clock = time.monotonic()
    frame_clock = [None]
    def on_pre(s, *unused):
        frame_clock[0] = time.monotonic()
    bpy.app.handlers.render_pre.append(on_pre)
    def on_write(s, *unused):
        try:
            frame = int(s.frame_current)
            written.add(frame)
            try:path=s.render.frame_path(frame=frame)
            except Exception:path=''
            # Passive write notification only. No image/GPU/scene mutation.
            emit('frame', frame=frame, path=path, elapsed=time.monotonic()-render_clock,
                 render_seconds=(time.monotonic()-frame_clock[0]) if frame_clock[0] is not None else None)
        except Exception as exc:emit('monitor_warning',message=str(exc))
    try:bpy.app.handlers.render_write.append(on_write)
    except Exception as exc:emit('monitor_warning',message=str(exc))
    emit('ready', engine=scene.render.engine, total=scene.frame_end-scene.frame_start+1)
    report_settings(scene)
    try:
        for start, end in ranges:
            scene.frame_start, scene.frame_end = start, end
            result = bpy.ops.render.render(animation=True)
            if 'FINISHED' not in result:
                raise RuntimeError('Render was cancelled: ' + str(result))
        scene.frame_start, scene.frame_end = original
        expected = set(range(original[0], original[1]+1))
        verified=written==expected
        completion(config,verified,len(written))
        if not verified:emit('monitor_warning',message='Write callbacks incomplete; verify output files.')
        emit('done',count=len(written),verified=verified)
    finally:
        try:bpy.app.handlers.render_pre.remove(on_pre)
        except Exception:pass
        try:bpy.app.handlers.render_write.remove(on_write)
        except Exception:pass

try:
    main()
except Exception as exc:
    emit('error', message=str(exc), preflight=isinstance(exc, PreflightError))
    traceback.print_exc()
    raise
