"""Paint bounded SIXEL rasters after Textual has drawn the cells beneath them."""

import os
import re
import sys
from contextlib import contextmanager
from dataclasses import dataclass
from weakref import WeakSet

from textual import events
from textual.geometry import Region
from textual.keys import Keys
from textual.message import Message


def supports_sixel(env):
    if "CODEX_DECK_SIXEL" in env:
        return env["CODEX_DECK_SIXEL"] == "1"
    if env.get("TMUX") or env.get("STY"):
        return False
    return bool(env.get("WT_SESSION")) or env.get("TERM_PROGRAM") in ("WezTerm", "iTerm.app", "foot")


class CellSize(Message):
    def __init__(self, width, height):
        super().__init__()
        self.cell = width, height


def _size_parser(parser, post):
    class ImageParser(parser):
        def _sequence_to_key_events(self, sequence, alt=False):
            # CSI 16 t reports height first. Parse in the existing input stream
            # so no key, paste or mouse input is consumed by a second reader.
            reply = re.fullmatch(r"\x1b\[6;(\d{1,4});(\d{1,4})t", sequence)
            if reply:
                height, width = map(int, reply.groups())
                if 1 <= width <= 256 and 1 <= height <= 512:
                    post(CellSize(width, height))
                yield events.Key(Keys.Ignore, sequence)
                return
            yield from super()._sequence_to_key_events(sequence, alt)

    return ImageParser


@contextmanager
def image_input(app):
    """The bundled Textual drivers construct their own parser on a reader thread."""
    if not (supports_sixel(os.environ) and sys.__stdout__ and sys.__stdout__.isatty()
            and sys.__stdin__ and sys.__stdin__.isatty()):
        yield False
        return
    if sys.platform == "win32":
        from textual.drivers import win32 as driver
    else:
        from textual.drivers import linux_driver as driver
    # Limit the parser extension to this foreground terminal session.
    original = driver.XTermParser
    driver.XTermParser = _size_parser(original, app.post_message)
    try:
        yield True
    finally:
        driver.XTermParser = original


def write_at(driver, data, x, y):
    # Use the driver's output queue and respect Windows console write limits.
    # Never clear the screen or leave the insertion cursor in the picture.
    sequence = f"\x1b7\x1b[{y + 1};{x + 1}H" + data + "\x1b8"
    for start in range(0, len(sequence), 8192):
        driver.write(sequence[start:start + 8192])
    driver.flush()


@dataclass(frozen=True)
class Bitmap:
    data: str
    columns: int
    rows: int

    @classmethod
    def decode(cls, data, size, cell):
        # Only accept a raster from Deck's encoder, never arbitrary controls
        # from filenames, transcripts or malformed decoder output.
        if not data or len(data) > 8 * 1024 * 1024:
            return None
        header = re.fullmatch(r'\x1bPq"1;1;([0-9]{1,4});([0-9]{1,4})[#$][ -~]*\x1b\\', data)
        if not header:
            return None
        w, h = map(int, header.groups())
        cw, ch = cell
        if not (0 < w <= min(size[0] * cw, 1200) and 0 < h <= min(size[1] * ch, 900)):
            return None
        return cls(data, (w + cw - 1) // cw, (h + ch - 1) // ch)

    def place(self, area):
        return Region(area.x + (area.width - self.columns) // 2,
                      area.y + (area.height - self.rows) // 2, self.columns, self.rows)


def _repainted(update, rect):
    # ChopsUpdate only writes dirty spans. A spinner in a different pane
    # must not cause another large raster to be sent to the terminal.
    spans = getattr(update, "spans", None)
    if spans is not None:
        return any(rect.y <= y < rect.bottom and x < rect.right and end > rect.x
                   for y, x, end in spans)
    region = getattr(update, "region", None)
    return region is None or region.overlaps(rect)


def _uncovered(screen, view, rect):
    # Textual orders visible widgets front to back, with ancestor clipping.
    # Reject a partially hidden image instead of painting over another pane,
    # the scroll bar, a tooltip or a notification.
    if not screen.size.region.contains_region(rect):
        return False
    for widget, (region, clip) in screen._compositor.visible_widgets.items():
        if widget is view:
            return widget.visible and clip.contains_region(rect) and region.contains_region(rect)
        if widget.visible and region.overlaps(rect) and clip.intersection(region).overlaps(rect):
            return False
    return False


class TerminalImages:
    def __init__(self):
        self.views = WeakSet()
        self.enabled = False
        self.cell = None

    def measure(self, driver):
        if self.enabled and driver and not (driver.is_headless or driver.is_inline or driver.is_web):
            driver.write("\x1b[16t")
            driver.flush()

    def paint(self, driver, screen, update):
        for view in tuple(self.views):
            if not view.bitmap or not view.is_mounted or view not in screen._compositor.visible_widgets:
                continue
            area = view.content_region
            if area.size != view.request[0][1:3] or self.cell != view.request[0][-1]:
                continue
            rect = view.bitmap.place(area)
            if _repainted(update, rect) and _uncovered(screen, view, rect):
                write_at(driver, view.bitmap.data, rect.x, rect.y)
