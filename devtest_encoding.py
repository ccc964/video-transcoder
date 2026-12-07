# -*- coding: utf-8 -*-
"""开发调试用：验证「转写进程 ↔ 主程序」这条管道的编码。

背景：中文 Windows 上 Python 的 stdout 默认 GBK(cp936)，主程序按 UTF-8 解码，
两边错配，转写结果就变成一串「�」。stdin 方向同理 —— 中文 wav 路径被读错，
worker 直接跳过，take() 永远等不到结果。

这个脚本刻意**不带** PYTHONUTF8 / PYTHONIOENCODING（模拟用户双击 exe 启动），
用带中文的路径走一遍真实 worker，检验：
  1. worker 收到的路径跟发过去的一模一样（stdin 方向）
  2. 回传的 JSON 里没有「�」，path 字段能对上（stdout 方向）

用法：python devtest_encoding.py [sensevoice|qwen3|whisper]
"""
import json
import math
import os
import struct
import subprocess
import sys
import time
import wave
from pathlib import Path

ROOT = Path(__file__).parent
WORKER = ROOT / "tools" / "asr_worker.py"

PASS, FAIL = [], []


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print(("  PASS " if cond else "  FAIL ") + name + (f"  |  {detail}" if detail else ""))
    return cond


def make_wav(path, seconds=1.0):
    """造一段 16k 单声道静音 wav（路径带中文才有测试意义）。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    n = int(16000 * seconds)
    raw = b"".join(struct.pack("<h", int(3000 * math.sin(i / 12))) for i in range(n))
    with wave.open(str(path), "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(16000)
        f.writeframes(raw)
    return path


def engine_spec(engine):
    """挑一个可用的引擎，返回 (python, 参数列表)。"""
    import transcriber
    rows = transcriber.probe_engines()
    spec = next((r for r in rows if r["id"] == engine and r["ok"]), None)
    if spec is None:
        return None
    cmd = [spec["python"], str(WORKER), "--engine", engine]
    for key, flag in (("model", "--model"), ("tokens", "--tokens"),
                      ("device", "--device"), ("compute", "--compute"),
                      ("engine_dir", "--engine-dir")):
        if spec.get(key):
            cmd += [flag, str(spec[key])]
    if spec.get("threads"):
        cmd += ["--threads", str(spec["threads"])]
    return cmd


def run(engine):
    cmd = engine_spec(engine)
    if not cmd:
        print(f"跳过：{engine} 环境不可用")
        return

    # 关键：清掉这两个变量，模拟用户从桌面双击 exe 启动的环境
    env = {k: v for k, v in os.environ.items()
           if k not in ("PYTHONUTF8", "PYTHONIOENCODING")}

    wav = (Path(os.environ.get("TEMP", r"C:\Users\asus\AppData\Local\Temp"))
           / "vt_编码测试" / "少东家的茶_第01段.wav")
    make_wav(wav)

    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, text=True,
                            encoding="utf-8", errors="replace", bufsize=1,
                            env=env)
    try:
        ready = None
        t0 = time.time()
        while time.time() - t0 < 300:
            line = proc.stdout.readline()
            if not line:
                break
            try:
                msg = json.loads(line.strip())
            except Exception:
                continue
            if "ready" in msg:
                ready = msg
                break
        check(f"[{engine}] worker 就绪", bool(ready and ready.get("ready")),
              json.dumps(ready or {}, ensure_ascii=False))

        if not (ready and ready.get("ready")):
            return

        proc.stdin.write(str(wav) + "\n")
        proc.stdin.flush()

        reply = None
        t0 = time.time()
        while time.time() - t0 < 300:
            line = proc.stdout.readline()
            if not line:
                break
            try:
                msg = json.loads(line.strip())
            except Exception:
                continue
            if msg.get("path"):
                reply = (line, msg)
                break
        check(f"[{engine}] worker 收到了路径（stdin 方向）",
              reply is not None and reply[1].get("path") == str(wav),
              f"回传 path={reply[1].get('path')!r}" if reply else "没等到回包")
        if reply:
            check(f"[{engine}] 回包没有乱码字符",
                  "\ufffd" not in reply[0],
                  repr(reply[0][:80]))
    finally:
        try:
            proc.stdin.write("__quit__\n")
            proc.stdin.flush()
            proc.wait(timeout=10)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
        try:
            wav.parent.rmdir()
        except Exception:
            pass


def main():
    engines = sys.argv[1:] or ["sensevoice"]
    for e in engines:
        print(f"\n=== {e} ===")
        run(e)
    print(f"\n结果：{len(PASS)} 通过 / {len(FAIL)} 失败")
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())
