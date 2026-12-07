# -*- coding: utf-8 -*-
"""实时转写：驱动常驻 ASR worker，把录音频分段变成文字。

三种引擎，按机器能力选（详见 probe_engines）：
- sensevoice：239MB，纯 CPU 跑 55 倍实时，没有显卡也能用
- qwen3     ：4.7GB，需要 GPU，中文专名最准（易武弯弓/汤感 这类不会错）
- whisper   ：3GB，GPU 或 CPU 都能跑，中文专名偏弱

为什么外挂而不打包：
1. 模型都是 GB 级，塞进 exe 会让体积从 13MB 涨到几 GB
2. 模型加载一次要十几秒，必须常驻进程，不能每段重起
3. 各引擎依赖互相冲突（torch / ctranslate2 / onnxruntime），必须各自独立 venv

对外只有三件事：start() / feed(path) / stop()，其余全在后台线程里。
"""
import json
import os
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path

import core

APP = Path(__file__).parent
WORKER = APP / "tools" / "asr_worker.py"
HOME = Path.home()



def _site_packages(py):
    """从 python.exe 推出 venv 的 site-packages 目录。"""
    p = Path(py)
    root = p.parent.parent          # .../venv/Scripts/python.exe → .../venv
    for sub in ("Lib/site-packages", "lib/site-packages"):
        d = root / sub
        if d.is_dir():
            return d
    return None


def _has_pkg(py, pkg):
    """只看包在不在，不真的 import。

    真的 import qwen_asr 会把 torch 拖起来，要十几秒 —— 探测三个引擎
    就要半分钟，界面会以为卡死。文件存在就够了，跑不起来 worker 会报错。
    """
    sp = _site_packages(py)
    if not sp:
        return False
    if (sp / pkg).is_dir():
        return True
    return (sp / f"{pkg}.py").is_file() or (sp / f"{pkg}.pth").is_file()


def _first_file(paths, name_pattern="*"):
    for base in paths:
        b = Path(base)
        if not b.is_dir():
            continue
        hits = sorted(b.glob(name_pattern))
        if hits:
            return str(hits[0])
    return ""


def find_whisper_python(configured=None):
    """找一个装了 faster_whisper 的 Python。"""
    cands = [configured] if configured else []
    cands += [r"D:\workbuddy\whisper\venv\Scripts\python.exe",
              str(HOME / ".workbuddy" / "whisper" / "venv" / "Scripts" / "python.exe")]
    for c in cands:
        p = Path(c)
        if p.is_file() and _has_pkg(p, "faster_whisper"):
            return str(p)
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
    hit = _first_file([r"D:\workbuddy\whisper\models",
                       HOME / ".workbuddy" / "whisper" / "models"], "*/model.bin")
    return str(Path(hit).parent) if hit else "large-v3"


# ---------------------------------------------------------------------------
# 三引擎探测：谁装好了、装在哪、用什么参数
# ---------------------------------------------------------------------------

# 一键搭建的目标位置（sensevoice 装这里）
# 源码运行时在项目下；打包成 exe 后 exe 可能在桌面等只读位置，
# 所以还要看 %LOCALAPPDATA%
def _sensevoice_dirs():
    cands = [APP / "engine" / "sensevoice"]
    local = os.environ.get("LOCALAPPDATA")
    if local:
        cands.append(Path(local) / "LiveRec" / "engine" / "sensevoice")
    home = Path.home()
    cands.append(home / ".live-rec" / "engine" / "sensevoice")
    return cands


# 本机已有的 qwen3 环境
QWEN_DIRS = [r"D:\workbuddy\qwen-asr",
             str(HOME / ".workbuddy" / "qwen-asr")]


