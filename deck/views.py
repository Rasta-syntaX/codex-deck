"""Views for the adaptive grid of independently focused terminal panes."""

import asyncio
import time
from dataclasses import dataclass
from pathlib import Path

from rich.text import Text
from textual import events, on
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.message import Message
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Label, OptionList, Static, TextArea
from textual.widgets.option_list import Option

from .library import chat_rows, cloud_session, dated, web_projects
from .gallery import InlinePicture
from .formatting import format_diff, format_message, format_plan
from .grid_content import page_for
from .model import compact, effort_label, safe, title_of
from .rpc import cloud_tasks
from .terminal_content import copy_text, latest_result, transcript_rows

INK = "#060817"
TEAL = "#32ffcb"
BLUE = "#46e6ff"
MUTED = "#a3b2d3"
WHITE = "#edf1ff"
GOLD = "#ffd46a"
RED = "#ff668e"
PURPLE = "#bb91ff"
PINK = "#ff72e4"
LIME = "#b8ff52"
BADGES = (TEAL, BLUE, PINK, PURPLE, GOLD, LIME)
SAGE = "#a9dfbc"
AMBER = "#ffcb81"
STONE = "#a8adb5"
CORAL = "#f19f93"
PAPER = "#efefec"
SPINNER = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
COLORS = {
    "You": BLUE,
    "Question": GOLD,
    "Codex": TEAL,
    "ChatGPT": TEAL,
    "Team": PINK,
    "Plan": PURPLE,
    "Summary": PURPLE,
    "Failed": RED,
    "Error": RED,
    "Files": GOLD,
    "Assignment": GOLD,
    "Run": LIME,
    "Tool": BLUE,
    "Search": BLUE,
    "Deck": PURPLE,
}


def status_color(pane, graphite=False):
    if graphite:
        if pane.display_status == "Needs input":
            return AMBER
        if pane.display_status in {"Failed", "Offline", "Stopped", "Interrupted"}:
            return CORAL
        return SAGE if pane.active else STONE
    if pane.display_status in {"Failed", "Offline", "Stopped", "Interrupted"}:
        return RED
    if pane.display_status in {"Needs input", "Retrying", "Starting", "Loading"}:
        return GOLD
    if pane.display_status in {"Thinking", "Planning"}:
        return PINK
    if pane.display_status in {"Done", "Completed"}:
        return LIME
    return BLUE if pane.display_status == "Following" else TEAL if pane.active else MUTED


def transcript(pane, display, mode, *, graphite=False, summary=False, history=None, loading=""):
    text = Text(no_wrap=False, overflow="fold")
    for row in transcript_rows(pane, display, summary=summary, history=history):
        label, value = row["label"], row["text"]
        command = row["kind"] in {"tool", "command", "search", "diff", "team"} or label == "Team"
        if text:
            text.append("\n" if command else "\n\n")
        color = COLORS.get(label, MUTED)
        if graphite:
            color = {"Failed": CORAL, "Error": CORAL, "Question": AMBER, "Codex": SAGE}.get(label, STONE)
        if row.get("status") in {"Failed", "Declined"}:
            color = CORAL if graphite else RED
        text.append(label + "  ", style="bold " + color)
        if row.get("status") and command:
            details = row["status"] + (f" · exit {row['exit']}" if "exit" in row else "")
            text.append(details + "  ", style=color)
        if row["kind"] == "diff" and not summary:
            text.append_text(format_diff(value, preview=history is None and display == "compact"))
        elif row["kind"] == "plan" and not summary:
            text.append_text(format_plan(value, graphite=graphite))
        elif label in {"Codex", "ChatGPT"}:
            text.append_text(format_message(value, graphite=graphite))
        elif graphite:
            text.append(value, style=STONE if command else PAPER)
        else:
            text.append(value, style="#d4bdff" if label == "Summary" else MUTED if command else WHITE)
    if not text:
        if loading:
            return Text(loading, style=STONE if graphite else MUTED, no_wrap=True, overflow="ellipsis")
        if graphite and not pane.thread:
            if mode == "live":
                return Text("Waiting for a local session…", style=STONE)
            if mode == "auto" and pane.slot == 0:
                return Text("Start a task here. Use /team to assign helpers.", style=PAPER)
            return Text("F2  Open a chat    F3  Choose a project", style=STONE)
        if pane.thread:
            text.append(
                "Waiting for activity…" if pane.child else "No saved messages yet.", style=MUTED
            )
        elif pane.slot == 0 and mode == "auto":
            text.append("Lead a task", style=f"bold {WHITE}")
            text.append(
                "\nCodex can assign parallel work. Try /team 5 followed by a task for five helpers.",
                style=MUTED,
            )
        elif mode == "live":
            text.append("Following local activity", style="bold " + WHITE)
            text.append("\nActive sessions appear here as they start.", style=MUTED)
        else:
            text.append("Available", style="bold " + WHITE)
            text.append("\nStart a separate chat or choose a session with F2.", style=MUTED)
    return text


