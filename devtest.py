# -*- coding: utf-8 -*-
"""开发调试用：通过 CDP 对界面做 DOM 级断言。

比截图靠谱 —— 截图只能看个大概，DOM 断言能给出确定结论。
"""
import json
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import cdp

PASS, FAIL = [], []


def make_sample_video(dst):
    """造一个 8 秒的小 mp4（带一声响，够转写链路跑通）。没有 ffmpeg 就返回 False。"""
    ff = None
    for cand in (r"C:\ProgramData\chocolatey\bin\ffmpeg.exe", "ffmpeg"):
        try:
            r = subprocess.run([cand, "-version"], capture_output=True, timeout=20)
            if r.returncode == 0:
                ff = cand
                break
        except Exception:
            continue
    if not ff:
        return False
    try:
        r = subprocess.run(
            [ff, "-y", "-v", "error", "-f", "lavfi", "-i",
             "testsrc=size=320x180:rate=10:duration=8",
             "-f", "lavfi", "-i", "sine=frequency=440:duration=8",
             "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
             "-c:a", "aac", str(dst)],
            capture_output=True, timeout=180)
        return r.returncode == 0 and dst.is_file()
    except Exception:
        return False


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print(("  PASS " if cond else "  FAIL ") + name + (f"  |  {detail}" if detail else ""))
    return cond


def set_mode(s, mode):
    """视频处理的子模式：transcode（转码）/ transcribe（转写）。"""
    s.js(f"(async () => {{ await window.pywebview.api.set_vp_mode('{mode}'); }})()")
    time.sleep(2.2)


def goto(s, view):
    """侧栏 nav 是开关式的，先归位再点，保证一定切过去。"""
    s.js("S.view = 'channel'; render(S.data);")
    time.sleep(0.4)
    s.js(f"document.querySelector('#nav{view}').click();")
    time.sleep(1.5)


