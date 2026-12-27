using System.Text.Json;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Automation;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Controls.Primitives;
using Microsoft.UI.Xaml.Input;
using Microsoft.UI.Xaml.Media;
using Microsoft.UI.Xaml.Media.Imaging;
using Windows.Storage.Pickers;
using Windows.System;
using Windows.Graphics;

namespace CodexDeck;

internal sealed class MainWindow : Window
{
    static readonly string[] Modes = ["adaptive", "equal", "focus", "overview"];
    readonly DeckService service = new();
    readonly Dictionary<string, PaneView> views = new();
    readonly List<string> timeline = [];
    readonly Dictionary<string, string> previous = [];
    readonly Dictionary<string, ToggleButton> modes = [];
    readonly Grid root = new() { Padding = new Thickness(14, 4, 14, 5), RowSpacing = 8 };
    readonly Grid board = new() { RowSpacing = 10, ColumnSpacing = 10 };
    readonly ScrollViewer surface = new() { HorizontalScrollBarVisibility = ScrollBarVisibility.Disabled };
    readonly Grid sideStack = new() { RowSpacing = 10 };
    readonly ScrollViewer sidebar = new()
    {
        HorizontalScrollBarVisibility = ScrollBarVisibility.Disabled,
        VerticalScrollBarVisibility = ScrollBarVisibility.Auto,
        IsVerticalScrollChainingEnabled = false,
        Visibility = Visibility.Collapsed
    };
    readonly TextBlock info = new() { Text = "Connecting…", FontSize = 12, VerticalAlignment = VerticalAlignment.Center,
        TextTrimming = TextTrimming.CharacterEllipsis };
    readonly TextBlock startup = new() { Text = "Loading sessions…", FontSize = 16,
        HorizontalAlignment = HorizontalAlignment.Center, VerticalAlignment = VerticalAlignment.Center,
        TextWrapping = TextWrapping.Wrap };
    readonly Button workspace = new() { Content = "Workspace", MaxWidth = 180 };
    readonly ToggleButton locked = new() { Content = Icon("\uE785"), Padding = new Thickness(10, 8, 10, 8) };
    readonly DispatcherTimer timer = new() { Interval = TimeSpan.FromMilliseconds(600) };
    JsonElement state;
    JsonElement[] panes = [];
    string? version;
    string selected = "", mode = "adaptive", previousMode = "adaptive", layoutKey = "", lastNotice = "";
    string lastSelected = "", lastEmphasis = "";
    string message = "";
    DateTime until;
    bool dialog, exiting, flash;
    Task polling = Task.CompletedTask;
    double[] widths = [], heights = [];
    static string Text(JsonElement x, string key) => x.ValueKind == JsonValueKind.Object &&
        x.TryGetProperty(key, out var y) && y.ValueKind == JsonValueKind.String ? y.GetString() ?? "" : "";
    static string Id(JsonElement x) => Text(x, "id");
    static bool Flag(JsonElement x, string key) => x.ValueKind == JsonValueKind.Object &&
        x.TryGetProperty(key, out var y) && y.ValueKind == JsonValueKind.True;
    static bool Waiting(JsonElement x) => x.GetProperty("requests").GetArrayLength() > 0;
    static string Name(JsonElement x) => $"{x.GetProperty("slot").GetInt32()+1:00}   {Text(x,"name")}";
    static FontIcon Icon(string glyph) => new() { Glyph = glyph, FontSize = 14 };
    static StackPanel Line() => new() { Orientation = Orientation.Horizontal, Spacing = 6, VerticalAlignment = VerticalAlignment.Center };
    static Button ButtonFor(string caption, Action run)
    {
        var button = new Button { Content = caption, Padding = new Thickness(10, 5, 10, 6) };
        button.Click += (_, _) => run();
        return button;
    }
    static void Place(Grid grid, FrameworkElement element, int col = 0, int row = 0)
    {
        Grid.SetRow(element, row);
        Grid.SetColumn(element, col);
        grid.Children.Add(element);
    }
    static void Shortcut(UIElement target, VirtualKey key, Action run, VirtualKeyModifiers modifier = VirtualKeyModifiers.Control)
    {
        var shortcut = new KeyboardAccelerator { Key = key, Modifiers = modifier };
        shortcut.Invoked += (_, e) => { e.Handled = true; run(); };
        target.KeyboardAccelerators.Add(shortcut);
    }

