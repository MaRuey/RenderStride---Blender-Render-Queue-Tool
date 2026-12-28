"""Theme-aware nine-slice ttk backgrounds and non-activating drag feedback."""
import tkinter as tk
from tkinter import ttk
import math, struct, zlib
from ui_text import tr


def _surface(owner,color,outline):
    # 9-slice RGBA tile with a one-pixel inset and antialiased corners.
    def chunk(tag,data):
        return struct.pack('>I',len(data))+tag+data+struct.pack('>I',zlib.crc32(tag+data))
    rgb=bytes.fromhex(color[1:])
    edge=bytes.fromhex(outline[1:])
    buf=bytearray()
    n=22
    for y in range(n):
        buf.append(0)
        for x in range(n):
            dx=max(0,abs(x+.5-11)-3)
            dy=max(0,abs(y+.5-11)-3)
            d=math.hypot(dx,dy)
            alpha=max(0,min(1,7.5-d))
            f=max(0,min(1,6.5-d))
            buf.extend(round(a*f+b*(1-f)) for a,b in zip(rgb,edge))
            buf.append(round(255*alpha))
    data=b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('>IIBBBBB',n,n,8,6,0,0,0))+chunk(b'IDAT',zlib.compress(buf))+chunk(b'IEND',b'')
    return tk.PhotoImage(master=owner,data=data,format='png')


def buttons(app,dark):
    s=ttk.Style(app)
    d=app.dashboard
    prefix='RsDark' if dark else 'RsLight'
    checks(app,s,prefix)
    base,panel,hover=d.base,d.panel,d.hover
    pressed='#414d63' if dark else '#dae4fa'
    normal='#292f3b' if dark else '#f2f5fa'
    images=app.__dict__.setdefault('_round_images',{})
    def tile(color,edge=None):
        key=(color,edge or color)
        if key not in images:images[key]=_surface(app,*key)
        return images[key]
    for name,fill,over,down in [
        ('TButton',normal,hover,pressed),('TMenubutton',normal,hover,pressed),
        ('Theme.TButton',panel,hover,pressed),('Rail.TButton',panel,hover,pressed),
        ('Tool.TButton',base,hover,pressed),('Flat.TButton',panel,hover,pressed),
        ('Flat.TMenubutton',panel,hover,pressed),('Active.TButton',d.tints[1],hover,pressed),
        ('Primary.TButton','#315be6','#264fd0','#193fae'),
        ('Start.TButton',d.tints[3],'#235746' if dark else '#c9f2df',d.tints[3]),
        ('Danger.TButton',d.tints[2],'#68344a' if dark else '#ffdcdf',d.tints[2])]:
        element=prefix+name.replace('.','')+'.round'
        if element not in s.element_names():
            s.element_create(element,'image',tile(fill),
                ('disabled',tile(base if name=='Tool.TButton' else panel)),('pressed',tile(down)),('active',tile(over)),
                ('focus',tile(fill,d.colors[1])),border=9,padding=0,sticky='nsew')
        menu=name.endswith('TMenubutton')
        kind='Menubutton' if menu else 'Button'
        children=[(kind+'.label',{'sticky':'nswe'})]
        if menu:children.insert(0,('Menubutton.indicator',{'side':'right','sticky':'e'}))
        s.layout(name,[(element,{'sticky':'nswe','children':[(kind+'.padding',{'sticky':'nswe','children':children})]})])
        ink={'Primary.TButton':'#ffffff','Start.TButton':d.colors[3],'Danger.TButton':d.colors[2],
             'Active.TButton':d.colors[1]}.get(name,d.text)
        s.configure(name,foreground=ink,background=panel if name.startswith('Rail') else base,anchor='w' if name.startswith('Rail') else 'center')
        s.map(name,background=[('!disabled',panel if name.startswith('Rail') else base),('disabled',base)],
              foreground=[('disabled',d.muted),('pressed',ink),('active',ink)])
    s.configure('TMenubutton',padding=(8,7))
    s.configure('Tool.TButton',padding=(5,6))


class DragPreview:
    def __init__(self,dashboard):
        self.d=dashboard
        self.win=None

    def move(self,widget,x,y,name,subtitle,valid=True):
        from dashboard import box,label
        if not self.win:
            w=self.win=tk.Toplevel(self.d.app,takefocus=False)
            w.withdraw()
            w.overrideredirect(True)
            w.attributes('-alpha',.81)
            w.attributes('-topmost',True)
            bg=self.d.base
            if w.tk.call('tk','windowingsystem')=='win32':
                bg='#ff00fe'
                w.attributes('-transparentcolor',bg)
                # Keep the native OLE target and mouse capture on the underlying board.
                import ctypes as C
                u=C.windll.user32
                w.update_idletasks()
                hwnd=C.c_void_p(int(str(w.wm_frame()),0))
                style=u.GetWindowLongW(hwnd,-20)
                u.SetWindowLongW(hwnd,-20,style|0x08000000|0x80000|0x20|0x80)
            self.canvas=tk.Canvas(w,highlightthickness=0,bg=bg,bd=0)
            self.canvas.pack(fill='both',expand=True)
            self.last=None
        w=self.win
        width,height=238,60
        key=(name,subtitle,valid)
        if key!=self.last:
            self.last=key
            c,d=self.canvas,self.d
            c.delete('all')
            color=d.colors[1 if valid else 2]
            box(c,1,1,width-2,height-2,d.base,color,radius=12)
            box(c,12,13,46,47,d.tints[1 if valid else 2],radius=8)
            label(c,29,30,'+' if valid else '×',color,20,True,'center')
            label(c,56,20,d.fit(name,d.small_font,152),d.text,13,True)
            label(c,56,40,d.fit(subtitle,d.small_font,159),color,12)
        left=widget.winfo_rootx()+x
        top=widget.winfo_rooty()+y
        left+=18 if x+width+18<widget.winfo_width() else -width-12
        top+=18 if y+height+18<widget.winfo_height() else -height-12
        w.geometry(f'{width}x{height}+{left}+{top}')
        if not w.winfo_ismapped():w.deiconify()

    def hide(self):
        if self.win:
            w,self.win=self.win,None
            if w.winfo_exists():w.destroy()


