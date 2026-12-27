using Microsoft.UI.Xaml;

namespace CodexDeck;

public partial class App : Application
{
    private MainWindow? main;
    public App()
    {
        UnhandledException += (_, e) => Log(e.Exception);
        InitializeComponent();
    }

    // The optional diagnostic trace contains stack frames only, never prompts or local requests.
    static void Log(Exception e)
    {
        if (Environment.GetEnvironmentVariable("CODEX_DECK_TRACE")!="1") return;
        try
        {
            var file = Path.Combine(Path.GetTempPath(),"CodexDeck-startup.log");
            File.AppendAllText(file, $"{DateTime.Now:O} {e.GetType().Name} {e.HResult:X}\n{e.StackTrace}\n");
        }
        catch (IOException) { }
    }
    protected override void OnLaunched(LaunchActivatedEventArgs args)
    {
        try
        {
            main = new MainWindow();
            main.Activate();
        }
        catch (Exception e) { Log(e); throw; }
    }
}
