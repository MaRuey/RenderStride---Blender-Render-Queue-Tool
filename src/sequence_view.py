"""Static cards open this bounded, local-only sequence viewer."""
import time
import tkinter as tk
from pathlib import Path
from collections import OrderedDict
from threading import Thread
from queue import Queue,Empty
from ui_text import ttk,tr
try:
    from PIL import Image
except ImportError:
    Image=None


def sequence(t):
    rows={}
    for f,path in (t.get('completed') or {}).items():
        try:n=int(f)
        except (TypeError,ValueError):continue
        if isinstance(path,str) and path and t['start']<=n<=t['end']:rows[n]=path
    return sorted(rows.items()) or [(t['start'],None)]


def metadata(path,w,h,kind,cache):
    n=Path(path).stat().st_size
    size=f'{n/1048576:.2f} MB' if n>=1048576 else f'{n/1024:.1f} KB'
    return '    ·    '.join([tr('預覽快取' if cache else '輸出檔'),Path(path).name,f'{w} × {h} px',kind,size])


def crop_rect(w,h,width,height,view):
    zoom,cx,cy,level=view[:4]
    scale=min(width/w,height/h)*zoom
    rw,rh=min(w,width/scale),min(h,height/scale)
    x=max(0,min(w-rw,cx*w-rw/2))
    y=max(0,min(h-rh,cy*h-rh/2))
    return (x,y,x+rw,y+rh),(max(1,round(rw*scale/level)),max(1,round(rh*scale/level)))


def decode(path,width,height,view=(1,.5,.5,1)):
    with Image.open(path) as im:
        w,h=im.size
        kind=im.format
        rect,dims=crop_rect(w,h,width,height,view)
        alpha='A' in im.getbands() or 'transparency' in im.info
        mode='RGBA' if alpha else 'RGB'
        src=im if im.mode==mode else im.convert(mode)
        filt=getattr(Image,'Resampling',Image)
        if view[3]>1:
            pic=src.resize(dims,filt.BOX,box=rect)
        else:
            pic=src.resize(dims,filt.BILINEAR,box=rect)
        if alpha:
            bg=pattern(dims).copy()
            bg.paste(pic,mask=pic.getchannel('A'))
            pic=bg
        return f'P6\n{dims[0]} {dims[1]}\n255\n'.encode()+pic.tobytes(),w,h,kind


def tk_preview(a,path,width,height,view=(1,.5,.5,1)):
    im=tk.PhotoImage(master=a,file=path)
    w,h=im.width(),im.height()
    rect,(width,height)=crop_rect(w,h,width,height,view)
    x,y,r,b=map(round,rect)
    x,y=min(x,w-1),min(y,h-1)
    r,b=max(x+1,r),max(y+1,b)
    factor=max(1,int(min((r-x)/width,(b-y)/height)))
    if factor>1 or (x,y,r,b)!=(0,0,w,h):
        cut=tk.PhotoImage(master=a)
        a.tk.call(str(cut),'copy',str(im),'-from',x,y,r,b,'-subsample',factor,factor)
        im=cut
    iw,ih=im.width(),im.height()
    s=max(1,round(14*max(iw/width,ih/height)))
    tile=tk.PhotoImage(master=a,width=2*s,height=2*s)
    tile.put('#dbe0e7',to=(0,0,2*s,2*s))
    for i in (0,s):tile.put('#b4bdc9',to=(i,i,i+s,i+s))
    merged=tk.PhotoImage(master=a,width=iw,height=ih)
    a.tk.call(str(merged),'copy',str(tile),'-to',0,0,iw,ih)
    a.tk.call(str(merged),'copy',str(im),'-compositingrule','overlay')
    return native_resize(a,merged,width,height),w,h,Path(path).suffix[1:].upper()


import json,math,sys,os,subprocess
from functools import lru_cache
from threading import Event


