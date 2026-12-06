# -*- coding: utf-8 -*-
"""守播：开播自动录、下播自动收尾、然后继续等下一场。

这一层只负责「循环」，底层全部复用现成能力：

    等开播取流   core.prepare_record_source(wait=True)   → 内部走 douyin.wait_until_live
    录制         core.build_record_command + core.run_ffmpeg
    无损封装     core.remux_command
    判断还在播   core.probe_live_room / ffprobe 探活

为什么下播要靠外部巡检判定：录制带 -reconnect，抖音 CDN 断流时 ffmpeg 会一直
重连、不会自己退出。所以必须由这里判断「这场已经结束」，才能收尾封装。

为什么巡检连续 2 次才认下播：单次抖动就停会把一场直播切成一堆碎文件。
"""
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

import core
import douyin

NAME_BAD = re.compile(r'[\\/:*?"<>|\r\n\t]')


def safe_unlink(path, retries=10, delay=0.5):
    """Windows 上刚结束的 ffmpeg 会短暂占着句柄，直接 unlink 会静默失败。"""
    p = Path(path)
    for _ in range(retries):
        try:
            p.unlink()
            return True
        except FileNotFoundError:
            return True
        except Exception:
            time.sleep(delay)
    return False


def probe_stream(ffprobe, url, timeout=12):
    """固定流地址探活：ffprobe 能读到 video 流就算有内容。"""
    if not ffprobe:
        return False
    try:
        r = subprocess.run(
            [str(ffprobe), "-v", "error",
             "-rw_timeout", str(int(timeout * 1000000)),
             "-show_entries", "stream=codec_type", "-of", "csv=p=0", str(url)],
            capture_output=True, text=True, timeout=timeout + 8,
            errors="replace", creationflags=core.NO_WINDOW)
        return "video" in (r.stdout or "")
    except Exception:
        return False


