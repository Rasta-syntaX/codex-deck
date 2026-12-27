# Codex Deck

Run several Codex conversations side by side in one terminal on **Windows or macOS**. Give each pane its own task, or let the lead coordinate a team.

The adaptive grid gives a pending decision more room while keeping other agents visible. Your editor keeps focus as work comes in. Search across panes, pass an excerpt to another draft and mark up screenshots without leaving the terminal.

![Codex Deck showing a four-pane checkout review with per-agent activity and token counts, using sample data](https://raw.githubusercontent.com/Shudufhadzo/codex-deck/main/docs/grid.svg)

## Install

With [Node.js](https://nodejs.org/en/download) 22 or newer and npm, install Deck from PowerShell or Terminal in one command.

```sh
npm i -g codex-deck-cli
```

Run `codex-deck` in your project folder. Deck includes the Codex CLI and image decoders as npm dependencies. The installer finds a compatible Python or prepares a verified private copy automatically. If you don't already use Codex, choose **Open browser** in Deck and sign in to your own account. You can also run `codex-deck login`.

For the supplied **2.2.3** archive, use `npm i -g ./codex-deck-cli-2.2.3.tgz` from its folder. The registry serves the latest **published** version. Check your installation with `codex-deck --version`.

To try the published version without a global installation, run `npx codex-deck-cli@latest`. The npm package is **codex-deck-cli** and the command is **codex-deck**. A Git repository is optional.

[Installation guide](https://github.com/Shudufhadzo/codex-deck/blob/main/QUICKSTART.md) · [Controls and sessions](https://github.com/Shudufhadzo/codex-deck/blob/main/docs/guide.md) · [Contributing](https://github.com/Shudufhadzo/codex-deck/blob/main/CONTRIBUTING.md)

## Set up the grid

Start with `codex-deck --layout adaptive` or press **F4** in Deck. New profiles start in Adaptive. Existing profiles keep their saved layout.

- Scroll inside a chat to read it independently. Scroll over a side pane's header to move the side list while the large pane stays in place.
- Drag an inner border or press **Ctrl+T** to resize. **Ctrl+L** locks or releases the proportions. Choose **Equal** for four evenly sized panes with stable positions.
- Press **Ctrl+K** to find a command, agent, file change or message. Type **@** after a space to bring a reviewed excerpt into your draft.
- Press **Ctrl+B** to review requests. Use `/activity` to catch up and `/alerts on` for a terminal bell when a new request arrives.
- See pictures directly in the agent pane in Windows Terminal. Press **Ctrl+G** to enlarge or compare images. **V** opens terminal annotation. Draw a box, press **N** for a note and **A** to add the result to your draft.

## Try a team

Type this in **Codex 1** to request three helpers.

```text
/team Review this project for correctness, accessibility and missing tests. Combine the findings into one report.
```

The lead stays in the first pane. Adaptive keeps helper positions stable. The terminal Grid layout sorts active helpers first, then completed helpers in order of most recent finish. Use `/team 5` followed by a task to request five helpers. Deck expands from 2×2 to 3×2 for six conversations, then 3×3 for nine and larger grids as needed. The number of helpers Codex starts depends on your account and runtime.

| What you want to do | How |
| --- | --- |
| Work independently in each pane | Start with `codex-deck --mode solo` |
| Attach images, audio or local references | **Ctrl+O** for a path or **Ctrl+Y** for a screenshot. Review with `/attachments`. |
| Prepare follow-up work | Use `/queue` with a message while a local turn runs. Enter alone steers the running turn. |
| Reuse a team and layout | `/workspace save work` and `/workspace load work`. Use `/workspace save-drafts work` to include plain text drafts explicitly. |
| Review results and share evidence | `/results`, `/diff`, `/search` and `/share` |
| Inspect a local file before attaching it | `/preview PATH` |
| Discover integrations | `/tools`, `/skills`, `/workflow`, `/role` |
| Start a new chat in a saved project | **Ctrl+N**, or **F3** in a fresh pane. Search by name or folder. |
| Pick up recent sessions | Start with `codex-deck --latest` or press **F2** |
| Move between panes | Click a pane or press **Tab** and **Shift+Tab** |
| Adjust the layout or command output | **F4** or **F5** |
| Change the model and reasoning level together | **F7** |
| Expand a chat beside the others | Press **Ctrl+E** and drag the right edge to resize |
| Review a pending question | Click the amber question bar or press **Ctrl+R** |
| Show just one conversation | **F10** |
| Choose access for the selected folder | **F11** or **/access** |
| Show token usage per conversation | **F12** |
| Open help or quit | **F1** or **Ctrl+Q** |

Questions reported by Codex stay above the editor as new output arrives. You can answer connected requests in Deck. For read-only ChatGPT copies, Deck shows the choices and offers to open the original chat.

Every pane follows its latest output. Deck shows activity and the summaries Codex provides. Run `codex-deck --models` to see the model and reasoning options available to your sign-in.

## Optional native app

`codex-deck --gui` opens a separate **WinUI 3** window on Windows or **SwiftUI** window on macOS. The app runs independently once launched. It uses the same local Codex connection and starts a separate grid.

If the app for this version is missing, the first launch builds it locally. Windows builds need the .NET 8 SDK and NuGet access. Mac builds need macOS 14 or later and Swift 5.9 or newer from Command Line Tools or Xcode 15+. The terminal works with the npm installation alone. [Native app setup](https://github.com/Shudufhadzo/codex-deck/blob/main/QUICKSTART.md#optional-native-app)

## Before you start

- Deck inherits the selected project's local Codex permissions, including Full Access. Check the bottom bar before sending a message. **F11** changes access for this folder until Deck closes. Full Access permits commands without routine approval and changes outside the workspace. Use `codex-deck --read-only` for a review.
- Deck keeps preferences, previews and imported chats on this computer. The optional [ChatGPT browser reader](https://github.com/Shudufhadzo/codex-deck/blob/main/docs/guide.md#follow-a-chatgpt-browser-conversation) follows a conversation only after you enable it. Prompts you send use your Codex account.
- Python interface libraries are included. If npm skips install scripts, Deck completes runtime setup on first launch. [Setup options](https://github.com/Shudufhadzo/codex-deck/blob/main/QUICKSTART.md#python-runtime) let you disable downloads.

Codex Deck is an independent project. It is distributed under the [MIT licence](https://github.com/Shudufhadzo/codex-deck/blob/main/LICENSE). Included dependencies retain their [own licences](https://github.com/Shudufhadzo/codex-deck/blob/main/THIRD-PARTY-NOTICES.md).
