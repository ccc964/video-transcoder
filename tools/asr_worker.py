# -*- coding: utf-8 -*-
"""通用 ASR worker：stdin 收 wav 路径，stdout 回 JSON 结果。

一个脚本支持三种引擎，靠 --engine 切换。放在外部 Python 里跑，
模型和依赖都不进 exe —— 这是「一键搭建」能成立的前提。

    python asr_worker.py --engine sensevoice --model model.int8.onnx --tokens tokens.txt
    python asr_worker.py --engine qwen3 --engine-dir D:\\workbuddy\\qwen-asr --device cuda:0
    python asr_worker.py --engine whisper --model large-v3 --device cuda --compute float16

统一协议：一行一个 JSON。
  就绪      {"ready": true, "engine": "...", "device": "...", "load_sec": 1.2}
  日志      {"log": "..."}
  结果      {"path": "...", "text": "..."}
  失败      {"path": "...", "error": "..."}
"""
import argparse
import json
import os
import sys
import time


def _force_utf8_io():
    """把标准输入输出钉死成 UTF-8。

    中文 Windows 上 Python 的 stdout 默认用 GBK(cp936)，而主程序那边按 UTF-8
    解码 —— 两边一错配，中文转写结果就变成一串「�」。
    钉死编码 + 输出纯 ASCII 的 JSON，两头都不会再错。
    """
    for stream in (sys.stdin, sys.stdout):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


_force_utf8_io()

# Whisper 在无语音时爱编这几句；Qwen/SenseVoice 偶尔也抄过去
HALLUCINATION_MARKERS = (
    "欢迎订阅我的频道", "请不吝点赞", "订阅转发打赏", "明镜与点点",
    "优优独播剧场", "字幕由", "amara.org", "谢谢观看", "感谢观看",
    "请订阅", "下集再见",
)


def _emit(obj):
    # ensure_ascii=True：中文转成 \uXXXX，全是 ASCII 字符，
    # 输出编码再怎么变都不会坏
    sys.stdout.write(json.dumps(obj, ensure_ascii=True) + "\n")
    sys.stdout.flush()


def _is_hallucination(text):
    if not text:
        return True
    low = text.lower().replace(" ", "")
    return any(m.lower().replace(" ", "") in low for m in HALLUCINATION_MARKERS)


def _inject_cuda_libs():
    """ctranslate2 不会自己去 site-packages 找 cuBLAS/cuDNN。"""
    try:
        import sysconfig
        purelib = sysconfig.get_paths().get("purelib", "")
    except Exception:
        return
    for sub in ("cublas", "cudnn", "cuda_nvrtc", "cuda_runtime"):
        d = os.path.join(purelib, "nvidia", sub, "bin")
        if os.path.isdir(d):
            os.environ["PATH"] = d + os.pathsep + os.environ.get("PATH", "")
            try:
                os.add_dll_directory(d)
            except Exception:
                pass


# --------------------------------------------------------------------------
# 三种引擎：都实现 load() 和 transcribe(wav) -> str
# --------------------------------------------------------------------------

class WhisperEngine:
    name = "whisper"

    def __init__(self, a):
        _inject_cuda_libs()
        from faster_whisper import WhisperModel
        self.m = WhisperModel(a.model or "large-v3", device=a.device or "cuda",
                              compute_type=a.compute or "float16")
        self.hotwords = a.hotwords or ""
        self.device = f"{a.device}/{a.compute}"

    def transcribe(self, wav, want_ts=True):
        segs, _info = self.m.transcribe(
            wav, language="zh", vad_filter=True, beam_size=1,
            initial_prompt=(self.hotwords or None),
            condition_on_previous_text=False)
        out = []
        text = []
        for s in segs:
            t = (s.text or "").strip()
            if not t:
                continue
            text.append(t)
            out.append([round(float(s.start), 3), round(float(s.end), 3), t])
        return "".join(text).strip(), out


