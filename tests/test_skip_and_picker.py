from unittest.mock import Mock, patch

import render_queue as app
from test_core import Base, Harness, task


class SkipAndPickerTests(Base):
    def test_queue_bypasses_completed_and_skipped_rows(self):
        harness = Harness()
        completed = dict(task(self.root, '完成項'), status='完成')
        skipped_retry = dict(task(self.root, '略過項'), status='等待重試', skipped=True)
        waiting = task(self.root, '待算項')
        harness.tasks = [completed, skipped_retry, waiting, dict(completed, id='last')]
        harness.armed = True
        harness.due = app.dt.datetime.now()
        harness.launch = Mock()

        harness.tick()

        harness.launch.assert_called_once_with(waiting)
        self.assertEqual(skipped_retry['status'], '等待重試')
        waiting['status'] = '完成'
        harness.tick()
        self.assertFalse(harness.armed)

    def test_skip_round_trip_preserves_completed_status_and_progress(self):
        harness = Harness()
        row = dict(task(self.root), status='完成', count=2)
        harness.tasks = [row]
        harness.selected = lambda: row
        harness.toggle_skip()

        loaded = Harness()
        loaded._load()
        saved = loaded.tasks[0]
        self.assertTrue(saved['skipped'])
        self.assertEqual(saved['status'], '完成')
        self.assertEqual(saved['count'], 2)

        loaded.selected = lambda: saved
        loaded.toggle_skip()
        self.assertFalse(saved['skipped'])
        self.assertEqual(saved['status'], '完成')

    def test_picker_starts_at_this_tasks_output_or_existing_parent(self):
        existing = self.root / 'current output'
        existing.mkdir()
        self.assertEqual(app.output_picker_directory(str(existing)), str(existing))
        missing = existing / 'future' / 'frames'
        self.assertEqual(app.output_picker_directory(str(missing)), str(existing))

    def test_blend_picker_uses_current_project_path(self):
        project = self.root / 'project'
        project.mkdir()
        blend = project / 'scene.blend'
        self.assertEqual(app.blend_picker_options(str(blend)), {
            'initialdir': str(project), 'initialfile': blend.name,
        })
        self.assertEqual(app.blend_picker_options(str(project / 'missing' / blend.name)), {
            'initialdir': str(project),
        })

    def test_hide_window_keeps_active_queue_and_renderer(self):
        harness = Harness()
        harness.tray = Mock(available=True)
        harness.withdraw = Mock()
        harness.close = Mock()
        harness.current = active = task(self.root)
        harness.armed = True
        harness.hide_window()
        harness.withdraw.assert_called_once_with()
        harness.close.assert_not_called()
        self.assertTrue(harness.armed)
        self.assertIs(harness.current, active)

    def test_tray_exit_uses_existing_close_guard(self):
        harness = Harness()
        harness.show_window = Mock()
        harness.close = Mock()
        harness.exit_from_tray()
        harness.show_window.assert_called_once_with()
        harness.close.assert_called_once_with()

    def test_tray_accepts_legacy_and_version_four_clicks(self):
        import ctypes
        import importlib.util
        from collections import deque

        module_path = app.BASE / 'windows_tray.py'
        spec = importlib.util.spec_from_file_location('test_windows_tray_module', module_path)
        module = importlib.util.module_from_spec(spec)
        with patch.object(ctypes, 'WINFUNCTYPE', ctypes.CFUNCTYPE, create=True):
            spec.loader.exec_module(module)
        tray = module.WindowsTray.__new__(module.WindowsTray)
        tray.actions = deque()
        tray.window = 1
        tray.root = Mock()
        tray.show_foreground = Mock()
        tray.open_menu = Mock()
        for event in (0x0202, (1 << 16) | 0x0400, (1 << 16) | 0x007b):
            self.assertEqual(tray.window_proc(1, tray.ICON_EVENT, 0, event), 0)
        self.assertEqual(list(tray.actions), ['show', 'menu'])
        tray.drain_actions()
        tray.show_foreground.assert_called_once_with()
        tray.open_menu.assert_called_once_with()

    def test_completely_closing_refuses_while_rendering(self):
        harness = Harness()
        harness.current = active = task(self.root)
        harness.armed = True
        harness.destroy = Mock()
        with patch.object(app.messagebox, 'showinfo') as message:
            harness.close()
        message.assert_called_once()
        harness.destroy.assert_not_called()
        self.assertIs(harness.current, active)
        self.assertTrue(harness.armed)

    def test_ui_theme_toggle_updates_and_saves_choice(self):
        harness = Harness()
        harness.apply_ui_theme = Mock()
        harness.runtime_save = Mock()
        self.assertEqual(harness.queue_payload()['ui_theme'], 'dark')
        harness.toggle_ui_theme()
        self.assertEqual(harness.queue_payload()['ui_theme'], 'light')
        harness.toggle_ui_theme()
        self.assertEqual(harness.queue_payload()['ui_theme'], 'dark')
        self.assertEqual(harness.apply_ui_theme.call_count, 2)
        self.assertEqual(harness.runtime_save.call_count, 2)
