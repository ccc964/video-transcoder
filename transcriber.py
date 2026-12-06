# -*- coding: utf-8 -*-
"""实时转写：驱动一个常驻 whisper worker，把录制的音频分段变成文字。

为什么要有这一层：
1. faster-whisper 及其模型体积大（GB 级），不适合打进 exe —— 所以外挂
   本机已有的 whisper 环境（用户自建的那个 D:\\workbuddy\\whisper）。
2. 模型加载一次要十几秒，必须常驻，不能每段重新起进程。
3. 录制端只管切音频（core.build_audio_command），这里只负责喂文件和收结果。

对外只有三件事：start() / feed(path) / stop()，其余全在后台线程里。
"""
import json
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path

import core

WORKER = Path(__file__).parent / "tools" / "whisper_worker.py"


def find_whisper_python(configured=None):
    """找一个装了 faster_whisper 的 Python。"""
    cands = []
    if configured:
        cands.append(configured)
    cands += [
        r"D:\workbuddy\whisper\venv\Scripts\python.exe",
        str(Path.home() / ".workbuddy" / "whisper" / "venv" / "Scripts" / "python.exe"),
    ]
    for c in cands:
        p = Path(c)
        if not p.is_file():
            continue
        try:
            r = subprocess.run(
                [str(p), "-c", "import faster_whisper;print(faster_whisper.__version__)"],
                capture_output=True, text=True, timeout=25,
                errors="replace", creationflags=core.NO_WINDOW)
            if r.returncode == 0:
                return str(p)
        except Exception:
            continue
    return ""


def find_whisper_model(configured=None):
    """定位本地模型目录。

    优先用本机已下好的完整模型（含 model.bin）。国内连不上 HuggingFace，
    直接传 "large-v3" 会卡在下载上，所以能用本地路径就别让它联网。
    """
    if configured:
        p = Path(configured)
        if (p / "model.bin").is_file():
            return str(p)
    for base in (Path(r"D:\workbuddy\whisper\models"),
                 Path.home() / ".workbuddy" / "whisper" / "models"):
        if base.is_dir():
            for d in sorted(base.iterdir()):
                try:
                    if (d / "model.bin").is_file():
                        return str(d)
                except Exception:
                    continue
    return "large-v3"


