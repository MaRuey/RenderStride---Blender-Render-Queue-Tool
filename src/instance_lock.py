"""One instance per local account/data directory; no shared-drive locking."""
import os
from pathlib import Path

class InstanceLock:
    def __init__(self, path):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.stream = path.open('a+b')
        if path.stat().st_size==0:
            self.stream.write(b'0')
            self.stream.flush()
        self.stream.seek(0)
        self.mutex = None
        try:
            if os.name=='nt':
                import msvcrt
                msvcrt.locking(self.stream.fileno(), msvcrt.LK_NBLCK, 1)
                import ctypes
                from ctypes import wintypes
                self.kernel = ctypes.WinDLL('kernel32', use_last_error=True)
                create = self.kernel.CreateMutexW
                create.argtypes = (ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR)
                create.restype = wintypes.HANDLE
                self.mutex = create(None, False, r'Local\zmars.BlenderRenderQueue.Personal')
                if not self.mutex: raise ctypes.WinError(ctypes.get_last_error())
            else:
                import fcntl
                fcntl.flock(self.stream.fileno(), fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError:
            self.stream.close()
            raise RuntimeError('本機已開啟另一個個人版視窗，請先使用原本的視窗。')
    def close(self):
        if self.mutex:
            import ctypes
            from ctypes import wintypes
            close = self.kernel.CloseHandle
            close.argtypes = (wintypes.HANDLE,)
            close.restype = wintypes.BOOL
            close(self.mutex)
            self.mutex = None
        self.stream.close()
