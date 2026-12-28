"""Regression tests for disconnected Octane Server and deleted worker scripts."""
import base64
import datetime as dt
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import threading
import time
from unittest import mock

import render_queue as app
import runtime_support as runtime
from test_core import Base, Harness, task

ERROR = 'Octane Server is not valid: Cannot connect to Octane Server: localhost:50051'


class WorkerRecoveryTests(Base):
    def test_missing_and_corrupted_worker_restored_from_memory(self):
        row = task(self.root)
        with mock.patch.object(app, 'BASE', self.root/'removed-stage'):
            cmd = app.command('blender.exe', row)
            worker = Path(cmd[cmd.index('-P')+1])
            self.assertTrue(worker.is_relative_to(app.DATA))
            self.assertEqual(worker.read_bytes(), app.WORKER_SOURCE)
            worker.unlink()
            self.assertEqual(app.worker_script().read_bytes(), app.WORKER_SOURCE)
            worker.write_bytes(b'broken')
            self.assertEqual(app.worker_script().read_bytes(), app.WORKER_SOURCE)

    def test_launcher_uses_local_app_data_instead_of_temp(self):
        launcher = Path(app.__file__).resolve().parents[1]/'launch.pyw'
        scope = runpy.run_path(str(launcher))
        data = self.root/'local-data'
        def run(staged, **kwargs):
            path = Path(staged)
            self.assertTrue(path.is_relative_to(data/'BlenderRenderQueuePersonal/runtime'))
            self.assertTrue((path.parents[1]/'image'/'mark.png').is_file())
            self.assertTrue(path.with_name('blender_worker.py').is_file())
            self.assertEqual(path.with_name('blender_worker.py').read_bytes(), app.WORKER_SOURCE)
        with mock.patch.dict(os.environ, {'LOCALAPPDATA': str(data)}), \
                mock.patch.object(sys, 'path', list(sys.path)), \
                mock.patch.object(sys, 'argv', []), \
                mock.patch.object(sys, 'dont_write_bytecode', True), \
                mock.patch.object(runpy, 'run_path', side_effect=run) as call:
            scope['launch']()
            call.assert_called_once()


