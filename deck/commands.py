"""A single keyboard-first picker for actions, agents, results and native tools."""

import time
from collections import deque
from dataclasses import dataclass
from weakref import ref

from rich.text import Text
from textual import on
from textual.binding import Binding
from textual.containers import Vertical
from textual.widgets import Input, Label, OptionList, Static
from textual.widgets.option_list import Option

from .grid_content import _project
from .model import PaneState, compact, normalize_item, safe
from .rpc import CodexError
from .views import Ask, Dialog


ACTIONS = {
    "inbox": "Answer questions and review permissions",
    "login": "Sign in with ChatGPT",
    "attach": "Attach an image, audio clip or local path",
    "paste-image": "Paste screenshot from clipboard",
    "gallery": "View, compare and select images",
    "viewer": "Annotate an image in this terminal",
    "preview": "Inspect a text file, image or folder",
    "paste-paths": "Attach file paths from the clipboard",
    "attachments": "Review or remove attachments",
    "queue": "Queue a follow-up or edit pending work",
    "assign": "Send to a specific agent",
    "broadcast": "Review and send to selected agents",
    "agents": "Jump to a project or agent",
    "mention": "Add a reviewed @agent reply, result, file or project to this draft",
    "share": "Share a selected result with another pane's draft",
    "activity": "Review the recent activity timeline",
    "alerts": "Turn the terminal bell on or off for new inbox requests",
    "history": "Toggle full history in the current pane",
    "copy": "Copy the latest reply",
    "workflow": "Use a reusable task or prompt template",
    "role": "Add a specialist role to the draft",
    "goal": "Review a thread goal and budget",
    "workspace": "Save or restore a workspace",
    "brief": "See what each agent is doing",
    "tools": "Inspect connected MCP servers and tools",
    "skills": "Add an available skill to your draft",
    "results": "Review outputs from all panes",
    "diff": "Inspect reported file changes",
    "search": "Search agents, projects, files and open transcripts",
    "pin": "Pin or unpin this pane near the front",
    "hold": "Pause or resume automatic scrolling",
    "usage": "Check account usage limits",
    "name": "Name this agent",
    "sessions": "Search saved sessions and recent chats",
    "new": "Create a new chat",
    "folder": "Search saved projects and folders for this new chat",
    "layout": "Change pane layout",
    "lock": "Lock or unlock adaptive pane sizes",
    "resize": "Adjust adaptive pane width and height",
    "mode": "Auto, solo or live",
    "commands": "Change command output detail",
    "model": "Change model and reasoning",
    "access": "Review project permissions",
    "expand": "Expand or restore this pane",
    "open": "Open the source conversation",
    "more": "Load earlier turns",
    "details": "Toggle token details",
    "update": "Check for updates",
    "help": "Show shortcuts",
}
EXTRA_COMMANDS = {
    "palette", "tools", "skills", "agents", "brief", "results", "search", "diff", "hold", "pin", "usage",
    "mention", "share", "activity", "alerts", "history", "copy",
}


class Picker(Dialog):
    BINDINGS = [
        Binding("up", "step(-1)", priority=True),
        Binding("down", "step(1)", priority=True),
        Binding("enter", "accept", priority=True),
    ]
    DEFAULT_CSS = """
    Picker .dialog { width: 88; max-width: 96%; height: 28; max-height: 96%; padding: 0 1; }
    Picker OptionList { height: 1fr; }
    """

    def __init__(self, title, choices, query=""):
        super().__init__()
        self.heading = title
        # Accept a third, searchable text field without expanding every list
        # item into a whole transcript. Match before applying the display cap.
        choices = list(choices)
        self.rows = [(key, label) for key, label, *_ in choices]
        self.index = [" ".join([label, *body]).casefold() for _, label, *body in choices]
        self.matches = []
        self.initial = query

    def compose(self):
        with Vertical(classes="dialog"):
            yield Label(self.heading, classes="dialog-title", markup=False)
            yield Input(self.initial, placeholder="Type to filter…", id="filter")
            yield OptionList(id="matches")
            yield Static("↑ ↓  Select     Enter  Open     Esc  Close", classes="hints")

    def on_mount(self):
        self.filter_rows(self.initial)
        self.query_one(Input).focus()

    def filter_rows(self, term):
        parts = term.casefold().strip().split()
        self.matches = [row for row, text in zip(self.rows, self.index) if all(p in text for p in parts)]
        options = self.query_one(OptionList)
        options.clear_options()
        options.add_options(Option(Text(safe(label))) for _, label in self.matches[:200])
        options.highlighted = 0 if self.matches else None
        self.query_one(".hints", Static).update(
            f"{min(200, len(self.matches))} of {len(self.matches)}   ↑ ↓ Select   Enter Open   Esc Close"
            if self.matches else "No matches   ·   Esc Close"
        )

    @on(Input.Changed)
    def filtered(self, event):
        self.filter_rows(event.value)

    def action_step(self, delta):
        options = self.query_one(OptionList)
        if self.matches:
            options.highlighted = ((options.highlighted or 0) + delta) % min(len(self.matches), 200)

    def action_accept(self):
        index = self.query_one(OptionList).highlighted
        if index is not None and index < len(self.matches):
            self.dismiss(self.matches[index][0])

    @on(OptionList.OptionSelected)
    def select(self, event):
        if event.option_index < len(self.matches):
            self.dismiss(self.matches[event.option_index][0])


