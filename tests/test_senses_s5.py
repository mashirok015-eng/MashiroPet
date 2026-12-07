# -*- coding: utf-8 -*-
"""S5 阶段 1（M4 感知）单测：probe / classifier / aggregator / state_block / jsonl。

**不联网、不弹窗、不截图、不出声**：probe 用同接口的 ``FakeWin32``，
时间用 fake 时钟，标题只用本地字符串，LLM 一个字节都不调。

跑法::

    cd app
    D:\\mashiro dsh\\.venv\\Scripts\\python.exe tests/test_senses_s5.py

真实只读采样自证（可选，60 秒；只读前台窗口/进程/空闲，不碰屏幕内容）::

    D:\\mashiro dsh\\.venv\\Scripts\\python.exe tests/test_senses_s5.py --real-probe 60

断言对齐设计 ``docs/design-M4-senses-proactive.md`` §3/§4/§6 与
``docs/TASKS.md`` S5 验收 1/7/8：

* 分类：游戏 exe → gaming；VS Code → coding；远离 → idle/away；
* 聚合：每 20 分钟一个 bucket（时长分布/主导状态/切换次数/idle 比例/深夜标记）；
* 预算：``state_block ≤ 400 字``；state_block **不含进程名/窗口标题**；
* 开销：单次采样 100 次均值 < 5ms；**感知层零 token**（源码里不出现任何 LLM/HTTP 调用）。
"""

from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path
from typing import Any, Dict, List

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from host.senses import (                                       # noqa: E402
    AppClassifier,
    Aggregator,
    SensesService,
    WindowsProbe,
    estimate_tokens,
)
from host.senses.aggregator import LATE_NIGHT_HOURS            # noqa: E402
from host.senses.classifier import ACTIVE_STATES, SenseSample, load_app_map  # noqa: E402
from host.senses.probe import RawWindow                        # noqa: E402

APP_MAP = APP_ROOT / "resources" / "senses" / "app_map.json"
SCRATCH_ROOT = APP_ROOT / "_data" / "senses"


# --------------------------------------------------------------------------- #
# 测试替身（与真实 Win32/进程接口同名，零系统调用）
# --------------------------------------------------------------------------- #
class FakeWin32:
    """``Win32`` 的同接口替身：完全内存操作，不碰真实窗口。"""

    def __init__(
        self,
        *,
        hwnd: int = 101,
        pid: int = 4242,
        title: str = "",
        idle_s: float = 0.0,
        fail: bool = False,
    ) -> None:
        self.hwnd = int(hwnd)
        self.pid = int(pid)
        self.title = str(title)
        self.idle_s = float(idle_s)
        self.fail = bool(fail)
        self.calls = 0

    def get_foreground_window(self) -> int:
        self.calls += 1
        if self.fail:
            raise OSError("fake GetForegroundWindow failure")
        return self.hwnd

    def get_window_thread_process_id(self, hwnd: int) -> int:
        return self.pid

    def get_window_title(self, hwnd: int) -> str:
        return self.title

    def get_idle_seconds(self) -> float:
        return self.idle_s


class FakeClock:
    def __init__(self, start: float = 1_700_000_000.0) -> None:
        self.t = float(start)

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> float:
        self.t += float(seconds)
        return self.t


def scratch(name: str) -> Path:
    path = SCRATCH_ROOT / ("test-tmp-%s-%d" % (name, int(time.time() * 1_000_000) % 10_000_000))
    path.mkdir(parents=True, exist_ok=True)
    return path


def make_probe(
    *,
    exe: str = "code.exe",
    title: str = "main.py - Visual Studio Code",
    idle_s: float = 0.0,
    collect_title: bool = True,
    fail: bool = False,
) -> WindowsProbe:
    return WindowsProbe(
        collect_title=collect_title,
        win32=FakeWin32(title=title, idle_s=idle_s, fail=fail),
        process_name=lambda _pid: exe,
    )


def make_classifier(**kwargs: Any) -> AppClassifier:
    return AppClassifier(APP_MAP, **kwargs)


