"""Real Tk integration: pixel scrolling, bilingual dialogs, safe task controls.

Run on a graphical desktop. Headless CI uses xvfb-run.
"""
import json
import os
from pathlib import Path
import queue
import tempfile
import time
import tkinter as tk
import unittest
from unittest import mock
import render_queue as app
from ui_text import tr, set_language
from test_core import Harness, task, Var


@unittest.skipUnless(os.environ.get('DISPLAY') or os.name == 'nt', 'A graphical display is required')
class UITests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.old_data=app.DATA
        app.DATA=Path(self.tmp.name)
        set_language('zh_TW')
        tray = mock.patch.object(app.App,'create_tray',return_value=None)
        tray.start()
        self.addCleanup(tray.stop)
        scan = mock.patch.object(app.discovery,'scan',return_value=[])
        scan.start()
        self.addCleanup(scan.stop)
        self.app=app.App(); self.app.dashboard.switch('list'); self.app.geometry('1240x820+80+70'); self.app.update()
        for _ in range(20):
            if 'setup_prompt' in self.app.__dict__:break
            time.sleep(.01)
            self.app.update()
        self.errors=[]
        self.app.report_callback_exception=lambda *args:self.errors.append(args)
        self.app.tasks=[task(Path(self.tmp.name), f'Task {i}') for i in range(40)]
        self.app.refresh();self.app.update()

    def tearDown(self):
        a=self.app
        a._closing=True
        for timer in a.tk.splitlist(a.tk.call('after','info')): a.tk.call('after','cancel',timer)
        if a.__dict__.get('checkpoint_saver'):a.checkpoint_saver.close()
        if a.tray is not None: a.tray.close()
        a.destroy();app.DATA=self.old_data;self.tmp.cleanup()
        self.assertFalse(self.errors)

    @unittest.skipUnless(os.name=='nt','Windows shell drag and drop')
    def test_shell_drop(self):
        import ctypes as C
        import uuid
        from file_drop import Point, P, U
        a=self.app
        d=a.dashboard
        d.switch('board')
        a.update()
        d.draw_board()
        target=d.drop_target
        enter,over,leave,drop=target.callbacks[3:]
        shell=C.WinDLL('shell32')
        def guid(value):
            return (C.c_ubyte*16).from_buffer_copy(uuid.UUID(value).bytes_le)
        def method(obj,index,*args):
            methods=C.cast(obj,C.POINTER(C.POINTER(P)))[0]
            return C.WINFUNCTYPE(C.c_long,P,*args)(methods[index])
        item_id=guid('43826d1e-e718-42ee-bc55-a1e261c37bfe')
        handler=guid('b8c0bd9f-ed24-455c-83e6-d5390c4fe8c4')
        iid=guid('0000010e-0000-0000-c000-000000000046')
        f=Path(self.tmp.name)/'demo.blend'
        f.touch()
        def point(k):
            return Point(d.board.winfo_rootx()+int(sum(d.columns[k])/2),d.board.winfo_rooty()+72)
        def pump():
            a.after(100,a.quit)
            a.mainloop()
        for path,k in [(f,0),(f.parent,2)]:
            item=P()
            obj=P()
            self.assertEqual(shell.SHCreateItemFromParsingName(str(path),None,C.byref(item_id),C.byref(item)),0)
            try:
                self.assertEqual(method(item,3,P,P,P,P)(item,None,C.byref(handler),C.byref(iid),C.byref(obj)),0)
                effect=U(1)
                with mock.patch.object(d,'import_files') as receive:
                    enter(None,obj,0,point(k),C.byref(effect))
                    self.assertEqual(effect.value,1)
                    self.assertIsNone(d.guide)
                    pump()
                    self.assertIsNotNone(d.guide)
                    over(None,0,point(3),C.byref(effect))
                    self.assertEqual(effect.value,0)
                    leave(None)
                    pump()
                    self.assertIsNone(d.guide)
                    receive.assert_not_called()
                    effect.value=1
                    enter(None,obj,0,point(k),C.byref(effect))
                    drop(None,obj,0,point(k),C.byref(effect))
                    receive.assert_not_called()
                    pump()
                    receive.assert_called_once()
                    paths,column=receive.call_args.args
                    self.assertEqual(([Path(p) for p in paths],column),([path],k))
            finally:
                if obj.value:
                    method(obj,2)(obj)
                method(item,2)(item)

    def test_local_cmd(self):
        a=self.app
        bar=next(w for w in a.log_window.winfo_children() if w.winfo_class()=='TFrame')
        entry=next(w for w in bar.winfo_children() if w.winfo_class()=='TEntry')
        button=next(w for w in bar.winfo_children() if w.winfo_class()=='TButton')
        with mock.patch.object(a,'ui_message') as prompt,mock.patch('desktop.threading.Thread') as thread:
            entry.insert(0,'echo RenderStride')
            button.invoke()
            prompt.assert_not_called()
            self.assertEqual(thread.call_args.kwargs['args'],('echo RenderStride',))
            thread.return_value.start.assert_called_once()

    def test_rename_and_full_title(self):
        from types import SimpleNamespace
        a=self.app
        row=a.tasks[0]
        row.update(status='完成',count=2,thumbnail='thumb.png',completed={'1':'a','2':'b'},inherit_end=True)
        title='長名稱 Shot_1234567890_'*10
        expected=dict(row,name=title)
        def rename():
            win=a.grab_current()
            fields=[w for frame in win.winfo_children() for w in frame.winfo_children()]
            entry=next(w for w in fields if w.winfo_class()=='TEntry')
            entry.delete(0,'end')
            entry.insert(0,title)
            next(w for w in fields if getattr(w,'_raw_text',None)=='儲存任務').invoke()
        a.after(100,rename)
        a.dialog(row)
        self.assertEqual(row,expected)
        d=a.dashboard
        d.switch('board')
        a.update()
        d.draw_board()
        c=d.board
        d.title_hints=[]
        d.card_title(20,65,title,120)
        self.assertTrue(c.itemcget(c.find_all()[-1],'text').endswith('...'))
        d.hover_image(SimpleNamespace(x=30,y=65))
        self.assertIn(title,[c.itemcget(t,'text') for t in c.find_withtag('full_title') if c.type(t)=='text'])
        d.hover_image()
        self.assertFalse(c.find_withtag('full_title'))

    def test_three_nodes(self):
        from peer import Controller
        from test_pairing import request
        from network_ui import split_frames
        a=self.app
        a.show_network()
        a.update()
        n=a.network
        for _ in range(2):
            n.open_settings()
            a.update()
            self.assertTrue(n.panel.winfo_viewable())
            n.panel.withdraw()
        def wait():
            deadline=time.monotonic()+12
            while n.busy and time.monotonic()<deadline:
                a.update()
                time.sleep(.01)
            self.assertFalse(n.busy)
        base=Path(self.tmp.name)
        n.hub=Controller('127.0.0.1',0)
        self.addCleanup(n.hub.close)
        queues=[[],[]]
        for i,rows in enumerate(queues):
            def submit(data,rows=rows):
                if data is None:return dict(machine='Test',active=None,armed=False,control=False,rows=[],summary='')
                rows.append(data)
                return data['id']
            worker,client=request(self,base/str(i),submit,hub=n.hub)
            n.update_devices()
            n.key.set(worker.code)
            n.pair()
            wait()
        self.assertEqual(len(n.clients),2,n.message.get())
        n.targets.current(0)
        n.switch(None)
        wait()
        self.assertEqual(n.client.label,n.targets.get())
        with tempfile.TemporaryDirectory() as temp:
            src=Path(temp)
            row=task(src,'Render',1,10)
            Path(row['blend']).write_bytes(b'fixture')
            a.tasks=[row]
            a.refresh()
            a.tree.selection_set(row['id'])
            with mock.patch('network_ui.filedialog.askdirectory',return_value=temp),mock.patch.object(a,'ui_message'):
                n.send(True,split=True)
                wait()
                dialog=a.grab_current()
                self.assertIsNotNone(dialog,n.message.get())
                next(b for b in dialog.winfo_children() if getattr(b,'_raw_text',None)=='確認傳送').invoke()
                wait()
            self.assertTrue(row['skipped'])
            parts=[a.tasks[1],queues[0][0],queues[1][0]]
            self.assertEqual([(r['start'],r['end']) for r in parts],[(1,4),(5,7),(8,10)])
            self.assertEqual(split_frames(-2,0,3),[(-2,-2),(-1,-1),(0,0)])
            with self.assertRaises(ValueError):split_frames(1,2,3)
            # Dispatch the original to the second receiver without switching first.
            import task_popup
            a.tree.selection_set(row['id'])
            popup=task_popup.local(a,mock.Mock(x_root=120,y_root=100))
            popup.run(next(i for i,item in enumerate(popup.items) if item and item[0]=='派發至遠端電腦…'))
            picker=a.grab_current()
            combo=next(w for w in picker.winfo_children() if w.winfo_class()=='TCombobox')
            combo.current(1)
            with mock.patch.object(a,'ui_message',return_value=True):
                next(w for w in picker.winfo_children() if w.winfo_class()=='TButton').invoke()
                wait()
                review=a.grab_current()
                next(w for w in review.winfo_children() if getattr(w,'_raw_text',None)=='確認傳送').invoke()
                wait()
            self.assertEqual([len(q) for q in queues],[1,2])
            self.assertEqual((queues[1][-1]['start'],queues[1][-1]['end']),(1,10))
        n.disconnect()
        wait()
        self.assertEqual(len(n.clients),1)
        self.assertEqual(n.client.call('status')['machine'],'Test')
        n.stop_controller()
        self.assertFalse(n.clients)
        self.assertIsNone(n.client)

    def test_board_selection_filter_and_progress(self):
        a=self.app
        d=a.dashboard
        for t,state in zip(a.tasks,('完成','失敗','渲染中')):
            t['status']=state
        a.tasks[3]['skipped']=True
        a.refresh()
        d.switch('board')
        a.update()
        self.assertEqual(d.counts,[36,1,1,1,1])
        d.board.event_generate('<Button-1>',x=42,y=66,time=1000)
        a.update()
        self.assertIs(a.selected(),a.tasks[4])
        d.query.set('Task 39')
        a.update()
        self.assertIsNone(a.selected())
        self.assertEqual(d.groups[0],[a.tasks[39]])
        self.assertEqual(len(a.tasks),40)
        d.switch('board',3)
        a.update()
        # The first 36 pixels now hold the automatic folder, not the task.
        left,top,_,_,row=d.targets[0]
        self.assertIs(row,a.tasks[0])
        d.board.event_generate('<Button-1>',x=int(left+22),y=int(top+20),time=2000)
        a.update()
        self.assertIs(a.selected(),a.tasks[0])
        d.switch('list')
        a.update()
        self.assertTrue(a.tree.item(':completed','open'))
        self.assertIs(a.selected(),a.tasks[0])

    def test_board_scroll_and_small_window(self):
        a=self.app
        d=a.dashboard
        d.switch('board')
        a.geometry('1080x580')
        a.update()
        d.scroll_to('moveto',.5)
        offset=d.offset
        self.assertGreater(offset,0)
        a.toggle_language()
        a.toggle_ui_theme()
        a.refresh()
        a.update()
        self.assertEqual(d.offset,offset)
        self.assertGreater(d.board.winfo_height(),200)
        self.assertTrue(d.overlay.winfo_ismapped())
        self.assertEqual(a.queue_payload()['view_mode'],'board')

    def test_height_and_setup(self):
        a=self.app
        self.assertTrue(a.setup_prompt.winfo_viewable())
        with mock.patch.object(app.filedialog,'askopenfilename',return_value=app.sys.executable):
            def visit(w):
                for child in w.winfo_children():
                    if isinstance(child,app.ttk.Button) and child.cget('text')==tr('選擇 blender.exe'):
                        child.invoke()
                        return True
                    if visit(child):return True
            self.assertTrue(visit(a.setup_prompt))
        self.assertTrue(a.has_renderer_path())
        self.assertFalse(a.setup_prompt.winfo_exists())
        a.height_field.set(70)
        a.change_height()
        a.update()
        self.assertEqual(a.tree._rowheight,70)
        before=a.tree.winfo_height()
        a.split.sash_place(0,0,200)
        a.save_split()
        a.update()
        self.assertLess(a.tree.winfo_height(),before)
        a.save()
        data=json.loads((app.DATA/'queue.json').read_text())
        self.assertEqual(data['row_px'],70)
        self.assertLess(data['list_fraction'],1)
        self.assertEqual(data['blender'],app.sys.executable)

    def test_scroll_is_pixel_based_and_refresh_keeps_position(self):
        a=self.app;tree=a.tree
        tree.yview('moveto',.123);a.update();one=tree._y
        tree.yview('moveto',.124);a.update();two=tree._y
        self.assertGreater(two,one);self.assertLess(two-one,tree._rowheight)
        a.tasks[0]['count']=1;a.refresh();a.update()
        self.assertAlmostEqual(tree._y,two)
        tree.xview('moveto',.124);a.update();x=tree._x
        a.refresh();a.update();self.assertAlmostEqual(tree._x,x)
        self.assertEqual(tree.header.winfo_y(),0)

    def test_ctrl_wheel_scales_rows_text_and_thumbnails_without_a_process(self):
        a=self.app;image=tk.PhotoImage(master=a,width=80,height=40);image.put('#aaaaaa',to=(0,0,80,40))
        path='cached.png';a.tasks[0]['thumbnail']=path
        a.thumbnail_sources={path:image};a.thumbnails[path]=image
        a.tree.body.focus_force();a.update()
        initial=(a.tree._rowheight,abs(a.tree.font.cget('size')))
        current=a.tasks[1];a.current=current;a.armed=True
        with mock.patch.object(app.subprocess,'Popen') as popen:
            a.tree.body.event_generate('<Control-MouseWheel>',delta=120,x=200,y=100);a.update()
            popen.assert_not_called()
        self.assertGreater(a.tree._rowheight,initial[0]);self.assertGreater(abs(a.tree.font.cget('size')),initial[1])
        self.assertIs(a.thumbnails[path],image)
        self.assertEqual(a.tree.column("#0","width"),0)
        self.assertIs(a.current,current);self.assertTrue(a.armed)
        for _ in range(30):a.set_list_zoom(3)
        self.assertEqual(a.list_zoom,2.0)
        a.set_list_zoom(.1);self.assertEqual(a.list_zoom,.6)

    def test_language_switch_preserves_selection_queue_and_user_paths(self):
        a=self.app;selected=a.tasks[3]
        selected['name']='完成';selected['blend']='D:/任務/完成.blend'
        a.tree.selection_set(selected['id']);a.current=a.tasks[0];a.armed=True
        a.summary.set('等待編輯中的任務儲存；佇列保持啟動。')
        self.assertEqual(a.ui_language,'en')
        a.toggle_language();a.toggle_language();a.update()
        self.assertEqual(a.start_button.cget('text'),'Start queue')
        self.assertEqual(a.selected()['id'],selected['id'])
        self.assertEqual(a.selected()['name'],'完成');self.assertEqual(a.selected()['blend'],'D:/任務/完成.blend')
        self.assertIs(a.current,a.tasks[0]);self.assertTrue(a.armed)
        self.assertNotIn('等待',a.tk.globalgetvar(a.summary._name))
        self.assertEqual(a.tree.item(selected['id'],'values')[0],'完成')

    def test_log_hidden_then_centered_and_close_does_not_stop_render(self):
        a=self.app
        self.assertFalse(a.log_window.winfo_viewable())
        before=a.tree.winfo_height()
        a.append_log('hidden log test\n')
        self.assertNotIn('hidden log test', a.log.get('1.0', 'end'))
        a.show_work_log();a.update()
        self.assertIn('hidden log test', a.log.get('1.0', 'end'))
        self.assertTrue(a.log_window.winfo_viewable())
        self.assertLess(abs((a.log_window.winfo_rootx()+a.log_window.winfo_width()/2)-(a.winfo_rootx()+a.winfo_width()/2)),3)
        self.assertLess(abs((a.log_window.winfo_rooty()+a.log_window.winfo_height()/2)-(a.winfo_rooty()+a.winfo_height()/2)),3)
        a.current=a.tasks[0];a.armed=True;a.log_window.withdraw();a.update()
        self.assertTrue(a.current);self.assertTrue(a.armed);self.assertEqual(a.tree.winfo_height(),before)

    def test_settings_draft_never_changes_active_watchdog(self):
        a=self.app;a.show_settings();a.update()
        values=a.settings_window.draft_values
        values['stall'].set('0');values['blender'].set('changed')
        self.assertEqual(a.stall.get(),'10');self.assertNotEqual(a.blender.get(),'changed')
        a.settings_window.destroy();a.update()
        self.assertEqual(a.stall.get(),'10')

    def test_completed_fold_and_octane_click(self):
        a=self.app;first=a.tasks[0];first['status']='完成'
        a.refresh();a.update();tree=a.tree
        self.assertIn(':completed',tree.get_children());self.assertEqual(tree.parent(first['id']),':completed')
        self.assertFalse(tree.item(':completed','open'))
        tree.see(':completed');a.update()
        x,y,w,h=tree.bbox(':completed','name')
        tree.body.event_generate('<Button-1>',x=int(max(10,x+15)),y=int(y+h/2));a.update()
        self.assertTrue(tree.item(':completed','open'))
        tree.see(a.tasks[1]['id']);a.update()
        # Bring Octane column into the viewport and click twice inside its box.
        x,y,w,h=tree.bbox(a.tasks[1]['id'],'octane')
        if x+w>tree.body.winfo_width():tree.xview('scroll',15,'units');a.update()
        x,y,w,h=tree.bbox(a.tasks[1]['id'],'octane')
        for i in range(2):
            tree.body.event_generate('<Button-1>',x=int(x+w/2),y=int(y+h/2), time=1000+1000*i);tree.body.event_generate('<ButtonRelease-1>',x=int(x+w/2),y=int(y+h/2),time=1100+1000*i);a.update()
            self.assertEqual(bool(a.tasks[1].get('use_octane')), i == 0, (i, a.status.get(), tree.bbox(a.tasks[1]['id'],'octane')))
        self.assertFalse(a.tasks[1].get('use_octane',False))

    def test_no_lan_components_or_personal_default_paths(self):
        a=self.app
        self.assertNotIn('lan_sync',a.__dict__);self.assertNotIn('company_tab',a.__dict__)
        self.assertEqual(a.octane_server.get(),'')
        self.assertNotIn('received_dispatches',a.queue_payload())

    @unittest.skipIf(os.name == 'nt', 'POSIX subprocess fixture')
    def test_live_ui_actions_during_render_keep_queue_running(self):
        from test_render_isolation import FAKE
        a=self.app
        fake=Path(self.tmp.name)/'fake_blender'
        fake.write_text(FAKE.replace('time.sleep(.015)', 'time.sleep(.06)'))
        fake.chmod(0o755)
        a.blender.set(str(fake));a.fail_stop.set(False)
        a.tasks=[task(Path(self.tmp.name),'Render A',1,12),task(Path(self.tmp.name),'Render B',13,18)]
        a.capture_thumbnail=mock.Mock(side_effect=OSError('preview unavailable'))
        a.start()
        deadline=time.monotonic()+5
        while not a.current and time.monotonic()<deadline:a.update();time.sleep(.01)
        self.assertIsNotNone(a.current)
        current=a.current
        a.toggle_language();a.toggle_ui_theme();a.set_list_zoom(1.2)
        a.show_work_log();a.log_window.withdraw()
        a.show_settings();a.settings_window.destroy()
        a.tree.yview('moveto',.1)
        a.tasks.append(task(Path(self.tmp.name),'Added while rendering',19,20));a.refresh()
        self.assertIs(a.current,current);self.assertTrue(a.armed)
        deadline=time.monotonic()+10
        while (a.current or a.armed) and time.monotonic()<deadline:a.update();time.sleep(.01)
        self.assertEqual([t['status'] for t in a.tasks],['完成']*3)
        self.assertTrue((Path(self.tmp.name)/'Added while rendering'/'frame_0020.png').is_file())
        self.assertFalse(a.user_paused)

    def test_light_theme_and_english_settings(self):
        a=self.app;a.toggle_ui_theme();a.toggle_ui_theme();a.show_settings();a.update()
        self.assertEqual(a.ui_theme,'light')
        def scan(widget):
            yield widget
            for child in widget.winfo_children():yield from scan(child)
        for w in scan(a.settings_window):
            try: text=str(w.cget('text'))
            except tk.TclError:continue
            self.assertFalse(any('\u4e00'<=c<='\u9fff' for c in text),text)


class RecoveryGuardTests(unittest.TestCase):
    def test_old_negative_probe_cannot_stop_render_after_a_new_frame(self):
        h=Harness();h.current={'id':'job','name':'A'};h.proc=mock.Mock();h.terminate_render=mock.Mock()
        h.octane_watch=dict(pending=True,progress=10,activity=10);h.last_progress=11;h.last_activity=11
        h.finish_octane_watch('port_down');h.terminate_render.assert_not_called()
        self.assertNotIn('octane_server_down',h.current)

    def test_blender_open_action_is_blocked_while_rendering(self):
        h=Harness();h.current={'id':'job'};h.selected=lambda:dict(blend='x.blend');h.open_path=mock.Mock();h.ui_message=mock.Mock()
        h.open_blend();h.open_path.assert_not_called();h.ui_message.assert_called_once()

