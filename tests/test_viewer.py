"""Terminal-only review and bounded PNG annotation from generated fixtures."""
import asyncio
import base64
import struct
import sys
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "vendor"))
sys.path.insert(0, str(ROOT))

from deck import media, viewer
from deck.app import Deck
from deck.gallery import Gallery
from deck.views import Ask


def png(w=96, h=48):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">2I5B", w, h, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress((b"\0" + b"\x7f" * (3*w)) * h))
        + chunk(b"IEND", b"")
    )


class ViewerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.file = self.root / "example.png"
        self.source = png()
        self.file.write_bytes(self.source)
        self.picture = media.Picture(str(self.file), "Test [image]", "Tool")
        self.enterContext(patch("deck.compose.home_dir", return_value=self.root))
        self.browser = self.enterContext(patch("webbrowser.open", side_effect=AssertionError))
        self.addCleanup(self.browser.assert_not_called)

    def test_selection_validation_and_source_change(self):
        for bad in ([], [self.picture]*65):
            with self.assertRaises(ValueError):
                viewer.prepare(bad)
        sheets = list(viewer.prepare([self.picture]).values())
        self.assertEqual(viewer.export(sheets, self.root), ([str(self.file)], ""))
        self.file.write_bytes(png(64, 64))
        with self.assertRaisesRegex(ValueError, "changed"):
            viewer.export(sheets, self.root)
        self.file.write_bytes(b"<html>")
        with self.assertRaises(ValueError):
            viewer.prepare([self.picture])

    def test_export_preserves_original_resolution_and_source(self):
        sheet = viewer.prepare([self.picture])[self.picture]
        sheet.marks.append(viewer.Mark((20, 18, 80, 36), "Tighten margins"))
        paths, notes = viewer.export([sheet], self.root)
        self.assertEqual(len(paths), 1)
        self.assertEqual(Path(paths[0]).parent, self.root / "media")
        self.assertIn("area 1 — Tighten margins", notes)
        modified = media.read_image(paths[0])
        self.assertEqual(media.image_info(modified), ("png", 96, 48))
        self.assertEqual(self.file.read_bytes(), self.source)
        w, h, pixels = media._pixels(paths[0], 96, 48, 1, 0.5, 0.5)
        self.assertEqual((w, h), (96, 48))
        self.assertEqual(pixels[:3], b"\x7f"*3)
        offset = (18*w+56)*3
        self.assertEqual(pixels[offset:offset+3], bytes([255, 198, 95]))
        for box in ((-1, 3, 2, 4), (0, 0, 1, 49), (0, 0, 0, 1)):
            sheet.marks[:] = [viewer.Mark(box)]
            with self.assertRaises(ValueError):
                viewer.export([sheet], self.root)

    def test_zoom_center_and_pan_use_source_coordinates(self):
        fit = viewer.Projection.fit((96,48), (80,24), 1, (.5,.5))
        self.assertEqual(fit.cells, (80,20))
        self.assertEqual(fit.box((79,19), (0,0)), (0,0,96,48))
        zoom = viewer.Projection.fit((96,48), (96,24), 2, (1,0))
        self.assertEqual(zoom.box((0,0), (95,23)), (48,0,96,24))
        self.assertEqual(zoom.cell(48,0), (0,0))

    @unittest.skipUnless(sys.platform in ("win32", "darwin"), "Native codec")
    def test_first_gif_frame(self):
        image = base64.b64decode("R0lGODlhAQABAIAAAAAAAP///ywAAAAAAQABAAACAUwAOw==")
        self.assertEqual(media.image_info(media.decoder_input(image)), ("png", 1, 1))

    async def wait(self, pilot, predicate):
        for _ in range(70):
            if predicate():
                return
            await pilot.pause(.08)
        self.fail("Timed out waiting for terminal review")

    async def test_terminal_annotation_note_and_attachment(self):
        asyncio.get_running_loop().set_debug(False)
        app = Deck(str(self.root), offline=True)
        pane = app.engine.board.panes[1]
        app.note_picture(pane, self.picture)
        async with app.run_test(size=(100, 36)) as pilot:
            await pilot.press("alt+2", "f", "i", "x", "ctrl+g")
            self.assertIsInstance(app.screen, Gallery)
            await pilot.press("v")
            await self.wait(pilot, lambda: isinstance(app.screen, viewer.Review) and app.screen.left.ready)
            screen = app.screen
            await pilot.press("m", "enter", "right", "right", "down", "enter")
            self.assertEqual(len(screen.sheets[pane.picture].marks), 1)
            self.assertIn("1", screen.left.content.plain)
            await pilot.press("n")
            self.assertIsInstance(app.screen, Ask)
            await pilot.press("r", "e", "d", "enter", "a")
            await self.wait(pilot, lambda: bool(pane.attachments))
            self.assertTrue(pane.draft.startswith("fix"))
            self.assertIn("area 1 — red", pane.draft)
            self.assertNotEqual(pane.attachments[0]["path"], str(self.file))
            self.assertFalse(app.engine.board.panes[0].attachments)
            self.assertEqual(self.file.read_bytes(), self.source)
            # Let the replacement thumbnail finish reading before removing the fixture.
            inline = app.panels[1].picture
            await self.wait(pilot, lambda: inline.picture == pane.picture and "▀" in str(inline.content))

    async def test_mouse_pair_undo_and_cancel(self):
        asyncio.get_running_loop().set_debug(False)
        app = Deck(str(self.root), offline=True)
        second = media.Picture(str(self.file), "Second", "Tool")
        sheets = viewer.prepare([self.picture, second])
        async with app.run_test(size=(96,30)) as pilot:
            screen = viewer.Review(sheets, "QA")
            app.push_screen(screen)
            await self.wait(pilot, lambda: screen.left.ready and screen.right.ready)
            await pilot.mouse_down(screen.right, offset=(15, 9))
            await pilot.hover(screen.right, offset=(24, 13))
            await pilot.mouse_up(screen.right, offset=(24, 13))
            self.assertFalse(sheets[self.picture].marks)
            self.assertEqual(len(sheets[second].marks), 1)
            left, top, right, bottom = sheets[second].marks[0].box
            self.assertGreater(right-left, 10)
            self.assertGreater(bottom-top, 4)
            await pilot.press("u", "left")
            self.assertFalse(sheets[second].marks)
            await pilot.resize_terminal(50, 17)
            await pilot.press("escape")
            self.assertEqual(len(app.screen_stack), 1)
