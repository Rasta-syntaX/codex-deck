"""Exercise the installed terminal's layout controls without a Codex connection."""

import asyncio
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from launch import Deck
from deck.rpc import CodexError
from deck.terminal_grid import _proportions
from deck.views import Ask
from deck.workflow import snapshot


class GridControls(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        asyncio.get_running_loop().set_debug(False)
        self.enterContext(patch("deck.app.read_file", return_value={}))
        self.saved = self.enterContext(patch("deck.app.write_file"))
        self.app = Deck(".", offline=True)
        self.panes = self.app.engine.board.panes

    def test_track_minima_and_corrupt_sizes(self):
        self.assertEqual(_proportions([1, 4, 5], 100, 28), [28, 32, 40])
        self.assertIsNone(_proportions([1, 1, 100], 59, 20))
        self.app.restore_terminal_grid({"columns": ["x", True], "rows": [0, 15], "locked": 1})
        self.assertEqual(self.app.terminal_grid_settings(), {"locked": False, "columns": [], "rows": []})

    async def test_mouse_moves_only_the_grabbed_tracks(self):
        app = self.app
        async with app.run_test(size=(152, 48)) as pilot:
            await pilot.press("a")
            await pilot.pause()
            panel = app.panels[0]
            width, height = panel.region.width, panel.region.height
            await pilot.mouse_down("#panel-0", offset=(width - 1, 4))
            self.assertIsNotNone(app.grid.drag)
            await pilot.hover("#grid", offset=(width - 16, 4))
            await pilot.mouse_up("#grid", offset=(width - 16, 4))
            await pilot.pause()
            self.assertIsNone(app.grid.drag)
            self.assertLess(panel.region.width, width - 10)
            self.assertEqual(panel.region.height, height)
            new_width = panel.region.width
            await pilot.mouse_down("#panel-0", offset=(5, height - 1))
            await pilot.hover("#grid", offset=(5, height - 6))
            await pilot.mouse_up("#grid", offset=(5, height - 6))
            await pilot.pause()
            self.assertLess(panel.region.height, height - 3)
            self.assertEqual(panel.region.width, new_width)
            self.assertIs(app.focused, panel.editor)
            self.assertEqual(panel.editor.text, "a")
            self.assertTrue(self.saved.called)

    async def test_copy_click_and_drag_require_deliberate_review(self):
        app = self.app
        app.engine.submit = AsyncMock()
        source = self.panes[0]
        source.add({"type": "agentMessage", "id": "summary", "text": "Original chart summary"})
        async with app.run_test(size=(166, 46)) as pilot:
            await pilot.pause(.25)
            copy = app.panels[0].copy_button
            with patch.object(app.panels[0], "copy_latest") as clicked:
                self.assertTrue(await pilot.click(copy))
                await pilot.pause()
                clicked.assert_called_once()
                self.assertIsNone(app.grid.share)
                await pilot.mouse_down(copy)
                await pilot.hover("#panel-1", offset=(5, 5))
                self.assertTrue(app.panels[1].has_class("drop-target"))
                source.add({"type": "agentMessage", "id": "summary", "text": "New chart summary"})
                await pilot.mouse_up("#panel-1", offset=(5, 5))
                await pilot.pause()
                self.assertIsInstance(app.screen, Ask)
                self.assertIn("Original chart summary", app.screen.prompt)
                self.assertEqual(self.panes[1].draft, "")
                await pilot.click("#answer-0")
                await pilot.pause()
                self.assertIn("Original chart summary", self.panes[1].draft)
                self.assertNotIn("New chart summary", self.panes[1].draft)
                clicked.assert_called_once()
                self.assertIsNone(app.grid.share)
                app.engine.submit.assert_not_awaited()

    async def test_lock_preserves_size_while_switching_and_survives_restore(self):
        app = self.app
        async with app.run_test(size=(151, 46)) as pilot:
            await pilot.press("ctrl+l")
            await pilot.pause()
            self.assertTrue(app.grid_locked)
            before = [p.region for p in app.panels]
            await pilot.press("alt+4")
            await pilot.pause()
            self.assertEqual([p.region for p in app.panels], before)
            with self.assertRaises(CodexError):
                await app.perform_menu("resize", 3, "35 40")
            await pilot.mouse_down("#panel-0", offset=(before[0].width - 1, 5))
            self.assertIsNone(app.grid.drag)
            await pilot.mouse_up("#panel-0", offset=(before[0].width - 1, 5))
            record = snapshot(app)
            self.assertTrue(record["terminal_grid"]["locked"])
            await pilot.press("ctrl+l")
            await pilot.pause()
            self.assertFalse(app.grid_locked)
            await app.restore_workspace(record)
            await pilot.pause()
            self.assertTrue(app.grid_locked)
            self.assertEqual([p.region for p in app.panels], before)
            self.assertEqual(app.selected, 3)

    async def test_keyboard_size_stays_with_tracks_while_editing(self):
        app = self.app
        async with app.run_test(size=(151, 46)) as pilot:
            await pilot.press("d", "ctrl+t")
            await pilot.pause()
            self.assertIsInstance(app.screen, Ask)
            app.screen.query_one("#answer").value = "37 42"
            await pilot.press("enter")
            await pilot.pause()
            self.assertAlmostEqual(app.panels[0].region.width / 148, .37, delta=.02)
            self.assertAlmostEqual(app.panels[0].region.height / 42, .42, delta=.03)
            self.assertEqual(self.panes[0].draft, "d")
            await pilot.resize_terminal(95, 19)
            await pilot.pause()
            self.assertTrue(all(p.editor.region.height > 0 for p in app.panels))
            await pilot.resize_terminal(151, 46)
            await app.perform_menu("resize", 0, "reset")
            await pilot.pause()
            self.assertGreater(app.panels[0].region.width, app.panels[1].region.width)
            await app.perform_menu("layout", 0, "equal")
            await pilot.pause()
            self.assertLessEqual(abs(app.panels[0].region.width - app.panels[1].region.width), 1)
            self.assertTrue(app.engine.board.stable_order)

    async def test_reading_preserves_view_when_decision_arrives(self):
        app = self.app
        self.panes[0].log("\n".join(str(i) for i in range(100)))
        async with app.run_test(size=(132, 40)) as pilot:
            await pilot.pause(.25)
            await pilot.press("pageup")
            await pilot.pause(.22)
            panel = app.panels[0]
            self.assertTrue(panel.reading)
            y = panel.viewport.scroll_y
            self.panes[1].add({
                "id": "q", "type": "agentMessage", "text": "", "questions": [{"title": "Confirm?"}],
            })
            self.panes[0].log("More output")
            app.paint()
            await pilot.pause(.25)
            self.assertEqual(app.emphasis, 0)
            self.assertEqual(panel.viewport.scroll_y, y)
            self.assertTrue(app.panels[1].question.display)
            panel.viewport.scroll_end(animate=False)
            await pilot.pause(.3)
            self.assertEqual(app.emphasis, 1)

    async def test_review_directs_the_current_agent_only(self):
        app = self.app
        app.engine.server.send = AsyncMock()
        async with app.run_test(size=(148, 41)) as pilot:
            for index in (1, 2):
                self.panes[index].thread = f"thread-{index}"
                self.panes[index].turn = f"turn-{index}"
                await app.handle_request({
                    "id": index, "method": "item/commandExecution/requestApproval",
                    "params": {"threadId": f"thread-{index}", "turnId": f"turn-{index}",
                               "command": f"echo {index}"},
                })
            await pilot.press("alt+3", "x", "ctrl+r")
            await pilot.pause()
            self.assertIn("echo 2", app.screen.body)
            await pilot.click("#inbox-deny")
            await pilot.pause()
            app.engine.server.send.assert_awaited_once_with({"id": 2, "result": {"decision": "decline"}})
            self.assertEqual(app.inbox_count(), 1)
            self.assertEqual(app.panels[2].editor.text, "x")

    async def test_mention_intercepts_before_project_and_keeps_original_text(self):
        app = self.app
        app.mention_draft = AsyncMock()
        app.engine.submit = AsyncMock()
        app.engine.online = app.offer_projects = True
        async with app.run_test(size=(125, 41)) as pilot:
            app.panels[0].editor.load_text("@design")
            await pilot.press("enter")
            await pilot.pause()
            app.mention_draft.assert_awaited_once_with(self.panes[0], "@design")
            app.engine.submit.assert_not_awaited()
            self.assertEqual(app.panels[0].editor.text, "@design")

    async def test_team_shortcut_lead_only_and_regular_enter(self):
        app = self.app
        app.engine.submit = AsyncMock()
        async with app.run_test(size=(127, 42)) as pilot:
            await pilot.press("a", "ctrl+enter")
            await pilot.pause()
            app.engine.submit.assert_awaited_once_with(self.panes[0], "a", force=True)
            self.assertEqual(app.panels[0].editor.text, "")
            app.engine.submit.reset_mock()
            await pilot.press("alt+2", "b", "ctrl+enter")
            await pilot.pause()
            app.engine.submit.assert_not_awaited()
            self.assertEqual(app.panels[1].editor.text, "b")
            await pilot.press("enter")
            await pilot.pause()
            app.engine.submit.assert_awaited_once_with(self.panes[1], "b")

    async def test_attachment_without_prompt_and_failed_retry(self):
        app = self.app
        app.engine.submit = AsyncMock(side_effect=[CodexError("Offline"), None])
        part = {"type": "text", "text": "Local reference: sample.txt", "text_elements": []}
        self.panes[0].attachments.append(part)
        async with app.run_test(size=(125, 42)) as pilot:
            await pilot.press("enter")
            await pilot.pause()
            app.engine.submit.assert_awaited_once_with(self.panes[0], "", inputs=[part])
            self.assertEqual(self.panes[0].attachments, [part])
            await pilot.press("enter")
            await pilot.pause()
            self.assertEqual(self.panes[0].attachments, [])
            await pilot.press("enter")
            self.assertEqual(app.engine.submit.await_count, 2)

    async def test_dismiss_followed_card_is_local_and_scoped_to_the_turn(self):
        app = self.app
        app.engine.answer = AsyncMock()
        app.open_original = AsyncMock()
        for pane in self.panes[1:3]:
            pane.add({"id": "decision", "type": "agentMessage", "text": "",
                      "questions": [{"title": "Choose a chart"}]})
        self.panes[1].child, self.panes[1].thread = True, "child"
        self.panes[2].reference = "ChatGPT/copy"
        async with app.run_test(size=(135, 38)) as pilot:
            await pilot.press("alt+2", "ctrl+r")
            await pilot.pause()
            self.assertTrue(await pilot.click("#answer-1"))
            await pilot.pause()
            self.assertFalse(self.panes[1].questions)
            self.assertTrue(self.panes[1].answered)
            await pilot.press("alt+3", "ctrl+r")
            await pilot.pause()
            self.panes[2].history_turn = "new"
            self.assertTrue(await pilot.click("#answer-1"))
            await pilot.pause()
            self.assertTrue(self.panes[2].questions)
            self.assertFalse(self.panes[2].answered)
            app.engine.answer.assert_not_awaited()
            app.open_original.assert_not_awaited()
