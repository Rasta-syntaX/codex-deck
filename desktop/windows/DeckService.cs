using System.Diagnostics;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;

namespace CodexDeck;

// A single serialized pipe is owned by this instance. No listening address or shared state.
internal sealed class DeckService : IDisposable
{
    readonly SemaphoreSlim mutex = new(1, 1);
    readonly CancellationTokenSource closing = new();
    Process? process;
    long seq;

    public void Start()
    {
        string npm = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData),
            "npm", "node_modules", "codex-deck-cli", "bin", "codex-deck.cjs");
        var node = Environment.GetEnvironmentVariable("CODEX_DECK_NODE") ??
            Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles), "nodejs", "node.exe");
        var launcher = Environment.GetEnvironmentVariable("CODEX_DECK_LAUNCHER") ?? npm;
        var args = JsonSerializer.Deserialize<string[]>(Environment.GetEnvironmentVariable("CODEX_DECK_ARGS") ?? "[]") ?? [];
        if (!File.Exists(node) || !File.Exists(launcher))
            throw new FileNotFoundException("Install Codex Deck with npm, then launch codex-deck --gui.");
        var utf8 = new UTF8Encoding(false);
        var info = new ProcessStartInfo(node)
        {
            CreateNoWindow = true, UseShellExecute = false,
            RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true,
            StandardInputEncoding = utf8, StandardOutputEncoding = utf8, StandardErrorEncoding = utf8,
            WorkingDirectory = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile)
        };
        info.ArgumentList.Add(launcher);
        info.ArgumentList.Add("--native-stdio");
        foreach (var arg in args) info.ArgumentList.Add(arg);
        info.Environment.Remove("CODEX_DECK_ARGS");
        info.Environment.Remove("CODEX_DECK_LAUNCHER");
        var child = Process.Start(info) ?? throw new InvalidOperationException("Could not start Deck.");
        process = child;
        child.BeginErrorReadLine();
    }

    public async Task<JsonElement> Call(string action, object fields)
    {
        var token = closing.Token;
        await mutex.WaitAsync(token).ConfigureAwait(false);
        try
        {
            var child = process;
            if (child == null || child.HasExited)
                throw new IOException("Deck is disconnected. Reopen codex-deck --gui.");
            var row = JsonSerializer.SerializeToNode(fields)!.AsObject();
            row["seq"] = ++seq;
            row["action"] = action;
            await child.StandardInput.WriteLineAsync(row.ToJsonString().AsMemory(), token).ConfigureAwait(false);
            var reply = await child.StandardOutput.ReadLineAsync(token).ConfigureAwait(false);
            if (reply == null) throw new IOException("The Deck connection closed. Run codex-deck --check.");
            using var json = JsonDocument.Parse(reply);
            var root = json.RootElement;
            if (root.GetProperty("seq").GetInt64() != seq) throw new IOException("Unexpected Deck reply.");
            if (!root.GetProperty("ok").GetBoolean()) throw new InvalidOperationException(root.GetProperty("error").GetString());
            return root.GetProperty("data").Clone();
        }
        finally { mutex.Release(); }
    }

    public void Dispose()
    {
        closing.Cancel();
        if (process is not { } child) return;
        process = null;
        try { child.StandardInput.Close(); } catch (IOException) { }
        // EOF lets the engine detach from active sessions before the app exits.
        if (!child.WaitForExit(1800))
        {
            try { child.Kill(entireProcessTree: true); } catch (InvalidOperationException) { }
        }
        child.Dispose();
    }
}
