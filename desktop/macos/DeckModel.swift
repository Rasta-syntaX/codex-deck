import AppKit
import SwiftUI

enum DeckLayout: String, CaseIterable, Decodable {
    case adaptive, equal, focus, overview
    var title: String { rawValue.capitalized }
}

struct DeckOption: Decodable {
    let title: String
    let value: Any
    let hint: String?

    init(from decoder: Decoder) throws {
        var fields = try decoder.unkeyedContainer()
        title = try fields.decode(String.self)
        if let flag = try? fields.decode(Bool.self) {
            value = flag
        } else {
            value = try fields.decode(String.self)
        }
        hint = try? fields.decode(String.self)
    }
}

struct DeckField: Decodable {
    let title, type: String
    let hint, description: String?
    let secret, custom: Bool?
    let required: Bool
    let options: [DeckOption]
}

struct DeckRequest: Decodable, Identifiable {
    let id, title, details: String
    let accept: String?
    let decline: Bool
    let dismiss: Bool?
    let fields: [DeckField]
}

struct Entry: Decodable, Identifiable, Equatable {
    let key, label, text, kind: String
    let status: String?
    var id: String { key }
    var failed: Bool { status == "Failed" || kind == "error" }
    var code: Bool { kind == "command" || kind == "diff" }
}

struct DeckPicture: Decodable, Identifiable {
    let key, title: String
    var id: String { key }
}

struct Agent: Decodable, Identifiable {
    struct Usage: Decodable { let total: Int }
    let id, name, folder, project, cwd, model, effort, access, status, draft: String
    let loading: String?
    let route, attachmentKey, thread, reference: String
    let active, pinned, busy, canStop, externalBusy, child, more: Bool
    let slot: Int
    let usage: Usage?
    let requests: [DeckRequest]
    let pictures: [DeckPicture]
    let attachments: [String]
    let items: [Entry]

    var title: String { name.isEmpty ? (slot == 0 ? "Lead" : "Codex \(slot + 1)") : name }
    var place: String { project.isEmpty ? folder : project }
    var needsInput: Bool { !requests.isEmpty }
    var failed: Bool { ["Error", "Failed"].contains(status) || items.last?.failed == true }
    var follows: Bool { !reference.isEmpty || externalBusy }
    var fresh: Bool { thread.isEmpty && reference.isEmpty && !child }
    var fields: [String: Any] { ["id": id, "route": route, "attachmentKey": attachmentKey] }
}

struct DeckState: Decodable {
    struct Model: Decodable { let name: String; let levels: [String] }
    let online: Bool
    let version, status, workspace, notice: String
    let layout: DeckLayout
    let panes: [Agent]
    let models: [Model]
}

struct Workspace: Decodable {
    let slot: Int
    let layout: DeckLayout
    struct Sizes: Decodable { let macScale: Double? }
    let sizes: Sizes
}

struct DeckSheet: Identifiable {
    enum Kind {
        case search, projects, sessions, workspaces, mentions, history, timeline, usage
        case excerpt(String), transfer(String, DeckPicture)
        case request(DeckRequest), images([DeckPicture]), document(String, Int), clear
    }
    let id = UUID()
    let kind: Kind
    let pane: Agent
}

@MainActor
final class DeckModel: ObservableObject {
    @Published var state: DeckState?
    @Published var selected = ""
    @Published var layout: DeckLayout = .adaptive
    @Published var scale = 1.56
    @Published var locked = false
    @Published var alerts = false
    @Published var timeline: [String] = []
    @Published var sheet: DeckSheet?
    @Published var drafts: [String: String] = [:]
    @Published var busy: Set<String> = []
    @Published private(set) var opening: [String: String] = [:]
    @Published var problem = ""
    @Published var stopped = false
    @Published var editing: String?
    // A missing offset follows the latest text. Scrolling should never rerender the grid.
    var readingOffsets: [String: CGFloat] = [:]
    private var drag: (marker: String, source: String, picture: DeckPicture)?
    private var restoring: Workspace?
    private var writes: [String: Task<Void, Never>] = [:]
    private var suppressResizeUntil = Date.distantPast
    private var lastRefresh = 0
    let engine = DeckProcess()

