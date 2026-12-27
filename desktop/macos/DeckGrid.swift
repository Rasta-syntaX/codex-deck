import AppKit
import SwiftUI
import UniformTypeIdentifiers

extension Color {
    static let deckBase = Color(red: 0.054, green: 0.063, blue: 0.071)
    static let deckPanel = Color(red: 0.095, green: 0.103, blue: 0.116)
    static let deckEdge = Color.white.opacity(0.105)
    static let deckMint = Color(red: 0.66, green: 0.875, blue: 0.739)
    static let deckAmber = Color(red: 1, green: 0.796, blue: 0.504)
    static let deckRose = Color(red: 1, green: 0.597, blue: 0.59)
}

private struct GridMetrics {
    let mode: DeckLayout
    let bounds: CGSize
    let count: Int
    let selected: Int
    let scale: CGFloat
    let gap: CGFloat = 11

    var columns: Int {
        if mode == .overview { return max(2, Int(bounds.width / 300)) }
        return count > 4 && bounds.width > 1080 ? 3 : 2
    }
    var rows: Int { max(1, (count + columns - 1) / columns) }
    var height: CGFloat {
        if mode == .focus { return max(bounds.height, CGFloat(count - 1) * 185) }
        if mode == .overview { return CGFloat(rows) * 164 }
        let minRow: CGFloat = mode == .adaptive ? 270 : 225
        return max(bounds.height, CGFloat(rows) * minRow)
    }

    private func axis(_ length: CGFloat, _ total: Int, _ index: Int, _ active: Int) -> (CGFloat, CGFloat) {
        let ratio = mode == .adaptive ? scale : 1
        let unit = (length - CGFloat(total - 1) * gap) / (CGFloat(total - 1) + ratio)
        let origin = CGFloat(index) * (unit + gap) + (index > active ? unit * (ratio - 1) : 0)
        return (origin, index == active ? unit * ratio : unit)
    }

    func rect(_ index: Int) -> CGRect {
        if mode == .focus {
            let wide = count == 1 ? bounds.width : (bounds.width - gap) * min(0.74, 0.44 + scale * 0.137)
            if index == selected { return CGRect(x: 0, y: 0, width: wide, height: bounds.height) }
            let rowHeight = (height + gap) / CGFloat(max(1, count - 1))
            return CGRect(x: 0, y: 0, width: bounds.width - wide - gap, height: rowHeight - gap)
        }
        let (x, width) = axis(bounds.width, columns, index % columns, selected % columns)
        let (y, rowHeight) = axis(height, rows, index / columns, selected / columns)
        return CGRect(x: x, y: y, width: width, height: rowHeight)
    }
}

@MainActor
struct DeckGrid: View {
    @ObservedObject var model: DeckModel
    @Environment(\.accessibilityReduceMotion) private var reduced

    var body: some View {
        VStack(spacing: 0) {
            toolbar
            if model.panes.isEmpty {
                Spacer()
                if !model.stopped { ProgressView() }
                Text(model.stopped ? "Unable to start Codex Deck" : "Loading sessions…")
                    .font(.title3).padding()
                Spacer()
            } else {
                canvas
            }
            status
        }
        .padding(.horizontal, 16)
        .background(Color.deckBase)
        .tint(Color.deckMint)
        .sheet(item: $model.sheet) { sheet in
            DeckDialog(model: model, sheet: sheet)
                .preferredColorScheme(.dark)
        }
    }

