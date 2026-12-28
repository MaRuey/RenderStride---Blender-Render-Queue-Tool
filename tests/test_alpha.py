import json,unittest,tempfile,subprocess,shutil
from pathlib import Path
from unittest.mock import Mock
import render_queue as app
from desktop import repair

class Alpha(unittest.TestCase):
    def test_missing_preview(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'frame_0001.png'
            path.write_bytes(b'fixture')
            obj=Mock(current=None,armed=False,range_inspecting=False,preview_active=False,preview_pending=set(),preview_finished=set(),thumbnails={})
            obj.tasks=[dict(id="1",status="完成",completed={"1":str(path)})]
            repair(obj)
            obj.capture_thumbnail.assert_called_once_with(obj.tasks[0],str(path))
            self.assertTrue(obj.tasks[0]['thumbnail'].endswith('.png'))

    @unittest.skipUnless(shutil.which('blender'),'requires Blender')
    def test_unsupported_engine_wont_render(self):
        with tempfile.TemporaryDirectory() as out:
            cfg={'start':1,'end':1,'output':out,'use_octane':True}
            proc=subprocess.run(['blender','-b','--factory-startup','--python-exit-code','10','-P',str(app.BASE/'blender_worker.py'),'--',json.dumps(cfg)],capture_output=True,timeout=50)
            self.assertEqual(proc.returncode,10)
            self.assertIn(b'Octane required',proc.stdout+proc.stderr)
            self.assertFalse(list(Path(out).glob('frame_*')))