    public MainWindow()
    {
        Title = "Codex Deck";
        var iconPath = Path.Combine(AppContext.BaseDirectory, "deck.ico");
        if (File.Exists(iconPath)) AppWindow.SetIcon(iconPath);
        Content = root;
        if (Microsoft.UI.Composition.SystemBackdrops.MicaController.IsSupported())
            SystemBackdrop = new MicaBackdrop();
        var work = Microsoft.UI.Windowing.DisplayArea.GetFromWindowId(AppWindow.Id,
            Microsoft.UI.Windowing.DisplayAreaFallback.Primary).WorkArea;
        AppWindow.Resize(new SizeInt32(Math.Min(work.Width, 1460), Math.Min(work.Height, 960)));
        AppWindow.Move(new PointInt32(work.X + (work.Width-AppWindow.Size.Width)/2, work.Y + (work.Height-AppWindow.Size.Height)/2));
        root.RowDefinitions.Add(new() { Height = GridLength.Auto });
        root.RowDefinitions.Add(new() { Height = new(1, GridUnitType.Star) });
        root.RowDefinitions.Add(new() { Height = GridLength.Auto });
        var header = new Grid { ColumnSpacing = 12 };
        header.ColumnDefinitions.Add(new());
        header.ColumnDefinitions.Add(new() { Width = GridLength.Auto });
        header.ColumnDefinitions.Add(new() { Width = GridLength.Auto });
        var brand = Line();
        var mark = new BitmapImage();
        using (var stream = File.OpenRead(Path.Combine(AppContext.BaseDirectory, "deck.png")).AsRandomAccessStream())
            mark.SetSource(stream);
        brand.Children.Add(new Image
        {
            Source = mark,
            Width = 28, Height = 28, VerticalAlignment = VerticalAlignment.Center
        });
        brand.Children.Add(new TextBlock { Text = "Codex Deck", FontSize = 17, FontWeight = Microsoft.UI.Text.FontWeights.SemiBold,
            VerticalAlignment = VerticalAlignment.Center, Margin = new Thickness(2, 0, 10, 0) });
        workspace.Click += (_, _) => Run("workspaces");
        brand.Children.Add(workspace);
        Place(header, brand);
        var layouts = Line();
        foreach (string layout in Modes)
        {
            var b = new ToggleButton { Content = char.ToUpperInvariant(layout[0]) + layout[1..] };
            b.Click += (_, _) => Layout(layout);
            layouts.Children.Add(b);
            modes[layout] = b;
        }
        ToolTipService.SetToolTip(locked, "Lock pane sizes");
        AutomationProperties.SetName(locked, "Lock pane sizes");
        locked.Click += (_, _) =>
        {
            if (locked.IsChecked == true) SnapshotSizes();
            else ResetSizes();
            ArrangeBoard();
        };
        layouts.Children.Add(locked);
        Place(header, layouts, 1);
        var commands = ButtonFor("Commands   Ctrl+K", () => Run("commands"));
        Place(header, commands, 2);
        Place(root, header);
        AutomationProperties.SetName(surface, "Agent grid");
        AutomationProperties.SetName(sidebar, "Side agents");
        sidebar.Content = sideStack;
        Place(board, sidebar, 1);
        surface.Content = board;
        surface.SizeChanged += (_, _) => ArrangeBoard();
        Place(root, surface, 0, 1);
        Place(root, startup, 0, 1);
        var footer = new Grid();
        footer.ColumnDefinitions.Add(new());
        footer.ColumnDefinitions.Add(new() { Width = GridLength.Auto });
        Place(footer, info);
        var tools = Line();
        tools.Children.Add(ButtonFor("Requests", Next));
        tools.Children.Add(ButtonFor("Activity", () => Run("activity")));
        tools.Children.Add(ButtonFor("Usage", () => Run("usage")));
        Place(footer, tools, 1);
        Place(root, footer, 0, 2);
        root.SizeChanged += (_, _) =>
        {
            workspace.Visibility = root.ActualWidth > 915 ? Visibility.Visible : Visibility.Collapsed;
            layouts.Visibility = root.ActualWidth > 710 ? Visibility.Visible : Visibility.Collapsed;
            brand.Visibility = root.ActualWidth > 335 ? Visibility.Visible : Visibility.Collapsed;
            ArrangeBoard();
        };
        Shortcut(root, VirtualKey.K, () => Run("commands"));
        Shortcut(root, VirtualKey.B, Next);
        Shortcut(root, VirtualKey.F4, () => Layout(Modes[(Array.IndexOf(Modes, mode)+1)%4]), VirtualKeyModifiers.None);
        for (int i=0; i<9; i++)
        {
            int index = i;
            Shortcut(root, (VirtualKey)((int)VirtualKey.Number1+i), () =>
            {
                if (index < panes.Length) Jump(Id(panes[index]));
            }, VirtualKeyModifiers.Menu);
        }
        AppWindow.Closing += async (_, args) =>
        {
            if (exiting || !panes.Any(p => Waiting(p) || Flag(p,"canStop") || views[Id(p)].Draft.Length>0
                    || p.GetProperty("attachments").GetArrayLength()>0)) return;
            args.Cancel = true;
            if (dialog) return;
            if (await Confirm("Close Codex Deck?", "There is active work or unsaved content. Closing disconnects this window and discards unsaved drafts.", "Close Deck"))
            {
                exiting = true;
                Close();
            }
        };
        Closed += (_, _) => { exiting = true; timer.Stop(); service.Dispose(); };
        timer.Tick += async (_, _) => await Poll();
        root.Loaded += async (_, _) =>
        {
            try { service.Start(); timer.Start(); await Poll(); }
            catch (Exception e) { startup.Text = e.Message; Report(e.Message); }
        };
    }

