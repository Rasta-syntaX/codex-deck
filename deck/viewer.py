"""Terminal image review. Mark source pixels, never modify the original file."""

import base64
import hashlib
import json
import math
import os
import subprocess
from dataclasses import dataclass, field

from rich.text import Text
from textual.binding import Binding

from . import media
from .gallery import Gallery, _PictureView, _name
from .model import compact, safe
from .views import Ask


@dataclass
class Mark:
    box: tuple[int, int, int, int]
    note: str = ""


@dataclass
class Sheet:
    picture: media.Picture
    size: tuple[int, int]
    digest: bytes
    marks: list[Mark] = field(default_factory=list)


def prepare(pictures):
    """Bind the review to the selected bytes, even if a tool reuses its filename."""
    if not 1 <= len(pictures) <= 64:
        raise ValueError("Choose 1–64 pictures for a review.")
    sheets = {}
    total = 0
    for picture in pictures:
        raw = media.read_image(picture.path)
        total += len(raw)
        if total > 128 * 1024 * 1024:
            raise ValueError("Choose up to 128 MiB of images per review.")
        kind, w, h = media.image_info(raw)
        if kind in ("gif", "webp"):
            try:
                _, w, h = media.image_info(media.decoder_input(raw))
            except (OSError, subprocess.SubprocessError) as exc:
                raise ValueError("No system codec for this image. Use a PNG or JPEG copy.") from exc
        sheets[picture] = Sheet(picture, (w, h), hashlib.sha256(raw).digest())
    return sheets


def export(sheets, directory):
    """Return attachment paths and editable review notes. No text goes on a command line."""
    paths, notes = [], []
    for sheet in sheets:
        raw = media.read_image(sheet.picture.path)
        if hashlib.sha256(raw).digest() != sheet.digest:
            raise ValueError("The original changed. Open a new review before attaching.")
        if not sheet.marks:
            paths.append(sheet.picture.path)
            continue
        boxes = [mark.box for mark in sheet.marks]
        with media._DECODERS:
            try:
                png = subprocess.run(
                    [media._node(), "--max-old-space-size=256", str(media._PIXELS),
                     "--annotate", json.dumps(boxes)],
                    input=media.decoder_input(raw), stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL, timeout=20, check=True,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                ).stdout
            except subprocess.SubprocessError as exc:
                raise ValueError("Export failed. Use a smaller image and try again.") from exc
        if media.image_info(png) != ("png", *sheet.size):
            raise ValueError("Unexpected image dimensions. No attachment added.")
        path = media.cached_image(base64.b64encode(png).decode("ascii"), directory)
        if not path:
            raise ValueError("Could not create the annotated image.")
        paths.append(path)
        for i, mark in enumerate(sheet.marks, 1):
            if mark.note:
                # Only the user-entered note belongs in the draft. Picture titles
                # may come from an agent or a third-party web page.
                notes.append(f"Review image {len(paths)} · area {i} — {mark.note}")
    return paths, "\n".join(notes)


