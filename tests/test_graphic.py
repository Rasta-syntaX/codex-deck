"""Exercise the browser controller with isolated data and no account or browser."""

import asyncio
import base64
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import launch
from deck.graphic import Grid, WORKSPACES
from deck.library import home_dir
from deck.rpc import CodexError


class GraphicTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {"LOCALAPPDATA": self.root}))
        self.grid = Grid(self.root, read_only=True)
        self.engine = self.grid.engine
        self.engine.online = True
        self.engine.configure_models([{"model": "sample", "supportedReasoningEfforts": [
            {"reasoningEffort": "high"}, {"reasoningEffort": "low"},
        ]}])
        self.engine.server.call = AsyncMock()
        self.lead = self.engine.board.panes[0]
        self.addAsyncCleanup(self.engine.close)

    def row(self, slot=0):
        return self.grid.state()["panes"][slot]

    async def action(self, action, row=None, **values):
        row = row or self.row()
        return await self.grid.handle({
            "id": row["id"], "action": action, "route": row["route"],
            "attachmentKey": row["attachmentKey"], **values,
        })

    async def test_real_engine_submission_and_read_only(self):
        self.engine.server.call.side_effect = [
            {"thread": {"id": "real", "cwd": self.root}, "model": "sample"},
            {"turn": {"id": "turn-1"}},
            {},
        ]
        await self.action("draft", text="Review this")
        await self.action("send", text="Review this", team=True)
        self.assertEqual(self.row()["draft"], "")
        self.assertTrue(self.row()["canStop"])
        await self.action("stop")
        start, submit, interrupt = self.engine.server.call.await_args_list
        self.assertEqual(start.args[0], "thread/start")
        self.assertEqual(submit.args[0], "turn/start")
        self.assertIn("3 native subagents", submit.args[1]["input"][0]["text"])
        self.assertIn("read-only", json.dumps(start.args[1]))
        self.assertEqual(interrupt.args, ("turn/interrupt", {"threadId": "real", "turnId": "turn-1"}))

    async def test_failed_and_simultaneous_submits_preserve_new_draft(self):
        started = asyncio.Event()
        finish = asyncio.Event()

        async def submit(*args, **kwargs):
            started.set()
            await finish.wait()
            raise CodexError("Offline")

        self.engine.submit = submit
        row = self.row()
        await self.action("draft", text="Old")
        first = asyncio.create_task(self.action("send", row, text="Old"))
        await started.wait()
        with self.assertRaises(ValueError):
            await self.action("send", row, text="Old")
        await self.action("draft", text="New")
        finish.set()
        with self.assertRaises(CodexError):
            await first
        self.assertEqual(self.row()["draft"], "New")

    async def test_reject_late_stop_and_steer(self):
        self.lead.thread = "thread"
        self.lead.turn = "before"
        self.lead.owned = True
        row = self.row()
        self.lead.turn = "after"
        for action in ("send", "stop"):
            with self.assertRaisesRegex(ValueError, "turn changed"):
                await self.action(action, row, text="Do it")
        self.lead.owned = False
        with self.assertRaisesRegex(ValueError, "active turn"):
            await self.action("stop")
        self.engine.server.call.assert_not_awaited()

    async def test_project_and_session_identity(self):
        self.engine.server.projects = AsyncMock(return_value=[
            {"id": "sample", "name": "New folder", "roots": [{"path": self.root}]}])
        old = self.row()
        project, = await self.action("projects")
        await self.action("project", key=project["key"])
        self.assertEqual(self.row()["project"], "New folder")
        with self.assertRaises(ValueError):
            await self.action("send", old, text="Wrong project")
        self.engine.server.recent = AsyncMock(return_value={
            "data": [{"id": "demo", "name": "Pick me", "cwd": self.root}]})
        self.engine.server.history = AsyncMock(return_value={"data": []})
        session, = await self.action("sessions")
        await self.action("session", key=session["key"])
        self.assertEqual(self.row()["thread"], "demo")
        self.assertNotEqual(self.row()["id"], old["id"])
        with self.assertRaisesRegex(ValueError, "destination changed"):
            await self.action("draft", old, text="Other chat")
        with self.assertRaises(ValueError):
            await self.action("project", key=project["key"])
        self.engine.server.call.assert_not_awaited()

    async def test_model_and_helper_routing(self):
        with self.assertRaises(ValueError):
            await self.action("model", model="unknown", effort="low")
        await self.action("model", model="sample", effort="low")
        self.assertEqual(self.lead.effort, "low")
        self.lead.thread, self.lead.turn, self.lead.owned = "lead", "1", True
        stale = self.row(1)
        self.engine.board.attach_agent({"id": "helper", "parentThreadId": "lead", "name": "Mobile"})
        self.assertTrue(self.row(1)["child"])
        with self.assertRaises(ValueError):
            await self.action("send", stale, text="Lost")
        await self.action("send", self.row(1), text="Continue")
        result = self.engine.server.call.await_args.args
        self.assertEqual(result[0], "turn/steer")
        self.assertEqual(result[1]["threadId"], "lead")
        self.assertIn("(helper): Continue", result[1]["input"][0]["text"])

    async def test_explicit_draft_recovery_and_replacement_guards(self):
        row = self.row()
        await self.action("draft", text="Private draft")
        with self.assertRaises(ValueError):
            await self.action("new")
        args = dict(layout="focus", slot=0, sizes={"x": [1.3, 0.7]})
        await self.action("save", name="default", **args)
        path = home_dir() / WORKSPACES
        self.assertNotIn("Private draft", path.read_text())
        await self.action("save", name="draft", drafts={row["id"]: "Private draft"}, **args)
        with self.assertRaises(ValueError):
            await self.action("load", name="default")
        await self.action("draft", text="")
        self.assertEqual(await self.action("load", name="draft"), args)
        self.assertNotEqual(self.row()["id"], row["id"])
        self.assertEqual(self.row()["draft"], "Private draft")
        await self.action("forget", name="draft")
        self.assertEqual(await self.action("workspaces"), ["default"])
        self.engine.server.call.assert_not_awaited()

    async def test_corrupt_workspace_cannot_replace_board(self):
        await self.action("save", name="sample", layout="adaptive", slot=0)
        path = home_dir() / WORKSPACES
        saved = json.loads(path.read_text())
        del saved["sample"]["layout"]
        path.write_text(json.dumps(saved))
        with self.assertRaises(ValueError):
            await self.action("load", name="sample")
        self.assertIs(self.engine.board.panes[0], self.lead)

    async def test_upload_selection_and_stale_removal(self):
        for data in (b"A", b"B", b"C"):
            await self.action("upload", name="../../test.md", data=base64.b64encode(data).decode())
        self.assertEqual(len(list((home_dir() / "uploads").glob("*.md"))), 3)
        before = self.row()
        self.assertEqual(await self.action("document", before, index=1), {"text": "B", "more": False})
        await self.action("remove", before, index=0)
        with self.assertRaisesRegex(ValueError, "attachments changed"):
            await self.action("remove", before, index=1)
        self.assertEqual(self.row()["attachments"], before["attachments"][1:])
        with self.assertRaisesRegex(ValueError, "attachments changed"):
            await self.action("send", before, text="Review")
        with self.assertRaises(ValueError):
            await self.action("upload", name="bad.exe", data="Qw==")
        with self.assertRaises(ValueError):
            await self.action("picture", key=__file__)
        self.engine.server.call.assert_not_awaited()

    async def test_unchanged_grid_skips_payload_until_new_activity(self):
        first = await self.action("state")
        self.assertIsNone(await self.action("state", version=first["version"]))
        self.lead.log("New activity")
        second = await self.action("state", version=first["version"])
        self.assertNotEqual(first["version"], second["version"])
        self.assertEqual(second["panes"][0]["items"][0]["text"], "New activity")

    async def test_earlier_page_does_not_change_latest(self):
        for n in range(95):
            self.lead.log("Row " + str(n))
        latest = self.row()
        self.assertTrue(latest["more"])
        earlier = await self.action("more", before=latest["items"][0]["key"])
        self.assertEqual(earlier["items"][0]["text"], "Row 0")
        self.assertEqual(latest["items"], self.row()["items"])

    def test_gui_launcher(self):
        with patch.object(sys, "argv", ["codex-deck", "--gui", "--layout", "equal", "--read-only"]), \
                patch("deck.native.launch") as run:
            launch.main()
            run.assert_called_once()
            args = run.call_args.args[1]
            self.assertEqual(args.layout, "equal")
            self.assertTrue(args.read_only)
