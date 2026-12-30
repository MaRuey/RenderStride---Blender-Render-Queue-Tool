import ast
import copy
import math
import os
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import output_policy
import render_info
from popup_position import clamp
from ui_text import set_language, tr


class Measurements(unittest.TestCase):
    def tearDown(self): set_language('en')

    def test_average_eta_and_bilingual_labels(self):
        t = dict(start=1,end=10,count=1,status='渲染中')
        render_info.record_sample(t,12)
        render_info.update_eta(t)
        self.assertIsNone(t['eta_seconds'])
        for n in (float('nan'),float('inf'),-1,None,True): render_info.record_sample(t,n)
        self.assertEqual(t['render_sample_count'],1)
        render_info.record_sample(t,18)
        render_info.record_sample(t,15)
        render_info.record_sample(t,15)
        t['count']=4
        render_info.update_eta(t,2)
        self.assertEqual(t['average_seconds'],15)
        self.assertEqual(t['eta_seconds'],94)
        set_language('en')
        self.assertEqual(render_info.labels(t),('15.0 s/frame','00:01:34'))
        self.assertEqual(tr('平均秒／幀'),'Avg. s/frame')
        set_language('zh_TW')
        self.assertEqual(render_info.labels(t)[0],'15.0 秒／幀')
        render_info.update_eta(t,100)
        self.assertIsNone(t['eta_seconds'])
        t['connection_state']='offline'
        self.assertEqual(render_info.labels(t)[1],'已斷線')

    def test_multi_host_namespaced_ids_and_freshness(self):
        state=dict(machine='A',active='same',rows=[dict(id='same',name='Shot',start=1,end=10,count=2,eta_seconds=30)])
        states={'host-a':dict(state=copy.deepcopy(state),received=100),
                'host-b':dict(state=copy.deepcopy(state),received=110,offline=True)}
        rows=render_info.remote_rows(states,115)
        self.assertEqual(len(rows),2)
        self.assertEqual(len({t['id'] for t in rows}),2)
        self.assertEqual([t['connection_state'] for t in rows],['stale','offline'])
        self.assertNotIn('remote',states['host-a']['state']['rows'][0])
        states['host-b']['offline']=False
        self.assertEqual(render_info.remote_rows(states,115)[1]['eta_seconds'],25)

    def test_negative_and_secondary_monitor_bounds(self):
        self.assertEqual(clamp(-50,100,268,600,(-1920,0,0,1040)),(-268,100))
        self.assertEqual(clamp(3800,1000,268,600,(1920,0,3840,1040)),(3572,440))
        self.assertEqual(clamp(100,-900,268,600,(0,-1080,1920,0)),(100,-900))

    def test_eta_ignores_warmup_and_filters_isolated_slow_frames(self):
        t=dict(start=1,end=100,count=0,status='渲染中')
        render_info.record_sample(t,180)
        for seconds in [10]*12+[600]+[10]*8: render_info.record_sample(t,seconds)
        t['count']=22
        self.assertGreater(t['average_seconds'],10)
        self.assertAlmostEqual(t['eta_frame_seconds'],10)
        render_info.update_eta(t,2)
        self.assertEqual(t['eta_seconds'],778)
        self.assertLessEqual(len(t['eta_samples']),20)


class PackagingIdentity(unittest.TestCase):
    def test_windows_version_resource_has_application_identity(self):
        import runpy
        resource=runpy.run_path(str(Path(__file__).parents[1]/'scripts/version_resource.py'))['version_resource']
        try:
            from PyInstaller.utils.win32.versioninfo import load_version_info_from_text_file
        except ImportError: self.skipTest('Requires Windows packaging dependencies')
        with tempfile.TemporaryDirectory() as directory:
            p=Path(directory)/'version.txt';p.write_text(resource('1.6.0'),encoding='utf8')
            info=load_version_info_from_text_file(p)
            fields={item.name:item.val for item in info.kids[0].kids[0].kids}
            self.assertEqual(fields['FileDescription'],'RenderStride')
            self.assertEqual(fields['OriginalFilename'],'RenderStride.exe')
            self.assertEqual(fields['ProductVersion'],'1.6.0')
            self.assertEqual(info.ffi.fileVersionMS,(1<<16)|6)

    def test_source_launcher_stages_every_application_module(self):
        # Do not execute the launcher or touch user data.
        root=Path(__file__).parents[1]
        tree=ast.parse((root/'launch.pyw').read_text(encoding='utf8'))
        constants=[]
        for node in ast.walk(tree):
            if isinstance(node,ast.Constant) and isinstance(node.value,str) and node.value.endswith('.py'):
                constants.append(node.value)
        names={p.name for p in (root/'src').glob('*.py')}
        self.assertFalse(names-set(constants),names-set(constants))


