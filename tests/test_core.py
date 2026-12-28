import datetime as dt
import importlib.util
import json
import os
from pathlib import Path
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
import uuid
APP_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP_DIR))
import render_queue as app
from instance_lock import InstanceLock
class Var:

    def __init__(self, value=''):
        self.value = value

    def get(self):
        return self.value

    def set(self, value):
        self.value = value
class Log:

    def configure(self, **kw):
        pass

    def delete(self, *args):
        pass
class Harness(app.App):
    created = []

    def __init__(self):
        Harness.created.append(self)
        self.tasks = []
        self.received_dispatches = set()
        self.user_paused = False
        self.cancelled_dispatches = set()
        self.handled_controls = {}
        self.current = None
        self.proc = None
        self.armed = False
        self.adding_task = False
        self.editing_ids = set()
        self.preview_pending = set()
        self.stop_requested = False
        self.done_signal = False
        self.events = queue.Queue()
        self.frames = set()
        self.first_frame_clock = None
        self.launch_clock = self.last_progress = self.last_log = time.monotonic()
        self.blender = Var(shutil.which('blender') or 'blender')
        self.octane_server = Var()
        self.schedule = Var()
        self.stall = Var('10')
        self.fail_stop = Var(True)
        self.attempt_limit = Var('5')
        self.summary = Var()
        self.status = Var()
        self.log = Log()
        self.bar = {}
        self.history = []

    def refresh(self):
        pass

    def append_log(self, line):
        pass

    def after(self, *args):
        pass

    def bell(self):
        pass

    def capture_thumbnail(self, *args):
        pass

    def launch(self, task):
        self.history.append(('launch', task['name']))
        super().launch(task)

    def finish(self, code):
        self.history.append(('exit', self.current['name']))
        super().finish(code)
class Base(unittest.TestCase):

    def setUp(self):
        self.harness_start = len(Harness.created)
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.old_data = app.DATA
        app.DATA = self.root / 'local'

    def tearDown(self):
        for h in Harness.created[self.harness_start:]:
            if h.__dict__.get('checkpoint_saver'):
                h.checkpoint_saver.close()
        for worker in threading.enumerate():
            if worker.name == 'optional-render-log':
                worker.join(0.5)
        app.DATA = self.old_data
        self.temp.cleanup()
