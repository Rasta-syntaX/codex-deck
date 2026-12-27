import AppKit
import SwiftUI

@MainActor
struct DeckDialog: View {
    @ObservedObject var model: DeckModel
    let sheet: DeckSheet
    private var pane: Agent { sheet.pane }

    private var title: String {
        switch sheet.kind {
        case .projects: return "Choose a project"
        case .sessions: return "Resume a conversation"
        case .workspaces: return "Workspaces"
        case .mentions: return "Add context to \(pane.title)"
        case .search: return "Search and commands"
        case .timeline: return "Activity timeline"
        case .usage: return "Reported usage"
        case .transfer: return "Attach this picture?"
        case .excerpt: return "Add to draft?"
        case .request(let request): return request.title
        case .images(let images): return images.count == 1 ? images[0].title : "Compare pictures"
        case .document(let name, _): return name
        case .clear: return "Clear this pane?"
        case .history: return "\(pane.title) · History"
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack {
                Text(title).font(.title2.bold()).lineLimit(1)
                Spacer()
                Button("Close") { model.sheet = nil }.keyboardShortcut(.cancelAction)
            }
            Text("\(pane.title)   /   \(pane.cwd)").font(.caption).foregroundStyle(.secondary)
            Divider()
            if let progress = model.opening[pane.id] {
                ProgressView(progress).frame(maxWidth: .infinity, minHeight: 120)
            } else if model.panes.contains(where: { $0.id == pane.id }) {
                contents
            } else {
                Text("The conversation changed. Close this view and choose a pane.")
            }
            if !model.problem.isEmpty {
                Text(model.problem).foregroundStyle(Color.deckRose).textSelection(.enabled)
            }
        }
        .padding(22).frame(width: 720).frame(maxHeight: 530)
        .background(Color.deckPanel).tint(Color.deckMint)
    }

    @ViewBuilder private var contents: some View {
        switch sheet.kind {
        case .projects:
            Catalog(model: model, pane: pane, projects: true)
        case .sessions:
            Catalog(model: model, pane: pane, projects: false)
        case .workspaces:
            Workspaces(model: model, pane: pane)
        case .mentions:
            DeckSearch(model: model, pane: pane, mention: true)
        case .search:
            DeckSearch(model: model, pane: pane, mention: false)
        case .excerpt(let text):
            DeckSearch(model: model, pane: pane, mention: true, initial: text)
        case .transfer(let source, let picture):
            TransferReview(model: model, pane: pane, source: source, picture: picture)
        case .timeline:
            List(model.timeline.indices, id: \.self) { i in
                Text(model.timeline[i]).monospacedDigit()
            }.frame(height: 320)
        case .usage:
            Text("Totals include earlier turns in reopened conversations.")
            List(model.panes) { agent in
                HStack {
                    Text(agent.title)
                    Spacer()
                    Text(agent.usage?.total.formatted() ?? "—").monospacedDigit()
                }
            }.frame(height: 275)
        case .clear:
            Text("Your conversation will stay in local history. Any linked helper panes will also be released.")
            Button("Clear pane", role: .destructive) { model.perform(pane, action: "new", dismiss: true) }
                .disabled(model.busy.contains(pane.id))
        case .request(let request):
            if model.panes.first(where: { $0.id == pane.id })?.requests.contains(where: { $0.id == request.id }) == true {
                Review(model: model, pane: pane, request: request)
            } else {
                Text("This request has been resolved or withdrawn.")
            }
        case .images(let images):
            HStack {
                ForEach(images) { picture in
                    VStack {
                        DeckImage(model: model, pane: pane, picture: picture).frame(maxWidth: .infinity)
                        Text(picture.title).font(.caption).lineLimit(1)
                    }
                }
            }.frame(height: 340)
        case .document(_, let index):
            DocumentText(model: model, pane: pane, index: index)
        case .history:
            History(model: model, pane: pane)
        }
    }
}

@MainActor
private struct Catalog: View {
    struct Item: Decodable, Identifiable {
        let key, folder, title: String
        var id: String { key }
    }
    @ObservedObject var model: DeckModel
    let pane: Agent
    let projects: Bool
    @State private var query = ""
    @State private var items: [Item]?
    @State private var selection: Item?

