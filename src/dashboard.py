"""Queue dashboard. All commands share App's selection and dispatcher."""
import tkinter as tk
from tkinter import font
from pathlib import Path
from blender_discovery import display
from ui_text import ttk, tr, language

AUTO_DONE=object()
LANES = ('等待中','執行中','已略過','已完成','待檢查')


def lane(t):
    if t.get('skipped'):
        return 2
    state=t.get('status')
    if state=='完成': return 3
    if state in ('等待中','等待重試'): return 0
    if state in ('渲染中','停止中','卡住處理中','疑似卡住'): return 1
    return 4


def totals(tasks):
    active=[frames(t) for t in tasks if lane(t) in (0,1,3)]
    return sum(n for n,m in active), sum(m for n,m in active)


def frames(t):
    total = max(1, t['end'] - t['start'] + 1)
    return (total if lane(t) == 3 else min(total, max(0, t.get('count', 0)))), total


def box(c, x, y, right, bottom, fill, edge='', radius=9, tags=()):
    r = min(radius, (right-x)/2, (bottom-y)/2)
    c.create_polygon(x+r,y, right-r,y, right,y, right,y+r, right,bottom-r,
                     right,bottom, right-r,bottom, x+r,bottom, x,bottom,
                     x,bottom-r, x,y+r, x,y, x+r,y, smooth=True, fill=fill, outline=edge, tags=tags)


def typography(root):
    available = set(font.families(root))
    def choose(*names):
        return next((n for n in names if n in available), 'Segoe UI')
    root.faces = (
        choose('PingFang TC','Noto Sans TC','Microsoft JhengHei UI','Noto Sans CJK TC'),
        choose('PingFang TC Medium','Noto Sans TC Medium','Microsoft JhengHei UI','Noto Sans CJK TC'),
        choose('SF Pro Text','Segoe UI Variable Text','Segoe UI','DejaVu Sans'),
        choose('SF Pro Display Medium','Segoe UI Variable Text Semibold','Segoe UI Semibold','DejaVu Sans'))
    for name in ('TkDefaultFont','TkTextFont','TkMenuFont'):
        font.nametofont(name,root=root).configure(family=root.faces[0],size=-13)


def label(c, x, y, text, color, size=13, bold=False, anchor='w', icon=False):
    if icon and c.tk.call('tk','windowingsystem')!='win32':
        text,icon={'\ue80f':'⌂','\ue8fd':'☰','\ue823':'◷','\ue768':'▶','\ue7ba':'−','\ue73e':'✓','\ue968':'▦','\ue9d5':'≡','\ue8f1':'▤','\ue9d9':'◔','\ue91b':'▥'}.get(text,'!'),False
    root=c._root()
    if not icon and 'text_percent' in root.__dict__ and c is not getattr(root.__dict__.get('dashboard'),'nav',None):
        cap=1.25 if size<15 else 1.18
        size=round(size*min(cap,root.text_percent.get()/100))
    latin = str(text).isascii()
    face = 'Segoe MDL2 Assets' if icon else c._root().faces[2*latin+int(bold)]
    c.create_text(x, y, text=text, fill=color, anchor=anchor,
                  font=(face, -size))


