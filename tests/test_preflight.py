import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import preflight

ROOT = Path(__file__).resolve().parents[1]


class PreflightTests(unittest.TestCase):
    def test_conflicts(self):
        rows = [dict(name=str(i), id=i, output=str(ROOT), status='等待中',
                     start=i*5, end=i*5+5, skipped=i==2) for i in range(4)]
        self.assertEqual(set(preflight.conflicts(rows)), {0, 1})

    def test_space(self):
        with tempfile.TemporaryDirectory() as folder:
            scene = Path(folder, 'example.blend')
            scene.touch()
            with patch('preflight.shutil.disk_usage') as usage:
                usage.return_value.free = 10
                with self.assertRaisesRegex(ValueError, '1 MiB'):
                    preflight.inspect_paths(dict(blend=scene, output=folder, start=1, end=5))

    @unittest.skipUnless(shutil.which('blender') and (ROOT/'DemoScenes/01_Azure_Suzanne.blend').exists(), 'Needs Blender and demo')
    def test_sparse_repair(self):
        with tempfile.TemporaryDirectory(dir=ROOT, prefix='rs-{shot}-') as folder:
            def run(mode, confirmed=False):
                result = subprocess.run([shutil.which('blender'), '--factory-startup', '-t', '2',
                    '--disable-autoexec', '-b', str(ROOT/'DemoScenes/01_Azure_Suzanne.blend'),
                    '--python-exit-code', '10', '-P', str(ROOT/'src/blender_worker.py'), '--',
                    json.dumps(dict(start=1, end=5, output=folder, output_mode=mode,overwrite_confirmed=confirmed))],
                    capture_output=True, timeout=120)
                events = [json.loads(line[10:]) for line in result.stdout.splitlines() if line.startswith(b'BRQ_EVENT ')]
                self.assertTrue(events, result.stdout[-500:])
                return events[-1]
            self.assertTrue(run('protect').get('verified'))
            frames = sorted(Path(folder).glob('frame_*'))
            self.assertEqual(len(frames), 5)
            def good():
                return [(f.stat().st_mtime_ns, f.read_bytes()) for f in frames[::2]]
            before = good()
            self.assertTrue(run('protect')['preflight'])
            frames[1].unlink()
            frames[3].write_bytes(b'broken')
            self.assertTrue(run('repair').get('preflight'))
            self.assertTrue(run('repair',True).get('verified'))
            self.assertFalse(list(Path(folder).glob('.rs-backup-*')))
            self.assertTrue(all(f.stat().st_size > 6 for f in frames))
            self.assertTrue(run('repair').get('verified'))
            self.assertEqual(before, good())
