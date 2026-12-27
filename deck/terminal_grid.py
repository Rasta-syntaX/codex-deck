"""Manual sizing for Textual's adaptive grid, independent of agent identity."""

from textual.containers import Container

from .commands import Excerpt, agent_name
from .model import grid_shape
from .rpc import CodexError
from .terminal_content import latest_result
from .views import Ask


def _proportions(weights, available, minimum):
    """Reserve space for small tracks and distribute the rest proportionally."""
    if available < minimum * len(weights):
        return None
    pixels = [0] * len(weights)
    open_tracks = list(range(len(weights)))
    while open_tracks:
        total = sum(weights[i] for i in open_tracks)
        small = [i for i in open_tracks if available * weights[i] < minimum * total]
        if not small:
            for i in open_tracks:
                pixels[i] = max(minimum, round(available * weights[i] / total))
            # Adjust for rounding without taking any track below its minimum.
            delta = available - sum(pixels[i] for i in open_tracks)
            for i in sorted(open_tracks, key=pixels.__getitem__, reverse=True):
                change = max(minimum - pixels[i], delta)
                pixels[i] += change
                delta -= change
                if not delta:
                    break
            break
        for i in small:
            pixels[i] = minimum
            available -= minimum
            open_tracks.remove(i)
    return pixels


def _sized_axis(tracks, position, percent):
    """Keep the untouched grid tracks in proportion to one another."""
    total = sum(tracks) - tracks[position]
    return [percent * total if i == position else (100 - percent) * n
            for i, n in enumerate(tracks)]


class PaneGrid(Container):
    """Keep mouse capture here, even when a divider moves onto a child panel."""

    drag = None
    share = None

    def _share_target(self, event):
        source, _ = self.share
        for panel in self.app.panels:
            if (panel.display and panel is not source and panel.state and not panel.state.reference
                    and panel.region.contains(event.screen_x, event.screen_y)):
                return panel
        return None

    def on_mouse_down(self, event):
        # The one-cell gutter belongs to the container, not the pane.
        if event.widget is self and event.button == 1:
            for panel in self.app.panels:
                box = panel.region
                if event.screen_x == box.right and box.y <= event.screen_y < box.bottom:
                    if self.app.grid_drag(panel, event):
                        return

    def on_mouse_move(self, event):
        if self.drag:
            self.app.move_divider(event)
        elif self.share:
            target = self._share_target(event)
            for panel in self.app.panels:
                panel.set_class(panel is target, "drop-target")

    def on_mouse_up(self, event):
        if self.share:
            source, excerpt = self.share
            target = self._share_target(event)
            self.share = None
            source.copy_button.release_mouse()
            for panel in self.app.panels:
                panel.remove_class("drop-target")
            if target and self.app.engine.alive(target.state) and len(self.app.screen_stack) == 1:
                self.app.menu("share-excerpt", target.slot, (target.state, excerpt))
        elif self.drag:
            self.app.move_divider(event)
            self.drag = None
            self.release_mouse()
            try:
                self.app.save_view()
            except OSError:
                self.app.notice("Could not save the grid proportions.")


