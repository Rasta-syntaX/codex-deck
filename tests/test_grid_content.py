import json
import unittest

from deck.grid_content import items_for, page_for
from deck.model import PaneState, Question


class GridContentTests(unittest.TestCase):
    def setUp(self):
        self.pane = PaneState(0, ".")

    def add(self, kind, **fields):
        key = f"source-secret-{len(self.pane.items)}"
        self.pane.add({"type": kind, "id": key, **fields})

    def test_public_only_projection(self):
        self.add("reasoning", summary=["Public status."], text="private", content=["private"])
        self.add("reasoning", summary=[], rawContent="private")
        self.add("rawReasoning", text="private")
        self.add("userMessage", content=[
            {"type": "text", "text": "Look at this screenshot."},
            {"type": "image", "url": "private"},
        ])
        self.add("mcpToolCall", server="example", tool="lookup", arguments={"query": "private"},
                 result={"content": [{"type": "image", "data": "private"},
                                     {"type": "text", "text": "Found two results."}]})
        self.add("imageGeneration", result="private")
        self.add("agentMessage", text="An image. data:image/png;base64,AAAA")
        rows = items_for(self.pane)
        self.assertEqual([r["kind"] for r in rows], ["summary", "user", "tool", "media", "agent"])
        self.assertEqual(rows[0]["text"], "Public status.")
        self.assertIn("Found two results.", rows[2]["text"])
        for hidden in ("private", "base64", "AAAA", "source-secret"):
            self.assertNotIn(hidden, json.dumps(rows))

    def test_display_sanitization(self):
        self.add("commandExecution", command="$env:EXAMPLE_API_KEY='private string'",
                 aggregatedOutput="\x1b[31m\u202eAuthorization: Bearer private\npassword=private\n"
                                  "https://user:private@example.com\nTest passed.\x1b[0m")
        text = items_for(self.pane)[0]["text"]
        self.assertIn("Test passed.", text)
        for hidden in ("\x1b", "\u202e", "private"):
            self.assertNotIn(hidden, text)

    def test_explicit_status_file_paths_and_diff(self):
        self.add("commandExecution", command="npm test", exitCode=1, status="completed",
                 aggregatedOutput="X\n" * 9000 + "3 failed")
        self.add("commandExecution", command="npm run build", status="inProgress")
        self.add("fileChange", changes=[{"path": "src/a.js", "diff": "- old\n+ new"}])
        self.add("turnDiff", diff="+ new")
        self.add("plan", text="- [x] Build")
        test, build, file, diff, plan = items_for(self.pane)
        self.assertEqual((test["status"], test["label"], test["exit"]), ("Failed", "Tests", 1))
        self.assertTrue(test["text"].endswith("3 failed"))
        self.assertEqual((build["label"], build["status"]), ("Build", "Running"))
        self.assertEqual(file["files"], ["src/a.js"])
        self.assertIn("+ new", file["text"])
        self.assertEqual((diff["kind"], diff["text"]), ("diff", "+ new"))
        self.assertEqual(plan["kind"], "plan")

    def test_streaming_updates_keep_display_cursor(self):
        self.pane.delta({"itemId": "x", "delta": "One "})
        first = items_for(self.pane)[0]
        self.pane.delta({"itemId": "x", "delta": "two"})
        updated = items_for(self.pane)[0]
        self.assertEqual(first["key"], updated["key"])
        self.assertEqual(updated["text"], "One two")

    def test_structured_reply_is_readable(self):
        q = Question('["request_user_input_async","t",0]', "Which?", ("Bars",))
        self.add("userMessage", content=[{"type": "text", "text": q.reply("Bars")}])
        self.assertEqual(items_for(self.pane)[0]["text"], "Bars")

    def test_page_boundary_and_stale_key(self):
        for i in range(101):
            self.add("agentMessage", text=f"Line {i}")
        current = page_for(self.pane)
        self.assertEqual(len(current["items"]), 80)
        self.assertTrue(current["more"])
        before = current["items"][0]["key"]
        older = page_for(self.pane, before)
        self.assertFalse(older["more"])
        self.assertEqual([row["text"] for row in older["items"] + current["items"]],
                         [f"Line {i}" for i in range(101)])
        self.pane.cursor = "another page"
        self.assertTrue(page_for(self.pane, before)["more"])
        with self.assertRaises(ValueError):
            page_for(self.pane, "no longer loaded")

    def test_oversized_and_malformed_items(self):
        self.add("agentMessage", text="Hello")
        self.add("agentMessage", text={})
        self.pane.items["unsupported"] = {"type": "userMessage", "content": [None]}
        self.assertEqual(len(items_for(self.pane)), 1)
        self.add("agentMessage", text="Earlier entry " * 1100)
        self.add("agentMessage", text="\U0001f4bb" * 40000)
        current = page_for(self.pane)
        self.assertTrue(current["more"])
        self.assertIn("[excerpt]", current["items"][0]["text"])
        self.assertLessEqual(len(json.dumps(current)), 96 * 1024)
