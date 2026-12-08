# Setup for the push-to-talk mod (Windows).
#
#   powershell -ExecutionPolicy Bypass -File setup.ps1                 # Python env + Whisper models (needed by the mod)
#   powershell -ExecutionPolicy Bypass -File setup.ps1 -Standalone     # also install the app-wide helper + Start/Stop shortcuts
#   powershell -ExecutionPolicy Bypass -File setup.ps1 -Standalone -Autostart   # ...and start it at Windows sign-in
#   powershell -ExecutionPolicy Bypass -File setup.ps1 -NoGpu          # CPU only (smaller download, slower)
#   powershell -ExecutionPolicy Bypass -File setup.ps1 -Uninstall [-RemoveModels]
#
# Everything goes to %USERPROFILE%\.claude-ptt (venv, standalone app, shortcuts, log).
# Models go to the Hugging Face cache (%USERPROFILE%\.cache\huggingface).
param(
  [switch]$Standalone,
  [switch]$Autostart,
  [switch]$NoGpu,
  [switch]$Uninstall,
  [switch]$RemoveModels,
  [string]$Python = ''
)

$ErrorActionPreference = 'Stop'
$Root = Join-Path $env:USERPROFILE '.claude-ptt'
$Venv = Join-Path $Root 'venv'
$VenvPy = Join-Path $Venv 'Scripts\python.exe'
$VenvPyw = Join-Path $Venv 'Scripts\pythonw.exe'
$App = Join-Path $Root 'app'
$Helper = Join-Path $PSScriptRoot 'helper'
$StartLnk = Join-Path $Root 'VoiceInput-Start.lnk'
$StopLnk = Join-Path $Root 'VoiceInput-Stop.lnk'
$StartupLnk = Join-Path ([Environment]::GetFolderPath('Startup')) 'VoiceInput-Start.lnk'
$Repo = 'onnx-community/whisper-large-v3-turbo'

function Step($msg) { Write-Host "==> $msg" -ForegroundColor Cyan }

function Stop-Standalone {
  Get-CimInstance Win32_Process |
    Where-Object { $_.Name -like 'python*' -and $_.CommandLine -like '*claude-ptt*ptt.py*' } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
}

if ($Uninstall) {
  Step 'Stopping the standalone helper'
  Stop-Standalone
  Start-Sleep -Milliseconds 500
  if (Test-Path $StartupLnk) { Remove-Item $StartupLnk -Force; Write-Host "removed $StartupLnk" }
  if (Test-Path $Root) { Remove-Item $Root -Recurse -Force; Write-Host "removed $Root" }
  if ($RemoveModels) {
    $cache = Join-Path $env:USERPROFILE '.cache\huggingface\hub\models--onnx-community--whisper-large-v3-turbo'
    if (Test-Path $cache) { Remove-Item $cache -Recurse -Force; Write-Host "removed $cache" }
  }
  Write-Host 'Uninstalled. (Remove the mod itself with: claude plugin uninstall push-to-talk)'
  exit 0
}

# --- 1. Python ---------------------------------------------------------------
Step 'Looking for Python 3.9+'
$base = $null
$candidates = @()
if ($Python) { $candidates += ,@($Python) }
$candidates += ,@('py', '-3')
$candidates += ,@('python')
foreach ($c in $candidates) {
  try {
    $exe = $c[0]; $rest = @($c | Select-Object -Skip 1)
    $v = & $exe @rest -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null
    if ($LASTEXITCODE -eq 0 -and $v -and [version]$v -ge [version]'3.9') { $base = $c; break }
  } catch {}
}
if (-not $base) {
  throw 'Python 3.9 or newer was not found. Install it from https://www.python.org/downloads/ (tick "Add to PATH") and run setup.ps1 again.'
}
Write-Host "using: $($base -join ' ')"

