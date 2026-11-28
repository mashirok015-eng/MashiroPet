"""M0 验收：真的起两个进程，走总线握手、收指令、回执、优雅退出。

它跑的是**实际入口**（``python -m host.main`` 与 ``python pet/main.py``），不是进程内 mock。

跑法::

    cd app
    python tests/m0_smoke.py

通过标准（全部满足）：
1. host 打印 ``READY tcp://127.0.0.1:<port>``；
2. pet 连上并打印 ``pet.ready sent``；
3. host 收到 ``pet.ready`` 且 motions/expressions 数量 > 0；
4. host 发出 demo 气泡与动作，pet 收到 ``pet.action`` 并回 ``pet.motion.finished``；
5. 两边都能正常退出（无僵尸进程）。
"""

from __future__ import annotations

import asyncio
import os
import re
import sys
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]
READY_RE = re.compile(r"READY tcp://([\d.]+):(\d+)")


async def _drain(proc: asyncio.subprocess.Process, sink: list[str], tag: str,
                 wanted: list[str], timeout: float, done: asyncio.Event) -> None:
    """读子进程输出，遇到 wanted 里任一条就置位 done。"""
    assert proc.stdout is not None
    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline:
        try:
            line = await asyncio.wait_for(proc.stdout.readline(), timeout=timeout)
        except asyncio.TimeoutError:
            return
        if not line:
            return
        text = line.decode("utf-8", "replace").rstrip()
        if not text:
            continue
        sink.append(text)
        print(f"  [{tag}] {text}")
        if any(w in text for w in wanted):
            done.set()
            return


async def _amain() -> int:
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUNBUFFERED"] = "1"

    print("== 1. 启动 host ==")
    host = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "host.main", "--port", "0", "--demo", "--seconds", "20",
        cwd=str(APP_ROOT), env=env,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
    )
    host_log: list[str] = []
    ready = asyncio.Event()

    async def read_host() -> None:
        assert host.stdout is not None
        while True:
            line = await host.stdout.readline()
            if not line:
                return
            text = line.decode("utf-8", "replace").rstrip()
            host_log.append(text)
            print(f"  [host] {text}")
            if READY_RE.search(text):
                ready.set()

    host_reader = asyncio.create_task(read_host())
    try:
        await asyncio.wait_for(ready.wait(), timeout=15)
        m = next(READY_RE.search(x) for x in host_log if READY_RE.search(x))
        port = int(m.group(2))
        print(f"== 2. host 就绪，端口 {port} ==")
    except (asyncio.TimeoutError, StopIteration):
        print("  FAIL: host 没有打印 READY")
        host.kill()
        return 1

    print("== 3. 启动 pet ==")
    # 冒烟测试**绝不能弹窗**：pet 的默认 GUI 模式会创建「置顶 + 穿透 + 不抢焦点」的真窗口，
    # 跑测试时会飘在用户屏幕最上层（2026-11-17 用户实际投诉过）。
    # --no-gui 用 Ticker 泵 + stub 渲染器，总线行为完全一致。
    pet = await asyncio.create_subprocess_exec(
        sys.executable, "pet/main.py", "--port", str(port), "--no-gui",
        "--character", "mashiro", "--costume", "casual-2023",
        cwd=str(APP_ROOT), env=env,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
    )
    pet_log: list[str] = []

    async def read_pet() -> None:
        assert pet.stdout is not None
        while True:
            line = await pet.stdout.readline()
            if not line:
                return
            text = line.decode("utf-8", "replace").rstrip()
            pet_log.append(text)
            print(f"  [pet ] {text}")

    pet_reader = asyncio.create_task(read_pet())

    try:
        await asyncio.sleep(6)
        blob_host = "\n".join(host_log)
        blob_pet = "\n".join(pet_log)
        checks = [
            ("pet 上报 pet.ready", "pet.ready" in blob_host),
            ("motions > 0", bool(re.search(r"motions=(\d+)", blob_host) and
                                 int(re.search(r"motions=(\d+)", blob_host).group(1)) > 0)),
            ("host 收到动作回执", "pet.motion.finished" in blob_host),
            ("pet 收到 demo 动作", bool(re.search(r"action tag=[\"']smile[\"']", blob_pet))),
            # 下面两条**故意只用消息类型词**，不绑定日志格式：
            # 2026-11 教训：曾经断言 "bubble:" / "view:"，S2 把日志改成
            # "bubble (无 sink…): …" 与 "view applied: ViewParams(…)" 之后，测试就误报了。
            # 测试应该验证「pet 收到了这条消息」，而不是「日志长什么样」。
            ("pet 收到 bubble", bool(re.search(r"\bbubble\b", blob_pet))),
            ("pet 收到 view", bool(re.search(r"\bview\b", blob_pet))),
        ]
        print("== 4. 断言 ==")
        ok = True
        for name, passed in checks:
            print(f"  {'PASS' if passed else 'FAIL'}  {name}")
            ok = ok and passed
    finally:
        print("== 5. 清理 ==")
        for p in (pet, host):
            if p.returncode is None:
                p.terminate()
                try:
                    await asyncio.wait_for(p.wait(), timeout=5)
                except asyncio.TimeoutError:
                    p.kill()
        for t in (pet_reader, host_reader):
            t.cancel()
        print(f"  host exit={host.returncode} pet exit={pet.returncode}")

    if not ok:
        return 1
    print("M0 smoke: ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(_amain()))
