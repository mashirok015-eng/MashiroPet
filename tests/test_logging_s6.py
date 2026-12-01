# -*- coding: utf-8 -*-
"""S6e / task-1 单测：host 进程内日志管道（UTF-8 落盘、长行不截断、非 run.cmd 启动也有日志）。

背景（HANDOVER §A5 批次 C；真机证据 2026-11-19 23:05:30 实例
``logs/run-20261119-230530.log``）：旧 ``run.cmd`` 用 PowerShell ``& python ... *>> $log``
重定向，有三个硬伤——

1. **中文全错码**：UTF-8 输出字节被 PowerShell 5.1 按 CP936 解码再存成 UTF-16LE
   （``FF FE`` BOM），中文变 ``鎵樼洏鑿滃崟`` 之类；
2. **每行被折到 119/120 字符**：长行（``[turn #] 收尾`` / ``[sync]`` / ``[bubble]``）
   尾部字段 ``hit=`` / ``out=`` / ``actions=`` / ``trace=`` 被折走；
3. **非 run.cmd 启动无落盘日志**（``--once`` / ``--chat`` 自证最常用入口）。

修复 = :mod:`host.logging_setup`：host 进程内 ``logging.FileHandler`` 直写 UTF-8 到
``_data/logs/run-YYYYMMDD-HHMMSS.log``；本文件锁住这三点 + 控制台镜像语义。

覆盖（对 task-1 验收点）：
1. 文件名/目录约定：``<log_dir>/run-YYYYMMDD-HHMMSS.log``，默认 ``app/_data/logs``；
2. **中文正确**：UTF-8 无 BOM，中文原文逐字可从盘上读回；
3. **单行 >120 字符不截断/不折行**（造 600+ 字符长 trace/JSON，断言一整行原样落盘）；
4. **非 run.cmd 启动也生成日志**：``python -m host.main --once ... --no-tts`` 子进程短跑；
5. 控制台镜像开关：``console=False``（``--ui`` 用）不写 stderr，``console=True`` 才镜像；
6. ``setup_logging`` 可重复调用：不叠 handler、文件路径可查（``current_log_path``）；
7. 环境变量 ``MASHIRO_LOG_DIR`` 覆盖目录（测试隔离用，避免污染真机日志目录）。

跑法::

    cd app
    .venv\\Scripts\\python.exe -X utf8 tests/test_logging_s6.py

不会：起/停 TTS 9880、弹窗、出声、碰正在运行的 app 进程、联网（除 ``test_non_run_cmd``
短跑一轮 brain，用 ``--no-tts --port 0`` + 独立 sqlite，行为同 HANDOVER 的自证入口）。
"""

from __future__ import annotations

import contextlib
import io
import json
import logging
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from host.logging_setup import (                               # noqa: E402
    CONSOLE_ENV,
    LOG_DIR_ENV,
    current_log_path,
    default_log_dir,
    setup_logging,
    teardown_logging,
)

#: 本测试的临时根（在 gitignore 的 ``_data/test-tmp`` 下，跑完清掉）
TEST_ROOT = APP_ROOT / "_data" / "test-tmp" / f"logging-s6-{os.getpid()}"

_LOG_NAME_RE = re.compile(r"^run-\d{8}-\d{6}\.log$")


# --------------------------------------------------------------------------- #
# 工具
# --------------------------------------------------------------------------- #
def _case_dir(name: str) -> Path:
    path = TEST_ROOT / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def _reset() -> None:
    """每个用例前后清干净：卸 handler（释放 Windows 文件句柄）+ 清 ``MASHIRO_LOG_*``。"""
    teardown_logging()
    os.environ.pop(CONSOLE_ENV, None)


def _read(path: Path) -> tuple[bytes, str]:
    raw = path.read_bytes()
    return raw, raw.decode("utf-8")          # 严格 UTF-8：错码/UTF-16 会直接抛异常


def _marked_handlers() -> list[logging.Handler]:
    root = logging.getLogger()
    return [h for h in root.handlers if getattr(h, "_mashiro_logging", False)]


