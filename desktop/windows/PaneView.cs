using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;
using Microsoft.UI;
using Microsoft.UI.Input;
using Microsoft.UI.Text;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Automation;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Input;
using Microsoft.UI.Xaml.Media;
using Windows.ApplicationModel.DataTransfer;
using Windows.Graphics.Imaging;
using Windows.Storage;
using Windows.Storage.Streams;
using Windows.System;
using Windows.UI.Core;

namespace CodexDeck;

// Each instance belongs to one opaque pane ID for its entire lifetime. In particular
// changing the visual order must never transfer a draft or a review to another agent.
internal sealed partial class PaneView : Grid
{
    const string PictureTransfer = "CodexDeck.Photo.1";
    readonly MainWindow host;
    readonly string id;
    JsonElement state;
    readonly TextBlock number = Label("", 12);
    readonly TextBlock title = Label("", 15, true);
    readonly TextBlock status = Label("", 12, true);
    readonly TextBlock detail = Label("", 12);
    readonly TextBlock location = Label("", 12);
    readonly TextBlock model = Label("", 12);
    readonly TextBlock summary = Label("", 14);
    readonly Grid header = Columns(0, 1, 0, 0, 0);
    readonly Grid footer = Columns(1, 1, 1);
    readonly Grid composer = Columns(0, 0, 1, 0, 0);
    readonly StackPanel chips = new() { Orientation = Orientation.Horizontal, Spacing = 5 };
    readonly ScrollViewer files = new()
    {
        HorizontalScrollBarVisibility = ScrollBarVisibility.Auto,
        VerticalScrollBarVisibility = ScrollBarVisibility.Disabled,
        Visibility = Visibility.Collapsed,
    };
    readonly TextBox editor = new()
    {
        AcceptsReturn = true, TextWrapping = TextWrapping.Wrap, MaxLength = 128000,
        PlaceholderText = "Message…", FontSize = 14, MaxHeight = 110, MinHeight = 34,
        VerticalContentAlignment = VerticalAlignment.Center,
    };
    readonly Button send, stop, mention, attach, project, changeModel, expand, menu;
    readonly MenuFlyoutItem pinAction, teamAction, projectAction;
    readonly DispatcherTimer delay = new() { Interval = TimeSpan.FromMilliseconds(220) };
    readonly SemaphoreSlim serialize = new(1, 1);
    bool initialized, sending, overview, selected, emphasized, waiting, failed, muted;
    string saved = "", lastMedia = "", previousText = "";
    string opening = "";
    string LoadingLabel => opening.Length > 0 ? opening : Str(state, "loading");

    public void SetLoading(string label)
    {
        opening = label;
        Update(state, selected, overview, emphasized);
    }

    public string Draft
    {
        get => editor.Text.ReplaceLineEndings("\n");
        set
        {
            previousText = value.ReplaceLineEndings("\n");
            editor.Text = value;
            editor.SelectionStart = editor.Text.Length;
        }
    }

    public bool IsEditing => sending || Draft.Length != 0 || editor.FocusState != FocusState.Unfocused
        || editingForm || !following;

    public bool IsReading => !mini && !empty && !following;

    public void PlaceIn(Grid parent, int row, int column)
    {
        // Reuse the editor, review controls and transcript when changing layouts.
        // A plain state refresh must never detach any of these controls.
        if (Parent is Grid old && old != parent)
        {
            bool editing = editor.FocusState != FocusState.Unfocused;
            double? position = IsReading ? scroll.VerticalOffset : null;
            old.Children.Remove(this);
            if (editing || position.HasValue)
                DispatcherQueue.TryEnqueue(() =>
                {
                    if (!IsLoaded || Parent != parent) return;
                    if (position.HasValue)
                    {
                        following = false;
                        scroll.ChangeView(null, position.Value, null, true);
                    }
                    if (editing && selected) FocusDraft();
                });
        }
        Grid.SetRow(this, row);
        Grid.SetColumn(this, column);
        if (Parent == null) parent.Children.Add(this);
    }