def valid_fps(value):
    try:rate=float(value)
    except (TypeError,ValueError,OverflowError):return None
    return rate if math.isfinite(rate) and 0.001<=rate<=32767 else None


def source_rate(t):
    settings=t.get('render_settings') or {}
    return valid_fps(t.get('source_fps')) or valid_fps(settings.get('fps') if isinstance(settings,dict) else None)


def log_rate(path):
    if not path:return None
    try:
        with open(path,'rb') as f:
            for line in f.read(2097152).splitlines():
                if b'BRQ_EVENT ' not in line or b'render_settings' not in line:continue
                try:data=json.loads(line.split(b'BRQ_EVENT ',1)[1])
                except (ValueError,UnicodeError):continue
                if isinstance(data,dict) and data.get('kind')=='render_settings':
                    return valid_fps(data.get('fps'))
    except (ValueError,OSError):pass
    return None


def rate_label(rate):
    return f'{rate:.3f}'.rstrip('0').rstrip('.')


@lru_cache(maxsize=3)
def pattern(size):
    bg=Image.new('RGB',size,'#dbe0e7')
    for y in range(0,size[1],14):
        for x in range(14*(y//14%2),size[0],28):
            bg.paste('#b4bdc9',(x,y,x+14,y+14))
    return bg


def native_worker():
    # Own Tk interpreter in a separate process. Only binary pixels cross the pipe.
    a=tk.Tk()
    a.withdraw()
    try:
        for line in sys.stdin.buffer:
            raw=b''
            try:
                path,w,h,view=json.loads(line)
                photo,iw,ih,kind=tk_preview(a,path,w,h,view)
                raw=photo.tk.call(str(photo),'data','-format','ppm')
                if isinstance(raw,str):raw=raw.encode('latin1')
                head=[len(raw),iw,ih,kind]
            except Exception:head=[0]
            sys.stdout.buffer.write(json.dumps(head).encode()+b'\n'+raw)
            sys.stdout.buffer.flush()
    finally:a.destroy()


def decoder(jobs,out,stop,pillow):
    child=None
    try:
        while not stop.is_set():
            job=jobs.get()
            if job is None:break
            key,paths=job
            _,w,h,view=key
            data=info=None
            for path,cache in paths:
                if callable(path):
                    try:path=path()
                    except Exception:continue
                if not path:continue
                try:
                    if pillow:
                        buf,iw,ih,kind=decode(path,w,h,view)
                    else:
                        if not child or child.poll() is not None:
                            child=subprocess.Popen([sys.executable,'-B',os.path.abspath(__file__),'--decode'],
                                stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                                creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
                        child.stdin.write(json.dumps([path,w,h,view]).encode()+b'\n')
                        child.stdin.flush()
                        header=json.loads(child.stdout.readline(512))
                        if not header[0]:continue
                        n,iw,ih,kind=header
                        if not 0<n<=3*w*h+256:raise ValueError('bad preview size')
                        buf=child.stdout.read(n)
                        if len(buf)!=n:raise EOFError()
                    info=metadata(path,iw,ih,kind,cache)
                    data=buf
                    info=(info,iw/ih)
                    break
                except Exception:continue
            if not stop.is_set():out.put((key,data,info))
    finally:
        if child:
            child.stdin.close()
            try:child.wait(timeout=1)
            except subprocess.TimeoutExpired:child.kill();child.wait()
            child.stdout.close()


def native_resize(a,src,width,height):
    # Separable copies in Tk avoid Python loops over individual pixels.
    w,h=src.width(),src.height()
    scale=min(width/w,height/h)
    tw,th=max(1,round(w*scale)),max(1,round(h*scale))
    if (tw,th)==(w,h):return src
    mid=tk.PhotoImage(master=a,width=tw,height=h)
    out=tk.PhotoImage(master=a,width=tw,height=th)
    call=a.tk.call
    for x in range(tw):
        p=(2*x+1)*w//(2*tw)
        call(str(mid),'copy',str(src),'-from',p,0,p+1,h,'-to',x,0)
    for y in range(th):
        p=(2*y+1)*h//(2*th)
        call(str(out),'copy',str(mid),'-from',0,p,tw,p+1,'-to',0,y)
    return out

class Viewer:
    def __init__(self,d,t,fallback,source=None):
        self.app=a=d.app
        self.d,self.t,self.fallback=d,t,fallback
        self.remote_source=source
        self.rows=sequence(t)
        self.generation=0
        self.index=0
        self.cache=OrderedDict()
        self.proxies=OrderedDict()
        self.limit=192*1024*1024
        self.ready=set()
        self.failed=set()
        self.signature=None
        self.proxy_bytes=0
        self.playing=self.busy=self.closed=False
        self.tick=self.resize=None
        self.out=Queue()
        self.request=None
        win=self.win=tk.Toplevel(a)
        win.player=self
        win.withdraw()
        win.transient(a)
        win.title(tr('遠端代理預覽' if source else '完整預覽')+' · '+t['name'])
        win.configure(bg=d.base)
        w=min(1100,int(a.winfo_screenwidth()*.86),max(560,a.winfo_width()-160))
        h=min(850,int(a.winfo_screenheight()*.84),max(400,a.winfo_height()-100))
        win.geometry(f'{w}x{h}+{max(0,a.winfo_rootx()+(a.winfo_width()-w)//2)}+{max(0,a.winfo_rooty()+(a.winfo_height()-h)//2)}')
        win.minsize(620,300)
        self.c=c=tk.Canvas(win,bg=d.panel,highlightthickness=0)
        detail=ttk.Frame(win)
        self.info=tk.Label(detail,text=tr('載入中'),bg=d.base,fg=d.muted,font=(a.faces[0],-12),anchor='w')
        self.source=source_rate(t)
        self.manual=False
        self.fps=tk.StringVar(win,rate_label(self.source or 24))
        self.stop=Event()
        self.inspect_stop=Event()
        self.jobs=Queue()
        self.pending=set()
        self.poll_id=None
        self.item=c.create_image(0,0)
        self.workers=min(2,len(self.rows))
        for _ in range(self.workers):
            Thread(target=decoder,args=(self.jobs,self.out,self.stop,Image is not None),daemon=True).start()
        self.setup_zoom()
        self.pos=tk.IntVar(win,0)
        if self.rows:
            bar=ttk.Frame(win)
            bar.pack(side='bottom',fill='x',padx=14,pady=(0,12))
            self.button=ttk.Button(bar,text='播放',width=6,style='Primary.TButton',command=self.toggle)
            self.button.pack(side='left')
            self.counter=ttk.Label(bar,width=17,anchor='center')
            self.counter.pack(side='left')
            ttk.Label(bar,text='FPS').pack(side='right')
            self.rates=ttk.Combobox(bar,values=self.choices(),textvariable=self.fps,width=7,state='readonly')
            self.rates.pack(side='right',padx=6)
            self.rates.bind('<<ComboboxSelected>>',self.resync)
            if not self.source and (t.get('log') or t.get('blend')):self.lookup_rate()
            quality=ttk.Combobox(bar,values=(tr('完整'),'1/2','1/4'),textvariable=self.quality,width=6,state='readonly')
            quality.pack(side='right',padx=5)
            quality.bind('<<ComboboxSelected>>',lambda e:self.show())
            ttk.Label(bar,text='播放畫質').pack(side='right')
            self.buffer_label=tk.Label(detail,bg=d.base,fg=d.colors[3],font=(a.faces[0],-12))
            self.buffer_label.pack(side='right',padx=(10,0))
            self.slider=tk.Canvas(bar,bg=d.base,highlightthickness=0,width=80,height=34,cursor='hand2')
            self.slider.bind('<Configure>',self.timeline)
            self.slider.pack(fill='x',side='left',expand=True,padx=8)
            self.slider.bind('<Button-1>',self.seek_click)
            self.slider.bind('<B1-Motion>',self.seek_click)
            win.bind('<space>',lambda e:self.toggle() if e.widget==win else None)
            for key,delta in [('Left',-1),('Right',1)]:
                win.bind('<'+key+'>',lambda e,k=delta:self.scrub(self.index+k) if e.widget==win else None)
        detail.pack(side='bottom',fill='x',padx=16,pady=9)
        self.info.pack(side='left',fill='x',expand=True)
        self.side.pack(side='right',fill='y',padx=(0,10),pady=(12,0))
        c.pack(fill='both',expand=True,padx=14,pady=(12,0))
        win.bind('<Escape>',lambda e:win.destroy())
        win.bind('<Destroy>',self.dispose)
        c.bind('<Configure>',self.reflow)
        win.deiconify()
        win.update_idletasks()
        win.grab_set()
        win.focus_set()
        self.live_id=win.after(1000,self.follow_frames)

    def follow_frames(self):
        if self.closed:return
        if self.remote_source:self.remote_source.sync()
        rows=sequence(self.t)
        if rows!=self.rows:
            frame=self.rows[self.index][0]
            self.rows=rows
            self.index=next((i for i,(f,_) in enumerate(rows) if f==frame),0)
            self.generation+=1
            self.cache.clear();self.proxies.clear();self.failed.clear();self.ready.clear()
            self.proxy_bytes=0;self.signature=None
            self.show()
        self.live_id=self.win.after(1000,self.follow_frames)

    def setup_zoom(self):
        self.zoom=1.
        self.center=(.5,.5)
        self.aspect=1.
        self.drag=None
        self.zoom_timer=None
        self.quality=tk.StringVar(self.win,tr('完整'))
        self.zoom_label=tk.StringVar(self.win,'100%')
        side=ttk.Frame(self.win)
        self.side=side
        for text,cmd in [('+',lambda:self.magnify(1.25)),('−',lambda:self.magnify(.8))]:
            ttk.Button(side,text=text,width=4,command=cmd).pack(pady=2)
        ttk.Label(side,textvariable=self.zoom_label,anchor='center',width=6).pack(pady=4)
        ttk.Button(side,text='符合',width=5,command=self.reset_view).pack()
        c=self.c
        c.bind('<MouseWheel>',self.wheel)
        for num in (4,5):c.bind(f'<Button-{num}>',self.wheel)
        c.bind('<ButtonPress-1>',lambda e:setattr(self,'drag',(e.x,e.y,self.center)))
        c.bind('<B1-Motion>',self.pan)
        c.bind('<ButtonRelease-1>',lambda e:setattr(self,'drag',None))
        c.bind('<Double-1>',lambda e:self.reset_view())
        self.win.bind('<Control-0>',lambda e:self.reset_view())

    def wheel(self,e):
        up=e.num==4 or (e.num!=5 and e.delta>0)
        self.magnify(1.25 if up else .8,e.x,e.y)
        return 'break'

    def extents(self,zoom):
        w,h=max(self.c.winfo_width(),1),max(self.c.winfo_height(),1)
        fw=min(w,h*self.aspect)
        return max(1,fw*zoom),max(1,fw*zoom/self.aspect)

    def magnify(self,mult,x=None,y=None):
        old=self.zoom
        self.zoom=round(min(8,max(.25,old*mult)),5)
        if x is not None:
            w,h=self.extents(old)
            k=1-old/self.zoom
            self.center=(self.center[0]+(x-self.c.winfo_width()/2)/w*k,
                         self.center[1]+(y-self.c.winfo_height()/2)/h*k)
        self.sync_zoom()

    def pan(self,e):
        if not self.drag or self.zoom<=1:return
        x,y,center=self.drag
        w,h=self.extents(self.zoom)
        self.center=(center[0]+(x-e.x)/w,center[1]+(y-e.y)/h)
        self.sync_zoom()

    def reset_view(self):
        self.zoom=1.
        self.center=(.5,.5)
        self.sync_zoom()

    def sync_zoom(self):
        w,h=self.extents(self.zoom)
        limits=(min(.5,self.c.winfo_width()/(2*w)),min(.5,self.c.winfo_height()/(2*h)))
        self.center=tuple(max(low,min(1-low,p)) for low,p in zip(limits,self.center))
        self.zoom_label.set(f'{self.zoom:.0%}')
        self.c.configure(cursor='fleur' if self.zoom>1 else '')
        if not self.zoom_timer:self.zoom_timer=self.win.after(22,self.apply_zoom)

    def apply_zoom(self):
        self.zoom_timer=None
        self.show()

    def level(self):
        return {'1/2':2,'1/4':4}.get(self.quality.get(),1) if self.playing else 1

    def lookup_rate(self):
        a=self.app
        log,blend,exe=self.t.get('log'),self.t.get('blend'),a.blender.get()
        local=not self.t.get('peer_job') and not self.t.get('remote_dispatch_id')
        result=Queue()
        stop=self.inspect_stop
        def find():
            rate=log_rate(log)
            if not rate and local and blend and exe and not stop.is_set():
                try:
                    if Path(blend).suffix.lower()=='.blend' and Path(blend).is_file() and Path(exe).is_file():
                        import render_queue as rq
                        if not (a.current or a.armed or a.range_inspecting or a.preview_active):
                            with a.process_gate:
                                if stop.is_set() or a.current or a.range_inspecting:raise RuntimeError()
                                a.range_cancel=stop
                                a.range_inspecting=True
                            try:
                                data=rq.read_blend_data(exe,blend,{'mode':'inspect'},'range',stop,a.process_gate,lambda p:setattr(a,'range_proc',p))
                                rate=valid_fps(data.get('fps'))
                            finally:
                                with a.process_gate:
                                    a.range_proc=None
                                    a.range_inspecting=False
                except Exception:pass
            result.put(rate)
        def poll():
            try:rate=result.get_nowait()
            except Empty:
                self.win.after(75,poll)
                return
            if rate:
                self.source=rate
                self.t['source_fps']=rate
                self.rates.configure(values=self.choices())
                if not self.manual:
                    self.fps.set(rate_label(rate))
                    self.resync()
        Thread(target=find,daemon=True).start()
        self.win.after(65,poll)

    def choices(self):
        return [rate_label(x) for x in sorted(set([1,6,12,15,23.976,24,25,29.97,30,48,50,59.94,60,round(self.source or 24,3)]))]

    def rate(self):
        if self.source and self.fps.get()==rate_label(self.source):return self.source
        return valid_fps(self.fps.get()) or 24

    def resync(self,e=None):
        if e:self.manual=True
        self.deadline=time.monotonic()+1/self.rate()
        if self.playing and self.tick:
            self.win.after_cancel(self.tick)
            self.schedule()

    def dispose(self,e):
        if e.widget!=self.win:return
        self.closed=True
        for name in ('live_id','poll_id','tick','resize','zoom_timer'):
            timer=getattr(self,name,None)
            if timer:
                try:self.win.after_cancel(timer)
                except tk.TclError:pass
        if self.remote_source:self.remote_source.close()
        self.stop.set()
        self.inspect_stop.set()
        for _ in range(self.workers):self.jobs.put(None)
        a=self.app
        if getattr(a,'range_cancel',None) is self.inspect_stop:
            with a.process_gate:
                proc=a.range_proc
                if proc and proc.poll() is None:
                    try:proc.kill()
                    except OSError:pass
        self.cache.clear()
        self.proxies.clear()
        self.ready.clear()
        self.failed.clear()
        self.proxy_bytes=0
        self.c.photo=None
        self.win.player=None
        self.fallback=self.pos=self.fps=None

    def reflow(self,e):
        if self.resize:self.win.after_cancel(self.resize)
        self.resize=self.win.after(75 if self.request else 1,self.show)

    def seek_click(self,e):
        self.scrub(int((e.x-8)*len(self.rows)/max(1,self.slider.winfo_width()-16)))
        return 'break'

    def scrub(self,value):
        self.pause()
        self.index=max(0,min(len(self.rows)-1,round(float(value))))
        self.show()

    def pause(self):
        if self.tick:self.win.after_cancel(self.tick)
        self.tick=None
        self.playing=False
        self.button.configure(text='播放')

    def toggle(self):
        if self.playing:
            self.pause()
            if self.request:self.show()
        else:
            self.playing=True
            self.button.configure(text='暫停')
            self.deadline=time.monotonic()
            self.advance()

    def advance(self):
        self.tick=None
        self.index=(self.index+1)%len(self.rows)
        self.show()

    def schedule(self):
        delay=max(1,round(1000*(self.deadline-time.monotonic())))
        self.tick=self.win.after(delay,self.advance)

    def show(self):
        if self.closed:return
        if self.resize:self.win.after_cancel(self.resize)
        self.resize=None
        if self.tick:self.win.after_cancel(self.tick)
        self.tick=None
        w,h=max(1,self.c.winfo_width()),max(1,self.c.winfo_height())
        self.request=(self.index,w,h,(self.zoom,*self.center,self.level(),self.generation))
        if self.rows:
            self.pos.set(self.index)
            self.counter.configure(text=f"{tr('幀')} {self.rows[self.index][0]}  /  {self.rows[-1][0]}",localize=False)
        self.plan()
        if self.request in self.cache:
            self.cache.move_to_end(self.request)
            self.display(*self.cache[self.request])
        self.fill()

    def playback_level(self):
        return {'1/2':2,'1/4':4}.get(self.quality.get(),1)

    def timeline(self,*args):
        if self.closed or len(self.rows)<2:return
        c=self.slider
        c.delete('all')
        width=max(1,c.winfo_width()-16)
        n=len(self.rows)
        c.create_line(8,17,8+width,17,width=5,capstyle='round',fill=self.d.line)
        # Coalesce adjacent frame positions. Unreadable frames remain gaps.
        ready=sorted(self.ready)
        start=last=None
        for i in ready+[None]:
            if last is not None and i!=last+1:
                x=8+width*start/n
                right=8+width*(last+1)/n
                c.create_rectangle(x,14,max(x+1,right),20,fill=self.d.colors[3],outline='',tags='cached')
                start=None
            if start is None:start=i
            last=i
        x=8+width*(self.index+.5)/n
        c.create_line(x,6,x,28,fill=self.d.colors[1],width=2,tags='head')
        c.create_oval(x-5,3,x+5,13,fill=self.d.colors[1],outline=self.d.base,tags='head')
        self.buffer_label.configure(text=tr('已快取')+f'  {len(ready):,} / {n:,}  '+tr('幀'))

    def plan(self):
        idx,w,h,view=self.request
        level=self.playback_level()
        playback=(*view[:3],level,self.generation)
        sig=(w,h,playback)
        if self.signature!=sig:
            self.signature=sig
            self.proxies.clear()
            self.failed.clear()
            self.proxy_bytes=0
            self.ready.clear()
        # Upper bound per frame before decoding, including a PPM header.
        per=3*math.ceil(w/level)*math.ceil(h/level)+256
        n=len(self.rows)
        count=min(n,4096,max(1,self.limit//per))
        # One high quality still while paused. All lookahead uses playback quality.
        self.ahead=[((idx+i)%n,w,h,playback) for i in range(count)]
        self.window=set(self.ahead)
        warm=min(count,max(1,min(8,48000000//max(1,4*w*h))))
        self.wanted=list(dict.fromkeys([self.request]+self.ahead[:warm]))
        self.cursor=0
        self.timeline()

    def enqueue(self,key):
        frame,path=self.rows[key[0]]
        paths=[(lambda f=frame:self.remote_source.fetch(f),True)] if self.remote_source else ([(path,False)] if path else [])
        if frame==self.t['start'] or not path:paths.append((self.t.get('thumbnail'),True))
        self.pending.add(key)
        self.jobs.put((key,paths))

    def fill(self):
        # Warm the nearest screen images first. Decoded frames farther ahead
        # stay as compact buffers and never allocate Tk objects until needed.
        for key in self.wanted:
            if key in self.cache or key in self.pending:continue
            if key in self.proxies or key in self.failed:
                data,info=self.proxies.get(key,(None,None))
                self.present(key,data,info)
            elif len(self.pending)<self.workers:self.enqueue(key)
        while len(self.pending)<self.workers and self.cursor<len(self.ahead):
            key=self.ahead[self.cursor]
            self.cursor+=1
            if key in self.pending or key in self.proxies or key in self.failed:continue
            self.enqueue(key)
        if self.pending and not self.poll_id:self.poll_id=self.win.after(4,self.poll)

    def poll(self):
        self.poll_id=None
        changed=False
        for _ in range(self.workers):
            try:key,data,info=self.out.get_nowait()
            except Empty:break
            self.pending.discard(key)
            if key in self.window and key not in self.proxies:
                if data and len(data)<=self.limit:
                    # Evict outside the current forward range first.
                    while self.proxies and (self.proxy_bytes+len(data)>self.limit or len(self.proxies)>=4096):
                        victim=next((k for k in self.proxies if k not in self.window),next(iter(self.proxies)))
                        old,_=self.proxies.pop(victim)
                        self.ready.discard(victim[0])
                        self.proxy_bytes-=len(old)
                    self.proxies[key]=(data,info)
                    self.proxy_bytes+=len(data)
                    self.ready.add(key[0])
                    changed=True
                elif data is None:self.failed.add(key)
            if key in self.wanted and key not in self.cache:self.present(key,data,info)
        if changed:self.timeline()
        if self.pending or self.cursor<len(self.ahead) or any(k not in self.cache for k in self.wanted):
            self.fill()

    def present(self,key,data,info):
        idx,w,h,view=key
        photo=None
        if data:
            try:
                photo=tk.PhotoImage(master=self.win,data=data,format='ppm')
                if view[3]>1:photo=photo.zoom(view[3],view[3])
            except tk.TclError:pass
        if photo is None and self.rows[idx][0]==self.t['start'] and self.fallback:
            photo=self.app.fit_thumbnail(self.fallback,w,h)
            info=tr('預覽快取')+f'  ·  {self.fallback.width()} × {self.fallback.height()} px'
        self.cache[key]=photo,info
        while len(self.cache)>len(self.wanted)+4 or (len(self.cache)>len(self.wanted) and sum(pic.width()*pic.height()*4 for pic,_ in self.cache.values() if pic)>80000000):
            victim=next(k for k in self.cache if k not in self.wanted)
            del self.cache[victim]
        if key==self.request:self.display(photo,info)

    def display(self,photo,info):
        c=self.c
        if isinstance(info,tuple):info,self.aspect=info
        c.photo=photo
        x,y=c.winfo_width()/2,c.winfo_height()/2
        c.delete('error')
        c.coords(self.item,x,y)
        c.itemconfigure(self.item,image=photo or '')
        if not photo:
            info=Path(self.rows[self.index][1] or '').name
            c.create_text(x,y,text=tr('無法讀取此幀'),fill=self.d.muted,tags='error')
        self.info.configure(text=info,wraplength=max(240,c.winfo_width()-155))
        if self.playing:
            period=1/self.rate()
            now=time.monotonic()
            self.deadline=max(now,self.deadline)+period if now-self.deadline>period else self.deadline+period
            self.schedule()


if __name__=='__main__' and '--decode' in sys.argv:
    native_worker()