    private var toolbar: some View {
        HStack(spacing: 13) {
            Image(decorative: "deck.png", bundle: .main)
                .resizable().interpolation(.high).frame(width: 28, height: 28)
            Text("Codex Deck").font(.title3.weight(.semibold))
            Divider().frame(height: 20)
            Button {
                model.show(.workspaces)
            } label: {
                Label(workspace, systemImage: "square.stack.3d.up").lineLimit(1)
            }
            .help("Manage workspaces")
            Spacer()
            Picker("Layout", selection: $model.layout) {
                ForEach(DeckLayout.allCases, id: \.self) { mode in Text(mode.title).tag(mode) }
            }
            .labelsHidden().pickerStyle(.segmented).frame(width: 320)
            Menu {
                Button(model.locked ? "Allow automatic focus" : "Pause automatic focus") {
                    model.locked.toggle()
                }
                Button("More space for selection") { model.scale = min(2.2, model.scale + 0.15) }
                Button("Less space for selection") { model.scale = max(1.2, model.scale - 0.15) }
                Button("Reset proportions") { model.scale = 1.56 }
                Divider()
                Toggle("Bounce Dock icon for requests", isOn: $model.alerts)
                Button("Activity timeline") { model.show(.timeline) }
                Button("Reported usage") { model.show(.usage) }
                Button("Reconnect to Codex") {
                    if let pane = model.current { model.perform(pane, action: "reconnect") }
                }
            } label: {
                Image(systemName: model.locked ? "lock.fill" : "slider.horizontal.3")
            }
            .menuStyle(.borderlessButton).menuIndicator(.hidden).fixedSize()
            Button { model.show(.search) } label: {
                Label("⌘ K", systemImage: "magnifyingglass")
            }.help("Search agents, results and commands")
        }
        .buttonStyle(.plain).frame(height: 56).disabled(model.panes.isEmpty)
    }

    private var workspace: String {
        if let value = model.state?.workspace, !value.isEmpty { return value }
        return model.current?.place ?? "Workspace"
    }

    private var canvas: some View {
        GeometryReader { proxy in
            let metrics = GridMetrics(mode: model.layout, bounds: proxy.size, count: model.panes.count,
                                      selected: model.current?.slot ?? 0, scale: CGFloat(model.scale))
            if metrics.mode == .focus, let main = model.current {
                // Only the side column owns the list's vertical scroll range.
                HStack(alignment: .top, spacing: metrics.gap) {
                    card(main, metrics)
                    if metrics.count > 1 {
                        ScrollView {
                            VStack(spacing: metrics.gap) {
                                ForEach(model.panes.filter { $0.id != main.id }) { pane in
                                    card(pane, metrics)
                                }
                            }
                        }
                    }
                }
            } else {
                ScrollViewReader { reader in
                    ScrollView {
                        ZStack(alignment: .topLeading) {
                            ForEach(model.panes) { pane in
                                let rect = metrics.rect(pane.slot)
                                card(pane, metrics).offset(x: rect.minX, y: rect.minY)
                            }
                        }
                        .frame(width: proxy.size.width, height: metrics.height, alignment: .topLeading)
                        .animation(reduced ? nil : .easeInOut(duration: 0.21), value: model.selected)
                        .animation(reduced ? nil : .easeInOut(duration: 0.21), value: model.layout)
                    }
                    .onChange(of: model.selected) { _, target in
                        if metrics.height > proxy.size.height { reader.scrollTo(target) }
                    }
                }
            }
        }
    }

    private func card(_ pane: Agent, _ metrics: GridMetrics) -> some View {
        let size = metrics.rect(pane.slot).size
        return AgentCard(model: model, pane: pane, size: size)
            .frame(width: max(0, size.width), height: max(0, size.height))
            .id(pane.id)
    }

    private var status: some View {
        HStack(spacing: 12) {
            Circle().fill(model.state?.online == true && !model.stopped ? Color.deckMint : .deckAmber)
                .frame(width: 6, height: 6)
            Text(model.stopped ? "Stopped" : model.state?.status ?? "Starting")
            if !model.pending.isEmpty {
                Button("\(model.pending.count) need input  ⌘B") { model.reviewNext() }
                    .buttonStyle(.plain).foregroundStyle(Color.deckAmber)
            }
            if !model.problem.isEmpty {
                Text(model.problem).foregroundStyle(Color.deckRose).lineLimit(2).help(model.problem)
                if !model.stopped {
                    Button { model.problem = "" } label: { Image(systemName: "xmark.circle") }.buttonStyle(.plain)
                }
            } else if let notice = model.state?.notice {
                Text(notice).lineLimit(1).help(notice)
            }
            Spacer()
            if let usage = model.current?.usage {
                Text("\(usage.total.formatted()) tokens").monospacedDigit()
            }
            Text("\(model.panes.count) panes")
        }
        .font(.caption).foregroundStyle(.secondary).frame(minHeight: 36)
    }
}

