# -*- coding: utf-8 -*-
"""开发调试用：拿真实中文语音走一遍「引擎 → worker → 文本」全链路。

编码 bug 的最后一环验证：worker 输出的中文必须原样落到界面上，
不能出现「�」。素材取用户自己的直播录像里的一小段。

用法：python devtest_speech.py [素材路径]
"""
import shutil
import subprocess
import sys
import time
from pathlib import Path

import transcriber

FF = shutil.which("ffmpeg") or r"C:\ProgramData\chocolatey\bin\ffmpeg.exe"
DEFAULT_SRC = Path(r"E:\直播录制\少东家的茶（每天22点新品稀缺老茶）"
                   r"\少东家的茶（每天22点新品稀缺老茶）-2026-12-07.ts")


def cut_wav(src, dst, seconds=25):
    """切一段音频出来，文件名带中文（顺便验 stdin 方向的编码）。"""
    dst.parent.mkdir(parents=True, exist_ok=True)
    cmd = [FF, "-y", "-v", "error", "-ss", "0", "-t", str(seconds),
           "-i", str(src), "-vn", "-ac", "1", "-ar", "16000",
           "-c:a", "pcm_s16le", str(dst)]
    r = subprocess.run(cmd, capture_output=True, timeout=300)
    return dst.is_file() and dst.stat().st_size > 1000


def main():
    src = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_SRC
    if not src.is_file():
        print(f"素材不存在：{src}")
        return 1

    wav = Path(r"C:\Users\asus\AppData\Local\Temp\vt_语音测试\少东家的茶_第01段.wav")
    if not cut_wav(src, wav):
        print("切片失败（ffmpeg 有没有？）")
        return 1
    print(f"素材：{src.name}")
    print(f"切片：{wav}")

    engines = transcriber.probe_engines()
    spec = transcriber.pick_engine(engines, "sensevoice")
    if not spec:
        print("没有可用引擎")
        return 1
    print(f"引擎：{spec['label']}（{spec['device'] or 'cpu'}）")

    tr = transcriber.Transcriber(spec, hotwords="正茶司, 普洱茶, 古树")
    if not tr.start(timeout=300):
        print("引擎启动失败：", tr.error)
        return 1
    print(f"引擎就绪，加载 {tr.load_sec:.1f}s")

    t0 = time.time()
    if not tr.feed(wav):
        print("喂数据失败")
        return 1
    try:
        text, segs = tr.take(str(wav), timeout=600)
    except Exception as exc:
        print("转写失败：", exc)
        tr.stop()
        return 1
    tr.stop()

    print(f"\n耗时 {time.time()-t0:.1f}s，分段 {len(segs)} 段")
    print("识别结果前 200 字：")
    print("  " + (text[:200] if text else "（空）"))

    ok = True
    if "\ufffd" in text:
        print("FAIL 文本里有乱码字符「�」")
        ok = False
    else:
        print("PASS 没有乱码字符")
    if text and any("\u4e00" <= c <= "\u9fff" for c in text):
        print("PASS 识别出了中文")
    elif text:
        print("WARN 有文本但没中文（素材前 25 秒可能只是背景音）")
    else:
        print("WARN 文本为空（素材这 25 秒可能没说话）")
    print("\n" + ("全部通过" if ok else "有失败项"))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
