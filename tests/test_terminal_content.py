"""Graphical and terminal results share public data, display cursors and clipboard text."""

import asyncio
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from launch import Deck
from textual.events import Paste

from deck.formatting import format_diff, format_message, format_plan
from deck.model import PaneState
from deck.terminal_content import _native_copy, latest_result
from deck.views import transcript


class RichResults(unittest.TestCase):
    def test_graphite_cache_is_separate_from_classic(self):
        source = "# Result\n- Visible"
        classic = format_message(source)
        graphite = format_message(source, graphite=True)
        self.assertEqual(classic.plain, graphite.plain)
        self.assertNotEqual(classic.spans, graphite.spans)
        self.assertEqual(classic.spans, format_message(source).spans)

    def test_compact_diff_and_full_history(self):
        pane = PaneState(0, ".")
        pane.add({"id": "a", "type": "fileChange", "changes": [{
            "path": "src/sample.txt",
            "diff": "--- a\n+++ b\n@@ -1 +1 @@\n-before\n+after\n+second\n+third\n+fourth",
        }]})
        short = transcript(pane, "compact", "auto", graphite=True)
        self.assertIn("+4  −1", short.plain)
        self.assertIn("src/sample.txt", short.plain)
        self.assertIn("/diff", short.plain)
        self.assertNotIn("fourth", short.plain)
        full = transcript(pane, "full", "auto", graphite=True)
        self.assertIn("+fourth", full.plain)
        self.assertNotIn("src/sample.txt", transcript(pane, "quiet", "auto").plain)
        colors = {span.style for span in full.spans}
        self.assertTrue({"#a9dfbc", "#f19f93"} <= colors)
        pane.add({"id": "b", "type": "turnDiff", "diff": "-before\n+after"})
        self.assertIn("Changes", transcript(pane, "compact", "auto").plain)
        self.assertLessEqual(len(format_diff("+test\n" * 3000).spans), 512)

    def test_checklists_never_estimate_progress(self):
        self.assertNotIn("checked", format_plan("Check the build").plain)
        plan = "- [x] Installed\n- [ ] Verify\n~~~sh\n- [ ] Ignore\n~~~"
        self.assertIn("1 of 2 checked", format_plan(plan).plain)
        self.assertNotIn("checked", format_plan(plan + "\n… [excerpt]").plain)
        pane = PaneState(0, ".")
        pane.add({"id": "a", "type": "plan", "text": plan})
        pane.add({"id": "b", "type": "commandExecution", "status": "completed",
                  "command": "npm test", "exitCode": 2, "aggregatedOutput": "failed test"})
        feed = transcript(pane, "compact", "auto", graphite=True).plain
        self.assertIn("1 of 2 checked", feed)
        self.assertIn("Tests  Failed · exit 2", feed)
        self.assertIn("failed test", feed)

    def test_copy_uses_result_not_user_input_or_reasoning(self):
        pane = PaneState(0, ".")
        pane.add({"id": "first", "type": "agentMessage", "text": "Correct result"})
        pane.add({"id": "r", "type": "reasoning", "content": ["private"], "summary": ["Public"]})
        pane.add({"id": "next", "type": "userMessage", "content": [{"type": "text", "text": "Draft"}]})
        self.assertEqual(latest_result(pane, None), "Correct result")

    @patch("deck.terminal_content.subprocess.run")
    def test_native_clipboard_uses_stdin_only(self, run):
        text = "First line\n'$(inert)' · ✓"
        for platform in ["win32", "darwin"]:
            with self.subTest(platform=platform), patch("sys.platform", platform):
                with patch.dict("os.environ", {"SystemRoot": str(Path.cwd())}):
                    _native_copy(text)
            self.assertEqual(run.call_args.kwargs["input"], text.encode("utf-8"))
            self.assertNotIn("inert", str(run.call_args.args))
            self.assertFalse(run.call_args.kwargs.get("shell"))