def main():
    s = cdp.Session()
    print("=== 0. 页面就绪 ===")
    check("pywebview API 已挂载",
          s.js("!!(window.pywebview && window.pywebview.api)") is True)

    # ---------------- 1. 滑块尺寸 ----------------
    print("\n=== 1. 画质滑块（要求：弄小一点） ===")
    goto(s, "Transcode")
    set_mode(s, "transcode")
    cq = s.js("""(() => {
      const el = document.querySelector('#tcCq');
      if (!el) return null;
      const r = el.getBoundingClientRect();
      const cs = getComputedStyle(el);
      return {w: Math.round(r.width), h: Math.round(r.height),
              track: getComputedStyle(el, '::-webkit-slider-runnable-track').height,
              thumb: getComputedStyle(el, '::-webkit-slider-thumb').width,
              value: el.value, min: el.min, max: el.max};
    })()""")
    print("   滑块实测:", json.dumps(cq, ensure_ascii=False))
    check("滑块存在", cq is not None)
    if cq:
        check("滑块宽度已收窄 (<=190px)", cq["w"] <= 190, f"{cq['w']}px")
        check("滑块高度已收窄 (<=16px)", cq["h"] <= 16, f"{cq['h']}px")
        check("数值范围仍可用", cq["min"] == "16" and cq["max"] == "32",
              f'{cq["min"]}~{cq["max"]}')
    # 伪元素样式 Chrome 解析不出来，直接查样式表里的声明
    css = open("web/style.css", encoding="utf-8").read()
    check("样式表里轨道为 3px", "height: 3px" in css)
    check("样式表里滑块头为 11px", "width: 11px" in css)

    # ---------------- 2. 下拉菜单不跳没 ----------------
    print("\n=== 2. 转写输出格式下拉菜单（要求：点击不跳没） ===")
    set_mode(s, "transcribe")
    before = s.js("""(() => {
      const el = document.querySelector('#asrFmt');
      if (!el) return null;
      window.__asrRef = el;
      return {opts: [...el.options].map(o => o.value), value: el.value};
    })()""")
    check("转写模式下拉存在", before is not None, json.dumps(before, ensure_ascii=False))
    # 等 3 轮轮询（poll 每秒一次）后，节点应仍是同一个对象
    time.sleep(3.2)
    after = s.js("""(() => {
      const el = document.querySelector('#asrFmt');
      return {sameNode: el === window.__asrRef,
              stillThere: !!el,
              value: el ? el.value : null};
    })()""")
    print("   3 秒后:", json.dumps(after, ensure_ascii=False))
    check("轮询后下拉节点未被重建（点击不会跳没）", after["sameNode"] is True)
    check("下拉仍保留选中值", after["value"] == before["value"], after["value"])

    # 真的改一次值，确认能落库
    s.js("""(() => { const el = document.querySelector('#asrFmt');
        el.value = 'srt';
        el.dispatchEvent(new Event('change', {bubbles: true})); })()""")
    time.sleep(1.6)
    saved = s.js("""(async () => {
      const st = await window.pywebview.api.state();
      return st.transcode.opts.asr_format;
    })()""")
    check("下拉改动已保存到后端", saved == "srt", f"asr_format={saved}")
    s.js("""(() => { const el = document.querySelector('#asrFmt');
        el.value = 'both';
        el.dispatchEvent(new Event('change', {bubbles: true})); })()""")
    time.sleep(1.2)

    # ---------------- 3. 视频管理 ----------------
    print("\n=== 3. 视频管理（要求：独立视图、管理所有已录制视频、一键转写/转码） ===")
    goto(s, "Library")
    title = s.js("document.querySelector('#topbar h1') ? document.querySelector('#topbar h1').textContent : ''")
    check("顶栏标题为「视频管理」", title == "视频管理", title)

    lib = s.js("""(() => {
      const shell = document.querySelector('#libShell') || document.querySelector('#libBar');
      const rows = [...document.querySelectorAll('#libList .lib-row')];
      return {
        hasShell: !!shell,
        hasSearch: !!document.querySelector('#libSearch'),
        hasSort: !!document.querySelector('#libSort'),
        hasBatchTr: !!document.querySelector('#libBatchTr'),
        hasBatchTc: !!document.querySelector('#libBatchTc'),
        rowCount: rows.length,
        firstRow: rows[0] ? {
          name: rows[0].querySelector('.lib-name').textContent,
          tags: [...rows[0].querySelectorAll('.lib-tag')].map(t => t.textContent),
          actions: [...rows[0].querySelectorAll('.lib-actions button')].map(b => b.textContent),
          hasCheck: !!rows[0].querySelector('input[type=checkbox]'),
        btnOpacity: rows[0].querySelector('.row-btn')
          ? getComputedStyle(rows[0].querySelector('.row-btn')).opacity : null,
        } : null,
        // 关键：视频管理不能跟视频处理用同一套结构
        hasTcPanel: !!document.querySelector('#tcCq'),
        hasModeGrid: !!document.querySelector('.mode-grid'),
        hasSegSwitch: !!document.querySelector('.seg-switch'),
      };
    })()""")
    print("   视频管理 DOM:", json.dumps(lib, ensure_ascii=False, indent=2))
    check("视频管理是独立视图（有 #libBar 外壳）", lib["hasShell"] is True)
    check("有搜索框", lib["hasSearch"] is True)
    check("有排序下拉", lib["hasSort"] is True)
    check("有批量转写按钮", lib["hasBatchTr"] is True)
    check("有批量转码按钮", lib["hasBatchTc"] is True)
    check("列表有内容（>0 行）", lib["rowCount"] > 0, f'{lib["rowCount"]} 行')
    check("不与视频处理重叠（无画质滑块）", lib["hasTcPanel"] is False)
    check("不与视频处理重叠（无转码方式卡片）", lib["hasModeGrid"] is False)
    check("不与视频处理重叠（无转码/转写分段控件）", lib["hasSegSwitch"] is False)
    if lib["firstRow"]:
        check("每行有复选框", lib["firstRow"]["hasCheck"] is True)
        check("每行有一键转写/一键转码/定位",
              set(lib["firstRow"]["actions"]) >= {"转写", "转码", "定位"},
              str(lib["firstRow"]["actions"]))
        check("每行显示文件名", bool(lib["firstRow"]["name"]), lib["firstRow"]["name"])
        check("每行显示大小/时长/时间等标签", len(lib["firstRow"]["tags"]) >= 3,
              str(lib["firstRow"]["tags"]))
        check("操作按钮真实可见（不是隐形）", lib["firstRow"]["btnOpacity"] == "1",
              str(lib["firstRow"]["btnOpacity"]))

    # 勾选交互
    print("\n   -- 勾选交互 --")
    s.click_sel("#libList .lib-row input[type=checkbox]")
    time.sleep(1.0)
    sel = s.js("""(() => ({
      selCount: S.lib.sel.size,
      rowOn: !!document.querySelector('#libList .lib-row.is-on'),
      batchDisabled: document.querySelector('#libBatchTr').disabled,
      selText: document.querySelector('#libSelInfo').textContent,
    }))()""")
    print("   勾选后:", json.dumps(sel, ensure_ascii=False))
    check("勾选已记入状态", sel["selCount"] == 1, str(sel["selCount"]))
    check("行高亮", sel["rowOn"] is True)
    check("批量按钮已启用", sel["batchDisabled"] is False)
    check("已选计数文案正确", "已选 1" in sel["selText"], sel["selText"])

    # 搜索过滤
    print("\n   -- 搜索过滤 --")
    # 用真实列表里的某个片段来搜，保证在任何数据集上都能命中
    sample = s.js("""(() => {
      const n = document.querySelector('#libList .lib-name');
      if (!n) return null;
      const t = n.textContent;
      return t.length > 6 ? t.slice(2, 6) : t;
    })()""")
    s.js(f"""(() => {{ const el = document.querySelector('#libSearch');
        el.focus();
        el.value = {json.dumps(sample or '')};
        el.dispatchEvent(new Event('input', {{bubbles:true}})); }})()""")
    time.sleep(1.0)
    filtered = s.js("""(() => ({
      rows: document.querySelectorAll('#libList .lib-row').length,
      focus: document.activeElement ? document.activeElement.id : null,
      names: [...document.querySelectorAll('#libList .lib-name')].map(n => n.textContent),
    }))()""")
    print("   过滤后:", json.dumps(filtered, ensure_ascii=False))
    check("搜索能过滤", filtered["rows"] >= 1, f'{filtered["rows"]} 行')
    check("搜索时输入框不丢焦点", filtered["focus"] == "libSearch", str(filtered["focus"]))
    # 关键：轮询每秒重渲染，也不能把焦点从输入框抢走
    time.sleep(2.5)
    still = s.js("document.activeElement ? document.activeElement.id : null")
    check("多轮轮询后焦点仍在输入框", still == "libSearch", str(still))
    s.js("""(() => { const el = document.querySelector('#libSearch');
        el.value = ''; el.dispatchEvent(new Event('input', {bubbles:true})); })()""")
    time.sleep(0.9)

    # ---------------- 3b. 一键转写（真实链路） ----------------
    print("\n   -- 一键转写真实链路 --")
    # 自带一个小样本目录，测试不依赖任何已有数据，也不会去动用户的真实录像
    tmp = Path(tempfile.mkdtemp(prefix="vt_devtest_"))
    sample_mp4 = tmp / "样本-2026-12-07.mp4"
    made = make_sample_video(sample_mp4)
    if not made:
        check("能造出测试样本视频", False, "ffmpeg 不可用，跳过转写链路")
    else:
        s.js(f"""(async () => {{
          S.lib.root = {json.dumps(str(tmp))};
          await loadLibrary();
        }})()""")
        time.sleep(2.0)
        rows = s.js("document.querySelectorAll('#libList .lib-row').length")
        print(f"   切到样本目录 {tmp}，行数 {rows}")
        check("可切换管理目录", rows == 1, f"{rows} 行")

        s.js("""(() => {
          const rows = [...document.querySelectorAll('#libList .lib-row')];
          const target = rows[0];
          target.querySelector('.lib-do[data-m="transcribe"]').click();
        })()""")
        time.sleep(2.0)
        running = s.js("""(() => {
          const p = (S.data && S.data.library && S.data.library.prog) || {};
          const box = document.querySelector('#libProg');
          return {running: !!p.running, mode: p.mode, done: p.done, total: p.total,
                  progHidden: box ? box.hidden : null,
                  text: document.querySelector('#libProgText') ?
                        document.querySelector('#libProgText').textContent : ''};
        })()""")
        print("   处理中:", json.dumps(running, ensure_ascii=False))
        check("一键转写已启动后台任务", running["running"] is True or running["total"] > 0,
              json.dumps(running, ensure_ascii=False))
        check("进度条在视频管理里可见", running["progHidden"] is False)
        # 等它跑完
        t0 = time.time()
        while time.time() - t0 < 180:
            st = s.js("S.data.library.prog.running")
            if st is False:
                break
            time.sleep(1.5)
        fin = s.js("""(() => {
          const p = S.data.library.prog;
          const rows = [...document.querySelectorAll('#libList .lib-row')];
          return {done: p.done, ok: p.ok, fail: p.fail, running: p.running,
                  hasOkTag: rows.some(r => r.querySelector('.lib-tag.is-ok'))};
        })()""")
        print("   处理完成:", json.dumps(fin, ensure_ascii=False))
        check("转写任务完成且成功", fin["ok"] >= 1 and fin["fail"] == 0,
              json.dumps(fin, ensure_ascii=False))
        check("列表刷新出「有文稿/有字幕」标记", fin["hasOkTag"] is True)
        check("产物落在源文件旁",
              sample_mp4.with_suffix(".txt").is_file()
              and sample_mp4.with_suffix(".srt").is_file(),
              str(list(p.name for p in tmp.iterdir())))
        # 还原到默认目录
        s.js("(async () => { S.lib.root = ''; await loadLibrary(); })()")
        time.sleep(1.5)
        shutil.rmtree(tmp, ignore_errors=True)

    # ---------------- 3c. 视图切换回归 ----------------
    print("   -- 视图切换后内容不能丢 --")
    goto(s, "Transcode")
    set_mode(s, "transcode")
    a = s.js("""(() => ({
      title: document.querySelector('#topbar h1').textContent,
      hasSlider: !!document.querySelector('#tcCq'),
      hasModeGrid: !!document.querySelector('.mode-grid'),
      hero: !!document.querySelector('.hero-card'),
    }))()""")
    print("   转码页:", json.dumps(a, ensure_ascii=False))
    check("转码页标题正确", a["title"] == "视频处理", a["title"])
    check("转码页确实渲染了画质滑块", a["hasSlider"] is True)
    check("转码页没有混入主播面板", a["hero"] is False)
    goto(s, "Transcode")
    b = s.js("""(() => ({
      title: document.querySelector('#topbar h1').textContent,
      hasSlider: !!document.querySelector('#tcCq'),
      hero: !!document.querySelector('.hero-card'),
    }))()""")
    print("   切走再切回:", json.dumps(b, ensure_ascii=False))
    check("来回切换后内容仍是转码页（不被主播面板顶掉）",
          b["hasSlider"] is True and b["hero"] is False, json.dumps(b, ensure_ascii=False))

    # ---------------- 4. 抖音头像 ----------------
    print("\n=== 4. 主播抖音头像 ===")
    goto(s, "Transcode")
    # 没有主播就临时加一个（验证完再删掉，不留痕迹）
    had = s.js("(S.data.channels || []).length")
    tmp_cid = ""
    if not had:
        print("   当前没有主播，临时加一个测试主播…")
        r = s.js("""(async () => {
          try { return await window.pywebview.api.add_channel('Gxq_0325'); }
          catch (e) { return {ok: false, error: String(e)}; }
        })()""")
        print("   add_channel:", json.dumps(r, ensure_ascii=False))
        time.sleep(3.0)
        tmp_cid = (r or {}).get("id") or ""
    s.js("document.querySelector('#channels .channel').click()")
    time.sleep(2.0)
    av = s.js("""(() => {
      const img = document.querySelector('.avatar-img');
      const box = document.querySelector('.avatar');
      return {
        hasImg: !!img,
        srcPrefix: img ? img.src.slice(0, 30) : '',
        srcLen: img ? img.src.length : 0,
        isDataUri: img ? img.src.startsWith('data:image/jpeg;base64,') : false,
        hasFallback: !!box,
        rect: img ? (() => { const r = img.getBoundingClientRect();
                      return {w: Math.round(r.width), h: Math.round(r.height)}; })() : null,
        natural: img ? {w: img.naturalWidth, h: img.naturalHeight} : null,
      };
    })()""")
    print("   头像:", json.dumps(av, ensure_ascii=False))
    check("侧栏渲染的是 <img> 头像", av["hasImg"] is True)
    check("头像是本地 data URI（不依赖外网）", av["isDataUri"] is True)
    check("头像数据非空", av["srcLen"] > 500, f'{av["srcLen"]} 字符')
    check("头像实际加载成功", (av["natural"] or {}).get("w", 0) > 0,
          json.dumps(av["natural"]))
    check("头像尺寸正常（圆形 34px）",
          av["rect"] and 24 <= av["rect"]["w"] <= 44, json.dumps(av["rect"]))

    if tmp_cid:
        s.js(f"""(async () => {{ await window.pywebview.api.remove_channel('{tmp_cid}'); }})()""")
        time.sleep(1.5)
        left = s.js("(S.data.channels || []).length")
        check("临时测试主播已清理", left == 0, f"剩 {left} 个")

    # ---------------- 汇总 ----------------
    print("\n" + "=" * 58)
    print(f"通过 {len(PASS)} 项，失败 {len(FAIL)} 项")
    if FAIL:
        print("失败项：")
        for f in FAIL:
            print("  -", f)
    print("=" * 58)
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
