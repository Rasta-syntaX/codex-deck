"""Exercise the actual pane and gallery, with a recording terminal for SIXEL writes."""

import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "vendor"), str(ROOT)]

from textual._xterm_parser import XTermParser
from textual.geometry import Region
from textual.widgets import Tooltip

from deck.app import Deck
from deck.gallery import Gallery
from deck.media import Picture
from deck.terminal_images import Bitmap, _size_parser, image_input, write_at


def frame(width, height):
    return f'\x1bPq"1;1;{width};{height}#0;2;0;50;100$#0~\x1b\\'


class TerminalProtocolTests(unittest.TestCase):
    def test_size_reply_is_never_typed_into_the_composer(self):
        replies = []
        parser = _size_parser(XTermParser, replies.append)()
        keys = list(parser.feed("A\x1b[6;23;"))
        keys.extend(parser.feed("12tB\x1b[6;0;0t\x1b[A"))
        self.assertEqual([k.key for k in keys], ["A", "B", "up"])
        self.assertEqual([r.cell for r in replies], [(12, 23)])

    def test_redirected_and_disabled_output_skip_terminal_queries(self):
        with patch.dict(os.environ, {"WT_SESSION": "test", "CODEX_DECK_SIXEL": "0"}):
            with image_input(Mock()) as enabled:
                self.assertFalse(enabled)
        with patch.dict(os.environ, {"CODEX_DECK_SIXEL": "1"}), patch.object(sys, "__stdout__", None):
            with image_input(Mock()) as enabled:
                self.assertFalse(enabled)

    def test_raster_dimensions_controls_and_placement(self):
        def decode(data):
            return Bitmap.decode(data, (20, 7), (12, 23))

        bitmap = decode(frame(191, 131))
        self.assertEqual(bitmap.place(Region(3, 2, 20, 7)), Region(5, 2, 16, 6))
        for invalid in ("", frame(0, 9), frame(241, 161), frame(240, 162),
                        frame(40, 40).replace("~", "\x1b]52;c;bad\a"), frame(200, 100) + "\x1b[2J"):
            self.assertIsNone(decode(invalid))
        output = Mock()
        data = frame(191, 131).replace("~", "~" * 17000)
        write_at(output, decode(data).data, 5, 2)
        chunks = [c.args[0] for c in output.write.call_args_list]
        self.assertTrue(all(len(chunk) <= 8192 for chunk in chunks))
        self.assertEqual("".join(chunks), "\x1b7\x1b[3;6H" + data + "\x1b8")


class PictureIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        asyncio.get_running_loop().set_debug(False)
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {"LOCALAPPDATA": folder}))
        self.app = Deck(folder, offline=True, layout="equal")
        self.app.expanded = 0
        self.images = self.app.terminal_images
        self.images.enabled = True
        self.images.cell = (12, 23)
        self.encoder = self.enterContext(patch(
            "deck.gallery.media.sixel", side_effect=lambda path, w, h, **kwargs: frame(min(w, 144), h)
        ))
        for slot in (0, 1):
            pane = self.app.engine.board.panes[slot]
            self.app.note_picture(pane, Picture(f"frame{slot}.png", "Live frame", "Fixture"))

    def writes(self, **update):
        driver = Mock()
        self.images.paint(driver, self.app.screen, SimpleNamespace(**update))
        return "".join(c.args[0] for c in driver.write.call_args_list)

    async def test_hover_keeps_inline_images_visible_without_erasing_or_resending_them(self):
        self.app.TOOLTIP_DELAY = 0.1
        async with self.app.run_test(size=(156, 48), tooltips=True) as pilot:
            await pilot.pause(0.4)
            main, side = (panel.picture for panel in self.app.panels[:2])
            original = [view.bitmap.place(view.content_region) for view in (main, side)]
            driver = Mock()
            display = self.app._display

            # Headless Textual computes real dirty regions but skips the terminal driver.
            def capture(screen, update):
                display(screen, update)
                if update is not None:
                    self.images.paint(driver, screen, update)

            with patch.object(self.app, "_display", capture):
                for view, rect in zip((main, side), original):
                    x, y = rect.x + rect.width // 2, rect.y
                    for dx in (0, 1, -1):
                        await pilot.hover(offset=(x + dx, y))
                        await pilot.pause(0.18)
                        self.assertIs(self.app.mouse_over, view)
                        self.assertFalse(self.app.screen.query_one(Tooltip).display)
                        self.assertEqual(view.bitmap.place(view.content_region), rect)
                await pilot.hover(offset=(main.region.x, main.region.y - 1))
                await pilot.pause(0.15)
                driver.write.assert_not_called()
            self.assertTrue(await pilot.click(main, offset=(main.size.width // 2, 2)))
            self.assertIsInstance(self.app.screen, Gallery)

    async def test_grid_follows_pixel_size_and_only_repaints_damaged_images(self):
        async with self.app.run_test(size=(156, 48)) as pilot:
            await pilot.pause(0.35)
            view = self.app.panels[0].picture
            area = view.content_region
            self.assertEqual(view.content, "")
            self.assertTrue(view.bitmap)
            self.assertIn((area.width * 12, area.height * 23),
                          [c.args[1:] for c in self.encoder.call_args_list])
            rect = view.bitmap.place(area)
            self.assertTrue(area.contains_region(rect))
            self.assertEqual(self.writes(spans=[(area.y - 1, 0, 10)]), "")
            self.assertEqual(self.writes(region=area).count("\x1bPq"), 1)
            self.assertEqual(self.writes().count("\x1bPq"), 2)
            self.images.cell = (10, 20)
            self.assertEqual(self.writes(), "")
            await pilot.resize_terminal(110, 32)
            await pilot.pause(0.4)
            self.assertTrue(view.bitmap)
            self.assertEqual(view.request[0][-1], (10, 20))
            pane = self.app.engine.board.panes[0]
            pane.picture = None
            pane.change()
            self.app.paint()
            await pilot.pause()
            self.assertIsNone(view.bitmap)

    async def test_gallery_compare_zoom_and_return_do_not_leave_stale_frames(self):
        async with self.app.run_test(size=(148, 45)) as pilot:
            await pilot.pause(0.3)
            gallery = Gallery(self.app.pictures)
            await self.app.push_screen(gallery)
            await pilot.pause(0.25)
            self.assertEqual(self.writes().count("\x1bPq"), 1)
            await pilot.press("c", "plus", "right")
            await pilot.pause(0.3)
            self.assertEqual(self.writes().count("\x1bPq"), 2)
            self.assertEqual(self.encoder.call_args.kwargs["zoom"], 2)
            self.assertGreater(self.encoder.call_args.kwargs["pan_x"], 0.5)
            await pilot.press("escape")
            await pilot.pause(0.3)
            self.assertEqual(self.writes().count("\x1bPq"), 2)
            self.assertNotIn(gallery.left, self.app.screen._compositor.visible_widgets)
