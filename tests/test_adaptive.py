"""Adaptive and Overview terminal interaction checks with synthetic agent events."""
import asyncio
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from launch import Deck
from deck.workflow import snapshot


def ask(pane):
    pane.add({
        "type": "agentMessage", "id": "decision", "text": "",
        "questions": [{"title": "Choose a chart", "options": ["Bars", "Trend"]}],
    })


class AdaptiveTerminal(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        asyncio.get_running_loop().set_debug(False)
        self.enterContext(patch("deck.app.read_file", return_value={}))
        self.enterContext(patch("deck.app.write_file"))
        self.app = Deck("Fitness app", offline=True)
        self.app.engine.online = True
        self.panes = self.app.engine.board.panes
        for index, pane in enumerate(self.panes):
            pane.thread = str(index)
            pane.name = ["Lead", "Design", "Mobile", "QA"][index]

    async def test_question_takes_space_but_not_focus_or_agent_positions(self):
        app = self.app
        async with app.run_test(size=(150, 45)) as pilot:
            await pilot.pause()
            self.assertFalse(app.details.display)
            self.assertEqual(app.arrangement, "adaptive")
            lead, design, mobile, qa = app.panels
            self.assertGreater(lead.size.width, design.size.width)
            self.assertGreater(lead.size.height, mobile.size.height)
            self.panes[1].set_status("Done")
            self.panes[2].set_status("Working")
            ask(self.panes[3])
            app.paint()
            await pilot.pause()
            self.assertEqual(app.order, (0, 1, 2, 3))
            self.assertIs(app.focused, lead.editor)
            self.assertIn("Needs you", str(qa.header_line.content))
            self.assertGreater(qa.size.width, mobile.size.width)
            self.assertGreater(qa.size.height, design.size.height)
            await pilot.press("alt+2")
            await pilot.pause()
            self.assertGreater(design.size.height, qa.size.height)
            self.assertTrue(qa.has_class("waiting"))
            await pilot.press("alt+4", "f12")
            await pilot.pause()
            self.assertEqual(app.details.agents.highlighted, 3)
            self.assertIs(app.focused, qa.editor)
            self.panes[3].questions.clear()
            self.panes[3].change()
            app.paint()
            self.assertFalse(qa.question.display)

    async def test_live_request_preserves_editing_and_opens_approval_directly(self):
        app = self.app
        app.engine.server.send = AsyncMock()
        async with app.run_test(size=(164, 42)) as pilot:
            await pilot.press("alt+3", "d", "r")
            await pilot.pause()
            before = [p.region for p in app.panels]
            self.panes[1].turn = "question-turn"
            app.engine.receive({
                "method": "item/commandExecution/requestApproval", "id": 232,
                "params": {
                    "turnId": "question-turn", "threadId": "1", "command": "git status",
                },
            })
            await pilot.pause(.3)
            await pilot.press("a", "f", "t")
            self.assertEqual(before, [p.region for p in app.panels])
            self.assertEqual(self.panes[2].draft, "draft")
            self.assertIs(app.focused, app.panels[2].editor)
            self.assertIn("Run command", str(app.panels[1].question.content))
            self.assertTrue(await pilot.click("#question-1"))
            await pilot.pause()
            self.assertIn("Run command", app.screen.heading)
            self.assertIn("git status", app.screen.body)
            await pilot.press("escape")
            app.engine.receive({
                "method": "serverRequest/resolved",
                "params": {"threadId": "1", "requestId": 232},
            })
            await pilot.pause(.25)
            self.assertFalse(app.panels[1].question.display)
            self.assertEqual(self.panes[2].draft, "draft")
            app.engine.server.send.assert_not_awaited()

    async def test_decision_precedes_failure_then_releases_priority(self):
        app = self.app
        async with app.run_test(size=(130, 42)) as pilot:
            self.panes[2].set_status("Failed")
            app.paint()
            self.assertEqual(app.emphasis, 2)
            ask(self.panes[1])
            app.paint()
            self.assertEqual(app.emphasis, 1)
            self.panes[1].questions.clear()
            self.panes[1].change()
            app.paint()
            self.assertEqual(app.emphasis, 2)
            self.panes[2].set_status("Done")
            await pilot.pause(.25)
            self.assertEqual(app.emphasis, 0)
            self.assertIs(app.focused, app.panels[0].editor)

    async def test_overview_condenses_and_restores_history(self):
        app = self.app
        self.panes[0].log("previous message")
        self.panes[0].log("final update")
        async with app.run_test(size=(130, 38)) as pilot:
            await pilot.press("x")
            await app.perform_menu("layout", 0, "overview")
            await pilot.pause(.25)
            lead = app.panels[0]
            self.assertIn("final update", str(lead.feed.content))
            self.assertNotIn("previous message", str(lead.feed.content))
            await pilot.press("ctrl+e")
            await pilot.pause(.25)
            self.assertIn("previous message", str(lead.feed.content))
            await pilot.press("ctrl+e")
            await pilot.pause(.25)
            self.assertNotIn("previous message", str(lead.feed.content))
            await app.perform_menu("layout", 0, "grid")
            await pilot.pause(.25)
            self.assertIn("previous message", str(lead.feed.content))
            self.assertEqual(lead.editor.text, "x")
            self.assertFalse(app.engine.board.stable_order)

    async def test_pin_growth_and_tight_resize_keep_editor_reachable(self):
        app = self.app
        async with app.run_test(size=(145, 44)) as pilot:
            self.panes[3].pinned = True
            app.engine.board.ensure_capacity(7)
            app.paint()
            await pilot.pause(.3)
            self.assertEqual(app.order, (0, 3, 1, 2, 4, 5, 6, 7, 8))
            await pilot.press("alt+2", "q")
            self.assertEqual(self.panes[3].draft, "q")
            await pilot.resize_terminal(78, 22)
            await pilot.pause(.25)
            self.assertTrue(all(p.editor.region.height >= 1 for p in app.panels))
            await pilot.resize_terminal(60, 15)
            await pilot.pause(.25)
            self.assertEqual([p.slot for p in app.panels if p.display], [3])
            await pilot.press("alt+9", "w")
            await pilot.resize_terminal(175, 64)
            await pilot.pause(.3)
            self.assertEqual(self.panes[8].draft, "w")
            self.assertGreater(app.panels[8].region.width, app.panels[0].region.width)
            self.assertIs(app.focused, app.panels[8].editor)

    async def test_workspace_restores_pins_stable_positions_and_keyboard_routing(self):
        app = self.app
        for pane in self.panes:
            pane.thread, pane.cwd = "", str(Path.cwd())
        app.engine.online = False
        async with app.run_test(size=(145, 44)) as pilot:
            self.panes[3].pinned = True
            app.action_pane(2)
            record = snapshot(app)
            self.panes[3].pinned = False
            await app.perform_menu("layout", 0, "grid")
            await app.restore_workspace(record)
            await pilot.pause(.25)
            self.assertEqual(app.arrangement, "adaptive")
            self.assertTrue(app.engine.board.stable_order)
            self.assertTrue(app.engine.board.panes[3].pinned)
            app.engine.board.panes[2].set_status("Working")
            app.paint()
            self.assertEqual(app.order, (0, 3, 1, 2))
            self.assertEqual(app.selected, 2)
            self.assertIs(app.focused, app.panels[2].editor)
            await pilot.press("alt+2", "q")
            self.assertEqual(app.engine.board.panes[3].draft, "q")

    def test_saved_grid_and_details_are_respected(self):
        with patch("deck.app.read_file", return_value={"layout": "grid", "details": True}):
            app = Deck(".", offline=True)
            self.assertEqual(app.arrangement, "grid")
            self.assertTrue(app.show_details)
