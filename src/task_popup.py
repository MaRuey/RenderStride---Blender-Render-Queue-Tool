"""Shared task menu. Commands run only after the pop-up releases its grab."""
import tkinter as tk
from ui_text import tr
from dashboard import box,label


class TaskPopup:
    def __init__(self,app,owner,event,items):
        self.app,self.owner,self.items=app,owner,items
        self.active=-1
        self.rows=[]
        self.width=268
        y=8
        for item in items:
            self.rows.append((y,y+(10 if item is None else 33)))
            y=self.rows[-1][1]
        self.height=y+8
        self.win=w=tk.Toplevel(owner,takefocus=True)
        w.withdraw()
        w.overrideredirect(True)
        w.transient(owner)
        self.previous=owner.focus_get()
        from popup_position import work_area, clamp
        area=work_area(event.x_root,event.y_root,w)
        visible_height=min(self.height,max(80,area[3]-area[1]-8))
        x,y=clamp(event.x_root,event.y_root,self.width,visible_height,area)
        w.geometry(f'{self.width}x{visible_height}{x:+d}{y:+d}')
        background=app.dashboard.panel
        if w.tk.call('tk','windowingsystem')=='win32':
            background='#ff00fe'
            w.attributes('-transparentcolor',background)
        self.canvas=c=tk.Canvas(w,bg=background,highlightthickness=0,bd=0)
        c.pack(fill='both',expand=True)
        c.configure(scrollregion=(0,0,self.width,self.height),yscrollincrement=16)
        c.bind('<MouseWheel>',lambda e:c.yview_scroll(-int(e.delta/120),'units'))
        self.draw()
        c.bind('<Motion>',self.hover)
        c.bind('<Leave>',lambda e:self.activate(-1))
        w.bind('<Button-1>',self.click)
        w.bind('<Button-3>',lambda e:self.close())
        w.bind('<Escape>',lambda e:self.close())
        w.bind('<Down>',lambda e:self.step(1))
        w.bind('<Up>',lambda e:self.step(-1))
        w.bind('<Return>',lambda e:self.run(self.active))
        for i,item in enumerate(items):
            if item and item[2]:w.bind('<'+item[2]+'>',lambda e,k=i:self.run(k))
        w.deiconify()
        w.lift()
        w.update_idletasks()
        from popup_position import place
        place(w,x,y)
        w.grab_set()
        w.focus_force()
        w.bind('<FocusOut>',lambda e:self.close())

    def draw(self):
        c,d=self.canvas,self.app.dashboard
        c.delete('all')
        box(c,3,4,self.width-1,self.height-1,d.line,radius=13)
        box(c,1,1,self.width-3,self.height-4,d.base,d.line,radius=12)
        for i,(y,b) in enumerate(self.rows):
            item=self.items[i]
            mid=(y+b)/2
            if item is None:
                c.create_line(12,mid,self.width-13,mid,fill=d.line)
                continue
            text,fn,hint,icon=item
            if self.active==i and fn:box(c,7,y,self.width-9,b,d.hover,radius=6)
            color=d.muted if not fn else d.colors[2] if text=='移除' else d.text
            label(c,23,mid,icon,color,14,anchor='center')
            label(c,43,mid,tr(text),color,13)
            label(c,self.width-19,mid,hint,d.muted,12,anchor='e')

    def hit(self,e):
        x=e.x_root-self.win.winfo_rootx()
        screen_y=e.y_root-self.win.winfo_rooty()
        if not (0<=x<self.width and 0<=screen_y<self.canvas.winfo_height()):return -2
        y=self.canvas.canvasy(screen_y)
        return next((i for i,(a,b) in enumerate(self.rows) if a<=y<b and self.items[i] and self.items[i][1]),-1)

    def hover(self,e):self.activate(self.hit(e))
    def activate(self,i):
        if i!=self.active:
            self.active=i
            self.draw()

    def step(self,delta):
        i=self.active if self.active>=0 else (-1 if delta>0 else 0)
        for _ in self.items:
            i=(i+delta)%len(self.rows)
            if self.items[i] and self.items[i][1]:
                self.activate(i)
                top,bottom=self.rows[i]
                y=self.canvas.canvasy(0)
                if top<y:self.canvas.yview_moveto(top/self.height)
                elif bottom>y+self.canvas.winfo_height():self.canvas.yview_moveto((bottom-self.canvas.winfo_height())/self.height)
                return

    def click(self,e):
        i=self.hit(e)
        if i==-2:self.close()
        else:self.run(i)

    def run(self,i):
        if i>=0 and self.items[i] and self.items[i][1]:
            fn=self.items[i][1]
            self.close()
            fn()

    def close(self):
        w=self.win
        if w is None:return
        self.win=None
        w.grab_release()
        w.destroy()
        if self.previous and self.previous.winfo_exists():self.previous.focus_set()


def local(app,e):
    t=app.selected()
    if not t:return
    jobs=app.selected_tasks()
    mutable=not any(app.current and job['id']==app.current['id'] for job in jobs)
    items=[('復原',app.undo,'','↶'),('重做',app.redo,'','↷'),None,('編輯',app.edit if mutable else None,'F2','✎'),('複製',app.duplicate,'','⧉'),
           ('任務資料夾',lambda:app.dashboard.folder_editor(t),'','▤'),('略過／恢復',app.toggle_skip if mutable else None,'','↷'),None,
           ('開啟原始檔',app.open_blend,'','↗'),('來源資料夾',app.open_source_folder,'',''),
           ('輸出資料夾',app.open_output,'',''),None,
           ('渲染設定檢查',lambda:app.inspect_render_settings(t),'','ⓘ'),('開啟任務日誌',app.open_log,'',''),
           None,('續算／補幀',app.reset if mutable else None,'','▶'),('從頭重排',app.confirm_restart if mutable else None,'','↻'),
           None,('移除',app.confirm_remove if mutable else None,'Delete','×')]
    if getattr(app,'edition',None)=='Net' and not any(job.get('peer_job') for job in jobs):
        def dispatch():
            app.show_network()
            app.network.choose_dispatch(jobs)
        items.insert(5,('派發至遠端電腦…',dispatch,'','↗'))
    return TaskPopup(app,app,e,items)


def remote(app,tree,e,network=None):
    key=tree.identify_row(e.y)
    if not key or key==':completed':return
    tree.selection_set(key)
    tree.focus(key)
    if network:
        actions=[('編輯','edit'),('複製','duplicate'),('略過／恢復','skip'),None,('下載輸出','download'),('渲染設定檢查','info'),('工作日誌','log'),None,('重新排入／續算','resume'),('從頭重排','restart'),None,('移除','remove')]
        items=[(v[0],lambda op=v[1]:network.action(op),'','') if v else None for v in actions]
        owner=network.win
    else:
        node,t=app.selected_remote()
        if not node or not t:return
        items=[('編輯',app.edit_remote,'','✎'),('複製',lambda:app.remote_action('duplicate'),'','⧉'),
               ('略過／恢復',lambda:app.remote_action('toggle_skip'),'','↷'),None,
               ('輸出資料夾',app.open_remote_output,'',''),('渲染設定檢查',lambda:app.inspect_render_settings(t,node.get('node_id')),'','ⓘ'),
               None,('重新排入／續算',lambda:app.remote_action('requeue'),'','▶'),('從頭重排',lambda:app.remote_action('restart'),'','↻'),
               None,('移除',lambda:app.remote_action('delete'),'','×')]
        owner=app
    return TaskPopup(app,owner,e,items)
