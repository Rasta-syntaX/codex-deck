"""Scoped browser reviews. Only the server retains native request identifiers."""

import asyncio
import json
import secrets
import webbrowser
from collections import deque

from .inbox import (
    ACCESS, COMMAND, FILES, LABELS, MCP, QUESTIONS, Request,
    action_details, browser_origin, checked, fields,
)
from .model import Question, safe


_APPROVALS = (ACCESS, COMMAND, FILES)
_INVALID = (AttributeError, KeyError, TypeError, ValueError, OverflowError)
_EXPIRED = "This request changed or expired. Review the latest request."


def _question(title, choices, custom, secret=False):
    return {
        "title": safe(title), "options": choices if not secret else [],
        "custom": custom or not choices or secret, "secret": secret,
        "type": "question", "required": True,
    }


def _review(req):
    """Build the precise review shown to the user, without any sign-in URL."""
    data = req.data
    row = {"title": LABELS[req.method], "fields": [], "details": "", "decline": True}
    if req.method in _APPROVALS:
        row["details"] = action_details(req)
        row["accept"] = "Allow for this turn" if req.method == ACCESS else "Allow once"
        if req.method == FILES and data.get("grantRoot"):
            row["accept"] = "Allow write for this session"
        if (req.method == COMMAND and not data.get("command")) or (
            req.method == ACCESS and not isinstance(data.get("permissions"), dict)
        ):
            raise ValueError
    elif req.method == QUESTIONS:
        if not 1 <= len(data["questions"]) <= 64:
            raise ValueError
        ids = set()
        for q in data["questions"]:
            if not isinstance(q["id"], str) or q["id"] in ids:
                raise ValueError
            ids.add(q["id"])
            choices = []
            for option in q.get("options") or []:
                value = option["label"]
                if not isinstance(value, str) or not value.strip() or value != safe(value):
                    raise ValueError
                choices.append([value, value, safe(option.get("description"))])
            row["fields"].append(_question(
                q["question"], choices, bool(q.get("isOther")), bool(q.get("isSecret"))
            ))
        row["accept"] = "Send answers" if len(ids) > 1 else "Send answer"
    elif req.method == MCP:
        row["title"] = "Tool request · " + safe(data["serverName"])
        row["details"] = safe(data["message"])
        if data["mode"] == "url":
            row["accept"] = "Open " + browser_origin(data["url"])
        elif data["mode"] in ("form", "openai/form", "openaiForm"):
            row["accept"] = "Submit"
            row["details"] += "\nDo not enter passwords or API keys."
            for name, spec, required, choices in fields(data["requestedSchema"]):
                title = spec.get("title") or name
                row["fields"].append({
                    "title": safe(title if name == title else f"{title} ({name})"),
                    "description": safe(spec.get("description")), "required": required,
                    "type": spec["type"], "hint": spec.get("format") or spec["type"],
                    "options": [[text.plain, value] for text, value in choices],
                })
        else:
            raise ValueError
    # Never silently truncate something a user is authorizing.
    if len(json.dumps(row, ensure_ascii=False)) > 256_000:
        raise ValueError
    return row


def _answer(field, value):
    if not isinstance(value, str) or not value.strip() or len(value) > 16384:
        raise ValueError("Enter an answer first.")
    if not field["custom"] and value not in [opt[1] for opt in field["options"]]:
        raise ValueError("Select an available answer.")
    return value


def _form(data, values):
    """The browser sends positional values, never a schema, field names or grants."""
    content = {}
    for (name, spec, required, choices), value in zip(
        fields(data["requestedSchema"]), values, strict=True
    ):
        allowed = [v for _, v in choices]
        kind = spec["type"]
        if value is None or value == "" or value == []:
            if required:
                raise ValueError("Complete all required fields.")
            continue
        if kind == "array":
            if not isinstance(value, list) or any(v not in allowed for v in value):
                raise ValueError
        elif kind == "boolean":
            if type(value) is not bool:
                raise ValueError
        elif not isinstance(value, str) or len(value) > 16384 or (allowed and value not in allowed):
            raise ValueError
        content[name] = checked(value, spec, required)
    return content