def token_count(value):
    return f"{value:,}" if value is not None else "—"


def aligned(label, number, width, color=WHITE):
    """Keep the numeric column aligned even with wide or Unicode pane names."""
    value = token_count(number)
    line = Text(safe(label), style=MUTED, no_wrap=True)
    line.truncate(max(1, width - len(value) - 1), overflow="ellipsis", pad=True)
    line.append(" " + value, style=color)
    return line


class Details(Vertical):
    """The right column always follows the selected editor, including in zoom."""

    def __init__(self):
        super().__init__(id="details")
        self.summary = Static(id="usage-summary", markup=False)
        self.agents = OptionList(id="usage-list")
        self.breakdown = Static(id="usage-breakdown", markup=False)
        self.signature = None

    def compose(self):
        yield self.summary
        yield self.agents
        yield self.breakdown

    @on(OptionList.OptionSelected, "#usage-list")
    def focus_editor(self, event):
        event.stop()
        if event.option_id:
            self.app.action_pane(int(event.option_id))

    def refresh_usage(self, board, order, selected, model, shape):
        panes = [board.panes[slot] for slot in order]
        selected = order.index(selected)
        width = self.size.width
        if width < 12:
            return
        labels = tuple(self.app.engine.loading_label(pane) for pane in panes)
        key = (
            labels,
            width,
            self.size.height,
            board.stable_order,
            selected,
            model,
            board.mode,
            shape,
            tuple(
                (
                    p.slot,
                    p.thread,
                    p.name,
                    p.reference,
                    p.display_status,
                    p.child,
                    p.model,
                    p.effort,
                    p.usage,
                    p.usage_live,
                    p.busy,
                )
                for p in panes
            ),
        )
        if key == self.signature:
            return
        self.signature = key
        ready = [p.usage for p in panes if p.usage is not None]
        total = sum(usage.total for usage in ready) if ready else None
        label = "Split" if shape[0] == 1 and shape[1] > 1 else f"{shape[0]}×{shape[1]}"
        accent, hint = (SAGE, STONE) if board.stable_order else (TEAL, BLUE)
        highlight = SAGE if board.stable_order else LIME
        heading = Text("DETAILS", style="bold " + accent)
        heading.append(label.rjust(max(4, width - 7)), style=hint)
        if all(labels) and not ready and not any(p.items for p in panes):
            # The agent names and token totals are not known yet.
            heading.append("\n" + labels[selected], style=hint)
            self.summary.update(heading)
            self.agents.clear_options()
            self.breakdown.update("")
            return
        heading.append("\n")
        heading.append_text(
            aligned(
                "Reported total" if width >= 26 else "Grid total", total, width, "bold " + WHITE
            )
        )
        heading.append("\n")
        heading.append("Agent".ljust(max(6, width - 6)) + "Tokens", style=MUTED)
        self.summary.update(heading)
        tall = self.size.height >= len(panes) * 2 + 16
        options = []
        for index, p in enumerate(panes):
            if labels[index] and not (p.items or p.usage):
                line = Text(f"  {index + 1} {labels[index]}", style=hint, no_wrap=True, overflow="ellipsis")
                options.append(Option(line, id=str(p.slot)))
                continue
            dot = status_color(p, board.stable_order)
            title = (
                ("Lead" if p.slot == 0 and board.mode == "auto" else "Codex")
                if not p.child
                else "Helper"
            )
            name = p.name if p.name and (p.slot or p.reference or board.mode != "auto") else title
            line = Text("● ", style=dot, no_wrap=True)
            line.append_text(
                aligned(
                    f"{index + 1} {name}",
                    p.usage.total if p.usage else None,
                    width - 3,
                    highlight if index == selected else WHITE,
                )
            )
            if tall:
                line.append("\n  " + safe(compact(labels[index] or p.display_status, width - 4)), style=MUTED)
            options.append(Option(line, id=str(p.slot)))
        before = self.agents.highlighted
        scroll = self.agents.scroll_y
        self.agents.set_options(options)
        self.agents.highlighted = selected
        if before == selected:
            self.agents.scroll_to(y=scroll, animate=False)
        else:
            self.agents.scroll_to_highlight()
        pane = panes[selected]
        usage = pane.usage
        if labels[selected] and usage is None:
            self.breakdown.update(Text(labels[selected], style=hint))
            return
        details = Text(
            f"Codex {selected + 1}  ", style="bold " + accent, no_wrap=True, overflow="ellipsis"
        )
        details.append(safe(pane.display_status), style=status_color(pane, board.stable_order))
        details.append("\n")
        if pane.reference:
            details.append(safe(pane.origin), style=hint)
        else:
            details.append(f"{safe(pane.model or model)} · {effort_label(pane.effort)}", style=hint)
        details.append("\n")
        for name, attr in (
            ("Total", "total"),
            ("Input", "inputs"),
            ("  Cached", "cached"),
            ("Output", "outputs"),
            ("  Reasoning", "reasoning"),
            ("Last call", "last"),
            ("Context cap", "window"),
        ):
            color = {
                "total": highlight, "inputs": hint, "outputs": accent,
                "reasoning": STONE if board.stable_order else PINK,
            }.get(attr, WHITE)
            details.append_text(aligned(name, getattr(usage, attr, None), width, color))
            details.append("\n")
        note = (
            ("Live usage" if pane.usage_live else "Saved usage")
            if usage
            else ("No token data" if pane.reference else "Awaiting usage")
        )
        details.append(note, style=MUTED)
        self.breakdown.update(details)


