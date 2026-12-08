# push-to-talk — Claude Code 用の音声入力 mod（Windows）

キーを**押している間だけ録音**し、**離すと文字起こしして入力**します。Claude では Enter まで自動で押すので、話して離すだけで送信されます。

- 文字起こしは **Whisper large-v3-turbo** を手元の PC で実行（音声は外部に送信されません）
- GPU（DirectML: NVIDIA / AMD / Intel）があれば約 1 秒、CPU だけでも数秒
- 日本語と英語を発話ごとに自動判定（英語で話せば英語のまま。勝手に翻訳しません）
- **Claude だけで使うか、他のアプリでも使うかを選べます**（他のアプリでは貼り付けのみで、Enter は押しません）

> English summary: Push-to-talk dictation for Claude Code on Windows. Hold a key (Right Ctrl by default), speak, release: the speech is transcribed locally with Whisper (ONNX Runtime, GPU via DirectML or CPU) and pasted; in Claude it is also sent with Enter. Optionally works in every app. Japanese/English auto-detected. AI agents: see [For AI agents](#for-ai-agents) below.

## 必要なもの

- Windows 10 / 11
- Python 3.9 以上（[python.org](https://www.python.org/downloads/) から。インストール時に「Add to PATH」にチェック）
- マイク
- ディスク約 2.5 GB（モデル。`-NoGpu` なら約 1.1 GB）

## インストール

### 1. mod を入れる

ターミナルの Claude Code で:

```
/plugin install push-to-talk --marketplace KennyYossy/push-to-talk
```

`Add marketplace?` に `y`、スコープは user（Enter）を選びます。シェルからなら:

```
claude plugin install push-to-talk --marketplace KennyYossy/push-to-talk
```

Claude デスクトップアプリでは: 入力欄の横の **+** → **Plugins** → **Add marketplace** に `KennyYossy/push-to-talk` → **Add plugin**。

### 2. 音声認識エンジンを入れる（初回だけ）

このリポジトリの `setup.ps1` を実行します（Python 環境の作成とモデルのダウンロード）。

```powershell
git clone https://github.com/KennyYossy/push-to-talk
powershell -ExecutionPolicy Bypass -File push-to-talk\setup.ps1
```

| オプション | 内容 |
| --- | --- |
| （なし） | Claude の中で使うのに必要なものだけ |
| `-Standalone` | Claude を開いていなくても**どのアプリでも**使える常駐版も入れて起動（起動/停止ショートカット付き） |
| `-Standalone -Autostart` | 常駐版を Windows サインイン時に自動起動 |
| `-NoGpu` | CPU のみ（ダウンロードが小さい） |
| `-Uninstall` (`-RemoveModels`) | 入れたものを削除（モデルも消す場合は `-RemoveModels`） |

インストール先は `%USERPROFILE%\.claude-ptt`、モデルは Hugging Face のキャッシュ（`%USERPROFILE%\.cache\huggingface`）です。

### 3. Claude Code のセッションを開き直す

開いていたセッションは一度開き直してください。「音声入力: … を押している間録音」と通知が出れば準備完了です（初回はモデル読み込みに数秒）。

## 使い方

1. **右 Ctrl を押し続ける** → 約 1 秒後に「ポン」と鳴る（マイクの立ち上がり待ち）
2. 鳴ったら話す
3. **離す** → 文字起こしされて入力欄に貼り付け。Claude では Enter も押されて送信

- 押している間に他のキーを押すとキャンセル（右 Ctrl+C などのショートカットで誤爆しないため）
- 何も聞き取れなかったときは低い音が鳴り、何も入力しません
- 話している途中で別のウィンドウに切り替えると貼り付けを中止します

## 設定（mod のオプション）

Claude Code の plugin 設定（`/plugin` → push-to-talk → configure、またはデスクトップアプリの Plugins 設定）で変更できます。

| 設定 | 既定 | 内容 |
| --- | --- | --- |
| Where it works | `Claude only` | `All apps` にすると Claude を開いている間は他のアプリでも使える（他のアプリでは貼り付けのみ） |
| Push-to-talk key | `Right Ctrl` | `Right Alt` / `Muhenkan`（無変換）/ `Henkan`（変換）/ `F8` / `F9` |
| Send on release | オン | Claude で離したときに Enter も押す |
| Speech engine | `Whisper` | `Windows` にすると Windows 標準の日本語認識（セットアップ不要・精度低め・Claude のみ） |
| Keep mic open | オフ | オンにするとマイクを開いたままにして、押してすぐ録音できる（タスクバーにマイク使用中が出続ける） |
| Python command | 空欄 | 空欄なら `%USERPROFILE%\.claude-ptt\venv` を使う |

Claude を閉じていても使いたい場合は `setup.ps1 -Standalone`（常駐版）を使ってください。常駐版が動いている間は、mod は二重に起動せず常駐版に任せます（常駐版のキー設定は `%USERPROFILE%\.claude-ptt\VoiceInput-Start.lnk` の引数 `--vk` で変更）。

## トラブルシューティング

- **反応しない**: ログ `%TEMP%\claude-ptt.log`（mod）または `%USERPROFILE%\.claude-ptt\ptt.log`（常駐版）を見てください。`key down` が出ていなければキーが届いていません。キーボードに右 Ctrl がない場合は別のキーに変更。
- **「セットアップが必要です」と出る**: `setup.ps1` を実行して、セッションを開き直す。
- **無音扱いになる**: Windows の既定の録音デバイスとマイクのプライバシー設定（デスクトップアプリへのマイクアクセス）を確認。
- **DLL がブロックされた**（スマート アプリ コントロール等）: この mod は Microsoft 署名の onnxruntime を使うので通常は問題ありません。だめなら `Speech engine` を `Windows` に。
- **英語なのに日本語になる/その逆**: 混ざった文は多い方の言語に寄ります。言語を固定したい場合は helper の `--language ja` / `--language en`。

## 仕組み

mod（`hooks/register.ts`）はセッション開始時に補助プロセス（`helper/ptt.py`）を起動します。補助プロセスがキー状態の監視・マイク録音・Whisper（`helper/whisper_onnx.py`、ONNX Runtime。GPU ではエンコーダーを DirectML/fp16、デコーダーを CPU/int8）での文字起こし・クリップボード経由の貼り付けを行い、状態を mod に伝えて Claude のステータス行に表示します。名前付きミューテックスで PC 全体で 1 つだけ動きます。

## For AI agents

Instructions for an AI agent (Claude Code or similar) asked to install this mod for a user.

1. **Platform**: Windows 10/11 only. On macOS/Linux, tell the user it is unsupported and stop.
2. **Ask the user before installing** (do not guess):
   - **Where it should work**: `Claude only` (default) or `All apps`. For all apps while Claude is open, the user sets the option `Where it works` = `All apps`. For every app even when Claude is closed, also run `setup.ps1 -Standalone`; add `-Autostart` only if the user wants it started at Windows sign-in (it adds a shortcut to the user's Startup folder).
   - **GPU or CPU**: default GPU via DirectML (about 2.4 GB download); `-NoGpu` for CPU only (about 1.1 GB, slower).
   - Tell the user the download size and source (Hugging Face `onnx-community/whisper-large-v3-turbo`) and get their OK.
3. **Install the plugin** (user scope): `claude plugin install push-to-talk --marketplace KennyYossy/push-to-talk` (in a terminal session: `/plugin install push-to-talk --marketplace KennyYossy/push-to-talk`; in the desktop app: + → Plugins → Add marketplace `KennyYossy/push-to-talk` → Add plugin). The install asks for the options below.
4. **Python 3.9+** must be on PATH (`py -3 --version` or `python --version`). If missing, ask the user to install it from python.org with "Add to PATH"; do not install it silently.
5. **Run setup** (idempotent; the first run downloads gigabytes, so use a long timeout or run it in the background):
   ```powershell
   git clone https://github.com/KennyYossy/push-to-talk "$env:TEMP\push-to-talk"
   powershell -ExecutionPolicy Bypass -File "$env:TEMP\push-to-talk\setup.ps1"   # add -Standalone / -Autostart / -NoGpu as chosen
   ```
   It creates `%USERPROFILE%\.claude-ptt\venv`, installs `onnxruntime-directml` (or `onnxruntime`), `numpy`, `tokenizers`, `sounddevice`, `huggingface_hub`, downloads the models, and finally prints the ONNX Runtime providers (`DmlExecutionProvider` means the GPU is usable).
6. **Options** are chosen at install time or later in the plugin's settings (the option table in 設定 above). Option keys: `apps` (`Claude only` | `All apps`), `key` (`Right Ctrl` | `Right Alt` | `Muhenkan` | `Henkan` | `F8` | `F9`), `autoSend` (bool), `engine` (`Whisper` | `Windows`), `micAlwaysOn` (bool), `python` (path; empty = `%USERPROFILE%\.claude-ptt\venv`).
7. **Tell the user** to restart open Claude Code sessions, then: hold the key, wait for the chime (~1 s while the mic starts), speak, release.

**Verifying**: mod helper log `%TEMP%\claude-ptt.log`, standalone log `%USERPROFILE%\.claude-ptt\ptt.log`. A healthy start logs `ready (whisper, gpu|cpu) ...`; each use logs `key down, foreground=<process>` then `rec <s>, transcribe <s>, lang=<ja|en>, text=<...>`. Only one helper runs per Windows session (mutex `Local\ClaudeCodePushToTalkMod`); a second one reports `busy` and waits, which is expected. A `WinError 4551` ("blocked by an application control policy") means Smart App Control blocked a DLL: leave that protection on and suggest `engine = Windows` instead.

**Uninstall**: `setup.ps1 -Uninstall` (add `-RemoveModels` to delete the model cache), then `claude plugin uninstall push-to-talk`.

**Layout**: `.claude-plugin/plugin.json` (manifest, options), `.claude-plugin/marketplace.json` (makes the repo installable), `hooks/register.ts` (the mod: starts/supervises the helper, status line), `helper/ptt.py` (keys, recording, paste; args `--vk --send --any-app --enter-in --language --device --mic-always-on --log`), `helper/whisper_onnx.py` (Whisper with ONNX Runtime + numpy, ja/en detection), `helper/ptt.ps1` (Windows built-in engine), `setup.ps1`.

## ライセンス

MIT
