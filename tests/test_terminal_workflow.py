"""Terminal-only context review, search, alerts and opt-in workspace recovery."""

import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from launch import Deck
from deck.commands import Excerpt, Picker, searchable_items
from deck.library import write_file
from deck.model import Question
from deck.rpc import CodexError
from deck.views import Ask
from deck.workflow import GRAPHICAL_WORKSPACES, snapshot, workspaces


class TerminalWorkflow(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        asyncio.get_running_loop().set_debug(False)
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {"LOCALAPPDATA":root}))
        self.app = Deck(root, offline=True)
        self.app.notice = Mock()
        self.engine = self.app.engine
        self.engine.submit = AsyncMock()
        self.lead, self.qa = self.engine.board.panes[:2]
        self.lead.name, self.qa.name = "Lead", "Testing"
        self.qa.add({"id":"r", "type":"agentMessage", "text":"Check the chart on mobile."})

    async def test_at_mention_is_reviewed_and_cancel_preserves_text(self):
        app = self.app
        async with app.run_test(size=(118, 36)) as pilot:
            editor = app.panels[0].editor
            editor.load_text("@Testing")
            await pilot.pause()
            await pilot.press("enter")
            await pilot.pause()
            self.assertIsInstance(app.screen, Picker)
            self.assertEqual(app.screen.initial, "Testing")
            await pilot.press("enter")
            await pilot.pause()
            self.assertIsInstance(app.screen, Ask)
            await pilot.press("escape")
            await pilot.pause()
            self.assertEqual(editor.text, "@Testing")
            await pilot.press("enter", "enter")
            await pilot.pause()
            self.assertTrue(await pilot.click("#answer-0"))
            await pilot.pause()
            self.assertIn("Check the chart", editor.text)
            self.assertEqual(editor.text, self.lead.draft)
            self.assertFalse(editor.text.startswith("@"))
            self.engine.submit.assert_not_awaited()

    async def test_palette_finds_message_beyond_excerpt_without_private_fields(self):
        self.qa.add({"id":"s","type":"reasoning","summary":["Public note"],"text":"PRIVATE_REASONING"})
        self.qa.add({"id":"t","type":"agentMessage","text":"more "*65+"roundtrip"})
        self.qa.add({"id":"u","type":"fileChange","changes":[{"path":"chart.py","diff":"+test"}]})
        self.qa.add({"id":"v","type":"mcpToolCall","result":{"content":[
            {"type":"image","data":"HIDDEN_DATA"},{"type":"text","text":"api_key=testvalue"},
        ]}})
        rows = searchable_items(self.engine.board,"palette")
        item_text = " ".join(body for _,_,body in rows)
        for hidden in ("PRIVATE_REASONING","HIDDEN_DATA","testvalue"):
            self.assertNotIn(hidden,item_text)
        self.assertIn("Public note",item_text)
        self.assertIn("chart.py",item_text)
        async with self.app.run_test(size=(110,36)) as pilot:
            await pilot.press("ctrl+k")
            await pilot.pause()
            picker = self.app.screen
            picker.filter_rows("roundtrip Testing")
            self.assertEqual(len(picker.matches),1)
            self.assertIsInstance(picker.matches[0][0],Excerpt)
            self.assertIn("roundtrip",picker.matches[0][0].text)
            picker.filter_rows("Agent Testing")
            self.assertIs(picker.matches[0][0],self.qa)
            await pilot.press("escape")

    async def test_inline_at_preserves_existing_draft_and_palette_changes_layout(self):
        app = self.app
        async with app.run_test(size=(120, 36)) as pilot:
            await pilot.press("s", "e", "e", "space", "at")
            await pilot.pause()
            self.assertIsInstance(app.screen, Picker)
            await pilot.press("t", "e", "s", "t", "enter")
            await pilot.pause()
            self.assertIsInstance(app.screen, Ask)
            self.assertTrue(await pilot.click("#answer-0"))
            await pilot.pause()
            text = self.lead.draft
            self.assertTrue(text.startswith("see "))
            self.assertIn("Check the chart",text)
            await pilot.press("ctrl+k", "e", "q", "u", "a", "l", "enter")
            await pilot.pause()
            self.assertEqual(app.arrangement,"equal")
            self.assertEqual(self.lead.draft,text)
            self.engine.submit.assert_not_awaited()

    async def test_share_snapshot_appends_to_correct_draft_and_rejects_replacement(self):
        async with self.app.run_test(size=(100,35)) as pilot:
            editor = self.app.panels[0].editor
            editor.load_text("Already typed")
            await pilot.pause()
            async def choose(screen):
                if isinstance(screen, Ask):
                    self.qa.items["r"]["text"] = "Updated after review"
                    return "add"
                return screen.rows[0][0]
            self.app.dialog = choose
            await self.app.perform_menu("share",1)
            await pilot.pause()
            self.assertIn("Already typed",editor.text)
            self.assertIn("Check the chart",editor.text)
            self.assertNotIn("Updated after review",editor.text)
            original = editor.text
            async def change_target(screen):
                if isinstance(screen,Ask):
                    self.lead.thread = "new thread"
                    return "add"
                return screen.rows[0][0]
            self.app.dialog = change_target
            with self.assertRaises(CodexError):
                await self.app.perform_menu("share",1)
            self.assertEqual(editor.text,original)
            self.engine.submit.assert_not_awaited()

    async def test_only_new_requests_ring_and_log_contains_no_request_text(self):
        self.app.bell = Mock()
        self.app.observe_activity()
        self.qa.questions["first"] = Question("first","Confidential",())
        self.app.observe_activity()
        self.app.bell.assert_not_called()
        await self.app.perform_menu("alerts",0,"on")
        self.app.observe_activity()
        self.qa.questions["second"] = Question("second","Private value",())
        self.app.observe_activity()
        self.app.observe_activity()
        self.qa.questions.clear()
        self.app.observe_activity()
        self.app.bell.assert_called_once()
        rows = [row for _,row in self.app._activity_log]
        self.assertTrue(any("Needs input" in row for row in rows))
        self.assertNotIn("Confidential",str(rows))
        self.assertNotIn("Private value",str(rows))
        await self.app.perform_menu("alerts",0,"off")
        for i in range(210):
            self.qa.set_status("Working" if i%2 else "Done")
            self.app.observe_activity()
        self.assertEqual(len(self.app._activity_log),200)

    async def test_opt_in_workspace_drafts_layout_and_no_auto_send(self):
        app = self.app
        app.dialog = AsyncMock(side_effect=[False,True])
        self.qa.draft = "Keep this\nsecond line "
        self.qa.attachments.append({"type":"text","text":"Excluded attachment"})
        app.column_sizes, app.row_sizes, app.grid_locked = [63,37],[54,46],True
        await app.workflow_menu("workspace",0,"save Default")
        await app.workflow_menu("workspace",0,"save-drafts Cancelled")
        await app.workflow_menu("workspace",0,"save-drafts Approved")
        saved = workspaces()
        self.assertNotIn("Cancelled",saved)
        self.assertNotIn("Keep this",json.dumps(saved["Default"]))
        self.assertNotIn("Excluded attachment",json.dumps(saved))
        self.assertEqual(saved["Approved"]["panes"][1]["draft"],self.qa.draft)
        self.qa.draft = ""
        self.qa.attachments.clear()
        app.column_sizes, app.row_sizes, app.grid_locked = [],[],False
        async with app.run_test(size=(130,38)) as pilot:
            await app.workflow_menu("workspace",0,"load Approved")
            await pilot.pause()
            self.assertEqual(self.engine.board.panes[1].draft,"Keep this\nsecond line ")
            self.assertEqual(app.panels[1].editor.text,"Keep this\nsecond line ")
            self.assertEqual(app.column_sizes,[63,37])
            self.assertEqual(app.row_sizes,[54,46])
            self.assertTrue(app.grid_locked)
            self.engine.submit.assert_not_awaited()

    async def test_rejects_malformed_or_sensitive_drafts_before_swapping(self):
        self.qa.draft = "password=testing-example"
        with self.assertRaises(CodexError):
            snapshot(self.app,drafts=True)
        self.qa.draft = ""
        for invalid in (["secret"], "x"*128001, "\x00"):
            record = snapshot(self.app)
            record["panes"][0]["draft"] = invalid
            with self.assertRaises(CodexError):
                await self.app.restore_workspace(record)
            self.assertIs(self.engine.board.panes[1],self.qa)

    async def test_open_graphical_snapshot_keeps_original_and_recovers_focus(self):
        record = snapshot(self.app)
        record.update(layout="focus",selected=1,sizes={"f":[1.2,0.8]})
        record["panes"][1]["draft"] = "Keep this"
        write_file(GRAPHICAL_WORKSPACES,{"Previous":record})
        self.app.dialog = AsyncMock(side_effect=[None,"skip","all"])
        async with self.app.run_test(size=(140, 38)) as pilot:
            await self.app.workflow_menu("workspace",0,"load-grid Previous")
            self.assertIs(self.engine.board.panes[0],self.lead)
            await self.app.workflow_menu("workspace",0,"load-grid Previous")
            await pilot.pause()
            self.assertFalse(self.engine.board.panes[1].draft)
            self.assertEqual((self.app.arrangement,self.app.expanded,self.app.split),("lead",1,60))
            await self.app.workflow_menu("workspace",0,"load-grid Previous")
            await pilot.pause()
            self.assertEqual(self.app.panels[1].editor.text,"Keep this")
            self.assertEqual(workspaces(GRAPHICAL_WORKSPACES),{"Previous":record})
            self.assertFalse(workspaces())
            self.engine.submit.assert_not_awaited()