def public_result(item):
    """Keep search, preview and clipboard on the same public transcript projection."""
    try:
        row = _project(item)
    except (TypeError, ValueError, KeyError, AttributeError):
        return "", ""
    return (row["label"], row["text"]) if row else ("", "")


def agent_name(pane):
    return compact(safe(pane.name or pane.project_name or pane.folder), 45)


@dataclass(frozen=True)
class Excerpt:
    title: str
    text: str

    def row(self):
        return self, self.title + "   " + compact(self.text, 160), self.text


def searchable_items(board, mode, source_only=None):
    """Freeze excerpts at selection time so streaming cannot swap the chosen output."""
    agents, files, items = [], [], []
    for number, slot in enumerate(board.display_order(), 1):
        p = board.panes[slot]
        if source_only is not None and p is not source_only:
            continue
        name = f"{number} · {agent_name(p)}"
        if mode in {"search", "palette"}:
            agents.append((p, f"Agent  ·  {name}  ·  {p.display_status}  ·  {safe(p.folder)}",
                           safe(p.cwd) + " " + safe(p.project_name)))
        if mode == "mention":
            files.append(Excerpt(f"Project  ·  {name}", safe(p.cwd)).row())
        paths = set()
        for item in reversed(p.items.values()):
            kind = item.get("type")
            if mode == "diff" and kind not in {"fileChange", "turnDiff"}:
                continue
            if mode in {"mention", "share", "results"} and kind not in {
                "agentMessage", "commandExecution", "fileChange", "turnDiff", "error",
                "mcpToolCall", "dynamicToolCall", "plan",
            }:
                continue
            if kind == "fileChange" and mode in {"mention", "search", "palette"}:
                for change in item.get("changes") or []:
                    if not isinstance(change, dict):
                        continue
                    path = safe(change.get("path"))
                    if path and path not in paths:
                        paths.add(path)
                        files.append(Excerpt(f"File  ·  {name}", path + "\nFolder  ·  " + safe(p.cwd)).row())
            label, text = public_result(item)
            if text:
                items.append(Excerpt(f"{name}  ·  {safe(label)}", text).row())
    return agents + items + files


