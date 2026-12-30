"""Local task presentation; deliberately has no network or dispatch code."""
from pathlib import Path
import tkinter as tk
from tkinter import font as tkfont
from ui_text import ttk, tr
COMPLETED_GROUP = ':completed'

class TaskViewMixin:
    def has_renderer_path(self):
        path = self.blender.get().strip()
        return bool(path and Path(path).is_file())

    @staticmethod
    def task_status(task):
        status = task.get('status', '')
        if task.get('connection_state') in ('offline','stale'):
            return tr('已斷線' if task['connection_state']=='offline' else '資料過期')
        if task.get('skipped') is True:
            return tr('略過') + ' (' + tr(status) + ')'
        if status in {'等待中', '等待重試'} and task.get('octane_wait'):
            return tr(task['octane_wait'])
        return tr(status)

    @staticmethod
    def octane_checkmark(task):
        return '☑' if task.get('use_octane') is True else '☐'

    @staticmethod
    def is_octane_cell(tree, event):
        return (tree.identify_region(event.x, event.y) == 'cell' and
                tree.identify_column(event.x) == '#' + str(tree['columns'].index('octane') + 1))

    def is_task_control(self, tree, event):
        return (tree.identify_row(event.y) == COMPLETED_GROUP or
                self.is_octane_cell(tree, event))

    def bind_task_table(self, tree, scope, refresh, toggle_octane, edit=None):
        style = ttk.Style(self)
        style_name = tree.cget('style')
        default_font = style.lookup(style_name, 'font') or 'TkDefaultFont'
        font = tree.font
        base_size = int(font.cget('size'))
        self.__dict__.setdefault('task_table_fonts', {})[scope] = font

        def zoom(event):
            direction = getattr(event, 'delta', 0) or (1 if getattr(event, 'num', 0) == 4 else -1)
            self.set_list_zoom(self.list_zoom + (0.1 if direction > 0 else -0.1))
            return 'break'

        tree.bind('<Control-MouseWheel>', zoom)
        tree.bind('<Control-Button-4>', zoom)
        tree.bind('<Control-Button-5>', zoom)
        tree.column('octane', anchor='center')
        tree.tag_configure('completed_group', foreground='#253e58')
        folded = self.__dict__.setdefault('completed_folded', {})

        def remember(is_open):
            folded[scope] = not is_open
            self.runtime_save()
            if is_open:
                self.after_idle(refresh)

        def click(event):
            row = tree.identify_row(event.y)
            region = tree.identify_region(event.x, event.y)
            if row == COMPLETED_GROUP and region in {'tree', 'cell'}:
                tree.focus(row)
                tree.selection_set(row)
                is_open = not tree.item(row, 'open')
                tree.item(row, open=is_open)
                remember(is_open)
                return 'break'
            if row and self.is_octane_cell(tree, event):
                x, y, width, height = tree.bbox(row, 'octane')
                mark = tree.set(row, 'octane')
                if self.in_octane_box(event, x, y, width, height, tree.octane_box_size):
                    if row not in tree.selection(): tree.selection_set(row)
                    tree.focus(row)
                    toggle_octane()
                    return 'break'

        def keyboard_fold(is_open):
            if tree.focus() == COMPLETED_GROUP:
                remember(is_open)

        def double_click(event):
            row=tree.identify_row(event.y)
            if not row or getattr(tree,'pressed_row',row)!=row:return 'break'
            if row==COMPLETED_GROUP:return 'break'
            if self.is_task_control(tree, event):
                click(event)
                return 'break'
            if edit and tree.selection()==(row,) and tree.identify_region(event.x,event.y) in ('tree','cell'):
                task=next((t for t in self.tasks+self.__dict__.get("remote_cards",[]) if t["id"]==row),None)
                if task: self.activate_task(task)
            return 'break'

        tree.bind('<Button-3>', self.task_context_menu)
        tree.bind('<Button-1>', click, add='+')
        tree.bind('<Double-1>', double_click)
        tree.bind('<<TreeviewOpen>>', lambda event: keyboard_fold(True))
        tree.bind('<<TreeviewClose>>', lambda event: keyboard_fold(False))

    @staticmethod
    def task_font_zoom_size(size, base_size, direction):
        step = 1 if direction > 0 else -1
        lower = max(1, abs(base_size) - 4)
        upper = abs(base_size) + 10
        magnitude = max(lower, min(upper, abs(size) + step))
        return -magnitude if base_size < 0 else magnitude

    @staticmethod
    def in_octane_box(event, x, y, width, height, size):
        return (abs(event.x - (x + width / 2)) <= size / 2 and
                abs(event.y - (y + height / 2)) <= size / 2)

    def task_view_controls(self, parent, tree, scope, refresh):
        self.zoom_label = ttk.Label(parent)
        self.zoom_label.pack(side='right', padx=8)
        ttk.Button(parent, text='重設縮放', command=lambda: self.set_list_zoom(1.0)).pack(side='right')
        ttk.Label(parent, text='Ctrl／Shift 多選 · Ctrl+A 全選 · Ctrl+Z 復原 · Ctrl+Y 重做', style='Muted.TLabel').pack(side='left')
        self.set_list_zoom(self.__dict__.get('list_zoom', 1.0), save=False)

    def set_list_zoom(self, scale, save=True):
        self.list_zoom = round(max(0.6, min(2.0, scale)), 1)
        factor = self.list_zoom * self.text_percent.get()/100
        self.tree.set_zoom(min(2.0,max(.6,factor)))
        self.tree._rowheight = max(round(36*min(2,factor)),round((self.row_px or 48)*self.list_zoom))
        self.zoom_label.configure(text=f'{round(self.list_zoom * 100)}%')
        if hasattr(self, 'tasks'):
            self.optional('清單顯示', self.refresh)
        if save:
            self.runtime_save()

    def completed_group_open(self, scope):
        return not self.__dict__.get('completed_folded', {}).get(scope, True)

    def update_task_table(self, tree, rows, scope):
        waiting = [(key, options) for key, completed, options in rows if not completed]
        finished = [(key, options) for key, completed, options in rows if completed]
        root = waiting
        if finished:
            root.append((COMPLETED_GROUP, dict(
                values=(tr('已完成任務') + f' ({len(finished)})',), tags=('completed_group',),
                open=self.completed_group_open(scope),
            )))
        desired = {key for key, _, _ in rows}
        if finished:
            desired.add(COMPLETED_GROUP)
        existing = list(tree.get_children())
        if COMPLETED_GROUP in existing:
            existing.extend(tree.get_children(COMPLETED_GROUP))
        # Move tasks before removing stale parents so a requeued task keeps its row.
        for parent, entries in (('', root), (COMPLETED_GROUP, finished)):
            for index, (key, options) in enumerate(entries):
                if tree.exists(key):
                    tree.item(key, **options)
                    if tree.parent(key) != parent or tree.index(key) != index:
                        tree.move(key, parent, index)
                else:
                    tree.insert(parent, index, iid=key, **options)
        for key in existing:
            if key not in desired and tree.exists(key):
                tree.delete(key)

    def thumbnail_pixels(self, image, width, height):
        source_width, source_height = image.width(), image.height()
        scale = min(width / source_width, height / source_height)
        target_width = max(1, round(source_width * scale))
        target_height = max(1, round(source_height * scale))
        raw = image.tk.call(str(image), 'data', '-format', 'ppm')
        if isinstance(raw, str):
            raw = raw.encode('latin-1')
        pixel_count = source_width * source_height * 3
        if not isinstance(raw, bytes) or len(raw) <= pixel_count or not raw.startswith(b'P6'):
            raise ValueError('縮圖像素資料無效。')
        pixels = raw[-pixel_count:]
        header = f'P6\n{target_width} {target_height}\n255\n'.encode('ascii')
        if (target_width, target_height) == (source_width, source_height):
            return header + pixels
        columns = [3 * (x * source_width // target_width) for x in range(target_width)]
        stride = source_width * 3
        rows = {}
        output = []
        for y in range(target_height):
            sy = y * source_height // target_height
            if sy not in rows:
                row = pixels[sy * stride:(sy + 1) * stride]
                rows[sy] = b''.join(row[x:x + 3] for x in columns)
            output.append(rows[sy])
        return header + b''.join(output)

    def fit_thumbnail(self, image, width, height):
        return tk.PhotoImage(master=self, data=self.thumbnail_pixels(image, width, height), format='ppm')

