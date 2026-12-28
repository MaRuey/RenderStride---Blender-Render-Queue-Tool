"""Stage and start RenderStride without a Windows console."""
import contextlib
import os
from pathlib import Path
import runpy
import shutil
import sys
import tempfile
import traceback
from queue_utils import APP_VERSION
from edition import NETWORK


FILES = ('edition.py','desktop.py','sequence_view.py','visuals.py','folder_import.py','task_popup.py','file_drop.py', 'blender_discovery.py', 'dashboard.py', 'render_queue.py', 'blender_worker.py', 'queue_utils.py', 'task_view.py', 'smooth_table.py', 'ui_text.py', 'locales.json',
         'instance_lock.py', 'runtime_support.py', 'windows_tray.py', 'logo.ico', 'mark.png', 'mark-dark.png')


if NETWORK:
    FILES += ('network_ui.py','control_ui.py','peer.py','wifi.py')

def launch():
    if sys.version_info < (3, 10):
        raise RuntimeError('Python 3.10 or newer with Tcl/Tk is required.')
    source = Path(__file__).resolve().parent
    runtime = Path(os.environ.get('LOCALAPPDATA', str(Path.home()))) / 'BlenderRenderQueuePersonal' / 'runtime'
    runtime.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='session_', dir=runtime) as directory:
        for name in FILES:
            shutil.copy2(source / name, directory)
        sys.path.insert(0, directory)
        sys.dont_write_bytecode = True
        app = Path(directory) / 'render_queue.py'
        sys.argv = [str(app)]
        runpy.run_path(str(app), run_name='__main__')


def main():
    data = Path(os.environ['LOCALAPPDATA']) / 'BlenderRenderQueuePersonal'
    data.mkdir(parents=True, exist_ok=True)
    log = data / ('launcher_' + os.environ.get('COMPUTERNAME', 'local') + '.log')
    with log.open('w', encoding='utf-8') as stream, contextlib.redirect_stdout(stream), contextlib.redirect_stderr(stream):
        try:
            print('RenderStride '+APP_VERSION+' launcher', flush=True)
            launch()
        except Exception:
            traceback.print_exc()
            return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())