    public void FocusDraft()
    {
        if (editor.IsEnabled && editor.Visibility == Visibility.Visible)
            editor.Focus(FocusState.Programmatic);
    }

    static string Str(JsonElement element, string name) =>
        element.ValueKind == JsonValueKind.Object && element.TryGetProperty(name, out var field)
        && field.ValueKind == JsonValueKind.String ? field.GetString() ?? "" : "";
    static bool Flag(JsonElement element, string name) =>
        element.ValueKind == JsonValueKind.Object && element.TryGetProperty(name, out var field)
        && field.ValueKind == JsonValueKind.True;
    static JsonElement[] ListOf(JsonElement element, string name) =>
        element.ValueKind == JsonValueKind.Object && element.TryGetProperty(name, out var field)
        && field.ValueKind == JsonValueKind.Array ? field.EnumerateArray().ToArray() : [];
    static Visibility Visible(bool value) => value ? Visibility.Visible : Visibility.Collapsed;
    static TextBlock Label(string text, double size = 14, bool bold = false) => new()
    {
        Text = text, FontSize = size, FontWeight = bold ? FontWeights.SemiBold : FontWeights.Normal,
        TextTrimming = TextTrimming.CharacterEllipsis, VerticalAlignment = VerticalAlignment.Center,
    };
    static TextBlock Paragraph(string text, double size = 14) => new()
    {
        Text = text, TextWrapping = TextWrapping.Wrap, FontSize = size, IsTextSelectionEnabled = true,
    };
    static Grid Columns(params int[] widths)
    {
        var root = new Grid { ColumnSpacing = 5 };
        foreach (var w in widths) root.ColumnDefinitions.Add(new ColumnDefinition
        {
            Width = w == 0 ? GridLength.Auto : new GridLength(w, GridUnitType.Star),
        });
        return root;
    }
    static void Place(Grid grid, FrameworkElement child, int column)
    {
        Grid.SetColumn(child, column);
        grid.Children.Add(child);
    }
    void Row(FrameworkElement control, bool stretch = false)
    {
        Grid.SetRow(control, RowDefinitions.Count);
        RowDefinitions.Add(new RowDefinition
        {
            Height = stretch ? new GridLength(1, GridUnitType.Star) : GridLength.Auto,
        });
        Children.Add(control);
    }
    static void Hint(FrameworkElement element, string hint)
    {
        AutomationProperties.SetName(element, hint);
        ToolTipService.SetToolTip(element, hint);
    }
    async Task TryRun(Func<Task> action)
    {
        try { await action(); }
        catch (Exception e) { host.Report(e.Message); }
    }
    Button ActionButton(object content, string hint, Func<Task> action, bool quiet = true)
    {
        var button = new Button
        {
            Content = content, Padding = new Thickness(7, 4, 7, 4), FontSize = 13,
            MinWidth = 0, MinHeight = 27, VerticalAlignment = VerticalAlignment.Center,
        };
        if (quiet)
        {
            button.Background = new SolidColorBrush(Colors.Transparent);
            button.BorderThickness = new Thickness(0);
        }
        Hint(button, hint);
        button.Click += async (_, _) => await TryRun(action);
        return button;
    }
    Button Glyph(string glyph, string hint, Func<Task> run) =>
        ActionButton(new FontIcon { Glyph = glyph, FontSize = 14 }, hint, run);

    Task Command(string name) => host.Command(name, id);

