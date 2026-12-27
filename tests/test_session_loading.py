"""Exercise the grid while a session read is still outstanding."""

import asyncio
import sys
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "vendor")]

from deck import graphic
from deck.engine import Engine
from deck.rpc import CodexError


class SessionLoadingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.grid = graphic.Grid(str(ROOT))
        self.engine = self.grid.engine
        self.engine.online = True
        self.panes = self.engine.board.panes
        self.addAsyncCleanup(self.engine.close)

    def labels(self):
        return [pane.get("loading", "") for pane in self.grid.state()["panes"]]

    async def test_opening_saved_conversation_until_error(self):
        async def history(*args):
            self.assertEqual(self.labels(), ["Loading conversation…", "", "", ""])
            raise CodexError("history unavailable")

        self.engine.server.history = history
        with self.assertRaisesRegex(CodexError, "unavailable"):
            await self.engine.pick(0, {"id": "previous"})
        self.assertFalse(any(self.labels()))
        self.assertTrue(self.panes[0].available)

    async def test_manual_latest_skips_existing_chat_and_draft_and_clears_on_cancel(self):
        self.panes[0].thread = "visible"
        self.panes[0].log("keep this")
        self.panes[1].draft = "keep draft"
        waiting = asyncio.Event()

        async def recent(**kwargs):
            waiting.set()
            await asyncio.Event().wait()

        self.engine.server.recent = recent
        task = self.engine.schedule(self.engine.load_live(manual=True))
        await asyncio.wait_for(waiting.wait(), 2)
        self.assertEqual(self.labels(), ["", "", "Loading sessions…", "Loading sessions…"])
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        self.assertFalse(any(self.labels()))
        self.assertEqual(self.panes[1].draft, "keep draft")

    async def test_discovered_agent_waits_for_history_before_showing_a_preview(self):
        listing, history = asyncio.Event(), asyncio.Event()
        release = asyncio.Event()

        async def recent(**kwargs):
            await listing.wait()
            return {"data": [{"id": "helper", "parentThreadId": "lead"}]}

        async def read(thread, **kwargs):
            if thread == "lead":
                return {"data": []}
            history.set()
            await release.wait()
            return {"data": [{"id": "turn", "status": "completed", "items": [
                {"id": "answer", "type": "agentMessage", "text": "Final answer"}
            ]}]}

        self.engine.server.history = read
        self.engine.server.recent = recent
        self.engine.server.call = AsyncMock(return_value={"thread": {"preview": "Short preview"}})
        await self.engine.pick(0, {"id": "lead"})
        self.assertFalse(self.labels()[0])
        self.assertTrue(all(self.labels()[1:]))
        listing.set()
        await asyncio.wait_for(history.wait(), 2)
        self.assertEqual(self.labels()[1], "Loading conversation…")
        self.assertFalse(self.panes[1].items)
        release.set()
        await asyncio.gather(*self.engine.tasks)
        self.assertFalse(any(self.labels()))
        self.assertEqual(self.panes[1].items["answer"]["text"], "Final answer")

    async def test_earlier_history_keeps_visible_content_and_clears_on_failure(self):
        pane = self.panes[0]
        pane.thread, pane.cursor = "existing", "next"
        pane.log("On screen")

        async def history(thread, **kwargs):
            self.assertEqual(self.labels()[0], "Loading earlier messages…")
            self.assertEqual(self.grid.state()["panes"][0]["items"][0]["text"], "On screen")
            raise CodexError("cannot fetch")

        self.engine.server.history = history
        with self.assertRaises(CodexError):
            await self.engine.more(pane)
        self.assertFalse(any(self.labels()))

    async def test_background_refresh_does_not_signal_loading(self):
        self.engine.board.mode = "live"
        self.panes[0].thread = "lead"

        async def rows(*args, **kwargs):
            self.assertFalse(any(self.labels()))
            return {"data": []}

        self.engine.server.history = self.engine.server.recent = rows
        await self.engine.poll()

    async def test_live_startup_keeps_loading_until_followed_session_is_read(self):
        self.engine.board.mode = "live"
        self.engine.starting = True

        async def recent(**kwargs):
            if "parent" in kwargs:
                return {"data": []}
            return {"data": [{"id": "active", "updatedAt": time.time()}]}

        async def history(thread, **kwargs):
            self.assertTrue(all(self.labels()))
            return {"data": [{"id": "turn", "status": "inProgress"}]}

        self.engine.server.history = history
        self.engine.server.recent = recent
        await self.engine.load_live()
        self.engine.starting = False
        await asyncio.gather(*self.engine.tasks)
        self.assertEqual(self.panes[0].thread, "active")
        self.assertFalse(any(self.labels()))

    async def test_workspace_restore_failure_leaves_current_grid_intact(self):
        self.panes[0].thread = "current"
        self.panes[0].log("Do not replace")
        record = {"layout": "adaptive", "selected": 0, "sizes": {},
                  "panes": [{"cwd": str(ROOT), "thread": "old"}]}

        async def read(*args, **kwargs):
            self.assertEqual(self.labels(), [""] + ["Loading workspace…"] * 3)
            raise CodexError("missing conversation")

        self.engine.server.call = read
        with patch.object(graphic, "_records", return_value={"Saved": record}):
            with self.assertRaises(CodexError):
                await self.grid.handle({"action": "load", "name": "Saved"})
        self.assertIs(self.engine.board.panes, self.panes)
        self.assertFalse(any(self.labels()))

    async def test_native_startup_tracks_connection_through_explicit_session(self):
        connected, opened = asyncio.Event(), asyncio.Event()

        async def connect(engine):
            await connected.wait()
            engine.online = True
            engine.server.call = AsyncMock(return_value={"thread": {"id": "saved"}})

            async def history(*args):
                opened.set()
                return {"data": []}

            engine.server.history = history

        async def serve(grid):
            first = await grid.handle({"action": "state"})
            self.assertTrue(all(row.get("loading") for row in first["panes"]))
            connected.set()
            await asyncio.wait_for(opened.wait(), 2)
            final = await grid.handle({"action": "state", "version": first["version"]})
            self.assertEqual(final["panes"][0]["thread"], "saved")
            self.assertFalse(any(row["loading"] for row in final["panes"]))

        args = SimpleNamespace(model="", effort="high", mode="solo", layout=None, read_only=True,
                               session=["saved"], latest=False, chats=False)
        with patch.object(Engine, "connect", connect), patch.object(graphic, "serve", serve), \
                patch.object(Engine, "poll_browser", AsyncMock()), patch.object(Engine, "poll", AsyncMock()):
            await graphic.run(str(ROOT), args)
