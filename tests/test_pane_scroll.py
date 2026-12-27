"""Inject actual wheel events into the mounted Textual grid with simulated transcripts."""

import asyncio
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from launch import Deck
from textual import events


class PaneScroll(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        asyncio.get_running_loop().set_debug(False)
        self.enterContext(patch("deck.app.read_file", return_value={}))
        self.enterContext(patch("deck.app.write_file"))

    def deck(self, layout="lead", count=9):
        app = Deck("Sample", layout=layout, offline=True)
        app.engine.online = True
        app.engine.board.ensure_capacity(count)
        for i, pane in enumerate(app.engine.board.panes):
            pane.thread = str(i)
            pane.name = f"Agent {i}"
            pane.log("Single line" if i == 2 else "\n".join(f"{i} line {n}" for n in range(80)))
        return app

    async def wheel(self, pilot, widget, down=True, *, shift=False):
        # Pilot has no wheel method. Use its mouse path to exercise hit testing,
        # child handlers and bubbling, including the feed inside the viewport.
        await pilot._post_mouse_events(
            [events.MouseScrollDown if down else events.MouseScrollUp],
            widget, (2, 0), shift=shift,
        )
        await pilot.pause()

    async def test_lead_at_boundary_and_short_pane_cannot_move_stack(self):
        app = self.deck()
        async with app.run_test(size=(146, 36)) as pilot:
            await pilot.pause(.2)
            main, side, short = app.panels[:3]
            self.assertGreater(app.grid.max_scroll_y, 0)
            self.assertEqual(short.viewport.max_scroll_y, 0)
            self.assertTrue(main.viewport.is_vertical_scroll_end)
            for target in (main.viewport, main.header_line, main.editor, short.viewport, side.viewport):
                await self.wheel(pilot, target)
                self.assertEqual(app.grid.scroll_y, 0, target)

            # The rail can still move deliberately without touching the main transcript.
            before = main.viewport.region
            await self.wheel(pilot, side.header_line)
            offset = app.grid.scroll_y
            self.assertGreater(offset, 0)
            self.assertEqual(main.viewport.region, before)
            main.viewport.scroll_home(animate=False)
            await pilot.pause()
            for target in (main.viewport, main.header_line, short.viewport, short.editor):
                await self.wheel(pilot, target, False)
                self.assertEqual(app.grid.scroll_y, offset, target)
            self.assertEqual(main.viewport.scroll_y, 0)
            await pilot.press("alt+9")
            await pilot.pause()
            self.assertEqual(app.selected, 8)
            self.assertLessEqual(app.panels[8].region.bottom, app.grid.region.bottom)
            self.assertEqual(main.viewport.region, before)

    async def test_streams_respect_independent_reads_and_follow_bottom(self):
        for layout in ("lead", "grid", "adaptive", "equal"):
            with self.subTest(layout=layout):
                app = self.deck(layout, 4)
                async with app.run_test(size=(154, 48)) as pilot:
                    await pilot.pause(.2)
                    await pilot.press("d")
                    main, side, _, other = [p.viewport for p in app.panels]
                    before = main.scroll_y, side.scroll_y
                    await self.wheel(pilot, side, False)
                    self.assertLess(side.scroll_y, before[1])
                    self.assertEqual(main.scroll_y, before[0])
                    side_y = side.scroll_y
                    await self.wheel(pilot, main, False)
                    self.assertLess(main.scroll_y, before[0])
                    self.assertEqual(side.scroll_y, side_y)
                    main_y = main.scroll_y
                    for pane in app.engine.board.panes:
                        pane.log("Streaming another line")
                    app.paint()
                    await pilot.pause(.2)
                    self.assertEqual((main.scroll_y, side.scroll_y), (main_y, side_y))
                    self.assertTrue(other.is_vertical_scroll_end)
                    for _ in range(5):
                        if side.is_vertical_scroll_end:
                            break
                        await self.wheel(pilot, side)
                    self.assertTrue(side.is_vertical_scroll_end)
                    app.engine.board.panes[1].log("Following again")
                    app.paint()
                    await pilot.pause(.2)
                    self.assertTrue(side.is_vertical_scroll_end)
                    self.assertEqual(main.scroll_y, main_y)
                    self.assertIs(app.focused, app.panels[0].editor)
                    self.assertEqual(app.panels[0].editor.text, "d")

    async def test_reordering_helpers_keeps_the_scrolled_stack_in_place(self):
        app = self.deck()
        async with app.run_test(size=(146, 36)) as pilot:
            await pilot.press("alt+2", "pageup")
            await pilot.pause(.2)
            selected = app.panels[1]
            self.assertTrue(selected.reading)
            selected_y = selected.viewport.scroll_y
            app.grid.scroll_end(animate=False)
            await pilot.pause(.2)
            self.assertLess(selected.region.bottom, app.grid.region.y)
            offset = app.grid.scroll_y
            app.engine.board.panes[1].log("Another line")
            app.engine.board.panes[4].set_status("Working")
            app.paint()
            await pilot.pause(.2)
            self.assertEqual(app.order[1], 4)
            self.assertEqual(app.grid.scroll_y, offset)
            self.assertEqual(selected.viewport.scroll_y, selected_y)
            self.assertIs(app.focused, selected.editor)

    async def test_expanding_another_agent_preserves_both_boundaries(self):
        app = self.deck("adaptive")
        async with app.run_test(size=(144, 34)) as pilot:
            await pilot.press("alt+4", "ctrl+e")
            await pilot.pause(.2)
            self.assertEqual(app.expanded, 3)
            self.assertGreater(app.grid.max_scroll_y, 0)
            main, side = app.panels[3], app.panels[0]
            await self.wheel(pilot, main.viewport)
            self.assertEqual(app.grid.scroll_y, 0)
            await self.wheel(pilot, side.viewport, False)
            self.assertTrue(main.viewport.is_vertical_scroll_end)
            self.assertFalse(side.viewport.is_vertical_scroll_end)
            await self.wheel(pilot, side.viewport)
            await self.wheel(pilot, side.viewport)
            self.assertEqual(app.grid.scroll_y, 0)
            self.assertIs(app.focused, main.editor)

    async def test_side_read_blocks_automatic_resize_until_back_at_latest(self):
        app = self.deck("adaptive", 4)
        async with app.run_test(size=(154, 48)) as pilot:
            await pilot.pause(.2)
            side = app.panels[1].viewport
            await self.wheel(pilot, side, False)
            before = side.region, side.scroll_y
            app.engine.board.panes[3].add({
                "id": "question", "type": "agentMessage", "text": "",
                "questions": [{"title": "Continue?"}],
            })
            app.paint()
            await pilot.pause(.2)
            self.assertEqual((side.region, side.scroll_y), before)
            self.assertTrue(app.panels[3].question.display)
            self.assertEqual(app.selected, 0)
            await self.wheel(pilot, side)
            await pilot.pause(.25)
            self.assertEqual(app.emphasis, 3)
