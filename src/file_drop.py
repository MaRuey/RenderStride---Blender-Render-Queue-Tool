"""Windows OLE file target for the board. Only reads Explorer's CF_HDROP list."""
import ctypes as C
from pathlib import Path

P=C.c_void_p
U=C.c_uint32
L=C.c_int32
class Format(C.Structure):
    _fields_=[('fmt',C.c_ushort),('target',P),('aspect',U),('index',L),('medium',U)]
class Storage(C.Structure):
    _fields_=[('medium',U),('handle',P),('release',P)]
class Point(C.Structure):
    _fields_=[('x',L),('y',L)]

class DropTarget:
    def __init__(self,dashboard):
        import uuid
        self.d=dashboard
        self.hwnd=P(dashboard.board.winfo_id())
        self.ole=C.OleDLL('ole32')
        self.ole.OleInitialize(None)
        self.refs=1
        self.paths=[]
        self.copy=False
        self.closed=False
        self.hover=None
        self.drawn=None
        self.pending=None
        self.timer=None
        ids=[uuid.UUID('00000'+n+'-0000-0000-c000-000000000046').bytes_le for n in ('000','122')]
        def query(this,iid,out):
            if C.string_at(iid,16) in ids:
                out[0]=this
                add(this)
                return 0
            out[0]=None
            return -2147467262
        def add(this):
            self.refs+=1
            return self.refs
        def release(this):
            self.refs-=1
            return self.refs
        def leave(this):
            self.paths=[]
            self.hover=None
            return 0
        def enter(this,obj,keys,pt,effect):
            self.copy=bool(effect[0]&1)
            try:self.paths=self.files(obj)
            except Exception:self.paths=[]
            return over(this,keys,pt,effect)

        # Windows can call IDropTarget while Tcl is dispatching a native message.
        # Never enter Tk here, even for winfo_* or after(). The timer below
        # is registered by Tk before any drag starts.
        user=C.WinDLL('user32')
        def target(pt):
            rect=(L*4)()
            if not user.ScreenToClient(self.hwnd,C.byref(pt)):return None
            if not user.GetClientRect(self.hwnd,C.byref(rect)):return None
            if not (0<=pt.x<rect[2] and 0<=pt.y<rect[3]):return None
            return next((k for k,(left,right) in getattr(self.d,'columns',{}).items()
                         if left<=pt.x<right),None)
        def over(this,keys,pt,effect):
            effect[0]=0
            if self.paths and self.copy and not self.closed and self.pending is None:
                k=target(pt)
                self.hover=(pt.x,pt.y,self.paths)
                if k in (0,2):effect[0]=1
            return 0
        def drop(this,obj,keys,pt,effect):
            effect[0]=0
            k=target(pt)
            if (not self.closed and self.pending is None and k in (0,2)
                    and self.paths and self.copy):
                self.pending=(self.paths,k)
                effect[0]=1
            return leave(this)
        E=C.POINTER(U)
        F=C.WINFUNCTYPE
        self.callbacks=[F(L,P,P,C.POINTER(P))(query),F(U,P)(add),F(U,P)(release),
                        F(L,P,P,U,Point,E)(enter),F(L,P,U,Point,E)(over),F(L,P)(leave),F(L,P,P,U,Point,E)(drop)]
        self.vtable=(P*7)(*(C.cast(fn,P) for fn in self.callbacks))
        self.obj=C.cast(self.vtable,P)
        try:self.ole.RegisterDragDrop(self.hwnd,C.byref(self.obj))
        except OSError:
            C.windll.ole32.OleUninitialize()
            raise

        self.timer=self.d.board.after(30,self.flush)

    def flush(self):
        self.timer=None
        if self.closed:return
        try:
            hover=self.hover
            if hover!=self.drawn:
                self.drawn=hover
                if hover is None:
                    self.d.cancel_drag()
                else:
                    from ui_text import tr
                    x,y,paths=hover
                    self.d.drop_name=(Path(paths[0]).name or paths[0]) if len(paths)==1 else str(len(paths))+' '+tr('個項目')
                    self.d.paint_guide(x,y,(0,2))
            if self.pending is not None:
                paths,k=self.pending
                self.pending=None
                self.d.import_files(paths,k)
        finally:
            if not self.closed:self.timer=self.d.board.after(30,self.flush)

    def files(self,obj):
        fmt=Format(15,None,1,-1,1)
        medium=Storage()
        methods=C.cast(obj,C.POINTER(C.POINTER(P)))[0]
        get=C.WINFUNCTYPE(L,P,P,P)(methods[3])
        if get(obj,C.byref(fmt),C.byref(medium))!=0:return []
        try:
            if medium.medium!=1:return []
            query=C.windll.shell32.DragQueryFileW
            query.argtypes=[P,U,C.c_wchar_p,U]
            query.restype=U
            handle=medium.handle
            result=[]
            for index in range(query(handle,0xffffffff,None,0)):
                buf=C.create_unicode_buffer(query(handle,index,None,0)+1)
                query(handle,index,buf,len(buf))
                if Path(buf.value).suffix.lower()=='.blend' or Path(buf.value).is_dir():result.append(buf.value)
            return result
        finally:C.windll.ole32.ReleaseStgMedium(C.byref(medium))

    def close(self):
        if self.closed:return
        self.closed=True
        if self.timer is not None:self.d.board.after_cancel(self.timer)
        self.pending=self.hover=self.drawn=None
        self.paths=[]
        try:self.ole.RevokeDragDrop(self.hwnd)
        finally:C.windll.ole32.OleUninitialize()
