"""Optional side work and guarded Server recovery between render attempts."""
from __future__ import annotations
import json
from pathlib import Path
import queue
import threading
import time
from queue_utils import atomic_json

DEFAULT_OCTANE_SERVER = ''
OCTANE_PORT = 50051


class PermanentRecoveryError(RuntimeError):
    """Server recovery cannot succeed by retrying (bad path, unsupported platform)."""


def append_watchdog_log(path, text):
    """Best-effort watchdog history; never raises."""
    try:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.is_file() and path.stat().st_size > 512*1024:
            path.replace(path.with_suffix('.old.log'))
        with path.open('a', encoding='utf-8') as stream:
            stream.write(text.rstrip('\n')+'\n')
    except Exception:
        pass


def octane_server_state(server, probes=3, delay=2.0):
    """'ok' | 'process_missing' | 'port_down'. Call only when a render already looks abnormal."""
    import socket
    import sys
    if sys.platform == 'win32':
        name = Path(server).name if server else 'OctaneServer.exe'
        try:
            if not windows_process_running(name):
                return 'process_missing'
        except (OSError, ValueError):
            pass  # unknown: fall through to the port check
    for attempt in range(max(1, probes)):
        try:
            with socket.create_connection(('localhost', OCTANE_PORT), timeout=1):
                return 'ok'
        except OSError:
            if attempt < probes-1:
                time.sleep(delay)
    return 'port_down'


def wait_octane_port(process, seconds=40):
    import socket
    deadline = time.monotonic()+seconds
    while time.monotonic() < deadline:
        if process is not None and process.poll() is not None:
            return False
        try:
            with socket.create_connection(('localhost', OCTANE_PORT), timeout=1):
                return True
        except OSError:
            time.sleep(.5)
    return False

class OptionalLog:
    def __init__(self, path, header, warn):
        self.path=Path(path);self.warn=warn
        self.lines=queue.Queue(maxsize=256);self.stopping=threading.Event();self.disabled=threading.Event()
        self.thread=threading.Thread(target=self.run,daemon=True,name='optional-render-log')
        self.submit(header)
        self.thread.start()
    def submit(self, line):
        if self.disabled.is_set():return
        try:self.lines.put_nowait(line)
        except queue.Full:pass  # Sacrifice logs, never the render's stdout drain.
    def close(self):self.stopping.set()
    def run(self):
        stream=None
        try:
            self.path.parent.mkdir(parents=True,exist_ok=True)
            stream=self.path.open('w',encoding='utf-8')
            while not self.stopping.is_set() or not self.lines.empty():
                try:line=self.lines.get(timeout=.1)
                except queue.Empty:continue
                stream.write(line);stream.flush()
        except Exception as exc:
            self.disabled.set()
            while True:
                try:self.lines.get_nowait()
                except queue.Empty:break
            try:self.warn('日誌停用（渲染繼續）：'+str(exc))
            except Exception:pass
        finally:
            self.disabled.set()
            if stream:
                try:stream.close()
                except Exception:pass

class SnapshotSaver:
    """Coalesce automatic progress checkpoints without blocking Tk or stdout."""
    def __init__(self, warn):
        self.warn=warn;self.lock=threading.Lock();self.io_lock=threading.Lock();self.pending=None
        self.wake=threading.Event();self.revision=0
        self.stopping=threading.Event()
        self.thread=threading.Thread(target=self.run,daemon=True,name='optional-queue-checkpoint')
        self.thread.start()
    def submit(self, path, value):
        copied=json.loads(json.dumps(value,ensure_ascii=False))
        with self.lock:
            self.revision+=1;self.pending=(Path(path),copied,self.revision)
        self.wake.set()
    def save_now(self, path, value):
        # Serialize explicit edits with automatic checkpoints. An old checkpoint
        # must never overwrite a newer accepted task/control operation.
        if not self.io_lock.acquire(timeout=.1):
            raise OSError('自動存檔仍忙碌；未確認這次設定已保存，渲染保持執行。')
        try:
            with self.lock:
                self.revision+=1;self.pending=None
            atomic_json(path,value)
        finally:self.io_lock.release()
    def run(self):
        while True:
            self.wake.wait();self.wake.clear()
            with self.lock:
                pending=self.pending;self.pending=None
            if self.stopping.is_set() and not pending:return
            if pending:
                with self.io_lock:
                    with self.lock:
                        current=pending[2]==self.revision
                    if not current:continue
                    try:atomic_json(pending[0],pending[1])
                    except Exception as exc:
                        try:self.warn('自動進度保存失敗（渲染繼續）：'+str(exc))
                        except Exception:pass
            if self.stopping.is_set():return

    def close(self):
        self.stopping.set();self.wake.set();self.thread.join(1)

def drain_renderer(proc, task_id, events, log=None):
    """No Tk, file writes or blocking optional queues on this critical path."""
    warned=False
    try:
        while True:
            try:
                line=proc.stdout.readline(65536)
            except Exception as exc:
                if not warned:
                    events.put(('monitor_error',task_id,'讀取進度異常：'+str(exc)));warned=True
                if proc.poll() is not None:break
                time.sleep(.05);continue
            if not line:break
            if 'BRQ_EVENT ' in line or events.qsize()<2000:
                events.put(('line',task_id,line))
            if log:
                try:log.submit(line)
                except Exception:
                    log=None
        code=proc.wait()
        if log:
            try:log.submit('\nExit code: '+str(code)+'\n')
            except Exception:pass
    finally:
        if log:
            try:log.close()
            except Exception:pass
        try:proc.stdout.close()
        except Exception:pass
        events.put(('exit',task_id,proc.wait()))

