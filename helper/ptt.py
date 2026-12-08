"""Push-to-talk helper (Windows): hold the key to record, release to transcribe
with Whisper (ONNX) and paste the text into the focused Claude window + Enter.

Writes one status word per line to stdout:
  loading, ready, rec, transcribing, sent, empty, cancel, busy, error <msg>
"""
import argparse
import collections
import ctypes
import ctypes.wintypes as wt
import datetime
import os
import sys
import tempfile
import threading
import time
import winsound

import numpy as np

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

LOG = os.environ.get("CLAUDE_PTT_LOG") or os.path.join(tempfile.gettempdir(), "claude-ptt.log")
MEDIA = r"C:\Windows\Media"


def log(msg):
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(datetime.datetime.now().strftime("%m-%d %H:%M:%S.%f")[:-3] + " " + msg + "\n")
    except OSError:
        pass


def say(word):
    if sys.stdout is None:  # pythonw: no console
        return
    try:
        sys.stdout.write(word + "\n")
        sys.stdout.flush()
    except (OSError, ValueError):
        pass


def play(name):
    try:
        winsound.PlaySound(os.path.join(MEDIA, name + ".wav"), winsound.SND_FILENAME | winsound.SND_ASYNC)
    except RuntimeError:
        pass


user32.GetAsyncKeyState.restype = ctypes.c_short
user32.GetForegroundWindow.restype = wt.HWND
kernel32.OpenProcess.restype = wt.HANDLE
kernel32.GlobalAlloc.restype = wt.HGLOBAL
kernel32.GlobalLock.restype = ctypes.c_void_p
kernel32.GlobalLock.argtypes = [wt.HGLOBAL]
kernel32.GlobalUnlock.argtypes = [wt.HGLOBAL]
user32.GetClipboardData.restype = wt.HANDLE
user32.SetClipboardData.argtypes = [wt.UINT, wt.HANDLE]
user32.SetClipboardData.restype = wt.HANDLE


def down(vk):
    return (user32.GetAsyncKeyState(vk) & 0x8000) != 0


def front_process():
    hwnd = user32.GetForegroundWindow()
    pid = wt.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    h = kernel32.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return "?"
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wt.DWORD(len(buf))
        if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return os.path.splitext(os.path.basename(buf.value))[0]
        return "?"
    finally:
        kernel32.CloseHandle(h)


def claude_front():
    return front_process().lower() == "claude"


SKIP = set(range(0x10, 0x13)) | set(range(0xA0, 0xA6)) | {0x14, 0x5B, 0x5C, 0xE5, 0xF0, 0xF2, 0xF3, 0xF4}


def other_key_down(vk):
    for k in range(0x08, 0xFF):
        if k != vk and k not in SKIP and down(k):
            return True
    return False


# --- clipboard -------------------------------------------------------------
CF_UNICODETEXT = 13


def _open_clipboard():
    for _ in range(20):
        if user32.OpenClipboard(None):
            return True
        time.sleep(0.02)
    return False


def get_clipboard_text():
    if not _open_clipboard():
        return None
    try:
        h = user32.GetClipboardData(CF_UNICODETEXT)
        if not h:
            return None
        p = kernel32.GlobalLock(h)
        try:
            return ctypes.wstring_at(p)
        finally:
            kernel32.GlobalUnlock(h)
    finally:
        user32.CloseClipboard()


def set_clipboard_text(text):
    data = ctypes.create_unicode_buffer(text)
    size = ctypes.sizeof(data)
    if not _open_clipboard():
        raise RuntimeError("clipboard busy")
    try:
        user32.EmptyClipboard()
        h = kernel32.GlobalAlloc(0x0002, size)  # GMEM_MOVEABLE
        p = kernel32.GlobalLock(h)
        ctypes.memmove(p, data, size)
        kernel32.GlobalUnlock(h)
        user32.SetClipboardData(CF_UNICODETEXT, h)
    finally:
        user32.CloseClipboard()


def tap(vk, ctrl=False):
    if ctrl:
        user32.keybd_event(0x11, 0, 0, 0)
    user32.keybd_event(vk, 0, 0, 0)
    user32.keybd_event(vk, 0, 2, 0)
    if ctrl:
        user32.keybd_event(0x11, 0, 2, 0)


def paste(text, send):
    old = get_clipboard_text()
    set_clipboard_text(text)
    time.sleep(0.05)
    tap(0x56, ctrl=True)  # Ctrl+V
    time.sleep(0.15)
    if send:
        tap(0x0D)  # Enter
    time.sleep(0.4)
    if old is not None:
        try:
            set_clipboard_text(old)
        except RuntimeError:
            pass


# Phrases Whisper tends to invent on silence or noise.
HALLUCINATIONS = {
    "ご視聴ありがとうございました", "ご視聴ありがとうございます", "ありがとうございました",
    "チャンネル登録よろしくお願いします", "おやすみなさい", "字幕", "最後までご視聴いただきありがとうございました",
}


