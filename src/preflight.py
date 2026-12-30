"""Read-only queue planning plus a temporary write probe, independent of Tk."""
from pathlib import Path
import os
import re
import shutil
import tempfile
from ui_text import language, tr


def describe(message):
    if language() == 'en':
        return message
    reason, separator, path = message.partition(': ')
    translated = {
        'Overwrite confirmation required. Choose overwrite or a new output folder.': '需要覆蓋確認，請選擇覆蓋或另建輸出資料夾。',
        'Output exists. Use Resume / repair or change the output folder': '已有同名輸出，請用「續算／補幀」或更換輸出資料夾',
        'Cannot verify image. Check or move this file': '無法驗證影像，請檢查或移走檔案',
        'Cannot decode image. Check or move this file': '無法解碼影像，請檢查或移走檔案',
        'Unsafe output path': '輸出路徑不安全，請檢查',
        'No active camera. Set the scene camera and save the project.': '請設定場景相機並儲存專案。',
        'Octane required. Check your licensed plugin and scene render engine.': '請檢查 Octane 外掛、授權及場景引擎。',
        'Multiview needs separate output checks. Use a single view for this queue.': '目前僅支援單視角輸出，請關閉多視角。',
        'Please save the blend file with PNG / JPEG / OpenEXR image output, not video.': '請將輸出格式改為 PNG、JPEG 或 OpenEXR 圖片序列並儲存專案。',
    }
    return translated.get(reason, reason) + separator + path


FRAME = re.compile(r"frame_(-?\d+)\.[^.]+$", re.I)


def conflicts(tasks):
    groups = {}
    issues = {}
    for row in tasks:
        if row.get('skipped') or row.get('status') not in ('等待中','等待重試','渲染中'):
            continue
        try:
            key = os.path.normcase(os.path.realpath(row['output']))
        except (OSError, ValueError):
            continue
        groups.setdefault(key, []).append(row)
    for group in groups.values():
        last = None
        for row in sorted(group, key=lambda t: t['start']):
            if last and row['start'] <= last['end']:
                span = f"{row['start']}–{min(row['end'],last['end'])}"
                for job, other in ((row,last),(last,row)):
                    issues[job['id']] = (tr('輸出範圍衝突，請更換資料夾或略過其中一筆。')
                                         + f"  {other['name']}  [{span}]  {row['output']}")
            if not last or last['end'] < row['end']:
                last = row
    return issues


def inspect_paths(row, scan=False):
    source = Path(row['blend'])
    folder = Path(row['output'])
    if not source.is_file() or source.suffix.lower() != '.blend':
        raise ValueError(tr('找不到 Blender 專案，請編輯任務路徑。') + ' ' + str(source))
    if row['end'] < row['start']:
        raise ValueError(tr('結束幀不可小於起始幀。'))
    if not folder.is_absolute():
        raise ValueError(tr('請選擇完整的輸出資料夾路徑。'))
    base = folder
    while not base.exists() and base != base.parent:
        base = base.parent
    if not base.is_dir():
        raise ValueError(tr('輸出路徑不是資料夾') + ' ' + str(base))
    with tempfile.NamedTemporaryFile(dir=base, prefix='.rs-check-') as probe:
        probe.write(b'1')
        probe.flush()
    free = shutil.disk_usage(base).free
    if free < 1024 * 1024:
        raise ValueError(tr('輸出磁碟可用空間不足 1 MiB。') + ' ' + str(base))
    found = set()
    if scan and folder.is_dir():
        for path in folder.iterdir():
            match = FRAME.fullmatch(path.name)
            if match:
                frame = int(match[1])
                if row['start'] <= frame <= row['end']:
                    found.add(frame)
    return free, len(found)


def report(executable, tasks):
    lines = []
    if not Path(executable).is_file():
        lines.append(tr('請先選擇 Blender 執行檔。'))
    overlap = conflicts(tasks)
    for row in tasks:
        if row.get('skipped'):
            continue
        name = row['name']
        if row['id'] in overlap:
            lines.append('!  ' + name + ' — ' + overlap[row['id']])
        try:
            free, count = inspect_paths(row, scan=True)
        except (OSError, ValueError) as exc:
            lines.append(f'!  {name} — {exc}')
            continue
        warning = free < 1024**3 or count or row['id'] in overlap
        info = f"{free/1024**3:.2f} GiB " + tr('可用空間')
        if count:
            info += f" · {count} " + tr('個影格編號已有輸出，請使用續算／補幀。')
        if free < 1024**3:
            info += ' · ' + tr('剩餘空間低於 1 GiB。')
        lines.append(('!  ' if warning else '✓  ') + name + ' — ' + info)
    return '\n\n'.join(lines) or tr('沒有可檢查的任務。')
