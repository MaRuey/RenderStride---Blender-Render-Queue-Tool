import tempfile,unittest,os,threading,time,shutil,subprocess,sys
from pathlib import Path
from unittest.mock import Mock,patch
import render_queue as app
from network_ui import Network
from test_pairing import paired
from peer import safe,CHUNK,digest
from test_core import Harness,task,Base

class Transfer(Base):
    def setUp(self):
        super().setUp()
        self.rows=[]
        self.src=self.root/'project'
        self.src.mkdir()
        self.row=task(self.src)
        Path(self.row['blend']).write_bytes(b'blend')
        self.worker,self.c=paired(self,self.root/'cache',self.rows.append)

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
        self.c.close()
        with self.assertRaises(PermissionError):self.c.call('status')
        self.assertFalse(self.rows)

@unittest.skipUnless((os.name=='nt' or os.environ.get('DISPLAY')) and shutil.which('blender'),'needs Tk and Blender')
class EndToEnd(Base):
    def test_real(self):
        src=self.root/'source'
        src.mkdir()
        row=task(src,'A',1,1)
        subprocess.run(['blender','-b','--factory-startup','-t','2','--python-expr', 'import bpy;s=bpy.context.scene;s.render.engine="CYCLES";s.cycles.samples=1;s.cycles.use_denoising=False;s.render.resolution_x=s.render.resolution_y=32;bpy.ops.wm.save_as_mainfile(filepath='+repr(row['blend'])+')'],check=True,stdout=subprocess.DEVNULL)
        with patch.object(app.App,'create_tray',return_value=None),patch.object(app.App,'setup_blender'):
            a=app.App()
            a.update()
        a.ui_message=Mock(return_value=False)
        a.update()
        a.blender.set(shutil.which('blender'))
        a.show_network()
        n=a.network
        n.control=False
        n.session='test'
        w,c=paired(self,self.root/'cache',lambda d:n.submit('test',d),shared=src)
        n.server=w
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
            visible={r['id']:r for r in n.handle(None)['rows']}
            self.assertEqual(set(visible),{job,private['id']})
            self.assertTrue(visible[private['id']]['read_only'])
            self.assertEqual(visible[private['id']]['blend'],'')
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
            if a.tasks[0]['status']!='完成':
                log=Path(a.tasks[0].get('log',''))
                self.fail(log.read_text(encoding='utf8',errors='replace')[-900:] if log.is_file() else str(a.tasks[0]))
            target=run(lambda:c.download(job,self.root))
            self.assertTrue((target/'frame_0001.png').is_file())
        finally:
            n.server=None
            w.close()
            if a.current is locals().get('private'):a.current=None
            a.close()