    public void Report(string text)
    {
        message = text;
        until = DateTime.Now.AddSeconds(7);
        info.Text = text;
        ToolTipService.SetToolTip(info, text);
    }

    void Summary()
    {
        if (DateTime.Now < until || panes.Length==0) return;
        int requests = panes.Sum(p=>p.GetProperty("requests").GetArrayLength());
        info.Text = (Flag(state,"online") ? "Connected" : Text(state,"status")) +
            (requests == 0 ? "" : $"   ·   {requests} waiting") +
            $"   ·   {panes.Count(p=>Flag(p,"active") && !Waiting(p))} active   ·   {panes.Length} panes";
        ToolTipService.SetToolTip(info, info.Text);
    }

    public Task<JsonElement> Call(string action, object fields) => service.Call(action, fields);

    async Task Poll(bool afterChange = false)
    {
        // A timer poll can be queued ahead of a user action on the stdio pipe.
        // Wait for fresh state before clearing the action's loading indicator.
        if (!polling.IsCompleted && !afterChange) return;
        while (!polling.IsCompleted) await polling;
        if (exiting) return;
        polling = FetchState();
        await polling;
    }

    async Task FetchState()
    {
        try
        {
            var next = await Call("state", new { version });
            if (exiting) return;
            if (next.ValueKind == JsonValueKind.Null) { Summary(); return; }
            if (version == null) mode = Text(next, "layout");
            state = next;
            panes = next.GetProperty("panes").EnumerateArray().ToArray();
            startup.Visibility = Visibility.Collapsed;
            workspace.Content = Text(state, "workspace") is { Length: > 0 } name ? name : "Workspace";
            foreach (var key in views.Keys.Where(k=>!panes.Any(p=>Id(p)==k)).ToList())
            {
                if (views[key].Parent is Grid parent) parent.Children.Remove(views[key]);
                views.Remove(key);
                previous.Remove(key);
            }
            if (!panes.Any(p=>Id(p)==selected)) selected = Id(panes[0]);
            foreach (var p in panes)
            {
                string id = Id(p);
                if (!views.ContainsKey(id))
                {
                    views[id] = new PaneView(this, id);
                }
                string status = Waiting(p) ? "Needs you" : Text(p,"status");
                if (previous.GetValueOrDefault(id) != status)
                {
                    if (flash && Waiting(p) && previous.ContainsKey(id)) NotifyWindow();
                    timeline.Insert(0, $"{DateTime.Now:t}    {Name(p)}    ·    {status}");
                    if (timeline.Count > 200) timeline.RemoveAt(200);
                    previous[id] = status;
                }
            }
            if (Text(state,"notice") != lastNotice && (lastNotice=Text(state,"notice")).Length>0) Report(lastNotice);
            ArrangeBoard(true);
            Summary();
            version = Text(next, "version");
        }
        catch (Exception e)
        {
            if (!exiting)
            {
                if (panes.Length == 0) startup.Text = e.Message;
                Report(e.Message);
            }
        }
    }

