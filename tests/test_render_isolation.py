"""Fault injection: optional features must never stop the renderer or queue."""
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
import types
import unittest
from unittest import mock
from test_core import Base, Harness, task, pump, Var
import render_queue as app
import runtime_support as rt

FAKE=r'''#!/usr/bin/env python3
import sys,json,time
from pathlib import Path
c=json.loads(sys.argv[sys.argv.index('--')+1]);out=Path(c['output']);out.mkdir(parents=True,exist_ok=True)
for i in range(3000):print('log-noise-'+'x'*100)
for f in range(c['start'],c['end']+1):
 p=out/('frame_%04d.png'%f);p.write_bytes(b'written')
 print('BRQ_EVENT '+json.dumps(dict(kind='frame',frame=f,path=str(p))),flush=True)
 time.sleep(.015)
if c.get('completion_file'):
 Path(c['completion_file']).write_text(json.dumps(dict(token=c['completion_token'],verified=True,count=c['end']-c['start']+1,start=c['start'],end=c['end'])))
print('BRQ_EVENT '+json.dumps(dict(kind='done')),flush=True)
'''

class EstimateTests(unittest.TestCase):
    def test_current_slow_frame_does_not_erase_following_frames(self):
        self.assertEqual(app.estimated_remaining(10, 5, 50), 40)
        self.assertEqual(app.estimated_remaining(10, 5, 4), 46)
        self.assertIsNone(app.estimated_remaining(10, 1, 50))
        self.assertIsNone(app.estimated_remaining(None, 5, 0))

    def test_estimate_filters_outlier_and_gradually_adapts(self):
        self.assertIsNone(app.smooth_frame_seconds(None, [30]*4, 30))
        self.assertEqual(app.smooth_frame_seconds(None, [30]*4+[600], 600), 30)
        speed = 30
        for _ in range(30):
            speed = app.smooth_frame_seconds(speed, [10]*60, 10)
        self.assertGreater(speed, 20)
        self.assertLess(speed, 30)