class TerminalGridMixin:
    def terminal_grid_settings(self):
        return {"locked": self.grid_locked, "columns": self.column_sizes, "rows": self.row_sizes}

    def restore_terminal_grid(self, record):
        data = record if isinstance(record, dict) else {}

        def tracks(key):
            values = data.get(key)
            if (isinstance(values, list) and 2 <= len(values) <= 100
                    and all(type(n) is int and 0 < n <= 100_000_000 for n in values)):
                return values.copy()
            return []

        self.column_sizes = tracks("columns")
        self.row_sizes = tracks("rows")
        self.grid_locked = data.get("locked") is True
        self._priority_key = None

    def adaptive_tracks(self, columns, rows, room, usable, col_sizes, row_sizes):
        """Only override the automatic layout where the current grid still fits."""
        widths = self.column_sizes if len(self.column_sizes) == columns else []
        heights = self.row_sizes if len(self.row_sizes) == rows else []
        if self.grid_locked:
            # A growing team may have changed the number of columns or rows.
            widths = widths or [1] * columns
            heights = heights or [1] * rows
        if widths:
            pixels = _proportions(widths, room - columns - 1, 22)
            if pixels:
                col_sizes[:] = [f"{n}fr" for n in pixels]
        if heights:
            pixels = _proportions(heights, usable, 8)
            if pixels:
                row_sizes[:] = [f"{n}fr" for n in pixels]
                return min(pixels)
        return None

    def current_tracks(self):
        cols, rows = grid_shape(len(self.panels))
        if (self.arrangement != "adaptive" or self.expanded is not None or self.zoomed
                or self.grid.styles.grid_size_columns != cols
                or self.grid.styles.grid_size_rows != rows or len(self.order) != len(self.panels)):
            return None
        widths = [self.panels[i].region.width for i in self.order[:cols]]
        heights = [self.panels[i].region.height for i in self.order[::cols]]
        if min(*widths, *heights) < 1:
            return None
        return widths, heights

    def grid_drag(self, panel, event):
        if event.button != 1 or self.grid.drag or self.grid.share:
            return False
        if event.widget is panel.copy_button and panel.state:
            text = latest_result(panel.state, panel.history)
            if text:
                # Snapshot at mouse-down. Normal clicks still go to Copy, and a
                # later stream update cannot replace the result being dragged.
                self.grid.share = panel, Excerpt("From " + agent_name(panel.state), text)
                panel.copy_button.capture_mouse()
                event.stop()
                return True
        if self.grid_locked:
            return False
        tracks = self.current_tracks()
        if not tracks:
            return False
        widths, heights = tracks
        row, col = divmod(self.order.index(panel.slot), len(widths))
        box = panel.region
        if event.screen_x == box.x and col:
            col -= 1
        elif event.screen_x not in (box.right - 1, box.right) or col == len(widths) - 1:
            col = None
        if event.screen_y == box.y and row:
            row -= 1
        elif event.screen_y != box.bottom - 1 or row == len(heights) - 1:
            row = None
        if col is None and row is None:
            return False
        self.grid.drag = (event.screen_x, event.screen_y, col, row, tracks)
        self.grid.capture_mouse()
        event.stop()
        return True

    def move_divider(self, event):
        x, y, col, row, (widths, heights) = self.grid.drag
        event.stop()
        if self.grid_locked or grid_shape(len(self.panels)) != (len(widths), len(heights)):
            return

        def move(tracks, index, delta, minimum):
            pair = tracks[index] + tracks[index + 1]
            lower = min(minimum, pair // 2)
            value = min(pair - lower, max(lower, tracks[index] + delta))
            return tracks[:index] + [value, pair - value] + tracks[index + 2:]

        if col is not None:
            self.column_sizes = move(widths, col, event.screen_x - x, 22)
        if row is not None:
            self.row_sizes = move(heights, row, event.screen_y - y, 8)
        self.arrange()

    async def grid_menu(self, action, pane, arg):
        arg = arg.strip().lower()
        if action == "resize" and arg == "reset":
            self.restore_terminal_grid(None)
        elif self.expanded is not None and action == "resize":
            if not arg:
                arg = await self.dialog(Ask(
                    "Resize expanded pane", "Left pane width in percent (25–80)", str(self.split)
                ))
            if not arg:
                return
            if not arg.isdecimal() or not 25 <= int(arg) <= 80:
                raise ValueError("Choose a width between 25 and 80 percent.")
            self.split = int(arg)
        else:
            tracks = self.current_tracks()
            if not tracks:
                raise CodexError("Use F4 → Adaptive and restore the full grid first.")
            widths, heights = tracks
            if action == "lock":
                if arg not in {"", "on", "off"}:
                    raise ValueError("Use /lock on or /lock off.")
                lock = arg == "on" if arg else not self.grid_locked
                if lock:
                    self.column_sizes, self.row_sizes = widths, heights
                    self.grid_locked = True
                else:
                    self.restore_terminal_grid(None)
            else:
                if self.grid_locked:
                    raise CodexError("Unlock the grid with Ctrl+L before resizing.")
                row, col = divmod(self.order.index(pane.slot), len(widths))
                if not arg:
                    current = (f"{round(100 * widths[col] / sum(widths))} "
                               f"{round(100 * heights[row] / sum(heights))}")
                    arg = await self.dialog(Ask(
                        "Resize selected column and row",
                        "Enter width and height as percentages, e.g. 60 55. "
                        "Enter reset for automatic sizing. Small panes retain a minimum size.",
                        current,
                    ))
                    if not arg:
                        return
                    if not self.engine.alive(pane) or self.current_tracks() != tracks:
                        raise CodexError("The grid changed. Resize the pane again.")
                if arg.strip().lower() == "reset":
                    self.restore_terminal_grid(None)
                else:
                    parts = arg.split()
                    if len(parts) != 2 or not all(s.isdecimal() and 1 <= int(s) <= 99 for s in parts):
                        raise ValueError("Use /resize WIDTH HEIGHT in percent, e.g. /resize 60 55.")
                    self.column_sizes = _sized_axis(widths, col, int(parts[0]))
                    self.row_sizes = _sized_axis(heights, row, int(parts[1]))
        self.arrange()
        self.save_view()
