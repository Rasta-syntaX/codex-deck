"""Local file preview and bracketed path-paste behavior."""

import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "vendor"))
sys.path.insert(0, str(ROOT))

from textual.events import Paste

from deck.app import Deck
from deck.compose import pasted_paths, preview_text
from deck.views import Ask


class TerminalMediaTests(unittest.IsolatedAsyncioTestCase):
    def test_recognize_quoted_windows_paths(self):
        self.assertEqual(
            pasted_paths(r'"C:\My docs\example.txt" "C:\reports\week.csv"'),
            [r'C:\My docs\example.txt', r'C:\reports\week.csv'],
        )
        self.assertEqual(pasted_paths(r'C:\My docs\photo.png'), [r'C:\My docs\photo.png'])
        self.assertEqual(pasted_paths('/gallery'), [])
        if os.name != "nt":
            self.assertEqual(pasted_paths(r"/tmp/new\ file /tmp/note"), ["/tmp/new file", "/tmp/note"])
        for value in ("", "plain text", r"\\host\folder", "https://example.com/file", "read my files",
                      " ".join([r"C:\demo"] * 9), "C:\\file > command", "C:\\a.txt:stream"):
            self.assertEqual(pasted_paths(value), [])

    async def test_preview_is_bounded_and_does_not_attach_until_requested(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        name = folder / "Draft.txt"
        name.write_bytes(b"\x1b[31m" + b"1" * 100_000)
        self.assertIn("Draft.txt", preview_text(folder))
        text = preview_text(name)
        self.assertNotIn("\x1b", text)
        self.assertIn("64 KiB", text)
        self.assertLess(len(text), 66000)
        app = Deck(str(folder), offline=True)
        pane = app.engine.board.panes[0]
        app.dialog = AsyncMock(side_effect=[False, True])
        await app.media_menu("preview", pane, str(name))
        self.assertFalse(pane.attachments)
        await app.media_menu("preview", pane, str(name))
        self.assertIn("Draft.txt", pane.attachments[0]["text"])

    async def test_path_paste_confirmed_to_selected_pane(self):
        asyncio.get_running_loop().set_debug(False)
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        path = folder / "Example text.txt"
        path.write_text("test", encoding="utf-8")
        app = Deck(str(folder), offline=True)
        async with app.run_test(size=(100,32)) as pilot:
            await pilot.press("alt+2")
            editor = app.panels[1].editor
            app.post_message(Paste("ordinary paste"))
            await pilot.pause()
            self.assertEqual(editor.text, "ordinary paste")
            app.post_message(Paste(f'"{path}"'))
            await pilot.pause(.2)
            self.assertIsInstance(app.screen, Ask)
            self.assertTrue(await pilot.click("#answer-0"))
            for _ in range(40):
                if app.engine.board.panes[1].attachments:
                    break
                await pilot.pause(.05)
            self.assertFalse(app.engine.board.panes[0].attachments)
            pane = app.engine.board.panes[1]
            self.assertIn("Example text.txt", pane.attachments[0]["text"])
            self.assertEqual(pane.draft, "ordinary paste")
            app.post_message(Paste(f'"{path}"'))
            await pilot.pause(.2)
            self.assertTrue(await pilot.click("#answer-1"))
            await pilot.pause(.2)
            self.assertIn("Example text.txt", pane.draft)
            self.assertEqual(len(pane.attachments), 1)
