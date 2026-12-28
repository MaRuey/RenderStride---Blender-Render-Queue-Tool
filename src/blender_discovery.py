"""Bounded Windows Blender discovery. Never launch candidates during discovery."""
import ctypes as ct
import os
from pathlib import Path
import re


def renderer_path(path):
    """Steam's launcher does not forward the worker's stdout."""
    candidate=Path(path)
    if candidate.name.lower()!='blender-launcher.exe':
        return path
    renderer=candidate.with_name('blender.exe')
    return str(renderer) if renderer.is_file() else ''


def version(path):
    """Read the Windows PE version resource, including the numeric patch."""
    if os.name != 'nt':
        return None
    api = ct.WinDLL('version')
    size = api.GetFileVersionInfoSizeW(str(path), None)
    if not 0 < size < 4_194_304:
        return None
    data = ct.create_string_buffer(size)
    if not api.GetFileVersionInfoW(str(path), 0, size, data):
        return None

    def query(key):
        ptr, length = ct.c_void_p(), ct.c_uint()
        if api.VerQueryValueW(data, key, ct.byref(ptr), ct.byref(length)) and ptr.value:
            return ptr.value, length.value
        return 0, 0

    ptr, length = query('\\')
    if length < 52:
        return None
    magic, _, ms, ls, _, _, mask, flags = (ct.c_uint32 * 8).from_address(ptr)
    if magic != 0xFEEF04BD or flags & mask & 2:
        return None
    lang, length = query(r'\VarFileInfo\Translation')
    if length < 4:
        return None
    locale, page = (ct.c_uint16 * 2).from_address(lang)
    def field(name):
        p,n = query(f'\\StringFileInfo\\{locale:04x}{page:04x}\\{name}')
        return ct.wstring_at(p,n).strip('\0 ') if n else ''
    if field('ProductName').casefold() != 'blender':
        return None
    if re.search(r'alpha|beta|nightly|experimental|release candidate|\brc\d*', field('ProductVersion'), re.I):
        return None
    return ms >> 16, ms & 65535, ls >> 16


def registry_paths():
    import winreg as reg
    for hive in (reg.HKEY_CURRENT_USER, reg.HKEY_LOCAL_MACHINE):
        for view in (reg.KEY_WOW64_64KEY, reg.KEY_WOW64_32KEY):
            def read(key, name=''):
                try:
                    with reg.OpenKey(hive,key,0,reg.KEY_READ | view) as k:
                        return str(reg.QueryValueEx(k,name)[0]).strip('" ')
                except OSError:
                    return ''
            base = r'Software\Microsoft\Windows\CurrentVersion'
            path = read(base + r'\App Paths\blender.exe')
            if path:
                yield Path(path)
            root = base + r'\Uninstall'
            try:
                with reg.OpenKey(hive,root,0,reg.KEY_READ | view) as key:
                    for index in range(reg.QueryInfoKey(key)[0]):
                        sub = root + '\\' + reg.EnumKey(key,index)
                        if not re.match(r'^Blender(?:\s+\d[\w. ]*)?$',read(sub,'DisplayName'),re.I):
                            continue
                        folder = read(sub,'InstallLocation')
                        if folder:
                            yield Path(folder) / 'blender.exe'
                        icon = read(sub,'DisplayIcon').split(',')[0].strip('"')
                        if icon:
                            yield Path(icon)
            except OSError:
                continue


def candidates():
    if os.name != 'nt':
        return
    yield from registry_paths()
    roots = [Path(os.environ[k]) for k in ('ProgramFiles','ProgramFiles(x86)','ProgramW6432') if k in os.environ]
    roots.append(Path.home()/'AppData/Local/Programs')
    for root in set(roots):
        yield from (root/'Blender Foundation').glob('Blender*/blender.exe')
        yield from root.glob('Blender*/blender.exe')
        yield root/'Steam/steamapps/common/Blender/blender.exe'
    for folder in os.get_exec_path():
        if folder:
            yield Path(folder.strip('"'))/'blender.exe'


def discover(paths=None):
    found, seen = [], set()
    for p in candidates() if paths is None else paths:
        if p.name.lower() != 'blender.exe' or not p.is_absolute() or str(p).startswith('\\\\') or p in seen:
            continue
        seen.add(p)
        if re.search(r'(?:^|[ ._-])(alpha|beta|nightly|experimental|rc)\d*(?:$|[ ._-])',p.parent.name,re.I):
            continue
        try:
            if p.is_file():
                number = version(p)
                if number and number[0]:
                    found.append((number,str(p)))
        except (OSError,ValueError):
            continue
    return sorted(found, key=lambda item:item[0], reverse=True)


def display(number):
    return 'Blender ' + '.'.join(map(str,number))


def scan(current):
    """Also check sibling portable builds and extracted Blender downloads."""
    extra = []
    folders = [Path.home()/'Downloads', Path.home()/'Applications', Path.home()/'Desktop']
    old = Path(current)
    if current and old.is_absolute() and old.parent.parent != old.parent and old.parent.parent != Path(old.anchor):
        folders.append(old.parent.parent)
    for folder in folders:
        if str(folder).startswith('\\\\'):
            continue
        for pattern in ('blender*/blender.exe','blender*/blender*/blender.exe'):
            extra.extend(folder.glob(pattern))
    return discover([*candidates(), *extra, old])


def recommendation(current, installed, ignored):
    if not installed:
        return None
    latest, path = installed[0]
    if not current:
        # Portable downloads are shown for confirmation before use.
        if any(part.lower() in ('desktop','downloads','applications') for part in Path(path).parts):
            return 'confirm'
        return 'first'
    if not Path(current).is_file():
        return 'missing'
    if Path(current) == Path(path):
        return None
    old = next((v for v,p in installed if Path(p)==Path(current)),None)
    if old and latest > old and display(latest) != ignored:
        return 'upgrade'
    return None