    public PaneView(MainWindow host, string id)
    {
        this.host = host;
        this.id = id;
        CornerRadius = new CornerRadius(13);
        BorderThickness = new Thickness(1);
        RowSpacing = 4;
        number.Opacity = .66;
        number.FontFamily = new FontFamily("Cascadia Mono, Consolas");
        header.MinHeight = 32;
        Place(header, number, 0);
        Place(header, title, 1);
        Place(header, status, 2);
        expand = Glyph("\uE740", "Toggle focus layout", () => Command("focus"));
        Place(header, expand, 3);
        menu = Glyph("\uE712", "Pane actions", () => Task.CompletedTask);
        var flyout = new MenuFlyout();
        MenuFlyoutItem Add(string label, Func<Task> run)
        {
            var item = new MenuFlyoutItem { Text = label };
            item.Click += async (_, _) => await TryRun(run);
            flyout.Items.Add(item);
            return item;
        }
        Add("Focus pane", () => Command("focus"));
        pinAction = Add("Pin pane", async () =>
        {
            await host.Call("pin", new { id, pinned = !Flag(state, "pinned") });
        });
        Add("Conversation history", History);
        Add("Attach files", () => Command("attach"));
        Add("Add context", () => Command("mention"));
        teamAction = Add("Send to team", () => Send(true));
        Add("Model and reasoning", () => Command("model"));
        projectAction = Add("Choose project", () => Command("project"));
        Add("Resume session", () => Command("session"));
        Add("New chat", () => Command("new"));
        menu.Flyout = flyout;
        Place(header, menu, 4);
        Row(header);
        SetupTranscript();
        Row(reviewScroll);
        Row(viewport, true);
        files.Content = chips;
        Row(files);
        project = ActionButton(location, "Choose project", () => Command("project"));
        changeModel = ActionButton(model, "Model and reasoning", () => Command("model"));
        detail.Opacity = .68;
        detail.HorizontalAlignment = HorizontalAlignment.Right;
        Place(footer, project, 0);
        Place(footer, changeModel, 1);
        Place(footer, detail, 2);
        Row(footer);
        attach = Glyph("\uE723", "Attach files", () => Command("attach"));
        mention = Glyph("\uE910", "Add context", () => Command("mention"));
        stop = Glyph("\uE71A", "Stop this turn", async () =>
        {
            await host.Call("stop", new { id, route = Str(state, "route") });
        });
        send = Glyph("\uE724", "Send message", () => Send(false));
        Place(composer, attach, 0);
        Place(composer, mention, 1);
        Place(composer, editor, 2);
        Place(composer, stop, 3);
        Place(composer, send, 4);
        Row(composer);
        editor.TextChanged += (_, _) =>
        {
            if (!initialized) return;
            var draft = Draft;
            bool mentions = draft.Length == previousText.Length + 1 && draft.EndsWith('@')
                && (draft.Length == 1 || char.IsWhiteSpace(draft[^2])) && draft[..^1] == previousText;
            previousText = draft;
            delay.Stop();
            if (saved == "" || draft == "") _ = TryRun(FlushDraftAsync);
            else delay.Start();
            EnableSend();
            if (mentions) DispatcherQueue.TryEnqueue(async () =>
            {
                if (IsLoaded && editor.FocusState != FocusState.Unfocused && Draft == draft)
                    await TryRun(() => Command("mention"));
            });
        };
        delay.Tick += async (_, _) => await TryRun(FlushDraftAsync);
        editor.LostFocus += async (_, _) =>
        {
            if (initialized && IsLoaded && Draft != saved) await TryRun(FlushDraftAsync);
        };
        editor.PreviewKeyDown += DraftKey;
        editor.GotFocus += (_, _) => host.Select(id);
        Tapped += (_, _) => host.Select(id);
        SizeChanged += (_, _) => ResizePane();
        ActualThemeChanged += (_, _) => Paint();
        Unloaded += (_, _) => delay.Stop();
        AllowDrop = true;
        DragOver += OnDrag;
        Drop += OnDrop;
    }

    static bool Held(VirtualKey key) =>
        (InputKeyboardSource.GetKeyStateForCurrentThread(key) & CoreVirtualKeyStates.Down) != 0;

