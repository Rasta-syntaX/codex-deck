using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json;
using System.Text.RegularExpressions;
using System.Threading.Tasks;
using Microsoft.UI.Text;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Automation;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Documents;
using Microsoft.UI.Xaml.Media;
using Microsoft.UI.Xaml.Media.Imaging;
using Windows.ApplicationModel.DataTransfer;
using Windows.Storage.Streams;

namespace CodexDeck;

internal sealed partial class PaneView
{
    readonly Grid viewport = new();
    readonly StackPanel entries = new() { Spacing = 11, Margin = new Thickness(1, 6, 7, 8) };
    readonly ScrollViewer scroll = new()
    {
        VerticalScrollBarVisibility = ScrollBarVisibility.Auto,
        HorizontalScrollBarVisibility = ScrollBarVisibility.Disabled,
        IsVerticalScrollChainingEnabled = false,
    };
    readonly StackPanel welcome = new()
    {
        Spacing = 8, VerticalAlignment = VerticalAlignment.Center,
        HorizontalAlignment = HorizontalAlignment.Center,
    };
    readonly TextBlock invitation = Label("", 17, true);
    readonly StackPanel suggestions = new() { Orientation = Orientation.Horizontal, Spacing = 6 };
    readonly Dictionary<string, (string signature, FrameworkElement view)> rendered = new();
    Button latest = null!;
    bool following = true, empty, mini;

    void SetupTranscript()
    {
        // The transcript owns wheel events even on a short conversation or at
        // either limit. The header and gaps remain available to scroll the list.
        viewport.Background = new SolidColorBrush(Microsoft.UI.Colors.Transparent);
        viewport.PointerWheelChanged += (_, e) => { if (!mini) e.Handled = true; };
        reviewScroll.IsVerticalScrollChainingEnabled = false;
        reviewScroll.PointerWheelChanged += (_, e) => e.Handled = true;
        composer.PointerWheelChanged += (_, e) => e.Handled = true;
        reviewScroll.Content = reviews;
        reviews.GotFocus += (_, _) => { editingForm = true; host.Select(id); };
        reviews.LostFocus += (_, _) => editingForm = false;
        scroll.Content = entries;
        viewport.Children.Add(scroll);
        invitation.TextAlignment = TextAlignment.Center;
        invitation.TextWrapping = TextWrapping.Wrap;
        welcome.Children.Add(invitation);
        suggestions.HorizontalAlignment = HorizontalAlignment.Center;
        suggestions.Children.Add(ActionButton("Choose project", "Choose a project", () => Command("project"), false));
        suggestions.Children.Add(ActionButton("Resume chat", "Resume a session", () => Command("session"), false));
        welcome.Children.Add(suggestions);
        viewport.Children.Add(welcome);
        summary.TextWrapping = TextWrapping.Wrap;
        summary.MaxLines = 3;
        summary.Opacity = .82;
        viewport.Children.Add(summary);
        latest = ActionButton("↓ Latest", "Return to the latest message", () =>
        {
            following = true;
            Follow();
            return Task.CompletedTask;
        }, false);
        latest.HorizontalAlignment = HorizontalAlignment.Right;
        latest.VerticalAlignment = VerticalAlignment.Bottom;
        latest.Visibility = Visibility.Collapsed;
        viewport.Children.Add(latest);
        scroll.ViewChanged += (_, e) =>
        {
            if (scroll.ViewportHeight <= 0 || mini || !IsLoaded) return;
            // Suspend live follow on the first upward movement, including
            // trackpad inertia, before a streaming update can pull it back.
            following = scroll.ScrollableHeight - scroll.VerticalOffset < 2;
            latest.Visibility = Visible(!following && !empty);
        };
        entries.SizeChanged += (_, _) => Follow();
        scroll.SizeChanged += (_, _) => Follow();
    }

    void Follow()
    {
        if (following && !mini)
            DispatcherQueue.TryEnqueue(() =>
            {
                if (following && IsLoaded && !mini && scroll.ScrollableHeight > 0)
                    scroll.ChangeView(null, scroll.ScrollableHeight, null, true);
            });
    }

