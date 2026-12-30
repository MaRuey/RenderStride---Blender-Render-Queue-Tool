"""User queue commands shared by the board, list, menus and shortcuts."""
from pathlib import Path
import tkinter as tk
from tkinter import filedialog
from ui_text import ttk, tr
from commands import CommandHistory


class QueueEditMixin:
    def choose_output(self, task, parent=None):
        result = [None]
        win = self.themed_dialog()
        win.transient(parent or self)
        win.title('同名輸出處理')
        frame = ttk.Frame(win, padding=20)
        frame.pack(fill='both', expand=True)
        ttk.Label(frame, text=task['name'], font=(self.faces[1], -17)).pack(anchor='w')
        ttk.Label(frame, text='覆蓋會永久替換同名影格，不建立備份，也無法用復原還原。\n續算保留正常影格，只替換損壞影格。\n另建資料夾會保留原圖，並重新渲染完整範圍。',
                  wraplength=530).pack(anchor='w', pady=14)
        ttk.Label(frame, text=task.get('output',''), wraplength=530, localize=False).pack(anchor='w', pady=(0,14))
        bar = ttk.Frame(frame)
        bar.pack(fill='x')
        def choose(value):
            result[0] = value
            win.destroy()
        for label, value in [('覆蓋原檔','overwrite'), ('另建資料夾','new'), ('取消',None)]:
            ttk.Button(bar, text=label, command=lambda v=value: choose(v)).pack(side='left', padx=(0,8))
        win.protocol('WM_DELETE_WINDOW', lambda: choose(None))
        win.bind('<Escape>', lambda e: choose(None))
        self.show_centered(win, parent or self)
        win.grab_set()
        win.wait_window()
        return result[0]

    def activate_task(self, task):
        if task.get('remote'):
            self.show_network()
            network=self.network
            address=task.get('remote_address')
            if address in network.clients:
                state=network.monitor_states.get(address,{}).get('state')
                network.activate(network.clients[address],state)
                network.table.selection_set(task.get('remote_id',''))
            self.status.set('遠端任務請在網路頁操作；輸出位於接收端。')
        elif task.get('status') == '完成':
            self.open_output()
        elif self.mutation_ok(task):
            self.edit()

    def history_manager(self):
        if 'command_history' not in self.__dict__:
            self.command_history = CommandHistory()
        return self.command_history

    def run_command(self, label, action, ids=()):
        try:
            self.require_mutable(ids)
            # Remote control operations keep their existing protocol semantics;
            # a local undo must never reverse a controller's operation.
            history = CommandHistory() if self.__dict__.get('_peer_target') else self.history_manager()
            history.execute(self, label, action)
        except (ValueError, OSError) as exc:
            self.status.set(str(exc))
            return False
        self.refresh()
        return True

    def require_mutable(self, ids):
        protected = set(self.__dict__.get('editing_ids', ()))
        if self.current: protected.add(self.current['id'])
        if set(ids) & protected:
            raise ValueError('執行中或編輯中的任務無法修改。')

    def selected_tasks(self):
        if self.__dict__.get('_peer_target'): return [self._peer_target]
        if 'tree' not in self.__dict__:
            task = self.selected()
            return [task] if task else []
        keys = set(self.tree.selection())
        return [t for t in self.tasks if t['id'] in keys]

    def undo(self):
        return self.travel_history(False)

    def redo(self):
        return self.travel_history(True)

    def travel_history(self, forward):
        try:
            changed = self.history_manager().travel(self, forward)
        except (ValueError, OSError) as exc:
            self.status.set(str(exc))
            return False
        self.refresh()
        if changed: self.status.set('已重做' if forward else '已復原')
        return changed

    def install_edit_shortcuts(self):
        def shortcut(event, action):
            # Keep native text-entry undo, selection and deletion intact.
            if event.widget not in (self.tree.body, self.dashboard.board): return
            action()
            return 'break'
        for key, action in [('<Control-z>', self.undo), ('<Control-y>', self.redo),
                            ('<Control-Shift-Z>', self.redo), ('<Control-a>', self.select_all_tasks),
                            ('<Delete>', self.confirm_remove), ('<F2>', self.edit)]:
            self.bind(key, lambda e, fn=action: shortcut(e, fn), add='+')

    def select_all_tasks(self):
        d = self.dashboard
        if d.mode == 'board':
            keys = [t['id'] for i in d.visible() for t in d.groups[i]]
        else:
            self.tree._layout()
            keys = [k for k in self.tree._flat if k not in self.tree.headers]
        self.tree.selection_set(keys)

    def batch_update(self, ids, changes):
        allowed = {'start', 'end', 'output', 'use_octane', 'category'}
        if not changes or set(changes) - allowed: raise ValueError('設定有誤')
        jobs = [t for t in self.tasks if t['id'] in set(ids)]
        if len(jobs) != len(set(ids)): raise ValueError('任務狀態已變更，無法復原此操作。')
        self.require_mutable(ids)
        if 'use_octane' in changes and type(changes['use_octane']) is not bool:
            raise ValueError('Octane 設定必須為勾選或未勾選。')
        if 'category' in changes and not isinstance(changes['category'], str):
            raise ValueError('設定有誤')
        for t in jobs:
            draft = dict(t, **changes)
            if type(draft['start']) is not int or type(draft['end']) is not int or draft['end'] < draft['start']:
                raise ValueError('結束幀不可小於起始幀。')
            if 'output' in changes:
                p = Path(draft['output'])
                if not str(changes['output']).strip() or not p.is_absolute() or (p.exists() and not p.is_dir()):
                    raise ValueError('請選擇完整的輸出資料夾路徑。')
        def apply():
            for t in jobs:
                render_changed = any(k in changes and changes[k] != t.get(k)
                                     for k in ('start', 'end', 'output', 'use_octane'))
                t.update(changes)
                if not t.get('category'): t.pop('category', None)
                if render_changed:
                    t.update(status='等待中', count=0, started='', ended='', attempts=0,
                             retry_at=0, completed={}, resume=False, rescan_outputs=False,
                             restart_confirmed=False, run_start=t['start'])
                    for key in ('start', 'end'):
                        if key in changes: t['inherit_' + key] = False
                    for key in ('cancel_requested', 'octane_wait', 'stall_retry'):
                        t.pop(key, None)
        return self.run_command('批次編輯', apply, ids)

    def batch_edit(self):
        jobs = self.selected_tasks()
        ids = [t['id'] for t in jobs]
        try: self.require_mutable(ids)
        except ValueError as exc:
            self.status.set(str(exc)); return
        if not jobs: return
        self.editing_ids.update(ids)
        win = self.themed_dialog()
        def release_reservations(event):
            if event.widget is win: self.editing_ids.difference_update(ids)
        win.bind('<Destroy>', release_reservations, add='+')
        win.transient(self)
        win.title('批次編輯')
        root = ttk.Frame(win, padding=18)
        root.pack(fill='both', expand=True)
        ttk.Label(root, text=tr('批次編輯') + f' · {len(jobs)}').grid(row=0, column=0, columnspan=3, sticky='w')
        ttk.Label(root, text='只套用勾選欄位；未勾選欄位保持原值。').grid(row=1, column=0, columnspan=3, pady=10)
        enabled, values = {}, {}
        for row, (key, text) in enumerate([('start', '起始幀'), ('end', '結束幀（包含）'),
                         ('output', '輸出資料夾'), ('use_octane', '使用 Octane'), ('category', '任務資料夾')], 2):
            enabled[key] = tk.BooleanVar(win, False)
            ttk.Checkbutton(root, text=text, variable=enabled[key]).grid(row=row, column=0, sticky='w', pady=6)
            if key == 'use_octane':
                values[key] = tk.BooleanVar(win, bool(jobs[0].get(key)))
                ttk.Checkbutton(root, text='使用 Octane', variable=values[key]).grid(row=row, column=1, sticky='w')
            else:
                values[key] = tk.StringVar(win, str(jobs[0].get(key, '')))
                ttk.Entry(root, textvariable=values[key], width=48).grid(row=row, column=1, sticky='ew')
                if key == 'output':
                    def browse():
                        p = filedialog.askdirectory(parent=win)
                        if p: values['output'].set(p); enabled['output'].set(True)
                    ttk.Button(root, text='選擇…', command=browse).grid(row=row, column=2)
        notice = ttk.Label(root, text='共用輸出資料夾可能造成影格衝突，開始前請執行渲染前檢查。', wraplength=500)
        notice.grid(row=7, column=0, columnspan=3, pady=12)
        def commit():
            try:
                changes = {k: v.get() for k, v in values.items() if enabled[k].get()}
                for k in ('start', 'end'):
                    if k in changes: changes[k] = int(changes[k])
                for k in ('output', 'category'):
                    if k in changes: changes[k] = changes[k].strip()
                if not changes: return
                self.editing_ids.difference_update(ids)
                try:
                    if self.batch_update(ids, changes): win.destroy()
                    else: notice.configure(text=self.status.get())
                finally:
                    if win.winfo_exists(): self.editing_ids.update(ids)
            except ValueError as exc: notice.configure(text=str(exc))
        ttk.Button(root, text='套用', command=commit, style='Primary.TButton').grid(row=8, column=1, sticky='e')
        win.bind('<Escape>', lambda e: win.destroy())
        self.show_centered(win)
        win.grab_set()

    def move_tasks(self, jobs, anchor, after=False, target_lane=None):
        from dashboard import lane
        ids = {t['id'] for t in jobs}
        if not jobs or (anchor and anchor['id'] in ids): return False
        self.require_mutable(ids)
        if any(t not in self.tasks for t in jobs): return False
        if anchor is not None and anchor not in self.tasks: return False
        if target_lane is not None and any(lane(t) != target_lane and {lane(t), target_lane} != {0, 2} for t in jobs):
            return False
        ordered = [t for t in self.tasks if t['id'] in ids]
        def apply():
            for t in ordered:
                if target_lane is not None and lane(t) != target_lane:
                    t['skipped'] = target_lane == 2
                    if target_lane == 0 and t['status'] not in ('等待中', '等待重試'):
                        t.update(status='等待中', resume=True, retry_at=0, attempts=0)
            rest = [t for t in self.tasks if t['id'] not in ids]
            pos = rest.index(anchor) + int(after) if anchor else len(rest)
            self.tasks[:] = rest[:pos] + ordered + rest[pos:]
        return self.run_command('批次拖曳', apply, ids)
