# -*- coding: utf-8 -*-
"""一次性修复工具：把被编码 bug 写坏的 .txt / .srt 重新转一遍。

复用 server 里的 _split_wav / _to_srt / HOTWORDS，
产出跟 App 里「视频管理 → 批量转写」完全一样的格式。

用法：python _repair_transcript.py <视频路径>
"""
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import core
import server
import transcriber

FF = core.find_ffmpeg("") or "ffmpeg"


def main():
    src = Path(sys.argv[1])
    if not src.is_file():
        print("文件不存在：", src)
        return 1

    engines = transcriber.probe_engines()
    spec = transcriber.pick_engine(engines, "qwen3") or transcriber.pick_engine(engines, "")
    if not spec:
        print("没有可用引擎")
        return 1
    print(f"引擎：{spec['label']}  {spec.get('device')}")

    tmpd = Path(tempfile.mkdtemp(prefix="repair_asr_"))
    wav = tmpd / f"{src.stem}.wav"
    t0 = time.time()
    print(f"抽音轨…（{src.name}）")
    r = subprocess.run(
        [str(FF), "-y", "-v", "error", "-i", str(src),
         "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(wav)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=7200, creationflags=core.NO_WINDOW)
    if r.returncode != 0 or not wav.is_file():
        print("抽音轨失败：", (r.stderr or "")[:300])
        return 1
    print(f"  用了 {time.time()-t0:.0f}s")

    tr = transcriber.Transcriber(spec, hotwords=server.HOTWORDS)
    if not tr.start(timeout=300):
        print("引擎启动失败：", tr.error)
        return 1
    print(f"引擎就绪（加载 {tr.load_sec:.1f}s）")

    pieces = server._split_wav(wav, tmpd / "seg", 20.0)
    print(f"切成 {len(pieces)} 段，开始识别…")
    all_segs, text_parts = [], []
    for idx, piece in enumerate(pieces):
        t1 = time.time()
        if not tr.feed(str(piece)):
            print("  喂数据失败")
            continue
        try:
            text, segs = tr.take(str(piece), timeout=3600)
        except Exception as exc:
            print("  转写超时：", exc)
            continue
        if text:
            text_parts.append(text)
            offset = idx * 20.0
            for seg in segs:
                try:
                    a, b, t = float(seg[0]), float(seg[1]), seg[2]
                except (IndexError, TypeError):
                    continue
                all_segs.append([round(a + offset, 3), round(b + offset, 3), t])
        done = idx + 1
        if done % 10 == 0 or done == len(pieces):
            el = time.time() - t0
            eta = el / done * (len(pieces) - done)
            print(f"  {done}/{len(pieces)} 段  用时 {el/60:.1f} 分  预计还要 {eta/60:.1f} 分",
                  flush=True)
    tr.stop()

    text = "".join(text_parts).strip()
    base = src.parent
    (base / f"{src.stem}.txt").write_text((text or "") + "\n", encoding="utf-8")
    (base / f"{src.stem}.srt").write_text(server._to_srt(all_segs), encoding="utf-8")
    print(f"\n完成：{len(text)} 字 / {len(all_segs)} 段")
    print(f"  {base / (src.stem + '.txt')}")
    print(f"  {base / (src.stem + '.srt')}")
    print(f"  总耗时 {(time.time()-t0)/60:.1f} 分钟")
    try:
        import shutil
        shutil.rmtree(tmpd, ignore_errors=True)
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