class Composer(TextArea):
    class Submit(Message):
        def __init__(self, slot, value):
            super().__init__()
            self.slot, self.value = slot, value

    def __init__(self, slot):
        self.slot = slot
        super().__init__(
            id=f"draft-{slot}",
            soft_wrap=True,
            compact=True,
            highlight_cursor_line=False,
            placeholder="Ask Codex…",
            tab_behavior="focus",
        )

    def on_key(self, event: events.Key):
        if (event.character == "@" and not self.read_only and self.selection.is_empty
                and self.cursor_at_end_of_text and self.text.strip() and self.text[-1].isspace()
                and len(self.app.screen_stack) == 1):
            event.prevent_default()
            event.stop()
            self.app.menu("mention-inline", self.slot, self.text)
            return
        if event.key in {"enter", "shift+enter", "ctrl+j", "alt+enter"}:
            event.prevent_default()
            event.stop()
            if event.key == "enter":
                panes = self.app.engine.board.panes
                if self.slot < len(panes) and (self.text.strip() or panes[self.slot].attachments):
                    self.post_message(self.Submit(self.slot, self.text))
            else:
                self.insert("\n")

    async def _on_paste(self, event: events.Paste):
        # Textual runs the base handler for ordinary text unless explicitly prevented.
        if self.read_only or len(self.app.screen_stack) != 1:
            return
        from .compose import pasted_paths

        event.stop()
        if pasted_paths(event.text):
            event.prevent_default()
            self.app.menu("paste-paths", self.slot, event.text)


class TranscriptViewport(VerticalScroll):
    """Track deliberate scrollback independently of layout-driven adjustments."""

    reading_back = False

    def on_mouse_scroll_up(self, event: events.MouseScrollUp):
        if self.scroll_y > 0 and not (event.ctrl or event.shift):
            self.reading_back = True

    def watch_scroll_y(self, old_value, new_value):
        super().watch_scroll_y(old_value, new_value)
        if self.is_vertical_scroll_end:
            self.reading_back = False
        elif self.is_vertical_scrollbar_grabbed:
            self.reading_back = True