# --------------------------------------------------------------------------- #
# 1. app_map / 分类
# --------------------------------------------------------------------------- #
def test_app_map_real_file_loaded() -> None:
    """真实 resources/senses/app_map.json 可加载：6 个活跃分类 + idle/away 阈值。"""
    data = load_app_map(APP_MAP)
    categories = data["categories"]
    assert set(categories) == ACTIVE_STATES, "app_map 分类必须正好是 6 个活跃状态：%r" % sorted(categories)
    assert data["idle"]["idle_after_s"] == 300, "idle 阈值应为 300s"
    assert data["idle"]["away_after_s"] == 900, "away 阈值应为 900s"
    total_exe = sum(len(v["exe"]) for v in categories.values())
    total_title = sum(len(v["title_keywords"]) for v in categories.values())
    assert total_exe >= 60, "exe 名单太少：%d" % total_exe
    assert total_title >= 40, "标题关键词太少：%d" % total_title
    assert data["priority"][:6] == ["gaming", "media", "coding", "chatting", "work", "browsing"], \
        "优先级必须按 app_map 配置：%r" % data["priority"]


def test_classifier_exe_table() -> None:
    """exe → 状态表驱动（覆盖 6 个活跃分类 + unknown）。"""
    classifier = make_classifier()
    table = [
        ("GenshinImpact.exe", "gaming"),
        ("StarRail.exe", "gaming"),
        ("Code.exe", "coding"),
        ("pycharm64.exe", "coding"),
        ("WINWORD.EXE", "work"),
        ("vlc.exe", "media"),
        ("chrome.exe", "browsing"),
        ("WeChat.exe", "chatting"),
        ("some_random_app.exe", "unknown"),
    ]
    for exe, expected in table:
        sample = classifier.classify(exe=exe, title="", idle_s=1.0)
        assert sample.state == expected, "%s 分类错误：%r（期望 %r）" % (exe, sample.state, expected)
        assert 0.0 <= sample.confidence <= 1.0
        if expected != "unknown":
            assert sample.matched.startswith("exe:"), "%s 应命中 exe 规则：%r" % (exe, sample.matched)
    # 大小写/路径兜底
    assert classifier.classify(exe=r"C:\Program Files\Code.exe", idle_s=1).state == "coding"


def test_classifier_title_fallback() -> None:
    """exe 不中 → 标题关键词兜底；``collect_title=False`` 时不参与匹配。"""
    classifier = make_classifier()
    sample = classifier.classify(exe="unknown.exe", title="main.py - Visual Studio Code", idle_s=1)
    assert sample.state == "coding", "标题兜底失败：%r" % sample.state
    assert sample.matched.startswith("title:")
    assert sample.confidence == 0.6, "标题兜底置信度应为 0.6，实际 %r" % sample.confidence

    no_title = make_classifier(collect_title=False)
    sample2 = no_title.classify(exe="unknown.exe", title="main.py - Visual Studio Code", idle_s=1)
    assert sample2.state == "unknown", "collect_title=False 时标题不应参与分类"
    assert sample2.title == "" and sample2.title_hash == ""


def test_classifier_priority() -> None:
    """同一标题命中多个分类时按 app_map priority（gaming 优于 coding）。"""
    classifier = make_classifier()
    sample = classifier.classify(
        exe="unknown.exe", title="Steam - Visual Studio Code", idle_s=1)
    assert sample.state == "gaming", "priority 应先 gaming 再 coding：%r" % sample.state


def test_classifier_idle_away() -> None:
    """空闲优先（ARCHITECTURE §9.2）：≥300s → idle；≥900s → away；且优先于 exe 分类。"""
    classifier = make_classifier()
    assert classifier.classify(exe="Code.exe", idle_s=299).state == "coding"
    idle = classifier.classify(exe="Code.exe", idle_s=300)
    assert idle.state == "idle" and idle.matched.startswith("idle:")
    away = classifier.classify(exe="Code.exe", idle_s=950)
    assert away.state == "away" and away.matched.startswith("away:")


def test_title_hash_and_truncation() -> None:
    """title 只本地：80 字截断 + sha1 前 8 位哈希（日志/去标识化用）。"""
    long_title = "标题" * 100
    sample = SenseSample(ts=1.0, exe="x.exe", title=long_title[:80], title_hash="abc12345")
    assert len(sample.title) == 80
    payload = sample.to_dict(include_title=False)
    assert "title" not in payload, "include_title=False 时 jsonl 不应含 title"
    assert payload["title_hash"] == "abc12345"
    payload_with = sample.to_dict(include_title=True)
    assert payload_with["title"] == sample.title


