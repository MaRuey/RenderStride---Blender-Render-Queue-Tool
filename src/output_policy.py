"""Output decisions never remove files; Blender replaces only planned frames."""
from pathlib import Path
import datetime
import os
import preflight


def existing(task):
    folder = Path(task['output'])
    if not folder.is_dir():
        return []
    found = []
    for p in folder.iterdir():
        match = preflight.FRAME.fullmatch(p.name)
        if match and task['start'] <= int(match[1]) <= task['end']:
            if p.is_symlink() or not p.is_file():
                raise ValueError('Unsafe output path: ' + str(p))
            found.append(p)
    return found


def new_folder(task):
    parent = Path(task['output'])
    parent.mkdir(parents=True, exist_ok=True)
    stem = 'RenderStride-' + datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
    for i in range(10000):
        target = parent / (stem + (f'-{i}' if i else ''))
        try:
            target.mkdir()
        except FileExistsError:
            continue
        return str(target)
    raise OSError('Cannot allocate output folder')


def authorize(task, choice):
    if choice not in ('overwrite', 'new'):
        return False
    if choice == 'new':
        task.update(output=new_folder(task), completed={}, count=0, run_start=task['start'],
                    resume=False, rescan_outputs=False, restart_confirmed=False)
        task.pop('thumbnail', None)
    if choice == 'new':
        task.pop('overwrite_scope',None)
        return True
    # Permission belongs to this exact destination and range, never a blanket flag.
    task['overwrite_scope'] = [os.path.normcase(os.path.abspath(task['output'])), task['start'], task['end']]
    return True


def permitted(task):
    return task.get('overwrite_scope') == [os.path.normcase(os.path.abspath(task['output'])), task['start'], task['end']]