class Panel(Vertical):
    def __init__(self, slot):
        self.slot = slot
        self.last_signature = self.last_heading = None
        self.state = None
        self.header_line = Static(id=f"heading-{slot}", classes="heading")
        self.history = None
        self.loading_earlier = False
        self.history_button = Static(" History ", id=f"history-{slot}", classes="history-control")
        self.earlier_button = Static(" Earlier ", id=f"earlier-{slot}", classes="earlier-control")
        self.earlier_button.tooltip = "Load an earlier page of messages (/more)"
        self.copy_button = Static(" Copy ", id=f"copy-{slot}", classes="copy-control")
        self.copy_button.tooltip = "Copy latest reply or drag to another pane to review a share"
        for control in (self.history_button, self.earlier_button, self.copy_button):
            control.display = False
        self.expand_button = Static(" Expand ", id=f"expand-{slot}", classes="expand")
        self.expand_button.tooltip = "Expand or restore this chat (Ctrl+E)"
        self.question = Static(id=f"question-{slot}", classes="question", markup=False)
        self.pending_request = ""
        self.question.display = False
        self.dragging = False
        self.feed = Static(classes="feed", markup=False)
        self.viewport = TranscriptViewport(self.feed, classes="viewport", can_focus=False)
        self.picture = InlinePicture(slot)
        self.editor = Composer(slot)
        self.meta = Static(classes="meta", markup=False)
        super().__init__(id=f"panel-{slot}", classes="panel")

    def compose(self):
        with Horizontal(classes="heading-row"):
            yield self.header_line
            yield self.history_button
            yield self.earlier_button
            yield self.copy_button
            yield self.expand_button
        yield self.viewport
        yield self.picture
        yield self.question
        yield self.meta
        yield self.editor

    @on(events.MouseScrollUp)
    @on(events.MouseScrollDown)
    @on(events.MouseScrollLeft)
    @on(events.MouseScrollRight)
    def contain_wheel(self, event: events.MouseEvent):
        # Textual bubbles wheel input when a child reaches its limit. Only
        # undocked headings and borders should pass it on to the outer grid.
        if self.has_class("expanded") or not (
            event.widget is self or event.screen_y == self.header_line.region.y
        ):
            event.stop()

    def on_mouse_down(self, event):
        if self.app.grid_drag(self, event):
            return
        if (
            self.has_class("expanded")
            and event.button == 1
            and event.screen_x == self.region.right - 1
        ):
            self.dragging = True
            self.capture_mouse()
            event.stop()

    def on_mouse_move(self, event):
        if self.dragging:
            self.app.resize_split(event.screen_x)
            event.stop()

    def on_mouse_up(self, event):
        if self.dragging:
            self.dragging = False
            self.release_mouse()
            self.app.resize_split(event.screen_x)
            try:
                self.app.save_view()
            except OSError:
                self.app.notice("Could not save the split for next time.")
            event.stop()

    def on_click(self, event):
        if event.widget in (self.history_button, self.copy_button, self.earlier_button):
            event.stop()
            if event.widget is self.copy_button:
                self.copy_latest()
            elif event.widget is self.earlier_button:
                self.app.engine.schedule(self.earlier())
            else:
                self.toggle_history()
        elif event.widget is self.meta and self.meta.has_class("select-project"):
            event.stop()
            self.app.action_pane(self.slot)
            self.app.action_menu("folder")
        elif event.widget in (self.header_line, self.expand_button, self.question):
            event.stop()
            self.app.action_pane(self.slot)
            if event.widget is self.question:
                self.app.action_menu("answer")
            elif event.widget is self.expand_button or not self.has_class("graphite") or self.has_class("summary"):
                self.app.action_menu("expand")
        elif not isinstance(event.widget, Composer):
            self.screen.set_focus(self.editor, scroll_visible=False)

    def on_mount(self):
        self.viewport.anchor()

    @property
    def reading(self):
        return self.history is not None or (
            (self.has_class("graphite") or self.viewport.reading_back)
            and not self.viewport.is_vertical_scroll_end
        )

    def copy_latest(self):
        if self.state and self.app.engine.alive(self.state):
            copy_text(self.app, latest_result(self.state, self.history))

    def toggle_history(self):
        pane = self.state
        if pane is None or not self.app.engine.alive(pane):
            return
        if self.reading:
            self.history = None
            self.viewport.scroll_end(animate=False, immediate=True, x_axis=False)
        else:
            page = page_for(pane)
            if not page["items"] and not page["more"]:
                self.app.notice("No earlier messages in this pane.")
                return
            if self.has_class("summary"):
                self.app.expanded = self.slot
                self.app.arrange()
            self.history = page
        self.last_signature = None
        self.app.paint()
        self.viewport.scroll_end(animate=False, x_axis=False)

    async def earlier(self):
        pane, current = self.state, self.history
        if self.loading_earlier or not current or not self.app.engine.alive(pane):
            return
        self.loading_earlier = True
        try:
            before = current["items"][0]["key"] if current["items"] else None
            page = page_for(pane, before)
            if not page["items"] and pane.cursor:
                await self.app.engine.more(pane)
                if self.history is not current or not self.app.engine.alive(pane):
                    return
                page = page_for(pane, before)
            if not page["items"]:
                self.app.notice("No earlier messages to display.")
                return
            self.history = page
            self.last_signature = None
            self.app.paint()
            self.viewport.scroll_end(animate=False, x_axis=False)
        finally:
            self.loading_earlier = False

    def render_heading(self, pane, mode, number, loading):
        graphite = self.has_class("graphite")
        waiting = graphite and bool(self.pending_request or pane.questions)
        empty = bool(loading and not pane.items and not waiting)
        # Empty panes already say what is loading in their transcript. When
        # showing messages, put progress in the earlier control or the header.
        progress = loading and not (self.loading_earlier and self.earlier_button.display)
        active = (pane.active or bool(progress)) and not empty and not waiting and pane.display_status != "Needs input"
        icon = (
            SPINNER[int(time.monotonic() * 8) % len(SPINNER)]
            if active
            else ("✓" if pane.display_status in {"Done", "Completed"} else "●")
        )
        width = self.header_line.size.width
        status_label = "Needs you" if waiting else pane.display_status
        if empty:
            status_label = ""
        elif progress and not waiting and pane.display_status != "Needs input":
            status_label = "Loading…"
        key = (pane.name, pane.project_name, status_label, pane.child, pane.folder,
               mode, number, width, icon, graphite)
        if self.last_heading == key:
            return
        self.last_heading = key
        self.set_class(active, "busy")
        self.set_class(waiting, "waiting")
        name = pane.name or pane.project_name
        if not name and not empty:
            name = "Lead" if mode == "auto" and self.slot == 0 else pane.folder
        if name and pane.child and width >= 46:
            name = "Helper · " + name
        title = Text(no_wrap=True, overflow="ellipsis")
        if graphite:
            title.append(f"{number:02}", style=STONE)
        else:
            title.append(f" Codex {number} ", style=f"bold {INK} on {BADGES[self.slot % len(BADGES)]}")
        room = width - title.cell_len
        status = "" if empty else icon
        if status and room >= len(status_label) + 3:
            status += " " + safe(status_label)
        gap = room - len(status)
        if gap > 4:
            label = Text(safe(compact(name, 80)), style="bold " + (PAPER if graphite else WHITE))
            label.truncate(gap - 3, overflow="ellipsis", pad=True)
            title.append("  ")
            title.append_text(label)
            title.append(" ")
        else:
            title.append(" " * max(0, gap))
        if graphite:
            color = AMBER if waiting else status_color(pane, graphite=True)
            title.append(status, style=color)
        else:
            title.append(status, style="bold " + status_color(pane))
        self.header_line.update(title)

    def render_pane(self, pane, display, mode, default_model, number, request=""):
        self.pending_request = request
        graphite, summary = self.has_class("graphite"), self.has_class("summary")
        switched = pane is not self.state
        if switched or (summary and self.history is not None):
            self.history = None
            self.viewport.reading_back = False
            self.viewport.anchor()
        reading = self.reading
        loading = self.app.engine.loading_label(pane)
        self.render_heading(pane, mode, number, loading)
        self.picture.show_picture(None if summary else pane.picture)
        signature = (id(pane), pane.revision, display, mode, default_model, self.size,
                     request, graphite, summary, reading, loading, self.loading_earlier)
        if self.last_signature == signature:
            return
        self.last_signature = signature
        self.state = pane
        controls = graphite and not summary and bool(pane.items or pane.cursor)
        self.history_button.display = controls and self.size.width >= 43
        self.history_button.update(" Latest " if reading else " History ")
        self.history_button.tooltip = (
            "Return to live output (/history)" if reading
            else "Review messages and full output in this pane (/history)"
        )
        self.earlier_button.display = (
            controls and self.size.width >= 54 and self.history is not None and self.history["more"]
        )
        self.earlier_button.update(" Loading… " if self.loading_earlier else " Earlier ")
        self.copy_button.display = controls and self.size.width >= 62
        self.question.display = bool(pane.questions or request)
        if request:
            self.question.update(Text(f" Ctrl+R  {request}", no_wrap=True, overflow="ellipsis"))
            self.question.tooltip = "Review this request"
        elif pane.questions:
            first = next(iter(pane.questions.values()))
            count = f" ({len(pane.questions)})" if len(pane.questions) > 1 else ""
            line = Text(f" ? Ctrl+R{count}  {compact(first.title, 300)}", no_wrap=True)
            line.truncate(max(1, self.size.width), overflow="ellipsis")
            self.question.update(line)
            self.question.tooltip = Text(first.render())
        content = transcript(pane, display, mode, graphite=graphite, summary=summary,
                             history=self.history, loading=loading)
        if switched or self.feed.content != content:
            self.feed.update(content)
            # Only this pane can opt out of following an update.
            if not pane.held and not reading:
                self.viewport.scroll_end(animate=False, x_axis=False)
        if pane.reference:
            info = f"{pane.origin}   ·   /open original   ·   /fork request"
            placeholder = "Open with /open or continue with /fork…"
        else:
            model = pane.model or default_model
            owner = "via lead" if pane.child else pane.origin
            info = "  ·  ".join(
                filter(
                    None, [model, effort_label(pane.effort) if model else "", pane.project_name or pane.folder, owner]
                )
            )
            placeholder = (
                "Send a follow-up via the lead…"
                if pane.child
                else "Steer this turn…"
                if pane.turn
                else "Follow live · /fork to branch…"
                if pane.external_busy
                else "Ask Codex…"
                if not pane.thread
                else "Continue this chat…"
            )
        fresh = not (pane.thread or pane.reference or pane.pending or loading)
        self.meta.set_class(fresh, "select-project")
        if loading and not pane.items:
            info = placeholder = ""
        elif fresh:
            label = pane.project_name or pane.folder
            info = f"F3  {label}  ·  {model}  ·  {effort_label(pane.effort)}"
            if not pane.project_chosen:
                info = f"F3  Choose project  ·  {label}  ·  {model}"
        if pane.attachments:
            info = f"+{len(pane.attachments)} attached  ·  " + info
        if pane.held:
            info = "Scroll paused  ·  /hold   " + info
        if pane.pinned:
            info = "Pinned   " + info
        tint = STONE if graphite else BLUE if fresh else "#9ab4e8"
        self.meta.update(Text(safe(info), style=tint, no_wrap=True, overflow="ellipsis"))
        self.meta.tooltip = pane.cwd
        self.editor.placeholder = placeholder
        if switched and self.editor.text != pane.draft:
            self.editor.load_text(pane.draft)


