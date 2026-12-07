# -*- coding: utf-8 -*-
"""Web 界面后端：pywebview 窗口 + 暴露给前端 JS 的 API。

设计取舍：
- 前端每秒拉一次 ``state()`` 全量快照，比一堆细粒度事件简单可靠，
  多主播、日志、文件都在这一次调用里返回。
- 每个主播一个独立的 watcher.Watcher 实例，互不影响。
- 界面线程只做轻活，解析/录制全在后台线程，避免卡 UI。
"""
import base64
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.request
import uuid
from collections import deque
from pathlib import Path

import core
import douyin
import installer
import transcriber
import watcher

WEB_DIR = Path(__file__).parent / "web"
CFG_KEY = "web_channels"


def _to_srt(segs):
    """把 (start, end, text) 分段转成 SRT 字幕。"""
    def ts(t):
        t = max(0.0, float(t))
        h = int(t // 3600)
        m = int(t % 3600 // 60)
        s = int(t % 60)
        ms = int(round((t - int(t)) * 1000))
        if ms == 1000:
            ms, s = 0, s + 1
        return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"

    out = []
    for i, item in enumerate(segs or [], 1):
        try:
            a, b, txt = item[0], item[1], item[2]
        except (IndexError, TypeError):
            continue
        txt = (txt or "").strip()
        if not txt:
            continue
        out.append(f"{i}\n{ts(a)} --> {ts(b)}\n{txt}\n")
    return "\n".join(out)

# 转写的初始提示词：压住专有名词的同音错字（正茶司→郑察司、普洱→普尔 这类）
HOTWORDS = ("正茶司, 普洱茶, 古树, 生茶, 熟茶, 易武, 弯弓, 冰岛, 老班章, 昔归, "
            "景迈, 曼松, 薄荷塘, 汤感, 回甘, 生津, 条索, 杀青, 揉捻, 饼茶, 龙珠, "
            "口粮茶, 直播间, 拍下, 发货, 顺丰, 包邮, 秒杀, 库存, 掌柜")

# 单个主播的运行时状态
ST_IDLE = "idle"          # 没开始
ST_WATCH = "watching"     # 守播中，等开播
ST_LIVE = "live"          # 刚检测到开播
ST_REC = "recording"      # 录制中
ST_STOPPING = "stopping"  # 已点停止，正在收尾封装
ST_ERROR = "error"
ST_OFF = "off"            # 已完全停止


def _now():
    return time.strftime("%H:%M:%S")


class Channel:
    def __init__(self, cid, name, inp, avatar=""):
        self.id = cid
        self.name = name
        self.input = inp
        self.avatar = avatar or ""     # 头像缓存文件名（avatars/<name>）
        self.state = ST_IDLE
        self.note = ""
        self.title = ""
        self.quality = ""
        self.elapsed = 0.0
        self.sessions = 0
        self.watcher = None
        self.last_file = ""
        self.rec_start = 0.0
        self.error = ""

    def avatar_uri(self):
        """头像的 data URI，前端 <img src> 直接能吃。"""
        if not self.avatar:
            return ""
        try:
            data = (core.avatar_dir() / self.avatar).read_bytes()
        except Exception:
            return ""
        if not data:
            return ""
        return "data:image/jpeg;base64," + base64.b64encode(data).decode("ascii")

    def snapshot(self, outdir):
        st = self.state
        elapsed = ""
        if self.state in (ST_REC, ST_STOPPING) and self.rec_start:
            s = int(time.time() - self.rec_start)
            elapsed = f"{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}"
        files = _scan_channel(outdir, self.name)
        today = time.strftime("%Y-%m-%d")
        today_files = [f for f in files if today in f["name"]]
        return {
            "id": self.id,
            "name": self.name,
            "input": self.input,
            "state": st,
            "note": self.note,
            "title": self.title,
            "quality": self.quality,
            "elapsed": elapsed,
            "sessions": self.sessions,
            "file": self.last_file,
            "error": self.error,
            "avatar": self.avatar_uri(),
            "today_count": len(today_files),
            "today_size": sum(f["size"] for f in today_files),
            "total_size": sum(f["size"] for f in files),
        }


def _scan_channel(outdir, name):
    """扫某个主播的目录里的录制文件。"""
    d = Path(outdir) / core.safe_name(name)
    if not d.is_dir():
        return []
    out = []
    try:
        for p in sorted(d.glob("*.mp4"), key=lambda x: x.stat().st_mtime, reverse=True):
            try:
                stt = p.stat()
            except Exception:
                continue
            out.append({"name": p.name, "path": str(p), "size": stt.st_size,
                        "mtime": stt.st_mtime})
    except Exception:
        pass
    return out


VIDEO_EXT = {".mp4", ".mkv", ".mov", ".ts", ".flv", ".avi", ".wmv", ".m4v", ".webm"}


def _scan_library(root, limit=800):
    """递归扫目录下的所有视频文件，按修改时间倒序。

    只认扩展名，不解析内容 —— 几百个文件也要秒开。
    """
    base = Path(root)
    out = []
    if not base.is_dir():
        return out
    try:
        for p in base.rglob("*"):
            if len(out) >= limit:
                break
            if p.suffix.lower() not in VIDEO_EXT:
                continue
            try:
                if not p.is_file():
                    continue
                stt = p.stat()
            except Exception:
                continue
            try:
                rel = p.parent.relative_to(base)
                folder = "" if str(rel) == "." else str(rel)
            except Exception:
                folder = p.parent.name
            out.append({
                "name": p.name,
                "path": str(p),
                "size": stt.st_size,
                "mtime": stt.st_mtime,
                "folder": folder,
                "stem": p.stem,
                "dur": core.media_duration_fast(str(p)) or 0,
            })
    except Exception:
        pass
    out.sort(key=lambda x: x["mtime"], reverse=True)
    return out


class Log:
    def __init__(self, cap=400):
        self.lock = threading.Lock()
        self.rows = deque(maxlen=cap)
        self.seq = 0

    def add(self, text, level="info", who=""):
        with self.lock:
            self.seq += 1
            self.rows.append({"id": self.seq, "t": _now(), "level": level,
                              "text": str(text), "who": who})

    def dump(self, limit=200):
        with self.lock:
            return list(self.rows)[-limit:]


def _split_wav(src, out_dir, seconds=20.0):
    """把 16k 单声道 wav 按固定秒数切片，返回切片文件列表。

    不用 ffmpeg 再跑一遍 —— 直接读 wav 写 wav，快且不会踩
    「多输出时 -f segment 切不准」的坑。
    """
    import wave
    out_dir.mkdir(parents=True, exist_ok=True)
    pieces = []
    with wave.open(str(src), "rb") as f:
        rate = f.getframerate()
        channels = f.getnchannels()
        width = f.getsampwidth()
        if channels != 1 or width != 2:
            raise RuntimeError(f"音频格式不对：{channels}ch/{width * 8}bit")
        step = int(rate * seconds)
        idx = 0
        while True:
            data = f.readframes(step)
            if not data:
                break
            p = out_dir / f"seg_{idx:04d}.wav"
            with wave.open(str(p), "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(rate)
                w.writeframes(data)
            pieces.append(p)
            idx += 1
    return pieces


class Api:
    def __init__(self):
        self.log = Log()
        self.cfg = core.load_config(core.app_dir())
        self.outdir = self.cfg.get("outdir") or str(core.app_dir() / "录制")
        self.quality = self.cfg.get("rec_quality") or core.AUTO_QUALITY
        self.interval = int(self.cfg.get("watch_interval") or 30)
        self.limit_min = int(self.cfg.get("watch_limit") or 0)
        self.keep_ts = bool(self.cfg.get("watch_keep_ts"))
        self.transcribe_on = bool(self.cfg.get("transcribe"))
        self._tr = None
        self._tr_state = "off"       # off / loading / ready / failed
        self._tr_error = ""
        self._engine_id = ""         # 当前实际用的引擎
        self._engine_label = ""      # 引擎的中文标签（面板上要显示）
        self.channels = {}
        self.installer = installer.Installer(
            on_log=lambda t: self.log.add(t, "info"))
        # 转码队列
        self.tc_files = []
        self.tc_running = False
        self.vp_mode = "transcode"      # transcode（转码） | transcribe（转写）
        self.tc_stop_ev = threading.Event()
        self.tc_prog = {"done": 0, "total": 0, "current": "", "pct": 0, "ok": 0, "fail": 0}
        self.tc_opts = {
            "mode": self.cfg.get("tc_mode") or "copy",
            "format": self.cfg.get("tc_format") or "mp4",
            "cq": int(self.cfg.get("tc_cq") or 23),
            "outdir": self.cfg.get("tc_outdir") or "",
            "asr_format": self.cfg.get("tc_asr_format") or "both",
        }
        # 视频管理（独立文件库）的进度表，跟视频处理的队列互不干扰
        self.lib_prog = {"done": 0, "total": 0, "current": "", "pct": 0,
                         "ok": 0, "fail": 0, "mode": "", "running": False}
        self._lock = threading.Lock()
        self._win = None
        self._load_channels()
        self.log.add("录播台已启动", "ok")

    # ---------------- 配置 ----------------

    def _load_channels(self):
        rows = self.cfg.get(CFG_KEY) or []
        for r in rows:
            if not isinstance(r, dict):
                continue
            cid = r.get("id") or uuid.uuid4().hex[:8]
            ch = Channel(cid, r.get("name") or "未命名", r.get("input") or "",
                         r.get("avatar") or "")
            self.channels[cid] = ch

    def _save(self):
        core.save_config(core.app_dir(), {
            "outdir": self.outdir,
            "rec_quality": self.quality,
            "watch_interval": self.interval,
            "watch_limit": self.limit_min,
            "watch_keep_ts": self.keep_ts,
            "transcribe": self.transcribe_on,
            "whisper_python": self.cfg.get("whisper_python") or "",
            "whisper_model": self.cfg.get("whisper_model") or "",
            # 用户选过的识别引擎必须保留 —— 以前这里漏了，
            # 任何一次 _save() 都会把 asr_engine 冲掉，选择白做
            "asr_engine": self.cfg.get("asr_engine") or "",
            CFG_KEY: [{"id": c.id, "name": c.name, "input": c.input,
                       "avatar": c.avatar}
                      for c in self.channels.values()],
        })

    # ---------------- 转写引擎 ----------------

    def _load_transcriber(self):
        """后台加载模型（几十秒），不阻塞界面。"""
        engines = transcriber.probe_engines()
        prefer = self.cfg.get("asr_engine") or ""
        spec = transcriber.pick_engine(engines, prefer)
        if not spec:
            self._tr_state = "failed"
            self._tr_error = "没有可用的转写引擎，请先在设置里一键搭建"
            self.log.add(self._tr_error, "err")
            return
        if prefer and spec["id"] != prefer:
            self.log.add(
                f"没装 {prefer}，自动改用 {spec['label']}", "warn")
        tr = transcriber.Transcriber(spec, hotwords=HOTWORDS,
                                     on_log=lambda t: self.log.add(t, "muted"))
        self._tr = tr
        self._engine_id = spec["id"]
        self._engine_label = spec.get("label") or spec["id"]
        if tr.start(timeout=180):
            self._tr_state = "ready"
            self.log.add(f"转写引擎就绪：{spec['label']}（{tr.device}，"
                         f"加载 {tr.load_sec:.1f}s）", "ok")
        else:
            self._tr_state = "failed"
            self._tr_error = tr.error or "转写引擎启动失败"
            self.log.add(self._tr_error, "err")

    def engines(self):
        """给前端：三引擎探测结果 + 当前实际在用的引擎。

        current 是**实际用的那个**（偏好不可用时会自动降级），
        prefer 是用户当初选的（可能因为没装而没生效）。
        """
        rows = transcriber.probe_engines()
        prefer = self.cfg.get("asr_engine") or ""
        picked = transcriber.pick_engine(rows, prefer)
        eff = picked["id"] if picked else ""
        cur = self._engine_id or eff
        return {"engines": rows, "current": cur, "prefer": prefer,
                "state": self._tr_state,
                "error": self._tr_error,
                "load_sec": getattr(self._tr, "load_sec", 0) if self._tr else 0,
                "last_ms": getattr(self._tr, "last_ms", 0) if self._tr else 0}

    def install_engine(self, engine="sensevoice"):
        """一键搭建：把识别引擎装到本机。"""
        if engine != "sensevoice":
            return {"ok": False, "error": "该引擎暂不支持一键搭建"}
        r = self.installer.start("sensevoice")
        self.log.add("开始一键搭建 SenseVoice 识别引擎…", "ok")
        return r

    def install_status(self):
        return self.installer.status()

    def set_engine(self, engine_id):
        """切换引擎：停旧的、起新的。

        配置里记的是**用户的偏好**，真正跑的可能是降级后的那个 ——
        比如选了 Qwen3 但机器上没装，就自动用 SenseVoice（CPU），
        界面上会把这件事说出来。
        """
        engine_id = str(engine_id)
        rows = transcriber.probe_engines()
        spec = transcriber.pick_engine(rows, engine_id)
        if not spec:
            return {"ok": False, "error": "没有可用的转写引擎"}
        eff = spec["id"]
        if eff != engine_id:
            self.log.add(f"没装 {engine_id}，自动改用 {spec['label']}", "warn")
        self.cfg["asr_engine"] = engine_id
        cfg = core.load_config(core.app_dir())
        cfg["asr_engine"] = engine_id
        core.save_config(core.app_dir(), cfg)
        if self._tr:
            self._tr.stop()
            self._tr = None
        self._engine_id = eff
        self._tr_state = "off"
        self._tr_error = ""
        if self.transcribe_on:
            self._ensure_transcriber()
        self.log.add(f"转写引擎切换到 {spec['label']}", "info")
        return {"ok": True, "current": eff, "prefer": engine_id}

    def _ensure_transcriber(self):
        """开了转写但还没就绪时，起后台线程加载。"""
        if not self.transcribe_on:
            return
        if self._tr_state in ("loading", "ready"):
            return
        self._tr_state = "loading"
        self.log.add("正在加载转写模型…", "info")
        threading.Thread(target=self._load_transcriber,
                         name="vt-tr-load", daemon=True).start()

    # ---------------- 环境 ----------------

    def env(self):
        ff = core.find_ffmpeg(self.cfg.get("ffmpeg") or None)
        ver = ""
        if ff:
            try:
                ver = core.ffmpeg_version(ff) or ""
            except Exception:
                ver = ""
        short = ""
        if ff and ver:
            short = (ver or "").split("(")[0].replace("ffmpeg version", "").strip()
            # "7.1.1-essentials_build-www.gyan.dev" 太长，侧栏放不下
            short = short.split("-")[0].strip()
        return {
            "ok": bool(ff),
            "ffmpeg": str(ff or ""),
            "version": short,
            "outdir": self.outdir,
            "interval": self.interval,
            "limit_min": self.limit_min,
            "keep_ts": self.keep_ts,
            "quality": self.quality,
            "qualities": list(core.RECORD_QUALITIES),
            "transcribe": self.transcribe_on,
            "tr_state": self._tr_state,
            "tr_error": self._tr_error,
            "app_dir": str(core.app_dir()),
        }

    def disk(self):
        try:
            p = Path(self.outdir)
            p.mkdir(parents=True, exist_ok=True)
            usage = shutil.disk_usage(str(p))
            return {"total": usage.total, "free": usage.free, "used": usage.used}
        except Exception:
            return {"total": 0, "free": 0, "used": 0}

    # ---------------- 主播管理 ----------------

    def add_channel(self, text):
        text = (text or "").strip()
        if not text:
            return {"ok": False, "error": "请填主播链接或抖音号"}
        try:
            room = core.probe_live_room(text, on_log=lambda t: self.log.add(t, "muted"))
        except Exception as exc:
            return {"ok": False, "error": f"解析失败：{exc}"}
        if not room:
            return {"ok": False, "error": "这不是抖音直播地址，请填直播间链接或抖音号"}
        name = (room.get("nickname") or "").strip() or "未命名"
        for c in self.channels.values():
            if c.name == name:
                return {"ok": False, "error": f"「{name}」已经在列表里了"}
        cid = uuid.uuid4().hex[:8]
        ch = Channel(cid, name, text)
        ch.title = room.get("title") or ""
        self.channels[cid] = ch
        avatar_file = self._fetch_avatar(cid, room.get("avatar") or "")
        if avatar_file:
            ch.avatar = avatar_file
        self._save()
        self.log.add(f"已添加主播：{name}", "ok")
        return {"ok": True, "id": cid, "name": name}

    def _fetch_avatar(self, cid, url):
        """把主播头像抓到本地缓存（avatars/<cid>.jpg）。

        抓不到就静默跳过 —— 前端会退回首字占位，不该因为头像拦住添加。
        """
        if not url:
            return ""
        try:
            d = core.avatar_dir()
            d.mkdir(parents=True, exist_ok=True)
            req = urllib.request.Request(url, headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                              "AppleWebKit/537.36 Chrome/120 Safari/537.36",
                "Referer": "https://live.douyin.com/",
            })
            with urllib.request.urlopen(req, timeout=15) as resp:
                data = resp.read()
            if len(data) < 64 or not data.startswith(b"\xff\xd8"):
                return ""
            fn = f"{cid}.jpg"
            (d / fn).write_bytes(data)
            return fn
        except Exception:
            return ""

    def remove_channel(self, cid):
        ch = self.channels.get(cid)
        if not ch:
            return {"ok": False, "error": "主播不存在"}
        if ch.watcher and ch.watcher.is_alive():
            ch.watcher.stop()
        with self._lock:
            self.channels.pop(cid, None)
        # 头像缓存跟着一起清，别留孤儿文件
        if ch.avatar:
            try:
                (core.avatar_dir() / ch.avatar).unlink(missing_ok=True)
            except Exception:
                pass
        self._save()
        self.log.add(f"已移除主播：{ch.name}", "warn")
        return {"ok": True, "name": ch.name}

    def start(self, cid):
        ch = self.channels.get(cid)
        if not ch:
            return {"ok": False, "error": "主播不存在"}
        if ch.watcher and ch.watcher.is_alive():
            return {"ok": False, "error": "已经在守播了"}
        ff = core.find_ffmpeg(self.cfg.get("ffmpeg") or None)
        if not ff:
            return {"ok": False, "error": "未找到 ffmpeg"}

        q = None if self.quality == core.AUTO_QUALITY else self.quality
        self._ensure_transcriber()
        w = watcher.Watcher(
            ch.input, self.outdir, ff, core.find_ffprobe(ff),
            quality=q, interval=self.interval,
            limit_min=self.limit_min,
            keep_ts=self.keep_ts,
            transcriber=(lambda: self._tr
                         if (self.transcribe_on and self._tr_state == "ready" and self._tr)
                         else None),
            on_state=lambda st, tx, c=ch: self._on_state(c, st, tx),
            on_log=lambda t, c=ch: self.log.add(t, "info", c.name),
            on_file=lambda p, mb, c=ch: self._on_file(c, p, mb))
        ch.watcher = w
        ch.state = ST_WATCH
        ch.error = ""
        ch.sessions = 0
        if not w.start():
            return {"ok": False, "error": "启动失败"}
        self.log.add(f"开始守播：{ch.name}", "ok")
        return {"ok": True}

    def stop(self, cid):
        ch = self.channels.get(cid)
        if not ch:
            return {"ok": False}
        if ch.watcher:
            ch.watcher.stop()
        # 不能直接标 off：watcher 还要把本场收尾封装完。真正的 off 由
        # watcher 的 stopped 回调来设，否则界面显示「已停止」但后台还在写文件。
        ch.state = ST_STOPPING
        ch.note = "正在收尾封装…"
        self.log.add(f"停止守播：{ch.name}（等本场收尾）", "warn")
        self._save()
        return {"ok": True}

    def _on_state(self, ch, st, text):
        """watcher 的状态回调（在录制线程里，只改内存）。"""
        ch.note = text or ""
        if st == "watching":
            ch.state = ST_WATCH
            ch.rec_start = 0
        elif st == "live":
            ch.state = ST_LIVE
        elif st == "recording":
            ch.state = ST_REC
            if not ch.rec_start:
                ch.rec_start = time.time()
        elif st == "error":
            ch.state = ST_ERROR
            ch.error = text or ""
        elif st == "stopped":
            ch.state = ST_OFF
            ch.rec_start = 0

    def _on_file(self, ch, path, mb):
        ch.last_file = str(path)
        ch.sessions += 1
        self.log.add(f"本场完成：{Path(path).name}（{mb:.1f} MB）", "ok", ch.name)

    # ---------------- 全量快照 ----------------

    def state(self):
        chans = [c.snapshot(self.outdir) for c in self.channels.values()]
        # 录制中的排前面
        order = {ST_REC: 0, ST_LIVE: 1, ST_STOPPING: 2, ST_WATCH: 3,
                 ST_ERROR: 4, ST_IDLE: 5, ST_OFF: 6}
        chans.sort(key=lambda x: (order.get(x["state"], 9), -x["today_size"]))
        files = []
        for c in chans:
            for f in _scan_channel(self.outdir, c["name"])[:8]:
                f["channel"] = c["name"]
                f["id"] = c["id"]
                files.append(f)
        files.sort(key=lambda x: x["mtime"], reverse=True)
        return {
            "channels": chans,
            "files": files[:24],
            "logs": self.log.dump(),
            "disk": self.disk(),
            "tr_state": self._tr_state,
            "tr_engine": {
                "id": self._engine_id,
                "label": self._engine_label,
                "device": getattr(self._tr, "device", "") if self._tr else "",
            },
            "transcript": ([{"t": s, "text": t} for s, t in self._tr.recent(14)]
                           if self._tr else []),
            "transcode": {
                "files": list(self.tc_files),
                "running": self.tc_running,
                "prog": dict(self.tc_prog),
                "opts": dict(self.tc_opts),
                "mode": self.vp_mode,
            },
            "library": {"prog": dict(self.lib_prog)},
            "install": self.installer.status(),
        }

    # ---------------- 文件操作 ----------------

    def reveal(self, path):
        try:
            p = Path(path)
            if p.is_file():
                subprocess.Popen(["explorer", "/select,", str(p)])
            elif p.is_dir():
                os.startfile(str(p))
            else:
                Path(self.outdir).mkdir(parents=True, exist_ok=True)
                os.startfile(self.outdir)
            return {"ok": True}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def open_outdir(self):
        try:
            Path(self.outdir).mkdir(parents=True, exist_ok=True)
            os.startfile(self.outdir)
            return {"ok": True}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def set_outdir(self, path):
        p = (path or "").strip()
        if not p:
            return {"ok": False, "error": "空路径"}
        self.outdir = str(Path(p))
        self._save()
        self.log.add(f"保存目录改为 {self.outdir}")
        return {"ok": True}

    def pick_outdir(self):
        """用系统对话框选目录（pywebview 自带）。"""
        import webview
        try:
            if not self._win:
                return {"ok": False}
            res = self._win.create_file_dialog(webview.FOLDER_DIALOG)
            if res:
                self.outdir = str(res[0])
                self._save()
                self.log.add(f"保存目录改为 {self.outdir}")
                return {"ok": True, "path": self.outdir}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
        return {"ok": False}

    def install_ffmpeg(self):
        """「一键下载 ffmpeg」：后台下载到程序目录下的 ffmpeg\\。"""
        def job():
            try:
                ok, msg = core.install_ffmpeg(
                    on_log=lambda t: self.log.add(t, "muted"),
                    on_progress=lambda p: None)
                if ok:
                    found = core.find_ffmpeg(str(core.app_dir() / "ffmpeg"))
                    if found:
                        self.cfg["ffmpeg"] = str(found)
                        cfg = core.load_config(core.app_dir())
                        cfg["ffmpeg"] = str(found)
                        core.save_config(core.app_dir(), cfg)
                        self.log.add(f"ffmpeg 已就绪：{found}", "ok")
                    else:
                        self.log.add(f"下载完成但没找到可执行文件：{msg}", "warn")
                else:
                    self.log.add(f"ffmpeg 下载失败：{msg}", "err")
            except Exception as exc:
                self.log.add(f"ffmpeg 下载失败：{exc}", "err")
        threading.Thread(target=job, name="vt-ff-install", daemon=True).start()
        return {"ok": True}

    # ---------------- 推流地址（转播用） ----------------

    def get_streams(self, cid):
        """解析该主播当前可用的推流地址，含 flv / hls 各画质。"""
        ch = self.channels.get(cid)
        if not ch:
            return {"ok": False, "error": "主播不存在"}
        try:
            room = core.probe_live_room(ch.input, on_log=lambda t: None)
        except Exception as exc:
            return {"ok": False, "error": f"解析失败：{exc}"}
        if not room:
            return {"ok": False, "error": "不是抖音直播间，没有可复制的推流地址"}
        if not room.get("live"):
            return {"ok": False, "error": "该主播当前未开播，没有推流地址"}
        streams = room.get("streams") or {}
        rows = []
        for proto in ("flv", "hls"):
            table = streams.get(proto) or {}
            for q, u in table.items():
                if u:
                    rows.append({"proto": proto.upper(), "quality": q, "url": u})
        if not rows:
            return {"ok": False, "error": "解析到了房间，但没拿到可用地址"}
        return {"ok": True, "name": room.get("nickname") or ch.name,
                "title": room.get("title") or "", "streams": rows}

    def copy_text(self, text):
        """写系统剪贴板。WebView 里 navigator.clipboard 在 file:// 下不可靠。"""
        text = str(text or "")
        if not text:
            return {"ok": False, "error": "空内容"}
        try:
            import ctypes
            from ctypes import wintypes
            CF_UNICODETEXT = 13
            GMEM_MOVEABLE = 0x0002
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            u32 = ctypes.WinDLL("user32", use_last_error=True)
            # 必须显式声明类型：64 位下默认 int 返回值会把句柄截断，
            # GlobalLock 拿回 0 进而 memmove 到空指针直接崩
            k32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
            k32.GlobalAlloc.restype = wintypes.HGLOBAL
            k32.GlobalLock.argtypes = [wintypes.HGLOBAL]
            k32.GlobalLock.restype = wintypes.LPVOID
            k32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
            k32.GlobalUnlock.restype = wintypes.BOOL
            u32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
            u32.SetClipboardData.restype = wintypes.HANDLE
            u32.OpenClipboard.argtypes = [wintypes.HWND]
            u32.OpenClipboard.restype = wintypes.BOOL

            if not u32.OpenClipboard(None):
                return {"ok": False, "error": "剪贴板被其他程序占用"}
            try:
                u32.EmptyClipboard()
                buf = text.encode("utf-16-le") + b"\x00\x00"
                h = k32.GlobalAlloc(GMEM_MOVEABLE, len(buf))
                if not h:
                    return {"ok": False, "error": "内存分配失败"}
                p = k32.GlobalLock(h)
                if not p:
                    return {"ok": False, "error": "锁定内存失败"}
                ctypes.memmove(p, buf, len(buf))
                k32.GlobalUnlock(h)
                if not u32.SetClipboardData(CF_UNICODETEXT, h):
                    return {"ok": False, "error": "写入剪贴板失败"}
            finally:
                u32.CloseClipboard()
            return {"ok": True}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    # ---------------- 批量转码 ----------------

    def tc_pick(self):
        """系统对话框选视频文件（可多选）。"""
        import webview
        try:
            res = self._win.create_file_dialog(
                webview.OPEN_DIALOG, allow_multiple=True,
                file_types=("视频 (*.mp4;*.mkv;*.mov;*.flv;*.ts;*.avi;*.wmv;*.m4v)",
                            "所有文件 (*.*)"))
            if not res:
                return {"ok": False}
            return self.tc_add(list(res))
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def tc_add(self, paths):
        added = 0
        for raw in (paths or []):
            p = Path(str(raw))
            if not p.is_file():
                continue
            if any(f["path"] == str(p) for f in self.tc_files):
                continue
            try:
                size = p.stat().st_size
            except Exception:
                size = 0
            self.tc_files.append({"path": str(p), "name": p.name, "size": size})
            added += 1
        return {"ok": True, "added": added, "count": len(self.tc_files)}

    def tc_remove(self, idx):
        try:
            i = int(idx)
            if 0 <= i < len(self.tc_files):
                self.tc_files.pop(i)
            return {"ok": True, "count": len(self.tc_files)}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def tc_clear(self):
        if self.tc_running:
            return {"ok": False, "error": "正在转码，先停止"}
        self.tc_files.clear()
        return {"ok": True}

    def tc_set(self, key, value):
        if key in ("mode", "format", "asr_format"):
            self.tc_opts[key] = str(value)
        elif key == "cq":
            self.tc_opts["cq"] = max(16, min(32, int(value)))
        elif key == "outdir":
            self.tc_opts["outdir"] = str(value or "")
        else:
            return {"ok": False}
        self._save_tc()
        return {"ok": True}

    def tc_pick_outdir(self):
        import webview
        try:
            res = self._win.create_file_dialog(webview.FOLDER_DIALOG)
            if res:
                self.tc_opts["outdir"] = str(res[0])
                self._save_tc()
                return {"ok": True, "path": self.tc_opts["outdir"]}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
        return {"ok": False}

    def _save_tc(self):
        cfg = core.load_config(core.app_dir())
        cfg["tc_mode"] = self.tc_opts.get("mode", "copy")
        cfg["tc_format"] = self.tc_opts.get("format", "mp4")
        cfg["tc_cq"] = self.tc_opts.get("cq", 23)
        cfg["tc_outdir"] = self.tc_opts.get("outdir", "")
        cfg["tc_asr_format"] = self.tc_opts.get("asr_format", "both")
        core.save_config(core.app_dir(), cfg)
        return {"ok": True}

    def tc_start(self):
        if self.tc_running:
            return {"ok": False, "error": "正在处理中"}
        if not self.tc_files:
            return {"ok": False, "error": "先添加要处理的文件"}
        ff = core.find_ffmpeg(self.cfg.get("ffmpeg") or None)
        if not ff:
            return {"ok": False, "error": "未找到 ffmpeg"}
        self.tc_running = True
        self.tc_stop_ev = threading.Event()
        self.tc_prog = {"done": 0, "total": len(self.tc_files),
                        "current": "", "pct": 0, "ok": 0, "fail": 0}
        if self.vp_mode == "transcribe":
            threading.Thread(target=self._tr_run, args=(ff,), daemon=True).start()
            self.log.add(f"开始转写，共 {len(self.tc_files)} 个文件", "ok")
        else:
            threading.Thread(target=self._tc_run, args=(ff,), daemon=True).start()
            self.log.add(f"开始转码，共 {len(self.tc_files)} 个文件", "ok")
        return {"ok": True}

    def set_vp_mode(self, mode):
        """视频处理的子模式：transcode（转码）/ transcribe（转写）。"""
        self.vp_mode = "transcribe" if str(mode) == "transcribe" else "transcode"
        return {"ok": True, "mode": self.vp_mode}

    # ---------------- 视频管理（独立文件库） ----------------

    def library(self, root=""):
        """扫描目录下的全部视频文件，供「视频管理」列表使用。

        跟视频处理的队列是两回事：这里扫的是「已经录好躺在硬盘上的文件」，
        递归进所有子目录，不依赖主播是否还在列表里。
        """
        base = Path(root) if root else Path(self.outdir)
        files = _scan_library(base)
        for f in files:
            p = Path(f["path"])
            f["has_txt"] = p.with_suffix(".txt").is_file()
            f["has_srt"] = p.with_suffix(".srt").is_file()
        return {"ok": True, "root": str(base), "files": files}

    def lib_pick_dir(self):
        """选一个要管理的目录（不改动录制保存位置）。"""
        import webview
        try:
            res = self._win.create_file_dialog(webview.FOLDER_DIALOG)
            if res:
                return {"ok": True, "path": str(res[0])}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
        return {"ok": False}

    def lib_process(self, paths, mode="transcribe"):
        """从「视频管理」直接处理选中的文件：转写或转码。

        复用视频处理那套后台执行器，但用独立进度表，且**不切换前端视图** ——
        用户留在视频管理里就能看到进度。
        """
        if self.tc_running:
            return {"ok": False, "error": "已有任务在跑，先等它结束"}
        picked = []
        for raw in (paths or []):
            p = Path(str(raw))
            if p.is_file():
                picked.append({"path": str(p), "name": p.name,
                               "size": p.stat().st_size})
        if not picked:
            return {"ok": False, "error": "没有选中的文件"}
        ff = core.find_ffmpeg(self.cfg.get("ffmpeg") or None)
        if not ff:
            return {"ok": False, "error": "未找到 ffmpeg"}

        self.tc_files = picked
        self.vp_mode = "transcribe" if mode == "transcribe" else "transcode"
        self.tc_running = True
        self.tc_stop_ev = threading.Event()
        self.lib_prog = {"done": 0, "total": len(picked), "current": "",
                         "pct": 0, "ok": 0, "fail": 0,
                         "mode": self.vp_mode, "running": True}
        target = self._tc_run if self.vp_mode == "transcode" else self._tr_run

        def _runner():
            try:
                # 产物落在源文件旁边 —— 视频管理里点的「一键」，用户就该
                # 在原目录里找到 .txt / .srt，不该被「视频处理」的输出目录带跑。
                target(ff, picked, self.lib_prog, "")
            finally:
                self.lib_prog["running"] = False
                self.lib_prog["current"] = ""

        threading.Thread(target=_runner, daemon=True).start()
        word = "转写" if self.vp_mode == "transcribe" else "转码"
        self.log.add(f"视频管理：开始{word} {len(picked)} 个文件", "ok")
        return {"ok": True, "count": len(picked), "mode": self.vp_mode}

    def lib_stop(self):
        if not self.lib_prog.get("running"):
            return {"ok": False, "error": "没有在跑的任务"}
        self.tc_stop_ev.set()
        self.log.add("视频管理：已请求停止", "warn")
        return {"ok": True}

    # ---------------- 视频转写 ----------------

    def _tr_run(self, ff, items=None, prog=None, outdir=None):
        """对视频文件做语音转写：抽音轨 → 识别 → 出 txt / srt。"""
        items = list(self.tc_files if items is None else items)
        prog = self.tc_prog if prog is None else prog
        fmt = self.tc_opts.get("asr_format", "txt")
        if outdir is None:
            outdir = (self.tc_opts.get("outdir") or "").strip()
        tmpd = tempfile.mkdtemp(prefix="vp_asr_")

        # 优先复用实时转写那个实例（省一次模型加载），忙就自己起一个
        tr = self._tr if (self._tr and self._tr.ready and not self._tr.busy) else None
        own = False
        if tr is None:
            spec = transcriber.pick_engine(transcriber.probe_engines(),
                                           self.cfg.get("asr_engine") or "")
            if not spec:
                prog["fail"] = len(items)
                self.log.add("没有可用的识别引擎，请先在设置里一键搭建", "err")
                self.tc_running = False
                shutil.rmtree(tmpd, ignore_errors=True)
                return
            self.log.add(f"加载识别引擎：{spec['label']}", "info")
            tr = transcriber.Transcriber(spec, hotwords=HOTWORDS,
                                         on_log=lambda t: self.log.add(t, "muted"))
            if not tr.start(timeout=240):
                prog["fail"] = len(items)
                self.log.add(f"识别引擎启动失败：{tr.error}", "err")
                self.tc_running = False
                shutil.rmtree(tmpd, ignore_errors=True)
                return
            own = True

        try:
            for item in items:
                if self.tc_stop_ev.is_set():
                    break
                src = Path(item["path"])
                prog["current"] = src.name
                prog["pct"] = 0
                self.log.add(f"转写中：{src.name}", "info")
                try:
                    wav = Path(tmpd) / f"{src.stem}.wav"
                    r = subprocess.run(
                        [str(ff), "-y", "-v", "error", "-i", str(src),
                         "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le",
                         str(wav)],
                        capture_output=True, text=True, encoding="utf-8",
                        errors="replace", timeout=3600,
                        creationflags=core.NO_WINDOW)
                    if r.returncode != 0 or not wav.is_file():
                        raise RuntimeError((r.stderr or "抽音轨失败").strip()[:200])

                    # 必须切片：SenseVoice 这类短音频模型吃不下整段长音频，
                    # 整段喂进去只会认出零星几个字。统一切 20 秒。
                    pieces = _split_wav(wav, Path(tmpd) / "seg", 20.0)
                    all_segs = []
                    text_parts = []
                    for idx, piece in enumerate(pieces):
                        if self.tc_stop_ev.is_set():
                            break
                        tr.feed(str(piece))
                        text, segs = tr.take(str(piece), timeout=3600)
                        if not text:
                            continue
                        text_parts.append(text)
                        offset = idx * 20.0
                        for seg in segs:
                            try:
                                a, b, t = float(seg[0]), float(seg[1]), seg[2]
                            except (IndexError, TypeError):
                                continue
                            all_segs.append([round(a + offset, 3),
                                             round(b + offset, 3), t])
                    text = "".join(text_parts).strip()

                    base = Path(outdir) if outdir else src.parent
                    base.mkdir(parents=True, exist_ok=True)
                    wrote = []
                    if fmt in ("txt", "both"):
                        (base / f"{src.stem}.txt").write_text(
                            (text or "") + "\n", encoding="utf-8")
                        wrote.append(".txt")
                    if fmt in ("srt", "both"):
                        (base / f"{src.stem}.srt").write_text(
                            _to_srt(all_segs), encoding="utf-8")
                        wrote.append(".srt")
                    prog["ok"] += 1
                    self.log.add(
                        f"转写完成：{src.stem}"
                        f"（{len(text or '')} 字，{len(all_segs)} 段 → {' '.join(wrote)}）",
                        "ok")
                    try:
                        wav.unlink(missing_ok=True)
                    except Exception:
                        pass
                except Exception as exc:
                    prog["fail"] += 1
                    self.log.add(f"转写失败：{src.name} — {exc}", "err")
                prog["done"] += 1
                prog["pct"] = 100
        finally:
            if own:
                try:
                    tr.stop()
                except Exception:
                    pass
            shutil.rmtree(tmpd, ignore_errors=True)
            prog["current"] = ""
            self.tc_running = False
            self.log.add(f"转写任务结束"
                         f"（成功 {prog['ok']}，失败 {prog['fail']}）",
                         "ok" if not prog["fail"] else "warn")

    def tc_stop(self):
        if not self.tc_running:
            return {"ok": False, "error": "没有在转码"}
        self.tc_stop_ev.set()
        self.log.add("已请求停止转码（等当前文件收尾）", "warn")
        return {"ok": True}

    def _tc_run(self, ff, items=None, prog=None, outdir=None):
        fp = core.find_ffprobe(ff)
        mode = self.tc_opts.get("mode", "copy")
        fmt = self.tc_opts.get("format", "mp4")
        cq = int(self.tc_opts.get("cq", 23))
        if outdir is None:
            outdir = (self.tc_opts.get("outdir") or "").strip()
        nvh = core.has_encoder(ff, "h264_nvenc")
        nv5 = core.has_encoder(ff, "hevc_nvenc")
        items = list(self.tc_files if items is None else items)
        prog = self.tc_prog if prog is None else prog
        prog["total"] = len(items)
        prog["done"] = 0

        for item in items:
            if self.tc_stop_ev.is_set():
                break
            src = Path(item["path"])
            prog["current"] = src.name
            prog["pct"] = 0
            self.log.add(f"转码中：{src.name}", "info")
            try:
                base = Path(outdir) if outdir else src.parent
                base.mkdir(parents=True, exist_ok=True)
                dst = core.unique_dst(base / f"{src.stem}.{fmt}")
                dur = core.media_duration(fp, src) if fp else 0
                args, _lossless = core.build_command(mode, cq, src, dst, nvh, nv5)
                ok, msg = core.run_ffmpeg(
                    ff, args, duration=dur or None,
                    on_progress=lambda p: prog.__setitem__("pct", int(p * 100)),
                    on_log=lambda t: None,
                    stop_event=self.tc_stop_ev)
                if ok and dst.is_file():
                    prog["ok"] += 1
                    self.log.add(f"完成：{dst.name}（{dst.stat().st_size / 1048576:.1f} MB）", "ok")
                else:
                    prog["fail"] += 1
                    self.log.add(f"失败：{src.name} — {msg}", "err")
            except Exception as exc:
                prog["fail"] += 1
                self.log.add(f"失败：{src.name} — {exc}", "err")
            prog["done"] += 1
            prog["pct"] = 100

        prog["current"] = ""
        self.tc_running = False
        self.log.add("转码任务结束"
                     f"（成功 {prog['ok']}，失败 {prog['fail']}）",
                     "ok" if not prog["fail"] else "warn")

    # ---------------- 设置 ----------------

    def set_option(self, key, value):
        if key == "interval":
            self.interval = max(10, min(600, int(value)))
        elif key == "limit_min":
            self.limit_min = max(0, min(1440, int(value)))
        elif key == "keep_ts":
            self.keep_ts = bool(value)
        elif key == "transcribe":
            self.transcribe_on = bool(value)
            if self.transcribe_on:
                self._ensure_transcriber()
            elif self._tr:
                self._tr.stop()
                self._tr = None
                self._tr_state = "off"
                self.log.add("已关闭实时转写", "warn")
        elif key == "quality":
            self.quality = str(value)
        else:
            return {"ok": False}
        self._save()
        return {"ok": True}


def run():
    import webview

    api = Api()
    url = (WEB_DIR / "index.html").as_uri()
    win = webview.create_window(
        "直播录制台 · ccc964", url=url,
        js_api=api, width=1240, height=840, min_size=(980, 640),
        background_color="#f5f5f7")
    api._win = win
    webview.start(debug=False)
    # 窗口关闭后，停掉所有守播线程
    for c in api.channels.values():
        if c.watcher:
            c.watcher.stop()
    return 0