def probe_engines():
    """返回可用引擎列表，按推荐顺序排（Qwen3 → SenseVoice → Whisper）。

    每项：{id, label, ok, reason, python, model, tokens, engine_dir,
           device, compute, threads, note}
    """
    qwen = []
    cpu = []
    other = []

    # ---- SenseVoice：最轻，纯 CPU（没显卡时的默认备胎）----
    py = model = tokens = None
    reason = ""
    for base in _sensevoice_dirs():
        p = base / "venv" / "Scripts" / "python.exe"
        m = base / "models" / "model.int8.onnx"
        t = base / "models" / "tokens.txt"
        if p.is_file() and m.is_file() and t.is_file():
            py, model, tokens = p, m, t
            break
    if py is None:
        reason = "还没搭建（点设置里的「一键搭建」）"
    elif not _has_pkg(py, "sherpa_onnx"):
        reason = "环境里没有 sherpa_onnx"
    cpu.append({
        "id": "sensevoice", "label": "SenseVoice（CPU · 最快）",
        "ok": py is not None and not reason,
        "reason": reason,
        "python": str(py or ""), "model": str(model or ""),
        "tokens": str(tokens or ""),
        "engine_dir": "", "device": "", "compute": "", "threads": 4,
        "note": "239 MB · 纯 CPU 55× 实时" if py is not None and not reason else "",
    })

    # ---- Qwen3-ASR：精度最高，要 GPU（默认首选）----
    for d in QWEN_DIRS:
        base = Path(d)
        if not (base / "whisper_compat.py").is_file():
            continue
        py = base / "venv" / "Scripts" / "python.exe"
        mdir = base / "models" / "Qwen3-ASR-1.7B"
        if not mdir.is_dir() or not (mdir / "model.safetensors").is_file():
            # 权重可能叫别的名字，只要有 config.json + 权重就算
            if not (mdir / "config.json").is_file():
                continue
        ok = py.is_file() and _has_pkg(py, "qwen_asr")
        qwen.append({
            "id": "qwen3", "label": "Qwen3-ASR-1.7B（GPU · 最准）",
            "ok": ok, "reason": "" if ok else "环境不完整",
            "python": str(py), "model": str(mdir), "tokens": "",
            "engine_dir": str(base), "device": "cuda:0", "compute": "",
            "threads": 0,
            "note": "4.7 GB · 中文专名最准 · 需 GPU" if ok else "",
        })
        break

    # ---- Whisper：兜底，GPU/CPU 都能跑 ----
    py = find_whisper_python()
    if py:
        model = find_whisper_model()
        ok = str(model) != "large-v3" or True
        other.append({
            "id": "whisper", "label": "Whisper large-v3（GPU/CPU）",
            "ok": True, "reason": "",
            "python": py, "model": str(model), "tokens": "",
            "engine_dir": "", "device": "cuda", "compute": "float16",
            "threads": 0,
            "note": "3 GB · 通用，中文专名偏弱",
        })
    else:
        other.append({
            "id": "whisper", "label": "Whisper large-v3（GPU/CPU）",
            "ok": False, "reason": "没找到 faster-whisper 环境",
            "python": "", "model": "", "tokens": "", "engine_dir": "",
            "device": "", "compute": "", "threads": 0, "note": "",
        })

    return qwen + cpu + other


# 默认优先级：Qwen3 走显卡、中文专名最准 → 没装就退到纯 CPU 的 SenseVoice
# → 最后才是 Whisper（通用，但中文专名偏弱）。
# 用户在设置里明确选过的引擎写在配置的 asr_engine 里，优先听用户的。
ENGINE_PRIORITY = ("qwen3", "sensevoice", "whisper")


def pick_engine(engines, prefer=""):
    """挑一个可用引擎。

    prefer 是用户明确选的：能用就用它。
    不能用（没装 / 环境不完整）就按 ENGINE_PRIORITY 往下退 ——
    而不是随手拿列表第一个，否则「没装 Qwen 就该改用 CPU」这条就不成立。
    """
    usable = [e for e in engines if e["ok"]]
    if not usable:
        return None
    if prefer:
        for e in usable:
            if e["id"] == prefer:
                return e
    for eid in ENGINE_PRIORITY:
        for e in usable:
            if e["id"] == eid:
                return e
    return usable[0]



