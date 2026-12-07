# -*- coding: utf-8 -*-
"""S6 用户操作日志（user action journal）单测。

覆盖（对应任务验收点）：
1. **写入格式**：一行一个 ``{"ts","event","data"}``，UTF-8、ts 是带时区的 ISO8601；
2. **按天分文件**：``user-actions-YYYYMMDD.jsonl``，跨天写不同文件；
3. **30 天清理**：造旧/新/坏文件名，只删超过 30 天的，失败不抛；
4. **写失败不抛**：目录不可写（路径被文件占住）或 open 抛异常 → ``record`` 返回 None；
5. **不含敏感键**：``api_key``/``token``/``password`` 等值被替换成 ``<redacted>``；
6. **按时间读回**：``iter_events(since=…)`` 只返回该时刻之后的事件。

跑法::

    .\\.venv\\Scripts\\python.exe -X utf8 tests\\test_action_log.py
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import sys
from datetime import datetime, timedelta
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from host import action_log                                    # noqa: E402

#: 本测试的临时根（gitignore 的 ``_data/test-tmp`` 下，跑完清掉）
TEST_ROOT = APP_ROOT / "_data" / "test-tmp" / f"action-log-{os.getpid()}"

_NAME_RE = re.compile(r"^user-actions-\d{8}\.jsonl$")

#: 原始时间函数（每个用例结束恢复，避免污染后面的用例）
_ORIG_NOW = action_log._now
_ORIG_OPEN = action_log._open_journal


# --------------------------------------------------------------------------- #
# 工具
# --------------------------------------------------------------------------- #
def _case_dir(name: str) -> Path:
    path = TEST_ROOT / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def _use_dir(path: Path) -> None:
    os.environ[action_log.DIR_ENV] = str(path)


def _reset() -> None:
    """每个用例前后清干净：目录覆盖、时间/打开文件 seam。"""
    os.environ.pop(action_log.DIR_ENV, None)
    action_log._now = _ORIG_NOW
    action_log._open_journal = _ORIG_OPEN


def _lines(path: Path) -> list[dict]:
    text = path.read_text(encoding="utf-8")            # 严格 UTF-8：错码会直接抛
    assert text.endswith("\n"), "每行都应以换行结尾（追加写 + 行级 flush）"
    out: list[dict] = []
    for line in text.splitlines():
        assert line.strip(), "出现了空行"
        item = json.loads(line)                        # 每行必须是独立 JSON
        assert isinstance(item, dict)
        out.append(item)
    return out


# --------------------------------------------------------------------------- #
# 1. 写入格式 + 按天分文件
# --------------------------------------------------------------------------- #
def test_write_format_and_per_day_files() -> None:
    """一行一个 JSON；跨天 → 两个 ``user-actions-YYYYMMDD.jsonl``。"""
    _reset()
    case = _case_dir("format")
    _use_dir(case)

    day1 = datetime(2026, 12, 7, 23, 59, 58)
    day2 = datetime(2026, 12, 8, 0, 0, 3)
    action_log._now = lambda: day1
    first_path = action_log.record("costume.switch", **{
        "from": "casual", "to": "dream_festival_5_ur", "source": "settings"})
    action_log.record("chat.send", channel="text", chars=12)

    action_log._now = lambda: day2
    second_path = action_log.record("app.start", pid=4321, version="1.1.0",
                                    mode="headless", flags=["--once"])

    assert first_path is not None and first_path == case / "user-actions-20261207.jsonl"
    assert second_path is not None and second_path == case / "user-actions-20261208.jsonl"
    assert _NAME_RE.match(first_path.name), f"文件名不合约定：{first_path.name}"
    assert first_path.exists() and second_path.exists()
    assert sorted(p.name for p in case.glob("user-actions-*.jsonl")) == [
        "user-actions-20261207.jsonl", "user-actions-20261208.jsonl"]

    events = _lines(first_path)
    assert len(events) == 2, f"第一天应 2 行，实际 {len(events)}"
    item = events[0]
    assert set(item) == {"ts", "event", "data"}, f"顶层字段不对：{sorted(item)}"
    assert item["event"] == "costume.switch"
    assert item["data"] == {"from": "casual", "to": "dream_festival_5_ur",
                            "source": "settings"}
    ts = datetime.fromisoformat(item["ts"])
    assert ts.utcoffset() is not None, f"ts 应带时区偏移（本地时间）：{item['ts']!r}"
    assert ts.year == 2026 and ts.month == 12 and ts.day == 7
    assert [e["event"] for e in _lines(second_path)] == ["app.start"]
    # 不可 JSON 序列化的值也不能炸（default=str 兜底）
    assert action_log.record("odd.payload", obj=object()) is not None
    print(f"     [format] {first_path.name} 2 行 / {second_path.name} 1 行；"
          f"ts={item['ts']}")


# --------------------------------------------------------------------------- #
# 2. 30 天清理
# --------------------------------------------------------------------------- #
def test_prune_removes_older_than_30_days() -> None:
    """只删超过 30 天的文件；30 天整/较新/坏文件名都保留；删除失败不抛。"""
    _reset()
    case = _case_dir("prune")
    now = datetime(2026, 12, 8, 12, 0, 0)
    names = {
        "user-actions-20261107.jsonl": True,     # 31 天前 → 删
        "user-actions-20261001.jsonl": True,     # 68 天前 → 删
        "user-actions-20261108.jsonl": False,    # 正好 30 天 → 保留
        "user-actions-20261208.jsonl": False,    # 今天 → 保留
        "user-actions-bad.jsonl": False,         # 名字不合约定 → 保留
        "user-actions-20261399.jsonl": False,    # 非法日期 → 保留
        "run-20261101-000000.log": False,        # 别的日志 → 不算/不删
    }
    for name in names:
        (case / name).write_text("x\n", encoding="utf-8")

    stats = action_log.prune(keep_days=30, now=now, directory=case)
    assert stats["removed"] == 2, f"应只删 2 个超期文件：{stats}"
    for name, should_remove in names.items():
        exists = (case / name).exists()
        assert exists is not should_remove, (
            f"{name} 期望{'删' if should_remove else '留'}，实际{'在' if exists else '已删'}")
    # 反复清理幂等：第二次没有可删的
    again = action_log.prune(keep_days=30, now=now, directory=case)
    assert again["removed"] == 0, f"第二次清理不该再删：{again}"
    # 目录不存在也不抛
    assert action_log.prune(now=now, directory=case / "missing") == {"removed": 0, "kept": 0}
    print(f"     [prune] removed={stats['removed']} kept={stats['kept']}；"
          "30 天整/坏名/别家日志均保留")


# --------------------------------------------------------------------------- #
# 3. 写失败绝不抛
# --------------------------------------------------------------------------- #
def test_write_failure_never_raises() -> None:
    """落盘目录被文件占住 / ``open`` 抛异常 → record 返回 None，不抛、不影响调用方。"""
    _reset()
    case = _case_dir("write-failure")
    blocker = case / "not-a-dir"
    blocker.write_text("我是文件不是目录", encoding="utf-8")
    _use_dir(blocker)                                  # 目录创建必失败
    assert action_log.record("app.start", pid=1) is None, "目录不可写时应返回 None"

    # 目录正常但 open 抛异常（模拟磁盘满/权限）：同样只返回 None
    good = _case_dir("write-failure-good")
    _use_dir(good)
    action_log._open_journal = lambda _path: (_ for _ in ()).throw(
        OSError("模拟磁盘满"))
    assert action_log.record("chat.send", channel="text", chars=3) is None
    assert not list(good.glob("user-actions-*.jsonl")), "open 失败时不该留下文件"
    # 空事件名直接忽略
    assert action_log.record("", pid=1) is None
    print("     [write-failure] 目录不可写 / open 抛异常 / 空事件名 → None，均未抛出")


# --------------------------------------------------------------------------- #
# 4. 敏感键脱敏
# --------------------------------------------------------------------------- #
def test_sensitive_keys_redacted() -> None:
    """api_key/token/password 的值一律 ``<redacted>``；长文本截断兜底；非敏感词不误伤。"""
    _reset()
    case = _case_dir("secrets")
    _use_dir(case)
    secrets = ["sk-SECRET-abc123", "TOKEN-xyz-789", "p@ssw0rd!", "cookie-value-42"]
    path = action_log.record(
        "settings.save",
        keys=["brain.api_key", "bus.token", "brain.model"],
        api_key=secrets[0],
        token=secrets[1],
        password=secrets[2],
        cookie=secrets[3],
        nested={"api_key": secrets[0], "note": "ok"},
        long_text="聊" * 500,
    )
    assert path is not None
    raw = path.read_text(encoding="utf-8")
    for secret in secrets:
        assert secret not in raw, f"敏感值落盘了：{secret!r}"
    assert "聊" * 500 not in raw, "超长文本没有被截断（隐私兜底失效）"

    data = _lines(path)[0]["data"]
    redacted = action_log.REDACTED
    assert data["api_key"] == redacted
    assert data["token"] == redacted
    assert data["password"] == redacted
    assert data["cookie"] == redacted
    assert data["nested"] == {"api_key": redacted, "note": "ok"}
    assert data["long_text"].endswith("…(truncated)")
    assert len(data["long_text"]) == action_log.MAX_STR_CHARS + len("…(truncated)")
    # 边界：分段匹配，不误伤 max_tokens 这类正常键
    assert action_log.is_secret_key("brain.api_key") is True
    assert action_log.is_secret_key("bus.token") is True
    assert action_log.is_secret_key("voice.translate_max_tokens") is False
    assert action_log.is_secret_key("tts.endpoint") is False
    print(f"     [secrets] 4 个敏感值均 → {redacted}；max_tokens 不误判；长文本截断")


# --------------------------------------------------------------------------- #
# 5. 按时间读回
# --------------------------------------------------------------------------- #
def test_iter_events_since() -> None:
    """``iter_events()`` 按时间顺序；``since``（datetime/字符串）只留之后的事件。"""
    _reset()
    case = _case_dir("iter")
    _use_dir(case)
    early = datetime(2026, 12, 8, 9, 0, 0)
    late = datetime(2026, 12, 8, 9, 30, 0)
    action_log._now = lambda: early
    action_log.record("app.start", pid=1)
    action_log._now = lambda: late
    action_log.record("chat.send", channel="voice", chars=7)

    everything = list(action_log.iter_events())
    assert [e["event"] for e in everything] == ["app.start", "chat.send"], everything
    assert [e["ts"] for e in everything] == [everything[0]["ts"], everything[1]["ts"]]

    after_early = list(action_log.iter_events(since=early))
    assert [e["event"] for e in after_early] == ["app.start", "chat.send"]
    after_late = list(action_log.iter_events(since=late))
    assert [e["event"] for e in after_late] == ["chat.send"], after_late
    future = list(action_log.iter_events(since="2099-01-01T00:00:00+08:00"))
    assert future == [], f"未来时刻之后不该有事件：{future}"

    # 坏行/非 JSON 行被跳过，不影响其它事件
    path = action_log.journal_path(late)
    with open(path, "a", encoding="utf-8") as handle:
        handle.write("{半行坏 JSON\n")
        handle.write(json.dumps({"ts": "not-a-time", "event": "bad.ts", "data": {}},
                                ensure_ascii=False) + "\n")
    events = list(action_log.iter_events())
    assert [e["event"] for e in events] == ["app.start", "chat.send", "bad.ts"], events
    print(f"     [iter] all={len(everything)} / since(late)={len(after_late)}；坏行跳过")


# --------------------------------------------------------------------------- #
# main
# --------------------------------------------------------------------------- #
def main() -> int:
    print("S6 用户操作日志单测（格式/按天/30 天清理/写失败不抛/脱敏/按时间读回）")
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
        print(f"action-log tests: FAIL {failed}/{total}")
        return 1
    print(f"action-log tests: ALL PASS（{total} 项）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