@unittest.skipIf(os.name=='nt','POSIX fake Blender executable')
class IsolationTests(Base):
    def make(self,script=FAKE):
        fake=self.root/'fake_blender';fake.write_text(script);fake.chmod(0o755)
        h=Harness();h.blender.set(str(fake));h.tasks=[task(self.root,'A',1,3),task(self.root,'B',4,6)]
        h.armed=True;h.due=app.dt.datetime.now()
        return h
    def assert_done(self,h):
        pump(h,timeout=6)
        self.assertEqual([t['status'] for t in h.tasks],['完成','完成'])
        self.assertFalse(h.user_paused);self.assertIsNone(h.current)
        self.assertTrue((self.root/'A/frame_0003.png').is_file());self.assertTrue((self.root/'B/frame_0006.png').is_file())
    def test_retry_limit_does_not_stop_next_render(self):
        script = FAKE.replace('for i in range(3000):', "if out.name == 'A': sys.exit(7)\nfor i in range(3000):")
        h = self.make(script)
        h.fail_stop.set(False)
        with mock.patch.object(app, 'RETRY_DELAY_SECONDS', .01):
            pump(h, timeout=6)
        self.assertEqual(h.tasks[0]['attempts'], 5)
        self.assertEqual([t['status'] for t in h.tasks], ['失敗', '完成'])
        self.assertTrue((self.root / 'B/frame_0006.png').is_file())
        self.assertFalse(h.armed)
        self.assertFalse(h.user_paused)

    def test_silent_stall_retries_next_unfinished_then_advances(self):
        script = FAKE.replace(' time.sleep(.015)', """ if out.name == 'A' and c['start'] == 1:
  time.sleep(20)
 time.sleep(.015)""")
        h = self.make(script)
        h.stall.set('0.01')
        with mock.patch.object(app, 'RETRY_DELAY_SECONDS', .01):
            self.assert_done(h)
        self.assertEqual(h.tasks[0]['attempts'], 2)
        self.assertEqual(h.tasks[0]['run_start'], 2)
        self.assertTrue((self.root / 'A/frame_0002.png').is_file())
        self.assertEqual([name for action, name in h.history if action == 'launch'], ['A','A','B'])

    def test_exhausted_stall_advances_even_with_normal_error_pause_enabled(self):
        script = FAKE.replace('for i in range(3000):', "if out.name == 'A': time.sleep(20)\nfor i in range(3000):")
        h = self.make(script)
        h.stall.set('0.01')
        h.attempt_limit.set('2')
        with mock.patch.object(app, 'RETRY_DELAY_SECONDS', .01):
            pump(h, timeout=7)
        self.assertEqual(h.tasks[0]['attempts'], 2)
        self.assertEqual([t['status'] for t in h.tasks], ['失敗', '完成'])

    def test_thumbnail_scheduler_failure_does_not_stop_render_or_next_job(self):
        h=self.make();h.capture_thumbnail=mock.Mock(side_effect=RuntimeError('broken thumbnail'))
        self.assert_done(h);self.assertGreater(h.capture_thumbnail.call_count,0)
    def test_widget_and_log_display_failures_do_not_stop_stdout_or_queue(self):
        h=self.make();h.log.configure=mock.Mock(side_effect=RuntimeError('broken widget'))
        h.append_log=mock.Mock(side_effect=RuntimeError('bad log view'));h.refresh=mock.Mock(side_effect=RuntimeError('bad table'))
        h.after=mock.Mock();self.assert_done(h);self.assertGreater(h.after.call_count,1)
    def test_log_open_failure_is_optional(self):
        h=self.make();original=Path.open;failed=threading.Event()
        def opening(path,*args,**kw):
            if path.suffix=='.log':failed.set();raise PermissionError('log disk denied')
            return original(path,*args,**kw)
        with mock.patch.object(Path,'open',opening):self.assert_done(h)
        self.assertTrue(failed.is_set())
    def test_blocked_log_writer_does_not_fill_render_stdout_pipe(self):
        h=self.make();release=threading.Event();entered=threading.Event();original=Path.open
        class Blocked:
            def __init__(self,f):self.f=f
            def write(self,s):entered.set();release.wait(4);return self.f.write(s)
            def flush(self):return self.f.flush()
            def close(self):return self.f.close()
        def opening(path,*args,**kw):
            value=original(path,*args,**kw)
            return Blocked(value) if path.suffix=='.log' else value
        try:
            with mock.patch.object(Path,'open',opening):
                self.assert_done(h);self.assertTrue(entered.is_set());self.assertFalse(release.is_set())
        finally:release.set();time.sleep(.05)
    def test_blocked_auto_checkpoint_does_not_block_render_or_next_launch(self):
        h=self.make();release=threading.Event();entered=threading.Event();original=rt.atomic_json
        def writing(path,data):entered.set();release.wait(4);return original(path,data)
        try:
            with mock.patch.object(rt,'atomic_json',side_effect=writing):
                self.assert_done(h);self.assertTrue(entered.is_set());self.assertFalse(release.is_set())
                started=time.monotonic();self.assertFalse(h.save())
                self.assertLess(time.monotonic()-started,.3)
        finally:
            release.set()
            if h.__dict__.get('checkpoint_saver'):h.checkpoint_saver.close()
    def test_disk_full_checkpoint_and_publication_failure_do_not_pause(self):
        h=self.make()
        with mock.patch.object(rt,'atomic_json',side_effect=OSError('disk full')):self.assert_done(h)
    def test_publication_error_after_durable_save_does_not_report_save_failure(self):
        h=self.make()
        self.assertTrue(h.save());self.assertTrue((app.DATA/'queue.json').is_file())
        self.assertTrue(h.armed);self.assertFalse(h.user_paused)
    def test_missing_pipe_progress_recovers_from_independent_completion_proof(self):
        script=FAKE.replace("print('BRQ_EVENT '+json.dumps(dict(kind='frame',frame=f,path=str(p))),flush=True)",'pass').replace("print('BRQ_EVENT '+json.dumps(dict(kind='done')),flush=True)",'pass')
        h=self.make(script);self.assert_done(h)
    def test_normal_exit_without_monitor_confirmation_does_not_stop_next_job(self):
        script=FAKE.replace("print('BRQ_EVENT '+json.dumps(dict(kind='frame',frame=f,path=str(p))),flush=True)",'pass').replace("print('BRQ_EVENT '+json.dumps(dict(kind='done')),flush=True)",'pass').replace("if c.get('completion_file'):","if False:")
        h=self.make(script);pump(h,timeout=6)
        self.assertEqual([t['status'] for t in h.tasks],['結束待核對','結束待核對']);self.assertFalse(h.user_paused)
        self.assertTrue((self.root/'B/frame_0006.png').is_file())
    def test_nonzero_blender_exit_still_obeys_failure_policy(self):
        h=self.make(FAKE+'\nsys.exit(7)\n');pump(h,timeout=6)
        self.assertEqual(h.tasks[0]['status'],'失敗');self.assertEqual(h.tasks[1]['status'],'等待中');self.assertTrue(h.user_paused)
    def test_second_task_png_preview_arrives_during_render(self):
        script = FAKE.replace(' time.sleep(.015)', " time.sleep(.5 if out.name == 'B' else .015)")
        h = self.make(script)
        h.capture_thumbnail = types.MethodType(app.App.capture_thumbnail, h)
        h.thumbnail = mock.Mock()
        deadline = time.monotonic() + 6
        try:
            while time.monotonic() < deadline:
                h.tick()
                if h.current is h.tasks[1] and h.thumbnail.call_args == mock.call(h.tasks[1], available=True):
                    break
                time.sleep(.01)
            self.assertIs(h.current, h.tasks[1])
            self.assertEqual(h.thumbnail.call_args, mock.call(h.tasks[1], available=True))
            self.assertTrue(Path(h.tasks[1]['thumbnail']).is_file())
            self.assertIsNone(h.preview_proc)
        finally:
            pump(h, timeout=6)

    def test_preview_preemption_kills_only_preview_not_renderer(self):
        h=self.make();main=subprocess.Popen([sys.executable,'-c','import time;time.sleep(10)']);preview=subprocess.Popen([sys.executable,'-c','import time;time.sleep(10)'])
        try:
            h.ensure_aux_state();h.proc=main;h.preview_proc=preview
            self.assertFalse(h.renderer_priority());preview.wait(timeout=2)
            self.assertIsNone(main.poll())
        finally:
            if main.poll() is None:main.kill()
            if preview.poll() is None:preview.kill()
            main.wait();preview.wait()

    def test_inspection_preemption_kills_only_inspector(self):
        h=self.make();main=subprocess.Popen([sys.executable,'-c','import time;time.sleep(10)']);inspector=subprocess.Popen([sys.executable,'-c','import time;time.sleep(10)'])
        try:
            h.ensure_aux_state();h.proc=main;h.range_proc=inspector;h.range_inspecting=True
            self.assertFalse(h.renderer_priority());inspector.wait(timeout=2)
            self.assertIsNone(main.poll());self.assertTrue(h.range_cancel.is_set())
        finally:
            if main.poll() is None:main.kill()
            if inspector.poll() is None:inspector.kill()
            main.wait();inspector.wait()

