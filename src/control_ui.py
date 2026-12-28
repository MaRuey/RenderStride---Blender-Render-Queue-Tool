"""Shared controls for the two remote queue views."""
import tkinter as tk
from ui_text import ttk,tr
from dashboard import LANES,lane,box,label

class Filters:
    def __init__(self,root,app,table=None):
        self.app,self.table=app,table
        self.rows=[]
        self.kind=None
        self.query=tk.StringVar(root)
        self.bar=ttk.Frame(root)
        self.bar.pack(fill='x',pady=3)
        ttk.Entry(self.bar,textvariable=self.query,width=20).pack(side='right')
        ttk.Label(self.bar,text='搜尋任務',style='Muted.TLabel').pack(side='right',padx=5)
        self.canvas=c=tk.Canvas(self.bar,height=32,highlightthickness=0,cursor='hand2')
        c.pack(fill='x',expand=True)
        c.bind('<Configure>',lambda e:self.draw())
        c.bind('<Button-1>',self.pick)
        self.query.trace_add('write',lambda *_:self.apply(True))

    def pick(self,e):
        for l,r,k in self.hits:
            if l<=e.x<r:
                self.kind=k
                self.apply(True)
                break

    def update(self,rows):
        self.rows=rows
        self.apply()

    def apply(self,reset=False):
        if self.table is None:return
        tree=self.table
        q=self.query.get().strip().casefold()
        self.matches=[t for t in self.rows if not q or any(q in str(t.get(f,'')).casefold() for f in ('name','output','remote_sender','blend'))]
        tree.lanes={t['id']:lane(t) for t in self.rows}
        tree.order={t['id']:i for i,t in enumerate(self.rows,1)}
        tree.allowed=None if not q and self.kind is None else {t['id'] for t in self.matches if self.kind is None or lane(t)==self.kind}
        if tree.allowed is not None and tree.selection() and tree.selection()[0] not in tree.allowed:tree.selection_set(())
        if reset:tree._y=0
        tree._schedule()
        self.draw()

    def draw(self):
        c,d=self.canvas,self.app.dashboard
        if hasattr(self,'on_draw'):self.on_draw()
        if not hasattr(d,'base'):return
        c.configure(bg=d.base)
        c.delete('all')
        self.hits=[]
        rows=getattr(self,'matches',[])
        if self.table is not None:self.table.palette=d.colors,d.tints
        x=0
        for k in [None,0,2,1,3,4]:
            active=self.kind==k
            title=tr('全部' if k is None else LANES[k])
            count=sum(1 for t in rows if k is None or lane(t)==k)
            right=x+max(81,d.small_font.measure(title)+54)
            label(c,x+4,14,title,d.colors[1] if active else d.muted,12,active)
            box(c,right-39,4,right-8,24,d.tints[1] if active else d.panel)
            label(c,right-24,14,str(count),d.text,11,anchor='center')
            if active:c.create_line(x,30,right-4,30,width=2,fill=d.colors[1])
            self.hits.append((x,right,k))
            x=right
