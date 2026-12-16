# -*- coding: utf-8 -*-
r"""S6（UI/集成）自证：设置窗 TTS 用户接入口（引擎选择 + 地址 + 测试连接）。

覆盖：
1. 默认值：``shared.config.DEFAULTS`` / ``config.example.json`` 的 TTS 默认改为
   ``irodori-v5`` + ``http://127.0.0.1:8088``，保留其余键并补 ``style_caption``；
2. schema：``tts.backend``（下拉，显示名带端口）/ ``tts.endpoint`` / ``tts.style_caption``
   三个字段存在、标需重启、URL 校验生效；``voice.split_max_chars`` 下限为 0（0=不分句）；
3. 切引擎自动填地址：空地址/任一后端默认地址 → 新后端默认地址；手填自定义地址保留；
   保存 payload 走现有 changed/needs_restart 路径，且设置窗不写磁盘；
4. 测试连接纯函数：用本机临时假 HTTP 服务验证三种后端探活口径
   （v5：status ok + runtime.loaded；v4：ok==true；gsv：任何 HTTP 响应都算在），
   只发 GET、不 POST；超时在 2–3 s；
5. 测试连接按钮：后台线程不阻塞 UI，结果显示在按钮旁（不弹窗）；
6. 默认注入的探活函数能连假 HTTP 服务（只 GET），模型未加载时提示
   「服务在，但模型还没加载完」；
7. 文档 / README / portable_setup 提示与新默认一致；真实 ``config.json`` 不被触碰。

跑法::

    .\.venv\Scripts\python.exe -X utf8 tests/test_settings_tts_s6.py
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import socket
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

# Qt 必须在 import PySide6 之前设置 offscreen（不弹真窗）
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from PySide6.QtWidgets import QApplication, QDialog, QLineEdit, QPushButton  # noqa: E402

from shared.config import DEFAULTS, ConfigManager                      # noqa: E402

_RESULTS: list[tuple[bool, str, str]] = []

#: 测试临时目录根：必须放仓库内（与 test_settings_s6.py 同口径），测试结束自清理。
_S6_TMP_ROOT = APP_ROOT / "_s6-tmp"
_CREATED_TMP: list[Path] = []

TTS_STYLE_DEFAULT = "落ち着いた、ふつうの速さ、中くらいの音量、抑揚はふつう"
TTS_DEFAULT_ENDPOINTS = {
    "gsv": "http://127.0.0.1:9880",
    "irodori": "http://127.0.0.1:9881",
    "irodori-v5": "http://127.0.0.1:8088",
}


def check(name: str, ok: bool, detail: str = "") -> bool:
    _RESULTS.append((bool(ok), name, detail))
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"（{detail}）" if detail else ""))
    return bool(ok)


def _ensure_app() -> QApplication:
    return QApplication.instance() or QApplication([])


def _make_repo_tmp_dir() -> Path:
    _S6_TMP_ROOT.mkdir(parents=True, exist_ok=True)
    path = _S6_TMP_ROOT / ("tts-settings-" + uuid.uuid4().hex[:10])
    path.mkdir()
    _CREATED_TMP.append(path)
    return path


def _make_cfg(overrides: dict | None = None) -> tuple[Path, Path, ConfigManager]:
    """仓库内临时 config.json → ConfigManager（**绝不碰真实 config.json**）。"""
    tmp = _make_repo_tmp_dir()
    cfg_path = tmp / "config.json"
    cfg_path.write_text(json.dumps(overrides or {}, ensure_ascii=False), encoding="utf-8")
    return tmp, cfg_path, ConfigManager(cfg_path)


def _close(dlg) -> None:                                             # noqa: ANN001
    try:
        dlg.skip_discard_prompt = True
    except Exception:                                                # noqa: BLE001
        pass
    try:
        dlg.close()
    except Exception:                                                # noqa: BLE001
        pass
    dlg.deleteLater()
    app = QApplication.instance()
    if app is not None:
        app.processEvents()


def _wait_until(predicate, timeout: float = 5.0) -> bool:            # noqa: ANN001
    app = _ensure_app()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return True
        time.sleep(0.01)
    app.processEvents()
    return bool(predicate())


def _json_route(data: dict, status: int = 200) -> tuple[int, bytes]:
    return status, json.dumps(data, ensure_ascii=False).encode("utf-8")


# --------------------------------------------------------------------------- #
# 本机假 HTTP 服务（只用于探活口径；不是 TTS 服务，不加载模型）
# --------------------------------------------------------------------------- #
class _FakeTtsHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    @property
    def fake(self) -> "_FakeTtsServer":
        return self.server     # type: ignore[return-value]

    def log_message(self, fmt: str, *args: object) -> None:
        pass

    def _record(self) -> None:
        self.fake.requests.append((self.command, self.path))

    def _send(self, status: int, body: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)
        self.wfile.flush()

    def do_GET(self) -> None:                                        # noqa: N802
        self._record()
        path = self.path.split("?", 1)[0]
        status, body = self.fake.routes.get(path, (404, b'{"error":"not found"}'))
        self._send(status, body)

    def do_POST(self) -> None:                                       # noqa: N802
        self._record()
        self._send(405, b'{"error":"probe must not POST"}')

    def do_PUT(self) -> None:                                        # noqa: N802
        self._record()
        self._send(405, b'{"error":"probe must not PUT"}')


class _FakeTtsServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, routes: dict[str, tuple[int, bytes]] | None = None) -> None:
        super().__init__(("127.0.0.1", 0), _FakeTtsHandler)
        self.routes: dict[str, tuple[int, bytes]] = dict(routes or {})
        self.requests: list[tuple[str, str]] = []
        self._thread: threading.Thread | None = None

    @property
    def base_url(self) -> str:
        host, port = self.server_address[0], int(self.server_address[1])
        return f"http://{host}:{port}"

    def start(self) -> "_FakeTtsServer":
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self.serve_forever,
                                            name="fake-tts-probe-server", daemon=True)
            self._thread.start()
        return self

    def stop(self) -> None:
        with contextlib.suppress(Exception):
            self.shutdown()
        with contextlib.suppress(Exception):
            self.server_close()
        if self._thread is not None:
            self._thread.join(1.0)
            self._thread = None

    def __enter__(self) -> "_FakeTtsServer":
        return self.start()

    def __exit__(self, *exc_info: object) -> None:
        self.stop()


def _unused_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


# --------------------------------------------------------------------------- #
# 1. 默认值与 schema
# --------------------------------------------------------------------------- #
def test_tts_defaults() -> None:
    tts = DEFAULTS.get("tts") or {}
    check("default_tts_backend_is_irodori_v5", tts.get("backend") == "irodori-v5",
          f"backend={tts.get('backend')!r}")
    check("default_tts_endpoint_is_8088", tts.get("endpoint") == "http://127.0.0.1:8088",
          f"endpoint={tts.get('endpoint')!r}")
    check("default_tts_style_caption", tts.get("style_caption") == TTS_STYLE_DEFAULT,
          f"style_caption={tts.get('style_caption')!r}")
    kept = {
        "voice_id": "mashiro",
        "voices_file": "resources/tts/voices.json",
        "timeout_s": 120,
        "probe_cache_s": 30,
        "min_chars": 4,
    }
    bad = {key: (want, tts.get(key)) for key, want in kept.items() if tts.get(key) != want}
    check("default_tts_other_keys_preserved", bad == {}, f"bad={bad}")

    example = json.loads((APP_ROOT / "config.example.json").read_text(encoding="utf-8"))
    example_tts = example.get("tts") or {}
    check("example_tts_defaults_synced",
          example_tts.get("backend") == "irodori-v5"
          and example_tts.get("endpoint") == "http://127.0.0.1:8088"
          and example_tts.get("style_caption") == TTS_STYLE_DEFAULT
          and example_tts.get("voice_id") == "mashiro"
          and example_tts.get("voices_file") == "resources/tts/voices.json"
          and example_tts.get("timeout_s") == 120
          and example_tts.get("probe_cache_s") == 30
          and example_tts.get("min_chars") == 4,
          f"example tts={example_tts}")


def test_tts_schema_and_validation() -> None:
    from host.ui.settings import (PAGES, SettingsDialog, TTS_BACKENDS,
                                  TTS_BACKEND_DEFAULT_ENDPOINTS,
                                  TTS_BACKEND_LABELS)

    _ensure_app()
    check("tts_backends_all_three",
          TTS_BACKENDS == ("gsv", "irodori", "irodori-v5")
          and TTS_BACKEND_DEFAULT_ENDPOINTS == TTS_DEFAULT_ENDPOINTS,
          f"backends={TTS_BACKENDS} endpoints={TTS_BACKEND_DEFAULT_ENDPOINTS}")
    check("tts_backend_labels_include_ports",
          all(port in TTS_BACKEND_LABELS[name]
              for name, port in (("gsv", "9880"), ("irodori", "9881"), ("irodori-v5", "8088"))),
          f"labels={TTS_BACKEND_LABELS}")

    keys = SettingsDialog.schema_keys()
    check("schema_has_tts_entry_fields",
          all(key in keys for key in ("tts.backend", "tts.endpoint", "tts.style_caption")),
          f"count={len(keys)}")
    fields = {field.key: field for page in PAGES if page.implemented for field in page.fields}
    backend = fields["tts.backend"]
    endpoint = fields["tts.endpoint"]
    style = fields["tts.style_caption"]
    split = fields["voice.split_max_chars"]
    check("tts_backend_is_choice_with_labels",
          backend.kind == "choice" and backend.choices == TTS_BACKENDS
          and tuple(backend.choice_labels) == tuple(TTS_BACKEND_LABELS[b]
                                                    for b in TTS_BACKENDS),
          f"kind={backend.kind} choices={backend.choices} labels={backend.choice_labels}")
    check("tts_fields_need_restart",
          backend.needs_restart is True and endpoint.needs_restart is True
          and style.needs_restart is True,
          f"backend={backend.needs_restart} endpoint={endpoint.needs_restart} "
          f"style={style.needs_restart}")
    check("split_max_chars_minimum_zero",
          split.minimum == 0 and "不分句" in split.help,
          f"minimum={split.minimum} help={split.help[:40]}…")

    tmp, _cfg_path, cfg = _make_cfg({})
    try:
        dlg = SettingsDialog(cfg)
        combo = dlg.field_widget("tts.backend")
        texts = [combo.itemText(i) for i in range(combo.count())]
        check("tts_combo_shows_labels_keeps_ids",
              texts == [TTS_BACKEND_LABELS[b] for b in TTS_BACKENDS]
              and dlg.field_value("tts.backend") == "irodori-v5",
              f"texts={texts} value={dlg.field_value('tts.backend')!r}")
        check("tts_probe_button_present",
              isinstance(dlg._tts_probe_button, QPushButton)
              and dlg._tts_probe_button.text() == "测试连接"
              and "只做探活" in dlg._tts_probe_button.toolTip()
              and "不加载模型" in dlg._tts_probe_button.toolTip()
              and "不启动" in dlg._tts_probe_button.toolTip(),
              f"text={dlg._tts_probe_button.text()!r}")
        check("tts_style_caption_default_in_widget",
              dlg.field_value("tts.style_caption") == TTS_STYLE_DEFAULT,
              f"value={dlg.field_value('tts.style_caption')!r}")

        dlg.set_field_value("tts.endpoint", "ftp://bad")
        _values, errors = dlg.collect_values()
        check("tts_endpoint_url_validation",
              any("tts.endpoint" in error for error in errors),
              f"errors={errors}")
        _close(dlg)
    finally:
        _cleanup_tmp(tmp)


# --------------------------------------------------------------------------- #
# 2. 切引擎自动填地址 + 保存 payload
# --------------------------------------------------------------------------- #
def test_backend_switch_autofills_endpoint() -> None:
    from host.ui.settings import SettingsDialog

    _ensure_app()
    tmp, cfg_path, cfg = _make_cfg({})
    disk_before = cfg_path.read_text(encoding="utf-8")
    try:
        dlg = SettingsDialog(cfg)
        check("initial_endpoint_is_v5_default",
              dlg.field_value("tts.backend") == "irodori-v5"
              and dlg.field_value("tts.endpoint") == TTS_DEFAULT_ENDPOINTS["irodori-v5"],
              f"backend={dlg.field_value('tts.backend')!r} "
              f"endpoint={dlg.field_value('tts.endpoint')!r}")

        dlg.set_field_value("tts.backend", "gsv")
        check("switch_to_gsv_fills_9880",
              dlg.field_value("tts.endpoint") == TTS_DEFAULT_ENDPOINTS["gsv"],
              f"endpoint={dlg.field_value('tts.endpoint')!r}")
        dlg.set_field_value("tts.backend", "irodori")
        check("switch_to_irodori_v4_fills_9881",
              dlg.field_value("tts.endpoint") == TTS_DEFAULT_ENDPOINTS["irodori"],
              f"endpoint={dlg.field_value('tts.endpoint')!r}")
        dlg.set_field_value("tts.backend", "irodori-v5")
        check("switch_back_to_v5_fills_8088",
              dlg.field_value("tts.endpoint") == TTS_DEFAULT_ENDPOINTS["irodori-v5"],
              f"endpoint={dlg.field_value('tts.endpoint')!r}")

        # 手填自定义地址：切后端不覆盖
        dlg.set_field_value("tts.endpoint", "http://127.0.0.1:9999")
        dlg.set_field_value("tts.backend", "gsv")
        check("custom_endpoint_preserved_on_backend_switch",
              dlg.field_value("tts.endpoint") == "http://127.0.0.1:9999",
              f"endpoint={dlg.field_value('tts.endpoint')!r}")
        check("dirty_status_after_backend_switch",
              "有未保存更改" in dlg._status.text(), f"status={dlg._status.text()!r}")

        # 空地址 → 切后端自动填
        dlg.set_field_value("tts.endpoint", "")
        dlg.set_field_value("tts.backend", "irodori")
        check("empty_endpoint_filled_on_switch",
              dlg.field_value("tts.endpoint") == TTS_DEFAULT_ENDPOINTS["irodori"],
              f"endpoint={dlg.field_value('tts.endpoint')!r}")

        # 仍是「别的后端默认地址」→ 切后端改填新默认
        dlg.set_field_value("tts.endpoint", "http://127.0.0.1:8088")
        dlg.set_field_value("tts.backend", "gsv")
        check("other_backend_default_endpoint_is_replaced",
              dlg.field_value("tts.endpoint") == TTS_DEFAULT_ENDPOINTS["gsv"],
              f"endpoint={dlg.field_value('tts.endpoint')!r}")

        # 显示名与配置值解耦
        combo = dlg.field_widget("tts.backend")
        check("combo_text_is_label_value_is_id",
              combo.currentText() == "GPT-SoVITS · 9880"
              and dlg.field_value("tts.backend") == "gsv",
              f"text={combo.currentText()!r} value={dlg.field_value('tts.backend')!r}")
        check("open_does_not_write_config_file",
              cfg_path.read_text(encoding="utf-8") == disk_before,
              "临时 config 字节未变")
        _close(dlg)

        # 保存 payload 走现有 changed/needs_restart 路径
        payloads: list[dict] = []
        dlg2 = SettingsDialog(cfg, on_save=payloads.append)
        dlg2.set_field_value("tts.backend", "gsv")
        ok = dlg2.save()
        payload = payloads[0] if payloads else {}
        check("save_tts_changes_payload",
              ok is True and len(payloads) == 1
              and payload.get("changed") == {
                  "tts.backend": "gsv",
                  "tts.endpoint": TTS_DEFAULT_ENDPOINTS["gsv"],
              },
              f"ok={ok} changed={payload.get('changed')!r}")
        check("save_tts_marks_needs_restart",
              "tts.backend" in (payload.get("needs_restart") or [])
              and "tts.endpoint" in (payload.get("needs_restart") or [])
              and "tts.style_caption" not in (payload.get("needs_restart") or []),
              f"needs_restart={payload.get('needs_restart')}")
        check("save_tts_does_not_write_disk",
              cfg_path.read_text(encoding="utf-8") == disk_before,
              "保存前后临时 config 字节相同（落盘由 UiBridge 负责）")
        _close(dlg2)

        # 恢复本页默认：引擎/地址回到 v5/8088
        dlg3 = SettingsDialog(cfg)
        dlg3.select_page("voice")
        dlg3.set_field_value("tts.backend", "gsv")
        dlg3.set_field_value("tts.endpoint", "http://127.0.0.1:7777")
        dlg3.set_field_value("tts.style_caption", "custom-style")
        dlg3.reset_current_page()
        check("reset_voice_page_restores_tts_defaults",
              dlg3.field_value("tts.backend") == "irodori-v5"
              and dlg3.field_value("tts.endpoint") == TTS_DEFAULT_ENDPOINTS["irodori-v5"]
              and dlg3.field_value("tts.style_caption") == TTS_STYLE_DEFAULT,
              f"backend={dlg3.field_value('tts.backend')!r} "
              f"endpoint={dlg3.field_value('tts.endpoint')!r}")
        _close(dlg3)
    finally:
        _cleanup_tmp(tmp)


# --------------------------------------------------------------------------- #
# 3. 探活纯函数（假 HTTP 服务；不连真实 TTS）
# --------------------------------------------------------------------------- #
def test_probe_tts_service() -> None:
    from host.ui.settings import probe_tts_service, TTS_PROBE_TIMEOUT_S

    check("probe_timeout_within_2_to_3_seconds",
          2.0 <= TTS_PROBE_TIMEOUT_S <= 3.0, f"timeout={TTS_PROBE_TIMEOUT_S}")

    with _FakeTtsServer() as server:
        # --- irodori-v5：status=ok + runtime.loaded=true ---
        server.routes["/health"] = _json_route({
            "status": "ok", "runtime": {"loaded": True, "checkpoint": "fake-v5"},
        })
        server.requests.clear()
        ok, detail = probe_tts_service("irodori-v5", server.base_url)
        check("v5_ready_probe_ok",
              ok is True and "irodori v5" in detail and "fake-v5" in detail,
              f"ok={ok} detail={detail!r}")
        check("v5_ready_only_get_health",
              server.requests == [("GET", "/health")], f"requests={server.requests}")

        # --- 服务在但模型没加载完 ---
        server.routes["/health"] = _json_route({
            "status": "ok", "runtime": {"loaded": False},
        })
        server.requests.clear()
        ok, detail = probe_tts_service("irodori-v5", server.base_url)
        check("v5_not_loaded_is_failure_with_exact_hint",
              ok is False and "服务在，但模型还没加载完" in detail,
              f"ok={ok} detail={detail!r}")
        check("v5_not_loaded_no_post",
              server.requests == [("GET", "/health")], f"requests={server.requests}")

        # --- v5 status 非 ok ---
        server.routes["/health"] = _json_route({
            "status": "loading", "runtime": {"loaded": True},
        })
        server.requests.clear()
        ok, detail = probe_tts_service("irodori-v5", server.base_url)
        check("v5_status_not_ok_is_failure",
              ok is False and "status" in detail, f"ok={ok} detail={detail!r}")

        # --- irodori v4：ok==true ---
        server.routes["/health"] = _json_route({"ok": True, "device": "cpu"})
        server.requests.clear()
        ok, detail = probe_tts_service("irodori", server.base_url)
        check("v4_ok_probe_ok",
              ok is True and "irodori" in detail, f"ok={ok} detail={detail!r}")
        check("v4_only_get_health",
              server.requests == [("GET", "/health")], f"requests={server.requests}")

        server.routes["/health"] = _json_route({"ok": False})
        ok, detail = probe_tts_service("irodori", server.base_url)
        check("v4_ok_false_is_failure", ok is False, f"detail={detail!r}")

        # --- gsv：任何 HTTP 响应都算在（404 也算） ---
        server.routes["/"] = (404, b"not found")
        server.requests.clear()
        ok, detail = probe_tts_service("gsv", server.base_url)
        check("gsv_any_http_response_counts",
              ok is True and "GSV" in detail and "404" in detail,
              f"ok={ok} detail={detail!r}")
        check("gsv_only_get_root",
              server.requests == [("GET", "/")], f"requests={server.requests}")

        # --- 参数校验 ---
        ok, detail = probe_tts_service("gsv", "ftp://127.0.0.1:9880")
        check("bad_scheme_is_failure", ok is False and "http" in detail,
              f"ok={ok} detail={detail!r}")
        ok, detail = probe_tts_service("gsv", "")
        check("empty_endpoint_is_failure", ok is False and "为空" in detail,
              f"detail={detail!r}")
        ok, detail = probe_tts_service("unknown-backend", server.base_url)
        check("unknown_backend_is_failure", ok is False and "未知" in detail,
              f"detail={detail!r}")

    # --- 服务未起（未使用的端口） ---
    port = _unused_port()
    ok, detail = probe_tts_service("irodori-v5", f"http://127.0.0.1:{port}")
    check("v5_service_down_is_failure",
          ok is False and "连不上" in detail, f"ok={ok} detail={detail!r}")
    ok, detail = probe_tts_service("gsv", f"http://127.0.0.1:{port}")
    check("gsv_service_down_is_failure",
          ok is False and "连不上" in detail, f"ok={ok} detail={detail!r}")


# --------------------------------------------------------------------------- #
# 4. 设置窗「测试连接」按钮：后台线程、不阻塞、不弹窗
# --------------------------------------------------------------------------- #
def test_probe_button_nonblocking_and_result() -> None:
    from host.ui.settings import SettingsDialog

    app = _ensure_app()
    tmp, _cfg_path, cfg = _make_cfg({})
    release = threading.Event()
    called: list[tuple[str, str]] = []

    def slow_probe(backend: str, endpoint: str):
        called.append((backend, endpoint))
        release.wait(5.0)
        return False, "服务在，但模型还没加载完"

    try:
        dlg = SettingsDialog(cfg, tts_probe=slow_probe)
        dlg.show()
        app.processEvents()
        button = dlg._tts_probe_button
        label = dlg._tts_probe_result
        check("tts_probe_button_enabled_by_default",
              button.isEnabled() is True, f"enabled={button.isEnabled()}")
        button.click()
        app.processEvents()
        check("probe_click_returns_immediately_while_running",
              label.text() == "测试中…" and button.isEnabled() is False
              and release.is_set() is False,
              f"label={label.text()!r} enabled={button.isEnabled()}")
        check("probe_receives_current_tts_fields",
              called == [("irodori-v5", "http://127.0.0.1:8088")] or not called,
              f"called={called}（线程可能尚未开始）")
        release.set()
        finished = _wait_until(lambda: "失败：" in label.text(), timeout=5.0)
        check("probe_result_rendered_next_to_button",
              finished and label.text() == "失败：服务在，但模型还没加载完",
              f"label={label.text()!r}")
        check("probe_error_tone_set",
              label.property("tone") == "error", f"tone={label.property('tone')!r}")
        check("probe_button_reenabled_after_finish",
              button.isEnabled() is True, f"enabled={button.isEnabled()}")
        check("probe_no_popup",
              QApplication.activeModalWidget() is None, "无模态弹窗")
        check("probe_called_with_current_values",
              called == [("irodori-v5", "http://127.0.0.1:8088")], f"called={called}")
        _close(dlg)

        # 成功态也显示在标签旁（tone=success）
        dlg2 = SettingsDialog(cfg, tts_probe=lambda b, e: (True, "irodori v5 就绪"))
        dlg2.show()
        app.processEvents()
        dlg2._tts_probe_button.click()
        ok = _wait_until(lambda: "成功：" in dlg2._tts_probe_result.text(), timeout=5.0)
        check("probe_success_rendered",
              ok and dlg2._tts_probe_result.text() == "成功：irodori v5 就绪"
              and dlg2._tts_probe_result.property("tone") == "success",
              f"label={dlg2._tts_probe_result.text()!r}")
        _close(dlg2)
    finally:
        release.set()
        _cleanup_tmp(tmp)


def test_probe_button_uses_default_probe_against_fake_server() -> None:
    """不注入 tts_probe：按钮默认就连只读探活函数（走临时假 HTTP，不连真服务）。"""
    from host.ui.settings import SettingsDialog

    app = _ensure_app()
    tmp, _cfg_path, cfg = _make_cfg({})
    with _FakeTtsServer() as server:
        server.routes["/health"] = _json_route({
            "status": "ok", "runtime": {"loaded": True, "checkpoint": "fake-v5"},
        })
        try:
            dlg = SettingsDialog(cfg)
            dlg.set_field_value("tts.backend", "irodori-v5")
            dlg.set_field_value("tts.endpoint", server.base_url)
            dlg.show()
            app.processEvents()
            # 等 1500ms 外部同步定时器之前就点；临时 cfg 无外部变化，不覆盖草稿
            dlg._tts_probe_button.click()
            ok = _wait_until(
                lambda: dlg._tts_probe_result.text().startswith(("成功：", "失败：")),
                timeout=5.0)
            check("default_probe_button_v5_ready_success",
                  ok and dlg._tts_probe_result.text().startswith("成功：")
                  and "irodori v5" in dlg._tts_probe_result.text(),
                  f"label={dlg._tts_probe_result.text()!r}")
            check("default_probe_used_only_get",
                  server.requests == [("GET", "/health")],
                  f"requests={server.requests}")

            server.routes["/health"] = _json_route({
                "status": "ok", "runtime": {"loaded": False},
            })
            server.requests.clear()
            dlg._tts_probe_button.click()
            ok = _wait_until(
                lambda: "模型还没加载完" in dlg._tts_probe_result.text(), timeout=5.0)
            check("default_probe_button_v5_not_loaded_hint",
                  ok and "失败：" in dlg._tts_probe_result.text()
                  and "服务在，但模型还没加载完" in dlg._tts_probe_result.text(),
                  f"label={dlg._tts_probe_result.text()!r}")
            check("default_probe_not_loaded_only_get",
                  server.requests == [("GET", "/health")],
                  f"requests={server.requests}")
            _close(dlg)
        finally:
            _cleanup_tmp(tmp)


# --------------------------------------------------------------------------- #
# 5. 文档 / 提示 / 真实 config 不被触碰
# --------------------------------------------------------------------------- #
def test_docs_and_portable_hint_consistent() -> None:
    tts_doc = (APP_ROOT / "docs" / "TTS-BACKENDS.md").read_text(encoding="utf-8")
    readme = (APP_ROOT / "README.md").read_text(encoding="utf-8")
    setup_src = (APP_ROOT / "tools" / "portable_setup.py").read_text(encoding="utf-8")

    check("tts_doc_mentions_default_and_settings_entry",
          all(token in tts_doc for token in (
              "irodori-v5", "8088", "测试连接", "不加载模型", "不启动任何服务",
              "style_caption", "mashiro_v5_lora1500", "bf16", "只支持日语",
              "USAGE_V5.md", "Release", "不进 git",
          )),
          "docs/TTS-BACKENDS.md 覆盖三后端/设置入口/默认/自备说明")
    check("readme_mentions_default_backend_and_switch_entry",
          "irodori-v5" in readme and "默认" in readme
          and "TTS 引擎" in readme and "设置窗" in readme
          and "docs/TTS-BACKENDS.md" in readme,
          "README 的 TTS/语音一节有默认后端与切换入口")
    check("portable_setup_note_consistent_and_no_tts_write",
          "TTS_DEFAULT_HINT" in setup_src and "irodori-v5" in setup_src
          and "8088" in setup_src and 'merge_config("tts"' not in setup_src,
          "portable_setup 只写 brain/asr，提示与新默认一致")


# --------------------------------------------------------------------------- #
def _cleanup_tmp(path: Path) -> None:
    shutil.rmtree(path, ignore_errors=True)
    if path in _CREATED_TMP:
        _CREATED_TMP.remove(path)


def main() -> int:
    real_cfg = APP_ROOT / "config.json"
    mtime_before = real_cfg.stat().st_mtime_ns if real_cfg.exists() else None
    print("S6 设置窗 TTS 用户接入口（offscreen Qt；临时配置在 _s6-tmp；假 HTTP 探活；不连真服务）")
    print("=" * 78)
    try:
        test_tts_defaults()
        test_tts_schema_and_validation()
        test_backend_switch_autofills_endpoint()
        test_probe_tts_service()
        test_probe_button_nonblocking_and_result()
        test_probe_button_uses_default_probe_against_fake_server()
        test_docs_and_portable_hint_consistent()
    finally:
        for leftover in list(_CREATED_TMP):
            shutil.rmtree(leftover, ignore_errors=True)
        _CREATED_TMP.clear()
    mtime_after = real_cfg.stat().st_mtime_ns if real_cfg.exists() else None
    check("real_config_json_untouched",
          mtime_before == mtime_after,
          f"真实 config.json mtime 未变（{real_cfg.name}；测试只用 _s6-tmp 临时配置）")
    passed = sum(1 for ok, _name, _detail in _RESULTS if ok)
    total = len(_RESULTS)
    print("-" * 78)
    if passed == total:
        print(f"settings tts tests: ALL PASS（{total} 项）")
        return 0
    failed = [name for ok, name, _detail in _RESULTS if not ok]
    print(f"settings tts tests: FAIL {total - passed}/{total}：{failed}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