@MainActor
private struct AgentCard: View {
    @ObservedObject var model: DeckModel
    let pane: Agent
    let size: CGSize
    @FocusState private var editing: Bool
    @State private var hovering = false

    private var isCurrent: Bool { model.selected == pane.id }
    private var overview: Bool { model.layout == .overview }
    private var loading: String { model.loading(pane) }
    private var waiting: Bool { model.busy.contains(pane.id) || !loading.isEmpty }
    private var accent: Color {
        if pane.needsInput { return .deckAmber }
        if pane.failed { return .deckRose }
        return .deckMint
    }
    private var outline: Color {
        if hovering || pane.needsInput { return accent.opacity(0.9) }
        return isCurrent ? accent.opacity(0.55) : .deckEdge
    }
    private var draft: Binding<String> {
        Binding(get: { model.drafts[pane.id] ?? "" }, set: { value in
            model.update(pane, text: value)
            if value == "@" || value.hasSuffix(" @") || value.hasSuffix("\n@") {
                model.show(.mentions, for: pane)
            }
        })
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            header
            Divider()
            if let request = pane.requests.first {
                Button {
                    model.show(.request(request), for: pane)
                } label: {
                    HStack {
                        Text(request.fields.first?.title ?? request.title).lineLimit(2)
                        Spacer()
                        Label("Review", systemImage: "arrow.right")
                    }
                    .font(.callout.weight(.medium))
                    .foregroundStyle(Color.deckAmber)
                    .padding(10).background(Color.deckAmber.opacity(0.08))
                }.buttonStyle(.plain)
            }
            if !loading.isEmpty && pane.items.isEmpty && !pane.needsInput {
                Text(loading).foregroundStyle(.secondary)
                    .frame(maxWidth: .infinity, maxHeight: .infinity).padding(10)
            } else if overview {
                Text(pane.items.last?.text ?? pane.place)
                    .lineLimit(3).font(.callout).padding(12).foregroundStyle(.secondary)
                Spacer(minLength: 0)
            } else {
                transcript
                if !pane.pictures.isEmpty || !pane.attachments.isEmpty { media }
                composer
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        .background(isCurrent ? Color.deckPanel.opacity(0.96) : Color.deckPanel.opacity(0.73))
        .clipShape(.rect(cornerRadius: 13))
        .overlay(RoundedRectangle(cornerRadius: 13).stroke(outline, lineWidth: 1))
        .contentShape(.rect)
        .onDrop(of: [UTType.fileURL, UTType.plainText], isTargeted: $hovering, perform: drop)
        .onChange(of: editing) { _, focused in
            if focused {
                model.editing = pane.id
                model.select(pane)
            } else if model.editing == pane.id { model.editing = nil }
        }
        .onChange(of: model.selected) { _, value in if value != pane.id { editing = false } }
    }

    private func drop(_ providers: [NSItemProvider]) -> Bool {
        guard !pane.follows, !waiting, let first = providers.first else { return false }
        let files = providers.filter { $0.hasItemConformingToTypeIdentifier(UTType.fileURL.identifier) }
        if !files.isEmpty {
            guard files.count + pane.attachments.count <= 8 else {
                model.problem = "Choose up to eight files per draft."
                return false
            }
            Task {
                var urls: [URL] = []
                for provider in files {
                    let url: URL? = await withCheckedContinuation { continuation in
                        provider.loadDataRepresentation(forTypeIdentifier: UTType.fileURL.identifier) { data, _ in
                            let value = data.flatMap { URL(dataRepresentation: $0, relativeTo: nil) }
                            continuation.resume(returning: value)
                        }
                    }
                    guard let url, url.isFileURL else { model.problem = "Select a local file."; return }
                    urls.append(url)
                }
                model.upload(urls, to: pane)
            }
            return true
        }
        guard first.canLoadObject(ofClass: NSString.self) else { return false }
        first.loadObject(ofClass: NSString.self) { result, _ in
            guard let text = result as? String, !text.isEmpty else { return }
            Task { @MainActor in model.reviewDrop(text, to: pane) }
        }
        return true
    }

    private var header: some View {
        HStack(spacing: 9) {
            Button {
                model.select(pane)
                if overview { model.layout = .adaptive }
            } label: {
                HStack(spacing: 8) {
                    Text(String(format: "%02d", pane.slot + 1)).font(.caption.monospaced()).foregroundStyle(.secondary)
                    Text(pane.title).fontWeight(.semibold).lineLimit(1)
                    if pane.pinned { Image(systemName: "pin.fill").font(.caption).foregroundStyle(accent) }
                }
            }
            .buttonStyle(.plain).help(pane.cwd)
            Spacer(minLength: 0)
            if pane.active && !pane.needsInput { Circle().fill(accent).frame(width: 6, height: 6) }
            Text(pane.needsInput ? "Needs you" : loading.isEmpty ? pane.status : pane.items.isEmpty ? "" : loading)
                .font(.caption.weight(.medium))
                .lineLimit(1).foregroundStyle(pane.needsInput || pane.failed ? accent : .secondary)
            Menu {
                Button("Focus pane") { model.select(pane); model.layout = .focus }
                Button(pane.pinned ? "Unpin" : "Pin") {
                    model.perform(pane, action: "pin", args: ["pinned": !pane.pinned])
                }
                Button("History") { model.show(.history, for: pane) }
                if pane.slot == 0 {
                    Button("Send draft to team") { model.perform(pane, action: "send", args: ["team": true]) }
                        .disabled(!canSend || draft.wrappedValue.isEmpty)
                }
                Button("Choose project…") { model.show(.projects, for: pane) }.disabled(!pane.fresh)
                Button("Open session…") { model.show(.sessions, for: pane) }
                Button("New chat…") { model.show(.clear, for: pane) }
                Divider()
                Text(pane.place)
                Text(pane.access)
                if let usage = pane.usage { Text("\(usage.total.formatted()) reported tokens") }
            } label: {
                Image(systemName: "ellipsis")
            }
            .menuStyle(.borderlessButton).menuIndicator(.hidden).fixedSize().disabled(!loading.isEmpty)
        }.padding(.horizontal, 13).frame(height: 38)
    }

    private var transcript: some View {
        TranscriptViewport(model: model, pane: pane) {
            if pane.items.isEmpty && !pane.needsInput {
                VStack(alignment: .leading, spacing: 7) {
                    Text(pane.child ? "Waiting for a reply" : pane.place)
                        .font(.headline).lineLimit(1).help(pane.cwd)
                    if pane.fresh {
                        HStack {
                            Button("Choose project") { model.show(.projects, for: pane) }
                            Button("Resume chat") { model.show(.sessions, for: pane) }
                        }.controlSize(.small)
                    }
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .leading).padding(.horizontal, 15)
            } else {
                VStack(alignment: .leading, spacing: 14) {
                    if pane.more {
                        Button("Earlier messages…") { model.show(.history, for: pane) }
                    }
                    ForEach(pane.items) { entry in DeckEntry(entry: entry) }
                }.padding(.horizontal, 15).padding(.top, 12)
            }
        }.frame(maxWidth: .infinity, maxHeight: .infinity)
    }

    private var media: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack {
                ForEach(pane.attachments.indices, id: \.self) { i in
                    HStack(spacing: 4) {
                        let name = pane.attachments[i]
                        if ["txt", "csv", "json", "log", "md"].contains((name as NSString).pathExtension.lowercased()) {
                            Button(name) { model.show(.document(name, i), for: pane) }
                        } else { Text(name) }
                        Button {
                            model.perform(pane, action: "remove", args: ["index": i])
                        } label: { Image(systemName: "xmark.circle") }.help("Remove attachment")
                    }
                    .font(.caption).padding(5).background(.white.opacity(0.06), in: .rect(cornerRadius: 5))
                }
                ForEach(pane.pictures.suffix(5)) { picture in
                    Button {
                        model.show(.images([picture]), for: pane)
                    } label: {
                        DeckImage(model: model, pane: pane, picture: picture)
                            .frame(width: 72, height: 39)
                    }.help(picture.title).onDrag { model.dragItem(from: pane, picture: picture) }
                }
                if pane.pictures.count > 1 {
                    Button("Compare") { model.show(.images(Array(pane.pictures.suffix(2))), for: pane) }
                }
            }.buttonStyle(.plain)
        }.padding(.horizontal, 12).frame(height: 45)
    }

    private var composer: some View {
        HStack(spacing: 8) {
            if pane.follows {
                Label("Reply in the original session", systemImage: "eye").font(.caption)
                Spacer()
            } else {
                Button { model.chooseFiles(for: pane) } label: { Image(systemName: "paperclip") }
                    .help("Add files to this draft")
                Button { model.show(.mentions, for: pane) } label: { Image(systemName: "at") }
                    .help("Include a result or another agent’s reply")
                TextField(pane.child ? "Reply via Lead…" : "Message \(pane.title)…", text: draft, axis: .vertical)
                    .textFieldStyle(.plain).lineLimit(1...3).focused($editing)
                    .onSubmit { send() }
                if !pane.child {
                    Menu {
                        ForEach(model.state?.models ?? [], id: \.name) { option in
                            Menu(option.name) {
                                ForEach(option.levels, id: \.self) { level in
                                    Button(level.capitalized) {
                                        model.perform(pane, action: "model", args: ["model": option.name, "effort": level])
                                    }
                                }
                            }
                        }
                    } label: {
                        if size.width > 500 {
                            Text("\(pane.model) · \(pane.effort)").font(.caption).lineLimit(1)
                        } else { Image(systemName: "cpu") }
                    }
                    .menuStyle(.borderlessButton).menuIndicator(.hidden).fixedSize()
                    .help("\(pane.model) · \(pane.effort)")
                }
                if pane.canStop {
                    Button { model.perform(pane, action: "stop") } label: {
                        Image(systemName: "stop.circle.fill").foregroundStyle(Color.deckAmber)
                    }.help("Stop this turn")
                }
                Button { send() } label: {
                    Image(systemName: "arrow.up.circle.fill").font(.title3)
                }.foregroundStyle(Color.deckMint).disabled(!canSend)
                    .help(pane.canStop ? "Steer this turn" : "Send")
            }
        }
        .buttonStyle(.plain).disabled(waiting || model.stopped).padding(10)
        .background(Color.deckBase.opacity(0.85), in: .rect(cornerRadius: 8)).padding(9)
    }

    private var canSend: Bool {
        model.state?.online == true && (!pane.busy || pane.canStop) && !waiting && !pane.follows &&
            (!draft.wrappedValue.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || !pane.attachments.isEmpty)
    }

    private func send() {
        guard canSend else { return }
        model.select(pane)
        model.perform(pane, action: "send")
    }
}

