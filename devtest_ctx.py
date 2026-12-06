# -*- coding: utf-8 -*-
"""右键菜单（主播移除）端到端测试。"""
import json
import sys
import time

import cdp

s = cdp.Session()
FAIL = []


def ck(name, cond, detail=""):
    print(("  PASS " if cond else "  FAIL ") + name + (f"  |  {detail}" if detail else ""))
    if not cond:
        FAIL.append(name)


def menu_state():
    return s.js("""(() => {
      const m = document.querySelector('#ctxMenu');
      if (!m || m.hidden) return {open: false};
      return {open: true,
              items: [...m.querySelectorAll('.ctx-item')].map(b => b.textContent.trim()),
              actions: [...m.querySelectorAll('.ctx-btn')].map(b => b.textContent.trim()),
              head: m.querySelector('.ctx-head') ? m.querySelector('.ctx-head').textContent : null,
              rect: (() => { const r = m.getBoundingClientRect();
                return {w: Math.round(r.width), h: Math.round(r.height),
                        x: Math.round(r.x), y: Math.round(r.y)}; })(),
              inViewport: (() => { const r = m.getBoundingClientRect();
                return r.x >= 0 && r.y >= 0 &&
                       r.right <= window.innerWidth && r.bottom <= window.innerHeight; })()};
    })()""")


def rightclick_channel():
    box = s.js("""(() => { const el = document.querySelector('#channels .channel');
      if (!el) return null;
      const r = el.getBoundingClientRect();
      return {x: r.x + r.width / 2, y: r.y + r.height / 2}; })()""")
    if not box:
        return None
    s.right_click(box["x"], box["y"])
    time.sleep(0.7)
    return box


print("=== A. 右键菜单内容 ===")
rightclick_channel()
st = menu_state()
print("  ", json.dumps(st, ensure_ascii=False))
ck("右键能弹出菜单", st.get("open") is True)
ck("有「移除主播」项", "移除主播" in (st.get("items") or []), str(st.get("items")))
ck("菜单显示主播名", bool(st.get("head")), str(st.get("head")))
ck("菜单完整落在视口内", st.get("inViewport") is True, json.dumps(st.get("rect")))

print("\n=== B. 点「移除主播」→ 二次确认 ===")
s.click_sel('#ctxMenu .ctx-item[data-a="remove"]')
time.sleep(0.6)
st2 = menu_state()
print("  ", json.dumps(st2, ensure_ascii=False))
ck("切到确认态", st2.get("actions") == ["取消", "移除"], str(st2.get("actions")))
ck("确认态提示了不会删视频",
   "视频" in s.js("(document.querySelector('#ctxMenu .ctx-note')||{}).textContent || ''"),
   s.js("(document.querySelector('#ctxMenu .ctx-note')||{}).textContent || ''"))
s.shot("devshots/31_ctx_confirm.png")

print("\n=== C. 确认态点「取消」 ===")
s.click_sel('#ctxMenu .ctx-btn[data-a="cancel"]')
time.sleep(0.6)
n = s.js("(S.data.channels||[]).length")
ck("菜单关闭", menu_state().get("open") is not True)
ck("主播还在", n >= 1, f"{n} 个")

print("\n=== D. Esc 关闭 ===")
rightclick_channel()
ck("菜单已开", menu_state().get("open") is True)
s.js("document.dispatchEvent(new KeyboardEvent('keydown', {key:'Escape', bubbles:true}))")
time.sleep(0.5)
ck("Esc 后关闭", menu_state().get("open") is not True)

print("\n=== E. 点菜单外关闭 ===")
rightclick_channel()
# 真实点击是从元素冒泡到 document 的，所以要派发到具体元素上
s.js("""(() => {
  const el = document.querySelector('#topbar h1');
  el.dispatchEvent(new MouseEvent('mousedown', {bubbles: true}));
})()""")
time.sleep(0.5)
ck("点空白处关闭", menu_state().get("open") is not True)

print("\n=== F. 真正执行移除 ===")
before = s.js("(S.data.channels||[]).length")
cid = s.js("(S.data.channels||[])[0] ? S.data.channels[0].id : ''")
rightclick_channel()
s.click_sel('#ctxMenu .ctx-item[data-a="remove"]')
time.sleep(0.6)
s.click_sel('#ctxMenu .ctx-btn[data-a="confirm"]')
time.sleep(3.0)
after = s.js("(S.data.channels||[]).length")
print("  ", json.dumps({
    "前": before, "后": after,
    "侧栏渲染条数": s.js("document.querySelectorAll('#channels .channel').length"),
    "菜单已关": menu_state().get("open") is not True,
    "最后日志": s.js("(S.data.logs||[]).slice(-1)[0] ? S.data.logs.slice(-1)[0].text : ''"),
}, ensure_ascii=False))
ck("主播被移除", after == before - 1, f"{before} -> {after}")
ck("侧栏同步移除", s.js("document.querySelectorAll('#channels .channel').length") == after)
ck("菜单已关闭", menu_state().get("open") is not True)

# 头像缓存不该留孤儿文件（打包后走 %LOCALAPPDATA%，开发版走项目目录）
from pathlib import Path
import os
proj = Path(__file__).parent
lil = Path(os.environ.get("LOCALAPPDATA", "")) / "LiveRec" / "avatars"
leftover = [p for p in (proj / "avatars", lil) if p.is_dir() and (p / f"{cid}.jpg").exists()]
ck("移除后头像缓存已清理", not leftover, str(leftover))

print("\n" + "=" * 50)
print(f"失败 {len(FAIL)} 项" + (": " + ", ".join(FAIL) if FAIL else "，全部通过"))
sys.exit(1 if FAIL else 0)