    var body: some View {
        Group {
            if let selection {
                Text(selection.title).font(.headline)
                Text(selection.folder).textSelection(.enabled)
                Text(projects ? "Use this project for the next message?" :
                    "Replace this pane with the selected session? Existing conversations stay in history.")
                HStack {
                    Button("Back") { self.selection = nil }
                    Button(projects ? "Use project" : "Open session") {
                        model.perform(pane, action: projects ? "project" : "session",
                                      args: ["key": selection.key], dismiss: true)
                    }.buttonStyle(.borderedProminent).disabled(model.busy.contains(pane.id))
                }
            } else {
                TextField("Search by title or folder", text: $query).textFieldStyle(.roundedBorder)
                if let items {
                    let matches = items.filter { query.isEmpty || ($0.title + " " + $0.folder).localizedCaseInsensitiveContains(query) }
                    if matches.isEmpty && model.problem.isEmpty {
                        Text(items.isEmpty ? "No entries available." : "No matches.")
                    }
                    List(matches) { item in
                        Button {
                            selection = item
                        } label: {
                            VStack(alignment: .leading, spacing: 3) {
                                Text(item.title).fontWeight(.medium)
                                Text(item.folder).font(.caption).foregroundStyle(.secondary)
                            }.frame(maxWidth: .infinity, alignment: .leading).contentShape(.rect)
                        }.buttonStyle(.plain)
                    }.frame(height: 300)
                } else {
                    ProgressView(projects ? "Loading projects…" : "Loading sessions…")
                        .frame(maxWidth: .infinity, minHeight: 300)
                }
            }
        }.task {
            guard items == nil else { return }
            do { items = try await model.engine.call(projects ? "projects" : "sessions", as: [Item].self) ?? [] }
            catch { model.problem = error.localizedDescription; items = [] }
        }
    }
}

@MainActor
private struct DeckSearch: View {
    @ObservedObject var model: DeckModel
    let pane: Agent
    let mention: Bool
    @State private var query = ""
    @State private var excerpt = ""

    init(model: DeckModel, pane: Agent, mention: Bool, initial: String = "") {
        self.model = model
        self.pane = pane
        self.mention = mention
        self._excerpt = State(initialValue: initial)
    }

    private func matches(_ text: String) -> Bool {
        query.isEmpty || text.localizedCaseInsensitiveContains(query)
    }

    var body: some View {
        if excerpt.isEmpty {
            TextField("Find agents, messages, files or results", text: $query).textFieldStyle(.roundedBorder)
            if !mention {
                HStack {
                    Button("Sessions") { switchTo(.sessions) }
                    Button("Projects") { switchTo(.projects) }.disabled(!pane.fresh)
                    Button("Workspaces") { switchTo(.workspaces) }
                    Button("History") { switchTo(.history) }
                    Button("Add context") { switchTo(.mentions) }
                }
            }
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 10) {
                    ForEach(model.panes) { source in
                        let header = "@\(source.title) · \(source.place)"
                        if matches(header) {
                            Button {
                                if mention {
                                    let last = source.items.last(where: { $0.kind == "agent" })?.text ?? ""
                                    excerpt = String((header + "\n" + last).prefix(12000))
                                } else {
                                    model.select(source)
                                    model.sheet = nil
                                }
                            } label: {
                                Label(header, systemImage: "person.crop.square").font(.headline)
                            }
                        }
                        ForEach(source.items.reversed().filter { matches($0.text) }) { entry in
                            Button {
                                excerpt = String((header + " · " + entry.label + "\n" + entry.text).prefix(12000))
                            } label: {
                                VStack(alignment: .leading) {
                                    Text("\(source.title) · \(entry.label)").font(.caption).foregroundStyle(Color.deckMint)
                                    Text(entry.text).lineLimit(2)
                                }
                                .frame(maxWidth: .infinity, alignment: .leading).contentShape(.rect)
                            }.buttonStyle(.plain)
                        }
                    }
                }
            }.frame(height: 300)
        } else {
            Text("Check this excerpt before adding it to \(pane.title)’s draft. Up to 12,000 characters are shown.")
            ScrollView { Text(verbatim: excerpt).textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading) }
                .frame(maxHeight: 285)
            HStack {
                Button("Back") { excerpt = "" }
                Button("Add to draft") {
                    guard let current = model.panes.first(where: { $0.id == pane.id }),
                          current.route == pane.route else {
                        model.problem = "The destination changed. Review the conversation first."
                        return
                    }
                    var draft = model.drafts[pane.id] ?? ""
                    if draft.hasSuffix("@") { draft.removeLast() }
                    model.update(pane, text: draft + (draft.isEmpty ? "" : "\n") + excerpt + "\n")
                    model.sheet = nil
                }.buttonStyle(.borderedProminent).disabled(pane.follows || model.busy.contains(pane.id))
            }
        }
    }

    private func switchTo(_ kind: DeckSheet.Kind) {
        model.sheet = DeckSheet(kind: kind, pane: pane)
    }
}