class Transcriber:
    """常驻 worker 的薄包装。

    spec 来自 probe_engines()，决定用哪个引擎、哪个 Python、哪份模型。
    on_text(text, start_sec, end_sec)   — 一段转写完成
    on_log(text)
    """

    def __init__(self, spec, seg_sec=20, hotwords="",
                 on_text=None, on_log=None):
        self.spec = dict(spec or {})
        self.engine = self.spec.get("id") or "whisper"
        self.python = self.spec.get("python") or ""
        self.model = self.spec.get("model") or ""
        self.tokens = self.spec.get("tokens") or ""
        self.engine_dir = self.spec.get("engine_dir") or ""
        self.device = self.spec.get("device") or ""
        self.compute = self.spec.get("compute") or ""
        self.threads = int(self.spec.get("threads") or 0)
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
        self.load_sec = 0.0
        self.last_ms = 0        # 最近一段的耗时，用于估算实时倍率
        self.busy = False       # 有任务在队列里等着出结果

    # ---------- 生命周期 ----------

    def start(self, timeout=90):
        if not self.python or not Path(self.python).is_file():
            self.error = f"找不到 {self.engine} 的 Python 环境"
            return False
        if not WORKER.is_file():
            self.error = "缺少 tools/asr_worker.py"
            return False

        cmd = [self.python, str(WORKER), "--engine", self.engine]
        if self.model:
            cmd += ["--model", self.model]
        if self.tokens:
            cmd += ["--tokens", self.tokens]
        if self.device:
            cmd += ["--device", self.device]
        if self.compute:
            cmd += ["--compute", self.compute]
        if self.engine_dir:
            cmd += ["--engine-dir", self.engine_dir]
        if self.threads:
            cmd += ["--threads", str(self.threads)]
        if self.hotwords:
            cmd += ["--hotwords", self.hotwords]

        # 子进程的环境：钉死 UTF-8。
        # 中文 Windows 上 Python 的 stdout 默认 GBK，主程序这边按 UTF-8 解码，
        # 两边错配的结果就是满屏「�」。stdin 方向同理 —— 中文 wav 路径会被读错，
        # worker 找不到文件就直接跳过，take() 永远等不到结果。
        env = dict(os.environ)
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"

        try:
            self.proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, text=True, encoding="utf-8",
                errors="replace", bufsize=1, creationflags=core.NO_WINDOW,
                env=env)
        except Exception as exc:
            self.error = f"启动转写进程失败：{exc}"
            return False

        self._th = threading.Thread(target=self._reader, daemon=True)
        self._th.start()

        # 等 ready（模型加载可能十几秒，qwen3 首次更久）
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
                self.load_sec = float(msg.get("load_sec") or 0)
                self.on_log(
                    f"转写引擎就绪（{self.engine} / {self.device} / "
                    f"加载 {self.load_sec:.1f}s）")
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
            self.busy = True
            return True
        except Exception:
            return False

    def take(self, path, timeout=600):
        """等某个文件的结果出来，返回 (text, segments)。

        给「视频转写」用：它要拿到带时间戳的分段自己写字幕，
        不能走 drain()（那是实时转写按顺序消费的）。
        """
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                msg = self._out_q.get(timeout=1.0)
            except queue.Empty:
                continue
            if msg.get("ready") is not None or msg.get("bye"):
                continue
            if msg.get("path") != path:
                continue
            self.busy = False
            if msg.get("error"):
                raise RuntimeError(msg["error"])
            return (msg.get("text") or ""), (msg.get("segments") or [])
        self.busy = False
        raise TimeoutError(f"转写超时（{timeout}s）")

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
            if msg.get("ms"):
                self.last_ms = int(msg["ms"])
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