# --------------------------------------------------------------------------- #
# 2. probe（fake Win32）
# --------------------------------------------------------------------------- #
def test_probe_fake_window() -> None:
    """前台窗口 → hwnd/pid/exe/title/idle 全链路（全 fake，无系统调用）。"""
    probe = make_probe(exe="Code.exe", title="main.py - Visual Studio Code", idle_s=12.5)
    raw = probe.probe()
    assert isinstance(raw, RawWindow)
    assert raw.ok is True
    assert raw.hwnd == 101 and raw.pid == 4242
    assert raw.exe == "Code.exe"
    assert raw.title == "main.py - Visual Studio Code"
    assert abs(raw.idle_s - 12.5) < 1e-6
    assert raw.probe_ms >= 0.0
    assert probe.probe_count == 1


def test_probe_collect_title_off() -> None:
    """``collect_title=False``：probe 根本不读窗口标题（隐私开关）。"""
    probe = make_probe(exe="Code.exe", title="机密窗口标题", collect_title=False)
    raw = probe.probe()
    assert raw.title == "", "collect_title=False 时不应采集标题"


def test_probe_error_degrades() -> None:
    """Win32 抛异常 → ``ok=False`` + error，不向上抛（采样链降级 unknown）。"""
    probe = make_probe(fail=True)
    raw = probe.probe()
    assert raw.ok is False and raw.error
    assert raw.exe == "" and raw.idle_s == 0.0


def test_probe_budget_100_mean_under_5ms() -> None:
    """采样 100 次均值 < senses.probe_budget_ms(5ms)（fake Win32，只量封装开销）。"""
    probe = make_probe(exe="Code.exe", idle_s=3.0)
    probe.probe()
    times: List[float] = []
    for _ in range(100):
        t0 = time.perf_counter()
        probe.probe()
        times.append((time.perf_counter() - t0) * 1000.0)
    mean = sum(times) / len(times)
    assert probe.probe_count == 101
    assert mean < 5.0, "100 次采样均值 %.3fms 超预算 5ms" % mean
    print("        100 次 fake 采样均值 %.3fms（max %.3fms）" % (mean, max(times)))


# --------------------------------------------------------------------------- #
# 3. aggregator：20 分钟桶
# --------------------------------------------------------------------------- #
def _feed(agg: Aggregator, clock: FakeClock, states: List[str], *, step_s: float = 2.0,
          idle_s: float = 0.0) -> List[Any]:
    """按 fake 时钟喂一串状态采样，返回中途完成的 bucket 列表。"""
    buckets = []
    for state in states:
        sample = SenseSample(ts=clock.t, exe="code.exe", process="code.exe",
                             idle_s=idle_s, state=state, confidence=0.9, matched="exe:code.exe")
        bucket = agg.add(sample)
        if bucket is not None:
            buckets.append(bucket)
        clock.advance(step_s)
    return buckets


def test_aggregator_bucket_20min() -> None:
    """每 20 分钟一个 bucket：时长分布/主导状态/切换次数/idle 比例/深夜标记。"""
    clock = FakeClock(start=1_700_000_000.0)          # 当地 2023-11-15 14:13 左右，非深夜
    agg = Aggregator(bucket_minutes=20, log_path=None, clock=clock)
    # 20 分钟 = 601 个 2s 采样（首尾跨 1200s）：前 400 个 coding（800s），后 201 个 idle（400s）
    states = ["coding"] * 400 + ["idle"] * 201
    buckets = _feed(agg, clock, states)
    assert len(buckets) == 1, "20 分钟应恰好产生 1 个 bucket，实际 %d" % len(buckets)
    bucket = buckets[0]
    assert abs(bucket.dur - 1200.0) <= 4.0, "bucket 时长应约 1200s，实际 %.1f" % bucket.dur
    assert bucket.dominant == "coding"
    assert abs(bucket.dist.get("coding", 0) - 800.0) <= 4.0, bucket.dist
    assert abs(bucket.dist.get("idle", 0) - 400.0) <= 4.0, bucket.dist
    assert bucket.switches == 1, "coding→idle 只切换 1 次，实际 %d" % bucket.switches
    assert abs(bucket.idle_ratio - 400.0 / 1200.0) < 0.01, bucket.idle_ratio
    assert bucket.late_night is False
    assert bucket.absent is False
    assert bucket.samples == 601
    assert agg.bucket_count == 1