# --- 2. venv + packages ------------------------------------------------------
New-Item -ItemType Directory -Force $Root | Out-Null
if (-not (Test-Path $VenvPy)) {
  Step "Creating the Python environment in $Venv"
  $exe = $base[0]; $rest = @($base | Select-Object -Skip 1)
  & $exe @rest -m venv $Venv
  if ($LASTEXITCODE -ne 0) { throw 'venv creation failed' }
}
$runtime = if ($NoGpu) { 'onnxruntime' } else { 'onnxruntime-directml' }
Step "Installing packages ($runtime, numpy, tokenizers, sounddevice, huggingface_hub)"
& $VenvPy -m pip install --disable-pip-version-check -q --upgrade pip
& $VenvPy -m pip install --disable-pip-version-check -q $runtime numpy tokenizers sounddevice huggingface_hub
if ($LASTEXITCODE -ne 0) { throw 'pip install failed' }

# --- 3. Whisper models -------------------------------------------------------
$patterns = @('*.json', 'onnx/encoder_model_int8.onnx', 'onnx/decoder_model_merged_int8.onnx')
if (-not $NoGpu) { $patterns += 'onnx/encoder_model_fp16.onnx' }
$size = if ($NoGpu) { 'about 1.1 GB' } else { 'about 2.4 GB' }
Step "Downloading Whisper large-v3-turbo (ONNX) from Hugging Face: $size (only once)"
$py = "from huggingface_hub import snapshot_download; import sys; print(snapshot_download('$Repo', allow_patterns=sys.argv[1:]))"
& $VenvPy -c $py @patterns
if ($LASTEXITCODE -ne 0) { throw 'model download failed' }

# --- 4. check ----------------------------------------------------------------
Step 'Checking the runtime'
& $VenvPy -c "import onnxruntime as o, sounddevice; print('onnxruntime', o.__version__, o.get_available_providers())"
if ($LASTEXITCODE -ne 0) { throw 'runtime check failed (an app-control policy may block a DLL)' }

# --- 5. standalone helper (optional) -----------------------------------------
if ($Standalone -or $Autostart) {
  Step "Installing the app-wide helper in $App"
  Stop-Standalone
  New-Item -ItemType Directory -Force $App | Out-Null
  Copy-Item (Join-Path $Helper 'ptt.py'), (Join-Path $Helper 'whisper_onnx.py') $App -Force

  $ws = New-Object -ComObject WScript.Shell
  $s = $ws.CreateShortcut($StartLnk)
  $s.TargetPath = $VenvPyw
  $s.Arguments = "`"$App\ptt.py`" --any-app 1 --log `"$Root\ptt.log`""
  $s.WorkingDirectory = $App
  $s.Description = 'Push-to-talk voice input (hold Right Ctrl)'
  $s.Save()
  $t = $ws.CreateShortcut($StopLnk)
  $t.TargetPath = Join-Path $env:WINDIR 'System32\WindowsPowerShell\v1.0\powershell.exe'
  $t.Arguments = "-NoProfile -WindowStyle Hidden -Command `"Get-CimInstance Win32_Process | Where-Object { `$_.Name -like 'python*' -and `$_.CommandLine -like '*claude-ptt*ptt.py*' } | ForEach-Object { Stop-Process -Id `$_.ProcessId -Force }`""
  $t.Save()
  Write-Host "shortcuts: $StartLnk , $StopLnk"

  if ($Autostart) {
    Copy-Item $StartLnk $StartupLnk -Force
    Write-Host "starts at sign-in: $StartupLnk"
  }
  Step 'Starting the app-wide helper'
  Start-Process explorer.exe -ArgumentList "`"$StartLnk`""
}

Write-Host ''
Write-Host 'Done. Hold Right Ctrl, wait for the chime, speak, release.' -ForegroundColor Green
if (-not ($Standalone -or $Autostart)) {
  Write-Host 'The mod starts the helper itself in each Claude Code session (restart open sessions once).'
}