# --- recording -------------------------------------------------------------
class Recorder:
    """Mic capture at 16 kHz. The mic driver delivers ~1 s of silence after it
    opens, so by default the stream stays open and only the last PRE seconds are
    kept in memory until a recording starts (nothing is written anywhere)."""

    PRE = 0.4

    def __init__(self, always_on):
        import sounddevice as sd
        self.sd = sd
        self.always_on = always_on
        self.lock = threading.Lock()
        self.buf = []
        self.pre = collections.deque()
        self.pre_len = 0
        self.recording = False
        self.live = False
        self.stream = None
        if always_on:
            self._open()

    def _cb(self, data, frames, t, status):
        x = data[:, 0].copy()
        with self.lock:
            if not self.live and (np.abs(x).max() > 5e-5 or time.time() - self.opened_at > 1.1):
                self.live = True
            if self.recording:
                self.buf.append(x)
            else:
                self.pre.append(x)
                self.pre_len += len(x)
                while self.pre and self.pre_len - len(self.pre[0]) > 16000 * self.PRE:
                    self.pre_len -= len(self.pre.popleft())

    def _open(self):
        self.live = False
        self.opened_at = time.time()
        self.stream = self.sd.InputStream(samplerate=16000, channels=1, dtype="float32", callback=self._cb)
        self.stream.start()

    def _close(self):
        if self.stream is not None:
            try:
                self.stream.stop()
                self.stream.close()
            except Exception:
                pass
            self.stream = None

    def start(self):
        if self.stream is None or not self.stream.active:
            self._close()
            self._open()
        with self.lock:
            self.buf = list(self.pre) if self.live else []
            self.recording = True

    def stop(self):
        with self.lock:
            self.recording = False
            audio = np.concatenate(self.buf) if self.buf else np.zeros(0, np.float32)
            self.buf = []
            self.pre.clear()
            self.pre_len = 0
        if not self.always_on:
            self._close()
        return audio


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--vk", type=int, default=0xA3)
    ap.add_argument("--min-hold-ms", type=int, default=250)
    ap.add_argument("--send", type=int, default=1)
    ap.add_argument("--language", default="ja,en", help="ja, en, or ja,en (detect per utterance)")
    ap.add_argument("--mic-always-on", type=int, default=0)
    ap.add_argument("--device", default="auto", choices=["auto", "gpu", "cpu"])
    ap.add_argument("--log", default=None, help="log file path")
    ap.add_argument("--any-app", type=int, default=0, help="work in every app, not only Claude")
    ap.add_argument("--enter-in", default="claude", choices=["claude", "all", "none"],
                    help="where Enter is pressed after pasting (with --send 1)")
    a = ap.parse_args()
    if a.log:
        global LOG
        LOG = a.log

    kernel32.CreateMutexW(None, True, "Local\\ClaudeCodePushToTalkMod")
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        say("busy")
        return 3

    say("loading")
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from whisper_onnx import Whisper
    t0 = time.time()
    device = "cpu"
    model = None
    if a.device in ("auto", "gpu"):
        try:
            import onnxruntime
            if "DmlExecutionProvider" in onnxruntime.get_available_providers():
                # Encoder on the GPU (fp16, DirectML); the fp16 decoder misbehaves
                # on DirectML, so the decoder stays on the CPU (int8).
                model = Whisper(language=a.language, device="gpu", dec_device="cpu")
                device = "gpu"
        except Exception as e:
            log(f"gpu init failed, using cpu: {e!r}")
            model = None
    if model is None:
        model = Whisper(language=a.language)
    rec = Recorder(bool(a.mic_always_on))
    log(f"ready (whisper, {device}) vk=0x{a.vk:02X} any_app={a.any_app} enter_in={a.enter_in} mic_always_on={a.mic_always_on} load={time.time() - t0:.1f}s")
    say("ready")

    while True:
        if not down(a.vk):
            time.sleep(0.02)
            continue
        fg = front_process()
        log(f"key down, foreground={fg}")
        if not a.any_app and fg.lower() != "claude":
            while down(a.vk):
                time.sleep(0.02)
            continue

        t0 = time.time()
        rec.start()
        started = other = False
        while down(a.vk):
            if not other and other_key_down(a.vk):
                other = True
            if not started and not other and rec.live and (time.time() - t0) * 1000 >= a.min_hold_ms:
                started = True
                play("Speech On")
                say("rec")
            time.sleep(0.015)
        time.sleep(0.15)  # keep the tail of the last word
        audio = rec.stop()
        if not started or other:
            log("combo, cancelled" if other else "short press, ignored")
            if started:
                say("cancel")
            continue

        say("transcribing")
        t1 = time.time()
        try:
            text = model.transcribe(audio) if np.abs(audio).max(initial=0) > 0.005 else ""
        except Exception as e:  # keep the helper alive
            log(f"transcribe failed: {e!r}")
            text = ""
        if text.strip("。、.! ！") in HALLUCINATIONS:
            log(f"dropped hallucination: {text}")
            text = ""
        log(f"rec {len(audio) / 16000:.1f}s, transcribe {time.time() - t1:.1f}s, lang={model.last_language}, text={text}")
        if not text:
            play("Speech Misrecognition")
            say("empty")
            continue
        now = front_process()
        if now != fg:
            log(f"focus moved {fg} -> {now}, not pasting")
            say("cancel")
            continue
        is_claude = now.lower() == "claude"
        enter = bool(a.send) and (a.enter_in == "all" or (a.enter_in == "claude" and is_claude))
        play("Speech Off")
        paste(text, enter)
        say("sent")


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:
        log(f"fatal: {e!r}")
        say("error " + " ".join(str(e).split()))
        sys.exit(1)
