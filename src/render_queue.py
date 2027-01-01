"""RenderStride — Python 3.10+, standard library only."""
from __future__ import annotations
import hashlib
from collections import deque
import datetime as dt
import json
import math
import os
from pathlib import Path, PureWindowsPath
import queue
import shutil
import subprocess
import sys
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox
from ui_text import ttk, tr, DisplayVar, ThemedDialog, set_language, language
from smooth_table import SmoothTaskTable
from dashboard import Dashboard
import blender_discovery as discovery
import preflight
import output_policy
import render_info
from task_view import TaskViewMixin
from queue_edit import QueueEditMixin
from edition import NETWORK
from queue_utils import APP_VERSION, atomic_json, PREVIEW_WIDTH, PREVIEW_HEIGHT
from instance_lock import InstanceLock
import uuid
import tempfile
from runtime_support import OptionalLog, SnapshotSaver, drain_renderer, queue_candidates, pause_waiting_retry, set_task_skipped, set_task_octane, octane_preflight, launch_octane_server, windows_process_running, local_octane_connection_error, restart_octane_server, render_activity_signature, octane_server_state, wait_octane_port, append_watchdog_log, DEFAULT_OCTANE_SERVER, PermanentRecoveryError

BASE = Path(__file__).resolve().parent
DATA = Path(os.environ.get('LOCALAPPDATA', str(Path.home()))) / 'BlenderRenderQueuePersonal'
WORKER_SOURCE = (BASE/'blender_worker.py').read_bytes()
WORKER_DIGEST = hashlib.sha256(WORKER_SOURCE).hexdigest()
EVENT = 'BRQ_EVENT '
RETRY_DELAY_SECONDS = 10
OCTANE_QUIET_SECONDS = 180        # silence before the Server is even probed
OCTANE_CHECK_INTERVAL = 30        # seconds between probes while silent
OCTANE_SERVER_FAILURE_LIMIT = 10  # Server-caused retries, separate from the attempt limit
OCTANE_RECOVERY_RETRIES = 6       # failed restart attempts before giving up
TASK_FILE_FORMAT = 'blender-render-queue.tasks'
TERMINAL = {'待檢查', '完成', '失敗', '已停止', '已暫停', '中斷', '已取消', '結束待核對'}


def worker_script():
    """Keep the exact worker version in memory and outside Windows Temp."""
    target = DATA/'workers'/('blender_worker_'+WORKER_DIGEST+'.py')
    try:
        if target.read_bytes() == WORKER_SOURCE:
            return target
    except FileNotFoundError:
        pass
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name+'.'+uuid.uuid4().hex+'.tmp')
    try:
        temporary.write_bytes(WORKER_SOURCE)
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)
    return target

def output_picker_directory(value):
    path = Path(value.strip())
    if path.is_absolute():
        for candidate in (path, *path.parents):
            try:
                if candidate.is_dir():
                    return str(candidate)
            except OSError:
                continue
    return str(Path.home())


def blend_picker_options(value):
    path = Path(value.strip())
    directory = output_picker_directory(str(path.parent))
    options = {'initialdir': directory}
    if path.is_absolute() and path.name and Path(directory) == path.parent:
        options['initialfile'] = path.name
    return options


def stamp():
    return dt.datetime.now().strftime('%Y-%m-%d %H:%M:%S')

def duration(seconds):
    return str(dt.timedelta(seconds=max(0, int(seconds))))