    void ShowSummary(bool small)
    {
        mini = small;
        scroll.Visibility = Visible(!mini && !empty);
        welcome.Visibility = Visible(!mini && empty && !waiting);
        suggestions.Visibility = Visible(LoadingLabel.Length == 0 && (!muted || selected || emphasized)
            && ActualWidth > 274 && ActualHeight >= 220);
        invitation.FontSize = ActualHeight < 245 || (muted && !selected) ? 14 : 17;
        invitation.Opacity = muted && !selected ? .65 : 1;
        summary.Visibility = Visible(mini);
        latest.Visibility = Visible(!mini && !empty && !following);
    }

    void RenderTranscript()
    {
        var items = ListOf(state, "items");
        empty = items.Length == 0;
        bool lead = number.Text == "01";
        invitation.Text = lead ? "What should we work on?" :
            muted ? "Available for a helper" : "Start a conversation";
        if (Str(state, "thread") != "" || Str(state, "reference") != "")
        {
            invitation.Text = "No messages to display";
            suggestions.Children[0].Visibility = Visibility.Collapsed;
        }
        else suggestions.Children[0].Visibility = Visibility.Visible;
        if (LoadingLabel.Length > 0) invitation.Text = LoadingLabel;
        if (waiting)
        {
            var request = ListOf(state, "requests")[0];
            summary.Text = Str(ListOf(request, "fields").FirstOrDefault(), "title");
            if (summary.Text.Length == 0) summary.Text = Str(request, "title");
        }
        else summary.Text = empty ? invitation.Text : Str(items[^1], "text");
        ShowSummary(mini);
        if (mini) return;
        // Replace only the entries with changed content. Polling must not
        // reset selection, scroll position or expanded output in other rows.
        var alive = new HashSet<string>();
        int index = 0;
        void Include(string key, string signature, Func<FrameworkElement> make)
        {
            if (!alive.Add(key)) return;
            if (!rendered.TryGetValue(key, out var old) || old.signature != signature)
                rendered[key] = (signature, make());
            var view = rendered[key].view;
            if (index == entries.Children.Count || entries.Children[index] != view)
            {
                while (index < entries.Children.Count && entries.Children[index] != view
                       && view.Parent == entries) entries.Children.RemoveAt(index);
                if (view.Parent != entries) entries.Children.Insert(index, view);
            }
            index++;
        }
        if (items.Length > 16 || Flag(state, "more"))
            Include("history", "history", () => ActionButton("Earlier messages", "Conversation history", History));
        foreach (var item in items.TakeLast(16))
            Include(Str(item, "key"), item.GetRawText(), () => Entry(item, false));
        while (entries.Children.Count > index) entries.Children.RemoveAt(index);
        foreach (var key in rendered.Keys.Where(k => !alive.Contains(k)).ToList()) rendered.Remove(key);
    }

    static readonly Regex TaskLine = new(@"^\s*[-*+] \[([ xX])\] (.*)$");
    static readonly Regex Emphasis = new(@"(\*\*[^*\n]+\*\*|\x60[^\x60\n]+\x60)");