def test_aggregator_late_night_and_absent() -> None:
    """深夜标记（23:00–05:59）与 absent（idle 占比 ≥80%）。"""
    # 当地 23:10 的 epoch（用 mktime 构造，避免时区假设写死数字）
    local_23 = time.mktime((2023, 11, 15, 23, 10, 0, 0, 0, -1))
    clock = FakeClock(start=local_23)
    agg = Aggregator(bucket_minutes=20, log_path=None, clock=clock)
    buckets = _feed(agg, clock, ["away"] * 601, idle_s=1000.0)
    assert len(buckets) == 1
    bucket = buckets[0]
    assert bucket.late_night is True, "23 点后的桶应标记 late_night"
    assert bucket.dominant == "away" and bucket.absent is True
    assert bucket.idle_ratio == 1.0
    assert 23 in LATE_NIGHT_HOURS and 6 not in LATE_NIGHT_HOURS


def test_aggregator_keep_12_buckets() -> None:
    """内存只保留 ``buckets_keep=12`` 个 bucket（≈4 小时）。"""
    clock = FakeClock()
    agg = Aggregator(bucket_minutes=20, buckets_keep=12, log_path=None, clock=clock)
    for _ in range(13):
        _feed(agg, clock, ["coding"] * 601)
    assert len(agg.buckets) == 12, "buckets_keep=12 时内存应只剩 12 个，实际 %d" % len(agg.buckets)
    assert agg.bucket_count == 13


def test_aggregator_snapshot() -> None:
    """快照：连续活跃/同状态持续/空闲秒/深夜/最近摘要（给 15s 规则 tick 用，零 token）。"""
    clock = FakeClock(start=1_700_000_000.0)
    agg = Aggregator(bucket_minutes=20, log_path=None, clock=clock)
    # coding 连续 10 分钟
    for _ in range(300):
        agg.add(SenseSample(ts=clock.t, exe="code.exe", state="coding", idle_s=2.0))
        clock.advance(2.0)
    snap = agg.snapshot()
    assert snap["state"] == "coding"
    assert abs(snap["active_min"] - 10.0) < 0.5, "连续活跃应约 10 分钟，实际 %r" % snap["active_min"]
    assert snap["late_night"] is False
    assert "写代码" in str(snap["recent_summary"])
    # 进入 idle → 连续活跃清零
    agg.add(SenseSample(ts=clock.t, exe="code.exe", state="idle", idle_s=320.0))
    clock.advance(2.0)
    snap2 = agg.snapshot()
    assert snap2["active_min"] == 0.0, "idle 后连续活跃应清零：%r" % snap2["active_min"]
    assert snap2["idle_s"] >= 320.0


# --------------------------------------------------------------------------- #
# 4. state_block 预算 + 隐私
# --------------------------------------------------------------------------- #
def test_state_block_budget_and_privacy() -> None:
    """``state_block``：≤400 字、含固定格式、**无进程名/窗口标题**、超长截断。"""
    clock = FakeClock(start=1_700_000_000.0)
    agg = Aggregator(bucket_minutes=20, log_path=None, clock=clock)
    _feed(agg, clock, ["coding"] * 30, idle_s=5.0)
    block = agg.state_block(extra="今日主动 2/8 次｜上一次主动 39 分钟前")
    assert len(block) <= 400, "state_block 超预算：%d 字" % len(block)
    assert "当前：" in block and "时段：" in block
    assert "今日主动 2/8 次" in block
    for banned in ("code.exe", "Visual Studio Code", "title", "exe"):
        assert banned not in block, "state_block 不应出现进程名/标题/字段名：%r" % banned
    assert estimate_tokens(block) > 0
    # 超长 extra 也绝不破 400 字预算
    huge = "长" * 2000
    block2 = agg.state_block(extra=huge)
    assert len(block2) <= 400, "超长 extra 后 state_block=%d 字" % len(block2)
    # 自定义更小上限（测试截断路径）
    block3 = agg.state_block(max_chars=120)
    assert len(block3) <= 120