def queue_candidates(tasks):
    return (task for task in tasks if task.get('skipped') is not True)


def set_task_skipped(task, current, skipped):
    if current and current['id'] == task['id']:
        raise ValueError('目前正在渲染的任務不能設定略過或恢復。')
    task['skipped'] = skipped
    return '已設為略過，保留原任務狀態。' if skipped else '已取消略過，恢復原任務狀態。'


def pause_waiting_retry(tasks, task_id=None):
    """Pause the next retry without discarding completed frames or attempts."""
    for task in queue_candidates(tasks):
        if task.get('status') == '等待重試' and (task_id is None or task['id'] == task_id):
            task.update(status='已暫停', resume=True, retry_at=0)
            task.pop('stall_retry', None)
            return task
    return None


def set_task_octane(task, current, enabled):
    if type(enabled) is not bool:
        raise ValueError('Octane 設定必須為勾選或未勾選。')
    if current and current['id'] == task['id']:
        raise ValueError('目前正在渲染的任務無法切換 Octane。')
    task['use_octane'] = enabled
    task.pop('octane_wait', None)
    return '已勾選使用 Octane。' if enabled else '已取消使用 Octane。'


def octane_preflight(server):
    """Return the reason the selected Octane renderer cannot start."""
    import sys
    if server and not Path(server).is_file():
        return '請確認 OctaneServer 執行檔路徑'
    if sys.platform != 'win32':
        return '此平台無法檢查 OctaneServer'
    name = Path(server).name if server else 'OctaneServer.exe'
    try:
        running = windows_process_running(name)
    except (OSError, ValueError):
        return '無法檢查 OctaneServer'
    return '' if running else 'Octane 未開啟'


def windows_process_running(name):
    import csv
    import os
    import subprocess
    tasklist = Path(os.environ.get('SystemRoot', r'C:\Windows')) / 'System32' / 'tasklist.exe'
    result = subprocess.run(
        [str(tasklist), '/FI', f'IMAGENAME eq {name}', '/FO', 'CSV', '/NH'],
        capture_output=True, text=True, errors='replace', timeout=4,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    if result.returncode:
        raise OSError('無法讀取 Windows 程序清單。')
    return any(row and row[0].casefold() == name.casefold() for row in csv.reader(result.stdout.splitlines()))


_owned_servers = {}

def launch_octane_server(server):
    """Launch only the executable configured on this rendering computer."""
    import subprocess

    path = Path(server)
    if not server or not path.is_absolute() or path.suffix.lower() != '.exe':
        return None, '請先在目標電腦設定 OctaneServer 執行檔的完整路徑。'
    reason = octane_preflight(server)
    if not reason:
        return None, 'OctaneServer 已在執行。'
    if reason != 'Octane 未開啟':
        return None, reason
    process = subprocess.Popen([str(path)], cwd=path.parent, stdin=subprocess.DEVNULL,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    _owned_servers[path.resolve()] = process
    return process, '已啟動 OctaneServer 程序。'


def local_octane_connection_error(message):
    """Require a concrete local Server connection error, not general network noise."""
    text = str(message).lower()
    local_address = 'localhost:50051' in text or '127.0.0.1:50051' in text
    return (('cannot connect to octane server' in text and local_address)
            or ('failed to ensure all updates processed' in text and local_address
                and ('failed to connect' in text or 'tcp handshaker shutdown' in text))
            or ('could not be told apart from the previous frame on the octane server' in text
                and 'the frame was not rendered' in text))


def render_activity_signature(line):
    """Connection chatter and repeated timestamps are not render progress."""
    import re
    text = str(line).strip()
    if not text or 'BRQ_EVENT ' in text:
        return None
    text = re.sub(r'^\d{4}-\d\d-\d\d[ T]\d\d:\d\d:\d\d(?:[.,]\d+)?\s*', '', text)
    text = re.sub(r'^\d+:\d+(?:[.:]\d+)?\s*', '', text)
    lower = text.lower()
    if ('client connecting to ' in lower or 'ocio management update' in lower
            or re.fullmatch(r'\d{1,3}(?:\.\d{1,3}){3}', text)):
        return None
    return text[:1000]


def restart_octane_server(server, blender):
    """Restart the configured local Server. The caller guarantees the queue's own
    renderer has exited; other Blender windows are neither touched nor waited for.
    Only called after a confirmed failure, on a background thread."""
    import base64
    import os
    import socket
    import subprocess
    import sys

    path = Path(server)
    if sys.platform != 'win32':
        raise PermanentRecoveryError('自動恢復 OctaneServer 僅支援 Windows。')
    if not server or not path.is_absolute() or path.suffix.lower() != '.exe' or not path.is_file():
        raise PermanentRecoveryError('請在本機設定有效的 OctaneServer 執行檔完整路徑。')
    owned = _owned_servers.get(path.resolve())
    if owned is not None and owned.poll() is None:
        owned.terminate()
        owned.wait(timeout=10)
    if windows_process_running(path.name):
        raise PermanentRecoveryError('Octane Server 由其他程式啟動，請在本機確認後手動重啟。')
    process, message = launch_octane_server(server)
    if process is None:
        raise RuntimeError(message)
    deadline = time.monotonic()+30
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError('OctaneServer 啟動後退出；請檢查授權或 Server 日誌。')
        try:
            with socket.create_connection(('localhost', 50051), timeout=1):
                return process, 'OctaneServer 已重啟且本機連接埠已回應；接著以實際渲染確認。'
        except OSError:
            time.sleep(.5)
    raise RuntimeError('OctaneServer 已啟動，但 30 秒內本機連接埠未回應；請檢查網路與授權。')