    [System.Runtime.InteropServices.DllImport("user32.dll")]
    static extern bool FlashWindow(IntPtr hwnd, bool invert);
    void NotifyWindow() => FlashWindow(WinRT.Interop.WindowNative.GetWindowHandle(this), true);

    void Layout(string value)
    {
        if (mode != value) { previousMode = mode; mode = value; ResetSizes(); }
        ArrangeBoard(true);
    }

    public void Select(string id)
    {
        if (views.ContainsKey(id) && selected != id) { selected = id; ArrangeBoard(true); }
    }
    void Jump(string id)
    {
        if (!views.ContainsKey(id)) return;
        Select(id);
        if (mode == "overview") Layout("adaptive");
        views[id].StartBringIntoView();
        views[id].FocusDraft();
    }
    void Next()
    {
        if (panes.Length == 0) return;
        int start = Array.FindIndex(panes,p=>Id(p)==selected);
        for (int i=1; i<=panes.Length; i++)
        {
            var p = panes[(start+i)%panes.Length];
            if (Waiting(p)) { Jump(Id(p)); return; }
        }
        Report("No pending requests.");
    }

    void ResetSizes()
    {
        widths = heights = [];
        locked.IsChecked = false;
        layoutKey = "";
    }
    void SnapshotSizes()
    {
        widths = board.ColumnDefinitions.Select(d=>Math.Max(1,d.ActualWidth)).ToArray();
        heights = board.RowDefinitions.Select(d=>Math.Max(1,d.ActualHeight)).ToArray();
    }
    void Divider(bool vertical, int index, int span)
    {
        var grip = new Thumb
        {
            Opacity = 0.01, Margin = vertical ? new Thickness(0,0,-10,0) : new Thickness(0,0,0,-10),
            HorizontalAlignment = vertical ? HorizontalAlignment.Right : HorizontalAlignment.Stretch,
            VerticalAlignment = vertical ? VerticalAlignment.Stretch : VerticalAlignment.Bottom,
            Width = vertical ? 10 : double.NaN, Height = vertical ? double.NaN : 10
        };
        AutomationProperties.SetName(grip, vertical ? "Resize columns" : "Resize rows");
        grip.PointerEntered += (_,_)=>grip.Opacity=.32;
        grip.PointerExited += (_,_)=>grip.Opacity=.01;
        grip.DoubleTapped += (_,_)=>{ResetSizes(); ArrangeBoard();};
        grip.DragStarted += (_,_)=>{SnapshotSizes(); locked.IsChecked=true;};
        grip.DragDelta += (_,e)=>
        {
            var sizes = vertical ? widths : heights;
            if (sizes.Length<=index+1) return;
            var min = vertical ? 250 : 144;
            double delta = vertical ? e.HorizontalChange : e.VerticalChange;
            if (sizes[index]+sizes[index+1]<=2*min) return;
            delta=Math.Clamp(delta,min-sizes[index],sizes[index+1]-min);
            sizes[index]+=delta; sizes[index+1]-=delta;
            for(int i=0;i<sizes.Length;i++)
                if(vertical) board.ColumnDefinitions[i].Width = new(sizes[i],GridUnitType.Star);
                else board.RowDefinitions[i].Height = new(sizes[i],GridUnitType.Star);
        };
        if (vertical) Grid.SetRowSpan(grip,span);
        else Grid.SetColumnSpan(grip,span);
        Place(board,grip,vertical?index:0,vertical?0:index);
    }

