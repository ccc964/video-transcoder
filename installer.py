# -*- coding: utf-8 -*-
"""一键搭建转写引擎。

模型和依赖都不进 exe（400MB 起），用户点了才下、才装。
流程全程有进度反馈，否则下载 239MB 看着就像卡死。

SenseVoice（CPU 档）要装的东西：
  1. 一个独立 venv        —— 避免和主程序依赖打架
  2. sherpa-onnx + numpy  —— 纯预编译 wheel，不用编译器
  3. model.int8.onnx     —— 239MB 量化模型
     tokens.txt           —— 词表
"""
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

import core

PIP_INDEX = "https://pypi.tuna.tsinghua.edu.cn/simple"
MODEL_REPO = ("https://hf-mirror.com/csukuangfj/"
              "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17/resolve/main")
MODEL_FILES = [("model.int8.onnx", 239233841), ("tokens.txt", 315894)]
NEEDED_PKGS = ["sherpa-onnx", "numpy"]


def default_root():
    """默认安装位置：%LOCALAPPDATA%\\LiveRec\\engine\\sensevoice"""
    local = os.environ.get("LOCALAPPDATA") or str(Path.home())
    return Path(local) / "LiveRec" / "engine" / "sensevoice"


def find_python():
    """找一个 Python 3.9+。返回命令行 list（可能带 py -3 前缀）。"""
    cands = []
    py_exe = shutil.which("py")
    if py_exe:
        cands.append([py_exe, "-3"])
    cands.append([shutil.which("python") or "python"])
    cands.append([shutil.which("python3") or "python3"])
    # 常见安装位置（含用户自己装过的）
    for base in (Path("C:/Python312"), Path("C:/Python311"), Path("C:/Python310"),
                 Path(os.environ.get("LOCALAPPDATA", "")) / "Programs/Python"):
        if base.is_dir():
            for d in sorted(base.glob("Python3*"), reverse=True):
                exe = d / "python.exe"
                if exe.is_file():
                    cands.append([str(exe)])

    for cmd in cands:
        try:
            r = subprocess.run(
                cmd + ["-c", "import sys;print(sys.version_info[0]*100+sys.version_info[1])"],
                capture_output=True, text=True, timeout=20,
                errors="replace", creationflags=core.NO_WINDOW)
            if r.returncode == 0:
                ver = int(r.stdout.strip() or 0)
                if ver >= 309:      # 3.9+
                    return cmd
        except Exception:
            continue
    return None


def _run(cmd, timeout=1800, on_log=None, cwd=None):
    """跑一个子进程，把输出逐行交给 on_log。"""
    p = subprocess.Popen([str(c) for c in cmd], stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                         errors="replace", bufsize=1, cwd=cwd,
                         creationflags=core.NO_WINDOW)
    out = []
    try:
        for line in p.stdout:
            line = line.rstrip()
            if line:
                out.append(line)
                if on_log:
                    on_log(line)
    finally:
        p.wait()
    return p.returncode, out


def download(url, dest, total, on_progress=None, on_log=None):
    """带进度的下载。"""
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": "LiveRec/1.0"})
    with urllib.request.urlopen(req, timeout=60) as r, open(tmp, "wb") as f:
        got = 0
        t0 = time.time()
        while True:
            chunk = r.read(256 * 1024)
            if not chunk:
                break
            f.write(chunk)
            got += len(chunk)
            if on_progress:
                speed = got / max(0.01, time.time() - t0) / 1048576
                on_progress(got, total, speed)
    if tmp.stat().st_size < total * 0.98:
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"下载不完整：{dest.name}")
    tmp.replace(dest)
    return dest


