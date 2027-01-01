import tempfile,unittest,os,threading,time,shutil,subprocess,sys
from pathlib import Path
from unittest.mock import Mock
import render_queue as app
from network_ui import Network
from peer import Worker,Client,safe,CHUNK,digest
from test_core import Harness,task,Base

class Transfer(Base):
    def setUp(self):
        super().setUp()
        self.rows=[]
        self.src=self.root/'project'
        self.src.mkdir()
        self.row=task(self.src)
        Path(self.row['blend']).write_bytes(b'blend')
        self.worker=Worker(('127.0.0.1',0),self.root/'cache',None,self.rows.append)
        self.c=Client('127.0.0.1:'+str(self.worker.server_port),self.worker.invite)
    def tearDown(self):
        self.worker.close()
        super().tearDown()
    def test_reverse_transfer(self):
        self.worker.close()
        approved=[]
        self.c.wait_for_worker('127.0.0.1',0)
        self.addCleanup(self.c.close)
        self.worker=Worker(('127.0.0.1',0),self.root/'reverse',None,self.rows.append,
                           reverse=self.c.listener.getsockname(),approve=lambda ip:approved.append(ip) or True)
        self.c.pin,self.c.token=self.worker.invite.split('.')
        self.test_transfer()
        self.assertEqual(approved,['127.0.0.1'])
        endpoint=self.c.listener.getsockname()
        self.c.close()
        self.worker.close()
        self.c.wait_for_worker(*endpoint)
        self.worker=Worker(('127.0.0.1',0),self.root/'again',None,self.rows.append,
                           reverse=endpoint,approve=lambda ip:False)
        self.c.pin,self.c.token=self.worker.invite.split('.')
        with self.assertRaises(PermissionError):self.c.call('status')
    def test_transfer(self):
        asset=Path(self.row['blend'])
        for name in ('map.png','backup.blend1','unselected.blend','script.py'):
            (self.src/name).write_bytes(b'private')
        asset.write_bytes(os.urandom(CHUNK+13))
        key=digest(asset)
        self.c.call('write',asset.read_bytes()[:7],hash=key,size=asset.stat().st_size,offset=0)
        self.assertEqual(self.c.call('offset',hash=key,size=asset.stat().st_size),7)
        self.c.send(self.row,self.src,True,self.row['id'],lambda p:None)
        target=Path(self.rows[0]['blend'])
        self.assertEqual(digest(target),key)
        self.assertEqual(list(target.parent.iterdir()),[target])
        asset.write_bytes(b'changed')
        self.assertEqual(digest(target),key)
    def test_controller_rejects_untrusted_results(self):
        for name in ('../frame.png','autostart.cmd','shortcut.lnk','x.dll','frame.png:extra.png'):
            with self.subTest(name=name):
                self.c.call=Mock(return_value={name:['0'*64,1,0]})
                with self.assertRaises(ValueError):self.c.download('a'*32,self.root)
                self.c.call.assert_called_once()
        self.assertFalse((self.root/'frame.png').exists())

    def test_modified_file_not_sent(self):
        from peer import blend_manifest
        path=Path(self.row['blend'])
        confirmed=blend_manifest(path)
        path.write_bytes(b'changed')
        self.c.call=Mock()
        with self.assertRaises(ValueError):
            self.c.send(self.row,self.src,True,self.row['id'],lambda _:None,confirmed)
        self.c.call.assert_not_called()
    def test_denied(self):
        for key in ['../a','C:/test','a:/b','a/../../b','/outside','a\\b','NUL.txt']:
            with self.assertRaises(ValueError):safe(self.root,key)
        self.c.pin='x'
        with self.assertRaises(ValueError):self.c.call('status')
        self.c.pin=self.worker.invite.split('.')[0]
        self.c.token='wrong'
        with self.assertRaises(Exception):self.c.call('status')
        self.assertFalse(self.rows)

@unittest.skipUnless(os.environ.get('DISPLAY') and shutil.which('blender'),'needs Tk and Blender')
class EndToEnd(Base):
    def test_real(self):
        src=self.root/'source'
        src.mkdir()
        row=task(src,'A',1,1)
        subprocess.run(['blender','-b','--factory-startup','-t','2','--python-expr', 'import bpy;s=bpy.context.scene;s.render.engine="CYCLES";s.cycles.samples=1;s.cycles.use_denoising=False;s.render.resolution_x=s.render.resolution_y=32;bpy.ops.wm.save_as_mainfile(filepath='+repr(row['blend'])+')'],check=True,stdout=subprocess.DEVNULL)
        a=app.App()
        a.update()
        a.blender.set(shutil.which('blender'))
        a.show_network()
        n=a.network
        n.control=False
        n.session='test'
        w=n.server=Worker(('127.0.0.1',0),self.root/'cache',src,lambda d:n.submit('test',d),approve=lambda ip:True)
        c=Client('127.0.0.1:'+str(w.server_port),w.invite)
        def run(fn):
            import concurrent.futures
            with concurrent.futures.ThreadPoolExecutor() as pool:
                future=pool.submit(fn)
                while not future.done():a.update();time.sleep(.01)
                return future.result()
        try:
            job=row['id']
            for _ in range(2):run(lambda:c.send(row,src,True,job,lambda p:None))
            self.assertEqual(len(a.tasks),1)
            self.assertTrue(a.tasks[0]['skipped'])
            def act(action):return run(lambda:c.call('control',action=action,id=job))
            with self.assertRaises(ValueError):act('start')
            n.control=True
            private=task(self.root,'Private')
            private['skipped']=True
            a.tasks.append(private)
            a.current=private
            self.assertFalse(n.handle(None)['summary'])
            previous=dict(a.tasks[0],id='52'*16,peer_session='previous',skipped=True)
            a.tasks.append(previous)
            self.assertEqual(len(n.handle(None)['rows']),1)
            with self.assertRaises(ValueError):n.handle(dict(action='remove',id=previous['id']))
            a.tasks.remove(previous)
            with self.assertRaises(ValueError):act('pause')
            self.assertIs(a.current,private)
            a.current=None
            act('skip')
            n.display(run(lambda:c.call('status')))
            self.assertTrue(n.table.exists(job))
            act('start')
            deadline=time.monotonic()+35
            while (a.current or a.armed) and time.monotonic()<deadline:a.update();time.sleep(.02)
            self.assertEqual(a.tasks[0]['status'],'完成',Path(a.tasks[0]['log']).read_text()[-900:])
            target=run(lambda:c.download(job,self.root))
            self.assertTrue((target/'frame_0001.png').is_file())
        finally:
            n.server=None
            w.close()
            a.close()