class Dialog(ModalScreen):
    BINDINGS = [("escape", "cancel", "Cancel")]

    def action_cancel(self):
        self.dismiss(None)


class Choose(Dialog):
    def __init__(self, heading, options, active=0):
        self.heading, self.options, self.active = heading, options, active
        super().__init__()

    def compose(self):
        with Vertical(classes="dialog choice"):
            with VerticalScroll(classes="choice-prompt", can_focus=False):
                yield Label(self.heading, classes="dialog-title", markup=False)
            yield OptionList(*(Option(Text(str(text))) for _, text in self.options), id="choices")
            yield Static("↑ ↓  Select     Enter  Apply     Esc  Close", classes="hints")

    def on_mount(self):
        options = self.query_one("#choices", OptionList)
        options.highlighted = self.active
        options.focus()

    @on(OptionList.OptionSelected)
    def select(self, event):
        self.dismiss(self.options[event.option_index][0])


class ModelPicker(Dialog):
    """Stage both controls locally. One confirmation updates the originating pane."""

    BINDINGS = [
        Binding("left", "column('models')", priority=True),
        Binding("right", "column('levels')", priority=True),
        Binding("enter", "confirm", priority=True),
    ]

    def __init__(self, specs, model, effort, slot, focus_effort=False):
        super().__init__()
        self.specs = list(specs.values())
        self.spec = specs[model]
        self.slot = slot
        self.focus_effort = focus_effort
        self.models = OptionList(
            *(Option(Text(safe(s.label))) for s in self.specs), id="pair-models"
        )
        self.levels = OptionList(id="pair-levels")
        self.initial = effort

    def compose(self):
        with Vertical(classes="dialog model-picker"):
            yield Label(f"Codex {self.slot + 1}   /   Next turn", classes="dialog-title")
            with Horizontal(id="pair-lists"):
                with Vertical(id="model-column"):
                    yield Label("Model", classes="pair-label")
                    yield self.models
                with Vertical(id="level-column"):
                    yield Label("Reasoning", classes="pair-label")
                    yield self.levels
            yield Static("", id="pair-description", markup=False)
            with Horizontal(id="pair-actions"):
                yield Static("← →  Switch    ↑ ↓  Choose", id="pair-hint")
                yield Button("Cancel", id="pair-cancel")
                yield Button("Apply", id="pair-apply", variant="primary")

    def on_mount(self):
        self.models.highlighted = self.specs.index(self.spec)
        self.fill_levels(self.initial)
        self.action_column("levels" if self.focus_effort else "models")

    def action_column(self, name):
        self.set_focus(self.levels if name == "levels" else self.models)

    @property
    def effort(self):
        return list(self.spec.levels)[self.levels.highlighted or 0]

    def fill_levels(self, current):
        self.levels.clear_options()
        self.levels.add_options([Option(Text(effort_label(level))) for level in self.spec.levels])
        self.levels.highlighted = list(self.spec.levels).index(self.spec.resolve(current))
        self.describe()

    def describe(self):
        level = self.effort
        details = Text(f"{safe(self.spec.label)}  ·  {effort_label(level)}", style="bold " + TEAL)
        if self.spec.levels[level]:
            details.append("\n" + safe(self.spec.levels[level]), style=MUTED)
        self.query_one("#pair-description", Static).update(details)

    @on(OptionList.OptionHighlighted, "#pair-models")
    def change_model(self):
        spec = self.specs[self.models.highlighted or 0]
        if spec != self.spec:
            previous = self.effort
            self.spec = spec
            self.fill_levels(previous)

    @on(OptionList.OptionHighlighted, "#pair-levels")
    def change_effort(self):
        self.describe()

    def action_confirm(self):
        if self.focused is self.query_one("#pair-cancel"):
            self.dismiss(None)
            return
        self.change_model()
        self.dismiss((self.spec.name, self.effort))

    @on(Button.Pressed)
    def choose(self, event):
        if event.button.id == "pair-cancel":
            self.dismiss(None)
        else:
            self.action_confirm()


