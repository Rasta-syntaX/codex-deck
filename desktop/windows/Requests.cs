using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json;
using System.Threading.Tasks;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Automation;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Media;

namespace CodexDeck;

internal sealed partial class PaneView
{
    readonly StackPanel reviews = new() { Spacing = 8 };
    readonly ScrollViewer reviewScroll = new()
    {
        HorizontalScrollBarVisibility = ScrollBarVisibility.Disabled,
        VerticalScrollBarVisibility = ScrollBarVisibility.Auto,
        Visibility = Visibility.Collapsed,
    };
    readonly Dictionary<string, Border> cards = new();
    bool editingForm;

    void RenderReviews()
    {
        // Each ticket identifies the exact review. Keep live controls intact
        // across polls, even as other requests arrive, so input never moves.
        var rows = ListOf(state, "requests");
        var pending = rows.Select(r => Str(r, "id")).ToHashSet();
        foreach (var key in cards.Keys.Where(k => !pending.Contains(k)).ToList())
        {
            reviews.Children.Remove(cards[key]);
            cards.Remove(key);
        }
        foreach (var row in rows)
        {
            var ticket = Str(row, "id");
            if (ticket.Length == 0 || cards.ContainsKey(ticket)) continue;
            var card = ReviewCard(ticket, row);
            cards.Add(ticket, card);
            reviews.Children.Add(card);
        }
        if (cards.Count == 0) editingForm = false;
    }

    Border ReviewCard(string ticket, JsonElement row)
    {
        var panel = new StackPanel { Spacing = 7 };
        var card = new Border
        {
            Child = panel, BorderThickness = new Thickness(2, 0, 0, 0), BorderBrush = Warn,
            Background = Tint(11, 228, 177, 89), Padding = new Thickness(12, 8, 10, 8),
            CornerRadius = new CornerRadius(3, 8, 8, 3),
        };
        var title = Label(Str(row, "title"), 13, true);
        title.Foreground = Warn;
        title.TextWrapping = TextWrapping.Wrap;
        panel.Children.Add(title);
        var details = Str(row, "details");
        if (details.Length > 0)
        {
            var text = Paragraph(details, 13);
            text.FontFamily = new FontFamily("Cascadia Mono, Consolas");
            panel.Children.Add(text);
        }
        var fields = ListOf(row, "fields");
        var read = fields.Select(f => FormField(panel, f)).ToArray();
        var error = Paragraph("", 13);
        error.Foreground = Negative;
        error.Visibility = Visibility.Collapsed;
        AutomationProperties.SetLiveSetting(error, Microsoft.UI.Xaml.Automation.Peers.AutomationLiveSetting.Polite);
        panel.Children.Add(error);
        Grid actions = Columns(1, 0);
        panel.Children.Add(actions);
        bool pending = false;
        async Task Respond(string decision)
        {
            if (pending || !cards.TryGetValue(ticket, out var current) || current != card) return;
            pending = true;
            error.Visibility = Visibility.Collapsed;
            try
            {
                var values = decision == "accept" ? read.Select(get => get()).ToArray() : Array.Empty<object?>();
                for (int i = 0; i < values.Length; i++)
                {
                    if (Flag(fields[i], "required") && (values[i] == null || values[i] is string { Length: 0 }
                        || values[i] is Array { Length: 0 }))
                        throw new InvalidOperationException("Complete the required fields before sending.");
                }
                panel.IsHitTestVisible = false;
                actions.Opacity = .5;
                await host.Call("respond", new { id, request = ticket, decision, values });
                card.Child = Label(decision switch
                {
                    "dismiss" => "Dismissed in this pane",
                    "decline" => "Declined",
                    _ => "Sent",
                }, 12);
            }
            catch (Exception ex)
            {
                pending = false;
                panel.IsHitTestVisible = true;
                actions.Opacity = 1;
                error.Text = ex.Message;
                error.Visibility = Visibility.Visible;
            }
        }

        string accept = Str(row, "accept");
        if (accept.Length > 0)
        {
            var caption = Paragraph(accept, 13);
            caption.IsTextSelectionEnabled = false;
            var allow = ActionButton(caption, accept, () => Respond("accept"), false);
            allow.HorizontalAlignment = HorizontalAlignment.Left;
            allow.Background = Warn;
            ColorButton(allow);
            Place(actions, allow, 0);
        }
        if (Flag(row, "decline"))
            Place(actions, ActionButton("Decline", "Decline this request", () => Respond("decline")), 1);
        else if (Flag(row, "dismiss"))
            Place(actions, ActionButton("Dismiss here", "Hide here without replying to the original chat",
                () => Respond("dismiss")), 1);
        return card;
    }