    TextBlock Body(string text, string kind)
    {
        var body = Paragraph("");
        var mono = new FontFamily("Cascadia Mono, Consolas");
        bool raw = kind is "diff" or "command";
        if (raw) { body.FontFamily = mono; body.FontSize = 12.5; }
        if (!raw && kind is not ("agent" or "plan")) { body.Text = text; return body; }
        bool code = false;
        int offset = 0;
        foreach (string line in text.Split('\n'))
        {
            if (body.Inlines.Count >= 320)
            {
                body.Inlines.Add(new Run { Text = text[offset..] });
                break;
            }
            bool another = offset + line.Length < text.Length;
            offset += line.Length + 1;
            if (!raw && line.StartsWith("```")) { code = !code; continue; }
            if (raw || code)
            {
                var run = new Run { Text = line, FontFamily = mono, FontSize = 12.5 };
                if (kind == "diff" && line.StartsWith('+')) run.Foreground = Positive;
                if (kind == "diff" && line.StartsWith('-')) run.Foreground = Negative;
                body.Inlines.Add(run);
            }
            else if (line.StartsWith('#') && line.TrimStart('#').StartsWith(' '))
                body.Inlines.Add(new Run { Text = line.TrimStart('#').TrimStart(),
                    FontWeight = FontWeights.SemiBold, FontSize = 16 });
            else if (kind == "plan" && TaskLine.Match(line) is { Success: true } task)
            {
                bool done = task.Groups[1].Value != " ";
                var mark = new Run { Text = done ? "✓  " : "○  " };
                if (done) mark.Foreground = Positive;
                body.Inlines.Add(mark);
                body.Inlines.Add(new Run { Text = task.Groups[2].Value });
            }
            else
            {
                foreach (string piece in Emphasis.Split(line, 60))
                {
                    if (piece.Length == 0) continue;
                    var run = new Run { Text = piece };
                    if (piece.Length > 4 && piece.StartsWith("**") && piece.EndsWith("**"))
                    {
                        run.Text = piece[2..^2];
                        run.FontWeight = FontWeights.SemiBold;
                    }
                    else if (piece.Length > 2 && piece.StartsWith('`') && piece.EndsWith('`'))
                    {
                        run.Text = piece[1..^1];
                        run.FontFamily = mono;
                        run.Foreground = Positive;
                    }
                    body.Inlines.Add(run);
                }
            }
            if (another) body.Inlines.Add(new LineBreak());
        }
        return body;
    }

    FrameworkElement Entry(JsonElement item, bool full)
    {
        var kind = Str(item, "kind");
        var text = Str(item, "text");
        var panel = new StackPanel { Spacing = 4 };
        var top = Columns(1, 0, 0);
        var label = Label(Str(item, "label"), 12, true);
        if (kind == "agent") label.Foreground = Positive;
        else if (kind == "error") label.Foreground = Negative;
        else label.Opacity = .76;
        label.CanDrag = true;
        label.DragStarting += (_, args) =>
        {
            args.Data.SetText(text);
            args.AllowedOperations = DataPackageOperation.Copy;
        };
        ToolTipService.SetToolTip(label, "Drag this excerpt into another draft");
        Place(top, label, 0);
        var indicator = Label(Str(item, "status"), 12);
        if (kind == "diff")
        {
            var lines = text.Split('\n');
            int added = lines.Count(l => l.StartsWith('+') && !l.StartsWith("+++"));
            int removed = lines.Count(l => l.StartsWith('-') && !l.StartsWith("---"));
            indicator.Text = $"+{added}  −{removed}";
        }
        else if (item.TryGetProperty("exit", out var code)) indicator.Text += $" · exit {code}";
        if (Str(item, "status") is "Failed" or "Declined") indicator.Foreground = Negative;
        else indicator.Opacity = .74;
        Place(top, indicator, 1);
        var copy = Glyph("\uE8C8", "Copy displayed excerpt", () =>
        {
            var package = new DataPackage();
            package.SetText(text);
            Clipboard.SetContent(package);
            return Task.CompletedTask;
        });
        copy.Opacity = .58;
        Place(top, copy, 2);
        panel.Children.Add(top);
        if (kind == "plan" && !text.EndsWith("… [excerpt]"))
        {
            var tasks = text.Split('\n').Select(l => TaskLine.Match(l)).Where(m => m.Success).ToList();
            if (tasks.Count > 0)
            {
                int done = tasks.Count(m => m.Groups[1].Value != " ");
                var bar = new ProgressBar { Maximum = tasks.Count, Value = done };
                Hint(bar, $"{done} of {tasks.Count} tasks complete");
                panel.Children.Add(bar);
            }
        }
        var body = Body(text, kind);
        bool fold = !full && kind is "command" or "diff" or "tool" or "summary" &&
            (text.Length > 300 || text.Count(c => c == '\n') >= 4);
        if (kind is "command" or "diff")
        {
            panel.Children.Add(new Border { CornerRadius = new CornerRadius(6), Padding = new Thickness(9),
                Background = Tint(Dark ? (byte)65 : (byte)10, 0, 0, 0), Child = body });
        }
        else panel.Children.Add(body);
        if (fold)
        {
            body.MaxLines = 4;
            body.TextTrimming = TextTrimming.CharacterEllipsis;
            var toggle = ActionButton("Show more", "Expand or collapse output", () => Task.CompletedTask);
            toggle.Click += (_, _) =>
            {
                body.MaxLines = body.MaxLines == 0 ? 4 : 0;
                toggle.Content = body.MaxLines == 0 ? "Show less" : "Show more";
            };
            panel.Children.Add(toggle);
        }
        return panel;
    }

