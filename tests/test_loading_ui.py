"""Mounted terminal loading states, with the server held at each fetch boundary."""

import asyncio
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from launch import Deck
from deck.views import Sessions
from textual.widgets import Input, OptionList, Static


class LoadingUI(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        asyncio.get_running_loop().set_debug(False)
        self.enterContext(patch("deck.app.read_file", return_value={}))
        self.enterContext(patch("deck.app.write_file"))
        self.app = Deck("Sample", layout="equal", offline=True)
        self.app.show_details = True
        self.engine = self.app.engine
        self.engine.online = True
        self.panel = self.app.panels[0]
        self.pane = self.engine.board.panes[0]

    def delay_history(self):
        pending = asyncio.get_running_loop().create_future()

        async def fetch(*args, **kwargs):
            return await pending

        self.engine.server.history = fetch
        return pending

    async def test_initial_loading_replaces_starters_then_clears_without_a_pane_revision(self):
        self.engine.starting = True
        async with self.app.run_test(size=(170, 44)) as pilot:
            await pilot.pause()
            self.app.paint()
            for panel in self.app.panels:
                self.assertEqual(str(panel.feed.content), "Loading sessions…")
                self.assertNotIn("Choose project", str(panel.meta.content))
                self.assertFalse(panel.editor.placeholder)
                self.assertNotIn("Ready", str(panel.header_line.content))
            self.assertIn("Loading", str(self.app.details.summary.content))
            self.assertNotIn("—", str(self.app.details.summary.content))
            self.engine.starting = False
            self.app.paint()
            self.assertNotIn("Loading", str(self.panel.feed.content))
            self.assertTrue(self.panel.editor.placeholder)
            self.assertNotIn("Loading", str(self.app.details.summary.content))
            self.assertEqual(self.app.details.agents.option_count, 4)

    async def test_opening_session_then_empty_result(self):
        pending = self.delay_history()
        async with self.app.run_test(size=(150, 40)) as pilot:
            task = self.engine.schedule(self.engine.pick(0, {"id": "saved"}, children=False))
            await pilot.pause()
            self.app.paint()
            self.assertEqual(str(self.panel.feed.content), "Loading conversation…")
            self.assertNotIn("Loading", str(self.app.panels[1].feed.content))
            pending.set_result({"data": []})
            await task
            self.app.paint()
            self.assertIn("No saved messages", str(self.panel.feed.content))

    async def test_history_retains_visible_messages_while_earlier_page_loads(self):
        self.pane.thread = "saved"
        self.pane.add({"id": "latest", "type": "agentMessage", "text": "Recent reply"})
        self.pane.cursor = "next"
        pending = self.delay_history()
        async with self.app.run_test(size=(184, 44)) as pilot:
            self.panel.toggle_history()
            task = self.engine.schedule(self.panel.earlier())
            await pilot.pause()
            self.app.paint()
            self.assertIn("Recent reply", str(self.panel.feed.content))
            self.assertIn("Loading", str(self.panel.earlier_button.content))
            pending.set_result({"data": [{"id": "old", "items": [
                {"id": "prior", "type": "agentMessage", "text": "Earlier reply"}
            ]}]})
            await task
            self.app.paint()
            self.assertIn("Earlier reply", str(self.panel.feed.content))
            self.assertNotIn("Loading", str(self.panel.earlier_button.content))

    async def test_picker_search_and_paging_report_loading_until_results_arrive(self):
        calls = asyncio.Queue()

        async def recent(term, cursor, limit):
            result = asyncio.get_running_loop().create_future()
            calls.put_nowait(result)
            return await result

        self.engine.server.recent = recent
        async with self.app.run_test(size=(140, 40)) as pilot:
            picker = Sessions(self.engine)
            await self.app.push_screen(picker)
            info = picker.query_one("#result-info", Static)
            options = picker.query_one("#sessions", OptionList)
            pending = await asyncio.wait_for(calls.get(), 3)
            self.assertIn("Loading sessions", str(info.content))
            pending.set_result({"data": []})
            await pilot.pause()
            self.assertIn("No matching sessions", str(info.content))
            picker.query_one("#search", Input).value = "project"
            await pilot.pause()
            self.assertIn("Loading sessions", str(info.content))
            pending = await asyncio.wait_for(calls.get(), 3)
            pending.set_result({"data": [{"id": "project one"}], "nextCursor": "next"})
            await pilot.pause()
            self.assertEqual(options.option_count, 2)
            picker.refresh_list(more=True)
            pending = await asyncio.wait_for(calls.get(), 3)
            self.assertIn("Loading more sessions", str(info.content))
            self.assertEqual(len(picker.rows), 1)
            pending.set_exception(OSError("Connection interrupted"))
            await pilot.pause()
            self.assertIn("Connection interrupted", str(info.content))
            self.assertEqual(options.option_count, 2)
            picker.refresh_list(more=True)
            pending = await asyncio.wait_for(calls.get(), 3)
            pending.set_result({"data": [{"id": "project two"}]})
            await pilot.pause()
            self.assertEqual(len(picker.rows), 2)
            self.assertNotIn("Loading", str(info.content))