def _console_handlers() -> list[logging.Handler]:
    return [h for h in _marked_handlers() if getattr(h, "_mashiro_kind", "") == "console"]


def _file_handlers() -> list[logging.Handler]:
    return [h for h in _marked_handlers() if getattr(h, "_mashiro_kind", "") == "file"]


def _assert_utf8_no_bom(path: Path) -> tuple[bytes, str]:
    """断言 UTF-8 无 BOM 且严格可解码（旧管道是 UTF-16LE + BOM）。"""
    raw, text = _read(path)
    assert raw[:2] != b"\xff\xfe", f"日志仍是 UTF-16LE（旧 PowerShell 重定向残留）：{path}"
    assert raw[:3] != b"\xef\xbb\xbf", f"日志有 UTF-8 BOM，不符合预期：{path}"
    return raw, text


# --------------------------------------------------------------------------- #
# 1. 文件名 / 目录约定
# --------------------------------------------------------------------------- #
def test_log_path_name_and_dir() -> None:
    """``setup_logging(log_dir=…)`` → ``<dir>/run-YYYYMMDD-HHMMSS.log``。"""
    _reset()
    case = _case_dir("name")
    path = setup_logging("INFO", log_dir=case, console=False)
    assert path is not None, "setup_logging 返回 None（目录明明可写）"
    assert path.parent == case.resolve(), f"日志目录不对：{path.parent} != {case.resolve()}"
    assert _LOG_NAME_RE.match(path.name), f"文件名不是 run-YYYYMMDD-HHMMSS.log：{path.name}"
    assert path.exists(), "FileHandler(delay=False) 应立刻创建文件"
    assert current_log_path() is not None and current_log_path().name == path.name
    print(f"     [name] {path.name}")


def test_default_log_dir_is_data_logs() -> None:
    """默认目录 = ``app/_data/logs``；``MASHIRO_LOG_DIR`` 覆盖优先。"""
    _reset()
    os.environ.pop(LOG_DIR_ENV, None)
    expected = APP_ROOT / "_data" / "logs"
    assert default_log_dir() == expected, f"默认目录不对：{default_log_dir()} != {expected}"

    case = _case_dir("env-override") / "custom-logs"
    os.environ[LOG_DIR_ENV] = str(case)
    try:
        assert default_log_dir() == case.resolve(), "MASHIRO_LOG_DIR 没有覆盖默认目录"
        path = setup_logging("INFO", console=False)          # log_dir=None → 读 env
        assert path is not None and path.parent == case.resolve()
    finally:
        os.environ.pop(LOG_DIR_ENV, None)
    print(f"     [dir] default={expected}  env_override={case}")


# --------------------------------------------------------------------------- #
# 2. 中文正确（utf-8 无 BOM）
# --------------------------------------------------------------------------- #
def test_chinese_roundtrip_utf8_no_bom() -> None:
    """写中文日志 → 盘上是 UTF-8（无 BOM），中文逐字可读、不丢字。"""
    _reset()
    case = _case_dir("chinese")
    path = setup_logging("INFO", log_dir=case, console=False)
    assert path is not None
    msg = ("中文自证：托盘菜单就绪（显示宠物/打开聊天窗/静音/退出）；"
           "回合收尾 outcome=ok；末尾 marker=中文结束。")
    logging.getLogger("host.selftest").info(msg)

    raw, text = _assert_utf8_no_bom(path)
    assert msg.encode("utf-8") in raw, "盘上字节里找不到中文原文的 UTF-8 编码"
    lines = text.splitlines()
    assert len(lines) == 1, f"应只有 1 行（旧管道会折行/截断），实际 {len(lines)} 行"
    assert lines[0].endswith(msg), f"中文行尾被截断：{lines[0]!r}"
    assert "鎵樼洏" not in text and "锛" not in text, "出现旧管道的 CP936 错码特征"
    print(f"     [chinese] {lines[0]}")