    var panes: [Agent] { state?.panes ?? [] }
    var current: Agent? { panes.first(where: { $0.id == selected }) ?? panes.first }
    func loading(_ pane: Agent) -> String { opening[pane.id] ?? pane.loading ?? "" }
    var pending: [Agent] { panes.filter(\.needsInput) }
    var canReplace: Bool {
        busy.isEmpty && panes.allSatisfy { p in
            loading(p).isEmpty && !p.busy && !p.externalBusy && !p.needsInput &&
                p.attachments.isEmpty && (drafts[p.id] ?? "").isEmpty
        }
    }

    func run() async {
        guard !engine.running else { return }
        do {
            try engine.start()
            while engine.running && !Task.isCancelled {
                try await refresh()
                try await Task.sleep(for: .milliseconds(panes.contains(where: \.active) ? 450 : 900))
            }
            if !Task.isCancelled { throw DeckError("The Deck connection closed.") }
        } catch is CancellationError {
            return
        } catch {
            problem = error.localizedDescription
            stopped = true
            shutdown()
        }
    }

    func shutdown() {
        for task in writes.values { task.cancel() }
        engine.stop()
    }

    func refresh() async throws {
        lastRefresh += 1
        let revision = lastRefresh
        let options = ["version": state?.version ?? ""]
        guard let next = try await engine.call("state", options, as: DeckState.self),
              revision == lastRefresh else { return }
        let old = state
        let newIDs = Set(next.panes.map(\.id))
        readingOffsets = readingOffsets.filter { newIDs.contains($0.key) }
        let previous = current
        for pane in next.panes where drafts[pane.id] == nil { drafts[pane.id] = pane.draft }
        // Never transfer a draft when another conversation takes a slot.
        for key in Array(drafts.keys) where !newIDs.contains(key) {
            writes.removeValue(forKey: key)?.cancel()
            if drafts[key]?.isEmpty == true { drafts.removeValue(forKey: key) }
        }
        state = next
        let before = Dictionary(uniqueKeysWithValues: (old?.panes ?? []).map { ($0.id, $0) })
        for pane in next.panes {
            let last = before[pane.id]
            if last?.status != pane.status || last?.requests.count != pane.requests.count {
                let label = pane.needsInput ? "Needs input" : pane.status
                timeline.insert("\(Date.now.formatted(date: .omitted, time: .shortened))   \(pane.title)   ·   \(label)", at: 0)
                if timeline.count > 200 { timeline.removeLast() }
                if alerts, !NSApp.isActive, last?.needsInput == false, pane.needsInput {
                    NSApp.requestUserAttention(.informationalRequest)
                }
            }
        }
        if let restore = restoring {
            restoring = nil
            layout = restore.layout
            selected = next.panes.first(where: { $0.slot == restore.slot })?.id ?? ""
            scale = min(2.2, max(1.2, restore.sizes.macScale ?? 1.56))
            return
        }
        if old == nil { layout = next.layout }
        if !newIDs.contains(selected) {
            selected = next.panes.first(where: { $0.slot == previous?.slot })?.id ?? next.panes.first?.id ?? ""
        }
        guard layout == .adaptive, !locked, sheet == nil, editing == nil, readingOffsets.isEmpty,
              Date() > suppressResizeUntil, busy.isEmpty, current?.pinned != true,
              (drafts[selected] ?? "").isEmpty, current?.needsInput != true else { return }
        let known = Set((old?.panes ?? []).filter(\.needsInput).map(\.id))
        if let destination = pending.first(where: { !known.contains($0.id) }) {
            selected = destination.id
        } else if previous?.needsInput == true {
            selected = pending.first?.id ?? panes.first(where: \.active)?.id ?? selected
        } else if pending.isEmpty, let failure = panes.first(where: { pane in
            pane.failed && old?.panes.first(where: { $0.id == pane.id })?.failed != true
        }) {
            selected = failure.id
        }
    }

    func select(_ pane: Agent) {
        selected = pane.id
        suppressResizeUntil = Date().addingTimeInterval(3)
    }

    func show(_ kind: DeckSheet.Kind, for target: Agent? = nil) {
        guard sheet == nil, let pane = target ?? current else { return }
        problem = ""
        select(pane)
        sheet = DeckSheet(kind: kind, pane: pane)
    }

    func reviewNext() {
        guard let pane = pending.first, let request = pane.requests.first else { return }
        show(.request(request), for: pane)
    }

