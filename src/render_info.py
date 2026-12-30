"""Shared, finite render measurements and freshness-aware presentation."""
import math
import time


def positive(value):
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


def clock(seconds):
    seconds = max(0, math.ceil(seconds))
    return f'{seconds//3600:02}:{seconds//60%60:02}:{seconds%60:02}'


def labels(task):
    from ui_text import tr
    avg = task.get('average_seconds') if task.get('status') not in ('等待中','等待重試') else None
    average = f'{avg:.1f} ' + tr('秒／幀') if positive(avg) else '—'
    health = task.get('connection_state')
    if health in ('stale', 'offline'):
        return average, tr('資料過期' if health == 'stale' else '已斷線')
    if task.get('status') != '渲染中':
        return average, '—'
    if task.get('count',0)>=task['end']-task['start']+1:
        return average,tr('等待結束…')
    eta = task.get('eta_seconds')
    return average, clock(eta) if positive(eta) else tr('估算中…')


def record_sample(task, seconds):
    if not positive(seconds) or seconds == 0:
        return
    task['render_sample_count'] = task.get('render_sample_count', 0) + 1
    task['render_sample_seconds'] = task.get('render_sample_seconds', 0) + seconds
    task['average_seconds'] = task['render_sample_seconds'] / task['render_sample_count']
    samples = task.setdefault('eta_samples', [])
    # Initialization/first-frame warm-up is measured but does not predict later frames.
    if task['render_sample_count'] > 1:
        samples.append(seconds)
        del samples[:-20]
    if len(samples) >= 3:
        ordered = sorted(samples)
        trim = max(1, len(ordered)//10) if len(ordered) >= 5 else 0
        stable = ordered[trim:-trim] if trim else ordered
        target = sum(stable)/len(stable)
        old = task.get('eta_frame_seconds')
        task['eta_frame_seconds'] = target if not positive(old) else old + .35*(target-old)


def update_eta(task, frame_age=0):
    avg = task.get('eta_frame_seconds')
    remaining = task['end'] - task['start'] + 1 - task.get('count', 0)
    if task.get('status') != '渲染中' or task.get('render_sample_count', 0) < 4 or not positive(avg) or remaining <= 0:
        task['eta_seconds'] = None
    elif frame_age > max(3 * avg, 30):
        task['eta_seconds'] = None
    else:
        task['eta_seconds'] = math.ceil(avg * (remaining - 1) + max(0, avg - frame_age))


def remote_rows(states, now=None):
    now = time.monotonic() if now is None else now
    rows = []
    for address, entry in states.items():
        state = entry['state']
        current = next((t for t in state.get('rows', ()) if t['id'] == state.get('active')), None)
        if not current:
            continue
        row = dict(current)
        row.update(id='remote:' + address + ':' + current['id'], remote_id=current['id'],
                   remote_address=address, remote=state['machine'],
                   connection_state='offline' if entry.get('offline') else 'stale' if now-entry['received']>12 else 'online',
                   updated_seconds=max(0, int(now-entry['received'])), status='渲染中')
        if row['connection_state'] == 'online' and positive(row.get('eta_seconds')):
            row['eta_seconds'] = max(0, row['eta_seconds'] - (now-entry['received']))
        rows.append(row)
    return rows
