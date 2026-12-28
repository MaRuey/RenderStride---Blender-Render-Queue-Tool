"""Start RenderStride from the repository root."""
import runpy
import sys
from pathlib import Path

source = Path(__file__).resolve().parent / 'src'
sys.path.insert(0, str(source))
if __name__ == '__main__':
    runpy.run_path(str(source / 'render_queue.py'), run_name='__main__')
else:
    import importlib
    sys.modules[__name__] = importlib.import_module('src.render_queue')
