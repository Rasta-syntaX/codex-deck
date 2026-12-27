"""Start the real grid presenter with synthetic local transcripts and no account connection."""
import asyncio
import os
from pathlib import Path
import sys
import tempfile
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import launch
from deck.graphic import Grid, serve


class ScrollGrid(Grid):
    """Use a synthetic draft as an external trigger for an incoming update."""
    async def handle(self, body):
        result = await super().handle(body)
        if body.get("action") == "draft" and body.get("text") == "scroll probe":
            for pane in self.engine.board.panes[:2]:
                pane.add({"type": "agentMessage", "id": "more", "text": "Another reply\n" * 5})
        return result


async def main(folder):
    os.environ["LOCALAPPDATA"] = folder
    grid = ScrollGrid(folder, layout=os.getenv("DECK_QA_MODE","focus"), read_only=True)
    grid.engine.board.ensure_capacity(int(os.getenv('DECK_QA_PANES',9)))
    grid.engine.online = True
    for index, pane in enumerate(grid.engine.board.panes):
        pane.name = "Lead" if not index else "Agent " + str(index+1)
        pane.thread = "sample-" + str(index)
        pane.set_status("Done")
        pane.add({"type":"agentMessage","id":"msg","text": "\n".join(
            f"Pane {index+1} line {n+1} of transcript" for n in range(1 if index==2 else 120))})
    try:
        await serve(grid)
    finally:
        await grid.engine.close()

with tempfile.TemporaryDirectory() as root:
    asyncio.run(main(root))
