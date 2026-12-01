# -*- coding: utf-8 -*-
"""``tools/rewrite_idle_mtn.py`` 的 standalone 测试（不依赖 pytest）。

覆盖需求里的 5 条：
1. 5 条曲线全部替换、值个数不变、首尾≈0、最大值≈振幅；
2. 非 idle 文件一个字节都不动（大小写不敏感的 ``IDLE`` 仍会处理）；
3. 其他参数 / ``$fadein`` 段 / 行序 / 换行风格不变；
4. 值个数不是 210（37、8）也能正确处理；
5. 备份生成、已存在 ``.bak`` 不覆盖、``--no-backup`` 生效。

另外补了安全性用例：malformed 值 / N<2 整文件不写、空文件 skipped、dry-run 不落盘、
BOM + 非 ASCII 注释原样保留。

跑法::

    .venv\\Scripts\\python.exe -X utf8 tests\\test_rewrite_idle_mtn.py
"""

from __future__ import annotations

import codecs
import contextlib
import io
import math
import sys
import tempfile
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from tools import rewrite_idle_mtn as rim  # noqa: E402

TARGETS = tuple(rim.TARGET_AMPS)


def check(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


# --------------------------------------------------------------------------- #
# 构造 .mtn 夹具（照真实下载包的混合行尾风格：CRLF / 单独 CR / 结尾无换行）
# --------------------------------------------------------------------------- #
def _old_values(count: int, base: float = -8.0) -> str:
    return ",".join(f"{base + index * 0.123:.3f}" for index in range(count))


def _target_line(name: str, count: int, eol: str = "\r\n") -> str:
    return f"{name}={_old_values(count)}{eol}"


def _build_mtn(count: int = 210) -> str:
    rows = [
        ("# Live2D Animator Motion Data", "\r\n"),
        ("$fps=30", "\r\n"),
        ("", "\r\n"),
        ("$fadein:PARAM_ANGLE_X=0", "\r\n"),
        ("$fadeout:PARAM_ANGLE_X=500", "\r\n"),
        ("$fadein:PARAM_EYE_BALL_Y=0", "\r\n"),
        ("$fadeout:PARAM_EYE_BALL_Y=500", "\r\n"),
        (_target_line("PARAM_ANGLE_X", count), "\r\n"),
        ("PARAM_ANGLE_X_EXTRA=1,2,3", "\r\n"),
        (_target_line("PARAM_ANGLE_Y", count), "\r"),  # 单独 CR，验证不被归一化
        ("", "\r\n"),
        (_target_line("PARAM_ANGLE_Z", count), "\r\n"),
        (_target_line("PARAM_EYE_BALL_X", count), "\r\n"),
        (_target_line("PARAM_EYE_BALL_Y", count), "\r\n"),
        ("PARAM_EYE_L_OPEN=1,1,1", "\r\n"),
        ("OTHER_PARAM=0.000,0.000,0.000", "\r\n"),
        ("# 中文注释：换装用", ""),  # EOF 无换行
    ]
    return "".join(content + eol for content, eol in rows)


def _write(path: Path, text: str, *, bom: bool = False) -> bytes:
    data = text.encode("utf-8")
    if bom:
        data = codecs.BOM_UTF8 + data
    path.write_bytes(data)
    return data


def _run(root: Path, *extra: str) -> tuple[int, str]:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = rim.main(["--root", str(root), *extra])
    return code, buf.getvalue()


def _curves(path: Path) -> dict[str, list[float]]:
    text = path.read_text(encoding="utf-8-sig")
    curves: dict[str, list[float]] = {}
    for line in text.splitlines():
        if "=" not in line:
            continue
        name, raw = line.split("=", 1)
        if name in rim.TARGET_AMPS:
            curves[name] = [float(token.strip()) for token in raw.split(",")]
    return curves


def _split_line(line: str) -> tuple[str, str]:
    for ending in ("\r\n", "\r", "\n"):
        if line.endswith(ending):
            return line[: -len(ending)], ending
    return line, ""


def _assert_curve(values: list[float], amp: float, count: int, label: str) -> None:
    check(len(values) == count, f"{label}: 值个数 {len(values)} != {count}")
    check(abs(values[0]) < 1e-9, f"{label}: 首值 {values[0]} != 0")
    expected_last = amp * math.sin(2.0 * math.pi * (count - 1) / count)
    check(
        abs(values[-1] - expected_last) <= 0.0011,
        f"{label}: 末值 {values[-1]} != 期望 {expected_last:.3f}（应≈0）",
    )
    check(
        abs(values[-1]) <= amp * (2.0 * math.pi / count) + 0.0011,
        f"{label}: 末值 {values[-1]} 离 0 超过一个采样步长",
    )
    for index in (0, count // 4, count // 2, (3 * count) // 4, count - 1):
        expected = round(amp * math.sin(2.0 * math.pi * index / count), 3)
        check(
            abs(values[index] - expected) <= 0.0006,
            f"{label}[{index}]={values[index]} != {expected}",
        )
    peak = max(abs(value) for value in values)
    check(
        abs(peak - amp) <= max(0.002, amp * 0.02),
        f"{label}: 最大值 {peak} 与振幅 {amp} 差距过大",
    )


# --------------------------------------------------------------------------- #
# 用例
# --------------------------------------------------------------------------- #
def test_replace_five_curves() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        path = root / "costume" / "data" / "motions" / "idle01.mtn"
        path.parent.mkdir(parents=True)
        before = _write(path, _build_mtn(210))
        line_count = len(before.decode("utf-8").splitlines())

        code, out = _run(root)
        check(code == 0, f"exit={code}, out={out}")
        check("hits=5/5" in out, f"报告缺少 hits=5/5:\n{out}")
        check("N=[210,210,210,210,210]" in out, f"报告缺少 N 统计:\n{out}")
        check("first=0.000," in out and "last=" in out, f"报告缺少首尾样例:\n{out}")

        after = path.read_bytes()
        check(after != before, "文件没有变化")
        check(
            len(after.decode("utf-8").splitlines()) == line_count,
            "行数/关键帧数量变了",
        )
        curves = _curves(path)
        check(set(curves) == set(TARGETS), f"曲线集合不对: {sorted(curves)}")
        for name in TARGETS:
            _assert_curve(curves[name], rim.TARGET_AMPS[name], 210, name)


def test_non_idle_untouched_and_case_insensitive() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        walk = root / "walk01.mtn"
        walk_before = _write(walk, _build_mtn(24))
        # 文件名含大写 IDLE：应被当成 idle 处理（大小写不敏感）
        upper = root / "IDLE02.MTN"
        _write(upper, _build_mtn(24))

        code, out = _run(root)
        check(code == 0, f"exit={code}, out={out}")
        check(walk.read_bytes() == walk_before, "非 idle 文件被改动了")
        check(not (root / "walk01.mtn.bak").exists(), "非 idle 文件不该有备份")
        upper_curves = _curves(upper)
        check(set(upper_curves) == set(TARGETS), "大写 IDLE 文件未被识别")
        check(
            all(len(values) == 24 for values in upper_curves.values()),
            "大写 IDLE 文件未处理",
        )
        check("idle_files=1" in out, f"扫描计数不对:\n{out}")


def test_only_target_lines_change() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        path = root / "idle01.mtn"
        _write(path, _build_mtn(30))
        before_lines = path.read_text(encoding="utf-8").splitlines(keepends=True)

        code, out = _run(root)
        check(code == 0, f"exit={code}, out={out}")
        after_lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
        check(len(after_lines) == len(before_lines), "行数变了")

        seen: set[str] = set()
        for old_line, new_line in zip(before_lines, after_lines):
            old_content, old_eol = _split_line(old_line)
            new_content, new_eol = _split_line(new_line)
            if old_content.split("=", 1)[0] in rim.TARGET_AMPS:
                name = old_content.split("=", 1)[0]
                seen.add(name)
                check(new_eol == old_eol, f"{name}: 行尾 {new_eol!r} != {old_eol!r}")
                check(new_content.startswith(name + "="), f"{name}: 行首变了")
                count = len(old_content.split("=", 1)[1].split(","))
                _assert_curve(
                    [float(x) for x in new_content.split("=", 1)[1].split(",")],
                    rim.TARGET_AMPS[name],
                    count,
                    name,
                )
            else:
                check(new_line == old_line, f"非目标行被改动: {old_line!r} -> {new_line!r}")
        check(seen == set(TARGETS), f"只改了 {sorted(seen)}")


def test_other_frame_counts() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for name, count in (("idle37.mtn", 37), ("idle08.mtn", 8)):
            _write(root / name, _build_mtn(count))
        code, out = _run(root)
        check(code == 0, f"exit={code}, out={out}")
        for name, count in (("idle37.mtn", 37), ("idle08.mtn", 8)):
            curves = _curves(root / name)
            for param in TARGETS:
                _assert_curve(curves[param], rim.TARGET_AMPS[param], count, f"{name}:{param}")
        check("idle_files=2" in out, f"扫描计数不对:\n{out}")


def test_backup_created_and_not_overwritten() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        first = root / "idle01.mtn"
        original = _write(first, _build_mtn(16))

        code, out = _run(root)
        check(code == 0, f"exit={code}, out={out}")
        bak = root / "idle01.mtn.bak"
        check(bak.exists(), "没有生成 .bak")
        check(bak.read_bytes() == original, ".bak 不是改写前原文")
        check("backup=idle01.mtn.bak(created)" in out, f"报告未说明备份:\n{out}")

        # 第二次跑：内容已幂等，应该 unchanged，不重写
        before_second = first.read_bytes()
        code2, out2 = _run(root)
        check(code2 == 0, f"second exit={code2}")
        check("status=unchanged" in out2, f"幂等 run 不是 unchanged:\n{out2}")
        check(first.read_bytes() == before_second, "unchanged 文件被重写了")

        # 已存在 .bak 时不能覆盖
        second = root / "idle02.mtn"
        _write(second, _build_mtn(12))
        sentinel = b"sentinel-do-not-overwrite"
        (root / "idle02.mtn.bak").write_bytes(sentinel)
        code3, out3 = _run(root)
        check(code3 == 0, f"third exit={code3}")
        check((root / "idle02.mtn.bak").read_bytes() == sentinel, "已存在的 .bak 被覆盖")
        check("exists(not overwritten)" in out3, f"报告未标注已存在备份:\n{out3}")

        # --no-backup 不生成
        third = root / "idle03.mtn"
        _write(third, _build_mtn(10))
        code4, out4 = _run(root, "--no-backup")
        check(code4 == 0, f"no-backup exit={code4}, out={out4}")
        check(not (root / "idle03.mtn.bak").exists(), "--no-backup 仍生成了 .bak")


def test_dry_run_does_not_write() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        path = root / "idle01.mtn"
        original = _write(path, _build_mtn(20))
        code, out = _run(root, "--dry-run")
        check(code == 0, f"exit={code}, out={out}")
        check("mode=DRY-RUN" in out, "没有 DRY-RUN 标记")
        check("status=would-write" in out, "没有 would-write 标记")
        check("changed=1 written=0" in out, f"dry-run 汇总不对:\n{out}")
        check(path.read_bytes() == original, "dry-run 写文件了")
        check(not (root / "idle01.mtn.bak").exists(), "dry-run 建备份了")


def test_bad_values_and_short_curve_are_safe() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        bad = root / "idle_bad.mtn"
        bad_text = _build_mtn(10).replace(
            "PARAM_ANGLE_X=" + _old_values(10), "PARAM_ANGLE_X=1,abc,3", 1
        )
        bad_before = _write(bad, bad_text)
        short = root / "idle_short.mtn"
        short_text = _build_mtn(10).replace(
            "PARAM_ANGLE_Y=" + _old_values(10), "PARAM_ANGLE_Y=0", 1
        )
        short_before = _write(short, short_text)
        good = root / "idle_ok.mtn"
        _write(good, _build_mtn(10))

        code, out = _run(root)
        check(code == 1, f"有失败应返回 1，实际 {code}")
        check("status=failed" in out, f"没有 failed 标记:\n{out}")
        check(bad.read_bytes() == bad_before, "malformed 文件被写了")
        check(short.read_bytes() == short_before, "N<2 文件被写了")
        check(not (root / "idle_bad.mtn.bak").exists(), "malformed 文件建了备份")
        check("hits=5/5" in out and (root / "idle_ok.mtn").read_bytes() != _build_mtn(10).encode(),
              "坏文件导致后续好文件没处理")


def test_empty_idle_file_is_skipped() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        empty = root / "idle01.mtn"
        empty.write_bytes(b"")
        code, out = _run(root)
        check(code == 0, f"空文件不该算失败: exit={code}, out={out}")
        check("status=skipped" in out, f"空文件没有 skipped:\n{out}")
        check(empty.read_bytes() == b"", "空文件被写了")


def test_bom_and_non_ascii_preserved() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        path = root / "idle01.mtn"
        _write(path, _build_mtn(8), bom=True)
        code, out = _run(root)
        check(code == 0, f"exit={code}, out={out}")
        after = path.read_bytes()
        check(after.startswith(codecs.BOM_UTF8), "UTF-8 BOM 丢了")
        check("中文注释" in after.decode("utf-8-sig"), "非 ASCII 行被改了")


def test_html_masquerading_as_mtn_fails() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        path = root / "idle01.mtn"
        payload = b"<!DOCTYPE html><html><body>Bestdori SPA</body></html>"
        path.write_bytes(payload)
        code, out = _run(root, "--dry-run")
        check(code == 1, f"HTML 冒充 mtn 应报错，实际 exit={code}")
        check("HTML" in out, f"报告没指出 HTML:\n{out}")
        check(path.read_bytes() == payload, "HTML 文件被写了")
        check(not (root / "idle01.mtn.bak").exists(), "HTML 文件建了备份")


def test_empty_root_is_ok() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        code, out = _run(Path(tmp), "--dry-run")
        check(code == 0, f"空目录应返回 0，实际 {code}")
        check("idle_files=0" in out, f"空目录统计不对:\n{out}")
        check("changed=0" in out and "failed=0" in out, f"空目录汇总不对:\n{out}")


def main() -> int:
    tests = [
        test_replace_five_curves,
        test_non_idle_untouched_and_case_insensitive,
        test_only_target_lines_change,
        test_other_frame_counts,
        test_backup_created_and_not_overwritten,
        test_dry_run_does_not_write,
        test_bad_values_and_short_curve_are_safe,
        test_empty_idle_file_is_skipped,
        test_bom_and_non_ascii_preserved,
        test_html_masquerading_as_mtn_fails,
        test_empty_root_is_ok,
    ]
    failed = 0
    for case in tests:
        try:
            case()
            print(f"  PASS  {case.__name__}")
        except Exception as exc:  # noqa: BLE001 - 单用例失败不影响其他用例
            failed += 1
            print(f"  FAIL  {case.__name__}: {exc}")
    print(f"\n{len(tests) - failed}/{len(tests)} PASS")
    print("ALL PASS" if failed == 0 else "FAIL")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
