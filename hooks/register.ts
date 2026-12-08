import type { Register } from 'claude-code'

// Virtual-key codes for the keys offered in userConfig.
const KEYS: Record<string, number> = {
  'Right Ctrl': 0xa3,
  'Right Alt': 0xa5,
  Muhenkan: 0x1d,
  Henkan: 0x1c,
  F8: 0x77,
  F9: 0x78,
}

const LABELS: Record<string, string | undefined> = {
  ready: undefined,
  loading: '🎙 音声入力: モデル読み込み中…',
  rec: '🎙 録音中… (離すと送信)',
  transcribing: '⏳ 文字起こし中…',
  sent: undefined,
  empty: undefined,
  cancel: undefined,
}

export const register: Register = (on, options) => {
  const keyName = typeof options.key === 'string' && options.key in KEYS ? options.key : 'Right Ctrl'
  const autoSend = options.autoSend !== false
  const useWindows = options.engine === 'Windows'
  const micAlwaysOn = options.micAlwaysOn === true
  const pythonOption = typeof options.python === 'string' ? options.python.trim() : ''
  const allApps = options.apps === 'All apps'

  const SETUP_HINT =
    '音声入力のセットアップが必要です: このmodの setup.ps1 を実行してください (README参照)'

  on('session.start', async ($, e, next) => {
    const started = await next(e)
    if ((await $.env.get('OS')) !== 'Windows_NT') {
      $.ui.log('push-to-talk: Windows only; not started', { to: 'debug' })
      return started
    }

    // The helper holds a machine-wide lock, so only one session runs it at a
    // time; the others retry and take over when that session closes.
    // The mod's own venv (onnxruntime-directml for the GPU) when it exists,
    // unless the person named a Python in the settings.
    let python = pythonOption
    if (!python) {
      const home = await $.env.get('USERPROFILE')
      const venv = home ? `${home}/.claude-ptt/venv/Scripts/python.exe` : ''
      python = venv && (await $.fs.exists(venv)) ? venv : 'python'
    }

    void (async () => {
      let toldReady = false
      let toldError = false
      for (;;) {
        let lastWord = ''
        try {
          const child = $.process.spawn({
            argv: useWindows
              ? [
                  'powershell.exe', '-NoProfile', '-NonInteractive', '-Sta',
                  '-ExecutionPolicy', 'Bypass',
                  '-File', `${$.plugin.root}/helper/ptt.ps1`,
                  '-Vk', String(KEYS[keyName] ?? 0xa3),
                  '-AutoSend', autoSend ? '1' : '0',
                ]
              : [
                  python, '-u', `${$.plugin.root}/helper/ptt.py`,
                  '--vk', String(KEYS[keyName] ?? 0xa3),
                  '--send', autoSend ? '1' : '0',
                  '--mic-always-on', micAlwaysOn ? '1' : '0',
                  '--any-app', allApps ? '1' : '0',
                ],
            env: { PYTHONIOENCODING: 'utf-8' },
          })
          let pending = ''
          for await (const { text } of child) {
            pending += text
            const lines = pending.split(/\r?\n/)
            pending = lines.pop() ?? ''
            for (const raw of lines) {
              const line = raw.trim()
              if (!line) continue
              lastWord = line.split(' ')[0] ?? ''
              if (lastWord === 'ready' && !toldReady) {
                toldReady = true
                const where = allApps ? 'どのアプリでも' : 'Claudeで'
                $.ui.toast(`音声入力: ${where} ${keyName} を押している間録音、離すと入力`)
              } else if (lastWord === 'error') {
                const needsSetup = /onnxruntime|numpy|tokenizers|sounddevice|huggingface|No module|LocalEntryNotFound|snapshot|not found/i.test(line)
                if (!toldError) $.ui.toast(needsSetup ? SETUP_HINT : `音声入力エラー: ${line.slice(6)}`)
                toldError = true
                $.ui.log(`push-to-talk: ${line}`, { to: 'debug' })
              }
              if (lastWord in LABELS) $.ui.status(LABELS[lastWord])
            }
          }
        } catch (err) {
          // Python itself could not start: nothing set up yet.
          $.ui.log(`push-to-talk: helper failed: ${String(err)}`, { to: 'debug' })
          if (!toldError && !useWindows) $.ui.toast(SETUP_HINT)
          toldError = true
          lastWord = 'error'
        }
        $.ui.status(undefined)
        try {
          await $.clock.sleep(lastWord === 'busy' ? 15000 : lastWord === 'error' ? 60000 : 5000)
        } catch {
          return // module unloaded
        }
      }
    })()

    return started
  })
}
