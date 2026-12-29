from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from commands import CommandHistory, snapshot
from queue_edit import QueueEditMixin
from dashboard import Dashboard


def job(key):
    return dict(id=key, name=key, start=1, end=10, output=str(Path.cwd() / key),
                status='等待中', count=0)


class Editor(QueueEditMixin):
    def __init__(self):
        self.tasks = [job(k) for k in 'abcd']
        self.current = None
        self.editing_ids = set()
        self.folder_colors = {}
        self.save = Mock(return_value=True)
        self.refresh = Mock()
        self.status = SimpleNamespace(set=Mock())


class CommandTests(unittest.TestCase):
    def setUp(self):
        self.app = Editor()
        self.h = self.app.history_manager()

    def test_batch_atomic_validation_and_protection(self):
        a = self.app
        a.tasks[1]['end'] = 3
        before = snapshot(a)
        with self.assertRaises(ValueError): a.batch_update(['a', 'b'], {'start': 5})
        self.assertEqual(snapshot(a), before)
        a.current = a.tasks[1]
        with self.assertRaises(ValueError): a.batch_update(['a', 'b'], {'category': 'X'})
        self.assertEqual(snapshot(a), before)
        a.current = None
        a.editing_ids.add('b')
        with self.assertRaises(ValueError): a.batch_update(['a', 'b'], {'category': 'X'})

    def test_history_does_not_rewind_progress(self):
        a = self.app
        a.batch_update(['a', 'b'], {'category': 'X'})
        ref = a.tasks[0]
        ref.update(count=7, status='完成')
        self.assertTrue(a.undo())
        self.assertIs(a.tasks[0], ref)
        self.assertEqual(ref['count'], 7)
        self.assertEqual(ref['status'], '完成')
        self.assertNotIn('category', ref)
        a.redo()
        self.assertEqual(ref['category'], 'X')
        self.assertEqual(ref['count'], 7)

    def test_save_failure_rolls_back_identity_and_stacks(self):
        a = self.app
        refs = a.tasks[:]
        before = snapshot(a)
        a.save.return_value = False
        self.assertFalse(a.batch_update(['a', 'b'], {'start': 2}))
        self.assertEqual(snapshot(a), before)
        self.assertTrue(all(t is r for t, r in zip(a.tasks, refs)))
        self.assertFalse(self.h.undo_stack)
        a.save.return_value = True
        a.batch_update(['a'], {'start': 2})
        before = snapshot(a)
        a.save.return_value = False
        self.assertFalse(a.undo())
        self.assertEqual(snapshot(a), before)
        self.assertEqual(len(self.h.undo_stack), 1)
        self.assertFalse(self.h.redo_stack)

    def test_redo_conflict_and_new_edit_clears_redo(self):
        a = self.app
        a.batch_update(['a'], {'start': 2})
        a.undo()
        a.tasks[0]['start'] = 3  # Remote or another editor changed this field.
        self.assertFalse(a.redo())
        self.assertEqual(a.tasks[0]['start'], 3)
        a.batch_update(['b'], {'category': 'B'})
        self.assertFalse(self.h.redo_stack)

    def test_delete_undo_and_active_add_undo_guard(self):
        a = self.app
        refs = a.tasks[:]
        self.h.execute(a, 'remove', lambda: a.tasks.__delitem__(1))
        a.tasks[0]['count'] = 6
        a.undo()
        self.assertEqual([t['id'] for t in a.tasks], list('abcd'))
        self.assertIs(a.tasks[0], refs[0])
        self.assertEqual(a.tasks[0]['count'], 6)
        self.h.execute(a, 'add', lambda: a.tasks.append(job('e')))
        a.current = a.tasks[-1]
        self.assertFalse(a.undo())
        self.assertEqual(a.tasks[-1]['id'], 'e')

    def test_group_reorder_retains_relative_order_and_new_jobs(self):
        a = self.app
        self.assertTrue(a.move_tasks([a.tasks[3], a.tasks[1]], a.tasks[0]))
        self.assertEqual([t['id'] for t in a.tasks], list('bdac'))
        a.tasks.append(job('e'))
        a.undo()
        self.assertEqual([t['id'] for t in a.tasks], list('abcde'))
        a.redo()
        self.assertEqual([t['id'] for t in a.tasks], list('bdace'))

    def test_board_lane_change_is_atomic(self):
        a = self.app
        a.tasks[1]['skipped'] = True
        self.assertTrue(a.move_tasks(a.tasks[:2], a.tasks[-1], True, 2))
        self.assertTrue(all(t.get('skipped') for t in a.tasks[-2:]))
        a.undo()
        self.assertEqual([t['id'] for t in a.tasks], list('abcd'))
        self.assertFalse(a.tasks[0].get('skipped'))
        self.assertTrue(a.tasks[1]['skipped'])
        a.tasks[1]['status'] = '完成'
        a.tasks[1]['skipped'] = False
        before = snapshot(a)
        self.assertFalse(a.move_tasks(a.tasks[:2], a.tasks[-1], True, 2))
        self.assertEqual(snapshot(a), before)

    def test_folder_rename_merge_dissolve_and_colors_undo(self):
        a = self.app
        d = object.__new__(Dashboard)
        d.app = a
        a.tasks[0]['category'] = 'Old'
        a.tasks[1]['category'] = 'New'
        a.folder_colors = {'folder:Old': 2, 'folder:New': 3}
        self.assertTrue(d.manage_folder('Old', 'New'))
        self.assertEqual(a.folder_colors, {'folder:New': 3})
        a.undo()
        self.assertEqual(a.tasks[0]['category'], 'Old')
        self.assertEqual(a.folder_colors['folder:Old'], 2)
        d.manage_folder('Old', '')
        self.assertNotIn('category', a.tasks[0])
        a.undo()
        self.assertEqual(a.tasks[0]['category'], 'Old')
        d.assign({'a', 'c'}, 'Batch', {'folder:Batch': 4})
        a.undo()
        self.assertEqual(a.tasks[0]['category'], 'Old')
        self.assertNotIn('category', a.tasks[2])
        self.assertNotIn('folder:Batch', a.folder_colors)

    def test_removed_or_edited_task_conflicts_do_not_partially_apply(self):
        a = self.app
        a.batch_update(['a', 'b'], {'start': 2})
        a.tasks[1]['start'] = 9
        before = snapshot(a)
        self.assertFalse(a.undo())
        self.assertEqual(snapshot(a), before)
        self.assertEqual(len(self.h.undo_stack), 1)

    def test_history_is_bounded_and_not_part_of_queue_data(self):
        a = self.app
        h = CommandHistory(limit=2)
        for n in range(3): h.execute(a, 'rename', lambda n=n: a.tasks[0].update(name=str(n)))
        self.assertEqual(len(h.undo_stack), 2)
        self.assertEqual(set(a.tasks[0]), set(job('a')))

    def test_remote_control_does_not_enter_local_history(self):
        a = self.app
        a._peer_target = a.tasks[0]
        a.run_command('remote', lambda: a.tasks[0].update(skipped=True), ['a'])
        self.assertFalse(self.h.undo_stack)
        self.assertTrue(a.tasks[0]['skipped'])

    def test_parameter_edit_protects_outputs_and_refuses_stale_undo(self):
        a = self.app
        t = a.tasks[0]
        t.update(status='完成', count=10, resume=True, restart_confirmed=True, inherit_start=True)
        a.batch_update(['a'], {'start': 2})
        self.assertEqual(t['status'], '等待中')
        self.assertFalse(t['resume'])
        self.assertFalse(t['restart_confirmed'])
        self.assertFalse(t['inherit_start'])
        self.assertEqual(t['run_start'], 2)
        t.update(count=3, status='完成')
        before = snapshot(a)
        self.assertFalse(a.undo())
        self.assertEqual(snapshot(a), before)


if __name__ == '__main__': unittest.main()
