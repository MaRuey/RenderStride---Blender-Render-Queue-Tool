"""Context menus use the clicked monitor's work area, including negative origins."""
import os


def clamp(x, y, width, height, area):
    left, top, right, bottom = area
    return max(left, min(x, right-width)), max(top, min(y, bottom-height))


def work_area(x, y, widget):
    if os.name == 'nt':
        import ctypes as c
        from ctypes import wintypes as w
        class Info(c.Structure):
            _fields_ = [('size', w.DWORD), ('monitor', w.RECT), ('work', w.RECT), ('flags', w.DWORD)]
        api = c.WinDLL('user32', use_last_error=True)
        api.MonitorFromPoint.argtypes = [w.POINT, w.DWORD]
        api.MonitorFromPoint.restype = w.HANDLE
        api.GetMonitorInfoW.argtypes = [w.HANDLE, c.POINTER(Info)]
        info = Info(size=c.sizeof(Info))
        if api.GetMonitorInfoW(api.MonitorFromPoint(w.POINT(x, y), 2), c.byref(info)):
            r = info.work
            return r.left, r.top, r.right, r.bottom
    return (widget.winfo_vrootx(), widget.winfo_vrooty(),
            widget.winfo_vrootx()+widget.winfo_vrootwidth(), widget.winfo_vrooty()+widget.winfo_vrootheight())


def place(window, x, y):
    if os.name != 'nt':
        return
    import ctypes as c
    from ctypes import wintypes as w
    api = c.WinDLL('user32')
    api.GetParent.argtypes = [w.HWND]
    api.GetParent.restype = w.HWND
    api.SetWindowPos.argtypes = [w.HWND, w.HWND, c.c_int, c.c_int, c.c_int, c.c_int, w.UINT]
    handle = api.GetParent(window.winfo_id()) or window.winfo_id()
    api.SetWindowPos(handle, None, x, y, 0, 0, 0x0015)  # no size, z-order or activation
