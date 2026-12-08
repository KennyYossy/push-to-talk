"""Whisper (large-v3-turbo, int8 ONNX) transcription with onnxruntime and numpy only."""
import json
import os

import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer

REPO = "onnx-community/whisper-large-v3-turbo"
SR = 16000
N_FFT = 400
HOP = 160
N_MELS = 128
N_SAMPLES = 30 * SR


def model_dir():
    from huggingface_hub import snapshot_download
    return snapshot_download(REPO, allow_patterns=["*.json"], local_files_only=True)


def _mel_filters(sr=SR, n_fft=N_FFT, n_mels=N_MELS):
    # Slaney-style mel filterbank (librosa default: htk=False, norm="slaney").
    def hz_to_mel(f):
        f = np.asanyarray(f, dtype=np.float64)
        f_sp = 200.0 / 3
        mels = f / f_sp
        min_log_hz = 1000.0
        min_log_mel = min_log_hz / f_sp
        logstep = np.log(6.4) / 27.0
        return np.where(f >= min_log_hz, min_log_mel + np.log(np.maximum(f, 1e-10) / min_log_hz) / logstep, mels)

    def mel_to_hz(m):
        m = np.asanyarray(m, dtype=np.float64)
        f_sp = 200.0 / 3
        freqs = f_sp * m
        min_log_hz = 1000.0
        min_log_mel = min_log_hz / f_sp
        logstep = np.log(6.4) / 27.0
        return np.where(m >= min_log_mel, min_log_hz * np.exp(logstep * (m - min_log_mel)), freqs)

    fftfreqs = np.linspace(0, sr / 2, 1 + n_fft // 2)
    mel_f = mel_to_hz(np.linspace(hz_to_mel(0.0), hz_to_mel(sr / 2), n_mels + 2))
    fdiff = np.diff(mel_f)
    ramps = mel_f[:, None] - fftfreqs[None, :]
    weights = np.zeros((n_mels, len(fftfreqs)))
    for i in range(n_mels):
        lower = -ramps[i] / fdiff[i]
        upper = ramps[i + 2] / fdiff[i + 1]
        weights[i] = np.maximum(0, np.minimum(lower, upper))
    enorm = 2.0 / (mel_f[2: n_mels + 2] - mel_f[:n_mels])
    weights *= enorm[:, None]
    return weights.astype(np.float32)


_MEL = _mel_filters()
_WINDOW = (0.5 - 0.5 * np.cos(2 * np.pi * np.arange(N_FFT) / N_FFT)).astype(np.float32)  # periodic Hann


def log_mel(audio: np.ndarray) -> np.ndarray:
    audio = audio.astype(np.float32)[:N_SAMPLES]
    audio = np.pad(audio, (0, N_SAMPLES - len(audio)))
    padded = np.pad(audio, (N_FFT // 2, N_FFT // 2), mode="reflect")
    n_frames = 1 + (len(padded) - N_FFT) // HOP
    idx = np.arange(N_FFT)[None, :] + HOP * np.arange(n_frames)[:, None]
    frames = padded[idx] * _WINDOW
    power = np.abs(np.fft.rfft(frames, axis=1)) ** 2  # (frames, 201)
    power = power[:-1].T  # drop last frame -> (201, 3000)
    mel = _MEL @ power
    log_spec = np.log10(np.maximum(mel, 1e-10))
    log_spec = np.maximum(log_spec, log_spec.max() - 8.0)
    log_spec = (log_spec + 4.0) / 4.0
    return log_spec[None].astype(np.float32)  # (1, 128, 3000)


class Whisper:
    def __init__(self, language="ja", threads=None, device="cpu", dec_device=None):
        """device: "cpu" (int8) or "gpu" (DirectML, fp16) for the encoder;
        dec_device: the same for the decoder (defaults to device)."""
        d = model_dir()
        dec_device = dec_device or device

        def session(name, dev):
            opts = ort.SessionOptions()
            if threads:
                opts.intra_op_num_threads = threads
            if dev == "gpu":
                opts.enable_mem_pattern = False
                opts.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
                prov = ["DmlExecutionProvider", "CPUExecutionProvider"]
                path = os.path.join(d, "onnx", name + "_fp16.onnx")
            else:
                prov = ["CPUExecutionProvider"]
                path = os.path.join(d, "onnx", name + "_int8.onnx")
            return ort.InferenceSession(path, opts, providers=prov)

        self.enc = session("encoder_model", device)
        self.dec = session("decoder_model_merged", dec_device)
        self.enc_dtype = np.float16 if "float16" in self.enc.get_inputs()[0].type else np.float32
        self.dec_dtype = np.float16 if "float16" in self.dec.get_inputs()[1].type else np.float32
        self.tok = Tokenizer.from_file(os.path.join(d, "tokenizer.json"))
        gen = json.load(open(os.path.join(d, "generation_config.json"), encoding="utf-8"))
        self.eos = gen["eos_token_id"]
        # language: one code ("ja") or several ("ja,en"): with several, each
        # utterance is transcribed in whichever of them Whisper hears.
        self.sot = gen["decoder_start_token_id"]
        self.lang_ids = {c: gen["lang_to_id"][f"<|{c}|>"] for c in language.split(",") if c}
        self.tail = [gen["task_to_id"]["transcribe"], gen["no_timestamps_token_id"]]
        self.last_language = next(iter(self.lang_ids))
        self.suppress = np.array(gen["suppress_tokens"], dtype=np.int64)
        self.begin_suppress = np.array(gen["begin_suppress_tokens"], dtype=np.int64)
        self.first_ts = gen["no_timestamps_token_id"] + 1
        self.past_names = [i.name for i in self.dec.get_inputs() if i.name.startswith("past_key_values")]
        self.n_heads = self.dec.get_inputs()[2].shape[1]
        self.head_dim = self.dec.get_inputs()[2].shape[3]

    def transcribe(self, audio: np.ndarray, max_tokens=224) -> str:
        if len(audio) < SR * 0.2:
            return ""
        hidden = self.enc.run(None, {"input_features": log_mel(audio).astype(self.enc_dtype)})[0]
        hidden = hidden.astype(self.dec_dtype)
        empty = np.zeros((1, self.n_heads, 0, self.head_dim), dtype=self.dec_dtype)
        feeds = {n: empty for n in self.past_names}
        lang = next(iter(self.lang_ids))
        if len(self.lang_ids) > 1:
            probe = dict(feeds)
            probe.update(input_ids=np.array([[self.sot]], dtype=np.int64), encoder_hidden_states=hidden,
                         use_cache_branch=np.array([False]))
            logits = self.dec.run(["logits"], probe)[0][0, -1]
            lang = max(self.lang_ids, key=lambda c: logits[self.lang_ids[c]])
        self.last_language = lang
        ids = np.array([[self.sot, self.lang_ids[lang], *self.tail]], dtype=np.int64)
        out_tokens = []
        enc_kv = None
        for step in range(max_tokens):
            feeds["input_ids"] = ids
            feeds["encoder_hidden_states"] = hidden
            feeds["use_cache_branch"] = np.array([step > 0])
            outs = self.dec.run(None, feeds)
            logits = outs[0][0, -1].astype(np.float32)
            presents = dict(zip([o.name for o in self.dec.get_outputs()][1:], outs[1:]))
            logits[self.suppress] = -np.inf
            logits[self.first_ts:] = -np.inf
            if step == 0:
                logits[self.begin_suppress] = -np.inf
            nxt = int(np.argmax(logits))
            if nxt == self.eos:
                break
            out_tokens.append(nxt)
            if enc_kv is None:
                enc_kv = {k: v for k, v in presents.items() if ".encoder." in k}
            for k, v in presents.items():
                pk = k.replace("present.", "past_key_values.")
                feeds[pk] = enc_kv[k] if ".encoder." in k else v
            ids = np.array([[nxt]], dtype=np.int64)
            # stop runaway repetition
            if len(out_tokens) > 30 and len(set(out_tokens[-30:])) <= 2:
                break
        return self.tok.decode(out_tokens, skip_special_tokens=True).strip()


if __name__ == "__main__":
    import sys
    import time
    import wave

    with wave.open(sys.argv[1]) as w:
        sr = w.getframerate()
        ch = w.getnchannels()
        data = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768
    if ch > 1:
        data = data.reshape(-1, ch).mean(axis=1)
    if sr != SR:
        t = np.arange(0, len(data) / sr, 1 / SR)
        data = np.interp(t, np.arange(len(data)) / sr, data).astype(np.float32)
    t0 = time.time()
    m = Whisper()
    print("load", round(time.time() - t0, 1), "s")
    for _ in range(2):
        t0 = time.time()
        print(m.transcribe(data), round(time.time() - t0, 1), "s")
