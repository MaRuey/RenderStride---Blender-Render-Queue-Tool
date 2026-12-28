from ui_text import tr
"""Windows notification-area icon driven by Tk's existing message loop."""
from collections import deque
import ctypes as c
from ctypes import wintypes as w

LRESULT = c.c_ssize_t
WNDPROC = c.WINFUNCTYPE(LRESULT, w.HWND, w.UINT, w.WPARAM, w.LPARAM)


class WindowClass(c.Structure):
    _fields_ = [('style', w.UINT), ('proc', WNDPROC), ('class_extra', c.c_int),
                ('window_extra', c.c_int), ('instance', w.HINSTANCE), ('icon', w.HICON),
                ('cursor', w.HANDLE), ('background', w.HBRUSH),
                ('menu', w.LPCWSTR), ('name', w.LPCWSTR)]


class NotifyIcon(c.Structure):
    _fields_ = [('size', w.DWORD), ('window', w.HWND), ('id', w.UINT),
                ('flags', w.UINT), ('message', w.UINT), ('icon', w.HICON),
                ('tip', w.WCHAR * 128), ('state', w.DWORD), ('state_mask', w.DWORD),
                ('info', w.WCHAR * 256), ('version', w.UINT), ('info_title', w.WCHAR * 64),
                ('info_flags', w.DWORD), ('guid', w.BYTE * 16), ('balloon_icon', w.HICON)]


def api(dll, name, result, *arguments):
    function = getattr(dll, name)
    function.restype = result
    function.argtypes = arguments
    return function


TRAY_CLASS = 'BlenderRenderQueuePersonalTray'
SHOW_MESSAGE = 0x8002