    async void DraftKey(object sender, KeyRoutedEventArgs args)
    {
        if (args.Key == VirtualKey.V && Held(VirtualKey.Control) && !editor.IsReadOnly)
        {
            try
            {
                var data = Clipboard.GetContent();
                if (!data.Contains(StandardDataFormats.StorageItems) &&
                    !data.Contains(StandardDataFormats.Bitmap)) return;
                args.Handled = true;
                await ImportData(data);
            }
            catch (Exception e) { host.Report(e.Message); }
            return;
        }
        if (args.Key != VirtualKey.Enter || Held(VirtualKey.Shift) || Held(VirtualKey.Menu)) return;
        args.Handled = true;
        if (!send.IsEnabled) return;
        await TryRun(() => Send(Held(VirtualKey.Control) && number.Text == "01"));
    }

    public Task SendTeamAsync() => Send(true);

    public async Task FlushDraftAsync()
    {
        delay.Stop();
        await serialize.WaitAsync();
        try
        {
            var text = Draft;
            if (text == saved) return;
            await host.Call("draft", new { id, text });
            saved = text;
        }
        finally { serialize.Release(); }
    }

    void EnableSend()
    {
        bool editable = LoadingLabel.Length == 0 && !Flag(state, "externalBusy") && Str(state, "reference") == "";
        editor.IsReadOnly = !editable;
        attach.IsEnabled = mention.IsEnabled = editable;
        send.IsEnabled = !sending && editable &&
            (!string.IsNullOrWhiteSpace(Draft) || ListOf(state, "attachments").Length > 0);
        teamAction.IsEnabled = send.IsEnabled && !string.IsNullOrWhiteSpace(Draft);
    }

    async Task Send(bool team)
    {
        if (sending || !send.IsEnabled) return;
        var text = Draft;
        var route = Str(state, "route");
        var attachmentKey = Str(state, "attachmentKey");
        sending = true;
        EnableSend();
        try
        {
            await FlushDraftAsync();
            if (text != Draft) throw new InvalidOperationException("Draft changed. Review it before sending.");
            await host.Call("send", new { id, text, route, attachmentKey, team });
            if (Draft == text) { saved = ""; Draft = ""; }
            else await FlushDraftAsync();
            following = true;
        }
        finally { sending = false; EnableSend(); }
    }

    public void Update(JsonElement pane, bool selected, bool overview, bool emphasized)
    {
        if (Str(pane, "id") != id) return;
        state = pane;
        this.selected = selected;
        this.overview = overview;
        this.emphasized = emphasized;
        if (!initialized)
        {
            Draft = Str(pane, "draft");
            saved = Draft;
            initialized = true;
        }
        int slot = pane.GetProperty("slot").GetInt32();
        number.Text = (slot + 1).ToString("D2");
        string name = Str(pane, "name");
        if (name.Length == 0) name = slot == 0 ? "Lead" : "Codex " + (slot + 1);
        bool pinned = Flag(pane, "pinned");
        title.Text = pinned ? "◆  " + name : name;
        AutomationProperties.SetName(this, name + " · " + Str(pane, "folder"));
        AutomationProperties.SetName(editor, "Message " + name);
        pinAction.Text = pinned ? "Unpin pane" : "Pin pane";
        teamAction.Visibility = Visible(slot == 0);
        string activity = Str(pane, "status");
        waiting = ListOf(pane, "requests").Length > 0;
        failed = activity is "Failed" or "Error";
        muted = Flag(pane, "available");
        status.Text = waiting ? "●  Needs you" :
            LoadingLabel.Length > 0 ? (ListOf(pane, "items").Length > 0 ? LoadingLabel : "") :
            activity == "Done" ? "✓  Done" :
            Flag(pane, "active") ? "●  " + activity : activity;
        menu.IsEnabled = LoadingLabel.Length == 0;
        location.Text = Str(pane, "project") is { Length: > 0 } chosen ? chosen : Str(pane, "folder");
        model.Text = string.Join(" · ", new[] { Str(pane, "model"), Str(pane, "effort") }.Where(s => s != ""));
        detail.Text = Str(pane, "access");
        projectAction.IsEnabled = project.IsEnabled = LoadingLabel.Length == 0 && Str(pane, "thread") == "" && Str(pane, "reference") == "";
        changeModel.IsEnabled = LoadingLabel.Length == 0 && !Flag(pane, "child") && Str(pane, "reference") == "";
        ToolTipService.SetToolTip(project, Str(pane, "cwd"));
        ToolTipService.SetToolTip(changeModel, model.Text);
        ToolTipService.SetToolTip(detail, detail.Text);
        editor.PlaceholderText = LoadingLabel.Length > 0 ? "" : Str(pane, "reference") != "" || Flag(pane, "externalBusy")
            ? "Reply in the original chat" : Flag(pane, "child") ? "Reply via lead…" : "Message " + name + "…";
        stop.Visibility = Visible(Flag(pane, "canStop"));
        EnableSend();
        Paint();
        ResizePane();
        RenderReviews();
        RenderTranscript();
        RenderMedia();
    }