class Qwen3Engine:
    name = "qwen3"

    def __init__(self, a):
        d = a.engine_dir or ""
        if d and d not in sys.path:
            sys.path.insert(0, d)
        try:
            from whisper_compat import load, DEFAULT_MODEL
        except Exception as exc:
            raise RuntimeError(f"在 {d} 里找不到 whisper_compat.py：{exc}")
        self.m = load(model=a.model or DEFAULT_MODEL, device=a.device or "cuda:0")
        self.hotwords = a.hotwords or ""
        self.device = self.m.device

    def transcribe(self, wav, want_ts=True):
        """want_ts 必须为真，否则拿不到时间戳 —— 字幕文件(.srt)就是空的。

        qwen-asr 的兼容层只在 word_timestamps=True 时才跑对齐器、才建分段。
        """
        r = self.m.transcribe(wav, language="zh", word_timestamps=want_ts,
                              hotwords=(self.hotwords or None))
        text = "".join(s.text for s in r.segments).strip()
        out = []
        if want_ts:
            for s in r.segments:
                t = (getattr(s, "text", "") or "").strip()
                if t:
                    out.append([round(float(s.start), 3), round(float(s.end), 3), t])
        return text, out


class SenseVoiceEngine:
    name = "sensevoice"

    def __init__(self, a):
        import sherpa_onnx
        if not a.model or not os.path.isfile(a.model):
            raise RuntimeError(f"找不到 SenseVoice 模型：{a.model}")
        if not a.tokens or not os.path.isfile(a.tokens):
            raise RuntimeError(f"找不到 tokens.txt：{a.tokens}")
        self.rec = sherpa_onnx.OfflineRecognizer.from_sense_voice(
            model=a.model, tokens=a.tokens,
            num_threads=max(1, int(a.threads or 4)),
            use_itn=True, language="zh", debug=False)
        self.device = "cpu"

    def transcribe(self, wav, want_ts=True):
        import wave
        import numpy as np
        with wave.open(wav, "rb") as f:
            if f.getframerate() != 16000 or f.getnchannels() != 1:
                raise RuntimeError(
                    f"需要 16k 单声道 wav，实际 {f.getframerate()}Hz/{f.getnchannels()}ch")
            raw = f.readframes(f.getnframes())
            dur = f.getnframes() / 16000.0
        smp = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
        s = self.rec.create_stream()
        s.accept_waveform(16000, smp)
        self.rec.decode_stream(s)
        text = (s.result.text or "").strip()
        # 非自回归模型没有词级时间戳，整段算一个区间
        segs = [[0.0, round(dur, 3), text]] if text else []
        return text, segs


ENGINES = {
    "whisper": WhisperEngine,
    "qwen3": Qwen3Engine,
    "sensevoice": SenseVoiceEngine,
}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--engine", default="whisper", choices=list(ENGINES))
    ap.add_argument("--model", default="")
    ap.add_argument("--tokens", default="")
    ap.add_argument("--device", default="")
    ap.add_argument("--compute", default="")
    ap.add_argument("--hotwords", default="")
    ap.add_argument("--engine-dir", dest="engine_dir", default="")
    ap.add_argument("--threads", type=int, default=4)
    a = ap.parse_args()

    t0 = time.time()
    try:
        eng = ENGINES[a.engine](a)
    except Exception as exc:
        _emit({"ready": False, "engine": a.engine, "error": str(exc)})
        return 1

    _emit({"ready": True, "engine": a.engine,
           "device": getattr(eng, "device", ""),
           "load_sec": round(time.time() - t0, 2)})

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        if line == "__quit__":
            break
        if not os.path.isfile(line):
            continue
        try:
            t = time.time()
            text, segs = eng.transcribe(line, want_ts=True)
            if _is_hallucination(text):
                text = ""
                segs = []
            _emit({"path": line, "text": text, "segments": segs,
                   "ms": int((time.time() - t) * 1000)})
        except Exception as exc:
            _emit({"path": line, "error": str(exc)})

    _emit({"bye": True})
    return 0


if __name__ == "__main__":
    sys.exit(main())