def square(source,size):
    from smooth_table import rounded
    cache=source.__dict__.setdefault('_square',{})
    if size not in cache:
        w,h=source.width(),source.height()
        n=min(w,h)
        x,y=(w-n)//2,(h-n)//2
        crop=tk.PhotoImage(master=tk._default_root,width=n,height=n)
        source.tk.call(str(crop),'copy',str(source),'-from',x,y,x+n,y+n)
        if len(cache)>=3:cache.clear()
        cache[size]=rounded(crop,size,size)
    return cache[size]

def check_image(owner,n,on,hot=False,disabled=False):
    root=owner._root()
    dark=getattr(root,'ui_theme','')=='dark'
    cache=root.__dict__.setdefault('_check_tiles',{})
    key=n,on,hot,disabled,dark
    if key in cache:return cache[key]
    edge='#8797ad' if dark else '#9caabd'
    blue='#4c79ff' if dark else '#315be6'
    if disabled:blue=edge='#798697' if dark else '#b5c1d0'
    if hot and not disabled:edge=blue
    color=blue if on else ('#303746' if dark else '#ffffff')
    border=blue if on else edge
    def rgb(s):return bytes.fromhex(s[1:])
    fill,stroke=rgb(color),rgb(border)
    def dist(x,y,a,b,u,v):
        t=min(1,max(0,((x-a)*u+(y-b)*v)/(u*u+v*v)))
        return math.hypot(x-a-u*t,y-b-v*t)
    buf=bytearray()
    for j in range(n):
        buf.append(0)
        for i in range(n):
            x,y=(i+.5)*18/n,(j+.5)*18/n
            d=math.hypot(max(0,abs(x-9)-4),max(0,abs(y-9)-4))
            a=min(1,max(0,(4.6-d)*n/18+.5))
            f=min(1,max(0,(3.4-d)*n/18+.5))
            z=min(dist(x,y,4.8,9.2,2.8,2.8),dist(x,y,7.6,12,5.7,-6))
            g=min(1,max(0,(1.03-z)*n/18+.5)) if on else 0
            buf.extend(round((v*f+w*(1-f))*(1-g)+255*g) for v,w in zip(fill,stroke))
            buf.append(round(255*a))
    def part(k,v):
        return struct.pack('>I',len(v))+k+v+struct.pack('>I',zlib.crc32(k+v))
    png=bytes.fromhex('89504e470d0a1a0a')+part(b'IHDR',struct.pack('>IIBBBBB',n,n,8,6,0,0,0))+part(b'IDAT',zlib.compress(buf))+part(b'IEND',b'')
    cache[key]=tk.PhotoImage(master=root,data=png,format='png')
    return cache[key]


def checks(app,s,prefix):
    name=prefix+'.tick'
    if name not in s.element_names():
        pic=lambda *args:check_image(app,18,*args)
        s.element_create(name,'image',pic(False),('disabled','selected',pic(True,False,True)),
                         ('disabled',pic(False,False,True)),('selected','active',pic(True,True)),
                         ('selected',pic(True)),('active',pic(False,True)),('focus',pic(False,True)),sticky='w')
    s.layout('TCheckbutton',[('Checkbutton.padding',{'sticky':'nswe','children':[
        (name,{'side':'left','sticky':'w'}),('Checkbutton.focus',{'side':'left','children':[
        ('Checkbutton.label',{'sticky':'nswe'})]})]})])
    s.configure('TCheckbutton',padding=(2,3))


class Search(tk.Canvas):
    def __init__(self,parent,d):
        super().__init__(parent,width=225,height=34,highlightthickness=0,bd=0)
        self.d=d
        self.entry=tk.Entry(self,textvariable=d.query,bd=0,highlightthickness=0,relief='flat',font=(d.app.faces[0],-13))
        self.entry.place(x=31,rely=.5,relwidth=1,width=-60,anchor='w')
        self.hint=tk.Label(self,text=tr('搜尋任務'),bd=0,font=(d.app.faces[0],-13))
        self.hint.bind('<Button-1>',lambda e:self.entry.focus_set())
        self.bind('<Button-1>',self.click)
        self.bind('<Configure>',self.paint)
        for event in ('<FocusIn>','<FocusOut>'):self.entry.bind(event,self.paint)
        self.entry.bind('<Escape>',lambda e:d.query.set(''))
    def click(self,e):
        if e.x>self.winfo_width()-29:self.d.query.set('')
        self.entry.focus_set()
    def paint(self,*args):
        from dashboard import box
        d=self.d
        if not hasattr(d,'base'):return
        w=self.winfo_width()
        self.delete('all')
        active=self.focus_get()==self.entry
        ink=d.colors[1] if active else d.muted
        self.configure(bg=d.base)
        box(self,0,1,w,33,d.panel,radius=15)
        self.create_oval(11,10,21,20,outline=ink,width=1.6)
        self.create_line(20,19,25,24,fill=ink,width=1.6)
        self.entry.configure(bg=d.panel,fg=d.text,insertbackground=d.text)
        self.hint.configure(text=tr('搜尋任務'),bg=d.panel,fg=d.muted)
        if d.query.get() or active:self.hint.place_forget()
        else:self.hint.place(x=31,rely=.5,anchor='w')
        if d.query.get():self.create_text(w-16,17,text='×',font=('Segoe UI',-17),fill=d.muted)