def smooth_frame_seconds(previous, intervals, recent_interval):
    if len(intervals) < 5:
        return None
    ordered = sorted(intervals)
    trim = max(1, len(ordered) // 10)
    middle = ordered[trim:-trim]
    target = sum(middle) / len(middle)
    if previous is None:
        return target
    weight = min(0.1, -math.expm1(-recent_interval / 600))
    return previous + weight * (target - previous)


def estimated_remaining(frame_seconds, remaining_frames, frame_age):
    if frame_seconds is None or remaining_frames <= 0:
        return None
    remaining = frame_seconds * (remaining_frames - 1) + max(0, frame_seconds - frame_age)
    return math.ceil(remaining) if remaining > 0 else None


def command(executable, task):
    payload = {key: task[key] for key in ('start', 'end', 'output')}
    payload['overwrite_confirmed'] = output_policy.permitted(task)
    payload['use_octane'] = task.get('use_octane') is True
    payload['start'] = task.get('run_start', task['start'])
    payload['output_mode'] = ('repair' if task.get('resume') else
                              'restart' if output_policy.permitted(task) else 'protect')
    if task.get('completion_file'):
        payload.update(completion_file=task['completion_file'], completion_token=task['completion_token'])
    return [executable, *(['--disable-autoexec'] if task.get('peer_job') else []), '-b', task['blend'], '--python-exit-code', '10',
            '-P', str(worker_script()), '--', json.dumps(payload, ensure_ascii=True)]

def parse_event(line):
    if EVENT not in line:
        return None
    try:
        value = json.loads(line.split(EVENT, 1)[1])
        return value if isinstance(value, dict) else None
    except (ValueError, TypeError):
        return None

def save_json(path, data):
    atomic_json(path, data)


def task_file_payload(tasks):
    # Transfer settings only. Runtime IDs, progress, logs and local executable
    # paths must not replace the destination computer's state.
    keys = ('name', 'blend', 'start', 'end', 'output', 'inherit_start', 'inherit_end', 'use_octane', 'category')
    return dict(format=TASK_FILE_FORMAT, version=1, exported_at=stamp(),
                tasks=[{key: task[key] for key in keys if key in task} for task in tasks])

def tasks_from_payload(payload):
    if not isinstance(payload, dict) or payload.get('format') != TASK_FILE_FORMAT:
        raise ValueError('這不是本工具匯出的任務設定檔。')
    if type(payload.get('version')) is not int or payload['version'] != 1:
        raise ValueError('不支援此設定檔版本，請確認工具版本。')
    rows = payload.get('tasks')
    if not isinstance(rows, list) or not rows:
        raise ValueError('設定檔沒有任務清單。')
    result = []
    for index, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            raise ValueError(f'第 {index} 項任務格式錯誤。')
        values = {}
        for key, label in [('name', '任務名稱'), ('blend', '.blend 路徑'), ('output', '輸出路徑')]:
            value = row.get(key)
            if not isinstance(value, str) or not value.strip() or '\x00' in value:
                raise ValueError(f'第 {index} 項的{label}無效。')
            values[key] = value
        for key in ('blend', 'output'):
            value = values[key]
            if not (Path(value).is_absolute() or PureWindowsPath(value).is_absolute()):
                raise ValueError(f'第 {index} 項路徑需使用完整路徑。')
        if not values['blend'].lower().endswith('.blend'):
            raise ValueError(f'第 {index} 項需指定 .blend 檔案。')
        for key in ('start', 'end'):
            if type(row.get(key)) is not int:
                raise ValueError(f'第 {index} 項幀範圍必須是整數。')
            values[key] = row[key]
            flag = row.get('inherit_' + key, False)
            if type(flag) is not bool:
                raise ValueError(f'第 {index} 項預設幀設定無效。')
            values['inherit_' + key] = flag
        if values['end'] < values['start']:
            raise ValueError(f'第 {index} 項結束幀不可小於起始幀。')
        octane = row.get('use_octane', False)
        if type(octane) is not bool:
            raise ValueError(f'第 {index} 項 Octane 設定無效。')
        values['use_octane'] = octane
        if isinstance(row.get('category'),str) and row['category'].strip():
            values['category']=row['category'].strip()
        values.update(id=uuid.uuid4().hex, status='等待中', count=0, attempts=0,
                      started='', ended='', note='匯入的新任務；請確認此電腦的專案與輸出路徑。',
                      completed={}, resume=False, run_start=values['start'])
        result.append(values)
    return result

def completed_outputs(task):
    """Use confirmed write events only, never guess completion from filenames."""
    records = task.get('completed')
    if records is None:
        # Upgrade older queues using their existing Blender event log.
        records = {}
        log = task.get('log')
        if log and Path(log).is_file():
            try:
                with open(log, encoding='utf-8', errors='replace') as stream:
                    for line in stream:
                        event = parse_event(line)
                        if event and event.get('kind') == 'frame' and event.get('path'):
                            records[str(event['frame'])] = event['path']
            except OSError:
                pass
    valid = {}
    for frame, path in records.items():
        try:
            number = int(frame)
            if task['start'] <= number <= task['end'] and Path(path).is_file() and Path(path).stat().st_size > 0:
                valid[str(number)] = path
        except (ValueError, TypeError, OSError):
            continue
    return valid

def verified_shutdown(task):
    token=task.get('completion_token')
    if not token or not task.get('completion_file'):return False
    start=task.get('run_start',task['start'])
    try:
        with open(task['completion_file'],encoding='utf8') as stream:
            data=json.loads(stream.read(4096))
        return (isinstance(data,dict) and data.get('token')==token and data.get('verified') is True
                and data.get('start')==start and data.get('end')==task['end']
                and data.get('count')==task['end']-start+1
                and len(completed_outputs(task))==task['end']-task['start']+1)
    except (OSError,ValueError,TypeError):
        return False


def next_unfinished(task, records=None):
    records = completed_outputs(task) if records is None else records
    return next((f for f in range(task['start'], task['end'] + 1) if str(f) not in records), task['end'] + 1)

class InspectionDeferred(Exception):
    pass

def read_blend_data(executable, blend, config, event_kind, cancel=None, slot=None, on_started=None):
    import contextlib
    switches = ['--factory-startup', '-t', '1'] if event_kind == 'range' else []
    cmd = [executable, *switches, '--disable-autoexec', '-b', blend, '--python-exit-code', '10',
           '-P', str(worker_script()), '--', json.dumps(config, ensure_ascii=True)]
    if event_kind == 'render_settings' and sys.platform == 'win32':
        if any(windows_process_running(name) for name in {'blender.exe', Path(executable).name.lower()}):
            raise ValueError('此電腦還有 Blender 在執行。請等它關閉後，再檢查其他檔案。')
    with slot if slot is not None else contextlib.nullcontext():
        if cancel and cancel.is_set():
            raise InspectionDeferred()
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                encoding='utf-8', errors='replace',
                                creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
        if on_started:
            on_started(proc)
    try:
        output, _ = proc.communicate(timeout=120)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.communicate(timeout=5)
        raise ValueError('讀取 Blender 檔案逾時。')
    if cancel and cancel.is_set():
        raise InspectionDeferred()
    if proc.returncode == 0:
        for line in output.splitlines():
            event = parse_event(line)
            if event and event.get('kind') == event_kind:
                return event
    raise ValueError('無法讀取 .blend，請確認 Blender 版本、外掛和檔案。\n'+output[-1000:])


def read_blend_range(executable, blend, cancel=None, slot=None, on_started=None):
    event = read_blend_data(executable, blend, {'mode': 'inspect'}, 'range', cancel, slot, on_started)
    return int(event['start']), int(event['end'])


def format_render_settings(data):
    def value(key):
        return data.get(key) if data.get(key) is not None and data.get(key) != '' else tr('未取得')

    def flag(key):
        return tr({True: '開啟', False: '關閉'}.get(data.get(key), '未取得'))

    width, height, scale = (data.get(key) for key in ('width', 'height', 'scale'))
    resolution = '未取得'
    if all(type(n) is int and n > 0 for n in (width, height, scale)):
        resolution = f'{width * scale // 100} × {height * scale // 100} px（{width} × {height}，{scale}%）'
    engine = tr('無法確認 Octane 引擎') if data.get('engine_unavailable') else value('engine')
    samples = tr('未取得') if data.get('engine_unavailable') else value('samples')
    return '\n'.join(f'{tr(label)}　{entry}' for label, entry in [
        ('渲染引擎', engine), ('最大取樣數', samples), ('解析度', resolution),
        ('自適應取樣', flag('adaptive')), ('場景', value('scene')), ('相機', value('camera')),
        ('影格', f"{value('start')}–{value('end')} ({tr('步進')} {value('step')})"), ('FPS', value('fps')),
        ('輸出格式', f"{value('format')} / {value('color_mode')}"), ('透明背景', flag('transparent')),
        ('渲染區域', flag('border')), ('檢視層', value('layers')), ('輸出路徑', value('output')),
    ])


class App(QueueEditMixin, TaskViewMixin, tk.Tk):
    def __init__(self, start_in_tray=False):
        if sys.platform == 'win32':
            from windows_tray import set_taskbar_identity
            set_taskbar_identity()
        super().__init__()
        self.edition = 'Net' if NETWORK else 'Solo'
        self.tray = None
        if start_in_tray:
            self.withdraw()
        self.title(f'RenderStride — {"Network" if NETWORK else "Personal"} {APP_VERSION}')
        if sys.platform == 'win32':
            try:
                self.iconbitmap(default=str(BASE.parent / 'image' / 'logo.ico'))
                self.iconbitmap(str(BASE.parent / 'image' / 'logo.ico'))
            except tk.TclError:
                pass
        self.geometry('1240x820')
        self.minsize(1080, 580)
        self.tasks = []
        self.user_paused = False
        self.thumbnails = {}
        self.preview_pending = set()
        self.preview_finished = set()
        self.preview_deferred = {}
        self.preview_active = False
        self.preview_proc = None
        self.preview_cancel = threading.Event()
        self.process_gate = threading.Lock()
        self.range_inspecting = False
        self.proc = None
        self.current = None
        self.armed = False
        self.adding_task = False
        self.editing_ids = set()
        self.stop_requested = False
        self.done_signal = False
        self.events = queue.Queue()
        self.frames = set()
        self.launch_clock = self.last_progress = self.last_log = time.monotonic()
        self.blender = tk.StringVar()
        self.octane_server = tk.StringVar()
        self.schedule = tk.StringVar()
        self.stall = tk.StringVar(value='10')
        self.fail_stop = tk.BooleanVar(value=True)
        self.attempt_limit = tk.StringVar(value='5')
        self.summary = DisplayVar(value='新增任務後，按「開始佇列」。')
        self.status = DisplayVar(value='尚未執行')
        self.folder_colors = {}
        self.ui_language = "en"
        self.list_fraction = 1.0
        self.row_px = 0
        self.text_percent = tk.IntVar(self,100)
        self.list_zoom = 1.0
        self.ui_theme = 'light'
        self.view_mode = 'board'
        self.installed = []
        self.ignored_blender = ''
        self._load()
        set_language(self.ui_language)
        self._ui()
        import desktop
        self.after(1600,lambda:desktop.repair(self))
        self.refresh()
        self.protocol('WM_DELETE_WINDOW', self.choose_close_action)
        self.setup_binding = self.bind('<Map>', lambda e: self.after_idle(self.setup_blender) if e.widget is self else None, add='+')
        if self.winfo_ismapped():
            self.after_idle(self.setup_blender)
        self.after(250, self.tick)
        self.save()
        if sys.platform == 'win32':
            self.tray = self.optional('系統匣', self.create_tray)
        if start_in_tray and self.tray is None:
            self.show_window()

    def create_tray(self):
        from windows_tray import WindowsTray
        return WindowsTray(self, self.show_window, self.exit_from_tray, BASE.parent / 'image' / 'logo.ico')

    def show_window(self):
        self.deiconify()
        self.update_idletasks()
        self.lift()
        self.focus_force()

    def choose_close_action(self):
        if self.tray is None or not self.tray.available:
            self.close()
            return
        dialog = self.themed_dialog()
        dialog.title('關閉視窗')
        dialog.transient(self)
        dialog.resizable(False, False)
        body = ttk.Frame(dialog, padding=(24,20))
        body.pack(fill='both', expand=True)
        self.notice_heading(body,'關閉視窗')
        ttk.Label(body, text='要收回系統匣，還是完全關閉程式？').pack(anchor='w')
        if self.current:
            ttk.Label(body, text='目前有任務正在渲染。完全關閉前須先暫停任務。').pack(anchor='w', pady=(6, 0))
        buttons = ttk.Frame(body)
        buttons.pack(fill='x', pady=(14, 0))

        def choose(action):
            dialog.destroy()
            action()

        background = ttk.Button(buttons, text='在背景執行', style='Primary.TButton', command=lambda: choose(self.hide_window))
        background.pack(side='left', padx=(0, 6))
        ttk.Button(buttons, text='完全關閉', style='Danger.TButton', command=lambda: choose(self.close)).pack(side='left', padx=(0, 6))
        ttk.Button(buttons, text='取消', command=dialog.destroy).pack(side='left')
        dialog.bind('<Escape>', lambda event: dialog.destroy())
        self.show_centered(dialog)
        dialog.grab_set()
        background.focus_set()

    def hide_window(self):
        if self.tray is not None and self.tray.available:
            self.withdraw()
        else:
            self.close()

    def exit_from_tray(self):
        self.show_window()
        self.close()

    def _load(self):
        try:
            source = DATA/'queue.json'
            data = json.loads(source.read_text(encoding='utf-8'))
            if 'text_percent' in self.__dict__ and type(data.get('text_percent')) is int:self.text_percent.set(min(200,max(75,int(data.get('text_percent',100)))))
            self.tasks = data.get('tasks', [])
            palette=data.get('folder_colors')
            if isinstance(palette,dict):
                self.folder_colors={key:value for key,value in palette.items() if type(value) is int and 0<=value<6}
            self.ui_language = 'en' if data.get('ui_language','en') == 'en' else 'zh_TW'
            fraction = data.get('list_fraction', 1)
            if type(fraction) in (float, int):
                self.list_fraction = max(.05, min(1., fraction))
            height = data.get('row_px')
            if type(height) is int and 40 <= height <= 320:
                self.row_px = height
            zoom = data.get('list_zoom', 1.0)
            self.list_zoom = max(0.6, min(2.0, float(zoom))) if isinstance(zoom, (int, float)) else 1.0
            self.ui_theme = 'dark' if data.get('ui_theme') == 'dark' else 'light'
            self.view_mode = 'list' if data.get('view_mode') == 'list' else 'board'
            self.completed_folded = {}
            folds = data.get('completed_folded', {})
            for scope in ('local',):
                if isinstance(folds, dict) and type(folds.get(scope)) is bool:
                    self.completed_folded[scope] = folds[scope]
            self.user_paused = bool(data.get('user_paused', False))
            self.ignored_blender = data.get('ignored_blender','')
            self.blender.set(discovery.renderer_path(data.get('blender', '') or ''))
            self.octane_server.set(data.get('octane_server', '') or (DEFAULT_OCTANE_SERVER if Path(DEFAULT_OCTANE_SERVER).is_file() else ''))
            self.schedule.set(data.get('schedule', ''))
            self.stall.set(str(data.get('stall', '10')))
            self.fail_stop.set(data.get('fail_stop', True))
            self.attempt_limit.set(str(data.get('attempt_limit', 5)))
            for task in self.tasks:
                task.pop('octane_wait', None)
                if task.get('status') in {'渲染中', '疑似卡住', '卡住處理中', '停止中'}:
                    task['status'] = '已取消' if task.get('cancel_requested') else '中斷'
                    task['note'] = '上次工具關閉時未確認完成，請檢查輸出後重新排入。'
        except FileNotFoundError:
            pass
        except Exception as exc:
            self.ui_message('showwarning', '設定載入失敗', str(exc), parent=self)

    def save(self):
        try:
            payload=self.queue_payload()
            saver=self.__dict__.get('checkpoint_saver')
            if saver:saver.save_now(DATA/'queue.json',payload)
            else:save_json(DATA/'queue.json',payload)
        except Exception as exc:
            self.aux_warning('設定儲存',exc)
            return False
        return True

    def queue_payload(self):
        return dict(text_percent=self.text_percent.get() if 'text_percent' in self.__dict__ else 100,ignored_blender=self.__dict__.get('ignored_blender',''), view_mode=self.__dict__.get('view_mode','board'), list_fraction=self.__dict__.get('list_fraction', 1), row_px=self.__dict__.get('row_px', 0), ui_language=self.__dict__.get('ui_language', 'en'), list_zoom=self.__dict__.get('list_zoom', 1.0), tasks=self.tasks, ui_theme=self.__dict__.get('ui_theme', 'dark'), 
                      folder_colors=dict(self.__dict__.get('folder_colors',{})),
                      completed_folded=self.__dict__.get('completed_folded', {}), blender=self.blender.get(),
                      octane_server=self.octane_server.get(),
                      schedule=self.schedule.get(),
                      stall=self.stall.get(), fail_stop=self.fail_stop.get(), attempt_limit=self.attempt_limit.get(),
                      user_paused=self.user_paused)

    def aux_warning(self, label, exc):
        # Never convert an auxiliary error into a render failure/stop request.
        try:self.status.set(label+'異常（渲染繼續）：'+str(exc)[:350])
        except Exception:pass

    def optional(self, label, action, *args, **kwargs):
        try:return action(*args,**kwargs)
        except Exception as exc:self.aux_warning(label,exc)

    def runtime_save(self):
        try:
            if not self.__dict__.get('checkpoint_saver'):
                self.checkpoint_saver=SnapshotSaver(lambda msg:self.events.put(('aux_error','',msg)))
            self.checkpoint_saver.submit(DATA/'queue.json',self.queue_payload())
        except Exception as exc:self.aux_warning('自動進度保存',exc)

    def toggle_ui_theme(self):
        self.ui_theme = 'light' if self.__dict__.get('ui_theme', 'dark') == 'dark' else 'dark'
        self.apply_ui_theme()
        self.runtime_save()

    def apply_ui_theme(self):
        dark = self.__dict__.get('ui_theme', 'dark') == 'dark'
        if dark:
            base, panel, field, line = '#1b1e25', '#232731', '#171a21', '#383e4b'
            text, muted, accent = '#e7e7e7', '#b6b6b6', '#cccccc'
            hover, selected, selected_text = '#4c4c4c', '#515151', '#ffffff'
            skipped_text = '#aaaaaa'
        else:
            base, panel, field, line = '#ffffff', '#f7f8fb', '#ffffff', '#e2e5eb'
            text, muted, accent = '#22252c', '#626876', '#315be6'
            hover, selected, selected_text = '#e9ecf3', '#315be6', '#ffffff'
            skipped_text = '#707780'

        style = ttk.Style(self)
        style.configure('.', background=base, foreground=text, bordercolor=line,
                        lightcolor=line, darkcolor=line, troughcolor=field, focuscolor=accent)
        style.configure('Muted.TLabel', foreground=muted)
        style.configure('Status.TLabel', foreground=accent)
        for name in ('TButton', 'TMenubutton'):
            style.configure(name, background=panel, foreground=text, arrowcolor=text)
            style.map(name, background=[('pressed', selected), ('active', hover)],
                      foreground=[('disabled', muted), ('pressed', selected_text)])
        style.configure('Theme.TButton', padding=(7, 1))
        style.configure('TCheckbutton', indicatorbackground=field, indicatorcolor=accent)
        style.map('TCheckbutton', background=[('active', hover)],
                  indicatorbackground=[('selected', accent), ('active', hover)],
                  foreground=[('disabled', muted)])
        for name in ('TEntry', 'TSpinbox', 'TCombobox'):
            style.configure(name, fieldbackground=field, foreground=text,
                            insertcolor=text, background=panel, arrowcolor=text)
            style.map(name, fieldbackground=[('disabled', panel), ('readonly', field)],
                      foreground=[('disabled', muted)])
        style.configure('TNotebook.Tab', background=panel, foreground=text)
        style.map('TNotebook.Tab', background=[('selected', base), ('active', hover)],
                  foreground=[('selected', accent)])
        style.configure('Treeview', background=field, fieldbackground=field, foreground=text)
        style.map('Treeview', background=[('selected', selected)],
                  foreground=[('selected', selected_text)])
        style.configure('Treeview.Heading', background=panel, foreground=text)
        style.map('Treeview.Heading', background=[('active', hover)])
        for orientation in ('Horizontal', 'Vertical'):
            style.configure(f'{orientation}.TScrollbar', background=panel, arrowcolor=text)
            style.map(f'{orientation}.TScrollbar', background=[('active', hover)])
        style.configure('Horizontal.TProgressbar', background=accent, troughcolor=field)
        self.configure(background=base)
        self.split.configure(background=line)
        for tree in (self.tree,):
            tree.tag_configure('completed_group', foreground=accent)
            tree.tag_configure('skipped', foreground=skipped_text)
        self.log.configure(background=field if dark else '#15212f', foreground=text if dark else '#d4e5f5')
        self.theme_button.configure(text='淺色主題' if dark else '暗色主題')
        self.tree.apply_theme(base=field, panel=panel, foreground=text, muted=muted, selected=selected, selected_text=selected_text, line=line)
        self.dashboard.theme(dark, base, panel, text, muted, line, hover)
        if self.__dict__.get('network'):
            self.network.table.apply_theme(**self.tree.colors)
            self.network.relabel()
            self.network.machine.apply_theme(**self.tree.colors)
            self.network.machine.palette=self.dashboard.colors,self.dashboard.tints
        style.configure('Danger.TButton',foreground=self.dashboard.colors[2],background=self.dashboard.tints[2],padding=(10,7),borderwidth=0)
        style.configure('TButton',relief='flat',borderwidth=0,padding=(10,7))
        from visuals import buttons
        buttons(self,dark)
        self.after_idle(self.apply_window_frames)

    def apply_window_frames(self):
        self.apply_window_frame(self)
        for widget in self.winfo_children():
            if isinstance(widget, tk.Toplevel):
                widget.configure(background=self.cget('background'))
                self.apply_window_frame(widget)

    def apply_window_frame(self, window):
        if sys.platform == 'win32':
            from windows_tray import set_window_frame
            self.optional('視窗主題', set_window_frame, window.winfo_id(), self.__dict__.get('ui_theme', 'dark') == 'dark')

    def themed_dialog(self):
        window = ThemedDialog(self, background=self.cget('background'))
        window.withdraw()
        window.bind('<Map>', lambda event: self.apply_window_frame(window) if event.widget is window else None, add='+')
        return window

    def show_centered(self, window, parent=None):
        parent = parent or self
        window.update_idletasks()
        size = window.geometry().split('+')[0].split('-')[0].split('x')
        requested = window.__dict__.get('_requested_size', (0, 0))
        width = window.winfo_width() if window.winfo_width() > 1 else requested[0] or window.winfo_reqwidth()
        height = window.winfo_height() if window.winfo_height() > 1 else requested[1] or window.winfo_reqheight()
        x = max(0, min(parent.winfo_rootx() + (parent.winfo_width()-width)//2, window.winfo_screenwidth()-width))
        y = max(0, min(parent.winfo_rooty() + (parent.winfo_height()-height)//2, window.winfo_screenheight()-height))
        window.geometry(f'+{x}+{y}')
        window.deiconify()
        if sys.platform == 'win32':
            from windows_tray import center_window
            self.optional('對話框置中', center_window, window.winfo_id(), parent.winfo_id())

    def notice_heading(self,parent,title):
        row=ttk.Frame(parent)
        row.pack(fill='x',pady=(0,14))
        ttk.Label(row,image=self.dashboard.brand_icons[self.ui_theme]).pack(side='left',padx=(0,10))
        ttk.Label(row,text=title,font=(self.faces[1],-18),wraplength=440).pack(side='left')
        ttk.Separator(parent).pack(fill='x',pady=(0,14))

    def ui_message(self, kind, title, message, parent=None, *, choices=None, expires=None):
        parent = parent or self
        if 'theme_button' not in self.__dict__:
            return getattr(messagebox, kind)(tr(title), tr(message), parent=parent)
        previous_grab = self.grab_current()
        dialog = self.themed_dialog()
        dialog.title(tr(title))
        dialog.transient(parent)
        dialog.resizable(False, False)
        content = ttk.Frame(dialog, padding=(24,20))
        content.pack(fill='both', expand=True)
        self.notice_heading(content,title)
        ttk.Label(content, text=tr(message), wraplength=540, justify='left').pack(anchor='w')
        buttons = ttk.Frame(content)
        buttons.pack(anchor='e', pady=(14, 0))
        accepted = False

        def accept():
            nonlocal accepted
            accepted = True
            dialog.destroy()

        if kind == 'askyesno':
            yes,no=choices or ('是','否')
            ttk.Button(buttons, text=yes, style='Primary.TButton', command=accept).pack(side='left', padx=(0, 6))
            focus = ttk.Button(buttons, text=no, command=dialog.destroy)
            if expires is not None:
                dialog.after(max(1,int(1000*(expires-time.monotonic()))),dialog.destroy)
        else:
            focus = ttk.Button(buttons, text='確定', style='Primary.TButton', command=accept)
        focus.pack(side='left')
        dialog.bind('<Escape>', lambda event: dialog.destroy())
        self.show_centered(dialog, parent)
        dialog.grab_set()
        focus.focus_set()
        self.wait_window(dialog)
        if previous_grab is not None and previous_grab.winfo_exists():
            previous_grab.grab_set()
        return accepted

    def _ui(self):
        style = ttk.Style(self)
        if 'clam' in style.theme_names(): style.theme_use('clam')
        style.configure('TButton', padding=(10, 6))
        self.dashboard = Dashboard(self)
        root = self.local_tab
        view_controls = self.dashboard.controls
        ttk.Label(view_controls, text='列高（0 自動）').pack(side='left', padx=(16,4))
        self.height_field = ttk.Spinbox(view_controls, values=(0, *range(40,321,10)), width=5, command=self.change_height)
        self.height_field.set(self.row_px)
        self.height_field.pack(side='left')
        for event in ('<Return>', '<FocusOut>'):
            self.height_field.bind(event, self.change_height)
        split = self.split = tk.PanedWindow(root, orient='vertical', sashwidth=9,
            cursor='arrow',sashcursor='arrow', showhandle=True, handlepad=2, handlesize=7, bd=0)
        split.pack(fill='both', expand=True)
        def drag_sash(e):
            if split.identify(e.x,e.y):
                split.configure(sashcursor='sb_v_double_arrow',cursor='sb_v_double_arrow')
        split.bind('<B1-Motion>',drag_sash,add='+')
        split.bind('<ButtonRelease-1>',lambda e:split.configure(sashcursor='arrow',cursor='arrow'),add='+')
        table = ttk.Frame(split)
        footer = ttk.Frame(split)
        split.add(table, minsize=120, stretch='always')
        split.add(footer, minsize=95, stretch='never')
        split.bind('<Configure>', lambda e: self.after_idle(self.restore_split))
        split.bind('<ButtonRelease-1>', lambda e: self.after_idle(self.save_split),add='+')
        split.bind('<Double-1>', self.reset_split)
        columns = ('name', 'range', 'state', 'octane', 'attempts', 'progress', 'average', 'eta', 'started', 'ended', 'output')
        self.tree = SmoothTaskTable(table, columns=columns, selectmode="extended")
        self.tree.column('#0', width=0, minwidth=0)
        for col, label, width in zip(columns, ['任務', '幀範圍', '狀態', 'Octane', '嘗試', '完成幀', '平均秒／幀', 'ETA', '開始時間', '結束時間', '輸出資料夾'], [190, 110, 170, 80, 80, 100, 110, 120, 165, 165, 300]):
            self.tree.heading(col, text=label); self.tree.column(col, width=width, minwidth=55)
        self.tree.grid(row=0, column=0, sticky='nsew')
        self.vscroll = ttk.Scrollbar(table, orient='vertical', command=self.tree.yview)
        self.vscroll.grid(row=0, column=1, sticky='ns')
        self.hscroll = ttk.Scrollbar(table, orient='horizontal', command=self.tree.xview)
        self.hscroll.grid(row=1, column=0, sticky='ew')
        table.rowconfigure(0, weight=1); table.columnconfigure(0, weight=1)
        self.tree.configure(yscrollcommand=self.vscroll.set, xscrollcommand=self.hscroll.set)
        self.tree.bind('<<TreeviewSelect>>', self.detail)
        self.bind_task_table(self.tree, 'local', self.refresh, self.toggle_local_octane, edit=self.edit)
        self.task_view_controls(view_controls, self.tree, 'local', self.refresh)
        self.dashboard.attach(table)
        self.bar = ttk.Progressbar(footer, maximum=100); self.bar.pack(fill='x', pady=(4, 5))
        summary = ttk.Label(footer, textvariable=self.summary)
        summary.pack(anchor='w')
        status = ttk.Label(footer, textvariable=self.status, style='Status.TLabel')
        status.pack(anchor='w', pady=5)
        footer.bind('<Configure>', lambda e: [w.configure(wraplength=max(300,e.width-6)) for w in (summary,status)])
        self.log_window = self.themed_dialog()
        self.log_window.title('工作日誌')
        self.log_window.geometry('900x450')
        self.log_window.minsize(520, 260)
        self.log_window.protocol('WM_DELETE_WINDOW', self.log_window.withdraw)
        self.log_window.bind('<Escape>', lambda e: self.log_window.withdraw())
        import desktop
        desktop.terminal(self)
        self.log = tk.Text(self.log_window, font=('Consolas', 9), relief='flat', state='disabled', wrap='none')
        log_y = ttk.Scrollbar(self.log_window, orient='vertical', command=self.log.yview)
        log_x = ttk.Scrollbar(self.log_window, orient='horizontal', command=self.log.xview)
        self.log.configure(yscrollcommand=log_y.set, xscrollcommand=log_x.set)
        log_y.pack(side='right', fill='y'); log_x.pack(side='bottom', fill='x'); self.log.pack(fill='both', expand=True)
        self.rebuild_file_menu()
        self.apply_ui_theme()
        self.update_action_state()
        if not self.blender.get(): self.status.set('正在尋找 Blender…')
        self.bind('<Control-n>', lambda e: self.add())
        self.install_edit_shortcuts()
        self.bind('<Control-0>', lambda e: self.set_list_zoom(1.0))


    def show_network(self):
        if not NETWORK:return
        from network_ui import Network
        if not self.__dict__.get('network'):self.network=Network(self)
        self.network.show()

    def change_height(self, event=None):
        try:
            value = int(self.height_field.get())
        except ValueError:
            value = self.row_px
        value = max(40, min(320, value)) if value else 0
        self.height_field.set(value)
        if value != self.row_px:
            self.row_px = value
            self.set_list_zoom(self.list_zoom)

    def restore_split(self):
        h = self.split.winfo_height()
        if h > 220:
            self.split.sash_place(0, 0, round((h-104)*self.list_fraction))

    def save_split(self):
        self.list_fraction = min(1., self.split.sash_coord(0)[1]/max(1, self.split.winfo_height()-104))
        self.runtime_save()

    def reset_split(self, event):
        self.list_fraction = 1.
        self.restore_split()
        self.runtime_save()
        return 'break'

    def setup_blender(self):
        if not self.setup_binding:
            return
        self.unbind('<Map>', self.setup_binding)
        self.setup_binding = None
        self.scan_blender()

    def scan_blender(self, settings=None):
        current = self.blender.get().strip()
        result = queue.Queue()
        if settings:
            settings.scan_button.configure(state='disabled')
            settings.scan_note.configure(text='正在尋找 Blender…')
        elif not current:
            self.status.set('正在尋找 Blender…')

        def worker():
            try:
                result.put(discovery.scan(current))
            except Exception as exc:
                result.put(exc)

        def poll():
            if settings and not settings.winfo_exists():
                return
            try:
                found = result.get_nowait()
            except queue.Empty:
                self.after(60, poll)
                return
            if isinstance(found, Exception):
                self.aux_warning('Blender',found)
                found = []
            self.installed = found
            if settings:
                settings.scan_button.configure(state='normal')
                self.populate_versions(settings, latest=True)
                return
            if self.blender.get().strip() != current:
                return
            action = discovery.recommendation(current, found, self.ignored_blender)
            if action == 'first':
                self.use_blender(found[0][1])
            elif action:
                self.offer_blender(action, current, found)
            elif not self.has_renderer_path():
                self.manual_setup()
            self.dashboard.refresh()

        threading.Thread(target=worker,daemon=True).start()
        poll()

    def use_blender(self, path):
        path = discovery.renderer_path(path)
        previous = self.blender.get()
        if self.current or self.armed or self.range_inspecting or not Path(path).is_file():
            self.ui_message('showwarning','設定','請確認檔案仍存在，並等佇列停止後再切換。',parent=self)
            return False
        self.blender.set(path)
        if not self.save():
            self.blender.set(previous)
            return False
        self.status.set('Blender  •  ' + path)
        self.dashboard.refresh()
        return True

    def offer_blender(self, action, current, found):
        latest,path = found[0]
        old = next((v for v,p in found if Path(p)==Path(current)),None)
        win = self.setup_prompt = self.themed_dialog()
        title = {'upgrade':'偵測到新版 Blender','missing':'原本的 Blender 路徑已失效','confirm':'找到可攜版 Blender'}[action]
        win.title(title)
        win.transient(self)
        body = ttk.Frame(win,padding=22)
        body.pack(fill='both', expand=True)
        self.notice_heading(body,title)
        if current:
            ttk.Label(body,text='目前使用',style='Muted.TLabel').pack(anchor='w',pady=(14,2))
            if old:
                ttk.Label(body,text=discovery.display(old),localize=False).pack(anchor='w')
            ttk.Label(body,text=current,localize=False,wraplength=510).pack(anchor='w')
        ttk.Label(body,text=discovery.display(latest),style='Status.TLabel',localize=False).pack(anchor='w',pady=(14,2))
        ttk.Label(body,text=path,localize=False,wraplength=510).pack(anchor='w')
        ttk.Label(body,text='切換會套用到整份佇列。請確認來源可信，且新版支援專案所需的外掛與 Octane。',wraplength=510,style='Muted.TLabel').pack(anchor='w',pady=16)
        actions = ttk.Frame(body)
        actions.pack(fill='x')
        def accept():
            if self.blender.get().strip()!=current or (getattr(self,'settings_window',None) and self.settings_window.winfo_exists()):
                win.destroy()
                self.show_settings()
                return
            if self.use_blender(path):
                win.destroy()
        def ignore():
            previous = self.ignored_blender
            self.ignored_blender = discovery.display(latest)
            if self.save():
                win.destroy()
            else:
                self.ignored_blender = previous
        if action=='upgrade':
            ttk.Button(actions,text='略過此版本',command=ignore,style='Flat.TButton').pack(side='left')
        else:
            ttk.Button(actions,text='選擇 blender.exe',command=lambda:(win.destroy(),self.manual_setup())).pack(side='left')
        ttk.Button(actions,text='切換新版' if action=='upgrade' else '使用此版本',command=accept,style='Primary.TButton').pack(side='right')
        ttk.Button(actions,text='稍後提醒',command=win.destroy).pack(side='right',padx=6)
        win.bind('<Escape>',lambda e:win.destroy())
        self.show_centered(win)

    def populate_versions(self, window, latest=False):
        found = self.installed
        window.versions.configure(values=[discovery.display(v)+'   ·   '+p for v,p in found])
        window.choices = [p for v,p in found]
        draft = window.draft_values['blender']
        if found and latest:
            draft.set(found[0][1])
        if draft.get() in window.choices:
            window.versions.current(window.choices.index(draft.get()))
        else:
            window.versions.set('')
        window.scan_note.configure(text='選擇版本後，按「儲存並關閉」套用。' if found else '未偵測到安裝版本。可手動選擇 blender.exe。')

    def manual_setup(self):

        win = self.setup_prompt = self.themed_dialog()
        self.status.set('未偵測到安裝版本。可手動選擇 blender.exe。')
        win.title('請設定 Blender 執行檔')
        win.transient(self)
        frame = ttk.Frame(win, padding=20)
        frame.pack(fill='both', expand=True)
        ttk.Label(frame, text='找不到 Blender。請先安裝 Blender，或解壓縮可攜版後選擇其中的 blender.exe。', wraplength=410).pack(anchor='w', pady=(0,16))
        def browse():
            path = filedialog.askopenfilename(parent=win, title=tr('選擇平常使用的 Blender 執行檔'),
                filetypes=[('Blender', 'blender.exe'), ('Blender', '*.exe')] if os.name == 'nt' else [('Blender', '*')])
            if path and Path(path).is_file():
                if self.use_blender(path):
                    win.destroy()
        ttk.Button(frame, text='選擇 blender.exe', command=browse).pack(side='right')
        ttk.Button(frame, text='稍後設定', command=win.destroy).pack(side='right', padx=6)
        win.bind('<Escape>', lambda e: win.destroy())
        self.show_centered(win)

    def toggle_language(self):
        self.ui_language = 'en' if self.ui_language == 'zh_TW' else 'zh_TW'
        set_language(self.ui_language)
        self.language_button.configure(text='Language' if self.ui_language == 'en' else '語言', localize=False)
        self.rebuild_file_menu()
        self.tree._schedule()
        if self.__dict__.get('network'):
            self.network.relabel()
            self.network.machine._schedule()
            self.network.table._schedule()
        for window in self.winfo_children():
            if isinstance(window, tk.Toplevel) and window.winfo_viewable(): self.after_idle(lambda w=window: self.show_centered(w))
        self.optional('清單顯示', self.refresh)
        self.runtime_save()

    def rebuild_file_menu(self):
        self.file_menu.delete(0, 'end')
        for label, action in [('匯入設定檔', self.import_tasks), ('匯出選取任務', self.export_tasks), ('匯出整份清單', lambda: self.export_tasks(all_tasks=True))]:
            self.file_menu.add_command(label=tr(label), command=action)

    deferred_type = InspectionDeferred
    read_folder_range = staticmethod(read_blend_range)

    @staticmethod
    def make_folder_jobs(drafts):
        return tasks_from_payload(task_file_payload(drafts))

    def open_source_folder(self):
        task=self.selected()
        if task:
            parent=Path(task['blend']).parent
            if parent.is_dir():
                self.open_path(parent)
            else:
                self.ui_message('showerror','找不到來源資料夾',str(parent),parent=self)

    def task_context_menu(self,event):
        import task_popup
        folder=self.tree.folder_at(event.y)
        if folder is not None:
            self.dashboard.folder_editor(folder=folder)
            return 'break'
        row=self.tree.identify_row(event.y)
        if row and row!=':completed':
            if row not in self.tree.selection(): self.tree.selection_set(row)
            self.tree.focus(row)
            task_popup.local(self,event)
        return 'break'

    def confirm_remove(self):
        if self.selected() and self.ui_message('askyesno', '移除任務', '只從清單移除所選任務，保留 .blend 與已輸出圖片。是否繼續？', parent=self): self.remove()

    def show_preflight(self):
        win=self.themed_dialog()
        win.transient(self)
        win.title('渲染前檢查')
        frame=ttk.Frame(win,padding=16)
        frame.pack(fill='both',expand=True)
        self.notice_heading(frame,'渲染前檢查')
        ttk.Label(frame,text='檢查未略過的任務。引擎、相機及確切輸出檔名將在渲染前由 Blender 檢查。',
                  wraplength=600).pack(anchor='w',pady=(0,10))
        style=ttk.Style(self)
        body=tk.Text(frame,width=78,height=15,wrap='word',relief='flat',padx=10,pady=8,
                     background=style.lookup('TEntry','fieldbackground'),
                     foreground=style.lookup('TLabel','foreground'))
        scroll=ttk.Scrollbar(frame,command=body.yview)
        scroll.pack(side='right',fill='y')
        body.configure(yscrollcommand=scroll.set)
        body.pack(fill='both',expand=True)
        body.insert('end',tr('檢查中…'))
        body.configure(state='disabled')
        jobs=[dict(t) for t in self.tasks]
        executable=self.blender.get().strip()
        results=queue.Queue()
        def scan():
            try:results.put(preflight.report(executable,jobs))
            except Exception as exc:results.put(str(exc))
        def display():
            try:content=results.get_nowait()
            except queue.Empty:
                win.after(100,display)
                return
            body.configure(state='normal')
            body.delete('1.0','end')
            body.insert('end',content)
            body.configure(state='disabled')
        win.bind('<Escape>',lambda e:win.destroy())
        self.show_centered(win)
        threading.Thread(target=scan,daemon=True).start()
        win.after(100,display)

    def confirm_restart(self):
        if self.selected(): self.restart_selected()

    def update_action_state(self):
        if 'task_buttons' not in self.__dict__: return
        task = self.selected()
        jobs = self.selected_tasks()
        mutable = bool(jobs) and not any((self.current and t['id']==self.current['id']) or t['id'] in self.editing_ids for t in jobs)
        history=self.history_manager()
        for label, button in self.task_buttons.items():
            if label=='復原': enabled=bool(history.undo_stack)
            elif label=='重做': enabled=bool(history.redo_stack)
            elif label=='＋ 新增任務': enabled=True
            elif label in ('編輯','批次編輯','移除','略過／恢復','↑','↓'): enabled=mutable
            else: enabled=bool(task)
            state='normal' if enabled else 'disabled'
            if str(button.cget('state'))!=state:button.configure(state=state)

        busy = self.current or self.__dict__.get('octane_recovery_pending')
        for button,state in [(self.start_button,'disabled' if busy or self.armed or not self.tasks else 'normal'),
                             (self.pause_button,'normal' if busy or self.armed else 'disabled'),
                             (self.pause_after_button,'normal' if self.current and self.armed else 'disabled')]:
            if str(button.cget('state'))!=state:button.configure(state=state)

    def show_work_log(self):
        self.optional('日誌顯示', self.refresh_work_log)
        self.show_centered(self.log_window)
        self.log_window.lift()

    def show_settings(self):
        if self.__dict__.get('settings_window') is not None and self.settings_window.winfo_exists():
            self.settings_window.lift(); return
        window = self.settings_window = self.themed_dialog()
        window.title('設定'); window.transient(self)
        values = {key: tk.StringVar(master=window, value=getattr(self, key).get()) for key in ('blender', 'octane_server', 'stall', 'attempt_limit')}
        values['fail_stop'] = tk.BooleanVar(master=window, value=self.fail_stop.get())
        window.draft_values = values
        body = ttk.Frame(window, padding=18); body.pack(fill='both', expand=True)
        paths = ttk.LabelFrame(body, text='執行檔路徑', padding=12); paths.pack(fill='x')
        self.exe_entry = ttk.Entry(paths, textvariable=values['blender'], width=60)
        ttk.Label(paths, text='Blender 執行檔').grid(row=0, column=0, sticky='w', pady=6)
        self.exe_entry.grid(row=0, column=1, sticky='ew', padx=8)
        ttk.Button(paths, text='選擇…', command=lambda: self.pick_settings_exe(window, values['blender'])).grid(row=0, column=2)
        ttk.Label(paths, text='Octane Server（選填）').grid(row=1, column=0, sticky='w', pady=6)
        ttk.Entry(paths, textvariable=values['octane_server'], width=60).grid(row=1, column=1, padx=8, sticky='ew')
        ttk.Button(paths, text='選擇…', command=lambda: self.pick_server_path(window, values['octane_server'])).grid(row=1, column=2)
        paths.columnconfigure(1, weight=1)
        ttk.Label(paths,text='已安裝版本').grid(row=2,column=0,sticky='w',pady=8)
        window.versions = ttk.Combobox(paths,state='readonly',width=56)
        window.versions.grid(row=2,column=1,sticky='ew',padx=8)
        window.versions.bind('<<ComboboxSelected>>',lambda e:values['blender'].set(window.choices[window.versions.current()]))
        window.scan_button = ttk.Button(paths,text='偵測最新版',command=lambda:self.scan_blender(window))
        window.scan_button.grid(row=2,column=2)
        window.scan_note = ttk.Label(paths,style='Muted.TLabel')
        window.scan_note.grid(row=3,column=1,columnspan=2,sticky='w',padx=8)
        self.populate_versions(window)
        values['blender'].trace_add('write',lambda *_: self.sync_version(window))
        retry = ttk.LabelFrame(body, text='失敗與恢復', padding=12); retry.pack(fill='x', pady=12)
        ttk.Label(retry, text='無完成幀偵測（分鐘）').grid(row=0, column=0, sticky='w')
        ttk.Entry(retry, textvariable=values['stall'], width=7).grid(row=0, column=1, padx=8)
        ttk.Label(retry, text='無有效進度時自動恢復', style='Muted.TLabel').grid(row=0, column=2, sticky='w')
        ttk.Label(retry, text='每項最多嘗試次數（含首次）').grid(row=1, column=0, sticky='w', pady=8)
        ttk.Spinbox(retry, from_=1, to=99, textvariable=values['attempt_limit'], width=7).grid(row=1, column=1, padx=8)
        ttk.Checkbutton(retry, text='失敗時暫停佇列', variable=values['fail_stop']).grid(row=2, columnspan=3, sticky='w')
        scale=ttk.Frame(body)
        scale.pack(fill='x')
        ttk.Label(scale,text='介面文字大小 (%)').pack(side='left')
        values['text_percent']=tk.StringVar(window,value=str(self.text_percent.get()))
        ttk.Combobox(scale,textvariable=values['text_percent'],values=(75,85,90,100,110,125,150,175,200),width=6,state='readonly').pack(side='left',padx=10)
        ttk.Label(scale,text='依可用空間調整，避免文字重疊。',style='Muted.TLabel').pack(side='left')
        ttk.Button(body, text='儲存並關閉', command=lambda: self.commit_settings(window, values)).pack(anchor='e', pady=(12, 0))
        ttk.Button(body, text='取消', command=window.destroy).pack(anchor='e', pady=(4, 0))
        window.protocol('WM_DELETE_WINDOW', window.destroy)
        window.bind('<Escape>', lambda e: window.destroy())
        self.show_centered(window)

    def sync_version(self, window):
        if window.winfo_exists():
            path = window.draft_values['blender'].get()
            if path in window.choices:
                window.versions.current(window.choices.index(path))
            else:
                window.versions.set('')

    def pick_settings_exe(self, parent, variable):
        path = filedialog.askopenfilename(parent=parent, filetypes=[('Blender', '*.exe'), ('All files', '*')])
        if path:
            path = discovery.renderer_path(path)
            if path: variable.set(path)
            else: self.ui_message('showwarning','Blender','請選擇 blender.exe，找不到啟動器旁的 blender.exe。',parent=parent)

    def pick_server_path(self, parent, variable=None):
        path = filedialog.askopenfilename(parent=parent, filetypes=[('Octane Server', '*.exe'), ('All files', '*')])
        if path: (variable or self.octane_server).set(path)

    def commit_settings(self, window, values):
        try:
            limit = float(values['stall'].get())
            if not math.isfinite(limit) or limit <= 0: raise ValueError('提示分鐘數必須大於 0。')
            if not 1 <= int(values['attempt_limit'].get()) <= 99: raise ValueError('最多嘗試次數必須是大於 0 的整數。')
        except ValueError as exc:
            self.ui_message('showerror', '設定有誤', str(exc), parent=window); return
        chosen=values['blender'].get().strip()
        resolved=discovery.renderer_path(chosen)
        if chosen and not resolved:
            self.ui_message('showwarning','Blender','請選擇 blender.exe，找不到啟動器旁的 blender.exe。',parent=window)
            return
        values['blender'].set(resolved)
        if values['blender'].get() != self.blender.get() and (
                self.current or self.armed or self.range_inspecting or not Path(values['blender'].get()).is_file()):
            self.ui_message('showwarning','設定','請確認檔案仍存在，並等佇列停止後再切換。',parent=window)
            return
        previous = {key: getattr(self, key).get() for key in values}
        for key, value in values.items(): getattr(self, key).set(value.get())
        if self.save():
            window.destroy()
            self.apply_ui_theme()
            self.set_list_zoom(self.list_zoom,save=False)
            self.dashboard.refresh()
            if previous['blender'] != self.blender.get():
                self.status.set('Blender  •  '+self.blender.get())
        else:
            for key, value in previous.items(): getattr(self, key).set(value)

    def configure_octane(self):
        window = self.themed_dialog()
        window.title('OctaneServer 路徑')
        window.transient(self)
        frame = ttk.Frame(window, padding=16)
        frame.pack(fill='both', expand=True)
        value = tk.StringVar(master=window, value=self.octane_server.get())
        ttk.Label(frame, text='OctaneServer 執行檔（選填）').grid(row=0, column=0, sticky='w')
        ttk.Entry(frame, textvariable=value, width=55).grid(row=0, column=1, padx=8, pady=4)

        def browse():
            path = filedialog.askopenfilename(parent=window, filetypes=[('執行檔', '*.exe'), ('所有檔案', '*')])
            if path:
                value.set(path)

        def commit():
            previous = self.octane_server.get()
            self.octane_server.set(value.get().strip())
            if self.save():
                window.destroy()
            else:
                self.octane_server.set(previous)

        ttk.Button(frame, text='選擇…', command=browse).grid(row=0, column=2)
        ttk.Label(frame, text='路徑留空時檢查 OctaneServer.exe。').grid(row=1, columnspan=3, sticky='w')
        ttk.Button(frame, text='儲存', command=commit).grid(row=2, column=2, pady=8)
        self.show_centered(window)

    def toggle_local_octane(self):
        jobs = self.selected_tasks()
        if not jobs: return
        enabled = not all(t.get('use_octane') is True for t in jobs)
        def apply():
            for t in jobs: set_task_octane(t, self.current, enabled)
        self.run_command('使用 Octane', apply, [t['id'] for t in jobs])

    def request_octane_launch(self, ack):
        if self.__dict__.get('octane_recovery_pending'):
            self.finish_octane_launch(ack, None, 'OctaneServer 正在自動恢復，請稍候。')
            return
        pending = self.__dict__.get('octane_launch_pending')
        if pending is not None:
            if ack['request_id'] != pending['request_id']:
                self.finish_octane_launch(ack, None, 'OctaneServer 啟動要求處理中。')
            return
        process = self.__dict__.get('octane_server_process')
        if process is not None and process.poll() is None:
            self.finish_octane_launch(ack, None, 'OctaneServer 已啟動。')
            return
        self.octane_launch_pending = ack
        server = self.octane_server.get().strip()

        def launch():
            try:
                process, message = launch_octane_server(server)
            except (OSError, subprocess.SubprocessError, ValueError) as exc:
                process, message = None, 'OctaneServer 啟動失敗：'+str(exc)[:220]
            self.events.put(('octane_launch', ack['request_id'], (process, message)))

        try:
            threading.Thread(target=launch, daemon=True, name='octane-launch').start()
        except RuntimeError as exc:
            self.octane_launch_pending = None
            self.finish_octane_launch(ack, None, 'OctaneServer 啟動失敗：'+str(exc))

    def watch_log(self, text):
        append_watchdog_log(DATA/'octane_watchdog.log', stamp()+'｜'+text)

    def auto_launch_octane(self):
        """Start the configured Server without asking. False -> fall back to the prompt."""
        if self.__dict__.get('octane_launch_pending'):
            return True
        if time.monotonic() < self.__dict__.get('octane_auto_failed_until', 0):
            return False
        server = self.octane_server.get().strip()
        if not server or not Path(server).is_absolute() or not Path(server).is_file():
            return False
        ack = dict(request_id=uuid.uuid4().hex, octane_auto=True)
        self.octane_launch_pending = ack
        self.watch_log('Octane 未開啟，自動啟動 '+server)

        def run():
            try:
                process, message = launch_octane_server(server)
                if process is not None and not wait_octane_port(process):
                    message = '已啟動 OctaneServer，但連接埠尚未回應。'
            except Exception as exc:
                process, message = None, 'OctaneServer 自動啟動失敗：'+str(exc)[:200]
            self.events.put(('octane_launch', ack['request_id'], (process, message)))
        try:
            threading.Thread(target=run, daemon=True, name='octane-auto-launch').start()
        except RuntimeError:
            self.octane_launch_pending = None
            return False
        return True

    def finish_octane_launch(self, ack, process, message):
        if process is not None:
            self.octane_server_process = process
        self.octane_probe = None
        if ack.get('octane_auto'):
            if process is None and '已在執行' not in message:
                self.octane_auto_failed_until = time.monotonic()+120
            self.watch_log('自動啟動結果：'+message)
            self.status.set(message)
            return
        if ack.get('octane_prompt'):
            prompt = self.__dict__.get('octane_prompt')
            if prompt and prompt['task_id'] == ack['octane_prompt']:
                if process is not None or '已在執行' in message or message == 'OctaneServer 已啟動。':
                    self.close_octane_prompt()
                else:
                    prompt.update(launching=False, deadline=time.monotonic()+30)
                    prompt['message'].set(message+'\n請確認本機 Octane Server 路徑。')
                    prompt['open_button'].configure(state='normal')
            self.status.set(message)
            return
        ack = dict(ack, message=message)
        self.runtime_save()
        self.status.set(message)

    def close_octane_prompt(self):
        prompt = self.__dict__.pop('octane_prompt', None)
        if prompt and prompt.get('window'):
            self.optional('關閉 Octane 提醒', prompt['window'].destroy)

    def cancel_octane_prompt(self):
        prompt = self.__dict__.get('octane_prompt')
        if not prompt or prompt.get('launching'):
            return
        task = next((t for t in self.tasks if t['id'] == prompt['task_id']), None)
        self.close_octane_prompt()
        if task and not (self.current and self.current['id'] == task['id']):
            set_task_skipped(task, self.current, True)
            self.runtime_save()
            self.optional('清單顯示', self.refresh)
    
    def open_prompt_octane(self):
        prompt = self.__dict__.get('octane_prompt')
        if not prompt or prompt.get('launching'):
            return
        prompt['launching'] = True
        prompt['countdown'].set('正在開啟 Octane Server…')
        prompt['open_button'].configure(state='disabled')
        self.request_octane_launch(dict(request_id=uuid.uuid4().hex,
                                       octane_prompt=prompt['task_id']))

    def show_octane_prompt(self, task):
        if self.__dict__.get('octane_prompt'):
            return
        prompt = dict(task_id=task['id'], deadline=time.monotonic()+30, launching=False)
        self.octane_prompt = prompt
        try:
            window = prompt['window'] = self.themed_dialog()
            window.title('需要開啟 Octane Server')
            window.transient(self)
            window.resizable(False, False)
            content = ttk.Frame(window, padding=18)
            content.pack(fill='both', expand=True)
            self.notice_heading(content,'需要開啟 Octane Server')
            prompt['message'] = DisplayVar(value=f"任務：{task['name']}\nOctane Server 尚未開啟，請先開啟才能渲染。")
            ttk.Label(content, textvariable=prompt['message'], wraplength=420).pack(anchor='w')
            prompt['countdown'] = DisplayVar(value='30 秒內未選擇，將略過此任務。')
            ttk.Label(content, textvariable=prompt['countdown']).pack(anchor='w', pady=12)
            buttons = ttk.Frame(content)
            buttons.pack(anchor='e')
            ttk.Button(buttons, text='取消', command=self.cancel_octane_prompt).pack(side='left', padx=5)
            prompt['open_button'] = ttk.Button(buttons, text='開啟 Octane Server', style='Primary.TButton',command=self.open_prompt_octane)
            prompt['open_button'].pack(side='left')
            window.protocol('WM_DELETE_WINDOW', self.cancel_octane_prompt)
            window.bind('<Escape>', lambda event: self.cancel_octane_prompt())
            # No grab or wait_window: the scheduler and other windows remain responsive.
            self.show_centered(window)
        except Exception:
            self.close_octane_prompt()
            raise

    def update_octane_prompt(self):
        prompt = self.__dict__.get('octane_prompt')
        if not prompt:
            return
        task = next((t for t in self.tasks if t['id'] == prompt['task_id']), None)
        if (not task or task.get('skipped') or not task.get('use_octane')
                or task['status'] not in {'等待中', '等待重試'}):
            self.close_octane_prompt()
        elif not prompt.get('launching'):
            remaining = max(0, math.ceil(prompt['deadline']-time.monotonic()))
            if remaining == 0:
                self.cancel_octane_prompt()
            else:
                prompt['countdown'].set(f'{remaining} 秒內未選擇，將略過此任務。')

    def octane_readiness(self):
        key = self.octane_server.get().strip()
        probe = self.__dict__.get('octane_probe')
        if probe and probe[0] == key:
            _, result, _ = probe
            try:
                checked_at, reason = result.get_nowait()
            except queue.Empty:
                pass
            else:
                self.octane_probe = (key, result, (checked_at, reason))
            checked = self.octane_probe[2]
            if checked is None:
                return None
            if time.monotonic() - checked[0] < 3:
                return checked[1]
        result = queue.Queue(maxsize=1)
        self.octane_probe = (key, result, None)

        def check():
            try:
                reason = octane_preflight(key)
            except (OSError, subprocess.SubprocessError, ValueError):
                reason = '無法檢查 OctaneServer'
            result.put((time.monotonic(), reason))

        try:
            threading.Thread(target=check, daemon=True, name='octane-preflight').start()
        except RuntimeError:
            self.octane_probe = (key, result, (time.monotonic(), '無法檢查 OctaneServer'))
            return '無法檢查 OctaneServer'
        return None

    def start_octane_recovery(self, task):
        if self.current or self.__dict__.get('octane_recovery_pending'):
            return
        if not self.renderer_priority():
            self.summary.set('等待輔助程序退出後恢復 OctaneServer。')
            return
        token = uuid.uuid4().hex
        task['octane_recovery_token'] = token
        task['note'] = stamp()+'｜正在恢復 OctaneServer；不開啟第二個 Blender。'
        self.octane_recovery_pending = dict(task_id=task['id'], token=token)
        server, blender = self.octane_server.get().strip(), self.blender.get().strip()

        def recover():
            try:
                process, message = restart_octane_server(server, blender)
                result = (True, process, message)
            except Exception as exc:
                result = (False, None, str(exc), isinstance(exc, PermanentRecoveryError))
            self.events.put(('octane_recovery', token, result))

        try:
            threading.Thread(target=recover, daemon=True, name='octane-recovery').start()
        except RuntimeError as exc:
            self.events.put(('octane_recovery', token, (False, None, str(exc))))
        self.runtime_save()

    def start_octane_verify(self, task):
        if self.current or self.__dict__.get('octane_verify_pending') or self.__dict__.get('octane_recovery_pending'):
            return
        self.octane_verify_pending = task['id']
        server = self.octane_server.get().strip()

        def check():
            try:
                state = octane_server_state(server, probes=2)
            except Exception:
                state = 'ok'  # cannot tell: never restart on a guess
            self.events.put(('octane_verify', task['id'], state))
        try:
            threading.Thread(target=check, daemon=True, name='octane-verify').start()
        except RuntimeError:
            self.octane_verify_pending = None

    def finish_octane_verify(self, task_id, state):
        self.octane_verify_pending = None
        task = next((t for t in self.tasks if t['id'] == task_id), None)
        if not task or not task.pop('octane_verify_needed', None) or task.get('status') != '等待重試':
            return
        if state == 'ok':
            if task.get('attempts', 0) >= task.get('attempt_limit', self.max_attempts()):
                task.update(status='失敗', note=f"已達 {task.get('attempt_limit')} 次嘗試上限；Server 正常。\n"+task.get('note', ''))
            else:
                task['retry_at'] = 0
        else:
            self.watch_log(f"Blender 異常退出且 Server 無回應（{state}），排程重啟。")
            self.server_down_retry(task, f'Blender 異常退出且 OctaneServer 無回應（{state}）。', delay=5)
        self.runtime_save()
        self.optional('清單顯示', self.refresh)

    def server_down_retry(self, task, reason, delay=None):
        """Server-caused failure: refund the attempt, restart Server, bounded separately."""
        failures = task.get('octane_server_failures', 0)+1
        task['octane_server_failures'] = failures
        task['attempts'] = max(0, task.get('attempts', 1)-1)
        if failures > OCTANE_SERVER_FAILURE_LIMIT:
            task.update(status='失敗', note=f'Server 已連續失聯 {failures-1} 次，停止重試。\n'+reason)
            task.pop('octane_restart_needed', None)
            return
        delay = min(300, 30*2**min(failures-1, 4)) if delay is None else delay
        task.update(status='等待重試', resume=True, stall_retry=True, octane_restart_needed=True,
                    retry_at=time.time()+delay,
                    note=f'{stamp()}｜Octane Server 失聯（{failures}/{OCTANE_SERVER_FAILURE_LIMIT}），{delay} 秒後重啟 Server；此次不計入嘗試次數。\n'+reason)

    def finish_octane_recovery(self, token, ok, process, message, permanent=False):
        pending = self.__dict__.get('octane_recovery_pending')
        if not pending or pending['token'] != token:
            return
        self.octane_recovery_pending = None
        self.octane_probe = None
        if process is not None:
            self.octane_server_process = process
        task = next((t for t in self.tasks if t['id'] == pending['task_id']
                     and t.get('octane_recovery_token') == token), None)
        if task:
            history = task.setdefault('octane_recovery_history', [])
            history.append(stamp()+'｜'+message)
            task['octane_recovery_history'] = history[-10:]
            task['note'] = history[-1]
            self.watch_log(f"Server 重啟{'成功' if ok else '失敗'}：{message}")
            if ok:
                task.pop('octane_restart_needed', None)
                task.pop('octane_recovery_failures', None)
            if task['status'] in {'等待重試', '等待中'}:
                if ok:
                    task.update(status='等待重試', stall_retry=True)
                    task['retry_at'] = time.time()+5
                else:
                    failures = task.get('octane_recovery_failures', 0)+1
                    task['octane_recovery_failures'] = failures
                    if permanent or failures >= OCTANE_RECOVERY_RETRIES:
                        task.update(status='失敗', resume=True)
                        task.pop('octane_restart_needed', None)
                    else:  # bounded exponential backoff; Server stays flagged for restart
                        delay = min(300, 30*2**min(failures-1, 4))
                        task.update(status='等待重試', resume=True, stall_retry=True, retry_at=time.time()+delay)
                        task['note'] += f'\n將於 {delay} 秒後再次嘗試重啟（{failures}/{OCTANE_RECOVERY_RETRIES}）。'
        self.status.set(message)
        self.runtime_save()
        self.optional('清單顯示', self.refresh)

    def pick_exe(self):
        p = filedialog.askopenfilename(parent=self, title='選擇平常使用的 Blender 執行檔')
        if p:
            self.use_blender(p)

    def selected(self):
        if self.__dict__.get('_peer_target'):return self._peer_target
        sel = self.tree.selection()
        return next((t for t in self.tasks if sel and t['id'] == sel[0]), None)

    def export_tasks(self, all_tasks=False):
        tasks = list(self.tasks) if all_tasks else self.selected_tasks()
        if not tasks:
            self.status.set('沒有可匯出的任務；請先新增或選取任務。')
            return
        payload = task_file_payload(tasks)
        target = filedialog.asksaveasfilename(parent=self, title='匯出任務設定檔',
                   defaultextension='.json', initialfile='Blender_Queue.json' if all_tasks else 'Blender_Task.json',
                   filetypes=[('任務設定檔', '*.json')])
        if not target:
            return
        try:
            save_json(Path(target), payload)
            self.status.set(f'已匯出 {len(tasks)} 項任務設定：{target}')
        except OSError as exc:
            self.ui_message('showerror', '匯出失敗', str(exc), parent=self)

    def import_tasks(self):
        source = filedialog.askopenfilename(parent=self, title='匯入單一任務或整份任務清單',
                    filetypes=[('任務設定檔', '*.json')])
        if not source:
            return
        try:
            payload = json.loads(Path(source).read_text(encoding='utf-8-sig'))
            imported = tasks_from_payload(payload)
            # Validate every item before appending anything. Current tasks,
            # queue state and this machine's preferences remain untouched.
            if not self.run_command('匯入設定檔', lambda: self.tasks.extend(imported)): return
            self.status.set(f'已匯入 {len(imported)} 項新任務至清單最後。請確認此電腦的專案／輸出路徑；Blender 路徑沿用本機設定。')
        except (OSError, ValueError, TypeError) as exc:
            self.ui_message('showerror', '匯入失敗', str(exc), parent=self)

    def refresh(self):
        # Update existing rows in place: rebuilding the list resets its scroll
        # position on every completed frame, making the scrollbar appear stuck.
        rows = []
        for t in self.tasks + self.__dict__.get('remote_cards',[]):
            completed = t.get('status') == '完成'
            skipped = t.get('skipped') is True
            state = self.task_status(t)
            options = dict(tags=('skipped',) if skipped else (), image='', text='', values=(t['name'], f"{t['start']}–{t['end']}",
                state, self.octane_checkmark(t), f"{t.get('attempts', 0)}/{t.get('attempt_limit', self.max_attempts())}", f"{t.get('count', 0)}/{t['end']-t['start']+1}", *render_info.labels(t), t.get('started', ''),
                t.get('ended', ''), t['output']))
            rows.append((t['id'], completed, options))
        self.update_task_table(self.tree, rows, 'local')
        if 'dashboard' in self.__dict__:
            self.dashboard.refresh()
        self.update_action_state()

    def thumbnail(self, task, available=False):
        if task.get('remote'): return self.__dict__.get('remote_images',{}).get(task['id'])
        path = task.get('thumbnail')
        if not path:return None
        if task.get('remote'): return self.__dict__.get('remote_images',{}).get(task['id'])
        if (self.current or self.armed) and not available:return self.thumbnails.get(path)
        width = 160
        sizes = self.__dict__.setdefault('local_preview_sizes', {})
        if path in self.thumbnails and sizes.get(path) == width:
            return self.thumbnails[path]
        sources = self.__dict__.setdefault('thumbnail_sources', {})
        try:
            if path not in sources:
                image = tk.PhotoImage(file=path)
                factor = max(1, image.width() // PREVIEW_WIDTH, image.height() // PREVIEW_HEIGHT)
                sources[path] = image if factor == 1 else image.subsample(factor, factor)
            image = sources[path]
            self.thumbnails[path] = self.fit_thumbnail(image, width, round(width * 2 / 3))
            sizes[path] = width
        except (tk.TclError, OSError, ValueError):
            return None
        return self.thumbnails[path]

    def ensure_aux_state(self):
        defaults={'preview_deferred':{},'preview_finished':set(),'preview_active':False,'preview_proc':None,
                  'preview_cancel':threading.Event(),'process_gate':threading.Lock(),'range_inspecting':False,'range_proc':None,'range_cancel':threading.Event()}
        for key,value in defaults.items():
            if key not in self.__dict__:setattr(self,key,value)

    def capture_thumbnail(self, task, source):
        """Copy written PNGs independently. Other formats use the idle converter."""
        self.ensure_aux_state()
        destination=task.get('thumbnail')
        if not destination or destination in self.preview_finished or task['id'] in self.preview_pending:
            return
        if Path(source).suffix.lower() in ('.png','.jpg','.jpeg','.webp'):
            self.preview_pending.add(task['id'])
            task_id = task['id']

            def copy_preview():
                target = Path(destination)
                temporary = target.with_suffix('.preview.png')
                try:
                    if not target.is_file():
                        target.parent.mkdir(parents=True, exist_ok=True)
                        from PIL import Image
                        with Image.open(source) as picture:
                            picture.thumbnail((320,220))
                            picture.convert('RGB').save(temporary,format='PNG')
                        temporary.replace(target)
                    self.events.put(('thumbnail', task_id, destination))
                except Exception as exc:
                    self.events.put(('thumbnail_error', task_id, str(exc)))
                finally:
                    try:
                        temporary.unlink(missing_ok=True)
                    except OSError:
                        pass

            try:
                threading.Thread(target=copy_preview, daemon=True, name='png-preview-copy').start()
            except RuntimeError:
                self.preview_pending.discard(task_id)
                raise
            return
        if self.current or self.armed or self.range_inspecting or self.preview_active or self.__dict__.get('octane_recovery_pending'):
            self.preview_deferred.setdefault(task['id'],(task,source))
            return
        if task['id'] in self.preview_pending:return
        self.preview_pending.add(task['id']);self.preview_active=True
        cancel=threading.Event();self.preview_cancel=cancel
        task_id=task['id'];executable=self.blender.get().strip()
        def capture():
            temporary=Path(destination).with_suffix('.preview.png');proc=None
            try:
                if Path(destination).is_file():
                    self.events.put(('thumbnail',task_id,destination));return
                temporary.parent.mkdir(parents=True,exist_ok=True)
                config=dict(mode='thumbnail',source=source,thumbnail=str(temporary))
                cmd=[executable,'-b','--factory-startup','--disable-autoexec','--python-exit-code','10',
                     '-P',str(worker_script()),'--',json.dumps(config,ensure_ascii=True)]
                with self.process_gate:
                    if cancel.is_set() or self.current or self.armed or self.range_inspecting or self.__dict__.get('octane_recovery_pending'):
                        raise RuntimeError('縮圖讓位給渲染，稍後再做。')
                    proc=subprocess.Popen(cmd,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                        creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
                    self.preview_proc=proc
                try:code=proc.wait(timeout=120)
                except subprocess.TimeoutExpired:
                    proc.kill();proc.wait();raise RuntimeError('縮圖逾時，已放棄此預覽。')
                if code:raise RuntimeError('縮圖輔助程序未成功，不影響渲染。')
                if cancel.is_set():raise RuntimeError('縮圖讓位給渲染，稍後再做。')
                temporary.replace(destination)
                self.events.put(('thumbnail',task_id,destination))
            except Exception as exc:
                if cancel.is_set():self.preview_deferred.setdefault(task_id,(task,source))
                self.events.put(('thumbnail_error',task_id,str(exc)))
            finally:
                try:temporary.unlink(missing_ok=True)
                except Exception:pass
                with self.process_gate:
                    if self.preview_proc is proc:self.preview_proc=None
                    self.preview_active=False
        try:threading.Thread(target=capture,daemon=True).start()
        except Exception:
            self.preview_active=False;self.preview_pending.discard(task_id)
            raise

    def idle_thumbnails(self):
        self.ensure_aux_state()
        if self.current or self.armed or self.range_inspecting or self.preview_active or self.__dict__.get('octane_recovery_pending'):return
        if self.preview_deferred:
            key=next(iter(self.preview_deferred));task,source=self.preview_deferred.pop(key)
            if any(t['id']==key for t in self.tasks):self.capture_thumbnail(task,source)
            return

    def renderer_priority(self):
        if self.__dict__.get('octane_recovery_pending'):
            return False
        self.ensure_aux_state()
        with self.process_gate:
            self.preview_cancel.set()
            proc=self.preview_proc
            if proc and proc.poll() is None:
                try:proc.kill()  # This handle can ONLY be the factory preview process.
                except Exception as exc:self.aux_warning('縮圖輔助程序關閉',exc)
                return False
            if self.range_inspecting:
                self.range_cancel.set()
                proc=self.range_proc
                if proc and proc.poll() is None:
                    try:proc.kill()  # Inspection only; never the render handle.
                    except Exception as exc:self.aux_warning('幀範圍輔助程序關閉',exc)
                return False
            return True

    def inspect_render_settings(self, task):
        dialog = self.themed_dialog()
        dialog.title('渲染設定檢查')
        dialog.transient(self)
        frame = ttk.Frame(dialog, padding=16)
        frame.pack(fill='both', expand=True)
        ttk.Label(frame, text=task.get('name', ''), wraplength=550, localize=False).pack(anchor='w')
        status = DisplayVar(value='等待讀取…')
        ttk.Label(frame, textvariable=status, wraplength=550).pack(anchor='w', pady=(4, 8))
        style = ttk.Style(self)
        body = tk.Text(frame, width=72, height=15, wrap='word', relief='flat',
                       background=style.lookup('TEntry', 'fieldbackground'),
                       foreground=style.lookup('TLabel', 'foreground'), state='disabled')
        body.pack(fill='both', expand=True)
        cancel = None
        result = queue.Queue(maxsize=1)
        in_flight = False

        def close_dialog():
            if cancel is not None:
                with self.process_gate:
                    cancel.set()
                    proc = self.range_proc if self.range_cancel is cancel else None
                    if proc is not None and proc.poll() is None:
                        try:
                            proc.kill()
                        except OSError:
                            pass
            dialog.destroy()

        def display(message, data=None):
            status.set(message)
            if data:
                body.configure(state='normal')
                body.delete('1.0', 'end')
                body.insert('1.0', format_render_settings(data))
                body.configure(state='disabled')

        def poll():
            nonlocal in_flight, cancel
            if not dialog.winfo_exists():
                return
            if in_flight:
                try:
                    data = result.get_nowait()
                except queue.Empty:
                    dialog.after(200, poll)
                    return
                in_flight = False
                if isinstance(data, InspectionDeferred):
                    dialog.after(250, poll)
                elif isinstance(data, Exception):
                    display(str(data))
                else:
                    display('本次重新讀取的 .blend 設定。下方影格與輸出路徑為檔案原始設定。', data)
                return
            active = self.current or {}
            if active.get('id') == task['id']:
                data = self.__dict__.get('active_render_settings')
                if data:
                    display('本次渲染程序回報的設定。', data)
                    return
                display('等待本次渲染程序回報設定。')
                dialog.after(250, poll)
                return
            waiting = self.armed and any(row.get('status') in {'等待中','等待重試'} for row in queue_candidates(self.tasks))
            if active or self.current or waiting or self.range_inspecting or self.preview_active or self.__dict__.get('octane_recovery_pending'):
                display('等待渲染或輔助工作結束，再讀取 .blend。')
                dialog.after(300, poll)
                return
            executable = self.blender.get().strip()
            if not executable:
                display('請先在本機選擇 Blender 執行檔。')
                return
            self.ensure_aux_state()
            cancel = self.range_cancel = threading.Event()
            self.range_inspecting = in_flight = True

            def inspect():
                try:
                    data = read_blend_data(executable, task['blend'],
                                           {'mode':'render_settings','use_octane': task.get('use_octane') is True},
                                           'render_settings', cancel, self.process_gate,
                                           lambda process: setattr(self, 'range_proc', process))
                except Exception as exc:
                    data = exc
                finally:
                    with self.process_gate:
                        self.range_proc = None
                        self.range_inspecting = False
                result.put(data)

            try:
                threading.Thread(target=inspect, daemon=True, name='render-settings-reader').start()
            except RuntimeError as exc:
                self.range_inspecting = in_flight = False
                display(str(exc))
                return
            display('正在讀取 .blend 設定…')
            dialog.after(200, poll)

        ttk.Button(frame, text='關閉', command=close_dialog).pack(anchor='e', pady=(8, 0))
        dialog.protocol('WM_DELETE_WINDOW', close_dialog)
        dialog.bind('<Escape>', lambda event: close_dialog())
        self.show_centered(dialog)
        dialog.after_idle(poll)

    def detail(self, event=None):
        self.dashboard.draw_board()
        self.update_action_state()
        t = self.selected()
        if t:
            note = t.get('note', '')
            self.status.set(f"{t['name']}｜{t['blend']}" + ('｜' + note if note else ''))

    def dialog(self, task=None, initial=None, on_commit=None):
        win = self.themed_dialog()
        win.title('編輯任務' if task else ('複製渲染任務' if initial and 'drop_lane' not in initial else '新增渲染任務'))
        win.transient(self)
        def later(delay,callback):
            def run():
                try:
                    if win.winfo_exists():callback()
                except tk.TclError:pass
            return self.after(delay,run)
        frame = ttk.Frame(win, padding=20)
        frame.pack(fill='both', expand=True)
        source = task or initial
        values = {k: tk.StringVar(value=str(source.get(k, '')) if source else default)
                  for k, default in [('name', ''), ('blend', ''), ('start', ''), ('end', ''), ('output', '')]}
        if source:
            for key in ('start', 'end'):
                if source.get('inherit_' + key):
                    values[key].set('')
        original_fields={k:v.get().strip() for k,v in values.items() if k!='name'}
        def browse(key, button):
            button.configure(state='disabled')
            result = queue.Queue(maxsize=1)
            value = values[key].get()

            def locate():
                try:
                    options = (blend_picker_options(value) if key == 'blend'
                               else {'initialdir': output_picker_directory(value)})
                except (OSError, ValueError, RuntimeError):
                    options = {}
                result.put(options)

            def open_picker():
                try:
                    options = result.get_nowait()
                except queue.Empty:
                    later(100, open_picker)
                    return
                try:
                    if key == 'blend':
                        path = filedialog.askopenfilename(parent=win, filetypes=[('Blender', '*.blend')], **options)
                    else:
                        path = filedialog.askdirectory(parent=win, mustexist=False, **options)
                    if path:
                        values[key].set(path)
                        if key == 'blend' and not values['name'].get():
                            values['name'].set(Path(path).stem)
                finally:
                    button.configure(state='normal')

            try:
                threading.Thread(target=locate, daemon=True).start()
            except RuntimeError:
                button.configure(state='normal')
                raise
            later(0, open_picker)

        for row, (key, label) in enumerate([('name', '任務名稱'), ('blend', '.blend 檔案'),
                                           ('start', '起始幀'), ('end', '結束幀（包含）'), ('output', '輸出資料夾')]):
            ttk.Label(frame, text=label).grid(row=row, column=0, sticky='w', pady=8, padx=(0, 12))
            ttk.Entry(frame, textvariable=values[key], width=65).grid(row=row, column=1, sticky='ew')
            if key in {'blend', 'output'}:
                button = ttk.Button(frame, text='選擇…')
                button.configure(command=lambda k=key, b=button: browse(k, b))
                button.grid(row=row, column=2, padx=8)
        use_octane = tk.BooleanVar(master=win, value=bool(source and source.get('use_octane') is True))
        ttk.Checkbutton(frame, text='使用 Octane', variable=use_octane).grid(row=7, column=0, columnspan=2, sticky='w')
        ttk.Label(frame, text='起始／結束幀各自留空＝儲存任務時讀取 .blend 對應設定。\n圖片序列使用 frame_#### 命名；請先儲存 .blend。再次執行可選擇續算。').grid(row=5, column=0, columnspan=3, sticky='w', pady=12)
        pending = queue.Queue()
        read_status = DisplayVar()
        ttk.Label(frame, textvariable=read_status).grid(row=6, column=0, columnspan=2, sticky='w')
        def commit(data):
            if data['end'] < data['start']:
                raise ValueError('結束幀不可小於起始幀。')
            data['name'] = data['name'] or Path(data['blend']).stem
            if on_commit:
                on_commit(data)
                win.destroy()
                return
            data.update(id=task['id'] if task else uuid.uuid4().hex,
                        status='等待中', count=0, started='', ended='', note='')
            def apply():
                if task:
                    for key in ('peer_job', 'peer_session', 'category'):
                        if key in task: data[key] = task[key]
                    data['skipped'] = task.get('skipped') is True
                    task.clear()
                    task.update(data)
                else:
                    if initial and initial.get('drop_lane') == 2: data['skipped'] = True
                    self.tasks.append(data)
            if task and not self.mutation_ok(task): return
            if not self.run_command('編輯' if task else '新增任務', apply): return
            win.destroy()
        def poll_range(data):
            if not win.winfo_exists():
                return
            try:
                result = pending.get_nowait()
            except queue.Empty:
                later(100, lambda: poll_range(data))
                return
            try:
                if isinstance(result,tuple) and result and result[0]=='deferred':
                    read_status.set('先執行渲染工作，佇列閒置後再讀取幀範圍。')
                    later(250,result[1]);return
                if isinstance(result, Exception):
                    raise result
                data['start'] = result[0] if data['inherit_start'] else data['start']
                data['end'] = result[1] if data['inherit_end'] else data['end']
                commit(data)
            except Exception as exc:
                save_button.configure(state='normal')
                read_status.set('讀取失敗；可修改後再試。')
                self.ui_message('showerror', '無法讀取幀範圍', str(exc), parent=win)
        def confirm():
            try:
                data = {k: v.get().strip() for k, v in values.items()}
                data['use_octane'] = use_octane.get()
                if (task and not on_commit and all(data[k]==v for k,v in original_fields.items())
                        and data['use_octane']==bool(task.get('use_octane'))):
                    if not self.mutation_ok(task): return
                    if not self.run_command('編輯', lambda: task.update(name=data['name'] or Path(task['blend']).stem)): return
                    win.destroy()
                    return
                for key in ('start', 'end'):
                    data['inherit_' + key] = not data[key]
                    data[key] = int(data[key]) if data[key] else None
                if not Path(data['blend']).is_file() or Path(data['blend']).suffix.lower() != '.blend':
                    raise ValueError('請選擇存在的 .blend 檔案。')
                if not data['output'] or not Path(data['output']).is_absolute():
                    raise ValueError('請選擇完整的輸出資料夾路徑。')
                if Path(data['output']).exists() and not Path(data['output']).is_dir():
                    raise ValueError('輸出路徑必須是資料夾。')
                if data['inherit_start'] or data['inherit_end']:
                    executable = self.blender.get().strip()
                    if not Path(executable).is_file():
                        raise ValueError('留空幀範圍時，請先在主視窗選擇 Blender 執行檔。')
                    save_button.configure(state='disabled')
                    read_status.set('等待讀取幀範圍…')
                    def inspect():
                        try:
                            pending.put(read_blend_range(executable,data['blend'],cancel=self.range_cancel,slot=self.process_gate,on_started=lambda p:setattr(self,'range_proc',p)))
                        except InspectionDeferred:pending.put(('deferred',start_when_safe))
                        except Exception as exc:pending.put(exc)
                        finally:
                            with self.process_gate:self.range_proc=None;self.range_inspecting=False
                    def start_when_safe():
                        if not win.winfo_exists():return
                        self.ensure_aux_state()
                        # A factory-startup reader has its own process handle and never renders.
                        if self.range_inspecting or not self.renderer_priority():
                            later(250,start_when_safe);return
                        with self.process_gate:
                            if self.preview_proc and self.preview_proc.poll() is None:
                                later(100,start_when_safe);return
                            self.range_inspecting=True
                            self.range_cancel=threading.Event()
                        try:threading.Thread(target=inspect,daemon=True).start()
                        except Exception as exc:
                            self.range_inspecting=False;pending.put(exc)
                        read_status.set('正在以原廠設定讀取幀範圍，不載入使用者外掛…')
                        later(100,lambda:poll_range(data))
                    later(0,start_when_safe)
                else:
                    commit(data)
            except (ValueError, OSError) as exc:
                self.ui_message('showerror', '設定有誤', str(exc), parent=win)
        save_button = ttk.Button(frame, text='儲存任務', style='Primary.TButton', command=confirm)
        save_button.grid(row=6, column=2, sticky='e')
        self.show_centered(win)
        win.grab_set()
        win.wait_window()

    def mutation_ok(self, task):
        if task and self.current and self.current['id'] == task['id']:
            self.status.set('此任務正在渲染，暫時無法編輯或移除；其他任務可以正常操作。')
            return False
        return True

    def add(self):
        # Tk's modal wait keeps the event loop (and render monitoring) running.
        self.adding_task = True
        try:
            self.dialog()
        finally:
            self.adding_task = False

    def edit(self):
        task = self.selected()
        if len(self.selected_tasks()) > 1:
            self.batch_edit()
            return
        if task and self.mutation_ok(task):
            # Reserve only this draft's row. Other pending jobs can still run.
            self.editing_ids.add(task['id'])
            try:
                self.dialog(task)
            finally:
                self.editing_ids.discard(task['id'])

    def duplicate(self):
        jobs = self.selected_tasks()
        if len(jobs) > 1:
            copies = tasks_from_payload(task_file_payload(jobs))
            for t in copies: t['name'] += ' 複本'
            self.run_command('複製', lambda: self.tasks.extend(copies))
            return
        source = self.selected()
        if source:
            draft = dict(source, name=source['name']+' 複本')
            self.adding_task = True
            try:
                # Insert only after saving, so a draft cannot start rendering.
                self.dialog(initial=draft)
            finally:
                self.adding_task = False

    def move(self, delta):
        jobs = self.selected_tasks()
        ids = {t['id'] for t in jobs}
        def apply():
            indices = range(1, len(self.tasks)) if delta < 0 else range(len(self.tasks)-2, -1, -1)
            for i in indices:
                j = i + (-1 if delta < 0 else 1)
                if self.tasks[i]['id'] in ids and self.tasks[j]['id'] not in ids:
                    self.tasks[i], self.tasks[j] = self.tasks[j], self.tasks[i]
        if jobs: self.run_command('調整任務順序', apply, ids)

    def remove(self):
        jobs = self.selected_tasks()
        ids = {t['id'] for t in jobs}
        if jobs: self.run_command('移除任務', lambda: self.tasks.__setitem__(slice(None),
                                  [t for t in self.tasks if t['id'] not in ids]), ids)

    def toggle_skip(self):
        jobs = self.selected_tasks()
        if not jobs: return
        skipped = not all(t.get('skipped') is True for t in jobs)
        def apply():
            for t in jobs: set_task_skipped(t, self.current, skipped)
        self.run_command('略過／恢復', apply, [t['id'] for t in jobs])

    def reset(self):
        self.queue_selected()

    def restart_selected(self):
        self.queue_selected(restart=True)

    def queue_selected(self, restart=False):
        t = self.selected()
        if not t:
            return
        if self.current and self.current['id'] == t['id']:
            self.status.set('這項任務正在渲染；重新排入其他任務不會影響它。')
            return
        local_resume=not restart and not self.__dict__.get('_peer_target')
        idle=local_resume and not self.current and not self.armed
        if idle:
            try:self.validate_queue()
            except ValueError as exc:
                self.ui_message('showerror','無法開始',str(exc),parent=self)
                return
        previous=dict(t)
        for key in ('cancel_requested','octane_wait','octane_restart_needed','octane_verify_needed','stall_retry'):
            t.pop(key,None)
        t.update(status='等待中', skipped=False, resume=not restart,
                 attempts=0, retry_at=0,
                 note='輪到此任務時從原始起始幀重算。' if restart else '輪到此任務時自動續算未完成影格。')
        t['restart_confirmed']=False
        t.pop('overwrite_scope',None)
        t['rescan_outputs']=not restart
        if restart:
            t.update(completed={}, count=0, run_start=t['start'])
        if not self.save():
            t.clear()
            t.update(previous)
            return
        if idle:
            self.resume_first=t['id']
            self.due=dt.datetime.now()
            self.armed=True
            self.user_paused=False
        self.refresh()
        self.status.set(f"{t['name']} 已設為等待中；" + ('將從頭重算。' if restart else '將自動續算。'))

    def choose_resume(self, task, first, count):
        result = [None]
        win = self.themed_dialog()
        win.title('繼續渲染或重新開始')
        win.transient(self)
        panel = ttk.Frame(win, padding=22)
        panel.pack(fill='both', expand=True)
        self.notice_heading(panel,'繼續渲染或重新開始')
        remaining = '驗證既有輸出並補幀'
        ttk.Label(panel, text=task['name'], localize=False, font=(self.faces[1],-18)).pack(anchor='w')
        ttk.Label(panel, text=f"原始範圍：{task['start']}～{task['end']}\n已確認輸出：{count} 幀\n繼續：{remaining}\n重新開始：從第 {task['start']} 幀重算，遇到同名輸出時選擇覆蓋或新資料夾。", justify='left').pack(anchor='w', pady=15)
        buttons = ttk.Frame(panel)
        buttons.pack(fill='x')
        def select(value):
            result[0] = value
            win.destroy()
        for label, value in [('繼續渲染', 'resume'), ('重新開始', 'restart'), ('取消', None)]:
            ttk.Button(buttons, text=label,style='Primary.TButton' if value=='resume' else 'Danger.TButton' if value=='restart' else 'Flat.TButton', command=lambda v=value: select(v)).pack(side='left', padx=(0, 8))
        win.protocol('WM_DELETE_WINDOW', lambda: select(None))
        self.show_centered(win)
        win.grab_set()
        win.wait_window()
        return result[0]

    def prepare_requeue(self, task):
        records = completed_outputs(task)
        first = next_unfinished(task, records)
        interactive = bool(task.get('started') or records or task.get('count'))
        choice = self.choose_resume(task, first, len(records)) if interactive else 'restart'
        if choice is None:
            return False
        if choice == 'restart':
            records = {}
            first = task['start']
        task.update(completed=records, count=len(records), run_start=first,
                    resume=choice == 'resume', ended='', note='', attempts=0, retry_at=0)
        task['restart_confirmed']=False
        task.pop('overwrite_scope',None)
        task['rescan_outputs']=choice=='resume'
        task['status'] = '等待中'
        self.save()
        return True

    def validate_queue(self):
        if not self.has_renderer_path():
            raise ValueError('請先選擇 Blender 執行檔。')
        if not math.isfinite(float(self.stall.get())) or float(self.stall.get()) <= 0:
            raise ValueError('提示分鐘數必須大於 0。')
        if int(self.attempt_limit.get()) < 1:
            raise ValueError('最多嘗試次數必須是大於 0 的整數。')

    def start(self):
        if self.current:
            return
        self.resume_first=None
        self.octane_probe = None
        try:
            self.validate_queue()
            scheduled = ''  # A manual local start always runs immediately.
            self.due = dt.datetime.strptime(scheduled, '%Y-%m-%d %H:%M') if scheduled else dt.datetime.now()
            for task in queue_candidates(self.tasks):
                if task['status'] == '等待重試':
                    task.update(status='等待中', resume=True, attempts=0, retry_at=0)
                if task['status'] in {'已停止', '已暫停', '中斷', '失敗'}:
                    if not self.prepare_requeue(task):
                        self.refresh()
                        return
            if not any(t['status'] == '等待中' for t in queue_candidates(self.tasks)):
                self.refresh()
                self.summary.set('沒有等待中的任務；已完成任務可按「重新排入／續算」。')
                return
            self.armed = True
            self.user_paused = False
            self.save()
            self.status.set('佇列已啟動。')
        except ValueError as exc:
            self.ui_message('showerror', '無法開始', str(exc), parent=self)

    def pause(self):
        self.armed = False
        self.user_paused = True
        self.save()
        self.status.set('目前任務完成後暫停。' if self.current else '佇列已暫停。')
        if not self.current:
            self.summary.set('佇列已暫停；按「開始佇列」繼續。')

    def block_preflight(self, task, reason):
        task.update(status='待檢查',note=reason,ended=stamp())
        if self.fail_stop.get():
            self.armed=False
            self.user_paused=True
        self.status.set(task['name']+' — '+reason)
        self.runtime_save()
        self.optional('清單顯示',self.refresh)

    def launch(self, task):
        if not self.renderer_priority():
            self.optional('狀態顯示',self.summary.set,'正在讓縮圖／幀範圍輔助程序讓位，渲染優先。')
            return
        if self.__dict__.get('output_prompt_active'): return
        try:
            if (not task.get('resume') or task.get('rescan_outputs')) and output_policy.existing(task) and not output_policy.permitted(task):
                self.output_prompt_active=True
                was_armed=self.armed
                self.editing_ids.add(task['id'])
                try: choice=self.choose_output(task)
                finally:
                    self.output_prompt_active=False
                    self.editing_ids.discard(task['id'])
                if was_armed and not self.armed:return
                if task not in self.tasks or self.current or self.__dict__.get('_closing'): return
                if not output_policy.authorize(task,choice):
                    task.update(status='已暫停',note='已取消輸出覆蓋選擇。')
                    self.armed=False
                    self.runtime_save();self.refresh();return
                if not self.save():
                    self.armed=False
                    return
        except (OSError,ValueError) as exc:
            self.block_preflight(task,str(exc));return
        self.resume_first=None
        task.pop('cancel_requested', None)
        rescan=task.get('rescan_outputs')
        records=completed_outputs(task) if task.get('resume') and not rescan else {}
        task['run_start']=next_unfinished(task,records) if task.get('resume') else task['start']
        if task['run_start']>task['end']:
            task.update(status='完成',count=len(records));self.runtime_save();self.optional('清單顯示',self.refresh);return
        self.octane_probe = None
        task.pop('octane_connection_error', None)
        task.pop('stall_retry', None)
        task.pop('octane_server_down', None)
        task.pop('octane_verify_needed', None)
        if task.get('use_octane') is True:
            # Server was confirmed ready to start this task: clear stale labels.
            for other in self.tasks:
                if other.get('octane_wait') == 'Octane 未開啟':
                    other.pop('octane_wait', None)
        # Validate again at dispatch, including jobs added during a live render.
        try:
            preflight.inspect_paths(task)
        except (ValueError,OSError) as exc:
            self.block_preflight(task,str(exc))
            return
        task.pop('rescan_outputs',None)
        task.pop('preflight_problem',None)
        for key in ('average_seconds','eta_seconds','render_sample_count','render_sample_seconds','eta_samples','eta_frame_seconds'):
            task.pop(key,None)
        self.current=task;self.stop_requested=self.done_signal=False
        self.frames=set()
        self.frame_intervals=deque(maxlen=60)
        self.frame_sample_clock=None
        self.estimated_frame_seconds=None
        self.stall_recovery=False
        self.exit_observed_at=None
        self.verified_at=None
        self.closed_after_done=False
        self.render_eta=None
        self.active_render_settings=None
        task.pop("source_fps",None)
        task.pop("render_settings",None)
        self.render_event_key=(task['id'], uuid.uuid4().hex)
        self.launch_clock=self.last_progress=self.last_log=time.monotonic()
        self.last_activity = self.launch_clock
        self.activity_signatures = {}
        self.last_activity_text = 'Blender 程序已啟動'
        task.update(status='渲染中',count=len(records),started=stamp(),ended='',note='',
                    attempts=task.get('attempts',0)+1,attempt_limit=self.max_attempts(),completed=records)
        task['log']=str(DATA/'logs'/(dt.datetime.now().strftime('%Y%m%d_%H%M%S_%f')+'_'+task['id'][:8]+'.log'))
        if not records or not task.get('thumbnail'):task['thumbnail']=str(Path(task['log']).with_suffix('.png'))
        try:
            task['completion_token']=uuid.uuid4().hex
            task['completion_file']=str(Path(tempfile.gettempdir())/('BRQ_complete_'+task['completion_token']+'.json'))
        except Exception as exc:
            task.pop('completion_file',None);self.aux_warning('完成回報備援',exc)
        try:
            Path(task['output']).mkdir(parents=True,exist_ok=True)
            cmd=command(self.blender.get().strip(),task)
            task.pop('restart_confirmed',None)
            task.pop('overwrite_scope',None)
            env=os.environ.copy();env['PYTHONUNBUFFERED']='1'
            # Create the drainer BEFORE launching Blender: no widget or disk
            # operation can leave a running child with an undrained stdout pipe.
            handed=queue.Queue(maxsize=1)
            event_key = self.render_event_key
            def reader():
                value=handed.get()
                if value is None:return
                proc,logger=value
                drain_renderer(proc,event_key,self.events,logger)
            threading.Thread(target=reader,daemon=True,name='render-stdout-drain').start()
            try:
                self.proc=subprocess.Popen(cmd,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
                    text=True,encoding='utf-8',errors='replace',bufsize=1,env=env,
                    creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
            except Exception:
                handed.put(None);raise
            logger=None
            # Logging is optional and never opens a file on this thread.
            try:
                logger=OptionalLog(task['log'],'Started: '+stamp()+'\nCommand: '+subprocess.list2cmdline(cmd)+'\n',
                                   lambda msg:self.events.put(('aux_error',task['id'],msg)))
            except Exception as exc:self.aux_warning('日誌',exc)
            handed.put((self.proc,logger))
        except Exception as exc:
            # Only output/command/process creation errors reach the render policy.
            task.update(ended=stamp());self.failed_attempt(task,str(exc));self.proc=self.current=None
            self.optional('狀態顯示',self.summary.set,'啟動失敗：'+str(exc))
        else:
            def clear_log():
                self.live_log_buffer = deque(); self.live_log_chars = 0
                self.log.configure(state='normal');self.log.delete('1.0','end');self.log.configure(state='disabled')
            self.optional('日誌顯示',clear_log)
        self.runtime_save();self.optional('清單顯示',self.refresh)

    def stop(self, confirm=True, cancel_task=False):
        target = self.current
        if target is None and not cancel_task:
            target = next((t for t in queue_candidates(self.tasks) if t.get('status') == '等待重試'), None)
        if target is None:
            if not cancel_task:
                self.pause()
            return
        target_id = target['id']
        message = '將暫停此任務並取消後續自動重試，保留已完成影格。若 Blender 正在渲染，將停止該程序；尚未完成的影格會重算。再次開始可選擇續算，佇列也會暫停。'
        if confirm and not self.ui_message('askyesno', '暫停目前任務', message, parent=self):
            return
        # The confirmation dialog runs Tk's event loop: the target can finish
        # or enter another attempt while it is open. Never kill a different job.
        active = self.current if self.current and self.current['id'] == target_id else None
        if cancel_task:
            if not active or not self.proc:
                return
            active['cancel_requested'] = True
        else:
            self.armed = False
            self.user_paused = True
        if not active or not self.proc:
            paused = pause_waiting_retry(self.tasks, target_id)
            self.save()
            self.optional('清單顯示', self.refresh)
            self.status.set('已暫停等待重試的任務及佇列。' if paused else '佇列已暫停；目前任務若已切換，將完成後暫停。')
            self.summary.set(self.status.get())
            return
        self.stop_requested = True
        active['status'] = '停止中'
        active['resume'] = True
        # Stop the owned renderer before optional persistence/UI work.
        self.terminate_render(self.proc, target_id)
        self.runtime_save()
        self.optional('清單顯示', self.refresh)

    def terminate_render(self, proc, task_id):
        def terminate():
            try:
                if proc.poll() is not None:
                    return
                if os.name == 'nt':
                    try:
                        subprocess.run(['taskkill', '/PID', str(proc.pid), '/T', '/F'],
                                       capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW,
                                       timeout=10)
                    except (OSError, subprocess.TimeoutExpired):
                        pass
                if proc.poll() is None:
                    proc.kill()
            except OSError as exc:
                self.events.put(('log_error', task_id, str(exc)))
        threading.Thread(target=terminate, daemon=True, name='render-stop').start()

    def recover_stalled_render(self, task, reason):
        if task.pop('octane_server_down', None):
            if self.armed:
                return self.server_down_retry(task, reason, delay=5)
            task.update(status='失敗', note=reason)
            return
        attempts = task.get('attempts', 1)
        limit = task.get('attempt_limit', self.max_attempts())
        if self.armed and attempts < limit:
            task.update(status='等待重試', resume=True, stall_retry=True,
                        retry_at=time.time()+RETRY_DELAY_SECONDS, note=reason)
            if task.get('use_octane'):
                task['octane_restart_needed'] = True
                task['retry_at'] = time.time()+min(300, 30*2**min(max(0, attempts-1), 4))
        else:
            task.update(status='失敗', note=f'{reason}（嘗試 {attempts}/{limit} 次）')

    def append_log(self, text):
        # The disk logger is independent. Hidden logs require no Text redraws.
        pieces = self.__dict__.setdefault('live_log_buffer', deque())
        piece = str(text)[-4096:]
        pieces.append(piece)
        self.live_log_chars = self.__dict__.get('live_log_chars', 0)+len(piece)
        while self.live_log_chars > 200000 and pieces:
            self.live_log_chars -= len(pieces.popleft())
        window = self.__dict__.get('log_window')
        if window is not None and window.winfo_viewable() and not self.__dict__.get('log_refresh_pending'):
            self.log_refresh_pending = self.after(100, lambda: self.optional('日誌顯示', self.refresh_work_log))

    def refresh_work_log(self):
        self.log_refresh_pending = None
        bottom = self.log.yview()[1] >= .99
        position = self.log.yview()[0]
        self.log.configure(state='normal')
        self.log.delete('1.0', 'end')
        self.log.insert('end', ''.join(self.__dict__.get('live_log_buffer', ())))
        self.log.configure(state='disabled')
        if bottom: self.log.see('end')
        else: self.log.yview_moveto(position)

    def finish(self, code):
        t=self.current
        if not t:return
        expected=t['end']-t.get('run_start',t['start'])+1
        complete=self.done_signal and len(self.frames)==expected
        proof=t.get('completion_file')
        if complete and self.__dict__.get('closed_after_done'):
            code=0
            t['note']='影格已驗證，已關閉未自行退出的 Blender。'
        if code==0 and not complete and proof:
            try:
                with open(proof,encoding='utf-8') as stream:data=json.loads(stream.read(4096))
                complete=(data.get('token')==t.get('completion_token') and data.get('verified') is True
                          and data.get('count')==expected and data.get('start')==t.get('run_start',t['start']) and data.get('end')==t['end'])
            except Exception as exc:self.aux_warning('完成回報備援',exc)
        if proof:
            try:Path(proof).unlink(missing_ok=True)
            except Exception:pass
        t['status']='已取消' if t.get('cancel_requested') else ('已暫停' if self.stop_requested else ('完成' if code==0 and complete else ('結束待核對' if code==0 else '失敗')))
        t['ended']=stamp()
        if self.__dict__.get('stall_recovery') and t['status'] not in {'已取消', '已暫停', '完成'}:
            self.recover_stalled_render(t, t.get('note') or '長時間沒有完成幀與新日誌。')
        elif t['status']=='失敗' and t.get('preflight_problem'):
            t['status']='待檢查'
            if self.fail_stop.get():
                self.armed=False
                self.user_paused=True
            self.status.set(t['name']+' — '+t['note'])
        elif t['status']=='失敗':
            self.failed_attempt(t,t.get('octane_connection_error') or t.get('note') or f'Blender 程序退出碼 {code}；請查看日誌。')
        elif t['status']=='結束待核對':
            t['note']='Blender 正常退出，但進度回報未齊；請核對輸出。未把監控問題當作渲染失敗，佇列繼續。'
        elif t['status']=='完成':
            t['count']=t['end']-t['start']+1
        # Release the renderer slot BEFORE any optional UI/persistence operation.
        self.proc=self.current=None
        self.render_eta=None
        self.optional('狀態顯示',self.summary.set,f"{t['name']}：{t['status']}｜耗時 {duration(time.monotonic()-self.launch_clock)}｜結束 {t['ended']}")
        self.runtime_save();self.optional('清單顯示',self.refresh)

    def max_attempts(self):
        try:
            return max(1, int(self.attempt_limit.get()))
        except (ValueError, TypeError):
            return 5

    def failed_attempt(self, task, reason):
        attempts = task.get('attempts', 1)
        limit = task.get('attempt_limit', self.max_attempts())
        if self.fail_stop.get() or not self.armed:
            task.update(status='失敗', note=reason)
            if self.fail_stop.get():
                self.armed = False
                self.user_paused = True
        elif task.get('use_octane') is True and local_octane_connection_error(reason):
            self.server_down_retry(task, reason)
        elif task.get('use_octane') is True and not task.get('stall_retry'):
            # Any abnormal Octane exit: check the Server before deciding.
            task.update(status='等待重試', resume=True, octane_verify_needed=True,
                        retry_at=time.time()+3, note=f'第 {attempts}/{limit} 次嘗試失敗，先檢查 OctaneServer。\n'+reason)
        elif attempts >= limit:
            task.update(status='失敗', note=f'已達 {limit} 次嘗試上限。\n'+reason)
            self.status.set(f"{task['name']} 已達 {limit} 次嘗試上限。")
        else:
            task.update(status='等待重試', resume=True, retry_at=time.time()+RETRY_DELAY_SECONDS,
                        note=f'第 {attempts}/{limit} 次嘗試失敗，{RETRY_DELAY_SECONDS} 秒後從未完成影格續試。\n'+reason)

    def tick(self):
        try:self._tick_once()
        except Exception as exc:self.aux_warning('監控介面',exc)
        finally:
            try:
                if not self.__dict__.get('_closing'):self.after(250,self.tick)
            except Exception:pass

    def monitor_renderer(self):
        """Monitor before optional progress widgets, ETA, or summary work."""
        task, proc = self.current, self.proc
        if not task or proc is None:
            return
        now = time.monotonic()
        code = proc.poll()
        if code is not None:
            observed = self.__dict__.get('exit_observed_at')
            if observed is None:
                self.exit_observed_at = now
            elif now-observed >= 2:
                self.finish(code)
            return
        try:
            limit = float(self.stall.get())*60
            if not math.isfinite(limit) or limit <= 0:
                limit = 600
        except (ValueError, TypeError):
            limit = 600
        frame_idle = max(0, now-self.last_progress)
        activity_idle = max(0, now-self.__dict__.get('last_activity', self.last_log))
        if self.stop_requested or self.__dict__.get('stall_recovery'):
            return
        verified_at=self.__dict__.get('verified_at')
        if verified_at is not None and self.done_signal:
            if now-verified_at<10 or self.__dict__.get('closed_after_done'):
                return
            self.verified_at=None
            # A frame counter alone is insufficient. Require the current worker's
            # independent completion receipt and every nonempty output on disk.
            if verified_shutdown(task):
                try:
                    if proc.poll() is None:
                        proc.kill()
                        self.closed_after_done=True
                        self.status.set('影格已驗證，已關閉未自行退出的 Blender。')
                except OSError as exc:self.aux_warning('Blender',exc)
                return
        if task.get('use_octane') is True:
            self.check_octane_during_render(task, min(limit, OCTANE_QUIET_SECONDS), activity_idle, now)
        if frame_idle <= limit:
            return
        dirty = task['status'] != '疑似卡住'
        task['status'] = '疑似卡住'
        if dirty:
            self.optional('卡住提示', self.bell)
            task['watchdog'] = dict(observed_at=stamp(), threshold_seconds=limit,
                                    since_frame=round(frame_idle, 2), since_activity=round(activity_idle, 2),
                                    since_log=round(max(0, now-self.last_log), 2),
                                    last_activity=self.__dict__.get('last_activity_text', ''),
                                    action='已提示；仍有新的有效日誌，等待有效進度逾時才停止')
        if activity_idle > limit:
            diagnostic = dict(observed_at=stamp(), threshold_seconds=limit,
                              since_frame=round(frame_idle, 2), since_activity=round(activity_idle, 2),
                              since_log=round(max(0, now-self.last_log), 2),
                              last_activity=self.__dict__.get('last_activity_text', ''),
                              action='要求停止本次 Blender，退出後恢復／續試')
            task['watchdog'] = diagnostic
            task.update(status='卡住處理中', note=f'{duration(frame_idle)} 無完成幀且 {duration(activity_idle)} 無有效進度；已觸發逾時恢復。')
            # Only this attempt's owned process is stopped. Server recovery is
            # scheduled after Blender's exit has actually been observed.
            self.terminate_render(proc, task['id'])
            self.stall_recovery = True
            dirty = True
        if dirty:
            self.runtime_save()
            self.optional('清單顯示', self.refresh)

    def check_octane_during_render(self, task, quiet, activity_idle, now):
        """Probe the Server only while a render is silent; never during normal progress."""
        watch = self.__dict__.setdefault('octane_watch', {})
        key = self.__dict__.get('render_event_key')
        if watch.get('key') != key:
            watch.clear()
            watch['key'] = key
        if activity_idle < quiet or watch.get('pending') or now < watch.get('next', 0):
            return
        watch.update(pending=True, next=now+OCTANE_CHECK_INTERVAL, progress=self.last_progress, activity=self.__dict__.get('last_activity', 0))
        server = self.octane_server.get().strip()

        def probe():
            try:
                state = octane_server_state(server)
            except Exception:
                state = 'ok'
            self.events.put(('octane_watch', key, state))
        try:
            threading.Thread(target=probe, daemon=True, name='octane-watch').start()
        except RuntimeError:
            watch['pending'] = False

    def finish_octane_watch(self, state):
        task, watch = self.current, self.__dict__.get('octane_watch', {})
        watch['pending'] = False
        if state == 'ok' or not task or not self.proc or self.stop_requested or self.__dict__.get('stall_recovery'):
            return
        if self.last_progress > watch.get('progress', self.last_progress) or self.__dict__.get('last_activity', 0) > watch.get('activity', self.__dict__.get('last_activity', 0)):
            return
        reason = f'渲染無進度且 OctaneServer 無回應（{state}）；終止 Blender 並重啟 Server。'
        self.watch_log(task['name']+'：'+reason)
        task['octane_server_down'] = True
        task.update(status='卡住處理中', note=reason,
                    watchdog=dict(observed_at=stamp(), action=reason, server_state=state))
        self.terminate_render(self.proc, task['id'])
        self.stall_recovery = True
        self.runtime_save()
        self.optional('清單顯示', self.refresh)

    def record_render_activity(self, data):
        signature = render_activity_signature(data)
        if signature is None:
            return
        signatures = self.__dict__.setdefault('activity_signatures', {})
        if signature in signatures:
            return
        signatures[signature] = None
        if len(signatures) > 512:
            signatures.pop(next(iter(signatures)))
        self.last_activity = time.monotonic()
        self.last_activity_text = signature[:240]

    def _tick_once(self):
        self.__dict__.setdefault('last_activity', self.last_log)
        self.optional('Octane 提醒倒數', self.update_octane_prompt)
        dirty = False
        for _ in range(400):
            try:
                kind, task_id, data = self.events.get_nowait()
            except queue.Empty:
                break
            if kind == 'octane_recovery':
                self.finish_octane_recovery(task_id, *data)
                continue
            if kind == 'octane_verify':
                self.finish_octane_verify(task_id, data)
                continue
            if kind == 'octane_launch':
                ack = self.__dict__.get('octane_launch_pending')
                if ack and ack['request_id'] == task_id:
                    self.octane_launch_pending = None
                    self.optional('OctaneServer 啟動回報', self.finish_octane_launch, ack, *data)
                continue
            if kind=='aux_error':
                self.aux_warning('輔助功能',data)
                continue
            if kind in {'thumbnail', 'thumbnail_error'}:
                self.preview_pending.discard(task_id)
                if kind == 'thumbnail':
                    self.ensure_aux_state()
                    self.preview_finished.add(data)
                    self.preview_deferred.pop(task_id, None)
                    task = next((row for row in self.tasks if row['id'] == task_id and row.get('thumbnail') == data), None)
                    if task is not None:
                        self.optional('顯示首幀縮圖', self.thumbnail, task, available=True)
                    self.runtime_save()
                    dirty = True
                else:
                    self.status.set('縮圖無法產生（不影響渲染）：'+data[:300])
                continue
            if not self.current:
                continue
            event_key = self.__dict__.get('render_event_key')
            if isinstance(task_id, tuple):
                if task_id != event_key or task_id[0] != self.current['id']:
                    continue
            elif task_id != self.current['id']:
                continue
            if kind == 'exit':
                self.finish(data)
                continue
            if kind == 'octane_watch':
                self.finish_octane_watch(data)
                continue
            if kind in {'log_error','monitor_error'}:
                self.aux_warning('日誌／進度監控',data)
                continue
            self.last_log = time.monotonic()
            self.record_render_activity(data)
            if self.current.get('use_octane') and local_octane_connection_error(data):
                self.current['octane_connection_error'] = str(data)[-1500:]
            self.optional('日誌顯示',self.append_log,data)
            event = parse_event(data)
            if event:
                if event.get('kind') == 'frame':
                    try:
                        f = int(event['frame'])
                    except (KeyError, TypeError, ValueError):
                        continue
                    if self.current['start'] <= f <= self.current['end']:
                        fresh_frame = f not in self.frames
                        if fresh_frame:
                            render_info.record_sample(self.current,event.get('render_seconds'))
                            sample = event.get('elapsed')
                            if type(sample) not in (int, float) or not math.isfinite(sample) or sample < 0:
                                sample = time.monotonic() - self.launch_clock
                            previous = self.__dict__.get('frame_sample_clock')
                            if previous is not None and sample > previous:
                                interval = sample - previous
                                intervals = self.__dict__.setdefault('frame_intervals', deque(maxlen=60))
                                intervals.append(interval)
                                self.estimated_frame_seconds = smooth_frame_seconds(
                                    self.__dict__.get('estimated_frame_seconds'), intervals, interval)
                            self.frame_sample_clock = sample
                        self.frames.add(f)
                        if fresh_frame:
                            self.current.pop('octane_connection_error', None)
                            self.current.pop('octane_server_failures', None)
                        if event.get('path'):
                            if not isinstance(self.current.get('completed'),dict):self.current['completed']={}
                            self.current['completed'][str(f)]=event['path']
                            self.optional('縮圖排程',self.capture_thumbnail,self.current,self.current['completed'].get(str(self.current['start']),event['path']))
                        if fresh_frame:
                            self.last_progress = self.last_activity = time.monotonic()
                            self.activity_signatures = {}
                            self.last_activity_text = f'完成影格 {f}'
                        self.current['count'] = max(len(self.current.get('completed', {})),len(self.frames))
                        if fresh_frame and not self.stop_requested and not self.__dict__.get('stall_recovery'):
                            self.current['status'] = '渲染中'
                        self.runtime_save()
                        dirty = True
                elif event.get('kind') == 'scan':
                    self.last_progress=self.last_activity=time.monotonic()
                elif event.get('kind') == 'preserved':
                    for f,path in event['frames']:
                        if self.current['start']<=f<=self.current['end']:
                            self.frames.add(f)
                            self.current['completed'][str(f)]=path
                            if f==self.current['start']:
                                self.optional('縮圖排程',self.capture_thumbnail,self.current,path)
                    self.current['count']=len(self.current['completed'])
                    self.last_progress=self.last_activity=time.monotonic()
                    dirty=True
                elif event.get('kind') == 'backup':
                    self.current['backup_path']=event['path']
                    self.current['note']=tr('原輸出備份')+' '+event['path']
                elif event.get('kind') == 'render_settings':
                    if self.__dict__.get('active_render_settings') is None:
                        self.last_activity = time.monotonic()
                        self.last_activity_text = '已取得本次渲染設定'
                    self.active_render_settings = event
                    if event.get('fps'):
                        self.current['source_fps']=event['fps']
                    if self.current.get("peer_job"):self.current["render_settings"]=event
                elif event.get('kind') == 'done':
                    self.done_signal = event.get('verified') is not False
                    expected=self.current['end']-self.current.get('run_start',self.current['start'])+1
                    if (event.get('verified') is True and event.get('count')==expected
                            and len(self.frames)==expected and self.__dict__.get('verified_at') is None):
                        self.verified_at=time.monotonic()
                elif event.get('kind') == 'monitor_warning':
                    self.aux_warning('工作程序進度回報',event.get('message',''))
                elif event.get('kind') == 'error':
                    self.current['note'] = preflight.describe(event['message']) if event.get('preflight') else tr(event.get('message', 'Blender error'))
                    self.current['preflight_problem']=bool(event.get('preflight'))
        self.monitor_renderer()
        if self.current:
            now = time.monotonic()
            t = self.current
            total = t['end']-t['start']+1
            count = t.get('count', 0)
            session_count = len(self.frames)
            self.optional('進度顯示', self.bar.__setitem__, 'value', count/total*100)
            eta = '估算中（至少需要完成 6 幀）'
            self.render_eta = None
            remaining_frames = t['end']-t.get('run_start', t['start'])+1-session_count
            remaining = estimated_remaining(self.__dict__.get('estimated_frame_seconds'),
                                            remaining_frames, now-self.last_progress)
            if remaining is not None:
                self.render_eta = remaining
                predicted = dt.datetime.now()+dt.timedelta(seconds=remaining)
                eta = f"約剩 {duration(remaining)}，預估結束 {predicted:%m-%d %H:%M:%S}"
            elif remaining_frames <= 0:
                eta = '影格已輸出，等待 Blender 結束'
            elif self.__dict__.get('estimated_frame_seconds') is not None:
                eta = '目前影格超出估計耗時，等待完成'
            recovering = self.__dict__.get('stall_recovery', False)
            frame_idle, log_idle = now-self.last_progress, now-self.last_log
            if t['status'] in {'疑似卡住', '卡住處理中', '停止中'}:
                self.render_eta = None
                eta = '等待 Blender 結束後處理' if recovering else '預估暫停'
                activity_idle = now-self.__dict__.get('last_activity', self.last_log)
                note = f'｜{duration(frame_idle)} 無完成幀，{duration(activity_idle)} 無有效進度（一般日誌 {duration(log_idle)} 前）'
            else:
                note = ''
            render_info.update_eta(t,now-self.last_progress)
            self.render_eta=t.get('eta_seconds')
            avg_label,eta_label=render_info.labels(t)
            eta=tr('平均')+' '+avg_label+' · ETA '+eta_label
            self.summary.set(f"{t['name']}｜{count}/{total} 幀｜耗時 {duration(now-self.launch_clock)}｜{eta}{note}")
        elif self.__dict__.get('octane_recovery_pending'):
            self.summary.set('正在恢復 OctaneServer；等待 Server 回應，可暫停佇列或任務。')
        elif self.armed and self.__dict__.get('range_inspecting'):
            if any(t.get('status') in {'等待中','等待重試'} for t in queue_candidates(self.tasks)):self.renderer_priority()
            self.optional('狀態顯示',self.summary.set,'正在安全地讀取幀範圍，完成後繼續佇列。')
        elif self.armed and not self.__dict__.get('output_prompt_active'):
            if dt.datetime.now() < self.due:
                self.summary.set(f"等待排程：{self.due:%Y-%m-%d %H:%M}｜請保持電腦清醒")
            else:
                retry = task = None
                checking_octane = False
                blocked = []
                pending = [t for t in queue_candidates(self.tasks) if t['status'] in {'等待重試', '等待中'}]
                overlaps=preflight.conflicts(pending)
                if overlaps:
                    for row in pending:
                        if row['id'] in overlaps:
                            self.block_preflight(row,overlaps[row['id']])
                    return
                first=self.__dict__.get('resume_first')
                for candidate in sorted(pending, key=lambda t: (t['id']!=first,t['status'] != '等待重試')):
                    if candidate['status'] == '等待中' and candidate['id'] in self.editing_ids:
                        continue
                    if candidate.get('use_octane') and (candidate.get('octane_restart_needed') or candidate.get('octane_verify_needed')):
                        retry = candidate
                        break
                    if candidate.get('use_octane') is True:
                        reason = self.octane_readiness()
                        if reason is None:
                            checking_octane = True
                            break
                    else:
                        reason = '' if self.blender.get().strip() else '請設定 Blender 執行檔'
                    if candidate.get('octane_wait', '') != reason:
                        candidate['octane_wait'] = reason
                        dirty = True
                    if reason:
                        blocked.append(reason)
                        if reason == 'Octane 未開啟':
                            if not self.optional('自動啟動 Octane', self.auto_launch_octane):
                                self.optional('Octane 提醒', self.show_octane_prompt, candidate)
                        continue
                    prompt = self.__dict__.get('octane_prompt')
                    if prompt and prompt['task_id'] == candidate['id']:
                        if prompt.get('launching'):
                            blocked.append('正在開啟 Octane Server')
                            continue
                        self.close_octane_prompt()
                    if candidate['status'] == '等待重試':
                        retry = candidate
                    else:
                        task = candidate
                    break
                if retry:
                    if retry['id'] in self.editing_ids:
                        self.summary.set('等待重試任務完成編輯。')
                    elif self.fail_stop.get() and not retry.get('stall_retry'):
                        self.armed = False
                        self.summary.set('佇列已暫停；等待重試任務保留。')
                    elif time.time() >= retry.get('retry_at', 0):
                        if retry.get('octane_restart_needed'):
                            self.start_octane_recovery(retry)
                        elif retry.get('octane_verify_needed'):
                            self.start_octane_verify(retry)
                        else:
                            self.launch(retry)
                    else:
                        seconds = max(0, math.ceil(retry['retry_at']-time.time()))
                        self.summary.set(f"{retry['name']}：第 {retry.get('attempts', 0)}/{retry.get('attempt_limit', self.max_attempts())} 次失敗，{seconds} 秒後續試。")
                elif task:
                    self.launch(task)
                elif checking_octane:
                    self.summary.set('正在檢查 OctaneServer…')
                elif blocked and self.__dict__.get('octane_launch_pending'):
                    self.summary.set('正在自動啟動 Octane Server；佇列保持啟動。')
                elif blocked and self.__dict__.get('octane_prompt'):
                    self.summary.set('等待 Octane Server 選擇；其他可執行任務會繼續排程。')
                elif blocked and not any(t['id'] in self.editing_ids for t in pending):
                    self.armed = False
                    self.summary.set('佇列已暫停｜'+blocked[0]+'｜處理後按「開始佇列」')
                elif any(t['status']=='等待中' for t in queue_candidates(self.tasks)):
                    self.summary.set('等待編輯中的任務儲存；佇列保持啟動。')
                elif not self.adding_task:
                    self.armed = False
                    unfinished = any(t['status'] != '完成' for t in self.tasks)
                    self.summary.set(('佇列已停止，剩餘任務目前不可執行｜' if unfinished else '佇列已執行完畢｜')+stamp())
                else:
                    self.summary.set('現有任務已完成；等待新增任務儲存。')
        if self.current and time.monotonic()-self.__dict__.get('metrics_refresh',0)>=1:
            self.metrics_refresh=time.monotonic();dirty=True
        if dirty:
            self.optional('清單顯示',self.refresh)

        if self.__dict__.get('thumbnail_refresh_pending') and not (self.current or self.armed):
            self.thumbnail_refresh_pending = False
            self.optional('清單顯示', self.refresh)
        self.optional('閒置縮圖',self.idle_thumbnails)
        self.optional('控制項狀態', self.update_action_state)

    def open_path(self, path):
        try:
            if os.name == 'nt':
                os.startfile(str(path))
            elif sys.platform == 'darwin':
                subprocess.Popen(['open', str(path)])
            else:
                subprocess.Popen(['xdg-open', str(path)])
        except OSError as exc:
            self.ui_message('showerror', '無法開啟', str(exc), parent=self)

    def open_output(self):
        t = self.selected()
        if t:
            p = Path(t['output'])
            if p.is_dir():
                self.open_path(p)
            else:
                self.ui_message('showinfo', '尚無資料夾', '任務開始時才會建立輸出資料夾。', parent=self)

    def open_blend(self):
        t = self.selected() or self.current
        if not t:
            self.ui_message('showinfo', '請先選擇任務', '請在清單中選擇要開啟原始檔的任務。', parent=self)
        elif self.current or self.__dict__.get('octane_recovery_pending'):
            self.ui_message('showinfo', '渲染進行中', '請先暫停目前任務，再開啟 Blender 原始檔。', parent=self)
        elif Path(t['blend']).is_file():
            self.open_path(t['blend'])
        else:
            self.ui_message('showerror', '找不到原始檔', '檔案不存在或公槽無法讀取：\n'+str(t['blend']), parent=self)

    def open_log(self):
        t = self.selected()
        if t and t.get('log') and Path(t['log']).is_file():
            self.open_path(t['log'])
        else:
            self.ui_message('showinfo', '尚無日誌', '此任務尚無可開啟的日誌。', parent=self)

    def close(self):
        if self.__dict__.get('octane_recovery_pending'):
            self.ui_message('showinfo', 'OctaneServer 恢復中', '請等待 Server 恢復程序結束後再完全關閉；可先縮到系統匣。', parent=self)
            return
        if self.current:
            self.ui_message('showinfo', '渲染進行中', '請先按「暫停目前任務」，等待任務暫停後再關閉；也可保持視窗開啟直到完成。', parent=self)
            return
        if self.armed and not self.ui_message('askyesno', '取消排程並關閉', '關閉工具會取消等待中的排程。確定關閉？', parent=self):
            return
        self._closing=True
        if self.__dict__.get('network'):
            self.network.stop_controller()
            self.network.stop_receiver()
        try:
            for timer in self.tk.splitlist(self.tk.call('after','info')):self.tk.call('after','cancel',timer)
        except Exception:pass
        self.save()
        self.optional('輔助程序結束',self.renderer_priority)
        saver=self.__dict__.get('checkpoint_saver')
        if saver:self.optional('背景存檔結束',saver.close)
        if self.tray is not None:
            self.optional('系統匣結束', self.tray.close)
        self.destroy()

def main():
    try:
        instance = InstanceLock(DATA/'personal_instance.lock')
    except RuntimeError as exc:
        if sys.platform == 'win32':
            from windows_tray import show_running_window
            if show_running_window():
                sys.exit(0)
        root = tk.Tk()
        root.withdraw()
        messagebox.showinfo('程式已開啟', str(exc), parent=root)
        root.destroy()
    else:
        try:
            App(start_in_tray='--tray' in sys.argv[1:]).mainloop()
        finally:
            instance.close()


if __name__ == '__main__':
    main()