def show_running_window():
    user = c.WinDLL('user32', use_last_error=True)
    find = api(user, 'FindWindowW', w.HWND, w.LPCWSTR, w.LPCWSTR)
    post = api(user, 'PostMessageW', w.BOOL, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
    window = find(TRAY_CLASS, None)
    return bool(window and post(window, SHOW_MESSAGE, 0, 0))


def set_taskbar_identity():
    try:
        shell = c.WinDLL('shell32', use_last_error=True)
        setter = api(shell, 'SetCurrentProcessExplicitAppUserModelID', c.c_long, w.LPCWSTR)
        setter('zmars.BlenderRenderQueue.Personal')
    except OSError:
        pass


def center_window(widget_id, parent_id):
    user = c.WinDLL('user32', use_last_error=True)
    ancestor = api(user, 'GetAncestor', w.HWND, w.HWND, w.UINT)
    get_rect = api(user, 'GetWindowRect', w.BOOL, w.HWND, c.POINTER(w.RECT))
    move = api(user, 'SetWindowPos', w.BOOL, w.HWND, w.HWND,
               c.c_int, c.c_int, c.c_int, c.c_int, w.UINT)
    window = ancestor(widget_id, 2) or widget_id
    parent = ancestor(parent_id, 2) or parent_id
    outer, owner = w.RECT(), w.RECT()
    if get_rect(window, c.byref(outer)) and get_rect(parent, c.byref(owner)):
        x = (owner.left + owner.right - (outer.right - outer.left)) // 2
        y = (owner.top + owner.bottom - (outer.bottom - outer.top)) // 2
        move(window, None, x, y, 0, 0, 0x0015)  # Keep size, Z order and activation.


def set_window_frame(widget_id, dark):
    user = c.WinDLL('user32', use_last_error=True)
    dwm = c.WinDLL('dwmapi', use_last_error=True)
    ancestor = api(user, 'GetAncestor', w.HWND, w.HWND, w.UINT)
    window = ancestor(widget_id, 2) or widget_id
    set_attribute = api(dwm, 'DwmSetWindowAttribute', c.c_long,
                        w.HWND, w.DWORD, c.c_void_p, w.DWORD)

    def apply(attribute, value):
        data = w.DWORD(value)
        return set_attribute(window, attribute, c.byref(data), c.sizeof(data))

    if apply(20, int(dark)) != 0:
        apply(19, int(dark))
    default = 0xffffffff
    apply(34, 0x181818 if dark else default)
    apply(35, 0x000000 if dark else default)
    apply(36, 0xffffff if dark else default)


class WindowsTray:
    ICON_EVENT = 0x8001

    def __init__(self, root, show, quit_app, icon_path):
        self.root = root
        self.show = show
        self.quit_app = quit_app
        self.window = None
        self.icon_data = None
        self.available = False
        self.actions = deque()
        self.icon = None
        self.owns_icon = False
        user = c.WinDLL('user32', use_last_error=True)
        shell = c.WinDLL('shell32', use_last_error=True)
        kernel = c.WinDLL('kernel32', use_last_error=True)
        self.notify = api(shell, 'Shell_NotifyIconW', w.BOOL, w.DWORD, c.POINTER(NotifyIcon))
        self.def_proc = api(user, 'DefWindowProcW', LRESULT, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
        self.destroy_window = api(user, 'DestroyWindow', w.BOOL, w.HWND)
        self.unregister_class = api(user, 'UnregisterClassW', w.BOOL, w.LPCWSTR, w.HINSTANCE)
        self.create_menu = api(user, 'CreatePopupMenu', w.HMENU)
        self.append_menu = api(user, 'AppendMenuW', w.BOOL, w.HMENU, w.UINT, c.c_size_t, w.LPCWSTR)
        self.destroy_menu = api(user, 'DestroyMenu', w.BOOL, w.HMENU)
        self.cursor_pos = api(user, 'GetCursorPos', w.BOOL, c.POINTER(w.POINT))
        self.foreground = api(user, 'SetForegroundWindow', w.BOOL, w.HWND)
        self.ancestor = api(user, 'GetAncestor', w.HWND, w.HWND, w.UINT)
        self.destroy_icon = api(user, 'DestroyIcon', w.BOOL, w.HICON)
        self.track_menu = api(user, 'TrackPopupMenu', w.UINT, w.HMENU, w.UINT,
                              c.c_int, c.c_int, c.c_int, w.HWND, c.c_void_p)
        self.post_message = api(user, 'PostMessageW', w.BOOL, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
        register_message = api(user, 'RegisterWindowMessageW', w.UINT, w.LPCWSTR)
        self.taskbar_created = register_message('TaskbarCreated')
        self.instance = api(kernel, 'GetModuleHandleW', w.HMODULE, w.LPCWSTR)(None)
        self.class_name = TRAY_CLASS
        self.callback = WNDPROC(self.window_proc)
        window_class = WindowClass(proc=self.callback, instance=self.instance, name=self.class_name)
        register = api(user, 'RegisterClassW', w.ATOM, c.POINTER(WindowClass))
        if not register(c.byref(window_class)):
            raise c.WinError(c.get_last_error())
        try:
            create = api(user, 'CreateWindowExW', w.HWND, w.DWORD, w.LPCWSTR, w.LPCWSTR,
                         w.DWORD, c.c_int, c.c_int, c.c_int, c.c_int, w.HWND, w.HMENU,
                         w.HINSTANCE, c.c_void_p)
            self.window = create(0, self.class_name, 'RenderStride', 0, 0, 0, 0, 0,
                                 None, None, self.instance, None)
            if not self.window:
                raise c.WinError(c.get_last_error())
            load_image = api(user, 'LoadImageW', w.HANDLE, w.HINSTANCE, w.LPCWSTR,
                             w.UINT, c.c_int, c.c_int, w.UINT)
            metrics = api(user, 'GetSystemMetrics', c.c_int, c.c_int)
            self.icon = load_image(None, str(icon_path), 1, metrics(49), metrics(50), 0x0010)
            self.owns_icon = bool(self.icon)
            if not self.icon:
                load_icon = api(user, 'LoadIconW', w.HICON, w.HINSTANCE, c.c_void_p)
                self.icon = load_icon(None, 32512)
            if not self.icon:
                raise c.WinError(c.get_last_error())
            self.icon_data = NotifyIcon(size=c.sizeof(NotifyIcon), window=self.window, id=1,
                                        flags=0x0087, message=self.ICON_EVENT, icon=self.icon,
                                        tip='RenderStride')
            if not self.add_icon():
                raise OSError('Windows notification area is unavailable.')
            self.root.after(75, self.drain_actions)
        except Exception:
            self.close()
            raise

    def add_icon(self):
        self.available = bool(self.notify(0, c.byref(self.icon_data)))
        if self.available:
            self.icon_data.version = 4
            self.notify(4, c.byref(self.icon_data))  # NIM_SETVERSION
        return self.available

    @staticmethod
    def icon_action(lparam):
        event = lparam & 0xffff
        if event in (0x0202, 0x0203, 0x0400, 0x0401):
            return 'show'
        if event in (0x0205, 0x007b):
            return 'menu'
        return None

    def window_proc(self, window, message, wparam, lparam):
        if message == SHOW_MESSAGE:
            if 'show' not in self.actions:
                self.actions.append('show')
            return 0
        if message == self.ICON_EVENT:
            action = self.icon_action(lparam)
            if action and action not in self.actions:
                self.actions.append(action)
            return 0
        if self.taskbar_created and message == self.taskbar_created and self.icon_data is not None:
            if not self.add_icon():
                self.actions.append('show')
            return 0
        return self.def_proc(window, message, wparam, lparam)

    def show_foreground(self):
        self.show()
        window = self.ancestor(self.root.winfo_id(), 2)
        if window:
            self.foreground(window)

    def drain_actions(self):
        if not self.window:
            return
        try:
            while self.actions and self.window:
                if self.actions.popleft() == 'show':
                    self.show_foreground()
                else:
                    self.open_menu()
        finally:
            if self.window:
                self.root.after(75, self.drain_actions)

    def open_menu(self):
        if not self.window:
            return
        menu = self.create_menu()
        if not menu:
            return
        try:
            self.append_menu(menu, 0, 1, tr('開啟 RenderStride'))
            self.append_menu(menu, 0, 2, tr('結束程式'))
            point = w.POINT()
            if not self.cursor_pos(c.byref(point)):
                return
            self.foreground(self.window)
            choice = self.track_menu(menu, 0x0102, point.x, point.y, 0, self.window, None)
            self.post_message(self.window, 0, 0, 0)
        finally:
            self.destroy_menu(menu)
        if choice == 1:
            self.show_foreground()
        elif choice == 2:
            self.quit_app()

    def close(self):
        self.available = False
        if self.icon_data is not None:
            self.notify(2, c.byref(self.icon_data))
            self.icon_data = None
        if self.window:
            self.destroy_window(self.window)
            self.window = None
        if self.owns_icon and self.icon:
            self.destroy_icon(self.icon)
            self.icon = None
        self.unregister_class(self.class_name, self.instance)
