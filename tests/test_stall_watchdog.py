"""Noise, duplicate frames, or optional UI failures must not hide a stall."""
import json
import time
from unittest import mock

import render_queue as app
from runtime_support import render_activity_signature, local_octane_connection_error
from test_core import Base, Harness, task, pump


class WatchdogTests(Base):
    def stalled(self):
        h = Harness()
        row = task(self.root, start=864, end=1200)
        row.update(status='渲染中', attempts=1, attempt_limit=3)
        h.current = row
        h.tasks = [row]
        h.proc = mock.Mock()
        h.proc.poll.return_value = None
        h.armed = True
        h.due = app.dt.datetime.now()
        h.stall.set('1')
        h.last_progress = h.last_log = h.last_activity = time.monotonic()-120
        h.launch_clock = time.monotonic()-121
        h.terminate_render = mock.Mock()
        return h, row

    def test_connection_noise_cannot_reset_watchdog(self):
        h, row = self.stalled()
        for text in ['198.51.100.59', 'Client connecting to localhost:50051',
                     'Octane Ocio Management Update Start',
                     'Octane Ocio Management Update End. Time cost: 0.00 secs']*50:
            h.events.put(('line', row['id'], text))
        h.tick()
        self.assertEqual(row['status'], '卡住處理中')
        h.terminate_render.assert_called_once_with(h.proc, row['id'])
        self.assertGreater(row['watchdog']['since_activity'], 119)
        self.assertLess(row['watchdog']['since_log'], 1)

    def test_duplicate_frame_does_not_count_as_new_progress(self):
        h, row = self.stalled()
        h.frames = {864}
        before = h.last_progress
        row['octane_connection_error'] = 'keep error'
        h.events.put(('line', row['id'], app.EVENT+json.dumps(dict(kind='frame', frame=864))))
        h.tick()
        self.assertEqual(h.last_progress, before)
        self.assertEqual(row['octane_connection_error'], 'keep error')
        h.terminate_render.assert_called_once()

    def test_new_frame_prevents_timeout(self):
        h, row = self.stalled()
        h.events.put(('line', row['id'], app.EVENT+json.dumps(dict(kind='frame', frame=864))))
        h.tick()
        h.terminate_render.assert_not_called()
        self.assertEqual(row['status'], '渲染中')
        self.assertLess(time.monotonic()-h.last_progress, 1)

    def test_new_render_progress_log_keeps_slow_frame_alive(self):
        h, row = self.stalled()
        h.events.put(('line', row['id'], 'Fra:864 | Rendering Sample 700 / 1000'))
        h.tick()
        h.terminate_render.assert_not_called()
        self.assertEqual(row['status'], '疑似卡住')

    def test_changing_timestamps_on_same_message_do_not_hide_stall(self):
        h, row = self.stalled()
        h.record_render_activity('00:01.000 render | Waiting for engine')
        h.last_activity = time.monotonic()-120
        h.events.put(('line', row['id'], '09:59.000 render | Waiting for engine'))
        h.tick()
        h.terminate_render.assert_called_once()

    def test_broken_progress_bar_and_bell_do_not_prevent_recovery(self):
        h, row = self.stalled()
        h.bar = mock.MagicMock()
        h.bar.__setitem__.side_effect = RuntimeError('destroyed progressbar')
        h.bell = mock.Mock(side_effect=RuntimeError('destroyed window'))
        h.tick()
        h.terminate_render.assert_called_once()
        self.assertTrue(h.stall_recovery)
        self.assertEqual(row['status'], '卡住處理中')

    def test_eta_failure_happens_after_monitoring(self):
        h, row = self.stalled()
        with mock.patch.object(app, 'estimated_remaining', side_effect=RuntimeError('ETA failure')):
            h.tick()
        h.terminate_render.assert_called_once()

    def test_silent_octane_stall_restarts_server_only_after_blender_exit(self):
        h, row = self.stalled()
        row['use_octane'] = True
        with mock.patch.object(app, 'restart_octane_server') as restart:
            h.tick()
            restart.assert_not_called()
            h.events.put(('exit', row['id'], -9))
            h.tick()
            self.assertIsNone(h.current)
            self.assertEqual(row['status'], '等待重試')
            self.assertTrue(row['octane_restart_needed'])
            self.assertTrue(row['stall_retry'])
            restart.assert_not_called()

    def test_manual_stop_takes_priority(self):
        h, row = self.stalled()
        h.stop_requested = True
        row['status'] = '停止中'
        h.tick()
        h.terminate_render.assert_not_called()
        self.assertEqual(row['status'], '停止中')

    def test_frame_commit_and_grpc_errors_are_recoverable(self):
        messages = [
            'Frame 865 could not be told apart from the previous frame on the Octane Server (its session has ended or the Server did not answer); the frame was not rendered.',
            'Failed to ensure all updates processed: failed to connect to all addresses; last error: UNKNOWN: ipv4:127.0.0.1:50051: tcp handshaker shutdown',
        ]
        for message in messages:
            self.assertTrue(local_octane_connection_error(message))
        self.assertFalse(local_octane_connection_error('Failed to send BatchUpdateRequest'))
        self.assertFalse(local_octane_connection_error('SystemError: GPU functions for drawing requires the gpu module to be initialized'))

    def test_silent_octane_stall_still_has_attempt_limit(self):
        h, row = self.stalled()
        row.update(use_octane=True, attempts=3)
        h.tick()
        h.events.put(('exit', row['id'], -9))
        h.tick()
        self.assertEqual(row['status'], '失敗')
        self.assertNotIn('octane_restart_needed', row)

    def test_raw_log_signatures_ignore_known_noise(self):
        self.assertIsNone(render_activity_signature('Client connecting to localhost:50051'))
        self.assertIsNone(render_activity_signature('198.51.100.59'))
        self.assertEqual(render_activity_signature('2026-11-23 18:42:58,194 - Octane - waiting'),
                         render_activity_signature('2026-11-23 19:52:58,194 - Octane - waiting'))

    def test_actual_noisy_stall_retries_and_keeps_completed_frame(self):
        import os
        if os.name == 'nt':
            self.skipTest('POSIX fixture executable')
        fake = self.root/'fake_blender'
        fake.write_text('''#!/usr/bin/env python3
import json,sys,time
from pathlib import Path
c=json.loads(sys.argv[sys.argv.index('--')+1]);out=Path(c['output']);out.mkdir(parents=True,exist_ok=True)
for f in range(c['start'],c['end']+1):
 p=out/('frame_%04d.png'%f);p.write_bytes(b'confirmed frame')
 print('BRQ_EVENT '+json.dumps(dict(kind='frame',frame=f,path=str(p))),flush=True)
 if out.name=='A' and c['start']==1:
  for _ in range(1000):
   print('Client connecting to localhost:50051',flush=True)
   time.sleep(.01)
print('BRQ_EVENT '+json.dumps(dict(kind='done')),flush=True)
''')
        fake.chmod(0o755)
        h = Harness()
        h.blender.set(str(fake))
        h.tasks = [task(self.root, 'A'), task(self.root, 'B')]
        h.armed = True
        h.due = app.dt.datetime.now()
        h.stall.set('0.003')
        with mock.patch.object(app, 'RETRY_DELAY_SECONDS', .01):
            pump(h, timeout=5)
        self.assertEqual([t['status'] for t in h.tasks], ['完成', '完成'])
        self.assertEqual(h.tasks[0]['attempts'], 2)
        self.assertEqual(h.tasks[0]['run_start'], 2)

