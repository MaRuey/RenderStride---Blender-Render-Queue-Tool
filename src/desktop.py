"""Desktop-only actions. No network dispatcher or queue hooks for commands."""
from pathlib import Path
import os, queue, subprocess, sys, threading, webbrowser
import tkinter as tk
from ui_text import ttk, tr, language

def about(app):
    w=app.themed_dialog()
    w.title(tr('關於 RenderStride'))
    f=ttk.Frame(w,padding=22)
    f.pack(fill='both',expand=True)
    from queue_utils import APP_VERSION
    ttk.Label(f,image=app.dashboard.brand_icons[app.ui_theme]).pack(anchor='w')
    ttk.Label(f,text='RenderStride  '+APP_VERSION,font=(app.faces[1],-21)).pack(anchor='w',pady=8)
    zh=('AI 協作開發   ·   © 2026 zmars / MaRuey\n\n主程式採 RenderStride Community License 1.0（詳見 LICENSE）。Blender Worker 採 GPL-3.0-or-later。品牌、標誌與圖示保留權利。\n\n軟體按現狀提供，在法律允許範圍內不提供任何明示或默示擔保，亦不對因使用本軟體造成的損失負責。請先備份專案並自行評估使用風險。\n\nOctane 由使用者自行安裝及取得適用授權，本工具僅協助排程。')
    en=('Developed with AI assistance   ·   © 2026 zmars / MaRuey\n\nDesktop application under RenderStride Community License 1.0 (see LICENSE). Blender Worker under GPL-3.0-or-later. Brand and icon rights reserved.\n\nProvided as is, without warranty or liability for loss to the extent permitted by law. Back up projects and assess risks before use.\n\nOctane requires your own installation and appropriate license. RenderStride only schedules jobs.')
    ttk.Label(f,text=en if language()=='en' else zh,wraplength=450,justify='left',localize=False).pack(anchor='w')
    ttk.Button(f,text='github.com/MaRuey  ↗',command=lambda:webbrowser.open('https://github.com/MaRuey'),style='Tool.TButton').pack(anchor='w',pady=10)
    w.bind('<Escape>',lambda e:w.destroy())
    app.show_centered(w)

def terminal(app):
    bar=ttk.Frame(app.log_window,padding=8)
    bar.pack(side='bottom',fill='x')
    ttk.Label(bar,text='CMD  ·  本機').pack(side='left')
    entry=ttk.Entry(bar)
    entry.pack(side='left',fill='x',expand=True,padx=8)
    result=queue.Queue()
    def run(text):
        try:
            exe=Path(os.environ['SystemRoot'])/'System32'/'cmd.exe'
            import ctypes
            proc=subprocess.run([str(exe),'/d','/c',text],cwd=Path.home(),stdin=subprocess.DEVNULL,
                                stderr=subprocess.STDOUT,stdout=subprocess.PIPE,timeout=30,creationflags=subprocess.CREATE_NO_WINDOW)
            value=proc.stdout[-32000:].decode('cp'+str(ctypes.windll.kernel32.GetOEMCP()),'replace')
            result.put(value+'\n[exit '+str(proc.returncode)+']')
        except Exception as exc:result.put(str(exc))
    def poll():
        try:value=result.get_nowait()
        except queue.Empty:
            app.after(120,poll)
            return
        app.append_log('\nCMD  ›  '+value+'\n')
        button.configure(state='normal')
    def execute(event=None):
        text=entry.get().strip()
        if not text or button.instate(['disabled']):return
        if sys.platform!='win32':
            app.append_log('CMD requires Windows.\n')
            return
        entry.delete(0,'end')
        button.configure(state='disabled')
        threading.Thread(target=run,args=(text,),daemon=True).start()
        poll()
    button=ttk.Button(bar,text='執行',command=execute)
    button.pack(side='right')
    entry.bind('<Return>',execute)

def repair(app):
    """Retry one missing preview per idle cycle without starting concurrent Blender jobs."""
    if app.__dict__.get('_closing'):return
    app.after(3000,lambda:repair(app))
    if app.current or app.armed or app.range_inspecting or app.__dict__.get('preview_active'):return
    from render_queue import DATA
    from hashlib import sha256
    tried=app.__dict__.setdefault('_repair_attempts',{})
    for t in app.tasks:
        key=t['id']
        if t.get('status')!='完成' or key in app.preview_pending or tried.get(key,0)>=3:continue
        old=t.get('thumbnail')
        if old in app.thumbnails:continue
        if old and Path(old).is_file() and app.thumbnail(t):continue
        tried[key]=tried.get(key,0)+1
        files=list((t.get('completed') or {}).values())
        if t.get('output') and not files:
            files=sorted(str(p) for p in Path(t['output']).glob('frame_*') if p.suffix.lower() in {'.png','.jpg','.jpeg','.exr','.tif','.tiff','.webp'})
        source=next((f for f in files if isinstance(f,str) and Path(f).is_file()),None)
        if source:
            name=sha256(str(key).encode()).hexdigest()[:32]
            t['thumbnail']=str(DATA/'logs'/f'{name}-{tried[key]}.png')
            app.preview_finished.discard(t['thumbnail'])
            app.capture_thumbnail(t,source)
            return