class Watcher:
    """后台守播线程。

    on_state(state, text)   state: watching / live / recording / error / stopped
    on_log(text)
    on_file(path, size_mb)  一场收尾完成
    """

    def __init__(self, target, outdir, ffmpeg, ffprobe=None,
                 quality=None, interval=30, limit_min=0, keep_ts=False,
                 transcriber=None,
                 on_state=None, on_log=None, on_file=None):
        self.target = (target or "").strip()
        self.outdir = Path(outdir) if outdir else core.app_dir()
        self.ffmpeg = ffmpeg
        self.ffprobe = ffprobe
        self.quality = quality
        self.interval = max(10, int(interval or 30))
        self.limit_min = int(limit_min or 0)
        self.keep_ts = bool(keep_ts)
        self.transcriber = transcriber      # transcriber.Transcriber 或 None
        self.on_state = on_state or (lambda *_a: None)
        self.on_log = on_log or (lambda _s: None)
        self.on_file = on_file or (lambda *_a: None)
        self._stop = threading.Event()
        self._th = None
        self._rec_start = 0.0
        self.sessions = 0

    # ----- 对外 -----

    def start(self):
        if self._th and self._th.is_alive():
            return False
        self._stop.clear()
        self._th = threading.Thread(target=self._run, name="vt-watcher", daemon=True)
        self._th.start()
        return True

    def stop(self):
        self._stop.set()

    def is_alive(self):
        return bool(self._th and self._th.is_alive())

    def elapsed_text(self):
        if not self._rec_start:
            return ""
        s = int(time.time() - self._rec_start)
        return f"{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}"

    # ----- 内部 -----

    def _wait(self, secs):
        self._stop.wait(max(1, secs))

    def _state(self, st, text=""):
        try:
            self.on_state(st, text)
        except Exception:
            pass

    def _log(self, text):
        try:
            self.on_log(text)
        except Exception:
            pass

    def _still_live(self):
        """这场还在播吗？抖音查房间状态，固定流靠 ffprobe 探活。"""
        if core.is_douyin_input(self.target):
            room = core.probe_live_room(self.target, on_log=None)
            return bool(room and douyin.is_ready(room))
        return probe_stream(self.ffprobe, self.target)

    def _make_path(self, info):
        """落盘路径：<目录>/<主播名>/<主播名>-<日期>.ts（与手动录制同一套规则）。"""
        return core.record_target_path(self.outdir, info.get("nickname"), ".ts")

    def _record(self, stream_url, ts_path):
        """阻塞录到 ts，期间巡检下播。返回是否录到了内容。"""
        rec_stop = threading.Event()
        box = {}
        audio_proc = None
        audio_dir = None
        pump = None
        tr_lines = []           # 本场转写行 [(start_sec, text)]

        # ---- 实时转写：独立第二路只抽音频，按段切 wav ----
        # transcriber 允许传 callable —— 模型还在加载时先返回 None，
        # 加载好了下一场自动生效，不用重开守播
        tr = self.transcriber
        if callable(tr):
            try:
                tr = tr()
            except Exception:
                tr = None
        if tr is not None:
            try:
                import tempfile
                import transcriber as tr_mod
                audio_dir = Path(tempfile.mkdtemp(prefix="vt_aud_"))
                aargs = core.build_audio_command(
                    stream_url, audio_dir,
                    self.limit_min * 60 if self.limit_min else 0)
                audio_proc = subprocess.Popen(
                    [str(self.ffmpeg)] + aargs,
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL, creationflags=core.NO_WINDOW)
                pump = tr_mod.AudioPump(
                    audio_dir, tr,
                    on_line=lambda s, t: tr_lines.append((s, t)))
                pump.start()
                self._log("   实时转写已开启（每 20 秒一段）")
            except Exception as exc:
                self._log(f"   实时转写启动失败：{exc}")
                audio_proc = None
                pump = None

        def _log_line(t):
            # 抖音 HLS 的 mime 提示是 ffmpeg 常规噪声，刷屏没用
            if "rfc8216" in t:
                return
            self._log("    " + t)

        def job():
            try:
                args = core.build_record_command(
                    stream_url, ts_path, self.limit_min * 60 if self.limit_min else 0,
                    reconnect=True)
                box["r"] = core.run_ffmpeg(self.ffmpeg, args, duration=None,
                                           on_log=_log_line, stop_event=rec_stop)
            except Exception as exc:
                box["r"] = (False, f"异常：{exc}")

        th = threading.Thread(target=job, name="vt-rec", daemon=True)
        th.start()
        self._rec_start = time.time()
        self._state("recording", "录制中 00:00:00")

        offline = 0
        while th.is_alive() and not self._stop.is_set():
            self._wait(self.interval)
            if not th.is_alive():
                break
            el = self.elapsed_text()
            try:
                alive = self._still_live()
            except Exception as exc:
                self._log(f"    巡检失败：{exc}")
                continue
            if alive:
                offline = 0
                self._state("recording", f"录制中 {el}")
            else:
                offline += 1
                self._state("recording", f"录制中 {el}（疑似下播 {offline}/2）")
                if offline >= 2:
                    self._log("   连续 2 次检测到未开播，本场结束")
                    rec_stop.set()

        if th.is_alive():
            rec_stop.set()
        th.join(timeout=40)
        self._rec_start = 0.0

        # ---- 转写收尾：停音频路，把剩下的段转完 ----
        if pump:
            pump.stop()
        if audio_proc is not None:
            try:
                if audio_proc.poll() is None:
                    core._kill_tree(audio_proc)
            except Exception:
                pass
        if audio_dir is not None and tr is not None:
            try:
                seen = pump.seen if pump else set()
                for f in sorted(audio_dir.glob("seg_*.wav")):
                    if f.name not in seen and f.stat().st_size > 4000:
                        tr.feed(f)
                for _ in range(10):
                    time.sleep(1)
                    tr_lines.extend(tr.drain())
                if tr_lines:
                    self._log(f"   转写完成，共 {len(tr_lines)} 段")
            except Exception as exc:
                self._log(f"   转写收尾失败：{exc}")
            finally:
                shutil.rmtree(str(audio_dir), ignore_errors=True)

        _ok, msg = box.get("r", (False, "录制线程异常退出"))
        size = ts_path.stat().st_size if ts_path.is_file() else 0
        if size <= 0:
            self._log(f"   没收到数据 ✗ {msg or '流可能已结束'}")
            safe_unlink(ts_path)
            return False

        self._log(f"   收到 {size / 1048576:.1f} MB，正在无损封装 mp4 …")
        mp4 = ts_path.with_suffix(".mp4")
        rok, rmsg = core.run_ffmpeg(
            self.ffmpeg, core.remux_command(ts_path, mp4), duration=None,
            on_log=lambda t: self._log("    " + t))
        if rok and mp4.is_file():
            if not self.keep_ts and not safe_unlink(ts_path):
                self._log(f"   （ts 稍后可手动删除：{ts_path.name}）")
            mb = mp4.stat().st_size / 1048576
            self._log(f"   完成 ✓ {mp4.name} {mb:.1f} MB")
            # 转写稿与 mp4 同名存放，方便对着看
            if tr_lines:
                try:
                    txt = mp4.with_suffix(".txt")
                    lines = [f"{mp4.stem} 转写稿",
                             "=" * 44]
                    for start, text in sorted(tr_lines):
                        lines.append(f"[{start // 3600:02d}:{start % 3600 // 60:02d}:{start % 60:02d}] {text}")
                    txt.write_text("\n".join(lines) + "\n", encoding="utf-8")
                    self._log(f"   转写稿已保存：{txt.name}")
                except Exception as exc:
                    self._log(f"   转写稿保存失败：{exc}")
            try:
                self.on_file(mp4, mb)
            except Exception:
                pass
            return True

        self._log(f"   封装失败 ✗ {rmsg}（ts 已保留：{ts_path.name}）")
        return False

    def _run(self):
        self._log(f"==== 开始守播｜{self.target}｜每 {self.interval}s 检测一次")
        self._state("watching", "等待开播…")
        fails = 0

        while not self._stop.is_set():
            # ---- 等开播取流（阻塞，内部轮询；点停止可随时打断）----
            try:
                stream_url, info = core.prepare_record_source(
                    self.target, quality=self.quality, wait=True,
                    interval=self.interval, stop_event=self._stop,
                    on_log=lambda t: self._log("   " + t))
                fails = 0
            except Exception as exc:
                fails += 1
                backoff = min(self.interval * (2 ** min(fails, 4)), 600)
                self._log(f"解析失败（第 {fails} 次）：{exc}｜{backoff}s 后重试")
                self._state("error", f"解析失败，{backoff}s 后重试")
                self._wait(backoff)
                continue

            if not stream_url:
                # 停止打断，或等待被取消
                self._wait(max(10, self.interval))
                continue

            self.sessions += 1
            who = (info.get("nickname") or "").strip()
            title = (info.get("title") or "").strip()
            self._log(f"==== 开播：{who or '未知'}"
                      f"{'｜' + title[:40] if title else ''}"
                      f"{'｜画质 ' + str(info.get('quality')) if info.get('quality') else ''}")
            self._state("live", "开播了，启动录制…")

            ts_path = self._make_path(info)
            got = self._record(stream_url, ts_path)

            if self._stop.is_set():
                break
            if got:
                self._state("watching", f"第 {self.sessions} 场已收尾，继续等下一场")
                self._wait(max(10, self.interval))
            else:
                # 拉不到内容：流地址秒失效或刚好下播，退避一下再查
                wait = max(45, self.interval * 2)
                self._state("watching", f"本场没录到内容，{wait}s 后重新检测")
                self._log(f"   本场没录到内容，{wait}s 后重新检测")
                self._wait(wait)

        self._state("stopped", "守播已停止")
        self._log("==== 守播已停止")
