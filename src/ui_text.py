"""Presentation-only bilingual UI. Internal queue states and user paths stay intact."""
import json
from pathlib import Path
import re
import tkinter as tk
from tkinter import ttk as _ttk
import weakref
from types import SimpleNamespace

_catalog = json.loads((Path(__file__).with_name('locales.json')).read_text(encoding='utf-8'))
_language = 'en'
_widgets = weakref.WeakSet()
_variables = weakref.WeakValueDictionary()
_dialogs = weakref.WeakSet()
_pattern = re.compile('|'.join(re.escape(k) for k in sorted(_catalog, key=len, reverse=True)))


def language(): return _language


def tr(value, protect=()):
    value = str(value)
    if _language != 'en': return value
    protected = {}
    for original in sorted(set(protect), key=len, reverse=True):
        if original and original in value:
            token = f'\x00{len(protected)}\x00'
            value = value.replace(original, token); protected[token] = original
    value = _catalog[value] if value in _catalog else _pattern.sub(lambda match: _catalog[match.group()], value)
    for token, original in protected.items(): value = value.replace(token, original)
    return value


def set_language(value):
    global _language
    _language = 'en' if value == 'en' else 'zh_TW'
    for widget in list(_widgets):
        try:
            if widget.winfo_exists(): widget._apply_translation()
        except tk.TclError: pass
    for variable in list(_variables.values()):
        try: variable._apply_translation()
        except tk.TclError: pass
    for window in list(_dialogs):
        try:
            if window.winfo_exists(): window._apply_translation()
        except tk.TclError: pass


class DisplayVar(tk.StringVar):
    def __init__(self, *args, **kwargs):
        self.raw = kwargs.get('value', '')
        self.owner = kwargs.get('master') or tk._default_root
        super().__init__(*args, **kwargs)
        _variables[id(self)] = self
        self._apply_translation()

    def set(self, value):
        self.raw = value
        self._apply_translation()

    def get(self): return self.raw
    def _apply_translation(self):
        protect = []
        if self.owner is not None:
            for task in self.owner.__dict__.get('tasks', []):
                protect.extend(str(task.get(key, '')) for key in ('name', 'blend', 'output'))
        super().set(tr(self.raw, protect=protect))


class ThemedDialog(tk.Toplevel):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._raw_title = ''
        self._requested_size = (0, 0)
        _dialogs.add(self)

    def geometry(self, newGeometry=None):
        if newGeometry:
            match = re.match(r'(\d+)x(\d+)', newGeometry)
            if match: self._requested_size = tuple(map(int, match.groups()))
        return super().geometry(newGeometry)

    def title(self, string=None):
        if string is None: return super().title()
        self._raw_title = string
        return super().title(tr(string))

    def _apply_translation(self): super().title(tr(self._raw_title))


def localized(base):
    class Localized(base):
        def __init__(self, *args, **kw):
            self._localize = kw.pop('localize', True)
            self._raw_text = kw.get('text', None)
            if self._raw_text is not None and self._localize: kw['text'] = tr(self._raw_text)
            super().__init__(*args, **kw)
            _widgets.add(self)

        def configure(self, cnf=None, **kw):
            if cnf is not None and not isinstance(cnf, dict): return super().configure(cnf, **kw)
            if cnf: kw.update(cnf)
            self._localize = kw.pop('localize', self._localize)
            if 'text' in kw:
                self._raw_text = kw['text']
                if self._localize: kw['text'] = tr(self._raw_text)
            return super().configure(**kw)
        config = configure

        def _apply_translation(self):
            if self._raw_text is not None and self._localize: super().configure(text=tr(self._raw_text))
    return Localized


ttk = SimpleNamespace(**{name: getattr(_ttk, name) for name in dir(_ttk) if not name.startswith('_')})
for name in ('Button', 'Label', 'LabelFrame', 'Checkbutton', 'Radiobutton', 'Menubutton'):
    setattr(ttk, name, localized(getattr(_ttk, name)))
