import AppKit
import Darwin
import SwiftUI

@MainActor
final class DeckDelegate: NSObject, NSApplicationDelegate {
    let model = DeckModel()

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.setActivationPolicy(.regular)
        NSApp.activate()
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }

    func applicationWillTerminate(_ notification: Notification) {
        model.shutdown()
    }
}

@main
@MainActor
struct DeckApp: App {
    @NSApplicationDelegateAdaptor(DeckDelegate.self) private var delegate

    var body: some Scene {
        Window("Codex Deck", id: "deck") {
            DeckGrid(model: delegate.model)
                .frame(minWidth: 880, minHeight: 620)
                .preferredColorScheme(.dark)
                .task { await delegate.model.run() }
                .onDisappear { delegate.model.shutdown() }
        }
        .defaultSize(width: 1360, height: 850)
        .commands {
            CommandMenu("Deck") {
                Button("Search and Commands") { delegate.model.show(.search) }
                    .keyboardShortcut("k")
                Button("Review Next Request") { delegate.model.reviewNext() }
                    .keyboardShortcut("b")
                Button("Workspaces") { delegate.model.show(.workspaces) }
                    .keyboardShortcut("s", modifiers: [.command, .shift])
                Divider()
                ForEach(DeckLayout.allCases, id: \.self) { layout in
                    Button(layout.title) { delegate.model.layout = layout }
                }
            }
        }
    }
}

struct DeckError: LocalizedError {
    let errorDescription: String?
    init(_ message: String) { errorDescription = message }
}

/// Single owner of the stdio session. Writes are serialized and neither pipe blocks the UI.
@MainActor
final class DeckProcess {
    private struct Header: Decodable { let seq: Int }
    private struct Reply<Value: Decodable>: Decodable {
        let ok: Bool
        let data: Value?
        let error: String?
    }

    private let process = Process()
    private let input = Pipe()
    private let output = Pipe()
    private let writer = DispatchQueue(label: "deck.requests")
    private var sequence = 0
    private var pending: [Int: CheckedContinuation<Data, Error>] = [:]
    private(set) var running = false

    func start() throws {
        var env = ProcessInfo.processInfo.environment
        let files = FileManager.default
        let home = files.homeDirectoryForCurrentUser
        let dirs = (env["PATH"] ?? "").split(separator: ":").map(String.init).filter { $0.hasPrefix("/") }
            + ["/opt/homebrew/bin", "/usr/local/bin", home.path + "/.npm-global/bin",
               home.path + "/.local/bin", "/usr/bin", "/bin"]
        env["PATH"] = dirs.joined(separator: ":")
        let node = env.removeValue(forKey: "CODEX_DECK_NODE")
        let launcher = env.removeValue(forKey: "CODEX_DECK_LAUNCHER")
        let raw = env.removeValue(forKey: "CODEX_DECK_ARGS") ?? "[]"
        let args = try JSONDecoder().decode([String].self, from: Data(raw.utf8))
        if let launcher, let node, launcher.hasPrefix("/"), node.hasPrefix("/"),
           files.isReadableFile(atPath: launcher), files.isExecutableFile(atPath: node) {
            process.executableURL = URL(fileURLWithPath: node)
            process.arguments = [launcher, "--native-stdio"] + args
        } else if let tool = dirs.map({ $0 + "/codex-deck" }).first(where: { files.isExecutableFile(atPath: $0) }) {
            process.executableURL = URL(fileURLWithPath: tool)
            process.arguments = ["--native-stdio"] + args
        } else {
            throw DeckError("Install codex-deck-cli with npm or launch this window from codex-deck.")
        }
        if files.currentDirectoryPath == "/" { process.currentDirectoryURL = home }
        process.environment = env
        process.standardInput = input
        process.standardOutput = output
        process.standardError = FileHandle.standardError
        try process.run()
        running = true
        signal(SIGPIPE, SIG_IGN)
        let reader = output.fileHandleForReading
        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            var buffer = Data()
            while true {
                let chunk = reader.availableData
                if chunk.isEmpty { break }
                var start = chunk.startIndex
                while let end = chunk[start...].firstIndex(of: 10) {
                    buffer.append(chunk[start..<end])
                    let line = buffer
                    buffer = Data()
                    DispatchQueue.main.async { [weak self] in self?.receive(line) }
                    start = chunk.index(after: end)
                }
                buffer.append(chunk[start...])
            }
            DispatchQueue.main.async { [weak self] in self?.stop() }
        }
    }

    private func receive(_ line: Data) {
        guard let info = try? JSONDecoder().decode(Header.self, from: line) else {
            stop()
            return
        }
        pending.removeValue(forKey: info.seq)?.resume(returning: line)
    }

    func call<T: Decodable>(_ action: String, _ fields: [String: Any] = [:], as: T.Type) async throws -> T? {
        guard running else { throw DeckError("The local Deck connection has closed.") }
        sequence += 1
        let seq = sequence
        var request = fields
        request["seq"] = seq
        request["action"] = action
        var payload = try JSONSerialization.data(withJSONObject: request)
        payload.append(10)
        let line = payload
        let stream = input.fileHandleForWriting
        let data: Data = try await withCheckedThrowingContinuation { continuation in
            pending[seq] = continuation
            writer.async { [weak self] in
                do { try stream.write(contentsOf: line) }
                catch { DispatchQueue.main.async { [weak self] in self?.stop() } }
            }
        }
        let response = try JSONDecoder().decode(Reply<T>.self, from: data)
        guard response.ok else { throw DeckError(response.error ?? "Action failed.") }
        return response.data
    }

    func stop() {
        guard running else { return }
        running = false
        try? input.fileHandleForWriting.close()
        if process.isRunning { process.terminate() }
        for request in pending.values {
            request.resume(throwing: DeckError("The local Deck process stopped. Relaunch Codex Deck."))
        }
        pending.removeAll()
    }
}
