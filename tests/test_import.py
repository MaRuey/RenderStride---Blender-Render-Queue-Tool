from test_shared import Board as _Base
import unittest,os,time,shutil,subprocess
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace as NS
from folder_import import FolderPicker,discover
import task_popup
import tempfile
import tkinter as tk

class Cases(unittest.TestCase):
    def test_files(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)
            (p/'sub').mkdir()
            for n in ['b.blend','A.BLEND','a.blend1','photo.png','sub/c.blend']:(p/n).touch()
            self.assertEqual([f.name for f,_ in discover([p,p/'b.blend'])[0]],['A.BLEND','b.blend'])
            self.assertEqual(len(discover([p],True)[0]),3)

@unittest.skipUnless(os.name=='nt' or os.environ.get('DISPLAY'),'needs display')
class Picker(unittest.TestCase):
    setUpClass=classmethod(_Base.setUpClass.__func__)
    tearDownClass=classmethod(_Base.tearDownClass.__func__)
    setUp=_Base.setUp
    def wait(self,fn):
        end=time.monotonic()+30
        while not fn() and time.monotonic()<end:
            self.g.update()
            time.sleep(.01)
        self.assertTrue(fn())

    def picker(self):
        p=self.path/self._testMethodName
        p.mkdir()
        for f in ['a.blend','b.blend','c.blend1']:(p/f).touch()
        self.g.blender.set(shutil.which('blender') or __file__)
        picker=FolderPicker(self.g,[p])
        self.g.show_centered(picker.win)
        self.wait(lambda:not picker.busy)
        return picker

    def test_frame_overrides(self):
        p=self.picker()
        self.g.update()
        for key,col,value in [('0','first','0'),('1','last','80')]:
            x,y,w,h=p.table.bbox(key,col)
            p.table.body.event_generate('<Button-1>',x=int(x+w/2),y=int(y+h/2))
            self.g.update()
            p.editor.insert(0,value)
            p.commit()
        self.assertFalse(p.excluded)
        p.query.set('b.')
        p.query.set('')
        p.scan()
        self.wait(lambda:not p.busy)
        with patch.object(self.g,'read_folder_range',return_value=(10,25)):
            p.confirm()
            self.wait(lambda:not p.win.winfo_exists())
        self.assertEqual([(t['start'],t['end'],t['inherit_start'],t['inherit_end']) for t in self.g.tasks[-2:]],[(0,25,False,True),(10,80,True,False)])

    def test_remote_picker(self):
        folder=self.path/self._testMethodName
        folder.mkdir()
        for name in ('a.blend','b.BLEND','c.png','scene.blend1','.hidden.blend'):
            (folder/name).touch()
        before=list(self.g.tasks)
        self.g.blender.set(__file__)
        picker=FolderPicker(self.g,[folder],remote=True)
        self.g.show_centered(picker.win)
        self.wait(lambda:not picker.busy)
        self.assertEqual(len(picker.files),2)
        picker.toggle('0')
        with patch.object(self.g,'read_folder_range',return_value=(3,25)):
            picker.confirm()
            self.wait(lambda:not picker.win.winfo_exists())
        self.assertEqual([t['name'] for t in picker.remote_jobs],['b'])
        self.assertEqual(self.g.tasks,before)

    def test_bad_input(self):
        p=self.picker()
        first=p.files[0][0]
        count=len(self.g.tasks)
        p.overrides[first]={'first':'aa'}
        p.confirm()
        self.assertFalse(p.busy)
        p.overrides[first]={'first':'90'}
        with patch.object(self.g,'read_folder_range',return_value=(10,25)):
            p.confirm()
            self.wait(lambda:not p.busy)
        self.assertIn(first,p.failed)
        self.assertEqual(count,len(self.g.tasks))
        p.close()

    def test_folders(self):
        g,d=self.g,self.d
        ids=[t['id'] for t in g.tasks]
        with patch.object(g,'save',return_value=True):
            self.assertTrue(d.assign(['0','1','9'],'Set A'))
        self.assertEqual(ids,[t['id'] for t in g.tasks])
        self.assertEqual(d.arrangement(0)[2][0][3],2)
        self.assertEqual(len(d.folder_hits),3)  # Two user groups plus the automatic completed group.
        w=d.folder_editor(folder='Set A')
        g.update()
        w.destroy()
        d.fold(0,'Set A')
        self.wait(lambda:not d.animations)
        self.assertEqual(d.fraction(0,'Set A'),0)
        self.assertEqual(d.fraction(2,'Set A'),1)
        d.switch('list')
        g.update()
        self.assertTrue(g.tree.headers)
        g.tree.body.event_generate('<Button-1>',x=40,y=15)
        self.wait(lambda:not d.animations)
        g.update()
        self.assertNotIn('0',g.tree._flat)
        d.fold('list','Set A')
        self.wait(lambda:not d.animations)
        g.update()
        self.assertIn('0',g.tree._flat)
        d.query.set('Set A')
        g.update()
        self.assertEqual([k for k in g.tree._flat if isinstance(k,str)],['0','1','9'])
        with patch.object(g,'save',return_value=False):
            self.assertFalse(d.assign(['0'],''))
        self.assertEqual(g.tasks[0]['category'],'Set A')

    def test_sequence(self):
        from sequence_view import Viewer,tk_preview
        g,d=self.g,self.d
        im=tk.PhotoImage(master=g,width=120,height=60)
        im.put('black',to=(0,0,30,60))
        f=str(self.path/'alpha.png')
        im.write(f,format='png')
        out,*_=tk_preview(g,f,120,60)
        self.assertEqual(out.get(1,1),(0,0,0))
        self.assertNotEqual(out.get(46,2),out.get(60,2))
        v=Viewer(d,dict(name='Seq',start=1,end=4,completed={'4':f,'2':f,'1':f}),im)
        try:
            self.wait(lambda:getattr(v.c,'photo',None))
            self.assertFalse(v.playing)
            self.assertIn('120 × 60',v.info['text'])
            self.assertIn('PNG',v.info['text'])
            v.fps.set('12')
            v.toggle()
            self.wait(lambda:v.index==2)
            v.pause()
            v.scrub(1)
            self.assertEqual(v.rows[v.index][0],2)
            self.assertFalse(v.playing)
        finally:v.win.destroy()

    def test_folder_transfer(self):
        import render_queue as rq
        task=dict(name='Desk',blend=str(self.path/'desk.blend'),output=str(self.path),start=1,end=100,category='Set A')
        loaded=rq.tasks_from_payload(rq.task_file_payload([task]))[0]
        self.assertEqual(loaded['category'],'Set A')

    def test_scene_fps(self):
        import sequence_view as sv
        import render_queue as rq
        f=self.path/'clock.log'
        f.write_text('Blender\nBRQ_EVENT {"kind":"render_settings","fps":29.97}\n')
        self.assertEqual(sv.log_rate(f),29.97)
        self.assertIsNone(sv.valid_fps(float('nan')))
        self.assertIsNone(sv.valid_fps(0))
        self.assertEqual(sv.rate_label(24000/1001),'23.976')
        if shutil.which('blender'):
            blend=self.path/'fps.blend'
            script="import bpy; s=bpy.context.scene; s.render.fps=30; s.render.fps_base=1.001; bpy.ops.wm.save_as_mainfile(filepath="+repr(str(blend))+")"
            subprocess.run(['blender','-b','--factory-startup','-t','2','--python-expr',script],check=True,stdout=subprocess.DEVNULL)
            data=rq.read_blend_data(shutil.which('blender'),str(blend),dict(mode='inspect'),'range')
            self.assertAlmostEqual(data['fps'],30000/1001,places=4)

    def test_preload_and_zoom(self):
        import sequence_view as sv
        im=tk.PhotoImage(master=self.g,width=320,height=180)
        im.put('#3355ee',to=(0,0,320,180))
        f=str(self.path/'zoom.png')
        im.write(f,format='png')
        t=dict(name='FPS',start=1,end=6,source_fps=30000/1001,completed={str(i):f for i in range(1,7)})
        v=sv.Viewer(self.d,t,im)
        try:
            self.assertEqual(v.fps.get(),'29.97')
            self.assertAlmostEqual(v.rate(),30000/1001)
            self.wait(lambda:len(v.cache)>=4)
            v.quality.set('1/2')
            v.toggle()
            v.c.event_generate('<MouseWheel>',x=300,y=200,delta=120)
            self.wait(lambda:v.zoom>1 and v.request[3][0]>1 and len(v.cache)>=5)
            self.assertTrue(v.playing)
            self.assertEqual(v.request[3][3],2)
            self.wait(lambda:v.proxy_bytes>0)
            self.assertLessEqual(v.proxy_bytes,64*1024*1024)
            v.toggle()
            self.wait(lambda:v.request in v.cache)
            self.assertEqual(v.request[3][3],1)
            v.reset_view()
            self.assertEqual(v.zoom,1)
            self.assertFalse(v.playing)
        finally:v.win.destroy()

    def test_label(self):
        g=self.g
        if g.ui_language=='en':g.toggle_language()
        self.assertEqual(g.language_button.cget('text'),'語言')
        g.toggle_language()
        self.assertEqual(g.language_button.cget('text'),'Language')
        g.toggle_language()

    def test_paused_prefetch(self):
        import sequence_view as sv
        im=tk.PhotoImage(master=self.g,width=96,height=54)
        im.put('blue',to=(0,0,96,54))
        f=str(self.path/'paused.png')
        im.write(f,format='png')
        t=dict(name='test',start=1,end=40,completed={str(i):f for i in range(1,41)})
        v=sv.Viewer(self.d,t,im)
        try:
            v.quality.set('1/4')
            v.show()
            self.wait(lambda:len(v.ready)>=2)
            v.toggle()
            v.toggle()
            idx=v.index
            self.wait(lambda:len(v.ready)==40)
            self.assertEqual(v.index,idx)
            self.assertFalse(v.playing)
            self.assertEqual(v.request[3][3],1)
            self.assertTrue(all(k[3][3]==4 for k in v.proxies))
            self.assertTrue(v.slider.find_withtag('cached'))
            with patch.object(v,'enqueue',wraps=v.enqueue) as fn:
                v.toggle()
                self.wait(lambda:v.index>=idx+3)
                self.assertEqual(fn.call_count,0)
            v.scrub(22)
            self.wait(lambda:v.request in v.cache)
            self.assertEqual(v.index,22)
            self.assertLessEqual(v.proxy_bytes,v.limit)
        finally:v.win.destroy()
        self.assertFalse(v.ready)

    def test_cache_window_and_gap(self):
        import sequence_view as sv
        im=tk.PhotoImage(master=self.g,width=96,height=54)
        im.put('red',to=(0,0,96,54))
        f=str(self.path/'gap.png')
        im.write(f,format='png')
        t=dict(name='test',start=1,end=60,completed={str(i):f if i!=3 else f+'.missing' for i in range(1,61)})
        v=sv.Viewer(self.d,t,im)
        try:
            v.limit=12*1024*1024
            v.show()
            self.wait(lambda:not v.pending and len(v.ready)>3)
            self.assertNotIn(2,v.ready)
            self.assertEqual(len(v.slider.find_withtag('cached')),2)
            v.scrub(55)
            self.wait(lambda:not v.pending and 55 in v.ready)
            self.assertIn(0,v.ready)
            self.assertLessEqual(v.proxy_bytes,v.limit)
            self.assertEqual(v.index,55)
        finally:v.win.destroy()

    def test_folder_double_click(self):
        g,d=self.g,self.d
        g.tasks[0]['category']='Shots'
        g.tasks[1]['category']='Shots'
        g.refresh()
        d.switch('list')
        g.update()
        tree=g.tree
        tree.yview('moveto',0)
        g.update()
        self.assertEqual(tree.folder_at(8),'Shots')
        self.assertFalse(tree.body.find_withtag('folder_rail'))
        fills=tree.body.find_withtag('folder_fill')
        self.assertTrue(fills)
        self.assertEqual(tree.body.type(fills[0]),'polygon')
        self.assertTrue(tree.body.tk.getboolean(tree.body.itemcget(fills[0],'smooth')))
        self.assertEqual(tree.body.itemcget(fills[0],'fill'),d.folder_style('Shots')[1])
        self.assertFalse(any(tree.body.type(i)=='text' for i in tree.body.find_withtag('folder_end')))
        self.assertTrue(tree.body.find_withtag('folder_end'))
        self.assertFalse(tree.identify_row(37+2*tree._rowheight+5))
        tree.selection_set('0')
        calls=[]
        def guard(*a,**kw):
            calls.append('unexpected dialog')
        with patch.object(g,'dialog',guard),patch.object(g,'inspect_render_settings',guard):
            for stamp in (17000,17060):
                tree.body.event_generate('<ButtonPress-1>',x=47,y=14,time=stamp)
                tree.body.event_generate('<ButtonRelease-1>',x=47,y=14,time=stamp+20)
                g.update()
            self.wait(lambda:not d.animations)
            self.assertEqual(d.fraction('list','Shots'),0)
            self.assertFalse(tree.selection())
            self.assertFalse(calls)

    def test_default_group(self):
        from dashboard import AUTO_DONE
        g,d=self.g,self.d
        g.tasks[18]['category']='Jade'
        g.refresh()
        g.update()
        self.assertEqual(d.category(g.tasks[18]),'Jade')
        self.assertIs(d.category(g.tasks[19]),AUTO_DONE)
        self.assertEqual(d.arrangement(3)[2][-1][3],8)
        d.switch('list')
        g.update()
        self.assertEqual(g.tree.headers[':completed'][1],8)
        g.tasks[19]['status']='等待中'
        g.refresh()
        g.update()
        self.assertEqual(g.tree.headers[':completed'][1],7)
        self.assertNotIn('19',g.tree.members)

    def test_checked(self):
        p=self.picker()
        p.query.set('a.')
        p.select(False)
        n=len(self.g.tasks)
        with patch.object(self.g,'read_folder_range',return_value=(10,25)) as read:
            p.confirm()
            self.wait(lambda:not p.win.winfo_exists())
        self.assertEqual(read.call_count,1)
        t=self.g.tasks[-1]
        self.assertEqual(len(self.g.tasks),n+1)
        self.assertEqual((t['name'],t['start'],t['end'],t['status']),('b',10,25,'等待中'))
        self.assertEqual(Path(t['output']).name,'b_render')

    def test_cancel(self):
        p=self.picker()
        n=len(self.g.tasks)
        p.close()
        self.assertEqual(len(self.g.tasks),n)

    def test_read_error(self):
        p=self.picker()
        n=len(self.g.tasks)
        with patch.object(self.g,'read_folder_range',side_effect=[(1,20),ValueError('error')]):
            p.confirm()
            self.wait(lambda:not p.busy)
        self.assertEqual(len(self.g.tasks),n)
        self.assertEqual(len(p.failed),1)
        p.close()

    def test_cursor(self):
        g=self.g
        self.d.switch('list')
        g.update()
        b=g.tree.body
        b.event_generate('<Motion>',x=10,y=25)
        self.assertEqual(str(b['cursor']),'arrow')
        self.d.list_press(NS(x=23,y=20))
        self.d.list_motion(NS(x=23,y=105))
        self.assertEqual(str(b['cursor']),'sb_v_double_arrow')
        self.d.list_release(NS(x=23,y=105))
        self.assertEqual(str(b['cursor']),'arrow')
        h=g.tree.header
        h.event_generate('<Motion>',x=g.tree.column('#0','width'),y=10)
        self.assertEqual(str(h['cursor']),'arrow')

    def test_menu(self):
        g=self.g
        t=g.tasks[0]
        t['blend']=str(self.path/'example.blend')
        g.tree.selection_set(t['id'])
        menu=task_popup.local(g,NS(x_root=100,y_root=100))
        g.update()
        self.assertTrue(menu.win.winfo_viewable())
        with patch.object(g,'open_path') as op:
            menu.run(next(i for i,row in enumerate(menu.items) if row and row[0]=='來源資料夾'))
            op.assert_called_once_with(self.path)

    @unittest.skipUnless(shutil.which('blender'),'requires Blender')
    def test_blender(self):
        p=self.picker()
        expr='import bpy; s=bpy.context.scene; s.frame_start=7; s.frame_end=41; bpy.ops.wm.save_as_mainfile(filepath='+repr(str(p.files[0][0]))+')'
        subprocess.run(['blender','-b','--factory-startup','-t','2','--python-expr',expr],check=True,stdout=subprocess.DEVNULL)
        shutil.copyfile(p.files[0][0],p.files[1][0])
        n=len(self.g.tasks)
        p.confirm()
        self.wait(lambda:not p.win.winfo_exists() or not p.busy)
        self.assertEqual(len(self.g.tasks),n+2,p.failed)
        self.assertEqual([(t['start'],t['end']) for t in self.g.tasks[-2:]],[(7,41),(7,41)])
del _Base