// Keep the native text selection, drag targets and buttons inside a scroll view
// that always consumes its own wheel events, even when its content is short.
@MainActor
private struct TranscriptViewport<Content: View>: NSViewRepresentable {
    let model: DeckModel
    let pane: Agent
    @ViewBuilder let content: Content

    func makeNSView(context: Context) -> TranscriptScrollView {
        let view = TranscriptScrollView(frame: .zero)
        view.model = model
        view.drawsBackground = false
        view.hasVerticalScroller = true
        view.autohidesScrollers = true
        view.verticalScrollElasticity = .none
        view.documentView = view.page
        view.page.addSubview(view.host.view)
        return view
    }

    func updateNSView(_ view: TranscriptScrollView, context: Context) {
        if let old = view.pane, old.id == pane.id, old.items == pane.items,
           old.more == pane.more, old.needsInput == pane.needsInput, old.place == pane.place,
           old.fresh == pane.fresh, old.child == pane.child, old.cwd == pane.cwd { return }
        view.pane = pane
        view.host.rootView = AnyView(content.environment(\.colorScheme, .dark).tint(Color.deckMint))
        view.needsLayout = true
    }
}

private final class TranscriptPage: NSView {
    override var isFlipped: Bool { true }
}

private final class TranscriptScrollView: NSScrollView {
    weak var model: DeckModel?
    var pane: Agent?
    let page = TranscriptPage(frame: .zero)
    let host = NSHostingController(rootView: AnyView(EmptyView()))
    private var layingOut = false
    private var viewport = CGSize.zero

