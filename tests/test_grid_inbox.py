"""Exercise the browser approval contract using synthetic Codex events."""

import asyncio
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "vendor"))

from deck.engine import Engine
from deck.grid_inbox import GridInbox
from deck.inbox import ACCESS, COMMAND, FILES, MCP, QUESTIONS
from deck.model import PaneState


class GridInboxTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.engine = Engine(".", Mock(), lambda msg: self.inbox.receive(msg))
        self.engine.online = True
        self.inbox = GridInbox(self.engine)
        self.engine.inbox_event = self.inbox.event
        self.sent = self.engine.server.send = AsyncMock()
        self.lead, self.helper = self.engine.board.panes[:2]
        for pane, thread in [(self.lead, "lead"), (self.helper, "helper")]:
            pane.thread = thread
            pane.turn = "turn"
            pane.draft = thread + " draft"

    def receive(self, method, ident=123, pane=None, **data):
        pane = pane or self.lead
        self.engine.receive({"id": ident, "method": method, "params": {
            "turnId": "turn", "threadId": pane.thread, **data,
        }})
        return self.inbox.rows(pane)

    def reply(self, row, values=None, decision="accept", pane=None, **extra):
        return self.inbox.respond(pane or self.lead, {
            "request": row["id"], "decision": decision, "values": values or [], **extra,
        })

    async def test_commands_are_single_use_and_bound_to_pane_and_decision(self):
        row, = self.receive(COMMAND, command="npm run test")
        self.assertIn("npm run test", row["details"])
        self.assertEqual(row, self.inbox.rows(self.lead)[0])
        with self.assertRaises(ValueError):
            await self.reply(row, pane=self.helper)
        with self.assertRaises(ValueError):
            await self.reply(row, decision="acceptForSession")
        self.sent.assert_not_awaited()
        await self.reply(row, command="different command")
        with self.assertRaises(ValueError):
            await self.reply(row)
        self.assertEqual([], self.receive(COMMAND, command="replay"))
        self.sent.assert_awaited_once_with({"id": 123, "result": {"decision": "accept"}})
        self.assertEqual(self.lead.draft, "lead draft")

    async def test_resolution_disconnect_and_turn_change_expire_tickets(self):
        row, = self.receive(COMMAND, command="echo test")
        self.engine.receive({"method": "serverRequest/resolved", "params": {
            "threadId": "lead", "requestId": 123,
        }})
        with self.assertRaises(ValueError):
            await self.reply(row)
        row, = self.receive(COMMAND, "second", command="echo test")
        self.inbox.event("deck/disconnected", {})
        with self.assertRaises(ValueError):
            await self.reply(row)
        row, = self.receive(COMMAND, "second", command="echo test")
        self.engine.server.process = object()
        with self.assertRaises(ValueError):
            await self.reply(row)
        row, = self.receive(COMMAND, "third", command="echo test")
        self.lead.turn = "next"
        with self.assertRaises(ValueError):
            await self.reply(row)
        legacy, = self.receive(COMMAND, "fourth", command="echo legacy", turnId=None)
        self.lead.finished.add("next")
        self.lead.turn = ""
        with self.assertRaises(ValueError):
            await self.reply(legacy)
        self.assertFalse(self.receive(COMMAND, "fourth", command="echo replay", turnId=None))
        self.sent.assert_not_awaited()

    async def test_permission_payload_comes_only_from_the_original_request(self):
        original = {"network": {"enabled": True}}
        row, = self.receive(ACCESS, permissions=original)
        await self.reply(row, scope="session", permissions={"extra": True})
        self.sent.assert_awaited_once_with({"id": 123, "result": {
            "scope": "turn", "permissions": original,
        }})

    async def test_read_only_and_constrained_decisions_never_grant(self):
        row, = self.receive(COMMAND, command="run me")
        self.engine.read_only = True
        with self.assertRaises(ValueError):
            await self.reply(row)
        await self.reply(self.inbox.rows(self.lead)[0], decision="decline")
        self.sent.assert_awaited_once_with({"id": 123, "result": {"decision": "decline"}})
        self.assertFalse(self.receive(FILES, 42))
        await asyncio.sleep(0)
        self.sent.assert_awaited_with({"id": 42, "result": {"decision": "decline"}})
        self.engine.read_only = False
        self.assertFalse(self.receive(COMMAND, 43, availableDecisions=["acceptForSession", "cancel"]))
        await asyncio.sleep(0)
        self.sent.assert_awaited_with({"id": 43, "result": {"decision": "cancel"}})

    async def test_file_preview_change_invalidates_previous_approval(self):
        self.lead.add({"id": "file", "type": "fileChange",
                       "changes": [{"path": "index.js", "diff": "+ const one = 1"}]})
        row, = self.receive(FILES, itemId="file")
        self.assertIn("+ const one", row["details"])
        self.lead.items["file"]["changes"][0]["diff"] = "+ const two = 2"
        with self.assertRaises(ValueError):
            await self.reply(row)
        self.sent.assert_not_awaited()
        latest, = self.inbox.rows(self.lead)
        self.assertIn("+ const two", latest["details"])
        await self.reply(latest)
        self.sent.assert_awaited_once_with({"id": 123, "result": {"decision": "accept"}})

    async def test_live_questions_map_by_id_and_never_become_text_in_composer(self):
        row, = self.receive(QUESTIONS, questions=[
            {"id": "pick", "question": "Which?", "options": [{"label": "Preview"}]},
            {"id": "private", "question": "Private answer?", "isSecret": True},
        ])
        self.assertTrue(row["fields"][1]["secret"])
        with self.assertRaises(ValueError):
            await self.reply(row, ["No such option", "private"])
        self.sent.assert_not_awaited()
        await self.reply(row, ["Preview", "private"])
        self.sent.assert_awaited_once_with({"id": 123, "result": {"answers": {
            "pick": {"answers": ["Preview"]}, "private": {"answers": ["private"]},
        }}})
        self.assertEqual(self.lead.draft, "lead draft")
        self.assertFalse(self.lead.items)
        self.assertFalse(self.inbox.rows(self.lead))

    async def test_saved_questions_are_routed_once_to_the_original_thread(self):
        self.lead.owned = True
        self.lead.add({"id": "msg", "type": "agentMessage",
                       "questions": [{"title": "Which?", "options": ["First", "Second"]}]})
        row, = self.inbox.rows(self.lead)
        self.engine.server.call = AsyncMock()
        await self.reply(row, ["Another"])
        method, params = self.engine.server.call.await_args.args
        self.assertEqual(method, "turn/steer")
        self.assertEqual(params["threadId"], "lead")
        self.assertIn("Another", params["input"][0]["text"])
        with self.assertRaises(ValueError):
            await self.reply(row, ["Second"])
        self.engine.server.call.assert_awaited_once()
        self.sent.assert_not_awaited()

    async def test_saved_questions_never_retarget_a_reused_slot(self):
        item = {"id": "msg", "type": "agentMessage", "questions": [{"title": "Where?"}]}
        self.lead.add(item)
        row, = self.inbox.rows(self.lead)
        other = self.engine.board.panes[0] = PaneState(0, ".", thread="lead")
        other.add(item)
        with self.assertRaises(ValueError):
            await self.reply(row, ["Here"], pane=other)
        other.child = True
        follow, = self.inbox.rows(other)
        self.assertIn("original chat", follow["details"])
        with self.assertRaises(ValueError):
            await self.reply(follow, ["Here"], pane=other)
        await self.reply(follow, decision="dismiss", pane=other)
        self.assertFalse(self.inbox.rows(other))
        self.assertFalse(other.questions)
        self.assertIn("msg", other.items)
        self.sent.assert_not_awaited()

    async def test_mcp_form_validates_every_value_against_server_schema(self):
        schema = {"type": "object", "required": ["branch"], "properties": {
            "branch": {"type": "string", "enum": ["release", "preview"]},
            "count": {"type": "integer", "minimum": 2},
            "dry": {"type": "boolean"},
            "options": {"type": "array", "items": {"type": "string", "enum": ["a", "b"]}},
        }}
        row, = self.receive(MCP, serverName="Example", mode="form", message="Choose",
                            requestedSchema=schema)
        for values in [[""], ["bad", "", None, []], ["release", "1", True, []],
                       ["release", "2", "yes", []], ["release", "2", False, ["c"]]]:
            with self.assertRaises(ValueError):
                await self.reply(row, values)
        self.sent.assert_not_awaited()
        await self.reply(row, ["release", "2", False, ["b"]])
        self.sent.assert_awaited_once_with({"id": 123, "result": {
            "action": "accept", "_meta": None,
            "content": {"branch": "release", "count": 2, "dry": False, "options": ["b"]},
        }})

    async def test_mcp_url_exposes_only_origin_and_needs_review(self):
        with patch("deck.grid_inbox.webbrowser.open", return_value=True) as launch:
            url = "https://example.org/login?token=private"
            row, = self.receive(MCP, mode="url", message="Authorize", serverName="Example", url=url)
            self.assertIn("example.org", row["accept"])
            self.assertNotIn("private", json.dumps(row))
            launch.assert_not_called()
            await self.reply(row)
            launch.assert_called_once_with(url)
            blocked, = self.receive(MCP, 2, mode="url", message="Authorize",
                                    serverName="Example", url="http://localhost/unsafe")
            self.assertNotIn("accept", blocked)
            with self.assertRaises(ValueError):
                await self.reply(blocked)
            launch.assert_called_once()

    async def test_invalid_tool_forms_cannot_collect_unsupported_inputs(self):
        row, = self.receive(MCP, mode="form", message="Secret?", serverName="Example",
                            requestedSchema={"type": "object", "properties": {"api_key": {"type": "string"}}})
        self.assertFalse(row["fields"])
        self.assertNotIn("accept", row)
        await self.reply(row, decision="decline")
        self.sent.assert_awaited_once_with({"id": 123, "result": {
            "action": "decline", "_meta": None, "content": None,
        }})
