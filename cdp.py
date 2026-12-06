# -*- coding: utf-8 -*-
"""开发调试用：通过 Chrome DevTools Protocol 驱动 WebView2 页面。

不依赖第三方库 —— WebSocket 握手和帧编码手写就够了。

用法：
    python cdp.py eval "document.title"
    python cdp.py click "#navLibrary"
    python cdp.py shot 07_library
"""
import base64
import json
import os
import socket
import struct
import sys
import time
import urllib.request

PORT = int(os.environ.get("CDP_PORT", "9222"))
BASE = f"http://127.0.0.1:{PORT}"


# ---------------- WebSocket 最小实现 ----------------

class WS:
    def __init__(self, url):
        assert url.startswith("ws://")
        rest = url[5:]
        hostport, path = rest.split("/", 1)
        path = "/" + path
        host, port = hostport.split(":")
        self.sock = socket.create_connection((host, int(port)), timeout=30)
        key = base64.b64encode(os.urandom(16)).decode()
        req = (f"GET {path} HTTP/1.1\r\nHost: {hostport}\r\n"
               f"Upgrade: websocket\r\nConnection: Upgrade\r\n"
               f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n")
        self.sock.sendall(req.encode())
        self.buf = b""
        while b"\r\n\r\n" not in self.buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise RuntimeError("握手失败")
            self.buf += chunk
        head, self.buf = self.buf.split(b"\r\n\r\n", 1)
        if b"101" not in head.split(b"\r\n")[0]:
            raise RuntimeError("握手被拒: " + head[:120].decode(errors="ignore"))

    def send(self, text):
        data = text.encode("utf-8")
        n = len(data)
        mask = os.urandom(4)
        if n < 126:
            hdr = struct.pack("!BB", 0x81, 0x80 | n)
        elif n < 65536:
            hdr = struct.pack("!BBH", 0x81, 0x80 | 126, n)
        else:
            hdr = struct.pack("!BBQ", 0x81, 0x80 | 127, n)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
        self.sock.sendall(hdr + mask + masked)

    def _read(self, n):
        while len(self.buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise RuntimeError("连接断开")
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def recv(self):
        while True:
            b0, b1 = self._read(2)
            opcode = b0 & 0x0F
            length = b1 & 0x7F
            if length == 126:
                length = struct.unpack("!H", self._read(2))[0]
            elif length == 127:
                length = struct.unpack("!Q", self._read(8))[0]
            payload = self._read(length) if length else b""
            if opcode == 0x8:
                raise RuntimeError("对端关闭")
            if opcode in (0x1, 0x2):
                return payload.decode("utf-8", "replace")
            # ping/pong 等忽略

    def close(self):
        try:
            self.sock.close()
        except Exception:
            pass


# ---------------- CDP 会话 ----------------

def find_page():
    for _ in range(40):
        try:
            with urllib.request.urlopen(BASE + "/json", timeout=3) as r:
                targets = json.loads(r.read().decode())
            pages = [t for t in targets if t.get("type") == "page"
                     and t.get("webSocketDebuggerUrl")]
            if pages:
                return pages[0]
        except Exception:
            pass
        time.sleep(0.5)
    raise RuntimeError("找不到 CDP 页面（应用是否带 --remote-debugging-port 启动？）")


class Session:
    def __init__(self):
        self.ws = WS(find_page()["webSocketDebuggerUrl"])
        self.seq = 0
        self.call("Runtime.enable")
        self.call("Page.enable")

    def call(self, method, params=None):
        self.seq += 1
        mid = self.seq
        self.ws.send(json.dumps({"id": mid, "method": method,
                                 "params": params or {}}))
        while True:
            msg = json.loads(self.ws.recv())
            if msg.get("id") == mid:
                if "error" in msg:
                    raise RuntimeError(f"{method}: {msg['error']}")
                return msg.get("result", {})

    def js(self, expr):
        r = self.call("Runtime.evaluate", {
            "expression": expr, "returnByValue": True, "awaitPromise": True})
        res = r.get("result", {})
        if r.get("exceptionDetails"):
            return {"__error__": str(r["exceptionDetails"])[:400]}
        return res.get("value")

    def mouse_click(self, x, y):
        """在 CSS 像素坐标处发一次真实鼠标点击。"""
        for kind in ("mousePressed", "mouseReleased"):
            self.call("Input.dispatchMouseEvent", {
                "type": kind, "x": x, "y": y, "button": "left",
                "clickCount": 1, "buttons": 1 if kind == "mousePressed" else 0})
        time.sleep(0.25)

    def right_click(self, x, y):
        """真实右键。"""
        for kind in ("mousePressed", "mouseReleased"):
            self.call("Input.dispatchMouseEvent", {
                "type": kind, "x": x, "y": y, "button": "right",
                "clickCount": 1, "buttons": 2 if kind == "mousePressed" else 0})
        time.sleep(0.35)

    def click_sel(self, selector, button="left"):
        """点某个元素的中心（真实鼠标事件）。"""
        box = self.js(f"""(() => {{
          const el = document.querySelector({json.dumps(selector)});
          if (!el) return null;
          const r = el.getBoundingClientRect();
          return {{x: r.x + r.width / 2, y: r.y + r.height / 2}};
        }})()""")
        if not box:
            raise RuntimeError(f"找不到元素：{selector}")
        if button == "right":
            self.right_click(box["x"], box["y"])
        else:
            self.mouse_click(box["x"], box["y"])
        return box

    def shot(self, path, clip=None, scale=1):
        params = {"format": "png"}
        if clip:
            x, y, w, h = clip
            params["clip"] = {"x": x, "y": y, "width": w, "height": h,
                              "scale": scale}
        r = self.call("Page.captureScreenshot", params)
        with open(path, "wb") as f:
            f.write(base64.b64decode(r["data"]))
        return path


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return 1
    cmd = sys.argv[1]
    s = Session()
    if cmd == "eval":
        print(json.dumps(s.js(sys.argv[2]), ensure_ascii=False, indent=2))
    elif cmd == "click":
        expr = (f"(() => {{const e = document.querySelector({json.dumps(sys.argv[2])});"
                f" if (!e) return 'NOT FOUND'; e.click(); return 'OK';}})()")
        print(s.js(expr))
    elif cmd == "shot":
        p = s.shot(sys.argv[2] if len(sys.argv) > 2 else "cdp.png")
        print("SHOT", p)
    elif cmd == "clip":
        # clip x,y,w,h [scale] —— CSS 像素坐标
        out = sys.argv[2]
        x, y, w, h = (float(v) for v in sys.argv[3].split(","))
        scale = float(sys.argv[4]) if len(sys.argv) > 4 else 1
        p = s.shot(out, clip=(x, y, w, h), scale=scale)
        print("SHOT", p)
    elif cmd == "rect":
        print(json.dumps(s.js(sys.argv[2]), ensure_ascii=False, indent=2))
    else:
        print("未知命令")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