import shutil
@unittest.skipUnless(shutil.which('blender'),'Blender executable not available')
class NativeIsolationTests(Base):
    def setUp(self):
        super().setUp()
        expr="import bpy;s=bpy.context.scene;s.render.engine='CYCLES';s.cycles.samples=1;s.cycles.use_denoising=False;s.render.resolution_x=16;s.render.resolution_y=16;s.render.resolution_percentage=100;bpy.ops.wm.save_as_mainfile(filepath="+repr(str(self.root/'test.blend'))+")"
        subprocess.run([shutil.which('blender'),'-b','--factory-startup','--python-expr',expr],check=True,capture_output=True,timeout=40)
    def harness(self):
        h=Harness();h.tasks=[task(self.root,'Native A',1,2),task(self.root,'Native B',3,4)];h.armed=True;h.due=app.dt.datetime.now();return h
    def test_real_blender_continues_two_jobs_with_auxiliary_failures(self):
        h=self.harness();h.capture_thumbnail=mock.Mock(side_effect=RuntimeError('broken preview'))
        h.refresh=mock.Mock(side_effect=RuntimeError('broken table'));h.append_log=mock.Mock(side_effect=RuntimeError('bad log widget'))
        with mock.patch.object(rt,'atomic_json',side_effect=OSError('full checkpoint disk')),mock.patch.object(rt.OptionalLog,'__init__',side_effect=OSError('bad log disk')):
            pump(h,timeout=40)
        self.assertEqual([t['status'] for t in h.tasks],['完成','完成']);self.assertFalse(h.user_paused)
        self.assertGreater(h.capture_thumbnail.call_count,0)
        self.assertTrue((self.root/'Native A/frame_0002.png').is_file());self.assertTrue((self.root/'Native B/frame_0004.png').is_file())
    def test_real_blender_write_callback_broken_stdout_does_not_abort(self):
        driver=self.root/'broken_print_driver.py'
        driver.write_text("def broken_print(*args,**kwargs):\n raise OSError('simulated broken progress pipe')\nexec(compile(open("+repr(str(app.BASE/'blender_worker.py'))+",encoding='utf-8').read(),'blender_worker.py','exec'),{'print':broken_print})\n")
        original=app.command
        def cmd(executable,t):
            value=original(executable,t);value[value.index('-P')+1]=str(driver);return value
        h=self.harness()
        with mock.patch.object(app,'command',side_effect=cmd):pump(h,timeout=40)
        self.assertEqual([t['status'] for t in h.tasks],['完成','完成'])
        self.assertTrue((self.root/'Native B/frame_0004.png').is_file())
