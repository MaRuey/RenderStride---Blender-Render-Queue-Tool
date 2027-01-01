"""Worker communication is isolated from the renderer and Tk thread."""
import base64, copy, os, queue, secrets, socket, threading, time
from pathlib import Path
import tkinter as tk
from tkinter import filedialog
from ui_text import ttk,tr
from control_ui import Filters
from peer import Worker,Client,safe,blend_manifest,check_proxy
import wifi,json

def receive_folder(data,value):
    default=(data/'network').resolve()
    if not value:return default
    folder=Path(value)
    if not folder.is_absolute():raise ValueError('Choose an absolute folder')
    folder=folder.resolve()
    if folder==default:return default
    if not folder.is_dir() or folder==folder.parent or folder.is_relative_to(data.resolve()) or data.resolve().is_relative_to(folder):
        raise ValueError(tr('請選擇獨立的接收資料夾'))
    return folder

def receiver_status(client):
    state=client.call('status')
    if not isinstance(state,dict):raise ValueError('Invalid receiver status')
    return state

def pairing_details(address, key):
    if key.startswith(('RS1|','RSR|')):
        _,address,key=key.split('|',2)
    ip,_,port=address.partition(':')
    if not (wifi.local(ip) or ip=='127.0.0.1') or not port.isdecimal() or not 1024<=int(port)<=65535:
        raise ValueError(tr('請貼上配對資訊或填寫接收方的 IP:Port'))
    if key.count('.')!=1:raise ValueError(tr('請貼上配對資訊或填寫接收方的 IP:Port'))
    return address,key

def split_frames(start,end,workers):
    if workers<1 or end-start+1<workers:raise ValueError(tr('影格數少於電腦數'))
    size,extra=divmod(end-start+1,workers)
    ranges=[]
    for i in range(workers):
        stop=start+size+(i<extra)
        ranges.append((start,stop-1))
        start=stop
    return ranges

