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
            self.d.cancel_drag()
            return 0
        def enter(this,obj,keys,pt,effect):
            self.copy=bool(effect[0]&1)
            try:self.paths=self.files(obj)
            except Exception:self.paths=[]
            if self.paths:
                from ui_text import tr
                path=Path(self.paths[0])
                self.d.drop_name=(path.name or str(path)) if len(self.paths)==1 else str(len(self.paths))+' '+tr('個項目')
            return over(this,keys,pt,effect)
        def target(pt):
            C.windll.user32.ScreenToClient(self.hwnd,C.byref(pt))
            return self.d.column_at(pt.x) if 0<=pt.y<self.d.board.winfo_height() else None
        def over(this,keys,pt,effect):
            effect[0]=0
            if self.paths and self.copy:
                k=target(pt)
                self.d.paint_guide(pt.x,pt.y,(0,2))
                self.d.board.update_idletasks()
                if k in (0,2):effect[0]=1
            return 0
        def drop(this,obj,keys,pt,effect):
            effect[0]=0
            k=target(pt)
            if k in (0,2) and self.paths and self.copy:
                self.d.board.after(1,self.d.import_files,self.paths,k)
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
        try:self.ole.RevokeDragDrop(self.hwnd)
        finally:C.windll.ole32.OleUninitialize()