class Installer:
    """后台安装 + 进度。界面轮询 status()。"""

    def __init__(self, on_log=None):
        self.on_log = on_log or (lambda _s: None)
        self.lock = threading.Lock()
        self.state = "idle"       # idle / running / done / failed
        self.step = ""
        self.pct = 0
        self.error = ""
        self.engine = ""
        self.root = str(default_root())
        self._th = None

    def status(self):
        with self.lock:
            return {"state": self.state, "step": self.step, "pct": self.pct,
                    "error": self.error, "engine": self.engine,
                    "root": self.root}

    def _set(self, step=None, pct=None, state=None, error=None):
        with self.lock:
            if step is not None:
                self.step = step
            if pct is not None:
                self.pct = int(pct)
            if state is not None:
                self.state = state
            if error is not None:
                self.error = error

    def start(self, engine="sensevoice"):
        with self.lock:
            if self.state == "running":
                return {"ok": False, "error": "正在安装中"}
        self.engine = engine
        self._th = threading.Thread(target=self._run, daemon=True)
        self._th.start()
        return {"ok": True}

    # ---------------- 实际流程 ----------------

    def _run(self):
        try:
            self._set(state="running", step="检查系统 Python", pct=2, error="")
            py = find_python()
            if not py:
                raise RuntimeError(
                    "没找到 Python 3.9 及以上版本。\n"
                    "请到 https://www.python.org/downloads/ 安装（安装时勾选 "
                    "「Add Python to PATH」），然后再点一次一键搭建。")
            self.on_log(f"用到的 Python：{' '.join(py)}")

            root = default_root()
            venv = root / "venv"
            vpy = venv / "Scripts" / "python.exe"

            # 1) 虚拟环境
            if not vpy.is_file():
                self._set(step="创建独立环境", pct=8)
                code, out = _run(list(py) + ["-m", "venv", str(venv)],
                                 on_log=lambda s: self.on_log(s))
                if code != 0 or not vpy.is_file():
                    raise RuntimeError("创建虚拟环境失败：\n" + "\n".join(out[-6:]))
            else:
                self._set(step="复用已有环境", pct=8)
            self.on_log(f"环境位置：{venv}")

            # 2) 依赖
            self._set(step="安装依赖 sherpa-onnx", pct=15)
            code, out = _run(
                [str(vpy), "-m", "pip", "install", "-q", "--disable-pip-version-check",
                 "-i", PIP_INDEX] + NEEDED_PKGS,
                on_log=lambda s: self.on_log(s))
            if code != 0:
                raise RuntimeError("安装依赖失败：\n" + "\n".join(out[-8:]))

            # 3) 模型
            models = root / "models"
            models.mkdir(parents=True, exist_ok=True)
            total_all = sum(sz for _n, sz in MODEL_FILES)
            done_all = 0
            for name, size in MODEL_FILES:
                dst = models / name
                if dst.is_file() and dst.stat().st_size >= size * 0.98:
                    self.on_log(f"{name} 已存在，跳过")
                    done_all += size
                    continue

                def prog(got, total, speed, _n=name, _base=done_all):
                    self._set(step=f"下载模型 {_n}",
                              pct=25 + 65 * (_base + got) / total_all)
                    if got % (16 * 1024 * 1024) < 262144:
                        self.on_log(f"  {_n} {got / 1048576:.0f}/{total / 1048576:.0f} MB "
                                    f"({speed:.1f} MB/s)")

                sz = (f"{size / 1048576:.0f} MB" if size >= 1048576
                      else f"{size / 1024:.0f} KB")
                self.on_log(f"下载 {name}（{sz}）")
                download(f"{MODEL_REPO}/{name}", dst, size,
                         on_progress=prog, on_log=self.on_log)
                done_all += size

            # 4) 自检：真加载一次模型，确认能用
            self._set(step="自检（加载模型）", pct=93)
            m = models / "model.int8.onnx"
            t = models / "tokens.txt"
            code = (
                "import sherpa_onnx,sys;"
                "r=sherpa_onnx.OfflineRecognizer.from_sense_voice("
                f"model=r'{m}',tokens=r'{t}',num_threads=1,use_itn=True,language='zh');"
                "print('SELFCHECK_OK')"
            )
            code_r, out = _run([str(vpy), "-c", code], timeout=300,
                               on_log=lambda s: self.on_log(s))
            if code_r != 0 or not any("SELFCHECK_OK" in s for s in out):
                raise RuntimeError("模型自检失败：\n" + "\n".join(out[-8:]))

            self._set(step="完成", pct=100, state="done")
            self.on_log(f"✅ {self.engine} 搭建完成：{root}", )
        except Exception as exc:
            self._set(state="failed", error=str(exc))
            self.on_log(f"❌ 搭建失败：{exc}")