class CoreTests(Base):

    def test_export_import_runtime_reset(self):
        t = task(self.root, '中文')
        t.update(completed={'1': 'somewhere'}, status='渲染中', attempts=4, log='local.log')
        payload = app.task_file_payload([t, t])
        imported = app.tasks_from_payload(payload)
        self.assertEqual([i['name'] for i in imported], ['中文', '中文'])
        self.assertEqual(len({i['id'] for i in imported}), 2)
        self.assertTrue(all((i['status'] == '等待中' and (not i['completed']) for i in imported)))
        self.assertNotIn('log', payload['tasks'][0])

    def test_export_validation_atomic(self):
        p = app.task_file_payload([task(self.root), task(self.root, 'B')])
        p['tasks'][1]['start'] = True
        with self.assertRaises(ValueError):
            app.tasks_from_payload(p)

    def test_bad_frame_event_does_not_break_completion(self):
        h = Harness()
        t = task(self.root)
        h.tasks = [t]
        h.current = t
        for event in [dict(kind='frame', frame=[]), dict(kind='frame', frame=1), dict(kind='frame', frame=2), dict(kind='done')]:
            h.events.put(('line', t['id'], app.EVENT + json.dumps(event)))
        h.events.put(('exit', t['id'], 0))
        h.tick()
        self.assertEqual(t['status'], '完成')

    def test_windows_and_unc_paths(self):
        p = app.task_file_payload([task(self.root)])
        p['tasks'][0].update(blend='\\\\server\\jobs\\中文.blend', output='I:/Render/A')
        self.assertEqual(app.tasks_from_payload(p)[0]['output'], 'I:/Render/A')

    def test_malformed_progress_ignored(self):
        for value in ('[]', 'true', '"string"', '{oops'):
            self.assertIsNone(app.parse_event(app.EVENT + value))

    def test_legacy_resume_and_missing_file(self):
        f = self.root / 'one.png'
        f.write_bytes(b'good')
        log = self.root / 'old.log'
        log.write_text(app.EVENT + json.dumps(dict(kind='frame', frame=1, path=str(f))) + '\n')
        t = task(self.root)
        t['log'] = str(log)
        self.assertEqual(app.next_unfinished(t), 2)
        f.unlink()
        self.assertEqual(app.next_unfinished(t), 1)

    def test_requeue_does_not_pause_current(self):
        h = Harness()
        a = task(self.root)
        b = task(self.root, 'B')
        h.tasks = [a, b]
        h.current = a
        h.armed = True
        h.selected = lambda: b
        h.choose_resume = lambda *args: self.fail('unexpected modal')
        h.reset()
        self.assertTrue(h.armed)
        self.assertIs(h.current, a)
        self.assertEqual(b['status'], '等待中')
        h.restart_selected()
        self.assertFalse(b['resume'])
        self.assertTrue(h.armed)

    def test_safe_list_actions(self):
        h = Harness()
        a = task(self.root)
        b = task(self.root, 'B')
        c = task(self.root, 'C')
        h.tasks = [a, b, c]
        h.current = a
        h.armed = True
        h.selected = lambda: a

        def draft(task=None, initial=None):
            self.assertIsNot(initial, a)
            self.assertEqual(len(h.tasks), 3)
        h.dialog = draft
        h.duplicate()
        self.assertEqual(len(h.tasks), 3)
        h.edit()
        h.remove()
        self.assertIn(a, h.tasks)
        h.selected = lambda: b
        h.move(1)
        self.assertIs(h.tasks[-1], b)

        def editor(task=None, initial=None):
            self.assertIn(b['id'], h.editing_ids)
        h.dialog = editor
        h.edit()
        self.assertNotIn(b['id'], h.editing_ids)
        h.remove()
        self.assertNotIn(b, h.tasks)
        self.assertTrue(h.armed)

    def test_retry_limit_and_manual_pause(self):
        h = Harness()
        h.fail_stop.set(False)
        h.armed = True
        t = task(self.root)
        t.update(attempts=4, attempt_limit=5)
        h.failed_attempt(t, 'test')
        self.assertEqual(t['status'], '等待重試')
        t['attempts'] = 5
        h.failed_attempt(t, 'test')
        self.assertTrue(h.armed)
        self.assertFalse(h.user_paused)
        self.assertEqual(t['status'], '失敗')
        h = Harness()
        h.fail_stop.set(False)
        h.pause()
        h.failed_attempt(t, 'test')
        self.assertEqual(t['status'], '失敗')
        self.assertFalse(h.armed)

    @unittest.skipIf(os.name == 'nt', 'POSIX test executable fixture')
    def test_retry_cap_is_per_task_then_queue_stops(self):
        fake = self.root / 'fake_blender'
        fake.write_text('#!/usr/bin/env python3\nraise SystemExit(7)\n')
        fake.chmod(493)
        h = Harness()
        h.blender.set(str(fake))
        h.fail_stop.set(False)
        h.tasks = [task(self.root), task(self.root, 'B')]
        original = app.RETRY_DELAY_SECONDS
        app.RETRY_DELAY_SECONDS = 0.01
        try:
            h.start()
            pump(h)
        finally:
            app.RETRY_DELAY_SECONDS = original
        self.assertEqual(h.tasks[0]['attempts'], 5)
        self.assertEqual(h.tasks[0]['status'], '失敗')
        self.assertEqual(h.tasks[1]['attempts'], 5)
        self.assertEqual(h.tasks[1]['status'], '失敗')
        self.assertFalse(h.armed)
        self.assertFalse(h.user_paused)

    def test_single_instance(self):
        lock = InstanceLock(self.root / 'instance.lock')
        try:
            with self.assertRaises(RuntimeError):
                InstanceLock(self.root / 'instance.lock')
        finally:
            lock.close()
        InstanceLock(self.root / 'instance.lock').close()


def task(root, name='A', start=1, end=2):
    return dict(id=uuid.uuid4().hex, name=name, blend=str(root/'test.blend'), start=start, end=end,
                output=str(root/name), status='等待中')
def pump(h, timeout=30):
    deadline=time.monotonic()+timeout
    while (h.current or h.armed) and time.monotonic()<deadline:
        h.tick(); time.sleep(.01)
    if h.current: raise AssertionError('render did not finish: '+h.summary.get())
