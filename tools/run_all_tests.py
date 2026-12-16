"""一键串行跑全量回归（验收基线的可复现 runner）。

用途
----
给 Lead/后续会话一条命令复现「全量回归基线」：``tests/test_*.py`` 全量 +
``tests/m0_smoke.py --no-gui`` + ``pet/selfcheck.py --report``。每个测试**独立子进程
串行执行**（不并发，避免把用户正在跑的桌宠卡死），带硬超时，输出每项 PASS/FAIL/耗时/条数
与失败清单；可选导出 JSON / Markdown 报告。

与手工逐个跑等价，但多了三件手工容易漏的事：

1. **失败原因初分类**：超时 / 无汇总行 / KWS ACL 环境债（``PermissionError WinError 5``）/
   其它异常，直接打在失败行里（真回归 vs 环境债的初判，最终由人复核）；
2. **环境快照**：git HEAD + 工作树脏文件 + Python/平台版本写进报告头 —— 并行分支在改文件时，
   基线的「可能中间态」有据可查；
3. **可追溯日志**：每个测试完整 stdout/stderr 落到 ``_data/test-runs/<时间戳>/``，失败可直接翻。

用法（在 ``app/`` 下，解释器用项目 venv）::

    ..\\.venv\\Scripts\\python.exe -X utf8 tools\\run_all_tests.py
    ..\\.venv\\Scripts\\python.exe -X utf8 tools\\run_all_tests.py --skip-heavy
    ..\\.venv\\Scripts\\python.exe -X utf8 tools\\run_all_tests.py --only test_senses_s5.py,test_proactive_s5.py
    ..\\.venv\\Scripts\\python.exe -X utf8 tools\\run_all_tests.py --md _data/report.md --json _data/report.json
    ..\\.venv\\Scripts\\python.exe -X utf8 tools\\run_all_tests.py --list

安全边界
--------
* **不碰用户正在运行的应用实例**（不 kill、不重启；``m0_smoke`` 自己起 host/pet 在随机端口、
  pet 用 ``--no-gui``，不会弹窗/不会连用户实例）；
* 只有 ``m0_smoke`` 会起临时子进程，约 15–40s；其余测试都是进程内/离屏；
* 重负载套件（act/costume/render/voice）默认排在最后，可用 ``--skip-heavy`` 先跑快的。

已知「沙箱环境债」（**不是代码回归**，详见 docs/acceptance-baseline.md）
------------------------------------------------------------------------
在 DSH workspace-write 沙箱里跑全量时，有 3 项会因**沙箱文件策略**失败，需在非沙箱/
完整权限会话复跑才全绿（历史同 HEAD 均绿）：

* ``test_fit_race_s2.py`` / ``test_costume_s2.py``：两个测试用 ``tempfile.mkdtemp()``/
  ``TemporaryDirectory`` 建临时目录（Windows 上以 0o700 创建），沙箱下该目录**同进程也写不进**
  （``PermissionError: [Errno 13]``，带 ``[sandbox: file access denied under workspace-write mode]``）；
  最小复现：``os.mkdir(p, 0o700)`` 后 ``p/x.json`` 写失败（``mkdir`` 默认 mode 则正常）。
* ``tests/m0_smoke.py``：``asyncio.create_subprocess_exec`` 在 Windows 用**命名管道**接子进程
  stdio，沙箱禁命名管道 → ``PermissionError: [WinError 5]``（``_winapi.CreateFile``）。需非沙箱复跑。

普通 CI/用户机（非 DSH 沙箱）下这三项应正常通过；退出码 0 = 全 PASS，1 = 有 FAIL/TIMEOUT。
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]
TESTS_DIR = APP_ROOT / "tests"
RUNS_DIR = APP_ROOT / "_data" / "test-runs"

# --------------------------------------------------------------------------- #
# 测试清单：先快后重（顺序固定，便于与历史基线逐项对比）
# --------------------------------------------------------------------------- #
#: 重负载/长耗时套件（真模型渲染、真 Qt 控件、ASR 加载、整进程冒烟）
HEAVY = (
    "test_voice_gsv_s3b.py",
    "test_voice_asr_s3a.py",
    "test_act_s2.py",
    "test_render_s2.py",
    "test_costume_s2.py",
    "test_fit_race_s2.py",
)

#: 期望顺序（先快后重；未知新测试文件由 discover_tests 自动追加末尾）
ORDER = [
    # ---- 核心契约 / 总线 / 集成 / 日志 ----
    "test_contracts_schema.py",
    "test_bus_roundtrip.py",
    "test_loopbridge.py",
    "test_integrate_quit.py",
    "test_frozen_support.py",
    "test_action_log.py",
    "test_logging_s6.py",
    "test_log_retention.py",
    # ---- 脑 / 人设 / 预算 / 记忆 / 关系（S4 / S4m） ----
    "test_brain_s4.py",
    "test_budget_32k_s4.py",
    "test_action_tags_s4.py",
    "test_expression_available_s4.py",
    "test_memory_throttle_s4.py",
    "test_relationship_baseline_s4.py",
    "test_session_catchup_s4.py",
    "test_memory_accept_s4.py",
    "test_memory_edit_s4m.py",
    "test_memory_ui_s4m.py",
    "test_memory_ui_v110.py",
    "test_memory_window_foreground_s4m.py",
    # ---- 感知 / 主动（S5） ----
    "test_senses_s5.py",
    "test_senses_watch.py",
    "test_proactive_s5.py",
    "test_proactive_greeting.py",
    # ---- 语音·说/听轻量测试（无重模型） ----
    "test_voice_accept_s3b.py",
    "test_voice_irodori_s3b.py",
    "test_voice_irodori_v5_s3b.py",
    "test_voice_style_caption_s3b.py",
    "test_tts_endpoint_guard_s3b.py",
    "test_voice_probe_matrix.py",
    "test_tts_recovery.py",
    "test_voice_cache_replay.py",
    "test_switch_tts.py",
    "test_asr_ab.py",
    # ---- UI / 设置 / 气泡 ----
    "test_bubble_s2.py",
    "test_bubble_sync.py",
    "test_bubble_contrast.py",
    "test_settings_s6.py",
    "test_settings_tts_s6.py",
    "test_settings_costume_combo.py",
    "test_settings_persist_v110.py",
    "test_ui_s6.py",
    "test_ui_accept_s6.py",
    "test_ui_tokens.py",
    "test_chat_ui_v110.py",
    "test_console_v110.py",
    # ---- 打包 / 发布 / 更新 / 资产清单 ----
    "test_pack_schema.py",
    "test_pack_cli.py",
    "test_pack_model.py",
    "test_pack_voice.py",
    "test_portable_setup.py",
    "test_release_preflight.py",
    "test_update.py",
    "test_asset_inventory.py",
    "test_costume_labels.py",
    "test_rewrite_idle_mtn.py",
    # ---- 载体 S2 轻量/中等 ----
    "test_click_s2.py",
    "test_menu_s2.py",
    "test_pet_bridge_s2.py",
    "test_window_s2.py",
    "test_scale_s2.py",
    "test_expression_stack_s2.py",
    "test_costume_fit_cache.py",
    "test_costume_guard_s2.py",
    "test_costume_live_switch.py",
    "test_engine_lifecycle.py",
    "test_engine_switch_gl.py",
    # ---- 重负载套件（HEAVY，排在末尾） ----
    "test_voice_gsv_s3b.py",
    "test_voice_asr_s3a.py",
    "test_render_s2.py",
    "test_act_s2.py",
    "test_fit_race_s2.py",
    "test_costume_s2.py",
]

#: 汇总行判定（各测试自己的结尾统计；只用于「无汇总行」初判，不当作通过依据）
SUMMARY_RE = re.compile(
    r"ALL PASS|FAIL|FAILED|PASS\s*\d+/\d+|test_voice_asr_s3a:|M0 smoke|"
    r"self-check|结论|report|^\s*PASS\s*$",
    re.IGNORECASE,
)
#: 已知环境债特征（KWS 唤醒词权重目录 ACL 不可读，见 docs/asr-status.md §5）
ACL_HINT_RE = re.compile(r"PermissionError|WinError 5|拒绝访问|Access is denied", re.IGNORECASE)


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _run_git(args: list[str]) -> str:
    try:
        out = subprocess.run(["git", *args], cwd=str(APP_ROOT), capture_output=True,
                             text=True, timeout=20)
        return (out.stdout or "").strip()
    except Exception:  # noqa: BLE001
        return ""


def discover_tests() -> list[str]:
    """发现 tests/test_*.py，按 ORDER 排序，未知文件追加末尾。"""
    found = sorted(p.name for p in TESTS_DIR.glob("test_*.py"))
    ordered = [name for name in ORDER if name in found]
    ordered += [name for name in found if name not in ORDER]
    return ordered


def _kill_tree(proc: subprocess.Popen) -> None:
    """超时后杀整棵进程树（m0_smoke 会起 host/pet 子进程）。"""
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                           capture_output=True, timeout=20)
        else:
            proc.kill()
    except Exception:  # noqa: BLE001
        try:
            proc.kill()
        except Exception:  # noqa: BLE001
            pass


def _count_lines(body: str) -> tuple[int, int]:
    """数用例级 PASS/FAIL 行（各测试打印 `  PASS  name` / `  FAIL  name` 风格）。"""
    pass_n = len(re.findall(r"^\s*PASS\b", body, re.MULTILINE))
    fail_n = len(re.findall(r"^\s*FAIL\b", body, re.MULTILINE))
    return pass_n, fail_n


def _summary_lines(body: str) -> list[str]:
    return [ln.strip() for ln in body.splitlines()
            if ln.strip() and SUMMARY_RE.search(ln)]


def _classify_failure(status: str, body: str, exit_code: int | None) -> str:
    """失败原因初分类（供报告标注；真回归/环境债/需真机由人最终判定）。"""
    if status == "TIMEOUT":
        return "TIMEOUT（疑似卡死/等待用户输入，需人工复核）"
    if "[sandbox: file access denied" in body:
        return ("沙箱文件策略环境债（tempfile/mkdtemp 0o700 目录写不进；"
                "见 docs/acceptance-baseline.md「环境债」）")
    if "asyncio" in body and "CreateFile" in body and "PermissionError" in body:
        return "沙箱命名管道环境债（asyncio 子进程 stdio；m0_smoke 需非沙箱会话复跑）"
    if ACL_HINT_RE.search(body):
        return "ACL/权限环境债（PermissionError/WinError 5；先确认是否 KWS 资源目录，勿当代码回归）"
    if not _summary_lines(body):
        return f"无汇总行（exit={exit_code}；疑似崩溃/import 失败，看日志尾部）"
    if re.search(r"ModuleNotFoundError|ImportError", body):
        return "依赖缺失（import 失败）"
    return f"有 FAIL 用例（exit={exit_code}）"


def run_one(name: str, extra_args: list[str], *, timeout_s: int, run_dir: Path) -> dict:
    """跑一个测试（独立子进程 + 超时 + 输出落盘），返回结构化结果。"""
    rel = name if name.startswith(("tests/", "pet/")) else f"tests/{name}"
    slug = re.sub(r"[^A-Za-z0-9_.-]", "_", name)
    out_path = run_dir / f"{slug}.out.log"
    err_path = run_dir / f"{slug}.err.log"
    env = dict(os.environ)
    env.setdefault("PYTHONIOENCODING", "utf-8")
    env.setdefault("PYTHONUNBUFFERED", "1")
    cmd = [sys.executable, "-X", "utf8", rel, *extra_args]
    t0 = time.perf_counter()
    timed_out = False
    stdout = stderr = ""
    exit_code: int | None = None
    try:
        proc = subprocess.Popen(
            cmd, cwd=str(APP_ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace", env=env,
        )
        try:
            stdout, stderr = proc.communicate(timeout=timeout_s)
            exit_code = proc.returncode
        except subprocess.TimeoutExpired:
            timed_out = True
            _kill_tree(proc)
            try:
                stdout, stderr = proc.communicate(timeout=30)
            except subprocess.TimeoutExpired:
                stdout, stderr = stdout, stderr
            exit_code = None
    except Exception as exc:  # noqa: BLE001
        stderr = f"runner error: {exc!r}"
    secs = round(time.perf_counter() - t0, 1)
    out_path.write_text(stdout or "", encoding="utf-8")
    err_path.write_text(stderr or "", encoding="utf-8")
    body = (stdout or "") + "\n" + (stderr or "")
    pass_n, fail_n = _count_lines(body)
    hits = _summary_lines(body)
    summary = hits[-1] if hits else ""
    if timed_out:
        status = "TIMEOUT"
    elif exit_code == 0:
        # 退出码是权威判据（各测试失败会返回非 0）；汇总行只用于展示/复核
        status = "PASS"
    else:
        status = "FAIL"
    reason = "" if status == "PASS" else _classify_failure(status, body, exit_code)
    return {
        "name": rel,
        "status": status,
        "exit": exit_code,
        "secs": secs,
        "pass_lines": pass_n,
        "fail_lines": fail_n,
        "summary": summary[:400],
        "summary_missing": not hits,
        "reason": reason,
        "out_log": str(out_path),
        "err_log": str(err_path),
    }


def _fmt_secs(secs: float) -> str:
    return f"{secs:.1f}s" if secs < 600 else f"{secs / 60:.1f}min"


def print_table(results: list[dict]) -> None:
    print("")
    print(f"{'#':>3}  {'结果':<8} {'耗时':>8}  {'PASS/FAIL':>10}  测试")
    print("-" * 96)
    for idx, rec in enumerate(results, 1):
        counts = f"{rec['pass_lines']}/{rec['fail_lines']}"
        line = (f"{idx:>3}  {rec['status']:<8} {_fmt_secs(rec['secs']):>8}  "
                f"{counts:>10}  {rec['name']}")
        print(line)
        if rec["summary"]:
            print(f"       └ {rec['summary'][:170]}")
        if rec["reason"]:
            print(f"       ⚠ {rec['reason']}")
    print("-" * 96)


def write_markdown(path: Path, results: list[dict], env: dict, total_secs: float) -> None:
    ok = [r for r in results if r["status"] == "PASS"]
    bad = [r for r in results if r["status"] != "PASS"]
    lines = [
        "# 全量回归结果（tools/run_all_tests.py 自动生成）",
        "",
        f"- 生成时间：{env['ended_at']}（开始 {env['started_at']}，总耗时 {_fmt_secs(total_secs)}）",
        f"- 解释器：`{env['python']}`",
        f"- 平台：{env['platform']}",
        f"- git HEAD：`{env['head'] or '(未知)'}`",
        f"- 工作树变更：{env['dirty'] or '干净'}",
        f"- 测试项：{len(results)}（PASS {len(ok)} / FAIL {len(bad)}）",
        "",
        "| # | 结果 | 耗时 | PASS/FAIL 行 | 测试 | 摘要 |",
        "|---|---|---|---|---|---|",
    ]
    for idx, rec in enumerate(results, 1):
        lines.append(
            f"| {idx} | {rec['status']} | {_fmt_secs(rec['secs'])} | "
            f"{rec['pass_lines']}/{rec['fail_lines']} | `{rec['name']}` | "
            f"{(rec['summary'] or '—').replace('|', '\\|')} |"
        )
    if bad:
        lines += ["", "## 失败项", ""]
        for rec in bad:
            lines += [
                f"### {rec['name']}（{rec['status']}，exit={rec['exit']}，{_fmt_secs(rec['secs'])}）",
                "",
                f"- 初分类：{rec['reason'] or '—'}",
                f"- 摘要：{rec['summary'] or '—'}",
                f"- 完整日志：`{rec['out_log']}`",
                "",
            ]
    else:
        lines += ["", "全部 PASS。", ""]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser(
        description="串行跑全量回归（tests/*.py + m0_smoke + pet/selfcheck --report）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="不碰用户正在运行的实例；每个测试独立子进程串行执行。",
    )
    ap.add_argument("--timeout", type=int, default=600, help="单测试超时秒数（默认 600）")
    ap.add_argument("--only", default="", help="逗号分隔，只跑点名测试（文件名或 tests/xxx.py）")
    ap.add_argument("--skip-heavy", action="store_true",
                    help=f"跳过重负载套件：{', '.join(HEAVY)}")
    ap.add_argument("--no-m0", action="store_true", help="不跑 tests/m0_smoke.py（整进程冒烟）")
    ap.add_argument("--no-selfcheck", action="store_true",
                    help="不跑 pet/selfcheck.py --report（真模型清单/动作组）")
    ap.add_argument("--fail-fast", action="store_true", help="首个失败后停止")
    ap.add_argument("--list", action="store_true", help="只列出将跑的测试，不执行")
    ap.add_argument("--md", default="", help="额外导出 Markdown 报告到该路径")
    ap.add_argument("--json", default="", help="额外导出 JSON 结果到该路径")
    args = ap.parse_args()

    cases: list[tuple[str, list[str]]] = [(name, []) for name in discover_tests()]
    if args.skip_heavy:
        cases = [c for c in cases if c[0] not in HEAVY]
    only = [x.strip() for x in args.only.split(",") if x.strip()]
    if only:
        cases = [c for c in cases if c[0] in only or f"tests/{c[0]}" in only]
    if not args.no_m0:
        cases.append(("tests/m0_smoke.py", ["--no-gui"]))
    if not args.no_selfcheck:
        cases.append(("pet/selfcheck.py", ["--report"]))

    if args.list:
        for idx, (name, extra) in enumerate(cases, 1):
            print(f"{idx:>3}. {name}" + (f" {' '.join(extra)}" if extra else ""))
        print(f"\n共 {len(cases)} 项")
        return 0

    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    run_dir = RUNS_DIR / ts
    run_dir.mkdir(parents=True, exist_ok=True)
    dirty = _run_git(["status", "--short"])
    env = {
        "started_at": _now(),
        "ended_at": "",
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "head": _run_git(["rev-parse", "HEAD"]),
        "dirty": ("; ".join(dirty.splitlines()) if dirty else ""),
        "run_dir": str(run_dir),
    }
    print(f"== 全量回归：{len(cases)} 项，串行，单测超时 {args.timeout}s ==")
    print(f"   HEAD={env['head'] or '(未知)'}  python={env['python']}")
    if dirty:
        print("   ⚠ 工作树有未提交变更（并行分支验收时结果可能含中间态）：")
        for line in dirty.splitlines():
            print(f"     {line}")
    print(f"   日志目录：{run_dir}")
    print("")

    results: list[dict] = []
    t_all = time.perf_counter()
    for idx, (name, extra) in enumerate(cases, 1):
        print(f"[{idx}/{len(cases)}] {name} ...", end="", flush=True)
        rec = run_one(name, extra, timeout_s=args.timeout, run_dir=run_dir)
        results.append(rec)
        print(f" {rec['status']} ({_fmt_secs(rec['secs'])})")
        if rec["status"] != "PASS":
            print(f"       ⚠ {rec['reason']}")
            if rec["summary"]:
                print(f"       摘要：{rec['summary'][:200]}")
            if args.fail_fast:
                print("   --fail-fast：停止后续测试")
                break
        time.sleep(0.3)

    total_secs = time.perf_counter() - t_all
    env["ended_at"] = _now()
    print_table(results)
    ok = [r for r in results if r["status"] == "PASS"]
    bad = [r for r in results if r["status"] != "PASS"]
    print(f"汇总：PASS {len(ok)} / FAIL {len(bad)} / 共 {len(results)} 项，"
          f"总耗时 {_fmt_secs(total_secs)}")
    if bad:
        print("失败项：")
        for rec in bad:
            print(f"  - {rec['name']}[{rec['status']}] ← {rec['reason']}")
    print(f"完整日志：{run_dir}")

    if args.md:
        write_markdown(Path(args.md), results, env, total_secs)
        print(f"Markdown 报告：{args.md}")
    if args.json:
        payload = {"env": env, "total_secs": round(total_secs, 1), "results": results}
        Path(args.json).parent.mkdir(parents=True, exist_ok=True)
        Path(args.json).write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                                   encoding="utf-8")
        print(f"JSON 结果：{args.json}")
    return 0 if not bad else 1


if __name__ == "__main__":
    raise SystemExit(main())