@dataclass(frozen=True)
class Projection:
    """Map terminal cells to half-open pixel bounds using the worker's crop math."""

    source: tuple[int, int]
    scaled: tuple[int, int]
    offset: tuple[int, int]
    cells: tuple[int, int]

    @classmethod
    def fit(cls, size, area, zoom, pan):
        w, h = size
        width, height = min(240, area[0]), min(120, area[1]) * 2
        ratio = min(width / w, height / h) * zoom
        sw, sh = max(1, int(w * ratio + .5)), max(1, int(h * ratio + .5))
        x = int(max(0, sw - width) * pan[0] + .5)
        y = int(max(0, sh - height) * pan[1] + .5)
        return cls(size, (sw, sh), (x, y), (min(width, sw), (min(height, sh) + 1) // 2))

    def box(self, a, b):
        bounds = []
        for i, step in enumerate((1, 2)):
            start, end = sorted((a[i], b[i]))
            n, span, offset = self.source[i], self.scaled[i], self.offset[i]
            bounds.append(((start * step + offset) * n // span,
                           min(n, math.ceil(((end + 1) * step + offset) * n / span))))
        return bounds[0][0], bounds[1][0], bounds[0][1], bounds[1][1]

    def cell(self, x, y):
        return ((x * self.scaled[0] // self.source[0]) - self.offset[0],
                ((y * self.scaled[1] // self.source[1]) - self.offset[1]) // 2)


class _Canvas(_PictureView):
    # Annotation cursors and numbered boxes share the editable character grid.
    use_bitmap = False

    def __init__(self):
        super().__init__()
        self.base = self.projection = self.frame = None
        self.dragging = False

    def present(self, preview):
        self.projection = None
        if not preview.plain.startswith("▀"):
            super().present(preview)
            return
        self.base = preview
        self.frame = self.request
        sheet = self.screen.sheets[self.picture]
        self.projection = Projection.fit(sheet.size, self.content_size, self.zoom, self.pan)
        self.overlay()

    @property
    def ready(self):
        return self.projection is not None and self.frame == self.request and self.picture is not None

    def overlay(self):
        if not self.ready:
            return
        width, height = self.projection.cells
        text = self.base.copy()
        chars = list(text.plain)

        def put(x, y, glyph, style="bold #191b1d on #ffcb81"):
            if 0 <= x < width and 0 <= y < height:
                offset = (width + 1) * y + x
                if offset < len(chars):
                    chars[offset] = glyph
                    text.stylize(style, offset, offset + 1)

        def outline(a, b, digit):
            x1, x2 = sorted((a[0], b[0]))
            y1, y2 = sorted((a[1], b[1]))
            for x in range(max(0, x1), min(x2 + 1, width)):
                put(x, y1, "─")
                put(x, y2, "─")
            for y in range(max(0, y1), min(y2 + 1, height)):
                put(x1, y, "│")
                put(x2, y, "│")
            put(x2, y1, "┐")
            put(x1, y2, "└")
            put(x2, y2, "┘")
            put(x1, y1, digit)

        screen = self.screen
        for index, mark in enumerate(screen.sheets[self.picture].marks, 1):
            x, y, right, bottom = mark.box
            outline(self.projection.cell(x, y), self.projection.cell(right - 1, bottom - 1), str(index))
        if screen.editing is self:
            if screen.anchor:
                outline(screen.anchor, screen.cursor, "+")
            put(*screen.cursor, "+", "bold #121416 on #a9dfbc")
        text.plain = "".join(chars)
        self.update(text, layout=False)

    def point(self, event):
        offset = event.get_content_offset_capture(self)
        return tuple(min(n - 1, max(0, v - (extent - n) // 2))
                     for v, n, extent in zip(offset, self.projection.cells, self.content_size))

    def on_mouse_down(self, event):
        if event.button != 1 or not self.ready:
            return
        if self.screen.start(self, self.point(event)):
            self.dragging = True
            self.capture_mouse()
        event.stop()

    def on_mouse_move(self, event):
        if self.dragging and self.ready and self.screen.editing is self:
            self.screen.cursor = self.point(event)
            self.overlay()
            event.stop()

    def on_mouse_up(self, event):
        if self.dragging:
            self.dragging = False
            self.release_mouse()
            if self.ready and self.screen.editing is self:
                self.screen.cursor = self.point(event)
                self.screen.action_confirm()
            event.stop()


class Review(Gallery):
    """A frozen gallery selection with a keyboard and pointer annotation layer."""

    frame_class = _Canvas
    BINDINGS = [
        Binding("m", "choose('viewer')", priority=True),
        Binding("u,ctrl+z", "choose('live')", priority=True),
        Binding("n", "choose('open')", priority=True),
        Binding("enter", "confirm", priority=True),
    ]

    def __init__(self, sheets, destination):
        self.sheets = sheets
        pictures = list(sheets)
        super().__init__(pictures, pictures[0])
        self.live = False
        self.compare = len(pictures) == 2
        self.destination = destination
        self.editing = self.anchor = None
        self.cursor = (0, 0)
        self.active_picture = self.current

    def on_resize(self, event):
        self.editing = self.anchor = None
        super().on_resize(event)

    def start(self, canvas, point=None):
        if not canvas.ready:
            self.hint.update("Wait for a picture before marking.")
            return False
        self.editing = None
        self.active_picture = canvas.picture
        if len(self.sheets[self.active_picture].marks) >= 9:
            self.hint.update("Up to nine areas per picture. U removes the last mark.")
            return False
        self.editing = canvas
        self.anchor = point
        self.cursor = point or tuple(n // 2 for n in canvas.projection.cells)
        self.render_state()
        return True

    def action_navigate(self, key):
        if not self.editing:
            super().action_navigate(key)
            return
        x, y = self.cursor
        w, h = self.editing.projection.cells
        self.cursor = (min(w - 1, max(0, x + (key == "right") - (key == "left"))),
                       min(h - 1, max(0, y + (key == "down") - (key == "up"))))
        self.editing.overlay()

    def action_confirm(self):
        canvas = self.editing
        if not canvas:
            if self.focused in self.buttons.values():
                self.focused.press()
            return
        if not canvas.ready:
            return
        if self.anchor is None:
            self.anchor = self.cursor
        else:
            sheet = self.sheets[canvas.picture]
            sheet.marks.append(Mark(canvas.projection.box(self.anchor, self.cursor)))
            self.editing = self.anchor = None
        self.render_state()

    def render_state(self):
        super().render_state()
        if self.active_picture is None or self.active_picture not in (self.current, self.other()):
            self.active_picture = self.current
        sheet = self.sheets[self.active_picture]
        selected = len(self.marked or self.pictures)
        caption = f"A · Attach {selected} to {self.destination}   ·   {_name(sheet.picture)} · {len(sheet.marks)} areas"
        self.info.update(Text(caption, no_wrap=True, overflow="ellipsis"))
        for frame in (self.left, self.right):
            frame.overlay()
        for action, key, title in (("viewer", "M", "Draw"), ("open", "N", "Note"), ("live", "U", "Undo")):
            button = self.buttons[action]
            button.label = title if self.has_class("tiny") else f"{key} {title}"
            button.disabled = action != "viewer" and not sheet.marks
        checked = sheet.picture in self.marked
        self.buttons["mark"].set_class(checked, "checked")
        self.buttons["mark"].label = "Deselect" if checked else "Select" if self.has_class("tiny") else "Space Select"
        if self.editing:
            hint = "Arrows move · Enter " + ("start" if self.anchor is None else "finish") + " · Esc cancel"
        elif sheet.marks:
            hint = f"N edits area {len(sheet.marks)} · " + (sheet.marks[-1].note or "Add note to draft")
        else:
            hint = "Drag a box or M to draw · Space selects · A adds to draft"
        self.hint.update(Text(hint, no_wrap=True, overflow="ellipsis"))

    def action_choose(self, name):
        if self.editing:
            if name in ("close", "viewer"):
                self.editing = self.anchor = None
                self.render_state()
            return
        sheet = self.sheets[self.active_picture]
        if name == "viewer":
            self.start(self.left if sheet.picture == self.current else self.right)
        elif name == "mark":
            if sheet.picture in self.marked:
                self.marked.remove(sheet.picture)
            else:
                self.marked.append(sheet.picture)
            self.render_state()
        elif name == "live":
            if sheet.marks:
                sheet.marks.pop()
                self.render_state()
        elif name == "open":
            if sheet.marks:
                mark = sheet.marks[-1]
                def finish(note):
                    if note is not None:
                        mark.note = compact(safe(note), 500)
                        self.render_state()
                self.app.push_screen(Ask(f"Area {len(sheet.marks)} · {_name(sheet.picture)}",
                                         "Add feedback to the editable draft", mark.note), finish)
        elif name in ("attach", "copy", "save"):
            targets = (self.marked or self.pictures) if name == "attach" else [sheet.picture]
            if len(targets) > 8:
                self.hint.update("Mark up to eight images with Space to attach.")
                return
            self.dismiss((name, [self.sheets[p] for p in targets]))
        else:
            if name in ("next", "previous"):
                self.active_picture = None
            super().action_choose(name)