class TerminalInteractions(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        asyncio.get_running_loop().set_debug(False)
        self.enterContext(patch("deck.app.read_file", return_value={}))
        self.enterContext(patch("deck.app.write_file"))
        self.app = Deck(".", layout="adaptive", offline=True)
        self.pane = self.app.engine.board.panes[0]
        self.pane.thread = "current"
        self.panel = self.app.panels[0]

    def reply(self, i):
        self.pane.add({"id": str(i), "type": "agentMessage", "text": f"Reply {i}."})

    async def test_history_is_stable_across_streams_and_paging(self):
        for i in range(90):
            self.reply(i)
        app, pane, panel = self.app, self.pane, self.panel
        async with app.run_test(size=(175, 48)) as pilot:
            await pilot.press("d")
            await pilot.pause(.25)
            self.assertTrue(await pilot.click("#history-0"))
            await pilot.pause(.2)
            self.assertIsNotNone(panel.history)
            self.assertIn("Reply 89.", str(panel.feed.content))
            self.reply(90)
            app.paint()
            self.assertNotIn("Reply 90.", str(panel.feed.content))
            self.assertTrue(await pilot.click("#earlier-0"))
            await pilot.pause(.25)
            self.assertIn("Reply 0.", str(panel.feed.content))
            self.assertNotIn("Reply 10.", str(panel.feed.content))
            with patch("deck.terminal_content._native_copy") as copy:
                self.assertTrue(await pilot.click("#copy-0"))
                await pilot.pause(.2)
                copy.assert_called_once_with("Reply 9.")
            await app.perform_menu("history", 0)
            await pilot.pause(.25)
            self.assertIn("Reply 90.", str(panel.feed.content))
            self.assertIsNone(panel.history)
            self.assertEqual(pane.draft, "d")
            self.assertEqual(panel.editor.text, "d")
            self.assertIs(app.focused, panel.editor)

    async def test_reading_does_not_jump_then_latest_resumes(self):
        for i in range(40):
            self.reply(i)
        panel = self.panel
        async with self.app.run_test(size=(163, 42)) as pilot:
            await pilot.pause(.25)
            await pilot.press("pageup")
            await pilot.pause(.25)
            self.assertTrue(panel.reading)
            before = panel.viewport.scroll_y
            self.reply(50)
            self.app.paint()
            await pilot.pause(.2)
            self.assertEqual(before, panel.viewport.scroll_y)
            self.assertTrue(await pilot.click("#history-0"))
            await pilot.pause(.2)
            self.assertFalse(panel.reading)
            self.assertTrue(panel.viewport.is_vertical_scroll_end)

    async def test_history_expands_overview_then_collapsing_returns_to_summary(self):
        self.reply(3)
        self.reply(4)
        async with self.app.run_test(size=(152, 44)) as pilot:
            await self.app.perform_menu("layout", 0, "overview")
            await pilot.pause(.25)
            self.assertNotIn("Reply 3.", str(self.panel.feed.content))
            await self.app.perform_menu("history", 0)
            await pilot.pause(.2)
            self.assertIn("Reply 3.", str(self.panel.feed.content))
            await self.app.perform_menu("expand", 0)
            await pilot.pause(.2)
            self.assertIsNone(self.panel.history)
            self.assertNotIn("Reply 3.", str(self.panel.feed.content))

    async def test_copy_failure_falls_back_to_terminal_clipboard(self):
        self.reply(2)
        self.app.copy_to_clipboard = Mock()
        async with self.app.run_test(size=(163, 42)) as pilot:
            with patch("deck.terminal_content._native_copy", side_effect=OSError):
                await self.app.perform_menu("copy", 0)
                await pilot.pause(.25)
            self.app.copy_to_clipboard.assert_called_once_with("Reply 2.")

    async def test_closed_thread_does_not_receive_earlier_page(self):
        self.reply(1)
        self.pane.cursor = "earlier"
        async with self.app.run_test(size=(162, 41)) as pilot:
            self.panel.toggle_history()
            self.app.engine.more = AsyncMock(side_effect=lambda pane: self.app.engine.board.empty(0))
            await self.panel.earlier()
            self.app.paint()
            await pilot.pause(.25)
            self.assertIsNone(self.panel.history)
            self.assertNotIn("Reply 1.", str(self.panel.feed.content))

    async def test_text_paste_and_file_confirmation_have_distinct_routes(self):
        async with self.app.run_test(size=(151, 42)) as pilot:
            self.app.post_message(Paste("ordinary text"))
            await pilot.pause(.2)
            self.assertEqual(self.pane.draft, "ordinary text")
            with patch.object(self.app, "menu") as menu:
                self.app.post_message(Paste("C:/sample/demo.txt"))
                await pilot.pause(.2)
                menu.assert_called_once_with("paste-paths", 0, "C:/sample/demo.txt")
            self.assertEqual(self.pane.draft, "ordinary text")

    async def test_mentions_only_trigger_after_whitespace_at_the_end(self):
        async with self.app.run_test(size=(151, 42)) as pilot:
            with patch.object(self.app, "menu") as menu:
                await pilot.press("a", "@", "b", "space")
                self.app.post_message(Paste("read @sample "))
                await pilot.pause(.2)
                menu.assert_not_called()
                await pilot.press("@")
                menu.assert_called_once_with("mention-inline", 0, "a@b read @sample ")
                self.assertEqual(self.panel.editor.text, "a@b read @sample ")

    async def test_only_attachments_can_submit_with_blank_text(self):
        async with self.app.run_test(size=(151, 42)) as pilot:
            with patch.object(self.app, "dispatch", new_callable=AsyncMock) as dispatch:
                await pilot.press("enter")
                dispatch.assert_not_called()
                self.pane.attachments.append({"type": "text", "text": "Example"})
                await pilot.press("enter")
                await pilot.pause(.2)
                dispatch.assert_awaited_once_with(self.pane, "", team=False)
