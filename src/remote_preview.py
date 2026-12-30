"""Authorized, bounded frame proxies. Original render files never leave the worker."""
import base64
from collections import OrderedDict
from pathlib import Path
from queue import Queue, Empty
from threading import Event, Lock, Thread
import tempfile


class RemoteSequence:
    def __init__(self, client, row, frames):
        self.client, self.job = client, row['id']
        self.task = dict(row, completed={str(f): f'remote:{f}' for f in frames})
        self.temp = tempfile.TemporaryDirectory(prefix='RenderStride-preview-')
        self.cache, self.size = OrderedDict(), 0
        self.lock, self.stop, self.updates = Lock(), Event(), Queue(1)
        Thread(target=self.watch, daemon=True, name='remote-sequence-state').start()

    def watch(self):
        while not self.stop.wait(3):
            try:
                frames = self.client.call('control', action='sequence', id=self.job)
                try: self.updates.get_nowait()
                except Empty: pass
                self.updates.put_nowait(frames)
            except Exception:
                continue

    def sync(self):
        try: frames = self.updates.get_nowait()
        except Empty: return
        self.task['completed'] = {str(f): f'remote:{f}' for f in frames}

    def fetch(self, frame):
        with self.lock:
            if self.stop.is_set(): raise OSError('Preview closed')
            path = self.cache.get(frame)
            if path and path.is_file():
                self.cache.move_to_end(frame)
                return str(path)
            encoded = self.client.call('control', action='frame_preview', id=self.job, frame=frame)
            data = base64.b64decode(encoded, validate=True)
            if len(data) > 640*640*3+256 or not data.startswith(b'P6\n'):
                raise ValueError('Invalid frame proxy')
            if self.stop.is_set(): raise OSError('Preview closed')
            while self.cache and (self.size + len(data) > 64*1024*1024 or len(self.cache) >= 512):
                _, old = self.cache.popitem(last=False)
                self.size -= old.stat().st_size if old.exists() else 0
                old.unlink(missing_ok=True)
            target = Path(self.temp.name) / f'{frame}.ppm'
            target.write_bytes(data)
            self.size += len(data)
            self.cache[frame] = target
            return str(target)

    def close(self):
        self.stop.set()
        def clean():
            with self.lock:
                try: self.temp.cleanup()
                except OSError: pass
        Thread(target=clean, daemon=True).start()