class Outputs(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.task=dict(output=str(self.root),start=1,end=3,resume=True)
        for n in (1,2,9): (self.root/f'frame_{n:04}.png').write_bytes(b'original')
        (self.root/'unrelated.txt').write_text('keep')

    def test_cancel_and_new_folder_never_change_originals(self):
        before=copy.deepcopy(self.task)
        self.assertFalse(output_policy.authorize(self.task,None))
        self.assertEqual(self.task,before)
        self.assertEqual(len(output_policy.existing(self.task)),2)
        output_policy.authorize(self.task,'new')
        self.assertTrue(Path(self.task['output']).is_dir())
        self.assertFalse(output_policy.permitted(self.task))
        self.assertFalse(self.task['resume'])
        self.assertEqual((self.root/'frame_0001.png').read_bytes(),b'original')
        self.assertEqual((self.root/'unrelated.txt').read_text(),'keep')
        second=output_policy.new_folder(before)
        self.assertNotEqual(second,self.task['output'])

    def test_overwrite_is_scoped_and_old_flag_is_insufficient(self):
        self.task['restart_confirmed']=True
        self.assertFalse(output_policy.permitted(self.task))
        output_policy.authorize(self.task,'overwrite')
        self.assertTrue(output_policy.permitted(self.task))
        self.task['end']=4
        self.assertFalse(output_policy.permitted(self.task))

    def test_worker_requires_consent_and_never_creates_backups(self):
        # Execute the real planner independently of Blender, with decoding stubbed.
        tree=ast.parse((Path(__file__).parents[1]/'src/blender_worker.py').read_text(encoding='utf8'))
        nodes=[n for n in tree.body if isinstance(n,(ast.FunctionDef,ast.ClassDef)) and n.name in ('plan_frames','PreflightError')]
        scope=dict(os=os,time=time,valid_image=lambda p:Path(p).name=='frame_0001.png')
        exec(compile(ast.Module(body=nodes,type_ignores=[]),'worker-plan','exec'),scope)
        scene=SimpleNamespace(frame_start=1,frame_end=3,render=SimpleNamespace(frame_path=lambda frame:str(self.root/f'frame_{frame:04}.png')))
        config=dict(output=str(self.root),output_mode='repair')
        with self.assertRaisesRegex(scope['PreflightError'],'confirmation'):scope['plan_frames'](scene,config)
        config['overwrite_confirmed']=True
        ranges,kept=scope['plan_frames'](scene,config)
        self.assertEqual(ranges,[[2,3]])
        self.assertEqual([n for n,_ in kept],[1])
        self.assertFalse(list(self.root.glob('.rs-backup-*')))
        self.assertEqual((self.root/'frame_0002.png').read_bytes(),b'original')
        config['output_mode']='protect'
        with self.assertRaises(scope['PreflightError']):scope['plan_frames'](scene,config)


class NetworkContracts(unittest.TestCase):
    def setUp(self):
        from network_ui import Network
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root=Path(self.tmp.name)
        self.task=dict(id='job',name='Shot',peer_job=True,peer_session='session',status='渲染中',
                       start=1,end=10,count=1,output=str(root),completed={'1':str(root/'frame_0001.png')})
        self.n=object.__new__(Network)
        self.n.session='session'
        self.n.control=True
        self.n.app=SimpleNamespace(tasks=[self.task],current=self.task,armed=True,
                                   summary=SimpleNamespace(get=lambda:''),thumbnails={},refresh=Mock())
        self.n.server=SimpleNamespace(public_name='Worker',cache=root)

    def test_preview_requires_control_session_and_completed_frame(self):
        self.assertEqual(self.n.handle(dict(action='sequence',id='job')),[1])
        self.n.control=False
        with self.assertRaises(PermissionError):self.n.handle(dict(action='sequence',id='job'))
        self.n.control=True
        with self.assertRaises(PermissionError):self.n.handle(dict(action='sequence',id='other'))
        with self.assertRaises(ValueError):self.n.handle(dict(action='frame_preview',id='job',frame=2))
        outside=Path(self.tmp.name).parent/'outside.png'
        self.task['completed']['1']=str(outside)
        with self.assertRaises(ValueError):self.n.handle(dict(action='frame_preview',id='job',frame=1))

    def test_unrelated_current_job_is_status_only(self):
        self.task['peer_session']='another-session'
        state=self.n.handle(None)
        self.assertEqual(state['active'],'job')
        self.assertTrue(state['rows'][0]['read_only'])
        self.assertEqual(state['rows'][0]['output'],'')
        with self.assertRaises(PermissionError):self.n.handle(dict(action='sequence',id='job'))

    def test_remote_status_never_enters_local_queue(self):
        self.n.monitor_states={'host':dict(state=self.n.handle(None),received=time.monotonic())}
        before=copy.deepcopy(self.n.app.tasks)
        self.n.sync_remotes()
        self.assertEqual(self.n.app.tasks,before)
        self.assertEqual(len(self.n.app.remote_cards),1)
        self.assertTrue(self.n.app.remote_cards[0]['id'].startswith('remote:host:'))


if __name__=='__main__': unittest.main()