@MainActor
private struct Workspaces: View {
    @ObservedObject var model: DeckModel
    let pane: Agent
    @State private var names: [String]?
    @State private var name = ""
    @State private var includeDrafts = false
    @State private var confirmation: String?
    @State private var target = ""

    var body: some View {
        if let confirmation {
            Text(target).font(.headline)
            Text(warning(confirmation))
            HStack {
                Button("Back") { self.confirmation = nil }
                Button(confirmation == "load" ? "Open workspace" : confirmation == "forget" ? "Forget" : "Replace") {
                    run(confirmation, target)
                }.disabled(!model.busy.isEmpty || (confirmation == "load" && !model.canReplace))
            }
        } else {
            HStack {
                TextField("Workspace name", text: $name).textFieldStyle(.roundedBorder)
                Button("Save grid") {
                    if names?.contains(name) == true { confirm("save", name) }
                    else { run("save", name) }
                }.disabled(names == nil || name.isEmpty || !model.busy.isEmpty)
            }
            Toggle("Include all text drafts", isOn: $includeDrafts)
            Text("Drafts are saved as plain text on this Mac. Attachments are excluded.")
                .font(.caption).foregroundStyle(.secondary)
            if !model.canReplace {
                Text("To open a workspace, finish active work and clear all pending requests, drafts and attachments.")
                    .foregroundStyle(Color.deckAmber)
            }
            List(names ?? [], id: \.self) { value in
                HStack {
                    Text(value)
                    Spacer()
                    Button("Open") { confirm("load", value) }.disabled(!model.canReplace)
                    Button("Forget") { confirm("forget", value) }
                }
            }.frame(height: 185)
            .overlay {
                if names == nil && model.problem.isEmpty { ProgressView("Loading workspaces…") }
                else if names?.isEmpty == true { Text("No saved workspaces.").foregroundStyle(.secondary) }
            }
            .task {
                guard names == nil else { return }
                do { names = try await model.engine.call("workspaces", as: [String].self) ?? [] }
                catch { model.problem = error.localizedDescription }
            }
        }
    }

    private func warning(_ action: String) -> String {
        switch action {
        case "forget": return "Remove this saved workspace and its draft copies? Conversations stay in history."
        case "load": return "Replace the current grid with this saved layout, sessions and drafts?"
        default: return "Replace this saved workspace and any existing draft copies?"
        }
    }

    private func confirm(_ action: String, _ name: String) {
        target = name
        confirmation = action
    }

    private func run(_ action: String, _ name: String) {
        var args: [String: Any] = ["name": name]
        if action == "save" {
            let ids = Set(model.panes.map(\.id))
            args["layout"] = model.layout.rawValue
            args["slot"] = pane.slot
            args["sizes"] = ["macScale": model.scale]
            args["drafts"] = model.drafts.filter { includeDrafts && ids.contains($0.key) }
        }
        model.perform(pane, action: action, args: args, dismiss: true)
    }
}

@MainActor
private struct Review: View {
    @ObservedObject var model: DeckModel
    let pane: Agent
    let request: DeckRequest
    @State private var selected: [Int: Set<Int>] = [:]
    @State private var answers: [Int: String] = [:]

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                if !request.details.isEmpty {
                    Text(verbatim: request.details).font(.system(.body, design: .monospaced))
                        .textSelection(.enabled).fixedSize(horizontal: false, vertical: true)
                        .frame(maxWidth: .infinity, alignment: .leading)
                }
                ForEach(request.fields.indices, id: \.self) { i in
                    field(request.fields[i], i)
                }
            }
        }
        .frame(maxHeight: 310)
        HStack {
            if request.dismiss == true { Button("Dismiss here") { reply("dismiss") } }
            if request.decline { Button("Decline") { reply("decline") } }
            Spacer()
            if let label = request.accept {
                Button(label) { reply("accept") }
                    .buttonStyle(.borderedProminent).tint(Color.deckAmber)
            }
        }.disabled(model.busy.contains(pane.id))
    }

    @ViewBuilder private func field(_ item: DeckField, _ i: Int) -> some View {
        VStack(alignment: .leading, spacing: 7) {
            Text(item.title).font(.headline)
            if !item.required { Text("Optional").foregroundStyle(.secondary) }
            if let hint = item.hint { Text(hint).font(.caption).foregroundStyle(.secondary) }
            if let description = item.description, !description.isEmpty { Text(description) }
            ForEach(item.options.indices, id: \.self) { j in
                let option = item.options[j]
                Button {
                    answers[i] = ""
                    if item.type == "array" {
                        var set = selected[i] ?? []
                        if set.contains(j) { set.remove(j) } else { set.insert(j) }
                        selected[i] = set
                    } else {
                        selected[i] = selected[i]?.contains(j) == true ? [] : [j]
                    }
                } label: {
                    VStack(alignment: .leading) {
                        Label(option.title, systemImage: selected[i]?.contains(j) == true ? "checkmark.circle.fill" : "circle")
                        if let hint = option.hint, !hint.isEmpty { Text(hint).foregroundStyle(.secondary) }
                    }
                    .multilineTextAlignment(.leading).fixedSize(horizontal: false, vertical: true)
                }.buttonStyle(.plain)
            }
            if item.custom == true || item.options.isEmpty {
                let input = Binding<String>(get: { answers[i] ?? "" }, set: { answers[i] = $0; selected[i] = [] })
                if item.secret == true { SecureField("Private answer", text: input) }
                else { TextField("Your answer", text: input, axis: .vertical).lineLimit(1...6) }
            }
        }
    }

    private func reply(_ decision: String) {
        var values: [Any] = []
        if decision == "accept" {
            for (i, field) in request.fields.enumerated() {
                let options = (selected[i] ?? []).sorted().map { field.options[$0].value }
                if field.type == "array" { values.append(options) }
                else if let choice = options.first { values.append(choice) }
                else { values.append(answers[i] ?? "") }
            }
        }
        model.perform(pane, action: "respond",
                      args: ["request": request.id, "decision": decision, "values": values], dismiss: true)
    }
}

