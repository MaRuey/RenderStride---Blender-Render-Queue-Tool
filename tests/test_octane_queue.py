'Regression coverage for Octane preflight and mixed render queues.'
import subprocess
import uuid
import time
from unittest import mock
import render_queue as app
import runtime_support
from test_core import Base, Harness, Var, task
class OctaneQueueTests(Base):

    def prompt(self, h, task):
        h.octane_prompt = dict(task_id=task['id'], deadline=time.monotonic() + 30, launching=False, window=mock.Mock(), countdown=Var(), message=Var(), open_button=mock.Mock())
        return h.octane_prompt

    def test_prompt_does_not_block_other_jobs_and_timeout_skips_only_target(self):
        h = Harness()
        first, second = (task(self.root), task(self.root, 'B'))
        first['use_octane'] = True
        h.tasks = [first, second]
        h.armed = True
        h.due = app.dt.datetime.now()
        h.octane_readiness = mock.Mock(return_value='Octane 未開啟')
        h.show_octane_prompt = lambda t: self.prompt(h, t)
        h.launch = mock.Mock()
        h.tick()
        h.launch.assert_called_once_with(second)
        prompt = h.octane_prompt
        prompt['deadline'] = time.monotonic() - 1
        h.current = second
        h.update_octane_prompt()
        self.assertTrue(first['skipped'])
        self.assertFalse(second.get('skipped', False))
        self.assertIs(h.current, second)
        self.assertTrue(h.armed)
        self.assertEqual(first.get('attempts', 0), 0)
        self.assertNotIn('octane_prompt', h.__dict__)

    def test_only_blocked_queue_remains_armed_until_choice(self):
        h = Harness()
        first = task(self.root)
        first['use_octane'] = True
        h.tasks = [first]
        h.armed = True
        h.due = app.dt.datetime.now()
        h.octane_readiness = mock.Mock(return_value='Octane 未開啟')
        h.show_octane_prompt = lambda t: self.prompt(h, t) if not h.__dict__.get('octane_prompt') else None
        h.tick()
        self.assertTrue(h.armed)
        prompt = h.octane_prompt
        h.tick()
        self.assertIs(h.octane_prompt, prompt)
        h.cancel_octane_prompt()
        h.tick()
        self.assertTrue(first['skipped'])
        self.assertFalse(h.armed)

    def test_open_uses_local_path_async_and_preserves_manual_pause(self):
        h = Harness()
        first = task(self.root)
        first['use_octane'] = True
        h.tasks = [first]
        h.octane_server.set(str(self.root / 'OctaneServer.exe'))
        self.prompt(h, first)
        h.user_paused = True
        h.reply_company = mock.Mock()
        process = mock.Mock()
        with mock.patch.object(app, 'launch_octane_server', return_value=(process, '已啟動')) as launch:
            h.open_prompt_octane()
            h.open_prompt_octane()
            event = h.events.get(timeout=2)
            h.events.put(event)
            h.tick()
            launch.assert_called_once_with(h.octane_server.get())
        self.assertNotIn('octane_prompt', h.__dict__)
        self.assertFalse(first.get('skipped', False))
        self.assertFalse(h.armed)
        self.assertTrue(h.user_paused)
        h.reply_company.assert_not_called()

    def test_open_failure_keeps_retry_and_cancel_available(self):
        h = Harness()
        first = task(self.root)
        first['use_octane'] = True
        h.tasks = [first]
        prompt = self.prompt(h, first)
        prompt['launching'] = True
        prompt['deadline'] = 0
        h.update_octane_prompt()
        self.assertFalse(first.get('skipped', False))
        h.finish_octane_launch(dict(octane_prompt=first['id']), None, '請設定路徑')
        self.assertFalse(prompt['launching'])
        self.assertGreater(prompt['deadline'], time.monotonic() + 29)
        h.cancel_octane_prompt()
        self.assertTrue(first['skipped'])

    def test_removed_or_skipped_task_dismisses_prompt(self):
        h = Harness()
        first = task(self.root)
        first['use_octane'] = True
        h.tasks = [first]
        prompt = self.prompt(h, first)
        first['skipped'] = True
        h.update_octane_prompt()
        prompt['window'].destroy.assert_called_once()
        self.assertNotIn('octane_prompt', h.__dict__)

    def test_countdown_uses_elapsed_time_and_expires_at_thirty_seconds(self):
        h = Harness()
        first = task(self.root)
        first['use_octane'] = True
        h.tasks = [first]
        prompt = self.prompt(h, first)
        prompt['deadline'] = 130
        with mock.patch.object(app.time, 'monotonic', return_value=100):
            h.update_octane_prompt()
            self.assertIn('30 秒', prompt['countdown'].get())
        with mock.patch.object(app.time, 'monotonic', return_value=129.5):
            h.update_octane_prompt()
            self.assertFalse(first.get('skipped', False))
            self.assertIn('1 秒', prompt['countdown'].get())
        with mock.patch.object(app.time, 'monotonic', return_value=130):
            h.update_octane_prompt()
        self.assertTrue(first['skipped'])

    def test_server_ready_dismisses_prompt_and_runs_waiting_job(self):
        h = Harness()
        first = task(self.root)
        first['use_octane'] = True
        h.tasks = [first]
        h.armed = True
        h.due = app.dt.datetime.now()
        self.prompt(h, first)
        h.octane_readiness = mock.Mock(return_value='')
        h.launch = mock.Mock()
        h.tick()
        h.launch.assert_called_once_with(first)
        self.assertNotIn('octane_prompt', h.__dict__)
        self.assertFalse(first.get('skipped', False))

    def test_process_detection(self):
        with mock.patch('sys.platform', 'win32'), mock.patch.object(subprocess, 'CREATE_NO_WINDOW', 0, create=True), mock.patch.object(subprocess, 'run') as run:
            run.return_value = subprocess.CompletedProcess([], 0, '"OCTANESERVER.EXE","42"')
            self.assertEqual(runtime_support.octane_preflight(''), '')
            run.return_value.stdout = '"OctaneServerHelper.exe","42"'
            self.assertEqual(runtime_support.octane_preflight(''), 'Octane 未開啟')
            run.return_value.returncode = 1
            self.assertEqual(runtime_support.octane_preflight(''), '無法檢查 OctaneServer')

    def test_launch_uses_configured_executable_and_avoids_duplicate(self):
        exe = self.root / 'OctaneServer.exe'
        with mock.patch.object(runtime_support, 'octane_preflight') as probe, mock.patch.object(subprocess, 'Popen') as spawn:
            self.assertIsNone(runtime_support.launch_octane_server('')[0])
            self.assertIsNone(runtime_support.launch_octane_server('OctaneServer.exe')[0])
            probe.assert_not_called()
            probe.return_value = ''
            self.assertIsNone(runtime_support.launch_octane_server(str(exe))[0])
            spawn.assert_not_called()
            probe.return_value = 'Octane 未開啟'
            process, _ = runtime_support.launch_octane_server(str(exe))
            self.assertIs(process, spawn.return_value)
            self.assertEqual(spawn.call_args.args, ([str(exe)],))
            self.assertEqual(spawn.call_args.kwargs['cwd'], self.root)

    def test_task_settings_round_trip_and_default(self):
        first = task(self.root)
        first['use_octane'] = True
        data = app.task_file_payload([first, task(self.root, 'B')])
        self.assertEqual([t['use_octane'] for t in app.tasks_from_payload(data)], [True, False])

    def test_missing_server_skips_task_without_counting_attempt(self):
        h = Harness()
        h.blender.set(str(__file__))
        first, second = (task(self.root), task(self.root, 'B'))
        first['use_octane'] = True
        h.tasks = [first, second]
        h.armed = True
        h.due = app.dt.datetime.now()
        h.octane_readiness = mock.Mock(return_value='Octane 未開啟')
        h.launch = mock.Mock()
        h.tick()
        h.launch.assert_called_once_with(second)
        self.assertEqual(first['octane_wait'], 'Octane 未開啟')
        self.assertEqual(first.get('attempts', 0), 0)
        self.assertTrue(h.armed)
        second['status'] = '完成'
        h.tick()
        self.assertFalse(h.armed)
        self.assertEqual(first['status'], '等待中')
        self.assertIn('Octane 未開啟', h.summary.get())

    def test_earlier_task_becomes_ready_after_last_job(self):
        h = Harness()
        h.blender.set(str(__file__))
        first, last = (task(self.root), task(self.root, 'B'))
        first['use_octane'] = True
        h.tasks = [first, last]
        h.armed = True
        h.due = app.dt.datetime.now()
        h.octane_readiness = mock.Mock(side_effect=['Octane 未開啟', ''])
        h.launch = mock.Mock()
        h.tick()
        last['status'] = '完成'
        h.tick()
        self.assertEqual(h.launch.call_args_list, [mock.call(last), mock.call(first)])
        self.assertEqual(first['octane_wait'], '')
