"""Pausing must take precedence over automatic retry."""
import datetime as dt
import json
import time
import uuid
from unittest import mock

import render_queue as app
from test_core import Base, Harness, task, pump


class RetryPauseTests(Base):
    def waiting(self):
        h = Harness()
        first, second = task(self.root), task(self.root, 'B')
        first.update(status='等待重試', attempts=2, retry_at=time.time()+10,
                     resume=True, stall_retry=True, count=1, completed={'1': 'keep.png'})
        h.tasks = [first, second]
        h.armed = True
        h.due = dt.datetime.now()
        return h, first, second

    def test_waiting_retry_pause_stays_paused_after_deadline(self):
        h, first, second = self.waiting()
        h.stop(confirm=False)
        self.assertEqual(first['status'], '已暫停')
        self.assertTrue(h.user_paused)
        self.assertFalse(h.armed)
        self.assertEqual(first['retry_at'], 0)
        self.assertNotIn('stall_retry', first)
        self.assertEqual(first['attempts'], 2)
        self.assertEqual(first['completed'], {'1': 'keep.png'})
        with mock.patch.object(h, 'launch') as launch:
            h.tick()
            launch.assert_not_called()
        self.assertEqual(second['status'], '等待中')
        self.assertEqual(json.loads((app.DATA/'queue.json').read_text())['tasks'][0]['status'], '已暫停')

    def test_cancel_confirmation_keeps_retry(self):
        h, first, _ = self.waiting()
        h.ui_message = mock.Mock(return_value=False)
        h.stop()
        self.assertTrue(h.armed)
        self.assertFalse(h.user_paused)
        self.assertEqual(first['status'], '等待重試')

    def test_confirmation_cannot_stop_next_job(self):
        h, first, second = self.waiting()
        def confirm(*args, **kwargs):
            first['status'] = '完成'
            h.current = second
            h.proc = mock.Mock()
            return True
        h.ui_message = confirm
        h.terminate_render = mock.Mock()
        h.stop()
        h.terminate_render.assert_not_called()
        self.assertIs(h.current, second)
        self.assertFalse(h.stop_requested)
        self.assertFalse(h.armed)

    def test_confirmation_handles_retry_starting_while_dialog_open(self):
        h, first, _ = self.waiting()
        process = mock.Mock()
        def confirm(*args, **kwargs):
            h.current, h.proc = first, process
            first['status'] = '渲染中'
            return True
        h.ui_message = confirm
        h.terminate_render = mock.Mock()
        h.stop()
        h.terminate_render.assert_called_once_with(process, first['id'])
        self.assertTrue(h.stop_requested)
        self.assertFalse(h.armed)
        h.finish(9)
        self.assertEqual(first['status'], '已暫停')

    def test_pause_during_stall_recovery_does_not_rearm_retry(self):
        h, first, _ = self.waiting()
        h.current, h.proc = first, mock.Mock()
        h.stall_recovery = True
        first['status'] = '卡住處理中'
        h.terminate_render = mock.Mock()
        h.stop(confirm=False)
        h.finish(-9)
        self.assertEqual(first['status'], '已暫停')
        self.assertFalse(h.armed)
        self.assertEqual(first['attempts'], 2)

    def test_actual_retried_process_stops_and_next_job_does_not_start(self):
        import os
        if os.name == 'nt':
            self.skipTest('POSIX fixture executable')
        h, first, second = self.waiting()
        fake = self.root/'fake_blender'
        marker = self.root/'attempt'
        fake.write_text('#!/usr/bin/env python3\nfrom pathlib import Path\nimport time\np=Path('+repr(str(marker))+')\nif not p.exists():\n p.touch()\n raise SystemExit(9)\ntime.sleep(60)\n')
        fake.chmod(0o755)
        h.blender.set(str(fake))
        h.fail_stop.set(False)
        first.update(status='等待中', attempts=0, completed={}, count=0, resume=False)
        h.launch(first)
        deadline = time.monotonic()+5
        while h.current and time.monotonic()<deadline:
            h.tick()
            time.sleep(.01)
        self.assertEqual(first['status'], '等待重試')
        first['retry_at'] = 0
        h.tick()
        self.assertIs(h.current, first)
        self.assertEqual(first['attempts'], 2)
        process = h.proc
        try:
            h.stop(confirm=False)
            pump(h, timeout=5)
            self.assertIsNotNone(process.poll())
            self.assertEqual(first['status'], '已暫停')
            self.assertEqual(second['status'], '等待中')
            self.assertFalse(h.armed)
        finally:
            if process.poll() is None:
                process.kill()