    private var end: CGFloat { max(0, page.frame.height - contentSize.height) }

    override func layout() {
        layingOut = true
        defer { layingOut = false }
        super.layout()
        guard let pane, let model, contentSize.width > 0, contentSize.height > 0 else { return }
        viewport = contentSize
        let proposal = CGSize(width: viewport.width, height: pane.items.isEmpty ? viewport.height : .greatestFiniteMagnitude)
        let height = ceil(host.sizeThatFits(in: proposal).height)
        let extent = CGSize(width: viewport.width, height: max(height, viewport.height))
        if page.frame.size != extent { page.frame.size = extent }
        host.view.frame = CGRect(x: 0, y: pane.items.isEmpty ? 0 : max(0, viewport.height - height),
                                 width: viewport.width, height: pane.items.isEmpty ? page.frame.height : height)
        if let held = model.readingOffsets[pane.id], held >= end - 1 {
            model.readingOffsets[pane.id] = nil
        }
        move(to: model.readingOffsets[pane.id] ?? end)
    }

    override func scrollWheel(with event: NSEvent) {
        // AppKit supplies pixel deltas for a trackpad, including its momentum phase.
        let delta = event.scrollingDeltaY * (event.hasPreciseScrollingDeltas ? 1 : 18)
        move(to: contentView.bounds.minY - delta)
    }