    void ColorButton(Button button) => button.Foreground = Dark
        ? Tint(255, 37, 27, 13) : Tint(255, 255, 255, 255);

    Func<object?> FormField(StackPanel panel, JsonElement field)
    {
        string title = Str(field, "title");
        string hint = Str(field, "hint");
        bool required = Flag(field, "required");
        var heading = Paragraph(title + (required ? "" : "  ·  Optional"), 15);
        heading.FontWeight = Microsoft.UI.Text.FontWeights.SemiBold;
        panel.Children.Add(heading);
        if (Str(field, "description") is { Length: > 0 } description)
            panel.Children.Add(Paragraph(description, 12));
        var options = ListOf(field, "options");
        var kind = Str(field, "type");
        if (Flag(field, "secret"))
        {
            // A private answer never travels through the composer or a workspace.
            var secret = new PasswordBox { MaxLength = 16384 };
            AutomationProperties.SetName(secret, title);
            panel.Children.Add(secret);
            return () => secret.Password;
        }
        if (kind == "array")
        {
            var boxes = new List<CheckBox>();
            foreach (var option in options)
            {
                var box = new CheckBox { Content = option[0].GetString(), MinHeight = 28 };
                panel.Children.Add(box);
                boxes.Add(box);
            }
            return () => options.Where((o, i) => boxes[i].IsChecked == true).Select(o => o[1]).ToArray();
        }
        if (kind != "question" && options.Length > 0)
        {
            var choices = new ComboBox { PlaceholderText = "Choose…", HorizontalAlignment = HorizontalAlignment.Stretch };
            AutomationProperties.SetName(choices, title);
            if (!required) choices.Items.Add("Leave blank");
            foreach (var opt in options) choices.Items.Add(opt[0].GetString());
            panel.Children.Add(choices);
            return () =>
            {
                int index = choices.SelectedIndex - (required ? 0 : 1);
                return index < 0 ? null : options[index][1];
            };
        }
        var radios = new List<RadioButton>();
        TextBox? input = null;
        if (options.Length > 0)
        {
            var group = Guid.NewGuid().ToString("N");
            foreach (var opt in options)
            {
                var label = opt[0].GetString() ?? "";
                if (opt.GetArrayLength() > 2 && opt[2].GetString() is { Length: > 0 } descriptionText)
                    label += "  ·  " + descriptionText;
                var text = Paragraph(label, 13);
                text.IsTextSelectionEnabled = false;
                var radio = new RadioButton { GroupName = group, Content = text, MinHeight = 30,
                    HorizontalAlignment = HorizontalAlignment.Stretch };
                radio.Checked += (_, _) => { if (input != null) input.Text = ""; };
                radios.Add(radio);
                panel.Children.Add(radio);
            }
        }
        if (options.Length == 0 || Flag(field, "custom"))
        {
            input = new TextBox
            {
                PlaceholderText = radios.Count > 0 ? "Or write an answer…" : hint.Length > 0 ? hint : "Your answer…",
                AcceptsReturn = kind == "question", MaxLength = 16384, MaxHeight = 104, TextWrapping = TextWrapping.Wrap,
            };
            AutomationProperties.SetName(input, title);
            input.TextChanged += (_, _) =>
            {
                if (input.Text.Length > 0) foreach (var radio in radios) radio.IsChecked = false;
            };
            panel.Children.Add(input);
        }
        return () =>
        {
            int selectedOption = radios.FindIndex(r => r.IsChecked == true);
            return selectedOption < 0 ? input?.Text : options[selectedOption][1];
        };
    }
}