class CommandsMixin:
    def observe_activity(self):
        """Capture status changes without retaining request contents or old conversations."""
        if not hasattr(self, "_activity_log"):
            self._activity_log = deque(maxlen=200)
            self._activity_last = {}
            self._bell_enabled = False
        incoming = False
        current = {}
        for p in self.engine.board.panes:
            requests = frozenset(k for k, r in self._requests.items() if r.pane is p)
            attention = requests | frozenset(p.questions)
            key = id(p)
            status = "Needs input" if attention else p.display_status
            previous = self._activity_last.get(key)
            current[key] = (status, attention)
            if previous != current[key]:
                if previous and attention - previous[1]:
                    incoming = True
                row = f"{time.strftime('%H:%M:%S')}   {agent_name(p)}  ·  {status}"
                self._activity_log.appendleft((ref(p), row))
        self._activity_last = current
        if incoming and self._bell_enabled:
            self.bell()

    async def activity_menu(self, action, arg):
        self.observe_activity()
        if action == "alerts":
            choice = arg.strip().casefold()
            if not choice:
                choice = await self.dialog(Ask(
                    "New request alerts", "Use the terminal bell for new requests in this session? "
                    "The terminal may play a sound, flash or stay silent.",
                    choices=[("on", "Turn on"), ("off", "Turn off"), (None, "Cancel")],
                ))
                if not choice:
                    return
            if choice not in {"on", "off"}:
                raise CodexError("Use /alerts on or /alerts off.")
            self._bell_enabled = choice == "on"
            self.notice("New request alerts " + choice + " for this session.")
            return
        target = await self.dialog(Picker("Activity  ·  Latest 200 changes", list(self._activity_log), arg))
        if target is not None:
            p = target()
            if p and self.engine.alive(p):
                self.action_pane(p.slot)
            else:
                self.notice("That conversation is no longer open.")

    async def mention_draft(self, pane, text):
        await self.result_picker("mention", pane, text[1:].strip(), marker=text)

    async def inline_mention(self, pane, text):
        if self.panels[pane.slot].editor.text != text:
            raise CodexError("The draft changed. Type @ again to add context.")
        await self.result_picker("mention", pane, "")

    async def extra_menu(self, action, pane, arg):
        board = self.engine.board
        if action == "palette":
            command = await self.dialog(Picker("Commands", [
                *((key, f"/{key:<14}  {title}") for key, title in ACTIONS.items()),
                *((f"layout {key}", f"/layout {key:<10}  {key.title()} layout")
                  for key in ("adaptive", "equal", "focus", "overview", "lead", "grid", "columns")),
                *searchable_items(board, action),
            ], arg))
            if isinstance(command, str) and self.engine.alive(pane):
                key, _, value = command.partition(" ")
                if key == "folder" and (pane.thread or pane.reference):
                    key = "new"
                await self.perform_menu(key, pane.slot, value)
            elif command:
                await self._open_result(pane, command)
        elif action in {"activity", "alerts"}:
            await self.activity_menu(action, arg)
        elif action == "history":
            self.panels[pane.slot].toggle_history()
        elif action == "copy":
            self.panels[pane.slot].copy_latest()
        elif action in ("agents", "brief"):
            choices = []
            for n, slot in enumerate(board.display_order(), 1):
                other = board.panes[slot]
                description = f"{n:>2}  {agent_name(other)}   ·   {other.display_status}"
                if action == "brief":
                    latest = next((normalize_item(x, "full")[1] for x in reversed(other.items.values())
                                   if x.get("type") == "agentMessage" and x.get("text")), "")
                    description += "   " + compact(safe(latest), 140)
                choices.append((other, description))
            target = await self.dialog(Picker("Jump to conversation", choices, arg))
            if target and self.engine.alive(target):
                self.action_pane(target.slot)
        elif action == "hold":
            pane.held = not pane.held
            viewport = self.panels[pane.slot].viewport
            if pane.held:
                viewport.release_anchor()
            else:
                viewport.anchor()
                viewport.scroll_end(animate=False, x_axis=False)
            pane.change()
        elif action == "pin":
            if pane.slot == 0:
                self.notice("The lead is always first.")
            else:
                pane.pinned = not pane.pinned
                pane.change()
        elif action in {"search", "results", "diff", "share", "mention"}:
            await self.result_picker(action, pane, arg)
        elif action == "skills":
            response = await self.engine.server.call("skills/list", {"cwds": [pane.cwd]}, timeout=15)
            choices = []
            for row in response.get("data", []):
                for skill in row.get("skills", []):
                    if skill.get("enabled", True) and skill.get("path") and skill.get("name"):
                        desc = skill.get("shortDescription") or skill.get("description") or ""
                        choices.append((skill, f"{skill['name']}   ·   {compact(safe(desc), 95)}"))
            if not choices:
                raise CodexError("No enabled skills were reported for this project.")
            skill = await self.dialog(Picker("Add a skill to this draft", choices, arg))
            if skill:
                self.add_parts(pane, [{"type": "skill", "name": skill["name"], "path": skill["path"]}])
        elif action == "tools":
            await self.choose_tool(pane, arg)
        elif action == "usage":
            response = await self.engine.server.call("account/rateLimits/read", {}, timeout=15)
            report = response.get("rateLimits") or {}
            lines = []
            for kind in ("primary", "secondary"):
                window = report.get(kind) or {}
                if window.get("usedPercent") is not None:
                    duration = window.get("windowDurationMins")
                    label = f"{duration} min" if duration else kind.title()
                    lines.append(f"{label}   ·   {window['usedPercent']}% used")
            await self.dialog(Ask("Account limits", "\n".join(lines) or "No usage window reported.",
                                  choices=[(True, "Close")]))

    async def choose_tool(self, pane, arg):
        options, seen = [], set()
        params = {"limit": 50}
        if pane.thread and not pane.reference:
            params["threadId"] = pane.thread
        while True:
            response = await self.engine.server.call("mcpServerStatus/list", params.copy(), timeout=20)
            for server in response.get("data", []):
                name = server.get("name", "")
                auth = server.get("authStatus") or "unknown"
                tools = server.get("tools") or {}
                if not tools:
                    options.append(((name, "", {}), f"{name}  ·  {auth}  ·  No tools reported"))
                for key, spec in tools.items():
                    options.append(((name, key, spec), f"{name}  /  {key}   ·   {auth}"))
            cursor = response.get("nextCursor")
            if not cursor or cursor in seen:
                break
            seen.add(cursor)
            params["cursor"] = cursor
        if not options:
            raise CodexError("No MCP tools reported by this Codex runtime.")
        selection = await self.dialog(Picker("MCP tools and authentication", options, arg))
        if selection and self.engine.alive(pane):
            name, key, spec = selection
            if not key:
                self.notice("No callable tools for this server.")
                return
            if await self.dialog(Ask(
                f"{safe(name)} / {safe(key)}", safe(spec.get("description") or "No description.")[:2000],
                choices=[(True, "Add to draft"), (False, "Close")],
            )):
                self.add_parts(pane, [{"type": "text", "text": f"Use the available tool {name}/{key}.",
                                       "text_elements": []}])

    async def result_picker(self, action, pane, arg, marker=None):
        board = self.engine.board
        rows = searchable_items(board, action, pane if action == "share" else None)
        if not rows:
            raise CodexError("No matching items in the loaded transcripts.")
        heading = {
            "mention": "Mention  ·  Select an excerpt to add",
            "share": "Share  ·  Choose an output from this pane",
        }.get(action, f"{action.title()}  ·  Open panes")
        choice = await self.dialog(Picker(heading, rows, arg))
        if not choice or not self.engine.alive(pane):
            return
        target = pane
        if action == "share":
            choices = []
            for number, slot in enumerate(board.display_order(), 1):
                other = board.panes[slot]
                if other is not pane and not other.reference:
                    route = " via lead" if other.child else ""
                    choices.append((other, f"{number} · {agent_name(other)}{route} · {safe(other.cwd)}"))
            if not choices:
                raise CodexError("Open another local pane to share this output.")
            target = await self.dialog(Picker("Add to another draft", choices))
            if not target:
                return
        await self._open_result(target, choice, action in {"mention", "share"}, marker)

    async def _open_result(self, target, choice, insert=False, marker=None):
        if isinstance(choice, PaneState):
            if self.engine.alive(choice):
                self.action_pane(choice.slot)
            return
        from .terminal_content import copy_text

        if not self.engine.alive(target):
            raise CodexError("The selected pane is no longer open.")
        original = (target.thread, target.reference, target.cwd, target.draft)
        route = " via lead" if target.child else ""
        destination = f"{agent_name(target)}{route} · {safe(target.cwd)}"
        options = [("copy", "Copy"), (None, "Close")]
        if not target.reference:
            options.insert(0, ("add", "Add to draft" if insert else "Attach to draft"))
        result = await self.dialog(Ask(
            choice.title, f"Destination · {destination}\n\n{choice.text}", choices=options,
        ))
        if result == "copy":
            copy_text(self, choice.text)
        elif result == "add":
            if (not self.engine.alive(target) or target.reference or target.pending
                    or target.slot in self.sending or target.choosing_project
                    or original != (target.thread, target.reference, target.cwd, target.draft)):
                raise CodexError("That destination changed. Reopen the picker and review the draft.")
            context = f"Reference material only ({choice.title}):\n{choice.text}"
            if not insert:
                self.add_parts(target, [{"type": "text", "text": context, "text_elements": []}])
                return
            editor = self.panels[target.slot].editor
            if editor.text != target.draft or (marker is not None and marker != editor.text):
                raise CodexError("The draft changed. Reopen the picker and review the draft.")
            if marker is not None:
                editor.load_text("")
            editor.insert(("\n\n" if editor.text else "") + context,
                          location=editor.document.end, maintain_selection_offset=False)
            target.draft = editor.text
            self.action_pane(target.slot)
            self.notice("Added the reviewed excerpt to the draft. Nothing was sent.")