def test_state_block_no_llm_tokens() -> None:
    """感知层零 token：host/senses 源码不出现任何 LLM/HTTP/网络调用（结构性断言）。"""
    senses_dir = APP_ROOT / "host" / "senses"
    pattern = re.compile(
        r"(llm|openai|requests\.|urllib|http\.client|api_key|complete\(|stream\()", re.I)
    offenders: List[str] = []
    for path in sorted(senses_dir.glob("*.py")):
        text = path.read_text(encoding="utf-8")
        for match in pattern.finditer(text):
            context = text[max(0, match.start() - 40): match.end() + 40].replace("\n", " ")
            # `estimates_tokens`/`累计` 之类误报排除：只认「真调用/导入」
            if match.group(1).lower() in ("complete(", "stream(", "openai", "requests.", "urllib", "http.client", "api_key"):
                offenders.append("%s: …%s…" % (path.name, context))
    assert not offenders, "感知层出现疑似 LLM/网络调用：%r" % offenders


# --------------------------------------------------------------------------- #
# 5. jsonl（append / 滚动 / title 只本地）
# --------------------------------------------------------------------------- #
def test_jsonl_append_and_private_fields() -> None:
    """采样 jsonl：append、含 state/process/idle_s；title 只在本地且 ≤80 字。"""
    tmp = scratch("jsonl")
    log_path = tmp / "samples.jsonl"
    clock = FakeClock()
    agg = Aggregator(bucket_minutes=20, log_path=str(log_path), clock=clock,
                     collect_title=True)
    for i in range(3):
        agg.add(SenseSample(ts=clock.t, exe="Code.exe", process="Code.exe",
                            title="main.py - Visual Studio Code", title_hash="deadbeef",
                            idle_s=1.0, state="coding", confidence=0.9, matched="exe:code.exe"))
        clock.advance(2.0)
    lines = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines() if line]
    assert len(lines) == 3, "应有 3 行采样：%d" % len(lines)
    row = lines[0]
    assert row["state"] == "coding" and row["exe"] == "Code.exe"
    assert row["idle_s"] == 1.0 and row["title_hash"] == "deadbeef"
    assert row["title"] == "main.py - Visual Studio Code", "collect_title=True 时 title 只落本地"
    assert len(row["title"]) <= 80


def test_jsonl_rolling_1day() -> None:
    """jsonl 滚动：只保留 ``log_retention_min``（缺省 1 天）内的行。"""
    tmp = scratch("roll")
    log_path = tmp / "samples.jsonl"
    now = 1_700_000_000.0
    rows = [
        {"ts": now - 200000, "state": "coding", "exe": "a.exe"},   # 太老 → 丢
        {"ts": now - 3600, "state": "gaming", "exe": "b.exe"},     # 1 小时内 → 留
        {"ts": now - 60, "state": "idle", "exe": "", "idle_s": 400},
    ]
    log_path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    agg = Aggregator(bucket_minutes=20, log_path=str(log_path),
                     log_retention_min=1440, clock=lambda: now)
    agg._roll_log()
    kept = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines() if line]
    assert len(kept) == 2, "滚动后应保留 2 行，实际 %d：%r" % (len(kept), kept)
    assert all(float(r["ts"]) >= now - 1440 * 60 for r in kept)


# --------------------------------------------------------------------------- #
# 6. SensesService（probe+classify+aggregate 装配）
# --------------------------------------------------------------------------- #
def test_service_sample_and_bucket() -> None:
    """``SensesService.sample()``：一次采样 → 分类入桶；满 1 分钟桶时返回 bucket。"""
    clock = FakeClock()
    agg = Aggregator(bucket_minutes=1, log_path=None, clock=clock)
    probe = make_probe(exe="GenshinImpact.exe", title="原神", idle_s=2.0)
    service = SensesService(probe=probe, classifier=make_classifier(), aggregator=agg,
                            clock=clock, log_every_samples=10)
    outcomes = []
    for _ in range(31):
        outcomes.append(service.sample())
        clock.advance(2.0)
    assert service.sample_count == 31
    assert outcomes[0].sample.state == "gaming"
    assert any(o.bucket is not None for o in outcomes), "31×2s 应产出一个 1 分钟桶"
    assert service.stats()["buckets"] >= 1


