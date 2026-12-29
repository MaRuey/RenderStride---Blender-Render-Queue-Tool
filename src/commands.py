"""Transactional queue edits. History is session-local and never owns render state."""
from copy import deepcopy


class CommandConflict(ValueError):
    pass


def snapshot(app):
    return deepcopy(app.tasks), deepcopy(app.__dict__.get('folder_colors', {}))


class QueueCommand:
    def __init__(self, label, before, after):
        self.label = label
        self.before, self.after = before, after
        left, right = ({t['id']: t for t in state[0]} for state in (before, after))
        self.ids = {key for key in left.keys() | right.keys() if left.get(key) != right.get(key)}
        self.reordered = [t['id'] for t in before[0]] != [t['id'] for t in after[0]]
        if self.reordered:
            left_positions = {key: i for i, key in enumerate(left)}
            right_positions = {key: i for i, key in enumerate(right)}
            self.ids.update(key for key in left.keys() & right.keys()
                            if left_positions[key] != right_positions[key])

    def apply(self, app, forward=True):
        source, target = (self.before, self.after) if forward else (self.after, self.before)
        old, new = ({t['id']: t for t in state[0]} for state in (source, target))
        live = {t['id']: t for t in app.tasks}
        protected = set(app.__dict__.get('editing_ids', ()))
        if app.current:
            protected.add(app.current['id'])
        if protected & self.ids:
            raise CommandConflict('執行中或編輯中的任務無法修改。')
        # Validate the entire patch before changing any live object.
        for key in self.ids:
            a, b, c = old.get(key), new.get(key), live.get(key)
            if a is None or b is None:
                if c != a:
                    raise CommandConflict('任務狀態已變更，無法復原此操作。')
            else:
                if c is None:
                    raise CommandConflict('任務狀態已變更，無法復原此操作。')
                if any(a.get(k) != b.get(k) for k in ('blend', 'start', 'end', 'output', 'use_octane')):
                    if any((k in c, c.get(k)) != (k in a, a.get(k))
                           for k in ('status', 'count', 'completed', 'started', 'ended', 'attempts')):
                        raise CommandConflict('任務狀態已變更，無法復原此操作。')
                for field in a.keys() | b.keys():
                    if (field in a, a.get(field)) != (field in b, b.get(field)):
                        if (field in c, c.get(field)) != (field in a, a.get(field)):
                            raise CommandConflict('任務狀態已變更，無法復原此操作。')
        expected = [t['id'] for t in source[0] if t['id'] in live]
        if self.reordered and [t['id'] for t in app.tasks if t['id'] in old] != expected:
            raise CommandConflict('任務順序已變更，無法復原此操作。')
        colors = app.__dict__.get('folder_colors', {})
        color_keys = {k for k in source[1].keys() | target[1].keys()
                      if (k in source[1], source[1].get(k)) != (k in target[1], target[1].get(k))}
        for k in color_keys:
            if (k in colors, colors.get(k)) != (k in source[1], source[1].get(k)):
                raise CommandConflict('資料夾設定已變更，無法復原此操作。')
        for key in self.ids:
            a, b = old.get(key), new.get(key)
            if b is None:
                app.tasks.remove(live[key])
            elif a is None:
                task = deepcopy(b)
                app.tasks.append(task)
                live[key] = task
            else:
                for field in a.keys() | b.keys():
                    if (field in a, a.get(field)) != (field in b, b.get(field)):
                        if field in b: live[key][field] = deepcopy(b[field])
                        else: live[key].pop(field, None)
        if self.reordered:
            ordered = [live[t['id']] for t in target[0] if t['id'] in live]
            ordered.extend(t for t in app.tasks if t['id'] not in new)
            app.tasks[:] = ordered
        for k in color_keys:
            if k in target[1]: colors[k] = target[1][k]
            else: colors.pop(k, None)
        app.folder_colors = colors


class CommandHistory:
    def __init__(self, limit=100):
        self.undo_stack, self.redo_stack = [], []
        self.limit = limit

    def execute(self, app, label, action):
        before = snapshot(app)
        refs = {t['id']: t for t in app.tasks}
        try:
            action()
            after = snapshot(app)
            if before == after:
                return False
            if not app.save():
                raise CommandConflict('無法儲存佇列')
        except Exception:
            self.restore(app, before, refs)
            raise
        self.undo_stack.append(QueueCommand(label, before, after))
        del self.undo_stack[:-self.limit]
        self.redo_stack.clear()
        return True

    @staticmethod
    def restore(app, state, refs):
        for task in state[0]:
            obj = refs.get(task['id'])
            if obj is not None:
                obj.clear()
                obj.update(deepcopy(task))
        app.tasks[:] = [refs.get(t['id'], deepcopy(t)) for t in state[0]]
        app.folder_colors = deepcopy(state[1])

    def travel(self, app, forward=False):
        source, dest = (self.redo_stack, self.undo_stack) if forward else (self.undo_stack, self.redo_stack)
        if not source: return False
        cmd = source[-1]
        before = snapshot(app)
        refs = {t['id']: t for t in app.tasks}
        try:
            cmd.apply(app, forward)
            if not app.save(): raise CommandConflict('無法儲存佇列')
        except Exception:
            self.restore(app, before, refs)
            raise
        dest.append(source.pop())
        return True
