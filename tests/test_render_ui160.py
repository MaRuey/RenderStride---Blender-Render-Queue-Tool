import copy
import os
from pathlib import Path
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import tkinter as tk
import base64
from queue import Queue
from threading import Thread

import test_ui as base_ui
from ui_text import set_language, tr


@unittest.skipUnless(os.environ.get('DISPLAY') or os.name=='nt','Needs graphical desktop')
class RenderUI160(unittest.TestCase):
    setUp=base_ui.UITests.setUp
    tearDown=base_ui.UITests.tearDown

    def test_first_frame_thumbnail_live_sequence_and_metrics(self):
        from PIL import Image
        from sequence_view import Viewer
        a=self.app;t=a.tasks[0]
        root=Path(self.tmp.name)
        first=root/'frame_0001.png';second=root/'frame_0002.png'
        Image.new('RGB',(80,60),'#6ab1be').save(first)
        t.update(status='渲染中',end=10,count=1,thumbnail=str(root/'thumb.png'),completed={'1':str(first)},
                 average_seconds=12.8,eta_seconds=None)
        a.current=t
        a.capture_thumbnail(t,str(first))
        deadline=time.monotonic()+5
        while not (root/'thumb.png').exists() and time.monotonic()<deadline:
            a.update();time.sleep(.01)
        a.thumbnail(t,available=True)
        a.refresh();a.dashboard.switch('board');a.update()
        self.assertTrue(any(hit[3] is t for hit in a.dashboard.thumbs))
        self.assertIn('12.8 s/frame',a.tree.set(t['id'],'average'))
        self.assertEqual(a.tree.set(t['id'],'eta'),'Estimating…')
        viewer=Viewer(a.dashboard,t,a.thumbnail(t))
        self.assertTrue(hasattr(viewer,'button'))
        Image.new('RGB',(80,60),'#b1b86e').save(second)
        t['completed']['2']=str(second)
        viewer.follow_frames();a.update()
        self.assertEqual([n for n,_ in viewer.rows],[1,2])
        self.assertEqual(len(viewer.request[3]),5)
        viewer.win.destroy();a.current=None

    def test_completed_activation_and_output_choice(self):
        a=self.app;t=a.tasks[0]
        a.tree.selection_set(t['id'])
        t['status']='完成'
        with patch.object(a,'open_output') as output,patch.object(a,'edit') as edit:
            a.activate_task(t);output.assert_called_once();edit.assert_not_called()
        t['status']='等待中'
        with patch.object(a,'edit') as edit:
            a.activate_task(t);edit.assert_called_once()
        def choose():
            win=a.grab_current()
            def find(w):
                for child in w.winfo_children():
                    if getattr(child,'_raw_text',None)=='另建資料夾':return child
                    found=find(child)
                    if found:return found
            find(win).invoke()
        a.after(100,choose)
        self.assertEqual(a.choose_output(t),'new')

    def test_multi_receiver_overview_and_network_board(self):
        a=self.app;a.show_network();a.update();n=a.network
        row=dict(a.tasks[0],status='渲染中',count=2,average_seconds=4.2,eta_seconds=20)
        row2=dict(a.tasks[1],status='渲染中',count=1)
        state=dict(machine='Receiver A',active=row['id'],rows=[row],armed=True,control=False,summary='')
        state2=dict(machine='Receiver B',active=row2['id'],rows=[row2],armed=True,control=False,summary='')
        n.monitor_states={'A':dict(state=state,received=time.monotonic()),'B':dict(state=state2,received=time.monotonic()-20)}
        original=copy.deepcopy(a.tasks)
        n.sync_remotes();a.update()
        self.assertEqual(len(a.remote_cards),2)
        self.assertEqual(a.tasks,original)
        for t in a.remote_cards:self.assertTrue(a.tree.exists(t['id']))
        stale=a.remote_cards[1]
        self.assertEqual(a.tree.set(stale['id'],'eta'),'Stale data')
        n.rows={row['id']:row};n.last_state=state
        n.filters.update([row]);n.table_frame.pack_forget()
        n.board_view.frame.pack(fill='both',expand=True,before=n.network_hint)
        n.board_view.refresh();a.update()
        texts=[n.board_view.board.itemcget(i,'text') for i in n.board_view.board.find_all() if n.board_view.board.type(i)=='text']
        self.assertTrue(any('4.2 s/frame' in text for text in texts))
        a.tree.selection_set(a.remote_cards[0]['id'])
        self.assertEqual(a.selected_tasks(),[])
        received=n.monitor_states['A']['received']
        a.toggle_language();a.update()
        self.assertEqual(n.monitor_states['A']['received'],received)
        self.assertIn('4.2 秒／幀',n.table.set(row['id'],'average'))
        self.assertEqual(a.tree.heading('average'),'平均秒／幀')
        self.assertIn('4.2 秒／幀',a.tree.set(a.remote_cards[0]['id'],'average'))

    def test_authorized_remote_frame_proxy_over_loopback(self):
        from PIL import Image
        from test_pairing import paired
        a=self.app;a.show_network();a.update();n=a.network
        folder=Path(self.tmp.name)/'frames';folder.mkdir()
        image=folder/'frame_0001.png';Image.new('RGB',(1280,960),'#63aabb').save(image)
        t=a.tasks[0]
        t.update(peer_job=True,peer_session='proxy-test',output=str(folder),status='渲染中',
                 completed={'1':str(image)},count=1)
        n.session='proxy-test';n.control=True
        n.server,client=paired(self,Path(self.tmp.name)/'worker',lambda data:n.submit('proxy-test',data))
        def request(**kwargs):
            results=Queue()
            def run():
                try:results.put(client.call(**kwargs))
                except Exception as exc:results.put(exc)
            Thread(target=run,daemon=True).start()
            deadline=time.monotonic()+8
            while results.empty() and time.monotonic()<deadline:a.update();time.sleep(.01)
            self.assertFalse(results.empty(),'Remote proxy request timed out')
            return results.get_nowait()
        self.assertIsInstance(request(op='status'),dict)
        self.assertEqual(request(op='control',action='sequence',id=t['id']),[1])
        encoded=request(op='control',action='frame_preview',id=t['id'],frame=1)
        self.assertIsInstance(encoded,str)
        pixels=base64.b64decode(encoded)
        self.assertTrue(pixels.startswith(b'P6\n640 480\n255\n'))
        self.assertLess(len(pixels),640*640*3+256)
        self.assertIsInstance(request(op='control',action='frame_preview',id=t['id'],frame=2),Exception)
        n.control=False
        self.assertIsInstance(request(op='control',action='sequence',id=t['id']),Exception)
        n.server=None

    def test_dispatch_requires_resource_preparation_confirmation(self):
        a=self.app;a.show_network();a.update();n=a.network
        a.tree.selection_set(a.tasks[0]['id'])
        n.client=SimpleNamespace(address='fixture')
        try:
            with patch.object(a,'ui_message',return_value=False) as prompt,patch('network_ui.filedialog.askdirectory') as directory:
                n.send(True)
                directory.assert_not_called()
                self.assertIn('Pack Resources',prompt.call_args.args[2])
                self.assertIn('does not pack Blender resources automatically',tr(prompt.call_args.args[2]))
        finally:n.client=None

    def test_receiver_never_listens_without_controller_ip(self):
        a=self.app
        a.show_network()
        n=a.network
        with patch('network_ui.Worker') as worker:
            n.callback_ip.set('')
            n.listen()
            worker.assert_not_called()
            self.assertIsNone(n.server)
            self.assertIn('IP',n.receiver_note.get())

    def test_join_from_receiver_tab(self):
        from peer import Controller
        a=self.app
        a.show_network()
        n=a.network
        n.open_settings()
        def wait(condition):
            end=time.monotonic()+7
            while not condition() and time.monotonic()<end:
                a.update()
                time.sleep(.02)
            self.assertTrue(condition(),n.controller_note.get()+' '+n.receiver_note.get())
        n.controller_ip.set('127.0.0.1')
        n.callback_ip.set('127.0.0.1')
        with patch('network_ui.wifi.local',return_value=True),patch('network_ui.Controller',side_effect=lambda ip:Controller(ip,0)):
            n.host_button.invoke()
            self.addCleanup(n.hub.close)
            n.tabs.select(1)
            with patch('network_ui.PORT',n.hub.address[1]):
                n.listen_button.invoke()
            self.addCleanup(n.server.close)
        wait(lambda:n.requests and n.invite.get())
        self.assertFalse(n.clients)
        n.tabs.select(0)
        n.key.set(n.invite.get())
        def approve():
            dialog=a.grab_current()
            if dialog is None:
                a.after(30,approve)
                return
            children=[dialog]
            for widget in children:
                children.extend(widget.winfo_children())
                if getattr(widget,'_raw_text',None)=='允許連線':
                    widget.invoke()
                    return
            dialog.destroy()
        a.after(30,approve)
        n.pair_controls[1].invoke()
        wait(lambda:len(n.clients)==1 and not n.invite.get())
        self.assertFalse(n.last_state['control'])
        self.assertEqual(n.devices.size(),1)
        n.disconnect_selected()
        wait(lambda:n.server is None)
        n.stop_controller()

    def test_receive_folder_is_local_and_persisted(self):
        import tempfile
        import render_queue
        a=self.app
        a.show_network()
        n=a.network
        with tempfile.TemporaryDirectory() as folder, patch.object(a,'ui_message',return_value=True),patch('network_ui.Worker') as worker:
            n.storage.set(folder)
            n.callback_ip.set('192.168.0.116')
            n.listen()
            self.assertEqual((render_queue.DATA/'callback-ip.txt').read_text(encoding='utf8'),'192.168.0.116')
            self.assertEqual(worker.call_args.args[1],Path(folder).resolve())
            self.assertEqual(worker.call_args.args[2],'')
            self.assertEqual(Path((render_queue.DATA/'receive-folder.txt').read_text(encoding='utf8')),Path(folder).resolve())
            self.assertTrue(all(str(w['state'])=='disabled' for w in n.storage_controls))
            n.listen()
            self.assertTrue(all(str(w['state'])=='normal' for w in n.storage_controls))