def test_service_degrades_on_probe_failure() -> None:
    """probe 全挂 → 仍产出 unknown 采样（不抛、不中断宿主循环）。"""
    service = SensesService(
        probe=make_probe(fail=True),
        classifier=make_classifier(),
        aggregator=Aggregator(log_path=None),
        clock=FakeClock(),
    )
    outcome = service.sample()
    assert outcome.probe_ok is False
    assert outcome.sample.state == "unknown"
    assert outcome.probe_error
    assert service.sample_count == 1


def test_service_from_config() -> None:
    """``SensesService.from_config`` 读 senses.* 默认值装配（不触发真实 Win32）。"""
    service = SensesService.from_config(None)
    assert service.aggregator.bucket_seconds == 20 * 60
    assert service.aggregator.buckets_keep == 12
    assert service.aggregator.state_block_max_chars == 400
    assert service.probe.budget_ms == 5.0
    assert service.classifier.app_map_path.endswith("app_map.json")


# --------------------------------------------------------------------------- #
# 7. 真实 60s 只读采样（自证；只读窗口/进程/空闲，不碰屏幕内容）
# --------------------------------------------------------------------------- #
def run_real_probe(seconds: float = 60.0, interval_s: float = 2.0) -> int:
    """真实只读采样自证：默认 60s；走完整 SensesService（probe→classify→aggregator→jsonl）。

    只读：``GetForegroundWindow`` / 进程名 / 标题（本地截断）/ 空闲秒；**不截图、不碰屏幕内容**。
    """
    if sys.platform != "win32":
        print("（非 Windows，跳过真实采样）")
        return 0
    log_path = SCRATCH_ROOT / "samples.jsonl"     # 真实运行时路径：_data/senses/samples.jsonl
    probe = WindowsProbe(collect_title=True, budget_ms=5000.0)   # 先给大预算做预热
    probe.probe()                                # 预热：首次含 ctypes/Win32 DLL 初始化（~十几 ms）
    probe.budget_ms = 5.0
    probe.probe_count = 0
    probe.budget_violations = 0
    probe._last_budget_warn = 0.0
    classifier = make_classifier()
    clock = time.time
    aggregator = Aggregator(bucket_minutes=20, log_path=str(log_path), clock=clock)
    service = SensesService(probe=probe, classifier=classifier, aggregator=aggregator,
                            clock=clock, log_every_samples=1000)
    print("真实只读采样：%ds，每 %.1fs 一次（GetForegroundWindow/进程名/标题哈希/空闲秒）"
          % (seconds, interval_s))
    print("时间     state     exe                        title_hash  idle_s  probe_ms")
    print("-" * 90)
    counts: Dict[str, int] = {}
    probe_times: List[float] = []
    started = clock()
    n = 0
    while clock() - started < seconds:
        outcome = service.sample()
        sample = outcome.sample
        n += 1
        probe_times.append(outcome.probe_ms)
        counts[sample.state] = counts.get(sample.state, 0) + 1
        print("%-8s %-8s %-26s %-10s %-7.1f %-8.3f" % (
            time.strftime("%H:%M:%S"),
            sample.state, (sample.exe or "-")[:26],
            sample.title_hash or "-", sample.idle_s, outcome.probe_ms,
        ), flush=True)
        time.sleep(max(0.05, interval_s))
    mean = sum(probe_times) / len(probe_times) if probe_times else 0.0
    print("-" * 90)
    print("汇总：采样 %d 次 / 均值 %.3fms / max %.3fms / 预算 %.1fms / 超预算 %d 次"
          % (n, mean, max(probe_times or [0.0]), probe.budget_ms, probe.budget_violations))
    print("状态分布：" + json.dumps(counts, ensure_ascii=False))
    # 本地 jsonl 证据：真实采样已落盘、title 只本地且截断；state_block 只含状态不含进程名
    rows = [line for line in log_path.read_text(encoding="utf-8").splitlines() if line]
    print("本地 jsonl：%s（真实采样落盘 %d 行；title 只本地、截断 ≤80 字）"
          % (log_path, len(rows)))
    block = aggregator.state_block(extra="（真实采样自证）")
    print("state_block（%d 字，≤400 预算；只含状态/时长，无进程名/标题）：" % len(block))
    for line in block.splitlines():
        print("  " + line)
    print("隐私：本输出只有 title_hash（sha1 前 8 位），title 原文只落本地 jsonl、截断 80 字、不进 LLM")
    ok = mean < probe.budget_ms and len(block) <= 400
    print("结论：%s（真实单次采样均值 %s 5ms；state_block %s 400 字）"
          % ("PASS" if ok else "FAIL", "<" if mean < probe.budget_ms else ">=",
             "≤" if len(block) <= 400 else ">"))
    return 0 if ok else 1