    void ArrangeBoard(bool update=false)
    {
        if (panes.Length == 0) return;
        foreach(var entry in modes) entry.Value.IsChecked = entry.Key==mode;
        var order = panes.OrderByDescending(p=>Flag(p,"pinned")).ToArray();
        int count = order.Length;
        bool wide = root.ActualWidth>=670, overview = mode=="overview";
        bool focus = wide && mode=="focus" && count>1;
        string emphasize = selected;
        if (mode=="adaptive" && selected==lastSelected && views.ContainsKey(lastEmphasis)
            && views.Values.Any(view=>view.IsReading))
            emphasize = lastEmphasis;
        else if (mode=="adaptive" && locked.IsChecked!=true && !dialog && !views[selected].IsEditing)
        {
            var urgent = order.FirstOrDefault(Waiting);
            if (urgent.ValueKind == JsonValueKind.Undefined) urgent = order.FirstOrDefault(p=>Text(p,"status") is "Failed" or "Error");
            if (urgent.ValueKind!=JsonValueKind.Undefined) emphasize = Id(urgent);
        }
        lastSelected = selected;
        lastEmphasis = mode=="adaptive" ? emphasize : "";
        if (focus) order = order.OrderByDescending(p=>Id(p)==selected).ToArray();
        int cols = focus ? 2 : !wide ? 1 : Math.Min(root.ActualWidth>=1030?3:2, (int)Math.Ceiling(Math.Sqrt(count)));
        // In Focus the board is exactly one viewport high. Only the side column
        // owns a longer list, so moving it can never move the lead's editor.
        int rows = focus ? 1 : (count+cols-1)/cols;
        int priority = Array.FindIndex(order,p=>Id(p)==emphasize);
        var key = $"{mode}:{rows}:{cols}:{priority}:{focus}:" + string.Join(",",order.Select(Id));
        if (layoutKey!=key)
        {
            layoutKey=key;
            foreach(var grip in board.Children.OfType<Thumb>().ToList()) board.Children.Remove(grip);
            board.ColumnDefinitions.Clear(); board.RowDefinitions.Clear();
            surface.VerticalScrollMode = focus ? ScrollMode.Disabled : ScrollMode.Auto;
            surface.VerticalScrollBarVisibility = focus ? ScrollBarVisibility.Disabled : ScrollBarVisibility.Auto;
            sidebar.Visibility = focus ? Visibility.Visible : Visibility.Collapsed;
            sideStack.RowDefinitions.Clear();
            if (focus)
                for (int i=1; i<count; i++) sideStack.RowDefinitions.Add(new RowDefinition());
            bool manual = locked.IsChecked==true;
            for(int col=0;col<cols;col++)
            {
                double weight = manual && widths.Length==cols ? widths[col] : focus ? (col==0?2.2:1) :
                    mode=="adaptive" && col==priority%cols ? 1.42 : 1;
                board.ColumnDefinitions.Add(new() {Width=new(weight,GridUnitType.Star), MinWidth=wide?260:0});
            }
            for(int row=0;row<rows;row++)
            {
                double weight = manual && heights.Length==rows ? heights[row] :
                    mode=="adaptive" && row==priority/cols ? 1.36 : 1;
                board.RowDefinitions.Add(new() {Height=new(weight,GridUnitType.Star), MinHeight=focus?0:overview?100:200});
            }
            for(int i=0;i<count;i++)
            {
                var v=views[Id(order[i])];
                bool side = focus && i>0;
                v.PlaceIn(side ? sideStack : board, side ? i-1 : i/cols, side ? 0 : i%cols);
            }
            for(int i=0;i<cols-1;i++) Divider(true,i,rows);
            if(!focus) for(int i=0;i<rows-1;i++) Divider(false,i,cols);
            update=true;
        }
        board.Height = focus ? surface.ActualHeight :
            Math.Max((overview ? 112 : wide ? 230 : 330)*rows, surface.ActualHeight);
        if (focus)
            sideStack.Height = Math.Max(surface.ActualHeight, 200*(count-1) + sideStack.RowSpacing*(count-2));
        if (update) foreach(var p in panes)
            views[Id(p)].Update(p,Id(p)==selected,overview,Id(p)==emphasize && mode is "focus" or "adaptive");
    }
    async Task<ContentDialogResult> Dialog(string title, FrameworkElement body, string primary = "", string close = "Close")
    {
        if (dialog) return ContentDialogResult.None;
        dialog = true;
        try
        {
            var view = new ContentDialog { XamlRoot = root.XamlRoot, Title = title, Content = body,
                PrimaryButtonText = primary, CloseButtonText = close };
            return await view.ShowAsync();
        }
        finally { dialog = false; }
    }

    public async Task Show(string title, FrameworkElement content) => await Dialog(title, content);
    static FrameworkElement Reading(string text) => new ScrollViewer
    {
        MaxHeight = 420, Content = new TextBlock { Text = text, TextWrapping = TextWrapping.Wrap,
            IsTextSelectionEnabled = true, FontSize = 14 }
    };
    async Task<bool> Confirm(string title,string body,string accept) =>
        await Dialog(title,Reading(body),accept,"Cancel")==ContentDialogResult.Primary;