# --------------------------------------------------------------------------- #
# 3. 单行 >120 字符不截断
# --------------------------------------------------------------------------- #
def test_long_line_not_truncated() -> None:
    """造 600+ 字符的长 trace/JSON → 一整行原样落盘（旧管道 119/120 就折/断）。"""
    _reset()
    case = _case_dir("long-line")
    path = setup_logging("INFO", log_dir=case, console=False)
    assert path is not None
    payload = {
        "trace": "ab12cd34ef567890",
        "out": "你，这么晚了还没有休息吗。" * 6,
        "actions": ["smile", "idle01", "uziuzi04"],
        "hit": "body@(272,694)",
    }
    msg = ("LONG-BEGIN 中文长行自证 " + ("中文长行" * 100)
           + " payload=" + json.dumps(payload, ensure_ascii=False) + " LONG-END")
    assert len(msg) > 600, "长行样本不够长"
    print(f"     [long-line] 构造单行长度 = {len(msg)} 字符")
    logging.getLogger("host.selftest").info(msg)

    raw, text = _assert_utf8_no_bom(path)
    lines = text.splitlines()
    assert len(lines) == 1, f"长行被折成 {len(lines)} 行（旧管道按 120 字符折行）"
    line = lines[0]
    assert line.endswith("LONG-END"), f"长行尾部被截断（末尾={line[-40:]!r}）"
    assert msg in line, "长行内容没有原样落盘"
    assert len(line) >= len(msg) > 120, f"落盘行只有 {len(line)} 字符"
    assert msg.encode("utf-8") in raw
    print(f"     [long-line] 落盘单行长度 = {len(line)} 字符（>120，未截断）")
    print(f"     [long-line] 行尾 60 字符：…{line[-60:]}")


# --------------------------------------------------------------------------- #
# 4. 控制台镜像语义（--ui 不镜像，防控制台拖选冻结 Qt）
# --------------------------------------------------------------------------- #
def test_console_mirror_opt_in() -> None:
    """``console=False`` 不装 stderr handler；``console=True`` 才镜像（且中文可读）。"""
    _reset()
    case = _case_dir("console")
    setup_logging("INFO", log_dir=case / "no-console", console=False)
    assert _file_handlers(), "文件 handler 没装上"
    assert not _console_handlers(), "console=False 却装了 stderr handler"

    teardown_logging()
    buf = io.StringIO()
    with contextlib.redirect_stderr(buf):
        setup_logging("INFO", log_dir=case / "with-console", console=True)
        logging.getLogger("host.selftest").info("控制台镜像中文：仅调试形态才回显")
    assert _console_handlers(), "console=True 没装 stderr handler"
    assert "控制台镜像中文：仅调试形态才回显" in buf.getvalue(), (
        f"stderr 里没有镜像日志：{buf.getvalue()!r}")

    # 环境变量逃生门：MASHIRO_LOG_CONSOLE=1 且 console=None → 镜像
    teardown_logging()
    os.environ[CONSOLE_ENV] = "1"
    try:
        setup_logging("INFO", log_dir=case / "env-console", console=None)
        assert _console_handlers(), f"{CONSOLE_ENV}=1 时 console=None 应镜像"
    finally:
        os.environ.pop(CONSOLE_ENV, None)
    print("     [console] console=False 静默 / console=True 镜像 / env 逃生门 均正确")


# --------------------------------------------------------------------------- #
# 5. 幂等：重复 setup_logging 不叠 handler
# --------------------------------------------------------------------------- #
def test_setup_is_idempotent() -> None:
    """重复调用只保留一套 handler（启动路径/测试热重载安全）。"""
    _reset()
    case = _case_dir("idempotent")
    setup_logging("INFO", log_dir=case, console=False)
    setup_logging("DEBUG", log_dir=case, console=False)
    assert len(_file_handlers()) == 1, f"文件 handler 叠了 {len(_file_handlers())} 个"
    assert not _console_handlers()
    logging.getLogger("host.selftest").debug("幂等自证：DEBUG 级别生效")
    path = current_log_path()
    assert path is not None
    assert "幂等自证" in path.read_text(encoding="utf-8")
    print("     [idempotent] 两次 setup_logging → 1 个文件 handler，DEBUG 生效")