# --------------------------------------------------------------------------- #
# main
# --------------------------------------------------------------------------- #
def main(argv: List[str]) -> int:
    if "--real-probe" in argv:
        idx = argv.index("--real-probe")
        seconds = 60.0
        if idx + 1 < len(argv):
            try:
                seconds = max(1.0, float(argv[idx + 1]))
            except ValueError:
                pass
        return run_real_probe(seconds)

    failed = 0
    total = 0
    print("S5 阶段 1 单测（感知：probe/classifier/aggregator/state_block/jsonl）")
    print("=" * 78)
    for name, fn in sorted(globals().items()):
        if not (name.startswith("test_") and callable(fn)):
            continue
        total += 1
        try:
            fn()
            print("  PASS  %s" % name)
        except AssertionError as exc:
            failed += 1
            print("  FAIL  %s: %s" % (name, exc))
        except Exception as exc:                                 # noqa: BLE001
            failed += 1
            print("  ERROR %s: %r" % (name, exc))
    print("-" * 78)
    if failed:
        print("senses tests: FAIL %d/%d" % (failed, total))
        return 1
    print("senses tests: PASS %d/%d" % (total, total))
    return 0


# --------------------------------------------------------------------------- #
# 5. 情景感知（S5；2026-11-24 用户要求）：时段 + 当前在做什么（只给主动 LLM）
# --------------------------------------------------------------------------- #
def test_scene_period_labels() -> None:
    from host.senses import scene_period

    cases = {5: "早上", 6: "早上", 10: "早上", 11: "中午", 12: "中午",
             13: "下午", 17: "下午", 18: "晚上", 22: "晚上", 23: "半夜", 2: "半夜"}
    for hour, want in cases.items():
        got = scene_period(hour)
        assert got == want, "scene_period(%d)=%r 应为 %r" % (hour, got, want)


def test_scene_block_time_state_and_privacy() -> None:
    """scene_block：晚上 + 写代码 + 近况；不含进程名/标题；长度受限；空闲分支。"""
    import time as _time
    from types import SimpleNamespace

    from host.senses import SensesService

    stamp = _time.mktime((2026, 11, 24, 21, 27, 0, 0, 0, -1))
    svc = SensesService.__new__(SensesService)
    svc.last_sample = None
    svc.aggregator = SimpleNamespace(snapshot=lambda *, now=None: {
        "state": "coding", "active_min": 54, "idle_s": 0.0,
        "recent_summary": "写代码 54 分钟 / 浏览网页 1 分钟", "late_night": False,
    })
    text = svc.scene_block(now=stamp)
    assert "时段：晚上" in text and "21:27" in text, text
    assert "现在：正在写代码" in text and "54 分钟" in text, text
    assert "近况：最近 20 分钟 写代码 54 分钟 / 浏览网页 1 分钟" in text, text
    assert "exe" not in text.lower(), text
    assert len(text) <= 240, len(text)

    svc.aggregator = SimpleNamespace(snapshot=lambda *, now=None: {
        "state": "coding", "active_min": 10, "idle_s": 600.0, "recent_summary": "",
    })
    text2 = svc.scene_block(now=stamp)
    assert "已空闲 10 分钟" in text2, text2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
