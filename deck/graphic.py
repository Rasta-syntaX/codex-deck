"""Native grid adapter. Only the asyncio loop owns the board and the Codex connection."""

import asyncio
import base64
import json
import re
import secrets
import tempfile
from collections import deque
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace

from . import media
from .compose import AttachmentsMixin, attachment, describe, verify_attachments
from .engine import Engine
from .grid_content import page_for
from .grid_inbox import GridInbox
from .native import serve
from .library import chat_rows, home_dir, read_file, write_file
from .model import compact, safe, title_of
from .workflow import snapshot, stage_workspace

WORKSPACES = "grid-workspaces.json"
LAYOUTS = ("adaptive", "equal", "focus", "overview")
MAX_TEXT = 128_000


def _token():
    return secrets.token_urlsafe(16)


def _text(value):
    if not isinstance(value, str) or len(value) > MAX_TEXT or "\0" in value:
        raise ValueError("Use text up to 128,000 characters.")
    return value


def _records():
    saved = read_file(WORKSPACES, None)
    if saved is None and not (home_dir() / WORKSPACES).exists():
        return {}
    if not isinstance(saved, dict):
        raise ValueError("Saved grids are unreadable. The file was left untouched.")
    return saved


def _upload(name, encoded):
    """Accept only file bytes selected in the client, never a local path."""
    if not isinstance(encoded, str) or len(encoded) > 22_369_624:
        raise ValueError("Choose a file up to 16 MiB.")
    raw = base64.b64decode(encoded, validate=True)
    if not 0 < len(raw) <= media.MAX_BYTES:
        raise ValueError("Choose a non-empty file up to 16 MiB.")
    suffix = Path(name).suffix.lower()
    if suffix in {".jpg", ".jpeg", ".png", ".gif", ".webp"}:
        path = media.cached_image(encoded, home_dir())
        if not path:
            raise ValueError("Choose a valid raster image up to 20 megapixels.")
    else:
        if suffix not in {".txt", ".md", ".json", ".csv", ".pdf", ".log",
                          ".ogg", ".wav", ".mp3", ".m4a", ".flac"}:
            raise ValueError("Choose an image, audio, PDF, text, Markdown, CSV, JSON or log file.")
        folder = home_dir() / "uploads"
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        if media._link(folder.lstat()):
            raise ValueError("The upload folder must be local.")
        label = re.sub(r"[^a-zA-Z0-9._ -]", "_", Path(name).stem)[:60].strip(" .")
        with tempfile.NamedTemporaryFile(dir=folder, suffix="-" + (label or "file") + suffix,
                                         delete=False) as file:
            file.write(raw)
            path = file.name
    return attachment(path, str(home_dir()))