class GridInbox:
    def __init__(self, engine):
        self.engine = engine
        self._process = engine.server.process
        self._requests = {}
        self._resolved = deque(maxlen=512)
        self._shown = {}
        self._sending = set()

    def _connection(self):
        process = self.engine.server.process
        if process is not self._process:
            self.event("deck/disconnected", {})
            self._process = process

    def event(self, method, data):
        if method == "deck/disconnected":
            self._requests.clear()
            self._resolved.clear()
            self._shown.clear()
        elif method == "serverRequest/resolved":
            self._connection()
            key = (data.get("threadId"), data.get("requestId"))
            if isinstance(key[0], str) and type(key[1]) in (str, int):
                self._resolved.append(key)
                self._requests.pop(key, None)

    def _allowed(self, req):
        if not req.pane or req.pane.reference:
            return False
        if req.method not in _APPROVALS:
            return True
        choices = req.data.get("availableDecisions")
        return self.engine.access_mode(req.pane) != "read-only" and (
            choices is None or isinstance(choices, list) and "accept" in choices
        )

    def receive(self, msg):
        """Called directly from Engine.receive before the next event is read."""
        self._connection()
        ident, method = msg["id"], msg["method"]
        data = msg.get("params") or {}
        key = (data.get("threadId"), ident)
        if key in self._resolved or key in self._requests:
            return
        pane = self.engine.board.find(key[0])
        # Older servers omit turnId on immediate approvals. An approval
        # received during an active turn still expires with that turn.
        if pane and pane.turn and not data.get("turnId"):
            data = {**data, "turnId": pane.turn}
        req = Request(key, method, data, pane, self._process)
        if method == "item/tool/call":
            payload = {"result": {"success": False, "contentItems": [
                {"type": "inputText", "text": "Client tool unavailable in Codex Deck."}
            ]}}
        elif method not in LABELS:
            payload = {"error": {"code": -32601, "message": "Unsupported client request"}}
        elif not self._allowed(req):
            payload = {"result": req.decline()}
        else:
            self._requests[key] = req
            pane.change()
            return
        self._resolved.append(key)
        self.engine.schedule(self._send(req, payload))

    async def _send(self, req, payload):
        if req.process is not self.engine.server.process:
            raise ValueError(_EXPIRED)
        try:
            await self.engine.server.send({"id": req.key[1], **payload})
        except (OSError, RuntimeError):
            raise ValueError("Reply unconfirmed. Check the original chat before retrying.") from None

    def _active(self, pane):
        for key, req in tuple(self._requests.items()):
            target = req.pane
            turn = req.data.get("turnId")
            if (not self.engine.alive(target) or target.thread != key[0]
                    or turn and (turn in target.finished or target.turn and target.turn != turn)):
                self._requests.pop(key)
                self._resolved.append(key)
                continue
            if target is not pane:
                continue
            try:
                if not self._allowed(req):
                    raise ValueError
                row = _review(req)
            except _INVALID:
                row = {"title": LABELS[req.method], "decline": True, "fields": [],
                       "details": "This request cannot be approved here. Review in the original app."}
            yield req, row
        for q in pane.questions.values():
            row = {"title": "Question", "decline": False, "dismiss": True, "details": "", "fields": []}
            if pane.child or pane.reference:
                row["details"] = q.render() + "\nAnswer in the original chat."
            else:
                row["accept"] = "Send answer"
                row["fields"] = [_question(q.title, [[v, v] for v in q.options], True)]
            yield q, row

    def rows(self, pane):
        """Retain a ticket only while the exact pane, route and review still match."""
        self._connection()
        if not self.engine.alive(pane):
            return []
        old = self._shown.get(pane.slot, {})
        current = {}
        route = (id(pane), pane.thread, pane.history_turn, pane.owned)
        for request, row in self._active(pane):
            key = (route, request)
            previous = old.get(key)
            ticket = previous["id"] if previous else secrets.token_urlsafe(18)
            row["id"] = ticket
            if previous and row != previous:
                row["id"] = secrets.token_urlsafe(18)
            current[key] = row
        self._shown[pane.slot] = current
        return list(current.values())

    async def respond(self, pane, body):
        ticket, decision = body.get("request"), body.get("decision")
        values = body.get("values", [])
        if not isinstance(ticket, str) or ticket in self._sending or not self.engine.alive(pane):
            raise ValueError(_EXPIRED)
        self.rows(pane)
        for (_, req), row in self._shown[pane.slot].items():
            if row["id"] == ticket:
                break
        else:
            raise ValueError(_EXPIRED)
        if decision not in ("accept", "decline", "dismiss") or not row.get(decision):
            raise ValueError("That decision is unavailable.")
        if decision == "accept" and (
            not isinstance(values, list) or len(values) != len(row["fields"])
        ):
            raise ValueError("Complete all required fields.")
        self._sending.add(ticket)
        try:
            if isinstance(req, Question):
                if decision == "dismiss":
                    # A saved card can belong to another app. Hide only this
                    # turn's local reminder, never send a refusal to Codex.
                    pane.answered.add(req.key)
                    pane.questions.pop(req.key, None)
                    pane.change()
                    return {}
                await self.engine.answer(pane, req, _answer(row["fields"][0], values[0]))
                return {}
            if decision == "decline":
                result = req.decline()
            elif req.method == ACCESS:
                result = {"permissions": req.data["permissions"], "scope": "turn"}
            elif req.method == QUESTIONS:
                result = {"answers": {
                    q["id"]: {"answers": [_answer(field, value)]}
                    for q, field, value in zip(req.data["questions"], row["fields"], values, strict=True)
                }}
            elif req.method == MCP:
                if req.data["mode"] == "url":
                    try:
                        opened = await asyncio.to_thread(webbrowser.open, req.data["url"])
                    except (webbrowser.Error, OSError):
                        opened = False
                    if not opened:
                        raise ValueError("Could not open your browser. The request is still pending.")
                    if not any(r["id"] == ticket for r in self.rows(pane)):
                        raise ValueError(_EXPIRED)
                    content = None
                else:
                    try:
                        content = _form(req.data, values)
                    except _INVALID:
                        raise ValueError("Check the required fields and their formats.") from None
                result = {"action": "accept", "content": content, "_meta": None}
            else:
                result = {"decision": "accept"}
            self.event("serverRequest/resolved", {"threadId": req.key[0], "requestId": req.key[1]})
            pane.change()
            await self._send(req, {"result": result})
            return {}
        finally:
            self._sending.discard(ticket)