@MainActor
private struct TransferReview: View {
    @ObservedObject var model: DeckModel
    let pane: Agent
    let source: String
    let picture: DeckPicture
    @State private var image: NSImage?
    @State private var encoded = ""

    var body: some View {
        VStack(alignment: .leading) {
            if let image {
                Image(nsImage: image).resizable().scaledToFit().frame(height: 265)
                Text(picture.title)
                Button("Attach to \(pane.title)’s draft") {
                    model.perform(pane, action: "upload", args: ["name": "shared.png", "data": encoded], dismiss: true)
                }.disabled(model.busy.contains(pane.id))
            } else if model.problem.isEmpty { ProgressView() }
        }.task {
            do {
                let fields = ["id": source, "key": picture.key]
                let response = try await model.engine.call("picture", fields, as: DeckImage.Response.self)
                guard let raw = response?.url.split(separator: ",", maxSplits: 1).last,
                      let bytes = Data(base64Encoded: String(raw)), let preview = NSImage(data: bytes)
                else { throw DeckError("This picture is unavailable.") }
                encoded = String(raw)
                image = preview
            } catch { model.problem = error.localizedDescription }
        }
    }
}

@MainActor
private struct DocumentText: View {
    struct Preview: Decodable { let text: String; let more: Bool }
    @ObservedObject var model: DeckModel
    let pane: Agent
    let index: Int
    @State private var document: Preview?

    var body: some View {
        ScrollView {
            if let document {
                if document.more { Text("First 64 KiB").font(.caption) }
                Text(verbatim: document.text).textSelection(.enabled)
                    .font(.system(.body, design: .monospaced))
                    .frame(maxWidth: .infinity, alignment: .leading)
            }
        }
        .frame(height: 320)
        .task {
            do {
                var args = pane.fields
                args["index"] = index
                document = try await model.engine.call("document", args, as: Preview.self)
            } catch { model.problem = error.localizedDescription }
        }
    }
}

@MainActor
private struct History: View {
    struct Page: Decodable { let items: [Entry]; let more: Bool }
    @ObservedObject var model: DeckModel
    let pane: Agent
    @State private var page: Page?
    @State private var loading = false

    var body: some View {
        ScrollView {
            LazyVStack(alignment: .leading, spacing: 15) {
                if loading {
                    ProgressView("Loading earlier messages…").controlSize(.small)
                } else if page?.more ?? pane.more {
                    Button("Earlier messages") { more() }
                } else if (page?.items ?? pane.items).isEmpty {
                    Text("No earlier messages.").foregroundStyle(.secondary)
                }
                ForEach(page?.items ?? pane.items) { entry in DeckEntry(entry: entry) }
            }
        }.frame(height: 340)
    }

    private func more() {
        guard let key = (page?.items ?? pane.items).first?.key else { return }
        loading = true
        Task {
            defer { loading = false }
            do {
                page = try await model.engine.call("more", ["id": pane.id, "before": key], as: Page.self)
            } catch { model.problem = error.localizedDescription }
        }
    }
}