    sealed record Choice(string Label,string Value,string Detail = "")
    {
        public override string ToString()=>Label;
    }

    Task<Choice?> Choose(string title, IEnumerable<Choice> source) =>
        Choose(title, "", () => Task.FromResult(source));

    async Task<Choice?> Choose(string title, string loading, Func<Task<IEnumerable<Choice>>> fetch)
    {
        if (dialog) return null;
        dialog = true;
        try
        {
            Choice[]? options = null;
            var search = new TextBox { PlaceholderText = "Search", MaxLength = 200 };
            var list = new ListView { Height = Math.Min(360, Math.Max(100, root.ActualHeight-310)),
                SelectionMode = ListViewSelectionMode.Single, IsItemClickEnabled = true };
            var hint = new TextBlock { Text = loading, TextWrapping = TextWrapping.Wrap,
                HorizontalAlignment = HorizontalAlignment.Center, VerticalAlignment = VerticalAlignment.Center };
            var box = new StackPanel { Spacing = 8, Children = { search, new Grid { Children = { list, hint } } } };
            var picker = new ContentDialog { XamlRoot = root.XamlRoot, Title = title, Content = box, CloseButtonText = "Cancel" };
            Choice? picked = null;
            bool closed = false;
            void Filter()
            {
                if (options == null) return;
                var terms = search.Text.Split(' ',StringSplitOptions.RemoveEmptyEntries);
                list.ItemsSource = options.Where(v=>terms.All(t=>v.Label.Contains(t,StringComparison.OrdinalIgnoreCase)
                    || v.Detail.Contains(t,StringComparison.OrdinalIgnoreCase))).Take(150).ToList();
                hint.Text = options.Length == 0 ? "No entries available." : "No matches.";
                hint.Visibility = list.Items.Count == 0 ? Visibility.Visible : Visibility.Collapsed;
                list.SelectedIndex = list.Items.Count == 0 ? -1 : 0;
            }
            search.TextChanged += (_,_)=>Filter();
            picker.Opened += async (_,_) =>
            {
                search.Focus(FocusState.Programmatic);
                try
                {
                    var entries = await fetch();
                    if (closed || exiting) return;
                    options = entries.ToArray();
                    Filter();
                }
                catch (Exception error) { if (!closed && !exiting) hint.Text = error.Message; }
            };
            picker.Closed += (_,_) => closed = true;
            list.ItemClick += (_,e)=>{picked=(Choice)e.ClickedItem;picker.Hide();};
            search.KeyDown += (_,e)=>
            {
                if (e.Key is VirtualKey.Up or VirtualKey.Down && list.Items.Count>0)
                {
                    list.SelectedIndex=Math.Clamp(list.SelectedIndex+(e.Key==VirtualKey.Up?-1:1),0,list.Items.Count-1);
                    list.ScrollIntoView(list.SelectedItem); e.Handled=true;
                }
                else if (e.Key==VirtualKey.Enter && list.SelectedItem is Choice item)
                {
                    e.Handled=true; picked=item; picker.Hide();
                }
            };
            await picker.ShowAsync();
            return picked;
        }
        finally { dialog = false; }
    }

    async void Run(string name)
    {
        if (!dialog) await Command(name, selected);
    }

    IEnumerable<Choice> Choices(bool sharing)
    {
        if (!sharing)
        {
            yield return new("Choose project", "project");
            yield return new("Resume session or ChatGPT copy", "session");
            yield return new("Model and reasoning", "model");
            yield return new("New conversation", "new");
            yield return new("Add context to draft   @", "mention");
            yield return new("Attach files", "attach");
            yield return new("Workspaces", "workspaces");
            yield return new("Next request   Ctrl+B", "next");
            yield return new("Activity", "activity");
            yield return new("Token usage", "usage");
            yield return new(flash?"Disable taskbar alerts":"Enable taskbar alerts", "alerts");
            yield return new("Reconnect", "reconnect");
            yield return new("Reset pane sizes", "reset");
            foreach(var layout in Modes) yield return new("Layout   ·   " + layout,layout);
        }
        foreach(var p in panes)
        {
            string id = Id(p);
            if (!sharing) yield return new($"{Name(p)}    ·    {Text(p,"folder")}", "jump:"+id,Text(p,"cwd"));
            foreach (var item in p.GetProperty("items").EnumerateArray().Reverse())
            {
                string text = Text(item,"text");
                if (text.Length==0) continue;
                string preview = text[..Math.Min(80,text.Length)].Replace('\n',' ');
                yield return new($"{Name(p)}   ·   {Text(item,"label")}   {preview}","item:"+id,
                    $"@{Text(p,"name")}   ·   {Text(item,"label")}\n{text}");
            }
        }
    }

