# Push-to-talk helper for the push-to-talk mod (Windows only).
# Hold the key -> record with the Windows Japanese speech recognizer.
# Release      -> paste the text into the focused Claude window and press Enter.
# Only reacts while the Claude app is the foreground window.
# Writes one status word per line to stdout: ready, rec, sent, empty, cancel, error <msg>.
param(
  [int]$Vk = 0xA3,
  [int]$MinHoldMs = 250,
  [int]$AutoSend = 1,
  [string]$Culture = 'ja-JP'
)

$ErrorActionPreference = 'Stop'

$created = $false
$mutex = New-Object System.Threading.Mutex($true, 'Local\ClaudeCodePushToTalkMod', [ref]$created)
if (-not $created) { [Console]::Out.WriteLine('busy'); exit 3 }

Add-Type -ReferencedAssemblies System.Speech, System.Windows.Forms -TypeDefinition @"
using System;
using System.Diagnostics;
using System.Globalization;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Speech.Recognition;
using System.Windows.Forms;

public static class PttMod {
  [DllImport("user32.dll")] static extern short GetAsyncKeyState(int vKey);
  [DllImport("user32.dll")] static extern IntPtr GetForegroundWindow();
  [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);

  static readonly StringBuilder buf = new StringBuilder();
  static readonly ManualResetEvent done = new ManualResetEvent(true);

  static void Say(string s) { Console.Out.WriteLine(s); Console.Out.Flush(); }
  static bool Down(int k) { return (GetAsyncKeyState(k) & 0x8000) != 0; }
  static readonly string logPath = System.IO.Path.Combine(System.IO.Path.GetTempPath(), "claude-ptt.log");
  static void Log(string s) { try { System.IO.File.AppendAllText(logPath, DateTime.Now.ToString("MM-dd HH:mm:ss.fff ") + s + Environment.NewLine); } catch {} }
  static void Play(string name) {
    ThreadPool.QueueUserWorkItem(_ => {
      try { new System.Media.SoundPlayer(@"C:\Windows\Media\" + name + ".wav").PlaySync(); } catch {}
    });
  }
  static string lastHypothesis = "";
  static string FrontName() {
    try {
      uint pid; GetWindowThreadProcessId(GetForegroundWindow(), out pid);
      return Process.GetProcessById((int)pid).ProcessName;
    } catch { return "?"; }
  }

  static bool ClaudeFront() {
    try {
      uint pid; GetWindowThreadProcessId(GetForegroundWindow(), out pid);
      return Process.GetProcessById((int)pid).ProcessName.Equals("claude", StringComparison.OrdinalIgnoreCase);
    } catch { return false; }
  }

  // Any non-modifier, non-mouse key other than the push-to-talk key.
  static bool OtherKeyDown(int vk) {
    for (int k = 0x08; k <= 0xFE; k++) {
      if (k == vk) continue;
      if (k >= 0x10 && k <= 0x12) continue;      // Shift/Ctrl/Alt (generic)
      if (k >= 0xA0 && k <= 0xA5) continue;      // L/R Shift/Ctrl/Alt
      if (k == 0x14 || k == 0x5B || k == 0x5C) continue; // CapsLock, Win
      if (k == 0xE5 || k == 0xF0 || k == 0xF2 || k == 0xF3 || k == 0xF4) continue; // IME/process keys
      if (Down(k)) return true;
    }
    return false;
  }

  static void Paste(string text, bool send) {
    string old = null;
    try { if (Clipboard.ContainsText()) old = Clipboard.GetText(); } catch {}
    Clipboard.SetText(text);
    Thread.Sleep(40);
    SendKeys.SendWait("^v");
    Thread.Sleep(120);
    if (send) SendKeys.SendWait("{ENTER}");
    Thread.Sleep(300);
    try { if (old != null) Clipboard.SetText(old); } catch {}
  }

  public static void Run(int vk, int minHold, bool send, string culture) {
    var eng = new SpeechRecognitionEngine(new CultureInfo(culture));
    eng.LoadGrammar(new DictationGrammar());
    eng.SetInputToDefaultAudioDevice();
    eng.SpeechRecognized += (s, e) => { lock (buf) { buf.Append(e.Result.Text); lastHypothesis = ""; } Log("recognized: " + e.Result.Text + " (" + e.Result.Confidence.ToString("0.00") + ")"); };
    eng.SpeechHypothesized += (s, e) => { lock (buf) lastHypothesis = e.Result.Text; };
    eng.SpeechRecognitionRejected += (s, e) => {
      string t = (e.Result != null) ? e.Result.Text : "";
      Log("rejected: " + t);
      lock (buf) { if (!string.IsNullOrEmpty(t)) { buf.Append(t); lastHypothesis = ""; } }
    };
    eng.AudioStateChanged += (s, e) => Log("audio: " + e.AudioState);
    eng.RecognizeCompleted += (s, e) => done.Set();
    Log("ready vk=0x" + vk.ToString("X2") + " culture=" + culture);
    Say("ready");

    while (true) {
      if (!Down(vk)) { Thread.Sleep(20); continue; }
      string fg = FrontName();
      Log("key down, foreground=" + fg);
      if (!fg.Equals("claude", StringComparison.OrdinalIgnoreCase)) { while (Down(vk)) Thread.Sleep(20); continue; }

      int t0 = Environment.TickCount;
      bool started = false, other = false;
      while (Down(vk)) {
        if (!other && OtherKeyDown(vk)) other = true;
        if (!started && !other && Environment.TickCount - t0 >= minHold) {
          lock (buf) { buf.Clear(); lastHypothesis = ""; }
          done.Reset();
          eng.RecognizeAsync(RecognizeMode.Multiple);
          started = true;
          Play("Speech On");
          Log("rec start");
          Say("rec");
        }
        Thread.Sleep(15);
      }
      if (!started) { Log(other ? "combo, ignored" : "short press, ignored"); continue; }

      eng.RecognizeAsyncStop();
      if (!done.WaitOne(6000)) { eng.RecognizeAsyncCancel(); done.WaitOne(2000); }
      if (other) { Log("cancel (other key)"); Say("cancel"); continue; }

      string text; lock (buf) { if (buf.Length == 0 && lastHypothesis.Length > 0) buf.Append(lastHypothesis); text = buf.ToString().Trim(); }
      Log("rec stop, text=" + text);
      if (text.Length == 0) { Play("Speech Misrecognition"); Say("empty"); continue; }
      if (!ClaudeFront()) { Say("cancel"); continue; }
      Play("Speech Off");
      Paste(text, send);
      Say("sent");
    }
  }
}
"@

try {
  [PttMod]::Run($Vk, $MinHoldMs, [bool]$AutoSend, $Culture)
} catch {
  $msg = $_.Exception.Message -replace '\s+', ' '
  [Console]::Out.WriteLine("error $msg")
  exit 1
}