class Network:
    def __init__(self,app):
        self.app=app
        self.inbox=queue.Queue(32)
        self.results=queue.Queue()
        self.server=None
        self.session=None
        self.busy=False
        self.last=0
        self.rows={}
        self.client=None
        self.last_state=None
        self.active=None
        self.clients={}
        self.images={}
        self.monitor_states={}
        self.monitor_pending=set()
        self.monitor_results=queue.Queue()
        self.monitor_last=0
        self.remote_sync_last=0
        self.fold=True
        self.zoom=1.0
        self.progress=''
        app.after(150,self.poll)

    def poll(self):
        try:
            self.poll_monitors()
            for _ in range(6):
                try:session,data,out=self.inbox.get_nowait()
                except queue.Empty:break
                try:
                    if session!=self.session or not self.server:raise ValueError('Disconnected')
                    if isinstance(data,tuple):
                        self.invite.set('')
                        scope=tr('控制與下載') if self.control else tr('僅傳送')
                        ok=self.app.ui_message('askyesno','核准裝置',f"{data[0]}  ·  {scope}\n"+tr('只允許你認識的電腦。是否配對？'),parent=self.app)
                        if self.server and self.server.reverse:
                            self.message.set(('ON  '+data[0]+'  '+scope) if ok else tr('已拒絕，請停止接收後重新配對'))
                        self.audit('approved' if ok else 'denied',data[0])
                        out.put(ok)
                    else:
                        if data and data.get('action') not in ('preview','sequence','frame_preview'):self.audit(data.get('action','queue'),data.get('id',''))
                        out.put(self.handle(data))
                except Exception as exc:out.put(exc)
            while not self.results.empty():
                callback,result,on_error=self.results.get_nowait()
                self.busy=False
                if isinstance(result,Exception):
                    self.message.set(str(result))
                    if on_error:on_error(result)
                else:callback(result)
            if self.busy and self.progress:self.message.set(self.progress)
            if self.client and not self.busy and not self.app.grab_current() and time.monotonic()-self.last>3:
                self.refresh()
        finally:
            if not self.app.__dict__.get('_closing'):self.app.after(150,self.poll)

    def poll_monitors(self):
        now=time.monotonic()
        while not self.monitor_results.empty():
            address,client,state,preview=self.monitor_results.get_nowait()
            self.monitor_pending.discard(address)
            if self.clients.get(address) is not client:continue
            if isinstance(state,Exception):
                if address in self.monitor_states:self.monitor_states[address]['offline']=True
            else:
                self.monitor_states[address]=dict(state=state,received=now,offline=False)
                if preview:
                    key,encoded=preview
                    try:
                        raw=check_proxy(encoded,144,88)
                        image=tk.PhotoImage(master=self.app,data=raw,format='ppm')
                        self.app.__dict__.setdefault('remote_images',{})['remote:'+address+':'+key]=image
                    except Exception:pass
        if now-self.monitor_last>=3:
            self.monitor_last=now
            for address,client in list(self.clients.items()):
                if address in self.monitor_pending:continue
                self.monitor_pending.add(address)
                def fetch(address=address,client=client):
                    preview=None
                    try:
                        state=receiver_status(client)
                        if state.get('control') and state.get('active'):
                            try:
                                encoded=client.call('control',action='preview',id=state['active'])
                                if encoded:preview=(state['active'],encoded)
                            except Exception:pass
                    except Exception as exc:state=exc
                    self.monitor_results.put((address,client,state,preview))
                threading.Thread(target=fetch,daemon=True,name='worker-status').start()
        if now-self.remote_sync_last>=1:
            self.remote_sync_last=now
            self.sync_remotes()

    def sync_remotes(self):
        from render_info import remote_rows
        rows=remote_rows(self.monitor_states)
        old=self.app.__dict__.get('remote_cards',[])
        self.app.remote_cards=rows
        keys={t['id'] for t in rows}
        for key in list(self.app.__dict__.get('remote_images',{})):
            if key not in keys:self.app.remote_images.pop(key,None)
        if rows!=old:self.app.refresh()
        if 'board_view' in self.__dict__:self.board_view.refresh()

    def open_remote_sequence(self,row):
        client=self.clients.get(row.get('remote_address')) or self.client
        if not client:return
        task=dict(row,id=row.get('remote_id',row['id']))
        def show(frames):
            if not frames:return
            from remote_preview import RemoteSequence
            from sequence_view import Viewer
            source=RemoteSequence(client,task,frames)
            Viewer(self.app.dashboard,source.task,None,source=source)
        self.work(lambda:client.call('control',action='sequence',id=task['id']),show)

    def submit(self,session,data):
        out=queue.Queue(1)
        self.inbox.put_nowait((session,data,out))
        result=out.get(timeout=30)
        if isinstance(result,Exception):raise result
        if isinstance(data,dict) and data.get('action')=='frame_preview':
            from PIL import Image
            with Image.open(result) as picture:
                picture.thumbnail((640,640))
                picture=picture.convert('RGB')
                raw=f'P6\n{picture.width} {picture.height}\n255\n'.encode()+picture.tobytes()
            return base64.b64encode(raw).decode()
        return result

    def audit(self,event,value):
        from render_queue import DATA,stamp
        path=self.server.cache/'activity.jsonl'
        with path.open('a',encoding='utf8') as stream:
            stream.write(json.dumps([stamp(),self.server.bound_peer and self.server.bound_peer[0],str(event)[:40],str(value)[:48]])+'\n')

    def handle(self,data):
        from render_queue import tasks_from_payload,task_file_payload,stamp
        a=self.app
        jobs=[t for t in a.tasks if t.get('peer_job') and t.get('peer_session')==self.session]
        if data is None:
            keys='id name start end count status skipped use_octane attempts started ended output note blend average_seconds eta_seconds render_sample_count'.split()
            current=a.current if a.current and a.current in jobs else None
            rows=[]
            for t in jobs:
                item={k:t.get(k) for k in keys}
                item['preview']=None
                if not self.control:
                    for key in ('output','blend','note'):item[key]=''
                rows.append(item)
            visible_active=a.current if self.control else current
            if visible_active and visible_active not in jobs:
                item={k:visible_active.get(k) for k in keys}
                item.update(read_only=True,output='',blend='',note='',preview=None)
                rows.append(item)
            return dict(machine=getattr(self.server,'public_name',socket.gethostname()),armed=a.armed,summary=a.summary.get() if current else '',
                        active=visible_active['id'] if visible_active else None, rows=rows, control=self.control)
        job=data['id']
        t=next((r for r in jobs if r['id']==job),None)
        op=data.get('action')
        if not op:
            if t:return job
            if any(r['id']==job for r in a.tasks):raise ValueError('Duplicate ID')
            row=tasks_from_payload(task_file_payload([data]))[0]
            row.update(id=job,peer_job=True,peer_session=self.session,skipped=not self.control,note='Network')
            a.tasks.append(row)
            if not a.save():
                a.tasks.remove(row)
                raise ValueError('Save failed')
            a.optional('清單顯示',a.refresh)
            return job
        if op=='preview' and t and self.control:
            image=a.thumbnails.get(t.get('thumbnail'))
            if image:
                return base64.b64encode(a.thumbnail_pixels(image,144,88)).decode()
            return None
        if op in ('sequence','frame_preview'):
            if not self.control or not t:raise PermissionError('Remote preview not allowed')
            completed=t.get('completed') or {}
            from itertools import islice
            frames=sorted(islice((int(k) for k in completed if str(k).lstrip('-').isdigit() and t['start']<=int(k)<=t['end']),4096))
            if op=='sequence':return frames
            frame=data.get('frame')
            if type(frame) is not int or frame not in frames:raise ValueError('Frame unavailable')
            path=Path(completed[str(frame)])
            output=Path(t['output']).resolve()
            if path.is_symlink() or path.resolve().parent!=output or not path.is_file():raise ValueError('Unsafe preview path')
            return str(path)
        if not self.control:raise ValueError('Remote control disabled')
        if op in ('start','pause','after') and any(r not in jobs and not r.get('skipped') and r.get('status') in ('等待中','等待重試','渲染中') for r in a.tasks):
            raise ValueError('Start or pause local tasks on the receiving computer')
        if op=='server':
            if not self.app.ui_message('askyesno','Octane','允許遠端啟動本機 Octane Server？',parent=self.app):raise PermissionError('Declined')
            if a.current:raise ValueError('Render in progress')
            a.request_octane_launch(dict(request_id=secrets.token_hex(16)))
            return 'OK'
        if op=='start':
            if a.current or a.armed:raise ValueError('Queue already running')
            if any(r not in jobs and not r.get('skipped') and r['status'] in ('等待中','等待重試') for r in a.tasks):
                raise ValueError('Local jobs pending. Start locally.')
            if not a.has_renderer_path():raise ValueError('Configure Blender on worker')
            if not any(not r.get('skipped') and r['status'] in ('等待中','等待重試') for r in jobs):raise ValueError('Requeue a task first')
            import datetime as dt
            a.due=dt.datetime.strptime(data['schedule'],'%Y-%m-%d %H:%M') if data.get('schedule') else dt.datetime.now()
            a.user_paused=False
            a.armed=True
            a.runtime_save()
            return 'OK'
        if op in ('pause','after'):
            if not a.current and not any(r.get('peer_job') and r['status'] in ('等待中','等待重試') and not r.get('skipped') for r in a.tasks):raise ValueError('No network task')
            if a.current and (a.current not in jobs or job!=a.current['id']):raise ValueError('Active task changed')
            if not a.current and job:raise ValueError('Active task changed')
            if not a.current and any(r['status']=='等待重試' and r not in jobs for r in a.tasks):raise ValueError('Local retry pending')
            if op=='pause':a.stop(confirm=False)
            else:a.pause()
            return 'OK'
        if not t or job in a.editing_ids:raise ValueError('Task unavailable')
        if op=='log_path':
            from render_queue import DATA
            file=Path(t.get('log',''))
            if file.suffix!='.log' or file.resolve().parent!=(DATA/'logs').resolve():raise ValueError('No task log')
            return str(file)
        if op=='result_path':
            output=Path(t['output'])
            root=self.server.cache/'jobs'/job/'output'
            if t['status']!='完成' or not output.resolve().is_relative_to(root.resolve()) or not output.resolve().is_relative_to(self.server.cache):
                raise ValueError('Only finished network output is available')
            return str(output)
        if op=='info':return t.get('render_settings') or (a.__dict__.get('active_render_settings') if a.current is t else None)
        if op=='cancel' and a.current is t:
            a.stop(confirm=False,cancel_task=True)
            return 'OK'
        if a.current is t and op!='duplicate':raise ValueError('Task is rendering')
        if op in ('resume','restart') and t.get('cancel_requested'):t.pop('cancel_requested')
        if op in ('up','down'):
            idx=jobs.index(t)
            other=idx+(-1 if op=='up' else 1)
            if 0<=other<len(jobs):
                i,j=a.tasks.index(t),a.tasks.index(jobs[other])
                a.tasks[i],a.tasks[j]=a.tasks[j],a.tasks[i]
            a.runtime_save()
            a.optional('清單顯示',a.refresh)
            return 'OK'
        if op in ('up','down','skip','octane','resume','restart','remove'):
            action={'up':lambda:a.move(-1),'down':lambda:a.move(1),'skip':a.toggle_skip,'octane':a.toggle_local_octane,
                    'resume':a.reset,'restart':a.restart_selected,'remove':a.remove}[op]
            if op in ('resume','restart'):
                choice=data.get('output_choice')
                import output_policy
                if choice not in ('overwrite','new',None):
                    raise ValueError('Choose overwrite or a new folder before remote requeue')
            a._peer_target=t
            try:
                action()
                if op in ('resume','restart') and choice is not None:
                    output_policy.authorize(t,choice)
                    a.save()
            finally:a._peer_target=None
        elif op=='cancel':
            if t['status']=='完成':raise ValueError('Already complete')
            t.update(status='已取消',ended=stamp())
        elif op in ('edit','duplicate'):
            if op=='edit' and all(data[k]==t.get(k,False) for k in ('start','end','use_octane')):
                if not isinstance(data['name'],str) or not data['name'].strip():raise ValueError('Invalid name')
                t['name']=data['name'].strip()
                a.runtime_save()
                a.optional('清單顯示',a.refresh)
                return 'OK'
            row=tasks_from_payload(task_file_payload([dict(t,**{k:data[k] for k in ('name','start','end','use_octane')})]))[0]
            row.update(peer_job=True,peer_session=self.session,note='Network')
            if op=='duplicate':
                row['output']=str(self.server.cache/'jobs'/row['id']/'output')
                a.tasks.append(row)
            else:
                row.update(id=job,skipped=t.get('skipped',False))
                t.clear()
                t.update(row)
        else:raise ValueError('Unsupported action')
        a.runtime_save()
        a.optional('清單顯示',a.refresh)
        return 'OK'

    def work(self,fn,done,on_error=None):
        if self.busy:return
        self.progress=''
        self.busy=True
        self.message.set('…')
        def run():
            try:result=fn()
            except Exception as e:result=e
            self.results.put((done,result,on_error))
        threading.Thread(target=run,daemon=True).start()

    def listen(self):
        if self.server:
            server=self.server
            self.session=self.server=None
            threading.Thread(target=server.close,daemon=True).start()
            self.invite.set('')
            self.bind.configure(state='normal')
            self.port_entry.configure(state='normal')
            self.callback_entry.configure(state='normal')
            for widget in self.storage_controls:widget.configure(state='normal')
            self.allow_box.configure(state='normal')
            self.listen_button.configure(text='開始接收')
            self.message.set('OFF')
            return
        try:
            from render_queue import DATA
            self.app_data=DATA.resolve()
            cache=receive_folder(DATA,self.storage.get().strip())
            shared=self.shared.get().strip()
            if shared and not Path(shared).is_dir():raise ValueError('Invalid shared folder')
            if shared and (self.app_data.is_relative_to(Path(shared).resolve()) or Path(shared).resolve().is_relative_to(self.app_data)):
                raise ValueError('Choose a dedicated project folder')
            if shared and (cache.is_relative_to(Path(shared).resolve()) or Path(shared).resolve().is_relative_to(cache)):
                raise ValueError(tr('接收位置與共用目錄不可重疊'))
            if not self.app.ui_message('askyesno','網路協作','只將密鑰交給可信任的使用者。對方可傳送專案並查看網路任務。開放控制後，對方可啟動佇列、操作網路任務及下載輸出。',parent=self.win):return
            session=secrets.token_hex(12)
            self.control=self.allow.get()
            ip=self.bind.get().strip()
            if not (wifi.local(ip) or ip=='127.0.0.1'):raise ValueError('Choose a private IPv4 address')
            if not 1024<=int(self.port.get())<=65535:raise ValueError('Port 1024–65535')
            self.save_alias()
            target=self.callback_ip.get().strip()
            if target and not wifi.local(target):raise ValueError('Enter the controller private IPv4 address')
            reverse=(target,int(self.port.get())) if target else None
            self.server=Worker((ip,int(self.port.get())),cache,shared,lambda d:self.submit(session,d),approve=lambda addr:self.submit(session,(addr,)),reverse=reverse)
            self.session=session
            mode='RSR' if reverse else 'RS1'
            self.invite.set(f'{mode}|{ip}:{self.server.server_port}|{self.server.invite}')
            self.callback_entry.configure(state='disabled')
            for widget in self.storage_controls:widget.configure(state='disabled')
            self.server.public_name=self.alias.get()
            self.bind.configure(state='disabled')
            self.port_entry.configure(state='disabled')
            self.allow_box.configure(state='disabled')
            self.listen_button.configure(text='停止接收')
            self.message.set('ON  '+self.bind.get()+':'+self.port.get()+('  + Control' if self.control else '  Receive only'))
            if reverse:self.message.set(tr('等待主控方')+' '+target+':'+self.port.get())
            self.storage.set(str(cache))
            (DATA/'receive-folder.txt').write_text(str(cache),encoding='utf8')
        except ImportError:self.message.set('python -m pip install cryptography')
        except Exception as exc:self.message.set(str(exc))

    def draw_cards(self,event=None):
        from dashboard import box,label,totals
        c,d=self.cards,self.app.dashboard
        c.configure(bg=d.base);c.delete('all')
        w=c.winfo_width()
        if 'board_view' in self.__dict__:self.board_view.refresh()
        if w<300:return
        rows=list(self.rows.values())
        done,total=totals(rows)
        entries=[('全部任務',str(len(rows)),0),('已渲染幀數',f'{done:,} / {total:,}',1),('總幀進度',f'{done/max(1,total):.1%}',3)]
        for slot,(title,value,k) in enumerate(entries):
            l=slot*(w+10)//3+1;r=(slot+1)*(w+10)//3-11
            box(c,l,1,r,76,d.base,d.line)
            c.create_oval(l+15,17,l+22,24,fill=d.colors[k],outline='')
            label(c,l+31,21,tr(title),d.muted)
            label(c,l+15,51,value,d.text,22,True)

    def select_card(self,e):
        self.filters.kind=None
        self.filters.apply(True)

    def clear_worker(self):
        if self.machine.exists('worker'):self.machine.delete('worker')
        for key in self.table.get_children():self.table.delete(key)
        self.rows={}
        self.remote(None)
        self.filters.update([])

    def remote(self,row):
        old=self.app.__dict__.get('remote_card')
        self.app.remote_card=None
        if row:
            self.app.remote_card=dict(row,id='remote:'+row['id'],remote=self.last_state['machine'],status='渲染中')
        if old!=self.app.remote_card:self.app.dashboard.refresh()

    def save_alias(self):
        from render_queue import DATA
        name=self.alias.get().strip()[:32] or socket.gethostname()
        self.alias.set(name)
        if self.server:self.server.public_name=name
        (DATA/'device-name.txt').write_text(name,encoding='utf8')

    def connect(self):
        if self.busy:return
        try:
            reverse=self.key.get().strip().startswith('RSR|')
            address,key=pairing_details(self.address.get().strip(),self.key.get().strip())
            self.address.set(address)
            c=Client(address,key)
            if address in self.clients or any(x.pin==c.pin for x in self.clients.values()):
                raise ValueError('Already connected')
            if reverse:
                ip=self.controller_ip.get()
                if not wifi.local(ip):raise ValueError('Choose a private IPv4 address')
                c.wait_for_worker(ip,int(address.split(':')[1]))
            def paired(state):
                self.clients[c.address]=c
                self.key.set('')
                self.activate(c,state)
            def failed(exc):
                c.close()
                if reverse and isinstance(exc,TimeoutError):
                    self.message.set(tr('回連逾時，請確認主控 IP、連接埠及私人網路防火牆'))
            self.work(lambda:receiver_status(c),paired,failed)
            if reverse:self.message.set(tr('等待回連')+' '+ip+':'+address.split(':')[1])
        except Exception as exc:self.message.set(str(exc))

    def activate(self,c,state=None):
        self.client=c
        self.last_state=None
        self.active=None
        self.clear_worker()
        self.images.clear()
        self.targets.configure(values=list(self.clients))
        self.targets.set(c.address if c else '')
        if state is not None:self.display(state)
        elif c:self.refresh()
        else:self.message.set('OFF')

    def switch(self,event):
        if self.busy:
            self.targets.set(self.client.address if self.client else '')
            return
        self.activate(self.clients[self.targets.get()])

    def disconnect(self):
        if self.busy or not self.client:return
        address=self.client.address
        self.client.close()
        self.clients.pop(address,None)
        self.monitor_states.pop(address,None)
        self.activate(next(iter(self.clients.values()),None))

    def refresh(self):
        if not self.client or self.busy:return
        self.last=time.monotonic()
        c=self.client
        def fetch():
            return receiver_status(c)
        def status_done(state):
            if self.client is c:self.display(state)
        def failed(exc):
            if self.client is not c:return
            if isinstance(exc,PermissionError):
                self.disconnect()
                return
            self.clear_worker()
            self.last=time.monotonic()+5
        self.work(fetch,status_done,failed)

    def display(self,state):
        if self.client:self.monitor_states[self.client.address]=dict(state=state,received=time.monotonic(),offline=False)
        self.sync_remotes()
        self.active=state['active']
        self.last_state=state
        current=next((r for r in state['rows'] if r['id']==state['active']),{})
        self.remote(current)
        info=(state['machine'],'在線','執行中' if current else '排程／等待中' if state['armed'] else '閒置',current.get('name','—'),(str(current['count'])+'/'+str(current['end']-current['start']+1)) if current else '—','允許' if state['control'] else '未開啟')
        self.machine.badges={'worker':{'online':3,'state':1 if current else 3,'accept':3 if state['control'] else 0}}
        if self.machine.exists('worker'):self.machine.item('worker',values=info)
        else:self.machine.insert('','end',iid='worker',values=info)
        self.rows={r['id']:r for r in state['rows']}
        self.message.set(state['machine']+'  '+('▶ ' if state['armed'] else 'Ⅱ ')+tr(state['summary']))
        self.relabel()

    def relabel(self):
        entries=[]
        for i,(key,r) in enumerate(self.rows.items()):
            image=''
            values=(r['name'],str(r['start'])+'–'+str(r['end']),self.app.task_status(r),self.app.octane_checkmark(r),r.get('count',0),r.get('attempts',0),*__import__('render_info').labels(r),r['output'])
            entries.append((key,r['status']=='完成',dict(values=values,image=image,tags=('skipped',) if r.get('skipped') else ())))
        self.app.update_task_table(self.table,entries,'peer')
        self.filters.update(list(self.rows.values()))
        if 'board_view' in self.__dict__:self.board_view.refresh()

    def zoom_table(self,event):
        self.zoom=max(.6,min(2,round(self.zoom+(.1 if event.delta>0 else -.1),1)))
        self.table.set_zoom(self.zoom)
        self.table._rowheight=max(36,round(48*self.zoom))
        return 'break'

    def table_click(self,event):
        key=self.table.identify_row(event.y)
        if key==':completed':
            self.app.completed_folded['peer']=self.table.item(key,'open')
            self.table.item(key,open=not self.table.item(key,'open'))
            return 'break'
        if key and self.table.identify_column(event.x)=='#4':
            x,y,w,h=self.table.bbox(key,'octane')
            if self.app.in_octane_box(event,x,y,w,h,self.table.octane_box_size):self.action('octane')

    def export(self):
        from render_queue import task_file_payload,save_json
        selected=self.table.selection()
        rows=[self.rows[k] for k in selected if k in self.rows] or list(self.rows.values())
        if not rows:return
        path=filedialog.asksaveasfilename(parent=self.win,defaultextension='.json')
        if path:save_json(Path(path),task_file_payload(rows))

    def peer_label(self,client):
        state=self.monitor_states.get(client.address,{}).get('state',{})
        return f"{state.get('machine','')}  ·  {client.address}"

    def choose_dispatch(self,selected=None):
        from folder_import import FolderPicker
        a=self.app
        peers=[c for addr,c in self.clients.items()
               if addr in self.monitor_states and not self.monitor_states[addr].get('offline')]
        if not peers:
            self.open_settings()
            return
        w=a.themed_dialog()
        w.title('派發至遠端電腦…')
        w.transient(self.win)
        ttk.Label(w,text='接收電腦').pack(anchor='w',padx=18,pady=(16,4))
        target=ttk.Combobox(w,values=[self.peer_label(c) for c in peers],state='readonly',width=48)
        target.current(peers.index(self.client) if self.client in peers else 0)
        target.pack(fill='x',padx=18,pady=(0,12))
        jobs=copy.deepcopy(selected if selected is not None else a.selected_tasks())
        def choose(mode):
            client=peers[target.current()]
            w.destroy()
            if mode=='tasks':
                batch=jobs
            else:
                if mode=='folder':
                    path=filedialog.askdirectory(parent=self.win,mustexist=True)
                else:
                    path=filedialog.askopenfilename(parent=self.win,filetypes=[('Blender','*.blend')])
                if not path:return
                picker=FolderPicker(a,[path],remote=True)
                picker.win.transient(self.win)
                picker.show()
                batch=picker.remote_jobs
            if batch:self.send(True,jobs=batch,client=client)
        if jobs and not any(t.get('peer_job') for t in jobs):
            ttk.Button(w,text=tr('派發所選任務')+f' ({len(jobs)})',command=lambda:choose('tasks'),style='Primary.TButton').pack(fill='x',padx=18,pady=5)
        if selected is None:
            for mode,title in [('file','選擇單一 .blend'),('folder','選擇資料夾…')]:
                ttk.Button(w,text=title,command=lambda m=mode:choose(m)).pack(fill='x',padx=18,pady=5)
        ttk.Button(w,text='取消',command=w.destroy).pack(anchor='e',padx=18,pady=12)
        a.show_centered(w,self.win)
        w.grab_set()

    def send(self,copy_files,split=False,*,jobs=None,client=None):
        a=self.app
        client=client or self.client
        if not client:return
        if self.busy:
            a.ui_message('showinfo','傳送專案','網路忙碌中，請稍後再試。',parent=self.win)
            return
        source=a.selected()
        tasks=copy.deepcopy(jobs if jobs is not None else [source] if source else [])
        if not tasks or any(t.get('peer_job') for t in tasks):
            self.message.set(tr('請先選擇任務'))
            return
        task=tasks[0]
        if not a.ui_message('askyesno','派發前檢查',
                '請先在 Blender 執行 File → External Data → Pack Resources，然後儲存 .blend。\n僅傳送 .blend，快取、影片等外部資源需另行提供給接收端。\nRenderStride 不會自動打包 Blender 資源。已準備好並繼續派發？',parent=self.win):
            return
        def progress(value):self.progress=value
        if not copy_files:
            root=filedialog.askdirectory(parent=self.win,initialdir=str(Path(task['blend']).parent),title=tr('選擇專案根目錄'))
            if root and self.clients.get(client.address) is client:
                self.work(lambda:client.send(task,root,False,secrets.token_hex(16),progress),lambda _:self.refresh())
            return
        root=Path(task['blend']).parent
        peers=list(self.clients.values())
        def ready():
            return (not a.current and not a.armed and source in a.tasks and source==task
                    and not task.get('peer_job') and task['status']=='等待中'
                    and not task.get('completed') and task['id'] not in a.editing_ids)
        if split:
            if not ready():
                self.message.set(tr('請先停止佇列並選擇未開始的本機任務'))
                return
            try:ranges=split_frames(task['start'],task['end'],len(peers)+1)
            except ValueError as exc:
                self.message.set(str(exc))
                return
        def transfer(manifests):
            if self.clients.get(client.address) is not client or self.monitor_states.get(client.address,{}).get('offline'):
                a.ui_message('showerror','傳送專案','接收端已離線，請重新連線。',parent=self.win)
                return
            def run():
                for index,(row,manifest) in enumerate(zip(tasks,manifests)):
                    try:
                        client.send(row,Path(row['blend']).parent,True,secrets.token_hex(16),progress,manifest)
                    except Exception as exc:
                        raise ValueError(f"{index}/{len(tasks)}  ·  {row['name']}  ·  {exc}") from exc
            def done(_):
                self.activate(client)
                a.ui_message('showinfo','傳送專案',tr('已派發任務')+f'  {len(tasks)}\n'+self.peer_label(client),parent=self.win)
            self.work(run,done,failed)
        def failed(exc):
            a.ui_message('showerror','傳送專案',str(exc),parent=self.win)
        def distribute(manifest):
            from render_queue import tasks_from_payload,task_file_payload
            if not ready() or peers!=list(self.clients.values()) or self.busy:
                self.message.set('Queue or connections changed. Review again.')
                return
            parts=[dict(task,start=i,end=j,inherit_start=False,inherit_end=False) for i,j in ranges]
            local=tasks_from_payload(task_file_payload(parts[:1]))[0]
            local['note']=tr('本機分段')
            old=source.get('skipped',False)
            source['skipped']=True
            a.tasks.insert(a.tasks.index(source)+1,local)
            if not a.save():
                a.tasks.remove(local)
                source['skipped']=old
                self.message.set('Save failed')
                return
            a.refresh()
            def dispatch():
                report=[]
                for peer,part in zip(peers,parts[1:]):
                    try:
                        peer.send(part,root,True,secrets.token_hex(16),lambda p:setattr(self,'progress',p),manifest)
                        result='OK'
                    except Exception as exc:result='Check queue: '+str(exc)
                    report.append(f"{peer.address}   {part['start']}–{part['end']}   {result}")
                return '\n'.join(report)
            self.work(dispatch,lambda report:a.ui_message('showinfo','分配影格',report,parent=self.win))
        def review(manifests):
            if split:
                names=[tr('本機分段')]+[peer.address for peer in peers]
                plan='\n'.join(f'{name}   {i}–{j}' for name,(i,j) in zip(names,ranges))
            else:plan=self.peer_label(client)
            w=a.themed_dialog()
            w.title('傳送專案')
            w.transient(self.win)
            size=sum(v[1] for m in manifests for v in m.values())
            ttk.Label(w,text=tr('確認傳送清單')+f'    {len(tasks)}     {size/1048576:.2f} MB').pack(anchor='w',padx=18,pady=12)
            ttk.Label(w,text='僅傳送 .blend，不包含外部素材及渲染結果。').pack(padx=18)
            if split:plan+='\n'+tr('原任務將略過，請分別啟動各台佇列。')
            ttk.Label(w,text=plan,localize=False).pack(anchor='w',padx=18,pady=6)
            box=tk.Listbox(w,width=83,height=16,relief='flat',bg=a.dashboard.base,fg=a.dashboard.text)
            box.pack(fill='both',expand=True,padx=16,pady=10)
            for row in tasks:
                path=Path(row['blend'])
                box.insert('end',f"{path.name}    {row['start']}–{row['end']}    {path.parent}")
            scroll=ttk.Scrollbar(w,orient='horizontal',command=box.xview)
            scroll.pack(fill='x',padx=16)
            box.configure(xscrollcommand=scroll.set)
            ttk.Button(w,text='確認傳送',command=lambda:(w.destroy(),distribute(manifests[0]) if split else transfer(manifests)),style='Primary.TButton').pack(side='right',padx=12,pady=10)
            ttk.Button(w,text='取消',command=w.destroy).pack(side='right')
            a.show_centered(w,self.win)
            w.grab_set()
        def prepare():
            from render_queue import DATA
            manifests=[]
            for row in tasks:
                path=Path(row['blend'])
                if path.resolve().is_relative_to((DATA/'network').resolve()):raise ValueError('Private application data')
                manifests.append(blend_manifest(path))
            return manifests
        self.work(prepare,review,failed)

    def action(self,op):
        if self.busy or not self.client:return
        sel=self.table.selection()
        row=self.rows.get(sel[0]) if sel else None
        args=dict(action=op,id=row['id'] if row else '')
        if op=='server':
            pass
        elif op in ('pause','after'):args['id']=self.active or ''
        elif op=='start':args['schedule']=self.schedule.get().strip()
        elif not row:return
        if row and row.get('read_only'):
            self.message.set('此任務僅供查看，請在接收端操作。');return
        if op in ('remove','cancel','pause','start') and not self.app.ui_message('askyesno','網路協作','確認執行遠端操作？',parent=self.win):return
        if op in ('duplicate','edit'):
            self.editor(row,args)
            return
        if op=='copy':
            # Remote paths are display-only. Never probe a peer-supplied UNC path.
            draft={k:row[k] for k in ('name','start','end','use_octane')}
            draft.update(blend='',output='')
            self.app.dialog(initial=draft)
            return
        if op=='log':
            c=self.client
            def show_log(text):
                win=self.app.themed_dialog()
                win.title('工作日誌')
                widget=tk.Text(win,width=96,height=26,wrap='word')
                widget.pack(fill='both',expand=True)
                widget.insert('end',text)
                widget.configure(state='disabled')
                widget.see('end')
                self.app.show_centered(win,self.win)
            self.work(lambda:c.call('log',id=row['id']),show_log)
            return
        if op=='download':
            dest=filedialog.askdirectory(parent=self.win)
            if dest:
                c=self.client
                self.work(lambda:c.download(row['id'],Path(dest)),lambda path:self.app.open_path(path))
            return
        if op in ('resume','restart'):
            choice=self.app.choose_output(row,parent=self.win)
            if choice is None:return
            args['output_choice']=choice
        self.command(args)

    def command(self,args):
        client=self.client
        if not client:return
        def done(value):
            if args['action']=='info':
                from render_queue import format_render_settings
                self.app.ui_message('showinfo','渲染設定檢查',format_render_settings(value) if value else '未取得',parent=self.win)
            self.refresh()
        self.work(lambda:client.call('control',**args),done)

    def editor(self,row,args):
        w=self.app.themed_dialog()
        w.transient(self.win)
        w.title('編輯任務' if args['action']=='edit' else '複製')
        fields={}
        for i,(k,label) in enumerate([('name','任務名稱'),('start','起始幀'),('end','結束幀（包含）')]):
            ttk.Label(w,text=label).grid(row=i,column=0,padx=10,pady=8)
            fields[k]=tk.StringVar(w,value=row[k])
            ttk.Entry(w,textvariable=fields[k],width=35).grid(row=i,column=1,padx=12)
        octane=tk.BooleanVar(w,value=bool(row['use_octane']))
        ttk.Checkbutton(w,text='使用 Octane',variable=octane).grid(row=3,column=1)
        client=self.client
        def commit():
            if client is not self.client:return
            try:args.update(name=fields['name'].get(),start=int(fields['start'].get()),end=int(fields['end'].get()),use_octane=octane.get())
            except ValueError:return
            w.destroy()
            self.command(args)
        ttk.Button(w,text='儲存',command=commit).grid(row=4,column=1,pady=10)
        self.app.show_centered(w,self.win)
        w.grab_set()

    def open_settings(self):
        panel=self.panel
        panel.withdraw()
        panel.transient(self.win)
        self.app.show_centered(panel,self.win)
        panel.lift()
        panel.focus_set()

    def show(self):
        if hasattr(self,'win'):
            self.win.deiconify()
            self.win.lift()
            return
        w=self.win=self.app.themed_dialog()
        w.title('網路協作（實驗性）')
        w.protocol('WM_DELETE_WINDOW',lambda:(self.panel.withdraw(),w.withdraw()))
        w.geometry('1160x760')
        w.minsize(1020,650)
        panel=self.panel=self.app.themed_dialog()
        panel.title('連線設定（實驗性）')
        panel.transient(w)
        panel.protocol('WM_DELETE_WINDOW',panel.withdraw)
        from ui_text import DisplayVar
        self.message=DisplayVar(w)
        self.invite=tk.StringVar(w)
        self.allow=tk.BooleanVar(w)
        def line(parent):
            f=ttk.Frame(parent)
            f.pack(fill='x',pady=4,padx=8)
            return f
        def button(f,label,fn):
            b=ttk.Button(f,text=label,command=fn,width=0,style='Primary.TButton' if label in ('連線','傳送專案','連線設定') else 'Tool.TButton')
            b.pack(side='left',padx=3)
            return b
        def field(f,label,value,width):
            ttk.Label(f,text=label).pack(side='left',padx=4)
            v=tk.StringVar(w,value=value)
            ttk.Entry(f,textvariable=v,width=width).pack(side='left')
            return v
        head=line(w)
        ttk.Label(head,text='網路中控（實驗性）',font=(self.app.faces[1],-21)).pack(side='left',padx=6)
        self.targets=ttk.Combobox(head,state='readonly',width=24)
        self.targets.pack(side='left',padx=8)
        self.targets.bind('<<ComboboxSelected>>',self.switch)
        button(head,'分配影格',lambda:self.send(True,split=True))
        ttk.Button(head,text='連線設定',command=self.open_settings,style='Primary.TButton').pack(side='right')
        ttk.Button(head,text='立即更新',command=lambda:self.refresh() if self.client and not self.busy else None,style='Flat.TButton').pack(side='right',padx=6)
        def section(title,hint):
            group=ttk.LabelFrame(panel,text=title,padding=8)
            group.pack(fill='x',padx=12,pady=8)
            ttk.Label(group,text=hint).pack(anchor='w',padx=8,pady=4)
            return group
        receiver=section('B / C   接收方｜負責渲染','先開始接收，再複製配對資訊給主控方。收到要求後請核准。')
        f=line(receiver)
        from render_queue import DATA
        path=DATA/'device-name.txt'
        self.alias=field(f,'電腦名稱',path.read_text(encoding='utf8') if path.is_file() else socket.gethostname(),26)
        button(f,'儲存',self.save_alias)
        ttk.Label(f,text='配對密鑰限一台裝置，10 分鐘內有效').pack(side='left',padx=5)
        f=line(receiver)
        ips=wifi.adapters() or ['127.0.0.1']
        ttk.Label(f,text='接收 IP').pack(side='left')
        self.bind=ttk.Combobox(f,values=ips,width=16)
        self.bind.current(0)
        self.bind.pack(side='left')
        self.port=field(f,'Port','47921',6)
        self.port_entry=f.winfo_children()[-1]
        self.allow_box=ttk.Checkbutton(f,text='允許遠端控制',variable=self.allow)
        self.allow_box.pack(side='left',padx=6)
        self.listen_button=button(f,'開始接收',self.listen)
        def copy_key():
            if not self.invite.get():return
            w.clipboard_clear()
            token=self.invite.get()
            w.clipboard_append(token)
            def clear_secret():
                try:
                    if w.clipboard_get()==token:w.clipboard_clear()
                except tk.TclError:pass
            w.after(60000,clear_secret)
        button(f,'複製配對資訊',copy_key)
        f=line(receiver)
        self.callback_ip=field(f,'回連主控 IP（直接連線請留空）','',16)
        self.callback_entry=f.winfo_children()[-1]
        f=line(receiver)
        saved=DATA/'receive-folder.txt'
        self.storage=field(f,'接收儲存位置',saved.read_text(encoding='utf8') if saved.is_file() else str(DATA/'network'),48)
        self.storage_controls=[f.winfo_children()[-1]]
        self.storage_controls.append(button(f,'選擇…',lambda:self.storage.set(filedialog.askdirectory(parent=panel) or self.storage.get())))
        self.storage_controls.append(button(f,'預設',lambda:self.storage.set(str(DATA/'network'))))
        f=line(receiver)
        self.shared=field(f,'共用目錄（僅共用路徑指派）','',38)
        self.storage_controls.append(f.winfo_children()[-1])
        self.storage_controls.append(button(f,'選擇…',lambda:self.shared.set(filedialog.askdirectory(parent=panel) or self.shared.get())))
        controller=section('A   主控方｜分派任務','貼上接收方的配對資訊，按下連線。每台接收方各配對一次。')
        f=line(controller)
        self.key=tk.StringVar(w)
        ttk.Label(f,text='配對資訊').pack(side='left')
        ttk.Entry(f,textvariable=self.key,show='*',width=46).pack(side='left')
        button(f,'連線',self.connect)
        button(f,'中斷連線',self.disconnect)
        f=line(controller)
        self.address=field(f,'手動 IP:Port（僅舊版密鑰需要）','',24)
        f=line(controller)
        ttk.Label(f,text='主控 IP').pack(side='left')
        self.controller_ip=ttk.Combobox(f,values=ips,state='readonly',width=16)
        self.controller_ip.current(0)
        self.controller_ip.pack(side='left')
        ttk.Label(f,text='回連時選擇主控 IP，再按連線。').pack(side='left',padx=6)
        ttk.Label(panel,textvariable=self.message,wraplength=720).pack(padx=12,pady=12)
        from smooth_table import SmoothTaskTable
        self.cards=tk.Canvas(w,height=78,highlightthickness=0,cursor='hand2')
        self.cards.pack(fill='x',padx=10,pady=4)
        self.cards.bind('<Configure>',self.draw_cards)
        self.cards.bind('<Button-1>',self.select_card)
        self.machine=SmoothTaskTable(w,columns=('name','online','state','current','progress','accept'))
        self.machine._rowheight=42
        self.machine.column('#0',width=0,minwidth=0)
        self.machine.empty='尚無連線電腦'
        self.machine.body.configure(height=44)
        self.machine.pack(fill='x',padx=10,pady=6)
        for key,title,width in zip(self.machine.columns,['電腦','連線','佇列狀態','目前任務','進度','遠端控制'],[196,120,145,225,130,130]):
            self.machine.heading(key,text=title)
            self.machine.column(key,width=width)
        self.machine.apply_theme(**self.app.tree.colors)
        self.machine.palette=self.app.dashboard.colors,self.app.dashboard.tints
        f=line(w)
        button(f,'傳送專案',self.choose_dispatch)
        button(f,'共用路徑指派',lambda:self.send(False))
        self.schedule=field(f,'開始時間','',18)
        for label,op in [('開始佇列','start'),('暫停目前任務','pause'),('完成本項後暫停','after')]:
            button(f,label,lambda o=op:self.action(o))
        for group in [[('編輯','edit'),('複製','duplicate'),('↑','up'),('↓','down'),('略過／恢復','skip'),('Octane','octane'),('重新排入','resume'),('從頭重排','restart'),('取消','cancel'),('移除','remove')],[('渲染設定檢查','info'),('複製至本機','copy'),('下載輸出','download'),('工作日誌','log'),('開啟 Octane Server','server')]]:
            f=line(w)
            for label,op in group:button(f,label,lambda o=op:self.action(o))
        button(f,'匯出選取任務',self.export)
        self.filters=Filters(w,self.app)
        self.filters.on_draw=self.draw_cards
        f=ttk.Frame(w)
        f.pack(fill='both',expand=True,padx=10)
        cols=('name','range','state','octane','count','attempts','average','eta','output')
        self.table_frame=f
        self.table=SmoothTaskTable(f,columns=cols)
        self.filters.table=self.table
        self.table.empty='尚無遠端任務'
        self.table.set_zoom(self.app.text_percent.get()/100)
        self.table._rowheight=max(48,round(36*self.app.text_percent.get()/100))
        self.table.column('#0',width=0,minwidth=0)

        for col,label,width in zip(cols,['任務','幀範圍','狀態','Octane','完成幀','嘗試','平均秒／幀','ETA','輸出資料夾'],[180,100,140,80,90,70,110,120,360]):
            self.table.column(col,width=width)
            self.table.heading(col,text=label)
        for axis,side,fill in [('x','bottom','x'),('y','right','y')]:
            scroll=ttk.Scrollbar(f,orient='horizontal' if axis=='x' else 'vertical',command=getattr(self.table,axis+'view'))
            scroll.pack(side=side,fill=fill)
            self.table.configure(**{axis+'scrollcommand':scroll.set})
        import task_popup
        self.table.bind('<Button-3>',lambda e:task_popup.remote(self.app,self.table,e,self))
        self.table.bind('<Control-MouseWheel>',self.zoom_table)
        self.table.bind('<Button-1>',self.table_click,add='+')
        def open_row(e):
            row=self.table.identify_row(e.y)
            if not row or row==':completed' or getattr(self.table,'pressed_row',None)!=row:return 'break'
            if self.table.identify_column(e.x)=='#4':return self.table_click(e)
            if self.table.selection()==(row,):self.action('download' if self.rows.get(row,{}).get('status')=='完成' else 'edit')
            return 'break'
        self.table.bind('<Double-1>',open_row)
        self.table.apply_theme(**self.app.tree.colors)
        self.table.pack(fill='both',expand=True)
        from network_board import NetworkBoard
        self.board_view=NetworkBoard(self,w)
        modes=line(w)
        modes.pack(before=self.table_frame)
        def view(mode):
            self.board_view.frame.pack_forget();self.table_frame.pack_forget()
            target=self.board_view.frame if mode=='board' else self.table_frame
            target.pack(fill='both',expand=True,before=self.network_hint)
            self.board_view.refresh()
        button(modes,'任務看板',lambda:view('board'))
        button(modes,'詳細清單',lambda:view('list'))
        button(modes,'序列預覽',lambda:self.open_remote_sequence(self.rows.get(next(iter(self.table.selection()),''),{})) if self.table.selection() else None)
        self.network_hint=ttk.Label(w,text='雙擊任務：設定 · 雙擊已完成任務：下載輸出 · 點縮圖：序列預覽',style='Muted.TLabel')
        self.network_hint.pack(fill='x',padx=14,pady=4)
        ttk.Label(w,textvariable=self.message,wraplength=980).pack(fill='x',padx=10,pady=8)
        self.app.show_centered(w)