    async Task Context(string id,string text)
    {
        if(text.Length>12000) text=text[..11980]+"\n… [excerpt]";
        if(!views.TryGetValue(id,out var target)) return;
        string original=target.Draft;
        if (!await Confirm($"Add context to {Name(panes.First(p=>Id(p)==id))}?",text,"Add to draft")) return;
        if(!views.ContainsKey(id) || original!=target.Draft) throw new InvalidOperationException("The draft changed. Select the excerpt again.");
        if(original.EndsWith('@') && (original.Length==1 || char.IsWhiteSpace(original[^2]))) original=original[..^1];
        var result = original.TrimEnd() + (original.Trim().Length>0?"\n\n":"") + text;
        if(result.Length>128000) throw new InvalidOperationException("This excerpt is too long for the draft.");
        target.Draft=result;
        Jump(id);
    }

    public async Task Command(string name, string id)
    {
        try
        {
            if(!views.TryGetValue(id,out var pane)) { Report("Waiting for the Deck engine…"); return; }
            if(name is "commands" or "mention")
            {
                var choice=await Choose(name=="commands"?"Commands and conversations":"Add context",Choices(name=="mention"));
                if (choice==null) return;
                if (choice.Value.StartsWith("jump:")) { Jump(choice.Value[5..]); return; }
                if (choice.Value.StartsWith("item:"))
                {
                    if(name=="mention") await Context(id,choice.Detail);
                    else if(await Confirm("Conversation excerpt",choice.Detail,"Go to pane")) Jump(choice.Value[5..]);
                    return;
                }
                if (Modes.Contains(choice.Value)) {Layout(choice.Value);return;}
                await Command(choice.Value,id);
                return;
            }
            switch (name)
            {
                case "next": Next(); break;
                case "reset": ResetSizes(); ArrangeBoard(true); break;
                case "alerts": flash=!flash; Report(flash?"Taskbar alerts enabled for this window.":"Alerts off."); break;
                case "focus":
                    Select(id);
                    Layout(mode=="focus"?previousMode:"focus");
                    break;
                case "team": await pane.SendTeamAsync(); break;
                case "activity": await Show("Activity",Reading(string.Join("\n\n",timeline))); break;
                case "usage":
                    await Show("Reported token usage",Reading(string.Join("\n\n",panes.Select(p=>
                    {
                        var usage=p.GetProperty("usage");
                        if(usage.ValueKind!=JsonValueKind.Object) return Name(p)+"    ·    No report yet";
                        return Name(p)+"\n"+string.Join("    ",usage.EnumerateObject().Where(k=>k.Value.ValueKind==JsonValueKind.Number)
                            .Select(k=>$"{k.Name} {k.Value.GetInt64():N0}"));
                    }))));
                    break;
                case "workspaces": await Workspaces(); break;
                case "attach":
                    var files = new FileOpenPicker();
                    WinRT.Interop.InitializeWithWindow.Initialize(files,WinRT.Interop.WindowNative.GetWindowHandle(this));
                    files.FileTypeFilter.Add("*");
                    foreach(var file in (await files.PickMultipleFilesAsync()).Take(8))
                    {
                        var properties=await file.GetBasicPropertiesAsync();
                        if(properties.Size is 0 or > 16777216) throw new InvalidOperationException("Select files up to 16 MiB.");
                        var buffer=await Windows.Storage.FileIO.ReadBufferAsync(file);
                        var bytes=new byte[buffer.Length];
                        using var reader=Windows.Storage.Streams.DataReader.FromBuffer(buffer);
                        reader.ReadBytes(bytes);
                        await Call("upload",new {id,name=file.Name,data=Convert.ToBase64String(bytes)});
                    }
                    break;
                case "model":
                    var models=state.GetProperty("models").EnumerateArray().SelectMany(m=>
                        m.GetProperty("levels").EnumerateArray().Select(e=>new Choice(Text(m,"name")+"    ·    "+e.GetString(),
                            Text(m,"name"),e.GetString()??"")));
                    var model=await Choose("Model and reasoning",models);
                    if(model!=null) await Call("model",new {id,model=model.Value,effort=model.Detail});
                    break;
                case "session": case "project":
                    var entry=await Choose(name=="project"?"Choose project":"Resume a conversation",
                        name=="project"?"Loading projects…":"Loading sessions…", async () =>
                        {
                            var catalog = await Call(name+"s",new {});
                            return catalog.EnumerateArray().Select(p=>new Choice(
                                Text(p,"title")+"    ·    "+Text(p,"folder"),Text(p,"key")));
                        });
                    if (entry==null) return;
                    pane.SetLoading(name=="project"?"Loading project…":"Loading conversation…");
                    try
                    {
                        await pane.FlushDraftAsync();
                        await Call(name,new {id,key=entry.Value});
                        await Poll(afterChange: true);
                    }
                    finally { if (!exiting && views.ContainsKey(id)) pane.SetLoading(""); }
                    return;
                case "new":
                    if (await Confirm("Start a new conversation?","Replace this pane. The original conversation stays in history.","Start new"))
                    {
                        await pane.FlushDraftAsync();
                        await Call("new",new {id});
                    }
                    break;
                case "reconnect": await Call("reconnect",new {}); break;
            }
            await Poll();
        }
        catch(Exception e) { if(!exiting) Report(e.Message); }
    }