    async Task History()
    {
        var panel = new StackPanel { Spacing = 12 };
        var history = new ScrollViewer { MaxHeight = 440, MinHeight = 80, Content = panel };
        JsonElement page = state;
        Button? older = null;
        void Draw()
        {
            panel.Children.Clear();
            var rows = ListOf(page, "items");
            foreach (var item in rows) panel.Children.Add(Entry(item, true));
            if (rows.Length == 0) panel.Children.Add(Paragraph("No earlier messages."));
            older!.IsEnabled = Flag(page, "more") && rows.Length > 0;
            if (history.IsLoaded) history.ChangeView(null, 0, null, true);
        }
        older = ActionButton("Earlier messages", "Load the preceding page", async () =>
        {
            var before = Str(ListOf(page, "items")[0], "key");
            older!.IsEnabled = false;
            older.Content = "Loading earlier messages…";
            Hint(older, "Loading earlier messages…");
            try { page = await host.Call("more", new { id, before }); Draw(); }
            catch { older.IsEnabled = true; throw; }
            finally
            {
                older.Content = "Earlier messages";
                Hint(older, "Load the preceding page");
            }
        }, false);
        Draw();
        var layout = new StackPanel { Spacing = 10 };
        layout.Children.Add(older);
        layout.Children.Add(history);
        await host.Show("Conversation history", layout);
    }

    Task<string> Photo(JsonElement picture) => PhotoBytes(id, Str(picture, "key"));

    async Task<string> PhotoBytes(string source, string key)
    {
        var data = await host.Call("picture", new { id = source, key });
        var url = Str(data, "url");
        if (!url.StartsWith("data:image/") || !url.Contains(";base64,"))
            throw new InvalidOperationException("The picture is unavailable.");
        return url[(url.IndexOf(',') + 1)..];
    }

    static async Task Decode(Image target, string payload, int width)
    {
        var bytes = Convert.FromBase64String(payload);
        using var stream = new InMemoryRandomAccessStream();
        using var writer = new DataWriter(stream.GetOutputStreamAt(0));
        writer.WriteBytes(bytes);
        await writer.StoreAsync();
        stream.Seek(0);
        var bitmap = new BitmapImage { DecodePixelWidth = width };
        await bitmap.SetSourceAsync(stream);
        target.Source = bitmap;
    }