class Ask(Dialog):
    def __init__(self, label, prompt, value="", choices=None, password=False):
        self.heading, self.prompt, self.initial = label, prompt, value
        self.choices, self.password = choices, password
        super().__init__()

    def compose(self):
        with Vertical(classes="dialog ask"):
            yield Label(self.heading, classes="dialog-title", markup=False)
            with VerticalScroll(classes="notice-body"):
                yield Static(self.prompt, markup=False)
            if self.choices:
                with Horizontal(classes="buttons"):
                    for index, (_, title) in enumerate(self.choices):
                        yield Button(
                            title,
                            id=f"answer-{index}",
                            variant="primary" if index == 0 else "default",
                        )
            else:
                yield Input(value=self.initial, id="answer", password=self.password)
                yield Static("Enter  Confirm     Esc  Cancel", classes="hints")

    def on_mount(self):
        if self.choices:
            self.query(Button).last().focus()
        else:
            self.query_one(Input).focus()

    @on(Input.Submitted)
    def submit(self, event):
        self.dismiss(event.value)

    @on(Button.Pressed)
    def decide(self, event):
        self.dismiss(self.choices[int(event.button.id.split("-")[1])][0])


@dataclass(frozen=True)
class ProjectChoice:
    name: str
    path: str
    ident: str = ""
    url: str = ""