class ServerRecoveryTests(Base):
    def ready(self):
        h = Harness()
        row = task(self.root)
        row.update(use_octane=True, attempts=1, attempt_limit=3)
        h.tasks = [row]
        h.armed = True
        h.fail_stop.set(False)
        h.due = dt.datetime.now()
        return h, row

    def test_only_confirmed_local_connection_failure_marks_recovery(self):
        h, row = self.ready()
        h.failed_attempt(row, ERROR)
        self.assertTrue(row['octane_restart_needed'])
        self.assertEqual(row['status'], '等待重試')
        self.assertGreater(row['retry_at'], time.time()+29)
        for reason in ["Python file could not be opened", "Engine 'octane' not available", 'Cannot connect to Octane Server: 203.0.113.2:50051']:
            fresh = task(self.root)
            fresh['use_octane'] = True
            h.failed_attempt(fresh, reason)
            self.assertNotIn('octane_restart_needed', fresh)

    def test_failure_pause_and_attempt_limit_are_honored(self):
        h, row = self.ready()
        row['attempts'] = 3
        h.failed_attempt(row, ERROR)
        # Server-caused failures are refunded and bounded by their own limit.
        self.assertEqual(row['status'], '等待重試')
        self.assertEqual(row['attempts'], 2)
        self.assertTrue(row['octane_restart_needed'])
        row['octane_server_failures'] = app.OCTANE_SERVER_FAILURE_LIMIT
        h.failed_attempt(row, ERROR)
        self.assertEqual(row['status'], '失敗')
        h, row = self.ready()
        h.fail_stop.set(True)
        h.failed_attempt(row, ERROR)
        self.assertFalse(h.armed)
        self.assertNotIn('octane_restart_needed', row)

    def test_recovery_is_async_and_manual_pause_wins(self):
        h, row = self.ready()
        h.failed_attempt(row, ERROR)
        release = threading.Event()
        process = mock.Mock()
        def recover(*args):
            release.wait(2)
            return process, 'restored'
        with mock.patch.object(app, 'restart_octane_server', side_effect=recover):
            h.start_octane_recovery(row)
            self.assertIsNone(h.current)
            self.assertFalse(h.renderer_priority())
            h.stop(confirm=False)
            release.set()
            kind, token, data = h.events.get(timeout=3)
            self.assertEqual(kind, 'octane_recovery')
            h.events.put((kind, token, data))
            h.tick()
        self.assertEqual(row['status'], '已暫停')
        self.assertFalse(h.armed)
        self.assertTrue(h.user_paused)
        self.assertEqual(row['attempts'], 0)
        self.assertNotIn('octane_restart_needed', row)

    def test_success_keeps_cooldown_after_manual_start(self):
        h, row = self.ready()
        row.update(status='等待中', octane_restart_needed=True, octane_recovery_token='token')
        h.octane_recovery_pending = dict(task_id=row['id'], token='token')
        h.finish_octane_recovery('token', True, mock.Mock(), 'restored')
        self.assertEqual(row['status'], '等待重試')
        self.assertNotIn('octane_restart_needed', row)
        self.assertGreater(row['retry_at'], time.time()+4)
        h.launch = mock.Mock()
        h.octane_readiness = mock.Mock(return_value='')
        h.tick()
        h.launch.assert_not_called()

    def test_refused_recovery_after_manual_start_cannot_repeat_forever(self):
        h, row = self.ready()
        row.update(status='等待中', octane_restart_needed=True, octane_recovery_token='token')
        h.octane_recovery_pending = dict(task_id=row['id'], token='token')
        h.finish_octane_recovery('token', False, None, 'guard refused', permanent=True)
        self.assertEqual(row['status'], '失敗')
        self.assertNotIn('octane_restart_needed', row)

    def test_failed_recovery_does_not_loop_and_next_job_can_run(self):
        h, row = self.ready()
        h.failed_attempt(row, ERROR)
        row['octane_recovery_token'] = 'token'
        h.octane_recovery_pending = dict(task_id=row['id'], token='token')
        h.finish_octane_recovery('token', False, None, 'Another Blender is running', permanent=True)
        self.assertEqual(row['status'], '失敗')
        self.assertNotIn('octane_restart_needed', row)
        other = task(self.root, 'B')
        h.tasks.append(other)
        h.launch = mock.Mock()
        h.tick()
        h.launch.assert_called_once_with(other)

    def test_no_restart_while_own_renderer_active(self):
        h, row = self.ready()
        h.current = row
        with mock.patch.object(app, 'restart_octane_server') as restart:
            h.start_octane_recovery(row)
            restart.assert_not_called()

    def test_real_retry_resumes_next_frame_after_server_recovery(self):
        if os.name == 'nt':
            self.skipTest('POSIX fixture executable')
        h, row = self.ready()
        marker = self.root/'failed-once'
        fake = self.root/'fake_blender'
        fake.write_text('''#!/usr/bin/env python3
import json,sys
from pathlib import Path
c=json.loads(sys.argv[sys.argv.index('--')+1]);out=Path(c['output']);out.mkdir(parents=True,exist_ok=True)
marker=Path('''+repr(str(marker))+''')
for f in range(c['start'],c['end']+1):
 p=out/('frame_%04d.png'%f);p.write_bytes(b'confirmed frame')
 print('BRQ_EVENT '+json.dumps(dict(kind='frame',frame=f,path=str(p))),flush=True)
 if not marker.exists():
  marker.touch()
  print('BRQ_EVENT '+json.dumps(dict(kind='error',message='''+repr(ERROR)+''')),flush=True)
  raise SystemExit(10)
print('BRQ_EVENT '+json.dumps(dict(kind='done')),flush=True)
''')
        fake.chmod(0o755)
        h.blender.set(str(fake))
        row['attempts'] = 0
        h.launch(row)
        deadline = time.monotonic()+5
        while h.current and time.monotonic()<deadline:
            h.tick()
            time.sleep(.01)
        self.assertTrue(row['octane_restart_needed'])
        output = self.root/'A/frame_0001.png'
        before = output.stat().st_mtime_ns
        row['retry_at'] = 0
        h.octane_readiness = mock.Mock(return_value='')
        with mock.patch.object(app, 'restart_octane_server', return_value=(mock.Mock(), 'restored')) as restart:
            deadline = time.monotonic()+5
            while (h.current or h.armed) and time.monotonic()<deadline:
                row['retry_at'] = 0
                h.tick()
                time.sleep(.01)
            restart.assert_called_once()
        self.assertEqual(row['status'], '完成')
        self.assertEqual(row['attempts'], 1)  # Server-caused failures do not consume a render attempt.
        self.assertEqual(row['run_start'], 2)
        self.assertEqual(output.stat().st_mtime_ns, before)
        self.assertEqual(len(row['octane_recovery_history']), 1)

    def test_other_blender_windows_do_not_block_restart(self):
        exe = self.root/'OctaneServer.exe'
        exe.touch()
        process = mock.Mock()
        process.poll.return_value = None
        with mock.patch('sys.platform', 'win32'), \
                mock.patch.object(subprocess, 'CREATE_NO_WINDOW', 0, create=True), \
                mock.patch.object(runtime, 'windows_process_running', side_effect=lambda name:name.lower()=='blender.exe') as running, \
                mock.patch.object(subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, '')), \
                mock.patch.object(runtime, 'launch_octane_server', return_value=(process, 'started')), \
                mock.patch('socket.create_connection'):
            self.assertIs(runtime.restart_octane_server(str(exe), 'blender.exe')[0], process)
            running.assert_called_once_with('OctaneServer.exe')

    def test_invalid_server_path_is_permanent_error(self):
        with mock.patch('sys.platform', 'win32'), self.assertRaises(runtime.PermanentRecoveryError):
            runtime.restart_octane_server(str(self.root/'missing.exe'), 'blender.exe')

    def test_recovery_failure_retries_with_backoff_then_gives_up(self):
        h, row = self.ready()
        for count in range(1, app.OCTANE_RECOVERY_RETRIES+1):
            row.update(status='等待重試', octane_restart_needed=True, octane_recovery_token='t')
            h.octane_recovery_pending = dict(task_id=row['id'], token='t')
            h.finish_octane_recovery('t', False, None, 'port closed')
            if count < app.OCTANE_RECOVERY_RETRIES:
                self.assertEqual(row['status'], '等待重試')
                self.assertTrue(row['octane_restart_needed'])
                self.assertGreater(row['retry_at'], time.time()+25)
        self.assertEqual(row['status'], '失敗')

    def test_abnormal_exit_checks_server_first(self):
        h, row = self.ready()
        h.failed_attempt(row, 'Blender exit code 3221225477')
        self.assertEqual(row['status'], '等待重試')
        self.assertTrue(row['octane_verify_needed'])
        self.assertNotIn('octane_restart_needed', row)
        row['octane_verify_needed'] = True
        h.finish_octane_verify(row['id'], 'ok')
        self.assertEqual((row['status'], row['attempts'], row['retry_at']), ('等待重試', 1, 0))
        row['octane_verify_needed'] = True
        h.finish_octane_verify(row['id'], 'process_missing')
        self.assertTrue(row['octane_restart_needed'])
        self.assertEqual(row['attempts'], 0)

    def test_verify_ok_at_attempt_limit_fails(self):
        h, row = self.ready()
        row['attempts'] = 3
        h.failed_attempt(row, 'crash')
        h.finish_octane_verify(row['id'], 'ok')
        self.assertEqual(row['status'], '失敗')

    def test_silent_render_with_dead_server_is_stopped_and_recovered(self):
        h, row = self.ready()
        h.current, h.proc = row, mock.Mock()
        h.proc.poll.return_value = None
        h.render_event_key = (row['id'], 'k')
        h.terminate_render = mock.Mock()
        h.octane_watch = dict(key=h.render_event_key, pending=True)
        h.finish_octane_watch('ok')
        h.terminate_render.assert_not_called()
        h.octane_watch['pending'] = True
        h.finish_octane_watch('port_down')
        h.terminate_render.assert_called_once()
        self.assertTrue(h.stall_recovery)
        h.finish(-9)
        self.assertEqual(row['status'], '等待重試')
        self.assertTrue(row['octane_restart_needed'])
        self.assertEqual(row['attempts'], 0)

    def test_probe_only_runs_after_silence(self):
        h, row = self.ready()
        h.render_event_key = (row['id'], 'k')
        with mock.patch.object(app, 'octane_server_state', return_value='ok') as state:
            h.check_octane_during_render(row, 180, 10, time.monotonic())
            h.events.get_nowait() if False else None
            state.assert_not_called()
            h.check_octane_during_render(row, 180, 200, time.monotonic())
            self.assertEqual(h.events.get(timeout=3)[2], 'ok')
            h.octane_watch['pending'] = False
            h.check_octane_during_render(row, 180, 200, time.monotonic())  # inside the 30 s interval
            self.assertTrue(h.events.empty())

    def test_missing_server_is_started_automatically(self):
        h, row = self.ready()
        exe = self.root/'OctaneServer.exe'
        exe.touch()
        h.octane_server.set(str(exe))
        process = mock.Mock()
        with mock.patch.object(app, 'launch_octane_server', return_value=(process, 'ok')), \
                mock.patch.object(app, 'wait_octane_port', return_value=True):
            self.assertTrue(h.auto_launch_octane())
            kind, key, data = h.events.get(timeout=3)
            self.assertEqual((kind, data[0]), ('octane_launch', process))
        h.octane_server.set('')
        h.octane_launch_pending = None
        self.assertFalse(h.auto_launch_octane())

    def test_windows_restart_checks_full_path_and_waits_for_port(self):
        exe = self.root/"Server's folder"/'OctaneServer.exe'
        exe.parent.mkdir()
        exe.touch()
        process = mock.Mock()
        process.poll.return_value = None
        with mock.patch('sys.platform', 'win32'), \
                mock.patch.object(subprocess, 'CREATE_NO_WINDOW', 0, create=True), \
                mock.patch.object(runtime, 'windows_process_running', return_value=False), \
                mock.patch.object(subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, '')) as run, \
                mock.patch.object(runtime, 'launch_octane_server', return_value=(process, 'started')) as launch, \
                mock.patch('socket.create_connection') as connection:
            actual, message = runtime.restart_octane_server(str(exe), 'blender.exe')
            self.assertIs(actual, process)
            connection.assert_called_once_with(('localhost', 50051), timeout=1)
            run.assert_not_called()
            launch.assert_called_once_with(str(exe))

    def test_windows_guard_failure_never_launches_server(self):
        exe = self.root/'OctaneServer.exe'
        exe.touch()
        with mock.patch('sys.platform', 'win32'), \
                mock.patch.object(subprocess, 'CREATE_NO_WINDOW', 0, create=True), \
                mock.patch.object(runtime, 'windows_process_running', return_value=True), \
                mock.patch.object(subprocess, 'run', return_value=subprocess.CompletedProcess([], 1, '', 'guard refused')), \
                mock.patch.object(runtime, 'launch_octane_server') as launch:
            with self.assertRaises(RuntimeError):
                runtime.restart_octane_server(str(exe), 'blender.exe')
            launch.assert_not_called()


class StaleLabelTests(Base):
    def test_launch_clears_stale_octane_not_running_labels(self):
        h = Harness()
        a, b = task(self.root, 'A'), task(self.root, 'B')
        a['use_octane'] = b['use_octane'] = True
        b['octane_wait'] = 'Octane 未開啟'
        h.tasks = [a, b]
        h.blender.set('missing-blender')
        h.launch(a)
        self.assertNotIn('octane_wait', b)