class Dashboard:
    auto_done=AUTO_DONE
    def __init__(self, app):
        self.app = a = app
        typography(app)
        self.mode = a.view_mode
        self.filter = None
        self.offsets = [0]*5
        self.columns = {}
        self.drag = self.guide = None
        from visuals import DragPreview
        self.preview=DragPreview(self)
        self.drop_name=None
        self.list_filter = None
        self.is_lan = hasattr(type(a),'build_company_tab')
        self.folds,self.goals,self.animations={},{},{}
        self.folder_hits=[]
        self.groups = [[] for _ in LANES]
        self.query = tk.StringVar(a)
        self.name_font = font.Font(a, family=a.faces[3], size=-16)
        self.small_font = font.Font(a, family=a.faces[0], size=-12)
        self.side = ttk.Frame(a, style='Rail.TFrame')
        self.side.pack(side='left', fill='y')
        for key, text, action in [('settings_button','設定',a.show_settings),
                                  ('theme_button','',a.toggle_ui_theme),
                                  ('language_button','',a.toggle_language)]:
            b = ttk.Button(self.side, text=text, command=action, style='Rail.TButton')
            b.pack(side='bottom', fill='x', padx=12, pady=3)
            setattr(a, key, b)
        a.language_button.configure(text='語言' if language() != 'en' else 'Language', localize=False)
        self.nav = tk.Canvas(self.side, width=188, height=1, highlightthickness=0)
        self.nav.pack(fill='both', expand=True)
        self.nav.bind('<Button-1>', self.navigate)
        self.nav.bind('<Leave>',lambda e:self.nav.delete('about_hint'))
        def hint(e):
            self.nav.delete('about_hint')
            if e.y<48:
                self.nav.create_text(46,46,text=tr('關於 RenderStride'),anchor='w',fill=self.colors[1],font=(a.faces[0],-11),tags='about_hint')
        self.nav.bind('<Motion>',hint,add='+')
        self.nav.bind('<Motion>', lambda e: self.nav.configure(cursor='hand2' if self.nav_action(e.y) else ''),add='+')
        root = a.local_tab = ttk.Frame(a.notebook if self.is_lan else a, padding=(16,9,16,0))
        if self.is_lan: a.notebook.add(root,text='本機任務')
        else: root.pack(fill='both',expand=True)
        a.task_buttons = {}
        a.file_menu = tk.Menu(a, tearoff=False)
        self.stats = tk.Canvas(root, height=152, highlightthickness=0)
        self.stats.pack(fill='x')
        self.stats.bind('<Configure>', self.draw_stats)
        play = ttk.Frame(root)
        play.pack(fill='x', pady=(7, 6))
        add = a.task_buttons['＋ 新增任務'] = ttk.Button(play,text='＋ 新增任務',style='Primary.TButton',command=a.add,width=0)
        add.pack(side='left',padx=(0,4))
        ttk.Menubutton(play,text='任務檔案',menu=a.file_menu,style='Flat.TMenubutton',width=0).pack(side='left')
        ttk.Button(play,text='任務資料夾',style='Flat.TButton',width=0,command=self.folder_editor).pack(side='left',padx=(4,0))
        ttk.Separator(play,orient='vertical').pack(side='left',fill='y',padx=5)
        for key,text,action in [('start_button','開始佇列',a.start),('pause_button','暫停目前',a.stop),('pause_after_button','完成後暫停',a.pause)]:
            button=ttk.Button(play,text=text,command=action,width=0,style='Start.TButton' if key=='start_button' else 'Flat.TButton')
            button.pack(side='left',padx=1)
            setattr(a,key,button)
        from visuals import Search
        self.search=Search(play,self)
        self.entry=self.search.entry
        self.search.pack(side='right')
        self.query.trace_add('write',self.search_changed)
        a.bind('<Control-f>',self.find)
        ttk.Separator(root).pack(fill='x')
        tools = ttk.Frame(root)
        tools.pack(fill='x', pady=6)
        self.tabs = []
        for mode, name in [('board','任務看板'), ('list','詳細清單')]:
            b = ttk.Button(tools, text=name, width=0, command=lambda m=mode: self.switch(m))
            b.pack(side='left', padx=(0,4))
            self.tabs.append(b)
        ttk.Separator(tools, orient='vertical').pack(side='left', fill='y', padx=8)

        ttk.Button(tools,text='渲染前檢查',command=a.show_preflight,style='Tool.TButton',width=0).pack(side='left')
        self.action_buttons=[]
        for text,action in [('復原',a.undo),('重做',a.redo),('批次編輯',a.batch_edit),('編輯',a.edit),('複製',a.duplicate),('↑',lambda:a.move(-1)),('↓',lambda:a.move(1)),
                ('略過／恢復',a.toggle_skip),('來源資料夾',a.open_source_folder),('輸出資料夾',a.open_output),('續算／補幀',a.reset),('從頭重排',a.confirm_restart),
                ('開啟原始檔',a.open_blend),('檢查設定',lambda:a.inspect_render_settings(a.selected()) if a.selected() else None),
                ('日誌',a.open_log),('移除',a.confirm_remove)]:
            button=ttk.Button(tools,text=text,command=action,width=0,style='Tool.TButton')
            button.pack(side='left')
            a.task_buttons[text]=button
            self.action_buttons.append(button)
        self.toolstrip=tools
        self.tool_items=tools.winfo_children()
        for child in self.tool_items:child.pack_forget()
        self._last_layout=None
        tools.bind('<Configure>',lambda e:self.arrange_tools())
        self.interaction_hint=ttk.Label(root,text='雙擊任務：設定 · 雙擊已完成任務：輸出資料夾 · 點縮圖：序列預覽',style='Muted.TLabel')
        self.interaction_hint.pack(fill='x',pady=(0,5))
        self.controls = ttk.Frame(root)
        self.filters = tk.Canvas(root,height=34,highlightthickness=0)
        self.filters.bind('<Button-1>',self.select_filter)
        self.filters.bind('<Configure>',self.draw_filters)

    def attach(self, table):
        self.targets = []
        self.overlay = ttk.Frame(table)
        self.welcome = ttk.Frame(self.overlay, padding=(20,8))
        ttk.Label(self.welcome,text='建立第一個渲染任務',font=(self.app.faces[1],-20)).pack(anchor='w',pady=(0,8))
        self.renderer = ttk.Label(self.welcome,style='Status.TLabel')
        self.renderer.pack(anchor='w')
        ttk.Label(self.welcome,text='選擇 .blend 檔案與輸出資料夾。幀範圍留空會沿用場景設定。').pack(anchor='w',pady=(8,2))
        ttk.Label(self.welcome,text='儲存任務後，按「開始佇列」。',style='Muted.TLabel').pack(anchor='w')
        actions = ttk.Frame(self.welcome)
        actions.pack(anchor='w',pady=(12,0))
        ttk.Button(actions,text='＋ 新增任務',style='Primary.TButton',command=self.app.add).pack(side='left')
        ttk.Button(actions,text='選擇 Blender 版本',command=self.app.show_settings).pack(side='left',padx=8)
        self.board = tk.Canvas(self.overlay, highlightthickness=0, takefocus=True)
        self.board.pack(side='left', fill='both', expand=True)
        self.bars=[ttk.Scrollbar(self.board,command=lambda *args,k=i:self.scroll_to(*args,index=k)) for i in range(5)]
        self.board.bind('<Configure>',self.draw_board)
        for name in ('<MouseWheel>','<Button-4>','<Button-5>'):
            self.board.bind(name,self.wheel)
        self.board.bind('<B1-Motion>',self.motion)
        self.board.bind('<ButtonRelease-1>',self.release)
        self.board.bind('<Escape>',lambda e:self.cancel_drag())
        self.board.bind('<Unmap>',lambda e:self.cancel_drag())
        self.board.bind('<Map>',self.install_drop)
        self.board.bind('<Destroy>',self.close_drop)
        self.app.tree.body.bind('<Unmap>',self.reset_drag,add='+')
        self.app.tree.body.bind('<Escape>',self.reset_drag,add='+')
        self.app.tree.body.bind('<FocusOut>',self.reset_drag,add='+')
        self.app.tree.body.bind('<Button-1>',self.list_press,add='+')
        self.app.tree.body.bind('<B1-Motion>',self.list_motion,add='+')
        self.app.tree.body.bind('<ButtonRelease-1>',self.list_release,add='+')
        self.app.tree.bind('<<TreeviewSelect>>',lambda e:self.draw_board(),add='+')
        self.board.bind('<Button-1>', self.pick)
        self.board.bind('<Double-1>', lambda e:self.pick(e, edit=True))
        self.board.bind('<Button-3>', lambda e:self.pick(e, menu=True))
        for key,delta in [('Up',-1),('Down',1),('Prior',-1),('Next',1)]:
            self.board.bind('<'+key+'>', lambda e,d=delta: self.scroll_to('scroll',d,'pages' if e.keysym in ('Prior','Next') else 'units'))

        self.board.bind('<Motion>', self.hover_image)
        self.board.bind('<Leave>',lambda e:self.hover_image())
        self.app.local_tab.bind('<Configure>', self.resize)
        self.switch(self.mode, save=False)

    def arrange_tools(self):
        available=max(300,self.toolstrip.winfo_width()-4)
        lengths=tuple(max(10,item.winfo_reqwidth()+4) for item in self.tool_items)
        if self._last_layout==(available,lengths):return
        self._last_layout=(available,lengths)
        left=top=height=0
        wrap=sum(lengths)>available
        for idx,(child,width) in enumerate(zip(self.tool_items,lengths)):
            if left and (left+width>available or (wrap and idx==9)):
                left=0
                top+=height+3
                height=0
            h=max(child.winfo_reqheight(),18)
            child.place(x=left,y=top,width=width-3,height=h)
            height=max(height,h)
            left+=width
        self.toolstrip.configure(height=top+height)

    def resize(self, e):
        height = 52 if e.height < 700 else 152
        if int(self.stats['height']) != height:
            self.stats.configure(height=height)

    def theme(self, dark, base, panel, text, muted, line, hover):
        self.base, self.panel, self.text, self.muted, self.line = base, panel, text, muted, line
        self.colors = ('#f6bb5e','#89aaff','#ff9393','#57d5a1') if dark else ('#aa640b','#315ee9','#ca4638','#128454')
        self.tints = ('#433729','#26385a','#4c2e36','#1b4037') if dark else ('#fff4d9','#eaf0ff','#ffedeb','#e1f7ec')
        self.hover = hover
        self.app.after_idle(self.arrange_tools)
        self.search.paint()
        s = ttk.Style(self.app)
        scale=min(1.20,self.app.text_percent.get()/100)
        self.name_font.configure(size=-round(16*scale))
        self.small_font.configure(size=-round(12*scale))
        s.configure('.', font=(self.app.faces[0], -round(13*scale)))
        s.configure('Rail.TFrame', background=panel)
        s.configure('TSeparator', background=line)
        s.configure('TEntry', padding=5)
        for name, bg, fg, over in [('Rail.TButton',panel,text,hover), ('Flat.TButton',base,text,hover),
                                   ('Flat.TMenubutton',base,text,hover), ('Active.TButton',hover,text,hover),
                                   ('Primary.TButton','#315be6','white','#2045c3'),
                                   ('Start.TButton',self.tints[3],self.colors[3],hover)]:
            s.configure(name, background=bg, foreground=fg, borderwidth=0, relief='flat',
                        padding=(10,7), anchor='w' if name.startswith('Rail') else 'center')
            s.map(name, background=[('disabled',base),('active',over)],
                  foreground=[('disabled',muted),('pressed',fg)])
        for c in (self.board, self.stats, self.nav):
            c.configure(bg=panel if c == self.nav else base)
        self.colors += ('#ffaa69' if dark else '#b84b10',)
        self.tints += ('#482e20' if dark else '#ffefe0',)
        s.configure('Tool.TButton',padding=(5,6),borderwidth=0,relief='flat',background=base,foreground=text,font=(self.app.faces[0],-round(12*min(1.1,scale))))
        s.map('Tool.TButton',background=[('active',hover)],foreground=[('disabled',muted)])
        self.filters.configure(bg=base)
        self.refresh()

    def switch(self, mode, index=None, save=True):
        a = self.app
        if self.is_lan: a.notebook.select(a.local_tab)
        self.cancel_drag()
        self.list_filter=None
        self.mode = a.view_mode = mode
        self.filter = index
        if self.query.get():
            self.query.set('')
        if mode == 'board':
            self.filters.pack_forget()
            self.controls.pack_forget()
            self.search.pack(side='right')
            self.overlay.place(x=0,y=0,relwidth=1,relheight=1)
            self.overlay.lift()
        else:
            self.filters.pack(fill='x',before=a.split)
            self.overlay.place_forget()
            self.controls.pack(fill='x',before=a.split,pady=(3,4))
            if a.tree.selection():
                key = a.tree.selection()[0]
                if a.tree.parent(key) == ':completed':
                    a.completed_folded['local'] = False
                    a.tree.item(':completed', open=True)
                a.tree.see(key)
        for i,b in enumerate(self.tabs):
            b.configure(style='Active.TButton' if i == (mode=='list') else 'Flat.TButton')
        self.refresh()
        if mode=='board' and a.tree.selection():
            sel=a.tree.selection()[0]
            for i in self.visible():
                for j,t in enumerate(self.groups[i]):
                    if t['id']==sel: self.offsets[i]=next((y for y,idx,_,_ in self.arrangement(i)[1] if idx==j),0)
            self.draw_board()
        if save:
            a.runtime_save()

    def find(self, event):
        if event.widget.winfo_toplevel() == self.app:
            if self.is_lan: self.app.notebook.select(self.app.local_tab)
            self.entry.focus_set()
            self.entry.selection_range(0,'end')
            return 'break'

    def search_changed(self,*_):
        self.offsets=[0]*5
        self.app.tree._y=0
        self.refresh()

    def refresh(self):
        if not hasattr(self,'base'): return
        self.search.paint()
        self.groups=[[] for _ in LANES]
        self.counts=[0]*5
        self.positions={}
        q=self.query.get().strip().casefold()
        for pos,t in enumerate(self.app.tasks,1):
            self.positions[t['id']]=pos
            k=lane(t)
            self.counts[k]+=1
            if not q or any(q in str(t.get(key,'')).casefold() for key in ('name','blend','output','category')):
                self.groups[k].append(t)
        remotes=self.app.__dict__.get('remote_cards',[])
        remote=self.app.__dict__.get('remote_card') if not remotes else None
        if remote and self.mode=='board' and (not q or q in (remote['name']+' '+remote['remote']).casefold()):
            self.groups[1].insert(0,remote)
            self.positions[remote['id']]='↗'
            self.counts[1]+=1
        for row in remotes:
            if not q or q in (row['name']+' '+row['remote']).casefold():
                self.groups[1].append(row);self.positions[row['id']]='↗';self.counts[1]+=1
        tree=self.app.tree
        visible=self.visible() if self.mode=='board' else range(5) if self.list_filter is None else [self.list_filter]
        keys={t['id'] for i in visible for t in self.groups[i]}
        tree.allowed = keys if self.mode=='list' and (q or self.list_filter is not None) else None
        self.category_rows=[(t['id'],self.category(t) if not q else t.get('category')) for t in self.app.tasks+self.app.__dict__.get('remote_cards',[])]
        self.category_rows.sort(key=lambda pair:pair[1] is AUTO_DONE)
        tree.categories=self if self.mode=='list' and any(n for _,n in self.category_rows) else None
        tree.order=self.positions
        tree.lanes={t['id']:lane(t) for t in self.app.tasks+self.app.__dict__.get('remote_cards',[])}
        tree.palette=(self.colors,self.tints)
        tree._schedule()
        selected=tuple(k for k in tree.selection() if k in keys or k==':completed')
        if selected!=tree.selection(): tree.selection_set(selected)
        self.arrange_tools()
        self.draw_nav()
        self.draw_stats()
        self.draw_filters()
        self.draw_board()

    def visible(self):
        if self.filter is not None:return [self.filter]
        return [0,2,1,3]+([4] if self.counts[4] else [])

    def draw_filters(self,event=None):
        if not hasattr(self,'base'):return
        c=self.filters
        c.delete('all')
        self.filter_hits=[]
        x=0
        c.create_line(0,33,c.winfo_width(),33,fill=self.line)
        for k in [None,0,2,1,3,4]:
            title=tr('全部' if k is None else LANES[k])
            count=sum(map(len,self.groups)) if k is None else len(self.groups[k])
            active=k==self.list_filter
            right=x+max(90,self.small_font.measure(title)+65)
            label(c,x+8,15,title,self.colors[1] if active else self.muted,13,active)
            box(c,right-40,5,right-9,25,self.tints[1] if active else self.panel)
            label(c,right-25,15,str(count),self.colors[1] if active else self.muted,12,anchor='center')
            if active:c.create_line(x,32,right-3,32,width=2,fill=self.colors[1])
            self.filter_hits.append((x,right,k))
            x=right

    def select_filter(self,event):
        for l,r,k in self.filter_hits:
            if l<=event.x<r:
                self.list_filter=k
                self.app.tree._y=0
                self.refresh()
                break

    def draw_nav(self):
        c = self.nav
        c.delete('all')
        if not hasattr(self,'brand_icons'):
            self.brand_icons = {theme:tk.PhotoImage(master=c,file=str(Path(__file__).resolve().parents[1]/'image'/name))
                                for theme,name in [('light','mark.png'),('dark','mark-dark.png')]}
        if self.app.ui_theme=='light':box(c,4,9,40,45,'#ffffff',radius=8)
        c.create_image(22,27,image=self.brand_icons[self.app.ui_theme])
        label(c,45,27,'RenderStride',self.text,15,True)
        label(c,181,28,self.app.edition,self.colors[1],10,True,'e')
        remote=self.is_lan and self.app.notebook.select()==str(self.app.company_tab)
        self.actions = []
        def row(y, icon, text, fn, active=False, count='', color=None):
            if active and (not remote or y==361):
                box(c,10,y-16,178,y+16,self.hover,radius=6)
            label(c,22,y,icon,color or self.muted,15,icon=True)
            label(c,46,y,tr(text),self.text,13,active)
            label(c,166,y,str(count),self.muted,12,anchor='e')
            self.actions.append((y,fn))
        row(74,'\ue80f','總覽',lambda:self.switch('board'),self.mode=='board' and self.filter is None)
        row(110,'\ue8fd','詳細清單',lambda:self.switch('list'),self.mode=='list')
        label(c,21,152,tr('任務狀態'),self.muted,12)
        for i,name in enumerate(LANES):
            if i==4 and not self.counts[i] and self.filter!=i:continue
            row(181+32*[0,2,1,3,4][i], ('\ue823','\ue768','\ue7ba','\ue73e','!')[i],name,lambda n=i:self.switch('board',n), self.filter==i,self.counts[i],self.colors[i])
        c.create_line(18,335,170,335,fill=self.line)
        if self.app.edition!='Solo':
            row(361,'\ue968','內網中控' if self.is_lan else '網路協作',self.app.show_network,remote)
            if not self.is_lan:
                box(c,106,351,184,371,self.tints[0],radius=6)
                label(c,145,361,tr('實驗性'),self.colors[0],10,True,'center')
        row(395,'\ue9d5','工作日誌',self.app.show_work_log)

    def nav_action(self, y):
        if y<48:return lambda:__import__('desktop').about(self.app)
        return next((fn for center,fn in self.actions if abs(center-y)<17),None)

    def navigate(self, event):
        action = self.nav_action(event.y)
        if action:
            action()


    def draw_stats(self, event=None):
        if not hasattr(self,'base'):
            return
        c = self.stats
        c.delete('all')
        w = c.winfo_width()
        if w < 300:
            return
        tasks = self.app.tasks
        counts=[0]*5
        for task in tasks:counts[lane(task)]+=1
        done,total=totals(tasks)
        ratio = done / max(total,1)
        compact = c.winfo_height() < 100
        if not compact:
            label(c,2,19,tr('渲染總覽'),self.text,20,True)
            label(c,w-3,19,tr('本機任務')+'   /   Blender',self.muted,13,anchor='e')
        for i,(title,value,caption,icon,color) in enumerate([
                ('全部任務',str(len(tasks)),'','\ue8f1',0),
                ('已渲染幀數',f'{done:,}','','\ue91b',1),
                ('總幀進度',f'{ratio:.1%}',f"{tr('已完成')}  {counts[3]} / {sum(counts[k] for k in (0,1,3))}",'\ue9d9',3)]):
            x = i*(w+12)//3+1
            right = (i+1)*(w+12)//3-13
            y = 2 if compact else 42
            box(c,x,y,right,c.winfo_height()-2,self.base,self.line,12)
            label(c,x+16,y+22,icon,self.colors[color],15,icon=True)
            label(c,x+40,y+22,tr(title),self.muted)
            if compact:
                label(c,right-15,y+22,value,self.text,18,True,'e')
                continue
            label(c,x+16,y+54,value,self.text,26,True)
            width=right-x
            if i==0:
                # All tasks contribute, including skipped and review states.
                order=[0,2,1,3]
                if counts[4]:order.append(4)
                gap=min(125,(width-79)//2)
                left=right-15-gap*2
                for slot,k in enumerate(order):
                    if k==4:
                        px,py=x+16,y+74
                    else:
                        px,py=left+(slot%2)*gap,y+42+(slot//2)*25
                    shade=self.colors[k] if counts[k] else self.line
                    c.create_oval(px,py-3,px+6,py+3,fill=shade,outline='')
                    size=12 if gap>=96 else 10
                    if k==4:
                        label(c,px+10,py,tr(LANES[k])+' '+str(counts[k]),self.muted,10)
                    else:
                        label(c,px+11,py,tr(LANES[k]),self.muted,size)
                        label(c,px+gap-9,py,str(counts[k]),self.text,size,True,'e')
                a,b=x+16,right-16
                box(c,a,y+88,b,y+95,self.line)
                cumulative=0
                for k in order:
                    if not counts[k]:continue
                    start=a+(b-a)*cumulative/len(tasks)
                    cumulative+=counts[k]
                    stop=a+(b-a)*cumulative/len(tasks)
                    box(c,start,y+88,stop,y+95,self.colors[k],radius=2)
            elif i==1:
                # Leave the only percentage bar on the frame progress card.
                mid=x+width//2
                c.create_line(mid,y+16,mid,y+70,fill=self.line)
                label(c,mid+14,y+22,tr('剩餘幀數'),self.muted)
                label(c,mid+14,y+54,f'{total-done:,}',self.text,26,True)
                label(c,x+16,y+85,tr('總幀數')+'  '+f'{total:,}',self.muted,12)
            else:
                label(c,x+16,y+84,caption,self.muted,12)
                left=max(right-width*.42,x+26+self.small_font.measure(caption))
                if left<right-20:
                    box(c,left,y+81,right-16,y+87,self.line)
                    if ratio:
                        box(c,left,y+81,left+(right-16-left)*ratio,y+87,self.colors[color])

    @staticmethod
    def fit(text, face, width):
        if face.measure(text) <= width:
            return text
        lo, hi = 0, len(text)
        while hi-lo>1:
            mid = (hi+lo)//2
            if face.measure(text[:mid]+'…') <= width:
                lo = mid
            else:
                hi = mid
        return text[:lo]+'…'

    @property
    def offset(self):
        return self.offsets[self.filter or 0]

    @staticmethod
    def category(t):
        return t.get('category') or (AUTO_DONE if lane(t)==3 else None)

    @staticmethod
    def folder_text(name):
        return tr('已完成') if name is AUTO_DONE else name

    @staticmethod
    def folder_key(name):
        return 'auto:done' if name is AUTO_DONE else 'folder:'+name

    def folder_palette(self):
        if self.app.ui_theme=='dark':
            return (('#91baff','#203456'),('#80dfc2','#173e36'),('#f7c478','#493621'),
                    ('#ceaeff','#392a51'),('#ffadc6','#4d2939'),('#b5c6d7','#2b3745'))
        return (('#315ee9','#eaf0ff'),('#11755b','#e0f6ed'),('#915505','#fff1d7'),
                ('#7444bb','#f0e9ff'),('#b13764','#ffe9f1'),('#4a6177','#eaf0f4'))

    def folder_style(self,name):
        index=self.app.folder_colors.get(self.folder_key(name),0)
        return self.folder_palette()[index]

    def folder_editor(self,task=None,folder=None):
        from smooth_table import SmoothTaskTable
        a=self.app
        win=a.themed_dialog()
        win.title('任務資料夾')
        win.transient(a)
        win.geometry('720x510')
        win.minsize(570,360)
        win.bind('<Escape>',lambda e:win.destroy())
        root=ttk.Frame(win,padding=18)
        root.pack(fill='both',expand=True)
        ttk.Label(root,text='任務資料夾',font=(a.faces[1],-20)).pack(anchor='w')
        ttk.Label(root,text='勾選任務後輸入新名稱或選擇現有資料夾，不會移動檔案或改變渲染順序。',style='Muted.TLabel',wraplength=520).pack(anchor='w',pady=7)
        names=sorted(set(t['category'] for t in a.tasks if t.get('category')))
        bar=ttk.Frame(root)
        bar.pack(fill='x',pady=(3,10))
        ttk.Label(bar,text='資料夾名稱').pack(side='left',padx=(0,8))
        target=tk.StringVar(win,'' if folder is AUTO_DONE else folder or (task or {}).get('category',''))
        entry=ttk.Combobox(bar,textvariable=target,values=names)
        entry.pack(side='left',fill='x',expand=True)
        manager=ttk.Frame(root)
        manager.pack(fill='x',pady=(0,8))
        ttk.Label(manager,text='現有資料夾').pack(side='left',padx=(0,8))
        source=tk.StringVar(win,folder if isinstance(folder,str) else (task or {}).get('category',''))
        ttk.Combobox(manager,textvariable=source,values=names,state='readonly',width=20).pack(side='left')
        def manage(clear=False):
            name=target.get().strip()
            if not clear and not name:
                notice.configure(text='請勾選任務並填寫名稱');return
            if self.manage_folder(source.get(),'' if clear else name):win.destroy()
            else:notice.configure(text=a.status.get())
        ttk.Button(manager,text='重新命名資料夾',command=manage).pack(side='left',padx=5)
        ttk.Button(manager,text='解散資料夾',command=lambda:manage(True)).pack(side='left')
        colors=ttk.Frame(root)
        colors.pack(fill='x',pady=(0,10))
        ttk.Label(colors,text='資料夾底色').pack(side='left',padx=(0,10))
        palette=self.folder_palette()
        pick=tk.IntVar(win)
        swatches=[]
        def select(index):
            pick.set(index)
            for i,btn in enumerate(swatches):
                btn.configure(text='✓' if i==index else '')
        for i,(accent,tint) in enumerate(palette):
            btn=tk.Button(colors,width=3,relief='flat',bg=tint,fg=accent,
                          activebackground=tint,activeforeground=accent,cursor='hand2',
                          command=lambda i=i:select(i))
            btn.pack(side='left',padx=3)
            swatches.append(btn)
        def load_color(*_):
            name=target.get().strip()
            if not name and folder is AUTO_DONE:name=AUTO_DONE
            key=self.folder_key(name)
            if name is AUTO_DONE or name in names or key in a.folder_colors:
                select(a.folder_colors.get(key,0))
        target.trace_add('write',load_color)
        load_color()
        jobs={t['id']:t for t in a.tasks}
        marked={k for k,t in jobs.items() if t is task or (folder and self.category(t)==folder)
                or (not folder and k in a.tree.selection())}
        foot=ttk.Frame(root)
        foot.pack(side='bottom',fill='x',pady=(10,0))
        notice=ttk.Label(foot,style='Muted.TLabel')
        notice.pack(side='left')
        table=SmoothTaskTable(root,columns=('include','job','category','state'))
        table._rowheight=40
        table.palette=self.colors,self.tints
        table.apply_theme(**a.tree.colors)
        table.column('#0',width=0,minwidth=0)
        for col,title,width in zip(table.columns,('選取','任務名稱','任務資料夾','狀態'),(55,246,188,142)):
            table.column(col,width=width)
            table.heading(col,text=title)
        for side,axis,fill in [('bottom','x','x'),('right','y','y')]:
            sc=ttk.Scrollbar(root,orient='horizontal' if axis=='x' else 'vertical',command=getattr(table,axis+'view'))
            sc.pack(side=side,fill=fill)
            table.configure(**{axis+'scrollcommand':sc.set})
        table.pack(fill='both',expand=True)
        table.badges={}
        for key,t in jobs.items():
            table.insert('','end',iid=key,values=('',t['name'],self.folder_text(self.category(t)) or '—',LANES[lane(t)]))
            table.badges[key]={'state':lane(t)}
        def redraw():
            for k in jobs:table.set(k,'include','☑' if k in marked else '☐')
            notice.configure(text=tr('已勾選')+'  '+str(len(marked)),localize=False)
        def toggle(k):
            if k in jobs:marked.symmetric_difference_update([k]);redraw()
        def apply(clear=False):
            name=target.get().strip()
            builtin=folder is AUTO_DONE and not name and not clear
            if not builtin and (not marked or (not clear and not name)):
                notice.configure(text='請勾選任務並填寫名稱')
                return
            color_key=self.folder_key(AUTO_DONE if builtin else name)
            if self.assign(set() if builtin else marked,'' if clear else name,
                           None if clear else {color_key:pick.get()}):
                win.destroy()
            else:
                notice.configure(text=a.status.get())
        table.body.bind('<Button-1>',lambda e:toggle(table.identify_row(e.y)),add='+')
        table.body.bind('<space>',lambda e:toggle(table.focus()))
        ttk.Button(foot,text='套用',style='Primary.TButton',command=apply).pack(side='right')
        ttk.Button(foot,text='移出資料夾',style='Flat.TButton',command=lambda:apply(True)).pack(side='right',padx=8)
        redraw()
        a.show_centered(win)
        win.grab_set()
        entry.focus_set()
        entry.selection_range(0,'end')
        if task:table.see(task['id'])
        return win

    def assign(self,ids,name,colors=None):
        rows=[t for t in self.app.tasks if t['id'] in ids]
        if len(rows)!=len(ids):
            self.app.status.set('任務狀態已變更，無法復原此操作。')
            return False
        def apply():
            for t in rows:
                if name:t['category']=name
                else:t.pop('category',None)
            if colors:self.app.folder_colors.update(colors)
        return self.app.run_command('任務資料夾',apply,ids)

    def manage_folder(self,source,target):
        source,target=source.strip(),target.strip()
        if not source or source==target:return False
        a=self.app
        jobs=[t for t in a.tasks if t.get('category')==source]
        if not jobs:return False
        def apply():
            for t in jobs:
                if target:t['category']=target
                else:t.pop('category',None)
            color=a.folder_colors.pop(self.folder_key(source),None)
            if color is not None and target:
                a.folder_colors.setdefault(self.folder_key(target),color)
        return a.run_command('重新命名資料夾' if target else '解散資料夾',apply,[t['id'] for t in jobs])

    def fraction(self,scope,name):
        if scope=='list' and name is AUTO_DONE and (scope,name) not in self.animations:
            return float(self.app.completed_group_open('local'))
        return self.folds.get((scope,name),1.)

    def fold(self,scope,name):
        import time
        key=scope,name
        before=self.fraction(*key)
        target=1-(self.goals[key] if key in self.animations else round(before))
        if scope=='list' and name is AUTO_DONE:
            self.app.completed_folded['local']=not target
            self.app.tree.item(':completed',open=bool(target))
            self.app.runtime_save()
        self.goals[key]=target
        start=time.monotonic()
        self.animations[key]=start
        def animate():
            if self.animations.get(key)!=start:return
            u=min(1.,(time.monotonic()-start)/.2)
            self.folds[key]=before+(target-before)*u*u*(3-2*u)
            if scope=='list':self.app.tree._schedule()
            else:self.draw_board()
            if u<1:self.app.after(15,animate)
            else:self.animations.pop(key,None)
        animate()

    def arrangement(self,k):
        tasks=self.groups[k]
        step=self.step(k)
        buckets={}
        for i,t in enumerate(tasks):
            name=self.category(t)
            buckets.setdefault(name or (i,),[]).append(i)
        entries,parents=[],[]
        top=0
        for name,indices in buckets.items():
            if isinstance(name,tuple):
                entries.append((top,indices[0],0,step))
                top+=step
                continue
            fraction=self.fraction(k,name)
            height=round(len(indices)*step*fraction)
            parents.append((top,top+36+height,name,len(indices),fraction))
            top+=36
            for j,i in enumerate(indices):
                left=height-j*step
                if left<=0:break
                entries.append((top+j*step,i,6,min(step,left)))
            top+=height+7
        return top,entries,parents

    def folder_at(self,e):
        if e.y>=39:
            return next(((k,n) for x,y,r,b,k,n in self.folder_hits if x<=e.x<=r and y<=e.y<=b),None)

    def step(self,k):
        return 166 if k==1 else 131

    def scroll_to(self,command,value,units=None,index=None):
        k=(self.filter or 0) if index is None else index
        page=max(1,self.board.winfo_height()-39)
        extent=self.arrangement(k)[0]
        if command=='moveto': self.offsets[k]=round(float(value)*extent)
        else:self.offsets[k]+=round(float(value)*(page if units=='pages' else 58))
        self.draw_board()

    def column_at(self,x):
        return next((k for k,(l,r) in self.columns.items() if l<=x<r),None)

    def wheel(self,e):
        k=self.column_at(e.x)
        if k is not None:
            delta=-1 if e.num==4 else 1 if e.num==5 else -e.delta/120
            self.scroll_to('scroll',delta,index=k)
        return 'break'

    def draw_board(self,event=None):
        if self.mode!='board' or not hasattr(self,'base'):return
        c=self.board
        w,h=c.winfo_width(),c.winfo_height()
        if w<250 or h<40:return
        c.delete('all')
        self.folder_hits=[]
        self.thumbs=[]
        self.title_hints=[]
        self.targets=[]
        self.columns={}
        self.pictures=[]
        indexes=self.visible()
        for k,bar in enumerate(self.bars):
            if k not in indexes:bar.place_forget()
        page=h-39
        selected=self.app.tree.selection()
        for col,k in enumerate(indexes):
            x=col*(w+8)//len(indexes)
            r=(col+1)*(w+8)//len(indexes)-8
            self.columns[k]=(x,r)
            items=self.groups[k]
            step=self.step(k)
            length,entries,parents=self.arrangement(k)
            extent=max(page,length)
            offset=self.offsets[k]=min(max(0,self.offsets[k]),extent-page)
            box(c,x,0,r,h,self.panel)
            bar=self.bars[k]
            if extent>page:
                bar.place(x=r-12,y=39,width=12,height=page)
                bar.set(offset/extent,(offset+page)/extent)
                r-=12
            else:bar.place_forget()
            if not items:
                text='沒有符合的任務' if self.query.get() else '尚無遠端任務' if getattr(self,'remote_only',False) else '拖入 .blend 或資料夾' if k in (0,2) else '尚無任務'
                box(c,x+6,40,r-6,108,self.base,self.line)
                label(c,(x+r)/2,74,tr(text),self.muted,12,anchor='center')
            for begin,finish,name,count,frac in parents:
                top,bottom=39+begin-offset,39+finish-offset
                if bottom<38 or top>h:continue
                accent,tint=self.folder_style(name)
                box(c,x+3,top,r-3,bottom,tint,accent,10)
                self.folder_hits.append((x+3,top,r-3,top+35,k,name))
                label(c,x+13,top+17,'▾' if frac>.5 else '▸',accent,14)
                label(c,x+30,top+17,self.fit(self.folder_text(name),self.name_font,r-x-76),accent,13,True)
                label(c,r-15,top+17,str(count),accent,12,True,'e')
            outer_x,outer_r=x,r
            for begin,j,inset,reveal in entries:
                x,r=outer_x+inset,outer_r-inset
                t=items[j]
                y=39+begin-offset
                if y>=h:break
                if y+reveal<38:continue
                if reveal<step:
                    box(c,x+5,y,r-5,y+max(1,reveal-4),self.base,self.line)
                    if reveal>35:self.card_title(x+15,y+18,t['name'],r-x-30,13)
                    continue
                active=t['id'] in selected
                box(c,x+5,y,r-5,y+step-7,self.base,self.colors[1] if active else self.line)
                self.targets.append((x+5,y,r-5,y+step-7,t))
                l,end=x+15,r-15
                n,m=frames(t)
                state=tr('已略過') if k==2 else self.app.task_status(t)
                state=self.fit(state,self.small_font,max(44,end-l-58))
                sw=self.small_font.measure(state)+12
                box(c,end-sw,y+10,end,y+31,self.tints[k],radius=6)
                label(c,end-6,y+20,state,self.colors[k],12,anchor='e')
                label(c,l,y+20,self.fit(tr('遠端')+' · '+t['remote'],self.small_font,end-l-sw-8) if t.get('remote') else 'Octane' if t.get('use_octane') else 'Blender',self.muted,11)
                if k==3 or (k==1 and self.app.thumbnail(t)):
                    img=self.app.thumbnail(t)
                    side=max(44,min(76,(end-l)//2-7))
                    top=y+37
                    box(c,l,top,l+side,top+side,self.panel,radius=9)
                    if img:
                        from visuals import square
                        source=getattr(self.app,'thumbnail_sources',{}).get(t.get('thumbnail'),img)
                        pic=square(source,side)
                        self.pictures.append(pic)
                        c.create_image(l,top,image=pic,anchor='nw')
                        self.thumbs.append((l,top,side,t,source))
                    else:
                        label(c,l+side/2,top+side/2,tr('尚無縮圖'),self.muted,10,anchor='center')
                    left=l+side+10
                    space=end-left
                    self.card_title(left,y+49,t['name'],space,15)
                    label(c,left,y+74,self.fit(f"{t['start']}–{t['end']}",self.small_font,space),self.muted,12)
                    box(c,left,y+88,end,y+92,self.line)
                    box(c,left,y+88,left+(end-left)*n/m,y+92,self.colors[k])
                    if space>=94:label(c,left,y+108,self.fit(f'{n:,} / {m:,} '+tr('幀'),self.small_font,space-42),self.muted,11)
                    label(c,end,y+108,f'{n/m:.0%}',self.colors[k],12,True,'e')

                else:
                    self.card_title(l,y+49,t['name'],end-l,15)
                    label(c,l,y+74,self.fit(f"{t['start']}–{t['end']}",self.small_font,end-l-40),self.muted,12)
                    label(c,end,y+74,f'{n/m:.0%}',self.colors[k],12,True,'e')
                    box(c,l,y+88,end,y+92,self.line)
                    if n:box(c,l,y+88,l+(end-l)*n/m,y+92,self.colors[k])
                    label(c,l,y+108,f'{n:,} / {m:,}',self.muted,11)
                    label(c,end,y+108,'#'+str(self.positions[t['id']]).zfill(2),self.muted,11,anchor='e')
                if k==1:
                    from render_info import labels
                    avg,eta=labels(t)
                    c.create_line(l,y+121,end,y+121,fill=self.line)
                    label(c,l,y+137,tr('平均')+' '+avg,self.muted,11)
                    label(c,end,y+137,'ETA '+eta,self.colors[k],11,False,'e')
                    if t.get('remote'):
                        health=tr('已斷線') if t.get('connection_state')=='offline' else tr('資料過期') if t.get('connection_state')=='stale' else tr('更新')+f" {t.get('updated_seconds',0)}s"
                        label(c,l,y+153,health,self.muted,10)
            x,r=outer_x,outer_r
            c.create_rectangle(x,0,r+1,37,fill=self.panel,outline='')
            c.create_oval(x+10,15,x+18,23,fill=self.colors[k],outline='')
            label(c,x+24,19,tr(LANES[k]),self.text,13,True)
            box(c,r-43,8,r-7,30,self.base,self.line,6)
            label(c,r-25,19,str(len(items)),self.muted,12,anchor='center')
        if self.guide:self.paint_guide(*self.guide)

        elif c.winfo_ismapped():
            from types import SimpleNamespace
            self.hover_image(SimpleNamespace(x=c.winfo_pointerx()-c.winfo_rootx(),y=c.winfo_pointery()-c.winfo_rooty()))

    def thumbnail_at(self,x,y):
        if y<39:return
        return next((entry for entry in getattr(self,'thumbs',())
                     if entry[0]<=x<entry[0]+entry[2] and entry[1]<=y<entry[1]+entry[2]),None)

    def card_title(self,x,y,title,width,size=15):
        c=self.board
        family=self.app.faces[3 if title.isascii() else 1]
        pixels=round(size*min(1.25 if size<15 else 1.18,self.app.text_percent.get()/100))
        face=(family,-pixels)
        def fits(text):
            return int(c.tk.call('font','measure',face,text))<=width-2
        shown=title
        if not fits(title):
            low,high=0,len(title)
            while high-low>1:
                mid=(low+high)//2
                if fits(title[:mid]+'...'):low=mid
                else:high=mid
            shown=title[:low]+'...'
            self.title_hints.append((x,y-13,x+width,y+13,title))
        c.create_text(x,y,text=shown,fill=self.text,anchor='w',font=face)

    def hover_image(self,e=None):
        c=self.board
        c.delete('magnifier')
        c.delete('full_title')
        if e and e.y>=39 and not self.guide:
            for l,top,r,bottom,title in getattr(self,'title_hints',()):
                if l<=e.x<=r and top<=e.y<=bottom:
                    tip=c.create_text(0,0,text=title,width=max(60,min(500,c.winfo_width()-32)),
                                      font=(self.app.faces[0],-14),anchor='nw',fill=self.text,tags='full_title')
                    x1,y1,x2,y2=c.bbox(tip)
                    x=max(10,min(e.x,c.winfo_width()-x2-12))
                    y=e.y+20 if e.y+30+y2<c.winfo_height() else max(9,e.y-y2-20)
                    c.move(tip,x,y)
                    bg=c.create_rectangle(x+x1-7,y+y1-5,x+x2+7,y+y2+5,fill=self.panel,outline=self.line,tags='full_title')
                    c.tag_lower(bg,tip)
                    break
        if not e:
            c.configure(cursor='')
            return
        c.configure(cursor='hand2' if self.hit(e) or self.folder_at(e) else '')
        item=self.thumbnail_at(e.x,e.y)
        if not item or self.guide:return
        x,y,s,_,_=item
        # Keep the hover ring below the fixed column header when partially scrolled.
        top=max(39,y-2)
        color=self.colors[1]
        right,bottom=x+s+2,y+s+2
        left=x-2
        r=min(11,(bottom-top)/2)
        c.create_polygon(left+r,top,right-r,top,right,top,right,top+r,
                         right,bottom-r,right,bottom,right-r,bottom,left+r,bottom,
                         left,bottom,left,bottom-r,left,top+r,left,top,left+r,top,
                         smooth=True,width=2,outline=color,fill='',tags='magnifier')
        cy=max(top+12,y+s//2)
        if cy+11>y+s:return
        cx=x+s//2
        c.create_oval(cx-13,cy-13,cx+13,cy+13,fill='#172341',outline='white',tags='magnifier')
        c.create_oval(cx-7,cy-7,cx+4,cy+4,outline='white',width=2,tags='magnifier')
        for coords in [(-5,-2,2,-2),(-2,-5,-2,2),(3,3,8,8)]:
            a,b,u,v=coords
            c.create_line(cx+a,cy+b,cx+u,cy+v,fill='white',width=2,tags='magnifier')

    def open_image(self,t,fallback):
        if t.get('remote'):
            if self.app.__dict__.get('network'):self.app.network.open_remote_sequence(t)
            return
        from sequence_view import Viewer
        if not self.app.grab_current():
            self.viewer=Viewer(self,t,fallback).win

    def paint_guide(self,x,y,allowed):
        self.board.delete('magnifier')
        self.guide=(x,y,allowed)
        name=self.drop_name or (self.drag[0]['name'] if self.drag else '')
        if name:
            k=self.column_at(x)
            ok=k in allowed and 0<=y<self.board.winfo_height()
            title=tr('放到這裡')+' · '+tr(LANES[k]) if ok else tr('請移到引導框內')
            self.preview.move(self.board,x,y,name,title,ok)
        c=self.board
        c.delete('guide')
        h=c.winfo_height()
        for k in allowed:
            if k not in self.columns:continue
            l,r=self.columns[k]
            active=l<=x<r and 0<=y<h
            color=self.colors[1] if active else self.colors[k]
            c.create_rectangle(l+2,2,r-3,h-3,outline=color,width=3 if active else 2,dash=() if active else (6,4),tags='guide')
            if active:
                line=max(39,min(h-4,39+self.drop_point(k,y)[1]-self.offsets[k]))
                c.create_line(l+8,line,r-10,line,width=3,fill=color,tags='guide')
                c.create_rectangle(l+3,4,r-4,35,fill=self.tints[1],outline='',tags='guide')
                c.create_text((l+r)/2,19,text=tr('放到這裡')+' · '+tr(LANES[k]),fill=color,font=(self.app.faces[0],-12),tags='guide')

    def drop_point(self,k,y):
        length,entries,_=self.arrangement(k)
        pos=y-39+self.offsets[k]
        for top,i,_,h in entries:
            if pos<top+h/2:return i,top
        return len(self.groups[k]),length

    def drop_index(self,k,y):
        return self.drop_point(k,y)[0]

    def cancel_drag(self):
        self.preview.hide()
        self.drop_name=None
        self.drag=self.guide=None
        self.board.delete('guide')
        self.board.configure(cursor='')

    def motion(self,e):
        if not self.drag:return
        t,x,y,k=self.drag
        if abs(x-e.x)+abs(y-e.y)<5 or t is self.app.current:return
        self.board.configure(cursor='fleur')
        allowed=(0,2) if k in (0,2) else (k,)
        col=self.column_at(e.x)
        if col in allowed:
            if e.y<44:self.scroll_to('scroll',-.35,index=col)
            elif e.y>self.board.winfo_height()-22:self.scroll_to('scroll',.35,index=col)
        self.paint_guide(e.x,e.y,allowed)

    def release(self,e):
        drag,guide=self.drag,self.guide
        self.cancel_drag()
        if drag and guide:
            folder=self.folder_at(e)
            if folder and folder[1] is not AUTO_DONE:
                self.assign({t['id'] for t in self.app.selected_tasks()},folder[1])
                return
        if drag and not guide:
            t,x,y,k=drag
            start=self.thumbnail_at(x,y)
            if start and start[3] is t and self.thumbnail_at(e.x,e.y) is start:
                self.hover_image()
                self.open_image(t,start[4])
                return
        if not drag or not guide or not 0<=e.y<self.board.winfo_height():return
        t,_,_,original=drag
        k=self.column_at(e.x)
        if k not in guide[2] or lane(t)!=original:return
        group=self.groups[k]
        idx=self.drop_index(k,e.y)
        anchor=group[idx] if idx<len(group) else group[-1] if group else None
        self.reposition(t,anchor,idx==len(group),k)

    def reposition(self,t,anchor,after,k):
        a=self.app
        jobs=a.selected_tasks() if t['id'] in a.tree.selection() else [t]
        try: a.move_tasks(jobs,anchor,after,k)
        except ValueError as exc: a.status.set(str(exc))

    def reset_drag(self,e=None):
        self.preview.hide()
        self.list_drag=None
        self.app.tree.body.configure(cursor='arrow')
        self.app.tree.body.delete('insert')

    def list_press(self,e):
        tree=self.app.tree
        key=tree.identify_row(e.y)
        self.list_drag=None
        if tree.identify_column(e.x)=='#4':return
        t=next((t for t in self.app.tasks if t['id']==key),None)
        if t and t is not self.app.current:self.list_drag=(t,e.y)

    def list_motion(self,e):
        drag=getattr(self,'list_drag',None)
        if not drag or abs(drag[1]-e.y)<5:return
        tree=self.app.tree
        c=tree.body
        c.configure(cursor='sb_v_double_arrow')
        self.preview.move(c,e.x,e.y,drag[0]['name'],tr('調整任務順序'))
        c.delete('insert')
        if e.y<15 or e.y>c.winfo_height()-15:tree.yview('scroll',-1 if e.y<15 else 1,'units')
        key=tree.identify_row(e.y)
        if key and key!=':completed':
            _,y,_,h=tree.bbox(key)
            y+=h if e.y>y+h/2 else 0
            c.create_line(0,y,c.winfo_width(),y,width=3,fill=self.colors[1],tags='insert')

    def list_release(self,e):
        tree=self.app.tree
        drag=getattr(self,'list_drag',None)
        self.reset_drag()
        if not drag or abs(drag[1]-e.y)<5:return
        anchor=next((t for t in self.app.tasks if t['id']==tree.identify_row(e.y)),None)
        folder=tree.folder_at(e.y)
        if folder is not None and folder is not AUTO_DONE:
            self.assign({t['id'] for t in self.app.selected_tasks()},folder)
            return
        if anchor:
            _,y,_,h=tree.bbox(anchor['id'])
            self.reposition(drag[0],anchor,e.y>y+h/2,lane(drag[0]))

    def install_drop(self,event):
        import sys
        if sys.platform=='win32' and not getattr(self,'drop_target',None):
            from file_drop import DropTarget
            try:self.drop_target=DropTarget(self)
            except OSError as exc:self.app.status.set(tr('無法啟用檔案拖放')+' '+str(exc))

    def close_drop(self,event):
        if getattr(self,'drop_target',None):self.drop_target.close()

    def import_files(self,paths,k):
        a=self.app
        if k not in (0,2) or a.adding_task or a.grab_current():return
        self.query.set('')
        a.adding_task=True
        try:
            if any(Path(name).is_dir() for name in paths):
                from folder_import import FolderPicker
                FolderPicker(a,paths,k==2).show()
                return
            for name in paths:
                p=Path(name)
                if p.suffix.lower()!='.blend' or not p.is_file():continue
                a.dialog(initial=dict(name=p.stem,blend=str(p),output=str(p.parent/(p.stem+'_render')),drop_lane=k))
        finally:a.adding_task=False

    def hit(self,e):
        if e.y >= 38:
            return next((t for x,y,r,b,t in getattr(self,'targets',()) if x<=e.x<=r and y<=e.y<=b),None)

    def pick(self,e,edit=False,menu=False):
        parent=self.folder_at(e)
        if edit and (parent or not getattr(self,'card_press',None)):
            self.cancel_drag()
            return 'break'
        if parent:
            self.cancel_drag()
            self.card_press=None
            self.app.tree.selection_set(())
            if menu:self.folder_editor(folder=parent[1])
            else:self.fold(*parent)
            return 'break'
        t = self.hit(e) if e.y>=38 else None
        if edit and t is not self.card_press:return 'break'
        self.card_press=t if not menu else None
        self.drag=(t,e.x,e.y,lane(t)) if t and not t.get('remote') and not (menu or edit) else None
        a = self.app
        same = t and self.app.tree.selection() == (t['id'],)
        self.board.focus_set()
        if t:
            rows=[job['id'] for k in self.visible() for job in self.groups[k]]
            if not (menu and t['id'] in a.tree.selection()) and not edit:
                a.tree.select_click(t['id'],getattr(e,'state',0),rows)
        else: a.tree.selection_set(())
        if not t:
            return
        a.tree.focus(t['id'])
        if t.get('remote'):
            if edit or menu: self.app.activate_task(t)
            return 'break'
        if menu:
            import task_popup
            task_popup.local(a,e)
        elif edit and same and not self.thumbnail_at(e.x,e.y):
            a.activate_task(t)