class ProjectPicker(Dialog):
    """Choose where a new thread belongs without touching the current conversation."""

    def __init__(self, engine, pane, sending=False, new=False):
        super().__init__()
        self.engine, self.pane = engine, pane
        self.sending = sending
        self.new = new
        self.web_only = False
        self.choices = []
        self.matches = []
        self.ready = False
        self.info = ""

    def compose(self):
        with Vertical(classes="dialog library project-picker"):
            title = "Choose project and send" if self.sending else "New chat   /   Choose project"
            yield Label(title, classes="dialog-title")
            yield Input(placeholder="Search projects or folders…", id="project-search")
            with Horizontal(classes="tabs project-sources"):
                yield Static("Loading projects…", id="project-info", markup=False)
                yield Button("ChatGPT links", id="web-filter", disabled=True)
            yield OptionList(id="projects")
            with Horizontal(classes="project-actions"):
                verb = "Send" if self.sending else "Select"
                yield Static(f"↓ Browse   Enter {verb}   Esc Back", classes="project-hint")
                if self.new:
                    yield Button("Clear pane", id="clear-pane")
                yield Button("Other folder…", id="other-folder")

    def on_resize(self, event: events.Resize):
        self.set_class(event.size.height < 26, "compact-picker")

    @on(Button.Pressed, "#clear-pane")
    def clear_pane(self):
        self.dismiss("clear")

    @on(Button.Pressed, "#web-filter")
    def web_filter(self, event):
        self.web_only = not self.web_only
        event.button.label = "All projects" if self.web_only else "ChatGPT links"
        search = self.query_one(Input)
        search.value = ""
        search.focus()
        self.filter_projects()

    def on_mount(self):
        self.query_one(Input).focus()
        self.run_worker(self.load(), exit_on_error=False)

    async def load(self):
        current = ProjectChoice("Use folder only", self.pane.cwd)
        local = []
        try:
            rows = await self.engine.server.projects() if self.engine.online else []
            for row in rows:
                for root in row.get("roots") or []:
                    path = root.get("path") if isinstance(root, dict) else None
                    if isinstance(path, str) and Path(path).is_absolute():
                        name = safe(row.get("name") or Path(path).name or path)
                        local.append(ProjectChoice(name, path, row["id"]))
            self.info = f"Saved folders  ·  {len(local)}" if local else "No saved folders available"
        except (RuntimeError, OSError, ValueError):
            self.info = "Project list unavailable · F9 reconnects"
        try:
            links = await asyncio.to_thread(web_projects)
        except OSError:
            links = []
        if not self.is_mounted:
            return
        preferred = next(
            (
                p for p in local
                if Path(p.path) == Path(current.path)
                and (not self.pane.project_id or p.ident == self.pane.project_id)
            ),
            None,
        )
        self.choices = [current, *local]
        if preferred and (self.pane.project_id or not self.pane.project_chosen):
            self.choices.remove(preferred)
            self.choices.insert(0, preferred)
        if links:
            button = self.query_one("#web-filter", Button)
            button.disabled = False
            button.label = f"ChatGPT links ({len(links)})"
            button.tooltip = "Open a project in ChatGPT without sending your draft"
            self.choices.extend(ProjectChoice(name, "", url=url) for name, url in links)
        else:
            self.query_one("#web-filter", Button).display = False
        self.ready = True
        self.filter_projects()

    @on(Input.Changed, "#project-search")
    def filter_projects(self):
        if not self.ready:
            return
        term = self.query_one(Input).value.strip().casefold()
        self.matches = [
            p for p in self.choices
            if (not self.web_only or p.url)
            and (term in p.name.casefold() or term in p.path.casefold())
        ]
        if term:
            self.matches.sort(key=lambda p: (term != p.name.casefold(), term not in p.name.casefold()))
        options = self.query_one("#projects", OptionList)
        options.clear_options()
        listing = []
        for p in self.matches:
            line = Text()
            label = "ChatGPT ↗" if p.url else "Codex" if p.ident else "Folder"
            line.append(f" {label:<10}", style="bold " + (PINK if p.url else TEAL))
            line.append(safe(p.name), style="bold " + WHITE)
            line.append("\n  " + (safe(p.path) or "Open in ChatGPT · no local folder"), style=MUTED)
            listing.append(Option(line))
        options.add_options(listing)
        if listing:
            options.highlighted = 0
        info = "Opens in ChatGPT · draft stays here" if self.web_only else self.info
        self.query_one("#project-info", Static).update(info if listing else "No matching projects")

    @on(Input.Submitted)
    def use_first(self):
        if self.matches:
            self.dismiss(self.matches[0])

    @on(OptionList.OptionSelected)
    def select(self, event):
        if event.option_index < len(self.matches):
            self.dismiss(self.matches[event.option_index])

    @on(Button.Pressed, "#other-folder")
    def other(self):
        self.dismiss("manual")

    def on_key(self, event):
        if event.key == "down" and isinstance(self.focused, Input) and self.matches:
            self.query_one(OptionList).focus()
            event.stop()
            event.prevent_default()


