"""Real Tk integration for the 1.5 queue editing workflow."""
import os
import unittest
from unittest.mock import patch
from types import SimpleNamespace
import tkinter as tk

import test_ui as base_ui


@unittest.skipUnless(os.environ.get('DISPLAY') or os.name == 'nt', 'A graphical display is required')
class EditUITests(unittest.TestCase):
    setUp = base_ui.UITests.setUp
    tearDown = base_ui.UITests.tearDown

    def test_list_ctrl_shift_selection_batch_edit_and_shortcuts(self):
        a = self.app
        tree = a.tree
        keys = [t['id'] for t in a.tasks]
        def click(index, state=0):
            tree.see(keys[index]); a.update()
            _, y, _, h = tree.bbox(keys[index])
            tree.body.event_generate('<Button-1>', x=100, y=int(y+h/2), state=state,
                                     time=1000+index*1000+state*100)
            tree.body.event_generate('<ButtonRelease-1>', x=100, y=int(y+h/2), state=state)
            a.update()
        click(0)
        click(2, 4)
        self.assertEqual(set(tree.selection()), {keys[0], keys[2]})
        click(4, 1)
        self.assertEqual(tree.selection(), tuple(keys[2:5]))
        click(3, 4)
        self.assertEqual(set(tree.selection()), {keys[2], keys[4]})
        self.assertTrue(a.batch_update(tree.selection(), {'category': 'Group'}))
        tree.body.focus_force(); a.update()
        tree.body.event_generate('<Control-z>'); a.update()
        self.assertNotIn('category', a.tasks[2])
        tree.body.event_generate('<Control-y>'); a.update()
        self.assertEqual(a.tasks[2]['category'], 'Group')
        a.dashboard.query.set('Task 3'); a.update()
        a.select_all_tasks()
        self.assertEqual(set(tree.selection()), {t['id'] for t in a.tasks if 'Task 3' in t['name']})

    def test_board_multiselect_drag_and_folder_drop(self):
        a = self.app; d = a.dashboard
        d.switch('board'); a.update()
        def event(t, state=0):
            x,y,r,b,_=next(hit for hit in d.targets if hit[4] is t)
            return SimpleNamespace(x=int(x+30), y=int(y+25), state=state)
        first, second, third = a.tasks[:3]
        d.pick(event(first))
        d.pick(event(second, 4))
        self.assertEqual(set(a.tree.selection()), {first['id'], second['id']})
        d.reposition(second, third, True, 0)
        self.assertEqual(a.tasks[:3], [third, first, second])
        a.undo()
        self.assertEqual(a.tasks[:3], [first, second, third])
        d.assign({third['id']}, 'Folder')
        d.draw_board(); a.update()
        hit = d.folder_hits[0]
        x,y,r,b,_,_=hit
        a.tree.selection_set([first['id'], second['id']])
        d.drag=(first,0,0,0); d.guide=(0,0,(0,2))
        d.release(SimpleNamespace(x=int(x+20),y=int(y+15)))
        self.assertTrue(all(t['category']=='Folder' for t in (first,second,third)))
        a.undo()
        self.assertNotIn('category', first)
        self.assertEqual(third['category'], 'Folder')

    def test_batch_dialog_reserves_rows_and_text_undo_stays_native(self):
        a = self.app
        ids=[t['id'] for t in a.tasks[:2]]
        a.tree.selection_set(ids)
        a.batch_edit(); a.update()
        self.assertTrue(set(ids) <= a.editing_ids)
        win=next(w for w in a.winfo_children() if isinstance(w,tk.Toplevel) and w.title()=='Batch edit')
        def widgets(w):
            for child in w.winfo_children():
                yield child
                yield from widgets(child)
        checkboxes=[w for w in widgets(win) if w.winfo_class()=='TCheckbutton']
        # Explicitly apply the first (start-frame) field only.
        checkboxes[0].invoke()
        entries=[w for w in widgets(win) if w.winfo_class()=='TEntry']
        entries[0].delete(0,'end'); entries[0].insert(0,'2')
        with patch.object(a,'undo') as undo:
            entries[0].event_generate('<Control-z>'); a.update()
            undo.assert_not_called()
        entries[0].delete(0,'end'); entries[0].insert(0,'2')
        apply=next(w for w in widgets(win) if w.winfo_class()=='TButton' and w.cget('text')=='Apply')
        apply.invoke(); a.update()
        self.assertFalse(set(ids) & a.editing_ids)
        self.assertEqual([t['start'] for t in a.tasks[:2]], [2,2])
        self.assertEqual(a.tasks[2]['start'], 1)
        a.undo()
        self.assertEqual([t['start'] for t in a.tasks[:2]], [1,1])


if __name__ == '__main__': unittest.main()