class Transcriber:
    """常驻 worker 的薄包装。

    on_text(text, start_sec, end_sec)   — 一段转写完成
    on_log(text)
    """

    def __init__(self, python_exe, model="large-v3", device="cuda",
                 compute="float16", seg_sec=20, hotwords="",
                 on_text=None, on_log=None):
        self.python = python_exe
        self.model = model
        self.device = device
        self.compute = compute
        self.hotwords = hotwords or ""
        self.seg_sec = int(seg_sec)
        self.on_text = on_text or (lambda *a: None)
        self.on_log = on_log or (lambda _s: None)
        self.proc = None
        self.ready = False
        self._out_q = queue.Queue()
        self._th = None
        self._stop = threading.Event()
        self.seq = 0            # 已消费的段序号，用于算时间码
        self.error = ""
        self.lines = []         # [(start_sec, text)]
        self._lock = threading.Lock()

    # ---------- 生命周期 ----------

    def start(self, timeout=90):
        if not self.python or not Path(self.python).is_file():
            self.error = "找不到可用的 whisper Python 环境"
            return False
        if not WORKER.is_file():
            self.error = "缺少 tools/whisper_worker.py"
            return False
        try:
            self.proc = subprocess.Popen(
                [self.python, str(WORKER), self.model, self.device, self.compute,
                 self.hotwords],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, text=True, encoding="utf-8",
                errors="replace", bufsize=1, creationflags=core.NO_WINDOW)
        except Exception as exc:
            self.error = f"启动转写进程失败：{exc}"
            return False

        self._th = threading.Thread(target=self._reader, daemon=True)
        self._th.start()

        # 等 ready（模型加载可能十几秒）
        t0 = time.time()
        while time.time() - t0 < timeout:
            try:
                msg = self._out_q.get(timeout=1.0)
            except queue.Empty:
                if self.proc.poll() is not None:
                    self.error = "转写进程启动后立刻退出"
                    return False
                continue
            if msg.get("ready"):
                self.ready = True
                self.device = msg.get("device", self.device)
                self.on_log(f"转写引擎就绪（{self.model} / {self.device}）")
                return True
            if msg.get("ready") is False:
                self.error = msg.get("error", "转写引擎初始化失败")
                return False
            if msg.get("log"):
                self.on_log(msg["log"])
        self.error = f"转写引擎 {timeout}s 内没就绪"
        return False

    def stop(self):
        self._stop.set()
        p = self.proc
        if p and p.poll() is None:
            try:
                if p.stdin:
                    p.stdin.write("__quit__\n")
                    p.stdin.flush()
            except Exception:
                pass
            try:
                p.wait(timeout=4)
            except Exception:
                try:
                    p.kill()
                except Exception:
                    pass

    # ---------- 后台读取 ----------

    def _reader(self):
        p = self.proc
        if not p or not p.stdout:
            return
        try:
            for line in p.stdout:
                line = line.strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except Exception:
                    continue
                self._out_q.put(msg)
        except Exception:
            pass

    # ---------- 喂数据 ----------

    def feed(self, wav_path):
        """把一个已写完的 wav 送进 worker。"""
        p = self.proc
        if not self.ready or not p or p.poll() is not None:
            return False
        try:
            p.stdin.write(str(wav_path) + "\n")
            p.stdin.flush()
            return True
        except Exception:
            return False

    def drain(self, start_seq=None):
        """取走已完成的结果，返回 [(start_sec, text)]。"""
        out = []
        base = self.seq if start_seq is None else start_seq
        while True:
            try:
                msg = self._out_q.get_nowait()
            except queue.Empty:
                break
            if msg.get("ready") is not None:
                continue
            text = (msg.get("text") or "").strip()
            if not text:
                self.seq += 1
                continue
            start = self.seq * self.seg_sec
            self.seq += 1
            with self._lock:
                self.lines.append((start, text))
                if len(self.lines) > 800:
                    del self.lines[:200]
            out.append((start, text))
            try:
                self.on_text(text, start, start + self.seg_sec)
            except Exception:
                pass
        return out

    def recent(self, n=12):
        with self._lock:
            return list(self.lines)[-n:]


# ---------------------------------------------------------------------------
# 音频分段监控：录制时把 audio 目录里「已写完」的 wav 依次喂给转写引擎
# ---------------------------------------------------------------------------

class AudioPump:
    """盯住 audio_dir，把新出现的、大小稳定的 wav 递给 transcriber。

    on_line(start_sec, text) 每出一段就回调一次（用于写本场的 txt）。
    """

    def __init__(self, audio_dir, transcriber, on_line=None, on_log=None):
        self.dir = Path(audio_dir)
        self.tr = transcriber
        self.on_line = on_line
        self.on_log = on_log or (lambda _s: None)
        self._stop = threading.Event()
        self._th = None
        self.seen = set()
        self.pending = []       # 等大小稳定的候选

    def start(self):
        self._th = threading.Thread(target=self._run, name="vt-pump", daemon=True)
        self._th.start()
        return True

    def stop(self):
        self._stop.set()

    def _run(self):
        while not self._stop.is_set():
            try:
                files = sorted(self.dir.glob("seg_*.wav"))
            except Exception:
                files = []
            # 最后一个可能还在写，跳过
            for f in files[:-1]:
                if f.name in self.seen:
                    continue
                try:
                    s = f.stat().st_size
                except Exception:
                    continue
                if s < 4000:
                    continue
                self.pending.append((f, s))
                self.seen.add(f.name)
            # 稍等再确认大小（防止读到半截）
            if self.pending:
                time.sleep(0.4)
                for item in list(self.pending):
                    self.pending.remove(item)
                    f, s0 = item
                    try:
                        if f.stat().st_size == s0:
                            self.tr.feed(f)
                    except Exception:
                        continue
            for start, text in self.tr.drain():
                if self.on_line:
                    try:
                        self.on_line(start, text)
                    except Exception:
                        pass
            time.sleep(1.6)
