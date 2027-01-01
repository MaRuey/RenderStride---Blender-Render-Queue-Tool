"""Pick .blend files, inspect selected scenes serially and save a single queue update."""
from pathlib import Path
from queue import Queue, Empty
from threading import Event, Thread
import os
import tkinter as tk
from ui_text import ttk, tr
from smooth_table import SmoothTaskTable


def discover(roots, recursive=False, remote=False):
    if remote:
        from peer import excluded
    files, errors = {}, []
    def visit(p):
        try:
            if p.suffix.lower() == '.blend' and p.is_file():
                if remote and (excluded(p) or p.is_symlink() or getattr(p.lstat(),'st_file_attributes',0)&1024):return
                files.setdefault(p.resolve(), p.stat().st_size)
        except OSError as exc:
            errors.append(str(exc))
    for root in map(Path, roots):
        if not root.is_dir():
            visit(root)
            continue
        for folder, dirs, names in os.walk(root, onerror=lambda e: errors.append(str(e))):
            if not recursive:
                dirs.clear()
            else:
                dirs[:] = [d for d in dirs if not getattr(Path(folder)/d, 'is_junction', lambda: False)()]
                if remote:dirs[:]=[d for d in dirs if not excluded(Path(folder)/d)]
            for name in names:
                visit(Path(folder)/name)
    return sorted(files.items(), key=lambda it: str(it[0]).casefold()), errors


def output_path(p):
    return p.with_name(p.stem + '_render')