    async Task Workspaces()
    {
        JsonElement saved = default;
        var choice=await Choose("Workspaces","Loading workspaces…",async () =>
        {
            saved = await Call("workspaces",new {});
            var options = new List<Choice> { new("Save this workspace…","save") };
            foreach(var entry in saved.EnumerateArray())
            {
                var label=entry.GetString()!;
                options.Add(new("Open    ·    "+label,"load",label));
                options.Add(new("Forget    ·    "+label,"forget",label));
            }
            return options;
        });
        if(choice==null) return;
        string name=choice.Detail;
        if(choice.Value=="forget")
        {
            if(await Confirm("Forget workspace?",name,"Forget")) await Call("forget",new {name});
            return;
        }
        if(choice.Value=="save")
        {
            var title=new TextBox{Header="Workspace name",Text=Text(state,"workspace"),MaxLength=80};
            var include=new CheckBox{Content="Include text drafts in plain text on this computer"};
            if(await Dialog("Save workspace",new StackPanel{Spacing=10,Children={title,include}},"Save","Cancel")!=ContentDialogResult.Primary) return;
            name=title.Text.Trim();
            if(saved.EnumerateArray().Any(x=>x.GetString()==name) && !await Confirm("Replace saved workspace?",name,"Replace"))return;
            var drafts=views.ToDictionary(k=>k.Key,v=>include.IsChecked==true?v.Value.Draft:"");
            await Call("save",new {name,slot=Array.FindIndex(panes,p=>Id(p)==selected),layout=mode,
                sizes=new {x=widths,y=heights,locked=locked.IsChecked==true},drafts});
            Report("Saved "+name);
        }
        else
        {
            var previousViews = views.Values.ToArray();
            foreach (var view in previousViews) view.SetLoading("Loading workspace…");
            try
            {
                foreach(var v in previousViews) await v.FlushDraftAsync();
                var restored=await Call("load",new {name});
                await ApplyWorkspace(restored);
            }
            finally
            {
                if (!exiting)
                    foreach (var view in previousViews.Where(views.ContainsValue)) view.SetLoading("");
            }
        }
    }

    async Task ApplyWorkspace(JsonElement restored)
    {
        var sizes=restored.GetProperty("sizes");
        static double[] Sizes(JsonElement value,string field) =>
            value.TryGetProperty(field,out var a) && a.ValueKind==JsonValueKind.Array
            && a.GetArrayLength()<=20 && a.EnumerateArray().All(n=>n.ValueKind==JsonValueKind.Number && n.GetDouble() is >0 and <100000)
                ? a.EnumerateArray().Select(n=>n.GetDouble()).ToArray():[];
        ResetSizes();
        widths=Sizes(sizes,"x"); heights=Sizes(sizes,"y");
        locked.IsChecked=Flag(sizes,"locked");
        mode=Text(restored,"layout");
        int slot=restored.GetProperty("slot").GetInt32();
        version=null;
        await Poll(afterChange: true);
        if(slot>=0 && slot<panes.Length) Select(Id(panes[slot]));
    }
}