    private func move(to y: CGFloat) {
        let target = min(end, max(0, y))
        guard target != contentView.bounds.minY else { return }
        contentView.scroll(to: NSPoint(x: 0, y: target))
        reflectScrolledClipView(contentView)
    }

    override func reflectScrolledClipView(_ clip: NSClipView) {
        super.reflectScrolledClipView(clip)
        // Scrollbar drags and keyboard scrolling change the same pane-local offset.
        guard !layingOut, let pane, let model, window != nil,
              viewport == contentSize, viewport.height > 0, clip === contentView else { return }
        let y = clip.bounds.minY
        model.readingOffsets[pane.id] = y < end - 1 ? y : nil
    }
}

@MainActor
struct DeckEntry: View {
    let entry: Entry

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack {
                Text(entry.label).fontWeight(.semibold)
                if let status = entry.status { Text(status) }
            }.font(.caption).foregroundStyle(entry.failed ? Color.deckRose : .deckMint)
            Text(verbatim: entry.text)
                .font(entry.code ? .system(.callout, design: .monospaced) : .body)
                .textSelection(.enabled).fixedSize(horizontal: false, vertical: true)
                .frame(maxWidth: .infinity, alignment: .leading)
                .draggable(entry.text)
        }
    }
}

@MainActor
struct DeckImage: View {
    struct Response: Decodable { let url: String }
    @ObservedObject var model: DeckModel
    let pane: Agent
    let picture: DeckPicture
    @State private var image: NSImage?
    @State private var unavailable = false

    var body: some View {
        Group {
            if let image {
                Image(nsImage: image).resizable().scaledToFit()
            } else if unavailable {
                Image(systemName: "photo.badge.exclamationmark").help("Picture unavailable")
            } else { ProgressView().controlSize(.small) }
        }
        .task(id: picture.key) {
            do {
                let response = try await model.engine.call("picture", ["id": pane.id, "key": picture.key], as: Response.self)
                guard let uri = response?.url, let comma = uri.firstIndex(of: ","),
                      let bytes = Data(base64Encoded: String(uri[uri.index(after: comma)...])),
                      let decoded = NSImage(data: bytes) else { unavailable = true; return }
                image = decoded
            } catch { unavailable = true }
        }
    }
}
