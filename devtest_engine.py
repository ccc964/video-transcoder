# -*- coding: utf-8 -*-
"""开发调试用：引擎选择逻辑的单元测试。

规则（用户定的）：
  默认用 Qwen3（显卡 · 中文最准）；检测不到就自动改用纯 CPU 的 SenseVoice。
  用户在设置里明确选过的引擎优先听用户的，但选的那个没装时同样自动降级。

纯逻辑，不用起界面，几秒钟跑完。
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import transcriber

PASS, FAIL = [], []


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print(("  PASS " if cond else "  FAIL ") + name + (f"  |  {detail}" if detail else ""))
    return cond


def eng(eid, ok=True):
    return {"id": eid, "label": eid, "ok": ok}


def picked(ids, prefer=""):
    rows = [eng(i) for i in ids]
    spec = transcriber.pick_engine(rows, prefer)
    return spec["id"] if spec else ""


def main():
    print("=== 默认优先级 ===")
    check("三样都有 → 默认 Qwen3",
          picked(["sensevoice", "qwen3", "whisper"]) == "qwen3")
    check("只有 SenseVoice + Whisper → 走 CPU 的 SenseVoice",
          picked(["sensevoice", "whisper"]) == "sensevoice")
    check("只有 Whisper → Whisper",
          picked(["whisper"]) == "whisper")
    check("只剩 Qwen3 → Qwen3",
          picked(["qwen3"]) == "qwen3")
    check("一个都没有 → None",
          transcriber.pick_engine([], "") is None)

    print("\n=== 检测不到 Qwen 就用 CPU ===")
    check("配置写着 qwen3，但机器上没装 → 自动用 SenseVoice",
          picked(["sensevoice", "whisper"], "qwen3") == "sensevoice")
    check("配置写着 qwen3，只剩 Whisper → 用 Whisper",
          picked(["whisper"], "qwen3") == "whisper")
    check("引擎探测到但环境不完整(ok=False) 不算可用",
          transcriber.pick_engine(
              [eng("qwen3", ok=False), eng("sensevoice")], "")["id"] == "sensevoice")

    print("\n=== 用户明确选过就听用户的 ===")
    check("选了 whisper 且装了 → 用 whisper",
          picked(["qwen3", "sensevoice", "whisper"], "whisper") == "whisper")
    check("选了 sensevoice 且装了 → 用 sensevoice",
          picked(["qwen3", "sensevoice", "whisper"], "sensevoice") == "sensevoice")
    check("选了 qwen3 且装了 → 用 qwen3",
          picked(["qwen3", "sensevoice", "whisper"], "qwen3") == "qwen3")

    print("\n=== 本机实际情况 ===")
    rows = transcriber.probe_engines()
    for r in rows:
        print(f"   {r['id']:<11} 可用={r['ok']}  {r.get('note') or r.get('reason')}")
    eff = transcriber.pick_engine(rows, "")
    check("本机默认识别出的引擎是 Qwen3",
          eff and eff["id"] == "qwen3", eff["id"] if eff else "无")

    print(f"\n结果：{len(PASS)} 通过 / {len(FAIL)} 失败")
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())
