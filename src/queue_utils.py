"""Local atomic settings storage."""
import json
import os
from pathlib import Path
import time
import uuid
APP_VERSION = "1.3.0-alpha.4"
PREVIEW_WIDTH = 320
PREVIEW_HEIGHT = 220

def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name('.'+path.name+'.'+uuid.uuid4().hex+'.tmp')
    try:
        with temporary.open('w', encoding='utf-8') as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        for attempt in range(5):
            try:
                temporary.replace(path)
                break
            except PermissionError:
                if attempt == 4:
                    raise
                time.sleep(.025*(2**attempt))
    finally:
        temporary.unlink(missing_ok=True)