    SolidColorBrush Tint(byte alpha, byte r, byte g, byte b) =>
        new(Windows.UI.Color.FromArgb(alpha, r, g, b));
    bool Dark => ActualTheme != ElementTheme.Light;
    SolidColorBrush Positive => Dark ? Tint(255, 169, 223, 188) : Tint(255, 24, 102, 60);
    SolidColorBrush Warn => Dark ? Tint(255, 255, 203, 129) : Tint(255, 135, 77, 6);
    SolidColorBrush Negative => Dark ? Tint(255, 249, 166, 158) : Tint(255, 153, 39, 39);
    void Paint()
    {
        Background = Dark ? (selected ? Tint(245, 28, 31, 34) : Tint(234, 23, 25, 28))
                          : Tint(muted ? (byte)137 : (byte)222, 255, 255, 255);
        BorderBrush = waiting ? Warn : failed ? Negative : selected ? Positive :
            Dark ? Tint(255, 49, 52, 57) : Tint(255, 209, 212, 215);
        if (waiting || failed || Flag(state, "active"))
            status.Foreground = waiting ? Warn : failed ? Negative : Positive;
        else status.ClearValue(TextBlock.ForegroundProperty);
        status.Opacity = muted ? .65 : 1;
        send.Foreground = Positive;
        stop.Foreground = Negative;
        title.Opacity = muted && !selected ? .72 : 1;
    }

    void ResizePane()
    {
        var width = ActualWidth;
        var height = ActualHeight;
        bool compact = width < 420 || height < 285;
        bool wasCompact = mini;
        bool collapse = overview || height < 163;
        Padding = compact ? new Thickness(9, 4, 9, 8) : new Thickness(14, 8, 14, 12);
        title.FontSize = emphasized && !compact ? 16 : 14;
        number.Visibility = Visible(width >= 265);
        status.MaxWidth = Math.Max(50, width * .36);
        expand.Visibility = Visible(width >= 310);
        bool openingEmpty = LoadingLabel.Length > 0 && ListOf(state, "items").Length == 0 && Draft.Length == 0;
        footer.Visibility = Visible(!collapse && !openingEmpty && height >= (waiting ? 340 : 255) && width > 280);
        composer.Visibility = Visible(!collapse && !openingEmpty);
        mention.Visibility = Visible(width > 315);
        attach.Visibility = Visible(width > 230);
        editor.MaxHeight = Math.Clamp(height * .21, 34, 110);
        reviewScroll.MaxHeight = Math.Max(58, Math.Min(height * .55, height - 120 -
            (chips.Children.Count > 0 ? 60 : 0)));
        reviewScroll.Visibility = Visible(waiting && !collapse);
        files.Visibility = Visible(!collapse && chips.Children.Count > 0);
        ShowSummary(collapse);
        // The initial state may arrive before WinUI measures the grid.
        // Expand from the retained page even if no new events have arrived.
        if (initialized && wasCompact && !collapse) RenderTranscript();
    }

