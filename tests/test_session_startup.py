"""Loading spans the entire CLI startup, including the first metadata read."""

import asyncio
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from launch import Deck


class SessionStartupTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch("deck.app.read_file", return_value={}))
        self.app = Deck("Demo", sessions=("demo",), mode="solo")
        self.engine = self.app.engine
        self.addAsyncCleanup(self.engine.close)

    async def test_session_metadata_and_history_followed_by_loaded_conversation(self):
        pane = self.engine.board.panes[0]
        self.assertEqual(self.engine.loading_label(pane), "Loading sessions…")

        async def read(*args):
            self.assertEqual(self.engine.loading_label(pane), "Loading sessions…")
            return {"thread": {"id": "demo", "name": "Previous chat"}}

        async def history(*args):
            self.assertEqual(self.engine.loading_label(pane), "Loading conversation…")
            return {"data": []}

        self.engine.online = True
        self.engine.connect = AsyncMock()
        self.engine.server.call = read
        self.engine.server.history = history
        await self.app.begin()
        self.assertEqual(self.engine.board.panes[0].thread, "demo")
        self.assertFalse(any(map(self.engine.loading_label, self.engine.board.panes)))

    async def test_cancelled_startup_and_failed_workspace_drop_the_loading_label(self):
        self.engine.connect = AsyncMock(side_effect=asyncio.CancelledError)
        with self.assertRaises(asyncio.CancelledError):
            await self.app.begin()
        self.assertFalse(self.engine.starting)

        async def stage(engine, rows):
            self.assertEqual(engine.loading_label(engine.board.panes[0]), "Loading workspace…")
            raise ValueError("Missing session")

        with patch("deck.workflow.stage_workspace", stage), self.assertRaisesRegex(ValueError, "Missing session"):
            await self.app.restore_workspace({"panes": []})
        self.assertFalse(any(map(self.engine.loading_label, self.engine.board.panes)))
