# Manual WinUI regression. Run in an unlocked Windows session with a test build.
# The probe brings its own sample window forward, verifies the process under
# the pointer for each event and restores the pointer after each wheel tick.
param(
    [Parameter(Mandatory=$true)][string]$Exe,
    [ValidateSet('focus','adaptive','equal')][string]$Mode='focus',
    [ValidateSet(4,9)][int]$Count=9
)
$ErrorActionPreference='Stop'
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
Add-Type @"
using System;
using System.Runtime.InteropServices;
public static class WheelProbe {
    [StructLayout(LayoutKind.Sequential)]struct Pt {public int X,Y;}
    [DllImport("user32.dll")]static extern IntPtr WindowFromPoint(Pt pt);
    [DllImport("user32.dll")]static extern uint GetWindowThreadProcessId(IntPtr hwnd, out uint pid);
    [DllImport("user32.dll")]static extern bool GetCursorPos(out Pt pt);
    [DllImport("user32.dll")]static extern bool SetCursorPos(int x,int y);
    [DllImport("user32.dll")]static extern void mouse_event(uint flag,uint x,uint y,int wheel,UIntPtr extra);
    [DllImport("user32.dll")]static extern IntPtr SetThreadDpiAwarenessContext(IntPtr ctx);
    [DllImport("user32.dll")]public static extern bool SetWindowPos(IntPtr window,IntPtr after,int x,int y,int width,int height,uint flags);
    public static void Wheel(uint app,int x,int y,int delta) {
        var old=SetThreadDpiAwarenessContext(new IntPtr(-4));
        try{
            var hwnd=WindowFromPoint(new Pt{X=x,Y=y});
            uint pid;
            GetWindowThreadProcessId(hwnd,out pid);
            if (pid!=app) throw new Exception("Deck test control is not visible at "+x+","+y+".");
            Pt before;
            if(!GetCursorPos(out before) || !SetCursorPos(x,y)) throw new Exception("Missing test cursor");
            try {
                System.Threading.Thread.Sleep(100);
                Pt where;
                if (!GetCursorPos(out where) || where.X!=x || where.Y!=y) throw new Exception("Cursor moved by user");
                GetWindowThreadProcessId(WindowFromPoint(where),out pid);
                if(pid!=app) throw new Exception("Test window no longer visible");
                mouse_event(0x0800,0,0,delta,UIntPtr.Zero);
                System.Threading.Thread.Sleep(100);
            } finally {
                Pt where;
                if(GetCursorPos(out where) && where.X==x && where.Y==y) SetCursorPos(before.X,before.Y);
            }
        } finally {SetThreadDpiAwarenessContext(old);}
    }
}
"@
$env:CODEX_DECK_NODE=(Get-Command python.exe).Source
$env:CODEX_DECK_LAUNCHER=(Join-Path $PSScriptRoot 'scroll_fixture.py')
$env:DECK_QA_MODE=$Mode
$env:DECK_QA_PANES=$Count
$env:CODEX_DECK_TRACE='1'
$app=Start-Process -FilePath (Resolve-Path $Exe).Path -PassThru -WindowStyle Hidden
try{
    for($i=0; $i -lt 40; $i++){
        Start-Sleep -Milliseconds 280
        $app.Refresh()
        if($app.HasExited){throw "Exited $($app.ExitCode)"}
        if($app.MainWindowHandle -ne [IntPtr]::Zero){break}
    }
    $main=[System.Windows.Automation.AutomationElement]::FromHandle($app.MainWindowHandle)
    $tree=[System.Windows.Automation.TreeScope]::Descendants
    $uia=[System.Windows.Automation.AutomationElement]
    $scrollable=New-Object System.Windows.Automation.PropertyCondition($uia::IsScrollPatternAvailableProperty,$true)
    function Find-DeckText([string]$name) {
        $c=New-Object System.Windows.Automation.PropertyCondition($uia::NameProperty,$name)
        return $main.FindFirst($tree,$c)
    }
    for($i=0;$i -lt 18;$i++){
        Start-Sleep -Milliseconds 500
        $lead=Find-DeckText 'Lead'
        if($lead){break}
    }
    if(!$lead){ throw 'Lead not found' }
    [void][WheelProbe]::SetWindowPos($app.MainWindowHandle,[IntPtr](-1),0,0,0,0,0x53)
    Start-Sleep -Milliseconds 700
    $scrolls=$main.FindAll($tree,$scrollable)
    function Get-DeckScroll($e){$e.GetCurrentPattern([System.Windows.Automation.ScrollPattern]::Pattern)}
    function Get-DeckMetrics($e) {
        $current=(Get-DeckScroll $e).Current
        $rect=$e.Current.BoundingRectangle
        "{0} {1} X={2} Y={3} width={4} height={5} offset={6:N2} size={7:N2}" -f $e.Current.ClassName,$e.Current.Name,$rect.X,$rect.Y,$rect.Width,$rect.Height,$current.VerticalScrollPercent,$current.VerticalViewSize
    }
    function Invoke-DeckWheel($e,[int]$delta) {
        $rect=$e.Current.BoundingRectangle
        Write-Output "Wheel $delta at $($rect.X),$($rect.Y) size $($rect.Width)x$($rect.Height)"
        [WheelProbe]::Wheel($app.Id,$rect.X+$rect.Width/2,$rect.Y+$rect.Height/2,$delta)
        Start-Sleep -Milliseconds 650
    }
    function Offset($e) {
        $p=(Get-DeckScroll $e).Current
        return $e.Current.BoundingRectangle.Height * ((100/$p.VerticalViewSize)-1) * ($p.VerticalScrollPercent/100)
    }
    function Check([bool]$ok,[string]$why) { if(!$ok){throw $why} }
    $tracks=@($scrolls | Where-Object {(Get-DeckScroll $_).Current.VerticallyScrollable})
    $pane2=Find-DeckText 'Agent 2'
    $mainStart=$lead.Current.BoundingRectangle.Y
    $sideStart=$pane2.Current.BoundingRectangle.Y
    $list=Find-DeckText 'Side agents'
    $transcripts=@($tracks | Where-Object {!$_.Current.Name -and $_.Current.BoundingRectangle.Height -gt 5})
    foreach($e in $transcripts){Get-DeckMetrics $e}
    $left=$transcripts | Sort-Object {$_.Current.BoundingRectangle.X},{$_.Current.BoundingRectangle.Y} | Select-Object -First 1
    $right=$transcripts | Where-Object {$_.Current.BoundingRectangle.X -gt $left.Current.BoundingRectangle.Right} | Sort-Object {$_.Current.BoundingRectangle.X},{$_.Current.BoundingRectangle.Y} | Select-Object -First 1
    Check ($left -ne $null -and $right -ne $null) 'Missing left or right transcript'
    $leftStart=Offset $left
    $rightStart=Offset $right
    Invoke-DeckWheel $right 120
    Check ((Offset $right) -lt $rightStart-2) 'Side transcript did not scroll'
    Check ([math]::Abs((Offset $left)-$leftStart) -lt 2) 'Side wheel scrolled the main conversation'
    $heldRight=Offset $right
    $editor=Find-DeckText 'Message Lead'
    $draft=$editor.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern)
    $draft.SetValue('scroll probe')
    for($step=0;$step -lt 20;$step++){
        Start-Sleep -Milliseconds 180
        if((Offset $left) -gt $leftStart+30){break}
    }
    Check ((Offset $left) -gt $leftStart+30) 'Main pane failed to follow incoming text'
    Check ([math]::Abs((Offset $right)-$heldRight) -lt 2) 'Side transcript jumped on incoming text'
    $leftStart=Offset $left
    Write-Output 'Live lead followed new text while side transcript stayed in place'
    Invoke-DeckWheel $left 120
    Check ((Offset $left) -lt $leftStart-2) 'Main transcript did not scroll'
    Check ([math]::Abs((Offset $right)-$heldRight) -lt 2) 'Main wheel moved the side conversation'
    $heldLeft=Offset $left
    Write-Output "$Mode, $Count panes: wheel up independent"
    if($Count -ge 9 -and $Mode -eq 'focus') {
        Check ((Get-DeckScroll $list).Current.VerticallyScrollable) 'Side list cannot scroll'
        Check ($mainStart -eq $lead.Current.BoundingRectangle.Y) 'Lead header moved'
        Invoke-DeckWheel $pane2 -120
        $sideTop=Offset $list
        Check ($sideTop -gt 2) 'Cannot move side list over agent header'
        Check ($mainStart -eq $lead.Current.BoundingRectangle.Y) 'Lead moved while scrolling side list'
        Check ([math]::Abs((Offset $left)-$heldLeft) -lt 2) 'List moved main transcript'
        (Get-DeckScroll $list).SetScrollPercent(-1,0)
        Start-Sleep -Milliseconds 500
        $short=Find-DeckText 'Pane 3 line 1 of transcript'
        Check ($null -ne $short) 'Short transcript missing'
        Invoke-DeckWheel $short -120
        Check ((Offset $list) -lt 1) 'Short transcript leaked through'
        Write-Output 'Header scroll moves only the side list. Short pane contained.'
    }
    Invoke-DeckWheel $right -120
    Invoke-DeckWheel $right -120
    Check ((Offset $right) -gt $heldRight+1) 'Side wheel down failed'
    Check ([math]::Abs((Offset $left)-$heldLeft) -lt 2) 'Main reading position changed'
    Check ($sideStart -eq $pane2.Current.BoundingRectangle.Y) 'Side wheel leaked at bottom edge'
    $heldRight=Offset $right
    Invoke-DeckWheel $left -120
    Invoke-DeckWheel $left -120
    Check ((Offset $left) -gt $heldLeft+1) 'Main wheel down failed'
    Check ([math]::Abs((Offset $right)-$heldRight) -lt 2) 'Side reading position changed'
    Check ($mainStart -eq $lead.Current.BoundingRectangle.Y) 'Lead wheel leaked at bottom edge'
    Check ($draft.Current.Value -eq 'scroll probe') 'Draft lost during scroll'
    $draft.SetValue('')
    Write-Output 'Wheel down and bottom-edge checks passed'
    if($Count -ge 9 -and $Mode -eq 'focus') {
        (Get-DeckScroll $right).SetScrollPercent(-1,0)
        (Get-DeckScroll $list).SetScrollPercent(-1,3)
        Start-Sleep -Milliseconds 600
        $offset=Offset $list
        Invoke-DeckWheel $right 120
        Check ([math]::Abs((Offset $list)-$offset) -lt 2) 'Side wheel leaked at top edge'
        (Get-DeckScroll $list).SetScrollPercent(-1,100)
        Start-Sleep -Milliseconds 700
        Check ($mainStart -eq $lead.Current.BoundingRectangle.Y) 'Lead moved while reaching final agent'
        Check (!(Find-DeckText 'Agent 9').Current.IsOffscreen) 'Final agent is inaccessible'
        $end=Offset $list
        Invoke-DeckWheel $left 120
        Check ([math]::Abs((Offset $list)-$end) -lt 2) 'Lead moved side list from its end'
        Write-Output 'Top-edge and final agent reachability checks passed'
    }
}finally{
   if($app -and !$app.HasExited){[void]$app.CloseMainWindow(); if(!$app.WaitForExit(1900)){$app.Kill()}}
}
