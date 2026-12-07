# -*- coding: utf-8 -*-
"""常驻转写 worker：stdin 收 wav 路径，stdout 回 JSON 转写结果。

由主程序（transcriber.py）用**外部 Python** 启动 —— 这样 faster-whisper
和模型都不必打进 exe，也能直接用本机已有的 whisper 环境。

模型只加载一次，之后逐段转写，避免每段都重新加载。
通信协议：一行一个 JSON，便于流式解析。
"""
import json
import os
import sys
import sysconfig
from pathlib import Path


def _force_utf8_io():
    """标准输入输出钉死成 UTF-8。

    中文 Windows 上 stdout 默认 GBK，主程序按 UTF-8 解码，
    两边错配就会把中文转写结果变成一串「�」。
    """
    for stream in (sys.stdin, sys.stdout):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


_force_utf8_io()


def _inject_cuda_libs():
    """把 venv 里 nvidia/*/bin 加进 DLL 搜索路径。

    ctranslate2 不会自己去 site-packages 里找 cuBLAS/cuDNN，缺了会报
    "Library cublas64_12.dll is not found"。必须在 import ctranslate2 之前做。
    """
    try:
        purelib = Path(sysconfig.get_paths().get("purelib", ""))
    except Exception:
        return
    if not purelib.is_dir():
        return
    for sub in ("cublas", "cudnn", "cuda_nvrtc", "cuda_runtime"):
        d = purelib / "nvidia" / sub / "bin"
        if d.is_dir():
            os.environ["PATH"] = str(d) + os.pathsep + os.environ.get("PATH", "")
            try:
                os.add_dll_directory(str(d))
            except Exception:
                pass


_inject_cuda_libs()


# Whisper 在无语音/静音段会编出这些固定句子（已知幻觉，不是源里的内容）
HALLUCINATION_MARKERS = (
    "欢迎订阅我的频道", "请不吝点赞", "订阅转发打赏", "明镜与点点",
    "优优独播剧场", "字幕由", "amara.org", "谢谢观看", "感谢观看",
    "请订阅", "下集再见",
)


def _is_hallucination(text):
    if not text:
        return True
    low = text.lower().replace(" ", "")
    for m in HALLUCINATION_MARKERS:
        if m.lower().replace(" ", "") in low:
            return True
    return False


def _emit(obj):
    # ensure_ascii=True：中文转成 \uXXXX，全 ASCII，输出编码再变也不会坏
    sys.stdout.write(json.dumps(obj, ensure_ascii=True) + "\n")
    sys.stdout.flush()


def main():
    args = sys.argv[1:]
    model_name = args[0] if args else "large-v3"
    device = args[1] if len(args) > 1 else "cuda"
    compute = args[2] if len(args) > 2 else "float16"
    hotwords = args[3] if len(args) > 3 else ""
    # initial_prompt 用来压住专有名词的同音错字（正茶司→郑察司 这类）
    prompt = hotwords.strip() or None

    try:
        from faster_whisper import WhisperModel
    except Exception as exc:
        _emit({"ready": False, "error": f"faster_whisper 未安装：{exc}"})
        return 1

    try:
        model = WhisperModel(model_name, device=device, compute_type=compute)
    except Exception as exc:
        # CUDA 不可用时退回 CPU/int8，别让整个功能不可用
        try:
            _emit({"log": f"GPU 加载失败，改用 CPU：{exc}"})
            model = WhisperModel(model_name, device="cpu", compute_type="int8")
            device = "cpu"
        except Exception as exc2:
            _emit({"ready": False, "error": f"模型加载失败：{exc2}"})
            return 1

    _emit({"ready": True, "model": model_name, "device": device})

    for line in sys.stdin:
        path = line.strip()
        if not path:
            continue
        if path == "__quit__":
            break
        if not os.path.isfile(path):
            continue
        try:
            segments, info = model.transcribe(
                path, language="zh", vad_filter=True, beam_size=1,
                initial_prompt=prompt,
                condition_on_previous_text=False)
            text = "".join(s.text for s in segments).strip()
            if _is_hallucination(text):
                text = ""
            _emit({"path": path, "text": text})
        except Exception as exc:
            _emit({"path": path, "error": str(exc)})

    _emit({"bye": True})
    return 0


if __name__ == "__main__":
    sys.exit(main())
