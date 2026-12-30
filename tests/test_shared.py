import unittest,sys,tempfile,os
from pathlib import Path
from unittest.mock import patch,Mock
from types import SimpleNamespace as NS
import tkinter as tk
import render_queue as app
from dashboard import lane,totals
from smooth_table import rounded
from ui_text import tr

class Counts(unittest.TestCase):
    def test_scope(self):
        jobs=[dict(status=s,count=n,start=1,end=100) for s,n in [('等待中',0),('渲染中',20),('完成',100),('已暫停',40),('失敗',1),('等待重試',30)]]
        jobs[-1]['skipped']=True
        self.assertEqual([lane(t) for t in jobs],[0,1,3,4,4,2])
        self.assertEqual(totals(jobs),(120,300))
        jobs[2]['skipped']=True
        self.assertEqual(totals(jobs),(20,200))
        self.assertEqual(totals(jobs[2:]),(0,0))

@unittest.skipUnless(os.name=='nt' or os.environ.get('DISPLAY'),'needs display')
class Board(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=tempfile.TemporaryDirectory()
        cls.path=Path(cls.tmp.name)
        cls.mockers=[patch.object(app,'DATA',cls.path),patch.object(app.App,'create_tray',return_value=None),patch.object(app.App,'setup_blender',lambda a:None,create=True),patch.dict(os.environ,{'LOCALAPPDATA':cls.tmp.name})]
        for m in cls.mockers:m.start()
        cls.g=app.App()
        cls.errors=[]
        cls.g.report_callback_exception=lambda *args:cls.errors.append(args)
        cls.g.geometry('1240x820')
        cls.g.update()

    @classmethod
    def tearDownClass(cls):
        cls.g.tasks=[]
        cls.g.close()
        for m in reversed(cls.mockers):m.stop()
        cls.tmp.cleanup()
        # Reclaim references to the test interpreter before later tests run
        # their render worker threads and trigger cyclic garbage collection.
        cls.g=None
        cls.mockers=[]
        import gc
        gc.collect()
        if cls.errors:raise AssertionError(cls.errors)

    def setUp(self):
        g=self.g
        g.tasks=[dict(name='Job '+str(i),status=('等待中' if i<18 else '完成'),skipped=9<=i<18,id=str(i),output='D:/Out',blend='D:/path.blend',count=0,start=1,end=100) for i in range(27)]
        g.refresh()
        g.tree.selection_set(())
        self.d=d=g.dashboard
        d.switch('board')
        d.offsets=[0]*5
        d.refresh()
        g.update()

    def test_center_square(self):
        from visuals import square
        for w,h in [(150,50),(50,150)]:
            im=tk.PhotoImage(master=self.g,width=w,height=h)
            im.put('red',to=(0,0,w,h))
            x,y=(w-50)//2,(h-50)//2
            im.put('green',to=(x,y,x+50,y+50))
            out=square(im,64)
            self.assertEqual((out.width(),out.height()),(64,64))
            self.assertTrue(out.transparency_get(0,0))
            for p in [(1,32),(62,32),(32,1),(32,62)]:self.assertEqual(out.get(*p),im.get(x,y))
            self.assertEqual(im.get(0,0),(255,0,0))

    def test_open_full(self):
        d,g=self.d,self.g
        self.assertGreater(d.step(1),d.step(0))
        self.assertEqual(len(set(d.step(i) for i in (0,2,3,4))),1)
        im=tk.PhotoImage(master=g,width=160,height=80)
        im.put('red',to=(0,0,160,80))
        im.put('green',to=(40,0,120,80))
        path=str(self.path/'test.png')
        im.write(path,format='png')
        g.tasks[18]['thumbnail']=path
        g.refresh()
        g.update()
        x,y,s,t,_=d.thumbs[0]
        e=NS(x=x+s//2,y=y+s//2)
        d.hover_image(e)
        self.assertTrue(d.board.find_withtag('magnifier'))
        d.hover_image()
        self.assertFalse(d.board.find_withtag('magnifier'))
        d.pick(e)
        d.release(e)
        g.update()
        v=d.viewer
        try:
            c=next(child for child in v.winfo_children() if isinstance(child,tk.Canvas))
            g.after(120,g.quit)
            g.mainloop()
            self.assertLessEqual(abs(c.photo.width()-2*c.photo.height()),1)
            self.assertEqual(c.photo.get(1,20),(255,0,0))
        finally:v.destroy()

    def test_all_task_distribution(self):
        g=self.g
        g.tasks=[dict(name='Test',id=str(i),status='完成' if i<17 else '等待中',
                      skipped=i>=18,start=1,end=593 if i<16 else 601 if i==16 else 300,count=0,
                      output='D:/Out',blend='test.blend') for i in range(33)]
        g.refresh()
        g.update()
        c=self.d.stats
        texts=[c.itemcget(i,'text') for i in c.find_all() if c.type(i)=='text']
        for item in ('33','15','17','1','10,089','300','97.1%'):
            self.assertIn(item,texts)
        self.assertTrue(any('10,389' in t for t in texts))
        g.tasks=[]
        g.refresh()
        g.update()

    def test_offsets(self):
        d=self.d
        for i in (0,2,3):
            self.assertTrue(d.bars[i].winfo_ismapped())
            d.scroll_to('moveto',.4,index=i)
            self.assertGreater(d.offsets[i],0)
        copy=d.offsets[:]
        d.scroll_to('moveto',0,index=2)
        self.assertEqual(d.offsets,[copy[0],0,0,copy[3],0])

    def test_drag(self):
        g,d=self.g,self.d
        c=d.board
        for event,x,y in [('<Button-1>',d.columns[2][0]+30,65),('<B1-Motion>',45,52)]:
            c.event_generate(event,x=x,y=y,time=9010)
        self.assertTrue(c.find_withtag('guide'))
        c.event_generate('<ButtonRelease-1>',x=45,y=52,time=9360)
        self.assertEqual(g.tasks[0]['id'],'9')
        self.assertFalse(g.tasks[0]['skipped'])
        c.event_generate('<Button-1>',x=44,y=58,time=11100)
        c.event_generate('<B1-Motion>',x=40,y=280,time=11200)
        c.event_generate('<ButtonRelease-1>',x=40,y=280,time=11300)
        self.assertEqual(g.tasks[1]['id'],'9')
        self.assertFalse(c.find_withtag('guide'))

    def test_list_drag(self):
        g,d=self.g,self.d
        d.switch('list')
        g.update()
        tree=g.tree
        tree.yview('moveto',0)
        d.list_press(NS(x=40,y=12))
        d.list_release(NS(x=40,y=2*tree._rowheight-12))
        self.assertEqual(g.tasks[1]['id'],'0')
        d.query.set('Job 23')
        tree._layout()
        self.assertEqual(tree._flat,['23'])

    def test_drop(self):
        f=self.path/'動畫.blend'
        f.touch()
        with patch.object(self.g,'dialog') as fn:
            self.d.import_files([str(f),str(f.with_suffix('.txt'))],2)
            fn.assert_called_once()
            self.assertEqual(fn.call_args.kwargs['initial']['drop_lane'],2)
            self.assertEqual(fn.call_args.kwargs['initial']['blend'],str(f))
        self.assertFalse(self.g.adding_task)

    def test_preview_and_language(self):
        g=self.g
        src=tk.PhotoImage(master=g,width=160,height=90)
        src.put('#3355cc',to=(0,0,160,90))
        pic=rounded(src,120,64)
        self.assertTrue(pic.transparency_get(0,0))
        self.assertFalse(pic.transparency_get(20,20))
        self.assertFalse(src.transparency_get(0,0))
        self.assertEqual(tr('已略過'),'Skipped')
        g.toggle_language()
        self.assertEqual(tr('已略過'),'已略過')
        g.toggle_language()
        g.toggle_ui_theme()
        g.update()
        self.assertTrue(self.d.brand_icons['dark'].transparency_get(0,0))
        g.toggle_ui_theme()

    def test_alert(self):
        g=self.g
        def cancel():
            for w in g.winfo_children():
                if isinstance(w,tk.Toplevel) and w.winfo_viewable() and w.title()=='TEST':w.destroy()
        g.after(80,cancel)
        self.assertFalse(g.ui_message('askyesno','TEST','Message',g))

    def test_real_drop_dialog(self):
        g=self.g
        f=self.path/'shot.blend'
        f.touch()
        def fill():
            win=g.grab_current()
            if not win:return
            def visit(widget):
                for child in widget.winfo_children():
                    yield child
                    yield from visit(child)
            fields=list(visit(win))
            for child in fields:
                if child.winfo_class()=='TEntry' and not child.get():child.insert(0,'1')
            button=next(child for child in fields if child.winfo_class()=='TButton' and child.cget('text')==tr('儲存任務'))
            button.invoke()
        g.after(100,fill)
        def cancel():
            if g.grab_current():g.grab_current().destroy()
        timer=g.after(1500,cancel)
        with patch.object(g,'ui_message'):
            self.d.import_files([str(f)],2)
        g.after_cancel(timer)
        self.assertEqual(g.tasks[-1]['blend'],str(f))
        self.assertTrue(g.tasks[-1]['skipped'])