# --------------------------------------------------------------------------- #
# 6. 非 run.cmd 启动也有日志（task-1 验收点 ③）
# --------------------------------------------------------------------------- #
def test_non_run_cmd_launch_writes_log() -> None:
    """``python -m host.main --once … --no-tts`` 短跑 → 也有 UTF-8 日志落盘。"""
    cfg_path = APP_ROOT / "config.json"
    try:
        cfg = json.loads(cfg_path.read_text(encoding="utf-8")) if cfg_path.is_file() else {}
    except Exception:                                          # noqa: BLE001
        cfg = {}
    if not str((cfg.get("brain") or {}).get("api_key") or "").strip():
        print("     SKIP test_non_run_cmd_launch_writes_log：本机没有 API key，"
              "--once 回合会是 outcome=error（不是产品问题）")
        return
    _reset()
    case = _case_dir("once-launch")
    log_dir = case / "logs"
    env = dict(os.environ)
    env[LOG_DIR_ENV] = str(log_dir)
    env["PYTHONIOENCODING"] = "utf-8"
    env.pop(CONSOLE_ENV, None)
    stdout_path = case / "stdout.txt"
    stderr_path = case / "stderr.txt"
    cmd = [
        sys.executable, "-X", "utf8", "-m", "host.main",
        "--once", "你好", "--no-tts", "--port", "0",
        "--pet-timeout", "1", "--db", str(case / "once.db"),
    ]
    print(f"     [once] $ {' '.join(cmd[1:])}")
    with open(stdout_path, "wb") as fo, open(stderr_path, "wb") as fe:
        proc = subprocess.run(  # noqa: S603 —— 固定 venv 解释器 + 固定参数
            cmd, cwd=str(APP_ROOT), env=env, stdout=fo, stderr=fe, timeout=180,
        )
    stdout_text = stdout_path.read_text(encoding="utf-8", errors="replace")
    stderr_text = stderr_path.read_text(encoding="utf-8", errors="replace")
    assert proc.returncode == 0, (
        f"--once 短跑退出码 {proc.returncode}\n--- stdout ---\n{stdout_text}\n"
        f"--- stderr ---\n{stderr_text}")

    files = sorted(log_dir.glob("run-*.log"))
    assert files, f"非 run.cmd 启动没有生成日志：{log_dir} 为空（修复前就是这样）"
    path = files[-1]
    assert _LOG_NAME_RE.match(path.name), f"文件名不合约定：{path.name}"
    _, text = _assert_utf8_no_bom(path)
    assert "[turn #1] 开始" in text, f"日志里没有本轮回合开始行：\n{text[:800]}"
    assert "user='你好'" in text, "日志里没有用户中文输入原样（中文错码/丢字？）"
    assert "收尾 outcome=ok" in text, "日志里没有回合收尾行"
    assert "READY tcp://" in stdout_text, "stdout 里应有 READY（启动提示照常）"
    print(f"     [once] log = {path}")
    print(f"     [once] {len(files)} 个 run-*.log；中文用户输入原样：user='你好'")
    for line in text.splitlines():
        if "[turn #1]" in line and "user=" in line:
            print(f"     [once] 原样行：{line}")


# --------------------------------------------------------------------------- #
# main
# --------------------------------------------------------------------------- #
def main() -> int:
    print("S6e task-1：日志管道单测（UTF-8 落盘 / 长行不截断 / 非 run.cmd 启动有日志）")
    print("=" * 78)
    failed = 0
    total = 0
    try:
        for name, fn in sorted(globals().items()):
            if not (name.startswith("test_") and callable(fn)):
                continue
            total += 1
            try:
                fn()
            except AssertionError as exc:
                failed += 1
                print(f"  FAIL  {name}: {exc}")
            except Exception as exc:                          # noqa: BLE001
                failed += 1
                print(f"  ERROR {name}: {type(exc).__name__}: {exc}")
            else:
                print(f"  PASS  {name}")
            finally:
                _reset()
    finally:
        _reset()
        with contextlib.suppress(OSError):
            shutil.rmtree(TEST_ROOT, ignore_errors=True)
    if failed:
        print(f"logging tests: FAIL {failed}/{total}")
        return 1
    print(f"logging tests: ALL PASS（{total} 项）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