    async Task PictureDialog(JsonElement[] pictures)
    {
        var pair = Columns(pictures.Select(_ => 1).ToArray());
        for (int i = 0; i < pictures.Length; i++)
        {
            var pic = pictures[i];
            string title = Str(pic, "title");
            var panel = new StackPanel { Spacing = 9 };
            panel.Children.Add(Paragraph(title, 13));
            var image = new Image { Width = pictures.Length == 1 ? 356 : 172,
                Height = 284, Stretch = Stretch.Uniform };
            AutomationProperties.SetName(image, title);
            var data = await Photo(pic);
            await Decode(image, data, 0);
            var zoom = new ScrollViewer
            {
                Content = image, Height = 300, HorizontalScrollBarVisibility = ScrollBarVisibility.Auto,
                ZoomMode = ZoomMode.Enabled, MinZoomFactor = .3f, MaxZoomFactor = 6f,
            };
            panel.Children.Add(zoom);
            var controls = new StackPanel { Orientation = Orientation.Horizontal, Spacing = 4 };
            controls.Children.Add(Glyph("\uE71F", "Zoom in", () =>
            {
                zoom.ChangeView(null, null, Math.Min(6f, zoom.ZoomFactor * 1.4f));
                return Task.CompletedTask;
            }));
            controls.Children.Add(Glyph("\uE71C", "Zoom out", () =>
            {
                zoom.ChangeView(null, null, Math.Max(.3f, zoom.ZoomFactor / 1.4f));
                return Task.CompletedTask;
            }));
            controls.Children.Add(ActionButton("Attach", "Attach to this draft", async () =>
            {
                await host.Call("upload", new { id, name = "image.png", data });
            }, false));
            panel.Children.Add(controls);
            Place(pair, panel, i);
        }
        pair.MinWidth = 360;
        await host.Show(pictures.Length == 1 ? "Image preview" : "Compare images", pair);
    }

    void RenderMedia()
    {
        string signature = Str(state, "attachmentKey") + "|" + state.GetProperty("pictures").GetRawText();
        if (lastMedia == signature) return;
        lastMedia = signature;
        chips.Children.Clear();
        var attached = ListOf(state, "attachments");
        string attachmentKey = Str(state, "attachmentKey");
        for (int i = 0; i < attached.Length; i++)
        {
            int index = i;
            var name = attached[i].GetString() ?? "Attachment";
            var caption = Label(name, 12);
            caption.MaxWidth = 145;
            if (System.IO.Path.GetExtension(name).ToLowerInvariant() is ".txt" or ".md" or ".json" or ".csv" or ".log")
                chips.Children.Add(ActionButton(caption, "Preview " + name, async () =>
                {
                    var result = await host.Call("document", new { id, index, attachmentKey });
                    await host.Show(name + (Flag(result, "more") ? " · First 64 KiB" : ""),
                        new ScrollViewer { MaxHeight = 410, Content = Paragraph(Str(result, "text"), 13) });
                }, false));
            else chips.Children.Add(caption);
            chips.Children.Add(Glyph("\uE711", "Remove " + name, async () =>
            {
                await host.Call("remove", new { id, index, attachmentKey });
            }));
        }
        var pictures = ListOf(state, "pictures");
        if (pictures.Length > 1)
            chips.Children.Add(ActionButton("Compare", "Compare the last two images",
                () => PictureDialog(pictures[^2..]), false));
        foreach (var picture in pictures.AsEnumerable().Reverse())
        {
            var caption = Str(picture, "title");
            var button = ActionButton(caption, "Review " + caption + " or drag to a draft",
                () => PictureDialog([picture]), false);
            button.MaxWidth = 125;
            button.CanDrag = true;
            button.DragStarting += (_, args) =>
            {
                // Only another local pane can resolve these opaque identifiers.
                args.Data.SetData(PictureTransfer, id + ":" + Str(picture, "key"));
                args.AllowedOperations = DataPackageOperation.Copy;
            };
            chips.Children.Add(button);
            if (chips.Children.Count > attached.Length * 2 + 4) continue;
            _ = LoadThumbnail(button, picture, signature);
        }
        ResizePane();
    }

    async Task LoadThumbnail(Button button, JsonElement picture, string signature)
    {
        try
        {
            string data = await Photo(picture);
            if (signature != lastMedia) return;
            var image = new Image { Height = 44, MaxWidth = 104, Stretch = Stretch.Uniform };
            await Decode(image, data, 220);
            if (signature == lastMedia) button.Content = image;
        }
        catch (Exception)
        {
            // Keep the named button. Selecting it retries the original image
            // and reports any error without interrupting unrelated panes.
        }
    }
}