class Sessions(Dialog):
    def __init__(self, engine):
        self.engine = engine
        self.source = "local"
        self.rows = []
        self.cursor = None
        self.generation = 0
        self.debounce = None
        self.snapshots = None
        self.remote = None
        super().__init__()

    def compose(self):
        with Vertical(classes="dialog library"):
            yield Label("Open a session", classes="dialog-title")
            with Horizontal(classes="tabs"):
                yield Button("Local Codex", id="local", variant="primary")
                yield Button("ChatGPT", id="chats")
                yield Button("Codex Cloud", id="cloud")
            yield Input(placeholder="Search recent sessions…", id="search")
            yield Static("Loading sessions…", id="result-info", markup=False)
            yield OptionList(id="sessions")
            yield Static("Enter  Open     ↓  Browse     Esc  Back", classes="hints")

    def on_mount(self):
        self.query_one("#search", Input).focus()
        self.refresh_list()

    def refresh_list(self, more=False):
        if more and not self.cursor:
            return
        self.generation += 1
        self.query_one("#result-info", Static).update(
            "Loading more sessions…" if more else "Loading sessions…"
        )
        # Keep the existing page usable. Only its fetch action is pending.
        cursor, self.cursor = self.cursor if more else None, None
        if more:
            self.query_one("#sessions", OptionList).replace_option_prompt_at_index(
                len(self.rows), Text("Loading…", style=MUTED)
            )
        key = self.query_one("#search", Input).value.strip()
        self.run_worker(
            self.load(self.generation, key, cursor),
            exclusive=True,
            group="library",
            exit_on_error=False,
        )

    async def load(self, generation, term, previous_cursor):
        more = bool(previous_cursor)
        try:
            cursor = None
            info = ""
            if self.source == "local":
                page = await self.engine.server.recent(term, previous_cursor, limit=50)
                rows = page["data"]
                cursor = page.get("nextCursor")
                info = "Desktop and CLI history · opens in follow mode"
            else:
                if self.source == "chats":
                    if self.snapshots is None:
                        self.snapshots = await asyncio.to_thread(chat_rows)
                    rows = self.snapshots
                    info = "Saved ChatGPT copies · /open original · /import for a newer export"
                else:
                    if self.remote is None:
                        self.remote = [cloud_session(row) for row in await cloud_tasks()]
                    rows = self.remote
                    info = "Codex Cloud tasks · /open for the full task"
                rows = [r for r in rows if term.casefold() in title_of(r).casefold()]
                limit = (len(self.rows) if more else 0) + 80
                cursor = True if len(rows) > limit else None
                rows = rows[len(self.rows) if more else 0 : limit]
            if not self.is_mounted or generation != self.generation:
                return
            if more:
                self.rows.extend(rows)
            else:
                self.rows = rows
            self.cursor = cursor
            options = self.query_one("#sessions", OptionList)
            previous = options.highlighted or 0
            options.clear_options()
            listing = []
            for row in self.rows:
                project = Path(row.get("cwd") or "").name
                detail = compact(row.get("statusText") or project or "Codex", 23)
                line = Text(no_wrap=True, overflow="ellipsis")
                line.append(dated(row).ljust(13), style=MUTED)
                line.append(safe(detail).ljust(25), style=TEAL)
                line.append(safe(title_of(row)), style=WHITE)
                listing.append(Option(line))
            if cursor:
                listing.append(Option(Text("Load more sessions", style=TEAL)))
            options.add_options(listing)
            options.highlighted = previous if more else 0
            self.query_one("#result-info", Static).update(
                info if self.rows else "No matching sessions. " + info
            )
        except Exception as error:
            if self.is_mounted and generation == self.generation:
                self.query_one("#result-info", Static).update(compact(error, 190))
                options = self.query_one("#sessions", OptionList)
                if more and options.option_count == len(self.rows) + 1:
                    self.cursor = previous_cursor
                    options.replace_option_prompt_at_index(len(self.rows), Text("Retry loading more", style=TEAL))
                else:
                    options.clear_options()
                    self.rows = []
                    self.cursor = None

    @on(Button.Pressed)
    def switch(self, event):
        self.source = event.button.id
        for button in self.query(Button):
            button.variant = "primary" if button.id == self.source else "default"
        self.rows = []
        self.query_one("#sessions", OptionList).clear_options()
        search = self.query_one("#search", Input)
        if self.debounce:
            self.debounce.stop()
        with self.prevent(Input.Changed):
            search.value = ""
        search.focus()
        self.refresh_list()

    @on(Input.Changed, "#search")
    def search(self):
        self.generation += 1
        self.rows = []
        self.cursor = None
        self.query_one("#result-info", Static).update("Loading sessions…")
        self.query_one("#sessions", OptionList).clear_options()
        if self.debounce:
            self.debounce.stop()
        self.debounce = self.set_timer(0.24, self.refresh_list)

    @on(Input.Submitted, "#search")
    def use_first(self):
        if self.rows:
            self.dismiss(self.rows[0])

    def on_key(self, event):
        if event.key == "down" and isinstance(self.focused, Input):
            self.query_one("#sessions", OptionList).focus()
            event.stop()
            event.prevent_default()

    @on(OptionList.OptionSelected)
    def select(self, event):
        if event.option_index < len(self.rows):
            self.dismiss(self.rows[event.option_index])
        elif self.cursor:
            self.refresh_list(more=True)