    func update(_ pane: Agent, text: String) {
        let first = (drafts[pane.id] ?? "").isEmpty
        drafts[pane.id] = text
        writes[pane.id]?.cancel()
        writes[pane.id] = Task {
            do {
                if !first && !text.isEmpty { try await Task.sleep(for: .milliseconds(180)) }
                try Task.checkCancellation()
                try await syncDraft(pane)
            } catch is CancellationError {
                return
            } catch {
                if !Task.isCancelled { problem = error.localizedDescription }
            }
        }
    }

    private func syncDraft(_ pane: Agent) async throws {
        _ = try await engine.call("draft", ["id": pane.id, "text": drafts[pane.id] ?? ""], as: Empty.self)
    }

    struct Empty: Decodable {}

    func perform(_ pane: Agent, action: String, args: [String: Any] = [:], dismiss: Bool = false) {
        guard !busy.contains(pane.id), opening[pane.id] == nil else { return }
        busy.insert(pane.id)
        // State requests share a pipe with the open command, so show progress
        // immediately and keep it until the replacement state has arrived.
        let progress = ["load": "Loading workspace…", "project": "Loading project…",
                        "session": "Loading conversation…"][action]
        let targets = action == "load" ? panes.map(\.id) : [pane.id]
        if let progress { for key in targets { opening[key] = progress } }
        let text = drafts[pane.id] ?? ""
        let modalID = sheet?.id
        problem = ""
        Task {
            defer {
                busy.remove(pane.id)
                if progress != nil { for key in targets { opening[key] = nil } }
            }
            do {
                var fields = pane.fields.merging(args) { _, value in value }
                if action == "send" {
                    writes.removeValue(forKey: pane.id)?.cancel()
                    try await syncDraft(pane)
                    fields["text"] = text
                }
                if action == "load" {
                    restoring = try await engine.call(action, fields, as: Workspace.self)
                } else {
                    _ = try await engine.call(action, fields, as: Empty.self)
                }
                if action == "send", drafts[pane.id] == text { drafts[pane.id] = "" }
                if dismiss, progress == nil, modalID == sheet?.id { sheet = nil }
                try await refresh()
                if dismiss, progress != nil, modalID == sheet?.id { sheet = nil }
            } catch {
                problem = error.localizedDescription
            }
        }
    }

    func chooseFiles(for pane: Agent) {
        let picker = NSOpenPanel()
        picker.allowsMultipleSelection = true
        picker.canChooseDirectories = false
        picker.message = "Add files up to 16 MiB each to \(pane.title)’s draft."
        if picker.runModal() == .OK { upload(picker.urls, to: pane) }
    }

    func dragItem(from pane: Agent, picture: DeckPicture) -> NSItemProvider {
        // The pasteboard carries only a temporary, in-memory reference.
        let marker = "deck-picture:" + UUID().uuidString
        drag = (marker, pane.id, picture)
        return NSItemProvider(object: marker as NSString)
    }

    func reviewDrop(_ text: String, to pane: Agent) {
        if let item = drag, item.marker == text {
            drag = nil
            show(.transfer(item.source, item.picture), for: pane)
        } else {
            show(.excerpt(String(text.prefix(12000))), for: pane)
        }
    }

    func upload(_ urls: [URL], to pane: Agent) {
        guard !busy.contains(pane.id), !pane.follows else { return }
        guard urls.count + pane.attachments.count <= 8 else {
            problem = "Choose up to eight files per draft."
            return
        }
        busy.insert(pane.id)
        Task {
            defer { busy.remove(pane.id) }
            do {
                for url in urls {
                    let payload = try await Task.detached {
                        let limit = 16 * 1024 * 1024
                        guard url.isFileURL, try url.resourceValues(forKeys: [.isRegularFileKey]).isRegularFile == true
                        else { throw DeckError("Select a local file.") }
                        let file = try FileHandle(forReadingFrom: url)
                        defer { try? file.close() }
                        guard let bytes = try file.read(upToCount: limit + 1), !bytes.isEmpty, bytes.count <= limit
                        else { throw DeckError("Select a nonempty file up to 16 MiB.") }
                        return bytes.base64EncodedString()
                    }.value
                    let params: [String: Any] = ["id": pane.id, "name": url.lastPathComponent, "data": payload]
                    _ = try await engine.call("upload", params, as: Empty.self)
                }
                try await refresh()
            } catch { problem = error.localizedDescription }
        }
    }
}