class FolderPicker:
    def __init__(self, app, paths, skipped=False, remote=False):
        self.remote=remote
        self.remote_jobs=[]
        self.app, self.paths, self.skipped = app, paths, skipped
        self.overrides,self.editor={},None
        self.dest = '已略過' if skipped else '等待中'
        self.files, self.excluded, self.failed = [], set(), {}
        self.events, self.token = Queue(), 0
        self.busy, self.cancel_event = False, None
        win = self.win = app.themed_dialog()
        win.transient(app)
        title='傳送專案' if remote else '匯入資料夾'
        win.title(title)
        win.geometry('980x570')
        win.minsize(780,480)
        win.protocol('WM_DELETE_WINDOW',self.close)
        win.bind('<Escape>',lambda e:self.close())
        root=ttk.Frame(win,padding=(22,18))
        root.pack(fill='both',expand=True)
        head=ttk.Frame(root)
        head.pack(fill='x')
        ttk.Label(head,text=title,font=(app.faces[1],-21)).pack(side='left')
        self.recursive=tk.BooleanVar(win)
        self.deep=ttk.Checkbutton(head,text='包含子資料夾',variable=self.recursive,command=self.scan)
        self.deep.pack(side='right')
        ttk.Label(root,text='點選起始幀或結束幀即可編輯，留空會使用該檔案的場景設定。',style='Muted.TLabel').pack(anchor='w',pady=(5,12))
        actions=ttk.Frame(root)
        actions.pack(fill='x',pady=(0,8))
        self.query=tk.StringVar(win)
        ttk.Label(actions,text='搜尋檔名',style='Muted.TLabel').pack(side='left',padx=(0,6))
        self.search=ttk.Entry(actions,textvariable=self.query,width=26)
        self.search.pack(side='left')
        self.query.trace_add('write',lambda *_:self.filter())
        self.all=ttk.Button(actions,text='全選顯示項目',style='Flat.TButton',command=lambda:self.select(True))
        self.none=ttk.Button(actions,text='取消全選',style='Flat.TButton',command=lambda:self.select(False))
        self.all.pack(side='left',padx=6)
        self.none.pack(side='left')
        self.count=ttk.Label(actions,style='Status.TLabel')
        self.count.pack(side='right')
        foot=ttk.Frame(root)
        foot.pack(side='bottom',fill='x',pady=(10,0))
        self.submit=ttk.Button(foot,text='確認傳送清單' if remote else '加入等待區' if not skipped else '加入已略過',style='Primary.TButton',command=self.confirm)
        self.submit.pack(side='right')
        ttk.Button(foot,text='取消',command=self.close).pack(side='right',padx=8)
        self.octane=tk.BooleanVar(win)
        self.oct=ttk.Checkbutton(foot,text='使用 Octane',variable=self.octane)
        self.oct.pack(side='left')
        self.message=ttk.Label(root,wraplength=730,style='Muted.TLabel')
        self.message.pack(side='bottom',anchor='w',pady=(8,0))
        area=ttk.Frame(root)
        area.pack(fill='both',expand=True)
        table=self.table=SmoothTaskTable(area,columns=('include','file','first','last','folder','size','state'))
        table.column('#0',width=0,minwidth=0)
        table._rowheight=46
        table.octane_box_size=18
        table.palette=app.dashboard.colors,app.dashboard.tints
        table.apply_theme(**app.tree.colors)
        for col,title,width in zip(table.columns,['選取','檔案名稱','起始幀','結束幀','來源資料夾','大小','狀態'],[54,185,94,94,205,88,113]):
            table.heading(col,text=title)
            table.column(col,width=width)
        for axis,side,fill in [('x','bottom','x'),('y','right','y')]:
            scroll=ttk.Scrollbar(area,orient='horizontal' if axis=='x' else 'vertical',command=lambda *args,k=axis:self.scroll(k,*args))
            scroll.pack(side=side,fill=fill)
            table.configure(**{axis+'scrollcommand':scroll.set})
        table.pack(fill='both',expand=True)
        table.body.bind('<Button-1>',self.click,add='+')
        table.body.bind('<space>',lambda e:self.toggle(table.focus()))
        for seq in ('<MouseWheel>','<Button-4>','<Button-5>','<Configure>'):
            table.body.bind(seq,lambda e:self.commit(),add='+')
        table.header.bind('<Button-1>',lambda e:self.commit(),add='+')
        self.scan()

    def click(self,e):
        t=self.table
        key=t.identify_row(e.y)
        col=t._col_id(t.identify_column(e.x))
        if col in ('first','last'):self.edit(key,col)
        else:self.toggle(key)

    def edit(self,key,col):
        if self.busy or not key:return
        self.commit()
        t=self.table
        t.see(key)
        bounds=t.bbox(key,col)
        if not bounds:return
        x,y,w,h=bounds
        self.editing=(key,col)
        d=self.app.dashboard
        e=self.editor=tk.Entry(t.body,bd=0,highlightthickness=1,highlightcolor=d.colors[1],
                               relief='flat',bg=d.base,fg=d.text,insertbackground=d.text,justify='center')
        e.place(x=x+4,y=y+7,width=w-8,height=h-14)
        e.insert(0,t.set(key,col))
        e.focus_set()
        e.select_range(0,'end')
        e.bind('<FocusOut>',lambda ev:self.commit() if self.editor is e else None)
        e.bind('<Return>',lambda ev:self.end_edit(True))
        e.bind('<Escape>',lambda ev:self.end_edit(False))
        e.bind('<Tab>',lambda ev:self.advance(key,col))
        for seq in ('<MouseWheel>','<Button-4>','<Button-5>'):
            e.bind(seq,lambda ev:self.end_edit(True))

    def advance(self,key,col):
        self.commit()
        if col=='first':self.edit(key,'last')
        else:
            self.table._layout()
            rows=self.table._flat
            i=rows.index(key)+1
            if i<len(rows):self.edit(rows[i],'first')
            else:self.table.body.focus_set()
        return 'break'

    def end_edit(self,save):
        self.commit(save)
        self.table.body.focus_set()
        return 'break'

    def commit(self,save=True):
        e=self.editor
        if e is None:return
        self.editor=None
        key,col=self.editing
        if save:
            p=self.files[int(key)][0]
            value=e.get().strip()
            self.overrides.setdefault(p,{})[col]=value
            self.table.set(key,col,value)
            self.failed.pop(p,None)
            self.row(key)
        e.destroy()

    def scroll(self,axis,*args):
        self.commit()
        getattr(self.table,axis+'view')(*args)

    def resolve(self,p,defaults):
        data=self.overrides.get(p,{})
        first,last=data.get('first',''),data.get('last','')
        try:
            start=int(first) if first else defaults[0]
            end=int(last) if last else defaults[1]
        except ValueError:raise ValueError(tr('幀數必須是整數'))
        if start>end:raise ValueError(tr('結束幀不可小於起始幀'))
        return dict(start=start,end=end,inherit_start=not first,inherit_end=not last)

    def show(self):
        self.app.show_centered(self.win)
        self.win.grab_set()
        self.win.wait_window()

    def close(self):
        if self.cancel_event is not None:
            self.cancel_event.set()
            with self.app.process_gate:
                proc=self.app.range_proc if self.app.range_cancel is self.cancel_event else None
                if proc and proc.poll() is None:
                    try:proc.kill()
                    except OSError:pass
        self.win.destroy()

    def lock(self,flag):
        self.table.locked=self.busy=flag
        self.table._schedule()
        for control in (self.deep,self.search,self.all,self.none,self.oct):
            control.configure(state='disabled' if flag else 'normal')
        self.summary()

    def scan(self):
        self.commit()
        import gc
        gc.collect(0)  # Release short-lived widget cycles on the Tk thread before scanning.
        self.token+=1
        token=self.token
        deep=self.recursive.get()
        self.lock(True)
        self.table.empty='正在掃描…'
        self.message.configure(text='正在掃描…')
        def worker():
            try:result=discover(self.paths,deep,self.remote)
            except Exception as exc:result=([],[str(exc)])
            self.events.put((token,result))
        Thread(target=worker,daemon=True).start()
        self.win.after(25,self.poll)

    def poll(self):
        try:token,result=self.events.get_nowait()
        except Empty:
            self.win.after(40,self.poll)
            return
        if token!=self.token:return
        if self.cancel_event is None:
            self.files,errors=result
            t=self.table
            t.empty='沒有找到 .blend 檔案'
            t._items.clear()
            t._roots.clear()
            t._selection=()
            t._focus=''
            t.badges={}
            for i,(p,size) in enumerate(self.files):
                key=str(i)
                t.insert('','end',iid=key,values=('',p.name,'','',str(p.parent),f'{size/1048576:.2f} MB',''))
                self.row(key)
            self.message.configure(text=errors[0] if errors else '只傳送勾選的 .blend，每檔一個遠端任務。' if self.remote else '每個專案會在原位置旁使用獨立的「檔名_render」輸出資料夾。')
            self.lock(False)
            self.filter()
        else:
            self.cancel_event=None
            if isinstance(result,self.app.deferred_type):
                self.win.after(300,self.next_file)
                return
            p=self.pending[self.index]
            if isinstance(result,Exception):
                self.failed[p]=str(result).splitlines()[0]
            else:
                try:frames=self.resolve(p,result)
                except ValueError as exc:self.failed[p]=str(exc)
                else:self.drafts.append(dict(name=p.stem,blend=str(p),output=str(output_path(p)),
                                          use_octane=self.octane.get(),**frames))
            self.index+=1
            self.next_file()

    def row(self,key):
        p=self.files[int(key)][0]
        for col in ('first','last'):
            self.table.set(key,col,self.overrides.get(p,{}).get(col,''))
        enabled=p not in self.excluded
        self.table.set(key,'include','☑' if enabled else '☐')
        status='讀取失敗' if p in self.failed else self.dest if enabled else '不匯入'
        self.table.set(key,'state',status)
        self.table.badges[key]={'state':2 if p in self.failed else 1 if enabled else 0}

    def summary(self):
        n=sum(p not in self.excluded for p,_ in self.files)
        self.count.configure(text=f"{tr('已勾選')}  {n} / {len(self.files)}",localize=False)
        self.submit.configure(state='normal' if n and not self.busy else 'disabled')

    def filter(self):
        self.commit()
        q=self.query.get().casefold().strip()
        t=self.table
        t.allowed={str(i) for i,(p,_) in enumerate(self.files) if q in p.name.casefold()}
        t.empty='沒有符合的檔案' if self.files else '沒有找到 .blend 檔案'
        t._y=0
        t._schedule()
        self.summary()

    def toggle(self,key):
        if not key or self.busy:return
        p=self.files[int(key)][0]
        self.excluded.symmetric_difference_update([p])
        self.row(key)
        self.summary()

    def select(self,yes):
        if self.busy:return
        for key in self.table.allowed:
            p=self.files[int(key)][0]
            (self.excluded.discard if yes else self.excluded.add)(p)
            self.row(key)
        self.summary()

    def confirm(self):
        self.commit()
        if self.busy:return
        self.pending=[p for p,_ in self.files if p not in self.excluded]
        if not self.pending:return
        for p in self.pending:
            fields=self.overrides.get(p,{})
            try:
                for v in fields.values():
                    if v:int(v)
            except ValueError:
                self.message.configure(text=p.name+' · '+tr('幀數必須是整數'),localize=False)
                return
            if fields.get('first') and fields.get('last') and int(fields['first'])>int(fields['last']):
                self.message.configure(text=p.name+' · '+tr('結束幀不可小於起始幀'),localize=False)
                return
        self.exe=self.app.blender.get().strip()
        if not Path(self.exe).is_file():
            self.message.configure(text='請先在設定中選擇 Blender 執行檔。')
            return
        self.index=0
        self.failed.clear()
        self.drafts=[]
        self.lock(True)
        self.next_file()

    def next_file(self):
        if self.index>=len(self.pending):
            self.finish()
            return
        a=self.app
        if a.range_inspecting or not a.renderer_priority():
            self.message.configure(text='等待讀取幀範圍…')
            self.win.after(350,self.next_file)
            return
        p=self.pending[self.index]
        self.message.configure(text=f"{self.index+1} / {len(self.pending)}    {p.name}",localize=False)
        with a.process_gate:
            cancel=self.cancel_event=a.range_cancel=Event()
            a.range_inspecting=True
        def worker():
            try:
                if not self.remote and output_path(p).exists() and not output_path(p).is_dir():
                    raise ValueError(tr('輸出路徑不是資料夾'))
                result=a.read_folder_range(self.exe,str(p),cancel=cancel,slot=a.process_gate,on_started=lambda proc:setattr(a,'range_proc',proc))
            except Exception as exc:result=exc
            finally:
                with a.process_gate:
                    a.range_proc=None
                    a.range_inspecting=False
            self.events.put((self.token,result))
        Thread(target=worker,daemon=True).start()
        self.win.after(40,self.poll)

    def finish(self):
        if self.failed:
            for i,(p,_) in enumerate(self.files):
                self.row(str(i))
            self.lock(False)
            p=next(iter(self.failed))
            self.message.configure(text=tr('尚未匯入。請取消勾選失敗項目或重試。')+'  '+p.name+'  '+self.failed[p][:110],localize=False)
            return
        a=self.app
        if self.remote:
            self.remote_jobs=self.drafts
            self.close()
            return
        try:
            jobs=a.make_folder_jobs(self.drafts)
            for job in jobs:job.update(skipped=self.skipped,note='')
            if not a.run_command('匯入資料夾',lambda:a.tasks.extend(jobs)):
                raise ValueError(a.status.get())
        except Exception as exc:
            self.lock(False)
            self.message.configure(text=str(exc))
            return
        a.refresh()
        a.status.set(f"{tr('已新增任務')}  {len(jobs)}  ·  {tr(self.dest)}")
        self.close()
