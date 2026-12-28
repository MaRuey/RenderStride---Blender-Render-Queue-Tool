import json
import sys
import time
from unittest.mock import Mock, patch

from test_core import Base, Harness, task
from blender_discovery import renderer_path


class QueueFeedback(Base):
    def test_steam_launcher(self):
        launcher=self.root/'blender-launcher.exe'
        renderer=self.root/'blender.exe'
        launcher.touch()
        self.assertEqual(renderer_path(str(launcher)), '')
        renderer.touch()
        self.assertEqual(renderer_path(str(launcher)), str(renderer))
        self.assertEqual(renderer_path(str(renderer)), str(renderer))

    def test_idle_resume_prioritizes_selected_and_unskips(self):
        a=Harness()
        a.blender.set(sys.executable)
        row=task(self.root,'paused')
        row.update(status='已暫停',skipped=True,cancel_requested=True)
        a.tasks=[task(self.root,'waiting'),row]
        a.selected=lambda:row
        a.reset()
        self.assertTrue(a.armed)
        self.assertTrue(row['resume'])
        self.assertFalse(row['skipped'])
        self.assertNotIn('cancel_requested',row)
        with patch.object(a,'launch') as launch:
            a.tick()
            launch.assert_called_once_with(row)

    def test_busy_resume_keeps_active_render(self):
        a=Harness()
        current=a.current=task(self.root)
        a.armed=True
        row=task(self.root,'paused')
        row.update(status='已暫停',skipped=True)
        a.tasks=[current,row]
        a.selected=lambda:row
        a.reset()
        self.assertIs(a.current,current)
        self.assertTrue(a.armed)
        self.assertFalse(row['skipped'])
        self.assertEqual(row['status'],'等待中')

    def test_remote_resume_does_not_start_local_queue(self):
        a=Harness()
        row=a._peer_target=task(self.root)
        a.tasks=[row]
        a.reset()
        self.assertFalse(a.armed)

    def test_checked_shutdown(self):
        a=Harness()
        row=a.current=task(self.root)
        a.tasks=[row]
        row.update(status='渲染中',count=2,completed={},completion_token='match',
                   completion_file=str(self.root/'receipt.json'))
        for n in (1,2):
            frame=self.root/f'{n}.png'
            frame.write_bytes(b'image')
            row['completed'][str(n)]=str(frame)
        proc=a.proc=Mock()
        proc.poll.return_value=None
        a.frames={1,2}
        a.events.put(('line',row['id'],'BRQ_EVENT {"kind":"done","count":2,"verified":true}'))
        a.tick()
        self.assertIsNotNone(a.verified_at)
        proc.kill.assert_not_called()
        receipt=self.root/'receipt.json'
        def check(token):
            receipt.write_text(json.dumps(dict(token=token,verified=True,start=1,end=2,count=2)))
            a.verified_at=time.monotonic()-11
            a.monitor_renderer()
        check('wrong')
        proc.kill.assert_not_called()
        frame.unlink()
        check('match')
        proc.kill.assert_not_called()
        frame.write_bytes(b'image')
        check('match')
        proc.kill.assert_called_once()
        self.assertIs(a.current,row)
        a.finish(1)
        self.assertEqual(row['status'],'完成')
        self.assertIsNone(a.current)