class Grid(AttachmentsMixin):
    def __init__(self, cwd, *, model="", effort="high", mode="auto", layout=None, read_only=False):
        self.message = ""
        self.engine = Engine(cwd, self.notice, self._request, model, read_only, effort)
        self.engine.board.mode = mode
        self.inbox = GridInbox(self.engine)
        self.engine.inbox_event = self.inbox.event
        self.layout = {"grid": "equal", "columns": "equal", "lead": "focus"}.get(layout, layout or "adaptive")
        self.workspace = ""
        self.init_attachments()
        self.sending = set()
        self._panes = {}
        self._catalogs = {"projects": deque(maxlen=3), "sessions": deque(maxlen=3)}
        self._images = {}
        self._pages = {}
        self._tickets = {}
        self._last_state = None
        self._version = None
        self._locked = set()
        self._loading = False

    def _request(self, msg):
        self.inbox.receive(msg)

    def notice(self, message):
        self.message = compact(safe(message), 300)

    def _sync(self):
        # Slots can be reused by helpers and by the picker. An old tab must never
        # deliver a response to the replacement even if the slot number matches.
        panes = self.engine.board.panes
        current = {id(p): key for key, p in self._panes.items()}
        self._panes = {current.get(id(p)) or _token(): p for p in panes}
        self._pages = {k: v for k, v in self._pages.items() if k in self._panes}
        self._images = {k: v for k, v in self._images.items() if k in self._panes}
        self._tickets = {k: v for k, v in self._tickets.items() if k in self._panes}

    def _ticket(self, key, pane, kind):
        # A slot can keep its identity across multiple turns. Bind actions to
        # the exact recipient, turn and attachments the user was looking at.
        if kind == "route":
            owner = self.engine.board.find(pane.parent) if pane.child else pane
            identity = (pane.cwd, pane.project_id, pane.thread, pane.model, pane.effort,
                        owner.thread if owner else None, owner.turn if owner else None)
        else:
            identity = json.dumps(pane.attachments, sort_keys=True)
        tickets = self._tickets.setdefault(key, {})
        if kind not in tickets or tickets[kind][0] != identity:
            tickets[kind] = (identity, _token())
        return tickets[kind][1]

    def note_picture(self, pane, picture):
        self._sync()
        key = next((k for k, p in self._panes.items() if p is pane), None)
        if key is None:
            return
        pictures = self._images.setdefault(key, {})
        if picture not in pictures.values():
            pictures[_token()] = picture
            if len(pictures) > 32:
                del pictures[next(iter(pictures))]
        pane.change()

    def _row(self, key, pane):
        cached = self._pages.get(key)
        if cached is None or cached[0] != pane.revision:
            self._pages[key] = pane.revision, page_for(pane)
        pictures = self._images.get(key, {})
        return {
            "id": key, "slot": pane.slot, "name": safe(pane.name), "folder": pane.folder,
            "route": self._ticket(key, pane, "route"),
            "attachmentKey": self._ticket(key, pane, "attachmentKey"),
            "cwd": pane.cwd, "project": safe(pane.project_name),
            "model": pane.model or self.engine.default_model, "effort": pane.effort,
            "access": self.engine.access_label(pane).removeprefix("F11 "),
            "status": pane.display_status, "busy": pane.busy, "active": pane.active,
            "loading": self.engine.loading_label(pane),
            "canStop": bool(pane.turn and pane.owned), "externalBusy": pane.external_busy,
            "pinned": pane.pinned, "child": pane.child, "available": pane.available,
            "thread": pane.thread, "reference": pane.reference, "draft": pane.draft,
            "usage": asdict(pane.usage) if pane.usage else None,
            "requests": self.inbox.rows(pane),
            "pictures": [{"key": token, "title": compact(pic.title, 80)}
                         for token, pic in pictures.items()],
            "attachments": [self._filename(part) for part in pane.attachments],
            **self._pages[key][1],
        }

    @staticmethod
    def _filename(part):
        if part["type"] == "text":
            return Path(part["text"]).name
        return describe(part)

    def state(self):
        self._sync()
        self.scan_media()
        engine = self.engine
        return {
            "online": engine.online,
            "status": "Sign in with codex-deck login, then reconnect." if engine.needs_login else engine.status,
            "notice": self.message, "workspace": self.workspace, "layout": self.layout,
            "models": [{"name": spec.name, "levels": list(spec.levels)} for spec in engine.specs.values()],
            "panes": [self._row(k, p) for k, p in self._panes.items()],
        }

    async def _catalog(self, action):
        engine = self.engine
        entries = {}
        if action == "projects":
            for row in await engine.server.projects() if engine.online else []:
                for root in row.get("roots") or []:
                    path = root.get("path") if isinstance(root, dict) else None
                    if isinstance(path, str) and Path(path).is_absolute():
                        entries[_token()] = (safe(row.get("name") or Path(path).name), path, row["id"])
        else:
            rows = (await engine.server.recent(limit=100))["data"] if engine.online else []
            rows = [r for r in rows if not r.get("parentThreadId")]
            rows.extend((await asyncio.to_thread(chat_rows))[:50])
            for row in rows:
                entries[_token()] = (safe(title_of(row)), row.get("cwd") or "ChatGPT copy", row)
        self._catalogs[action].appendleft(entries)
        return [{"key": key, "title": title, "folder": folder}
                for key, (title, folder, _) in entries.items()]

    def _replaceable(self, pane):
        if (pane.busy or pane.external_busy or pane.draft or pane.attachments or self.inbox.rows(pane)
                or (pane.child and pane.active) or pane.slot in self.sending):
            raise ValueError("Finish active work and clear the draft, attachments and requests first.")

    async def _replace(self, pane, action, body):
        engine = self.engine
        if action == "project":
            if pane.thread or pane.reference or pane.busy or pane.attachments:
                raise ValueError("Choose a fresh pane without attachments to change projects.")
            entry = self._lookup("projects", body.get("key"))
            if not entry or not Path(entry[1]).is_dir():
                raise ValueError("Project unavailable. Reopen the project picker.")
            pane.project_name, pane.cwd, pane.project_id = entry
            pane.project_chosen = True
            pane.change()
            engine.preview_access(pane)
            return
        self._replaceable(pane)
        if pane.slot == 0 and pane.thread:
            for helper in engine.board.panes[1:]:
                if helper.child and helper.parent == pane.thread:
                    self._replaceable(helper)
                    if helper.pinned:
                        raise ValueError("Unpin this lead's helpers before changing the lead.")
        if action == "new":
            if pane.reference:
                engine.dismissed.add(pane.reference)
            engine.board.empty(pane.slot, trim=False)
        else:
            entry = self._lookup("sessions", body.get("key"))
            if not entry:
                raise ValueError("Reopen the session picker to refresh this selection.")
            if not await engine.pick(pane.slot, entry[2]):
                raise ValueError("The pane changed during loading. Review your draft.")
        engine.preview_access(engine.board.panes[pane.slot])

    def _lookup(self, kind, key):
        return next((rows[key] for rows in self._catalogs[kind] if key in rows), None)

    async def _workspace(self, action, body):
        records = _records()
        if action == "workspaces":
            return sorted(records, key=str.casefold)
        name = _text(body.get("name"))
        if not name or name != compact(safe(name), 80):
            raise ValueError("Use a workspace name up to 80 characters with single spaces.")
        board = self.engine.board
        if action == "save":
            layout, slot = body.get("layout"), body.get("slot")
            sizes, drafts = body.get("sizes") or {}, body.get("drafts") or {}
            if (layout not in LAYOUTS or type(slot) is not int or not 0 <= slot < len(board.panes)
                    or not isinstance(sizes, dict) or len(json.dumps(sizes, allow_nan=False)) > 2048
                    or not isinstance(drafts, dict) or not drafts.keys() <= self._panes.keys()):
                raise ValueError("Grid changed. Check the layout and try saving again.")
            view = SimpleNamespace(engine=self.engine, arrangement=layout, selected=slot,
                                   output_mode="compact", split=66, show_details=False,
                                   zoomed=False, expanded=None)
            record = snapshot(view)
            record["sizes"] = sizes
            for key, draft in drafts.items():
                if draft:
                    record["panes"][self._panes[key].slot]["draft"] = _text(draft)
            records[name] = record
        elif name not in records:
            raise ValueError("That workspace is no longer available.")
        elif action == "forget":
            del records[name]
        else:
            if self._locked or self._loading:
                raise ValueError("Wait for the previous action to finish.")
            self._loading = True
            try:
                with self.engine.loading_empty("Loading workspace…"):
                    return await self._restore(name, records[name])
            finally:
                self._loading = False
        write_file(WORKSPACES, records)
        if action == "save":
            self.workspace = name
        elif self.workspace == name:
            self.workspace = ""
        return {}

    async def _restore(self, name, record):
        def check():
            for p in self.engine.board.panes:
                self._replaceable(p)
            return [(id(p), p.revision) for p in self.engine.board.panes]

        if (not isinstance(record, dict) or record.get("layout") not in LAYOUTS
                or not isinstance(record.get("panes"), list)
                or type(record.get("selected")) is not int
                or not 0 <= record["selected"] < len(record["panes"])
                or not isinstance(record.get("sizes"), dict)):
            raise ValueError("Invalid workspace settings. The current grid is unchanged.")
        previous = check()
        rows = record["panes"]
        staged = await stage_workspace(self.engine, rows)
        for i, row in enumerate(rows):
            staged.panes[i].draft = _text(row.get("draft", ""))
        if previous != check():
            raise ValueError("The grid changed. Restore again when idle.")
        staged.mode = self.engine.board.mode
        self.engine.dismissed.update(p.reference for p in self.engine.board.panes if p.reference)
        self.engine.board = staged
        for pane in staged.panes:
            if pane.reference:
                self.engine.dismissed.discard(pane.reference)
            if pane.thread:
                self.engine.seen_live.add(pane.thread)
                self.engine.schedule(self.engine.read_usage(pane))
        self.workspace = name
        self.layout = record["layout"]
        return {"layout": self.layout, "slot": record["selected"], "sizes": record["sizes"]}

    async def _send(self, pane, body):
        text = _text(body.get("text"))
        if not text.strip() and not pane.attachments:
            raise ValueError("Enter a message or attach a file.")
        if pane.reference or pane.external_busy:
            raise ValueError("This pane is following another client. Reply in the original session.")
        command, _, task = text.strip().partition(" ")
        kwargs = {}
        if body.get("team") is True and command != "/team":
            if pane.slot or not text.strip():
                raise ValueError("Request a team in the lead pane.")
            task, kwargs = text, {"force": True}
        elif command == "/team":
            if pane.slot or not task.strip():
                raise ValueError("Use /team followed by your task in the lead pane.")
            words = task.split(maxsplit=1)
            if words[0].isdecimal():
                if len(words) < 2:
                    raise ValueError("Add a task after the number of helpers.")
                kwargs["helpers"] = int(words[0])
                task = words[1]
            kwargs["force"] = True
        elif command.startswith("/"):
            raise ValueError("Use Ctrl+K for graphical commands or /team in the lead pane.")
        self.sending.add(pane.slot)
        try:
            verify_attachments(pane)
            await self.engine.submit(pane, task if kwargs else text, inputs=list(pane.attachments), **kwargs)
            pane.attachments.clear()
            pane.attachment_versions.clear()
            if pane.draft == text:
                pane.draft = ""
            pane.change()
        finally:
            self.sending.discard(pane.slot)

    async def _media(self, pane, action, body):
        if action == "remove":
            index = body.get("index")
            if type(index) is not int or not 0 <= index < len(pane.attachments):
                raise ValueError("This attachment is no longer available.")
            part = pane.attachments.pop(index)
            pane.attachment_versions.pop(part.get("path"), None)
            pictures = self._images.get(body["id"], {})
            for token, picture in list(pictures.items()):
                if picture.source == "Draft" and picture.path == part.get("path"):
                    del pictures[token]
            pane.change()
            return {}
        if action == "document":
            index = body.get("index")
            if type(index) is not int or not 0 <= index < len(pane.attachments):
                raise ValueError("Choose a current attachment.")
            part = pane.attachments[index]
            folder = home_dir() / "uploads"
            file = Path(part.get("text", "").removeprefix("Local reference: "))
            if (file.parent != folder or file.suffix not in {".txt", ".csv", ".md", ".log", ".json"}
                    or media._link(folder.lstat()) or media._link(file.lstat()) or not file.is_file()):
                raise ValueError("Preview is available for uploaded text documents only.")
            with file.open("rb") as source:
                raw = source.read(65537)
            return {"text": raw[:65536].decode("utf-8-sig", "replace"), "more": len(raw) > 65536}
        if action == "upload":
            part = await asyncio.to_thread(_upload, _text(body.get("name")), body.get("data"))
        else:
            pic = self._images.get(body["id"], {}).get(body.get("key"))
            if not pic:
                raise ValueError("This image is no longer available.")
            raw = await asyncio.to_thread(media.read_image, pic.path)
            kind = media.image_type(raw).replace("jpg", "jpeg")
            return {"url": f"data:image/{kind};base64," + base64.b64encode(raw).decode()}
        self.add_parts(pane, [part])
        return {}

    async def handle(self, body):
        action = body.get("action")
        if action == "state":
            state = self.state()
            if self._last_state != state:
                self._version, self._last_state = _token(), state
            if body.get("version") == self._version:
                return None
            return {**state, "version": self._version}
        if action in ("projects", "sessions"):
            return await self._catalog(action)
        if action == "reconnect":
            if self._locked or self._loading:
                raise ValueError("Wait for the previous action to finish.")
            await self.engine.reconnect()
            return {}
        self._sync()
        if action in ("workspaces", "save", "forget", "load"):
            return await self._workspace(action, body)
        key = body.get("id")
        pane = self._panes.get(key)
        if not pane:
            raise ValueError("The destination changed. Check the pane before trying again.")
        if action == "draft":
            pane.draft = _text(body.get("text"))
            return {}
        if action == "picture":
            return await self._media(pane, action, body)
        if action == "more":
            before = body.get("before")
            page = page_for(pane, before)
            if not page["items"] and pane.cursor:
                await self.engine.more(pane)
                page = page_for(pane, before)
            return page
        if self._loading or key in self._locked:
            raise ValueError("Wait for the previous action to finish.")
        if action in ("send", "stop") and body.get("route") != self._ticket(key, pane, "route"):
            raise ValueError("The conversation or active turn changed. Review it before retrying.")
        if action in ("send", "remove", "document") and body.get("attachmentKey") != self._ticket(key, pane, "attachmentKey"):
            raise ValueError("The attachments changed. Review them before trying again.")
        self._locked.add(key)
        try:
            if action in ("project", "session", "new"):
                await self._replace(pane, action, body)
            elif action == "model":
                spec = self.engine.specs.get(body.get("model"))
                if not spec or pane.reference or pane.child or body.get("effort") not in spec.levels:
                    raise ValueError("Choose an available model and reasoning level on a local pane.")
                pane.model, pane.effort = spec.name, body["effort"]
                pane.change()
            elif action == "pin":
                pane.pinned = body.get("pinned") is True
                pane.change()
            elif action == "send":
                await self._send(pane, body)
            elif action == "respond":
                return await self.inbox.respond(pane, body)
            elif action == "stop":
                if not pane.owned or not pane.turn:
                    raise ValueError("Only an active turn in this Deck can be interrupted.")
                await self.engine.stop(pane)
            elif action in ("upload", "remove", "document"):
                return await self._media(pane, action, body)
            else:
                raise ValueError("Unknown grid action.")
            return {}
        finally:
            self._locked.discard(key)


async def run(cwd, args):
    grid = Grid(cwd, model=args.model, effort=args.effort, mode=args.mode, layout=args.layout,
                read_only=args.read_only)
    engine = grid.engine
    engine.starting = True

    async def startup():
        await engine.connect()
        if engine.online:
            engine.board.ensure_capacity(len(args.session))
            for slot, session in enumerate(args.session):
                try:
                    result = await engine.server.call("thread/read", {"threadId": session, "includeTurns": False})
                    await engine.pick(slot, result["thread"], children=len(args.session) == 1)
                except (RuntimeError, OSError, ValueError) as error:
                    grid.notice(error)
            if args.latest or args.mode == "live":
                await engine.load_live(manual=args.latest)
        if args.chats:
            for row in await asyncio.to_thread(chat_rows):
                free = next((p for p in engine.board.panes if p.available), None)
                if not free:
                    break
                await engine.pick(free.slot, row)

    async def follow():
        try:
            await startup()
        finally:
            engine.starting = False
        while True:
            engine.schedule(engine.poll())
            engine.schedule(engine.poll_browser())
            await asyncio.sleep(3)

    try:
        engine.schedule(follow())
        await serve(grid)
    finally:
        await engine.close()