    void OnDrag(object sender, DragEventArgs args)
    {
        if (editor.IsReadOnly) return;
        if (args.DataView.Contains(PictureTransfer) || args.DataView.Contains(StandardDataFormats.StorageItems)
            || args.DataView.Contains(StandardDataFormats.Bitmap)
            || args.DataView.Contains(StandardDataFormats.Text))
        {
            args.AcceptedOperation = DataPackageOperation.Copy;
            args.Handled = true;
        }
    }

    async void OnDrop(object sender, DragEventArgs args)
    {
        if (editor.IsReadOnly) return;
        var deferral = args.GetDeferral();
        args.Handled = true;
        try
        {
            await ImportData(args.DataView);
            host.Select(id);
            FocusDraft();
        }
        catch (Exception e) { host.Report(e.Message); }
        finally { deferral.Complete(); }
    }

    async Task UploadFile(string name, IRandomAccessStream stream)
    {
        if (stream.Size == 0 || stream.Size > 16 * 1024 * 1024)
            throw new InvalidOperationException("Choose files up to 16 MiB.");
        uint length = (uint)stream.Size;
        using var reader = new DataReader(stream.GetInputStreamAt(0));
        if (await reader.LoadAsync(length) != length)
            throw new InvalidOperationException("The file changed. Try attaching it again.");
        var bytes = new byte[length];
        reader.ReadBytes(bytes);
        string data = Convert.ToBase64String(bytes);
        await host.Call("upload", new { id, name, data });
    }

    async Task ImportData(DataPackageView data)
    {
        if (data.Contains(PictureTransfer))
        {
            if (await data.GetDataAsync(PictureTransfer) is not string token || token.Length > 256) return;
            string[] pair = token.Split(':');
            if (pair.Length != 2) return;
            var photo = await PhotoBytes(pair[0], pair[1]);
            await host.Call("upload", new { id, name = "shared.png", data = photo });
        }
        else if (data.Contains(StandardDataFormats.StorageItems))
        {
            var items = await data.GetStorageItemsAsync();
            if (items.Count + ListOf(state, "attachments").Length > 8 || items.Any(i => i is not StorageFile))
                throw new InvalidOperationException("Choose up to eight files per draft.");
            foreach (var file in items.Cast<StorageFile>())
            {
                using var stream = await file.OpenReadAsync();
                await UploadFile(file.Name, stream);
            }
        }
        else if (data.Contains(StandardDataFormats.Bitmap))
        {
            var bitmap = await data.GetBitmapAsync();
            using var stream = await bitmap.OpenReadAsync();
            var decoder = await BitmapDecoder.CreateAsync(stream);
            if ((ulong)decoder.PixelWidth * decoder.PixelHeight > 20000000)
                throw new InvalidOperationException("Choose an image up to 20 megapixels.");
            using var png = new InMemoryRandomAccessStream();
            var encoder = await BitmapEncoder.CreateAsync(BitmapEncoder.PngEncoderId, png);
            using var pixels = await decoder.GetSoftwareBitmapAsync(BitmapPixelFormat.Bgra8, BitmapAlphaMode.Premultiplied);
            encoder.SetSoftwareBitmap(pixels);
            await encoder.FlushAsync();
            await UploadFile("screenshot.png", png);
        }
        else if (data.Contains(StandardDataFormats.Text))
        {
            var text = await data.GetTextAsync();
            if (Draft.Length + text.Length > 127998) throw new InvalidOperationException("That excerpt is too long.");
            Draft = Draft.Length == 0 ? text : Draft + "\n\n" + text;
        }
    }
}
