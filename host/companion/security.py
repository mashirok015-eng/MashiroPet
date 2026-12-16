# -*- coding: utf-8 -*-
"""S8 双端安全层：EC P-256 自签证书、``pinSha256``、配对一次性 token、设备凭证。

依赖策略
--------
* token 哈希/过期/限速、设备凭证存储与 ``pinSha256(spki_der)`` 计算均只用标准库；
* ``cryptography`` 采用**延迟导入**：仅在生成/读取 PEM 自签证书与计算公钥 SPKI DER
  时导入；未安装时抛出带安装指引的 :class:`CompanionDependencyError`，不影响
  ``host`` 其余模块与离线单元测试的 import。
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import hmac
import importlib.util
import json
import logging
import os
import secrets
import ssl
import tempfile
import threading
import time
import uuid
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

log = logging.getLogger("host.companion.security")

__all__ = [
    "DEFAULT_PAIRING_TTL_S",
    "DEFAULT_RATE_LIMIT_MAX",
    "DEFAULT_RATE_LIMIT_WINDOW_S",
    "CERT_VALIDITY_DAYS",
    "CertificateInfo",
    "CompanionDependencyError",
    "CompanionSecurityManager",
    "DeviceCredentialStore",
    "PairedDevice",
    "PairingTokenManager",
    "PairingTokenRecord",
    "compute_spki_pin_sha256",
    "create_ssl_context",
    "ensure_tls_identity",
    "has_cryptography",
    "parse_bearer_token",
    "sha256_hex",
]

DEFAULT_PAIRING_TTL_S = 120.0
DEFAULT_RATE_LIMIT_MAX = 5
DEFAULT_RATE_LIMIT_WINDOW_S = 60.0
CERT_VALIDITY_DAYS = 3650  # 10 年（与 ARCHITECTURE.md §18 / 原版对齐）


class CompanionDependencyError(RuntimeError):
    """缺少 companion 可选依赖（aiohttp / cryptography / zeroconf / qrcode）。"""


def has_cryptography() -> bool:
    """检查 ``cryptography`` 是否可用（无副作用，不触发导入）。"""
    return importlib.util.find_spec("cryptography") is not None


def _require_cryptography() -> Any:
    try:
        import cryptography  # noqa: PLC0415
        return cryptography
    except ImportError as exc:  # pragma: no cover
        raise CompanionDependencyError(
            "缺少依赖 cryptography，无法生成/加载 EC P-256 自签证书；"
            "请先安装：pip install cryptography>=42"
        ) from exc


def sha256_hex(text: str) -> str:
    """UTF-8 字符串的 SHA-256 十六进制摘要。"""
    return hashlib.sha256(str(text).encode("utf-8")).hexdigest()


def compute_spki_pin_sha256(spki_der: bytes) -> str:
    """按 RFC 7469 / OkHttp 口径计算 ``b64(sha256(SPKI DER))``。"""
    if not spki_der:
        raise ValueError("spki_der must not be empty")
    digest = hashlib.sha256(bytes(spki_der)).digest()
    return base64.b64encode(digest).decode("ascii")


def parse_bearer_token(header: str | None) -> str:
    """从 ``Authorization: Bearer <token>`` 提取凭证；格式不对返回空串。"""
    raw = str(header or "").strip()
    if not raw:
        return ""
    parts = raw.split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return ""
    return parts[1].strip()


def _atomic_write_bytes(path: Path, data: bytes, *, private: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            with contextlib.suppress(OSError):
                os.fsync(fh.fileno())
        if private and os.name != "nt":
            with contextlib.suppress(OSError):
                os.chmod(tmp_name, 0o600)
        os.replace(tmp_name, path)
    finally:
        with contextlib.suppress(OSError):
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)


def _atomic_write_json(path: Path, obj: Any) -> None:
    raw = json.dumps(obj, ensure_ascii=False, indent=2).encode("utf-8")
    _atomic_write_bytes(path, raw)


# --------------------------------------------------------------------------- #
# EC P-256 自签证书持久化与 pinSha256
# --------------------------------------------------------------------------- #
@dataclass(frozen=True, slots=True)
class CertificateInfo:
    """自签 TLS 证书与 SPKI 指纹信息。"""

    cert_path: Path
    key_path: Path
    pin_sha256: str
    instance_id: str
    subject_cn: str


def _cert_pin_and_cn(cert: Any) -> tuple[str, str]:
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat  # noqa: PLC0415
    from cryptography.x509.oid import NameOID  # noqa: PLC0415

    spki_der = cert.public_key().public_bytes(
        Encoding.DER,
        PublicFormat.SubjectPublicKeyInfo,
    )
    pin = compute_spki_pin_sha256(spki_der)
    attrs = cert.subject.get_attributes_for_oid(NameOID.COMMON_NAME)
    cn = str(attrs[0].value) if attrs else ""
    return pin, cn


def ensure_tls_identity(
    identity_dir: Path | str,
    *,
    instance_id: str,
    validity_days: int = CERT_VALIDITY_DAYS,
    force_regen: bool = False,
) -> CertificateInfo:
    """加载或生成持久化的 EC P-256 自签证书并计算 ``pinSha256``。

    需要 ``cryptography``；缺失时抛出 :class:`CompanionDependencyError`。
    """
    _require_cryptography()
    import datetime  # noqa: PLC0415
    from cryptography import x509  # noqa: PLC0415
    from cryptography.hazmat.primitives import hashes, serialization  # noqa: PLC0415
    from cryptography.hazmat.primitives.asymmetric import ec  # noqa: PLC0415
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID  # noqa: PLC0415

    base = Path(identity_dir)
    base.mkdir(parents=True, exist_ok=True)
    cert_path = base / "cert.pem"
    key_path = base / "key.pem"
    inst = str(instance_id or "").strip() or uuid.uuid4().hex
    expected_cn = f"BandoriPet-{inst[:8]}"

    if not force_regen and cert_path.is_file() and key_path.is_file():
        try:
            cert = x509.load_pem_x509_certificate(cert_path.read_bytes())
            key = serialization.load_pem_private_key(key_path.read_bytes(), password=None)
            # 确认确为 EC P-256 且未过期
            now_utc = datetime.datetime.now(datetime.timezone.utc)
            not_after = getattr(cert, "not_valid_after_utc", None)
            if not_after is None:
                not_after = cert.not_valid_after.replace(tzinfo=datetime.timezone.utc)
            if isinstance(key, ec.EllipticCurvePrivateKey) and not_after > now_utc:
                pin, cn = _cert_pin_and_cn(cert)
                return CertificateInfo(
                    cert_path=cert_path,
                    key_path=key_path,
                    pin_sha256=pin,
                    instance_id=inst,
                    subject_cn=cn or expected_cn,
                )
            log.warning("[companion.security] 既有 TLS 证书已过期或非 EC 密钥，重新生成")
        except Exception as exc:  # noqa: BLE001
            log.warning("[companion.security] 读取既有 TLS 证书失败，将重新生成：%s", exc)

    private_key = ec.generate_private_key(ec.SECP256R1())
    now_utc = datetime.datetime.now(datetime.timezone.utc)
    subject = issuer = x509.Name([
        x509.NameAttribute(NameOID.COMMON_NAME, expected_cn),
    ])
    builder = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(private_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now_utc - datetime.timedelta(minutes=5))
        .not_valid_after(now_utc + datetime.timedelta(days=max(1, int(validity_days))))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=False,
                crl_sign=False,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(
            x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]),
            critical=False,
        )
    )
    cert = builder.sign(private_key=private_key, algorithm=hashes.SHA256())

    key_pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    cert_pem = cert.public_bytes(serialization.Encoding.PEM)

    _atomic_write_bytes(key_path, key_pem, private=True)
    _atomic_write_bytes(cert_path, cert_pem, private=False)

    pin, cn = _cert_pin_and_cn(cert)
    log.info("[companion.security] 已生成 EC P-256 自签证书 CN=%s pinSha256=%s", cn, pin)
    return CertificateInfo(
        cert_path=cert_path,
        key_path=key_path,
        pin_sha256=pin,
        instance_id=inst,
        subject_cn=cn or expected_cn,
    )


def create_ssl_context(cert_path: Path | str, key_path: Path | str) -> ssl.SSLContext:
    """构造仅允许 TLS 1.2+ 的服务端 ``SSLContext``。"""
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(certfile=str(cert_path), keyfile=str(key_path))
    return ctx


# --------------------------------------------------------------------------- #
# 配对一次性 token（120s 过期 / 仅存 sha256 / 5 次/60s 限速）
# --------------------------------------------------------------------------- #
@dataclass(slots=True)
class PairingTokenRecord:
    """内存中的配对 token 记录：**仅存 sha256 摘要，不存明文 token**。"""

    token_hash: str
    created_at: float
    expires_at: float
    used: bool = False


class PairingTokenManager:
    """一次性配对 token 管理与按来源 IP 的滑动窗口限速。"""

    def __init__(
        self,
        *,
        ttl_s: float = DEFAULT_PAIRING_TTL_S,
        rate_limit_max: int = DEFAULT_RATE_LIMIT_MAX,
        rate_limit_window_s: float = DEFAULT_RATE_LIMIT_WINDOW_S,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.ttl_s = max(1.0, float(ttl_s))
        self.rate_limit_max = max(1, int(rate_limit_max))
        self.rate_limit_window_s = max(1.0, float(rate_limit_window_s))
        self._clock: Callable[[], float] = clock or time.time
        self._lock = threading.Lock()
        self._current: PairingTokenRecord | None = None
        self._attempts: dict[str, deque[float]] = {}

    def issue(
        self,
        *,
        ttl_s: float | None = None,
        now: float | None = None,
    ) -> tuple[str, float]:
        """签发新的一次性配对 token，返回 ``(raw_token, expires_at)``。

        服务端只保留 ``sha256(raw_token)``，同时覆盖旧未用 token。
        """
        ts = float(self._clock() if now is None else now)
        lifetime = self.ttl_s if ttl_s is None else max(1.0, float(ttl_s))
        raw_token = secrets.token_urlsafe(24)
        record = PairingTokenRecord(
            token_hash=sha256_hex(raw_token),
            created_at=ts,
            expires_at=ts + lifetime,
            used=False,
        )
        with self._lock:
            self._current = record
        return raw_token, record.expires_at

    def verify_and_consume(
        self,
        token: str,
        *,
        client_ip: str = "unknown",
        now: float | None = None,
    ) -> tuple[bool, str]:
        """校验并消费一次性配对 token。

        返回 ``(ok, reason)``：
        * ``(True, "ok")``：校验通过并标记为已使用；
        * ``(False, "rate_limited")``：同来源 IP 60s 内超过 5 次尝试；
        * ``(False, "missing_token" | "no_active_token" | "token_used" | "token_expired" | "invalid_token")``。
        """
        ts = float(self._clock() if now is None else now)
        ip_key = str(client_ip or "unknown").strip() or "unknown"
        candidate = str(token or "").strip()

        with self._lock:
            # 1) 滑动窗口限速（5 次 / 60 秒）
            bucket = self._attempts.setdefault(ip_key, deque())
            cutoff = ts - self.rate_limit_window_s
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= self.rate_limit_max:
                return False, "rate_limited"
            bucket.append(ts)

            if not candidate:
                return False, "missing_token"

            record = self._current
            if record is None:
                return False, "no_active_token"

            candidate_hash = sha256_hex(candidate)
            matched = hmac.compare_digest(record.token_hash, candidate_hash)
            if not matched:
                return False, "invalid_token"
            if record.used:
                return False, "token_used"
            if ts >= record.expires_at:
                return False, "token_expired"

            record.used = True
            return True, "ok"

    def active_status(self, *, now: float | None = None) -> dict[str, Any]:
        """只读状态摘要（绝不返回明文 token）。"""
        ts = float(self._clock() if now is None else now)
        with self._lock:
            rec = self._current
            if rec is None:
                return {"has_active": False, "expires_at": 0.0, "used": False, "expired": False}
            expired = ts >= rec.expires_at
            return {
                "has_active": (not rec.used) and (not expired),
                "token_hash_prefix": rec.token_hash[:12],
                "created_at": rec.created_at,
                "expires_at": rec.expires_at,
                "used": rec.used,
                "expired": expired,
            }


# --------------------------------------------------------------------------- #
# 已配对设备凭证存储（X-Bandori-Device + Bearer <credential>）
# --------------------------------------------------------------------------- #
@dataclass(slots=True)
class PairedDevice:
    """已配对手机设备记录（只存 ``credential_hash``）。"""

    device_id: str
    credential_hash: str
    device_name: str = ""
    created_at: float = 0.0
    last_seen_at: float = 0.0
    revoked: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "deviceId": self.device_id,
            "credentialHash": self.credential_hash,
            "deviceName": self.device_name,
            "createdAt": self.created_at,
            "lastSeenAt": self.last_seen_at,
            "revoked": self.revoked,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "PairedDevice":
        return cls(
            device_id=str(data.get("deviceId") or ""),
            credential_hash=str(data.get("credentialHash") or ""),
            device_name=str(data.get("deviceName") or ""),
            created_at=float(data.get("createdAt") or 0.0),
            last_seen_at=float(data.get("lastSeenAt") or 0.0),
            revoked=bool(data.get("revoked", False)),
        )


class DeviceCredentialStore:
    """持久化设备凭证表：支持注册、单设备淘汰、Bearer 校验、吊销。"""

    def __init__(
        self,
        path: Path | str | None = None,
        *,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.path = Path(path) if path is not None else None
        self._clock: Callable[[], float] = clock or time.time
        self._lock = threading.RLock()
        self._devices: dict[str, PairedDevice] = {}
        if self.path is not None:
            self.load()

    def load(self) -> None:
        if self.path is None or not self.path.is_file():
            return
        with self._lock:
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
            except Exception as exc:  # noqa: BLE001
                log.warning("[companion.security] 读取设备凭证失败，按空表处理：%s", exc)
                self._devices = {}
                return
            items = raw.get("devices") if isinstance(raw, dict) else raw
            loaded: dict[str, PairedDevice] = {}
            if isinstance(items, list):
                for item in items:
                    if not isinstance(item, dict):
                        continue
                    dev = PairedDevice.from_dict(item)
                    if dev.device_id and dev.credential_hash:
                        loaded[dev.device_id] = dev
            self._devices = loaded

    def save(self) -> None:
        if self.path is None:
            return
        with self._lock:
            payload = {
                "v": 1,
                "devices": [dev.to_dict() for dev in self._devices.values()],
            }
            _atomic_write_json(self.path, payload)

    def register_device(
        self,
        *,
        device_id: str | None = None,
        device_name: str = "",
        max_devices: int = 1,
        now: float | None = None,
    ) -> tuple[PairedDevice, str, list[str]]:
        """注册新配对设备，返回 ``(device, raw_credential, evicted_ids)``。"""
        ts = float(self._clock() if now is None else now)
        dev_id = str(device_id or "").strip()
        if not dev_id or len(dev_id) > 128:
            dev_id = uuid.uuid4().hex
        raw_credential = secrets.token_urlsafe(32)
        cred_hash = sha256_hex(raw_credential)

        evicted: list[str] = []
        with self._lock:
            cap = max(1, int(max_devices))
            active_others = [
                d for d in self._devices.values()
                if not d.revoked and d.device_id != dev_id
            ]
            if len(active_others) >= cap:
                # 淘汰最早配对的旧设备（v1 默认 max_devices=1）
                active_others.sort(key=lambda d: (d.last_seen_at or d.created_at, d.device_id))
                need_drop = len(active_others) - cap + 1
                for old in active_others[:need_drop]:
                    old.revoked = True
                    evicted.append(old.device_id)

            device = PairedDevice(
                device_id=dev_id,
                credential_hash=cred_hash,
                device_name=str(device_name or "").strip()[:120],
                created_at=ts,
                last_seen_at=ts,
                revoked=False,
            )
            self._devices[dev_id] = device
            self.save()
        return device, raw_credential, evicted

    def authenticate(
        self,
        device_id: str | None,
        auth_header: str | None,
        *,
        now: float | None = None,
    ) -> tuple[bool, str]:
        """校验 ``X-Bandori-Device`` 与 ``Authorization: Bearer <credential>``。"""
        dev_id = str(device_id or "").strip()
        if not dev_id:
            return False, "missing_device_id"
        token = parse_bearer_token(auth_header)
        if not token:
            return False, "missing_bearer"
        ts = float(self._clock() if now is None else now)

        with self._lock:
            device = self._devices.get(dev_id)
            if device is None:
                return False, "unknown_device"
            if device.revoked:
                return False, "device_revoked"
            if not hmac.compare_digest(device.credential_hash, sha256_hex(token)):
                return False, "invalid_credential"
            device.last_seen_at = ts
            self.save()
            return True, "ok"

    def revoke(self, device_id: str) -> bool:
        """吊销指定设备凭证；存在且未吊销则返回 ``True``。"""
        dev_id = str(device_id or "").strip()
        if not dev_id:
            return False
        with self._lock:
            device = self._devices.get(dev_id)
            if device is None or device.revoked:
                return False
            device.revoked = True
            self.save()
            return True

    def list_devices(self, *, include_revoked: bool = False) -> list[dict[str, Any]]:
        """返回已配对设备摘要（不含 credentialHash 明文/全量敏感字段）。"""
        with self._lock:
            out: list[dict[str, Any]] = []
            for dev in self._devices.values():
                if not include_revoked and dev.revoked:
                    continue
                out.append({
                    "deviceId": dev.device_id,
                    "deviceName": dev.device_name,
                    "createdAt": dev.created_at,
                    "lastSeenAt": dev.last_seen_at,
                    "revoked": dev.revoked,
                })
            return out


# --------------------------------------------------------------------------- #
# 安全管理器：聚合实例 ID + TLS 证书 + token + 设备凭证
# --------------------------------------------------------------------------- #
class CompanionSecurityManager:
    """统一管理 companion 服务端安全状态（证书、配对 token、设备凭证）。"""

    def __init__(
        self,
        identity_dir: Path | str | None = None,
        *,
        device_name: str = "MashiroPet Desktop",
        pairing_ttl_s: float = DEFAULT_PAIRING_TTL_S,
        max_devices: int = 1,
        clock: Callable[[], float] | None = None,
    ) -> None:
        if identity_dir is None:
            from shared.paths import app_root  # noqa: PLC0415

            base = app_root() / "_data" / "companion"
        else:
            base = Path(identity_dir)
        self.identity_dir = base
        self.device_name = str(device_name or "MashiroPet Desktop").strip()
        self.max_devices = max(1, int(max_devices))
        self._clock: Callable[[], float] = clock or time.time

        self.identity_dir.mkdir(parents=True, exist_ok=True)
        self.instance_id = self._load_or_create_instance_id()
        self.tokens = PairingTokenManager(ttl_s=pairing_ttl_s, clock=self._clock)
        self.devices = DeviceCredentialStore(self.identity_dir / "devices.json", clock=self._clock)
        self._cert_info: CertificateInfo | None = None

    def _load_or_create_instance_id(self) -> str:
        meta_path = self.identity_dir / "identity.json"
        if meta_path.is_file():
            with contextlib.suppress(Exception):
                raw = json.loads(meta_path.read_text(encoding="utf-8"))
                inst = str((raw or {}).get("instanceId") or "").strip()
                if inst:
                    return inst
        inst = uuid.uuid4().hex
        _atomic_write_json(meta_path, {
            "v": 1,
            "instanceId": inst,
            "name": self.device_name,
            "createdAt": int(self._clock()),
        })
        return inst

    def ensure_certificate(self, *, force_regen: bool = False) -> CertificateInfo:
        """确保 EC P-256 自签证书就绪（需要 ``cryptography``）。"""
        if self._cert_info is None or force_regen:
            self._cert_info = ensure_tls_identity(
                self.identity_dir,
                instance_id=self.instance_id,
                force_regen=force_regen,
            )
        return self._cert_info

    def create_ssl_context(self) -> ssl.SSLContext:
        """构建服务端 TLS 上下文（需要 ``cryptography``）。"""
        info = self.ensure_certificate()
        return create_ssl_context(info.cert_path, info.key_path)

    def issue_pairing_token(
        self,
        *,
        ttl_s: float | None = None,
        now: float | None = None,
    ) -> tuple[str, float]:
        return self.tokens.issue(ttl_s=ttl_s, now=now)

    def complete_pairing(
        self,
        token: str,
        *,
        client_ip: str = "unknown",
        device_id: str | None = None,
        device_name: str = "",
        now: float | None = None,
    ) -> tuple[bool, str, dict[str, Any]]:
        """消费一次性配对 token 并签发设备 credential。"""
        ok, reason = self.tokens.verify_and_consume(token, client_ip=client_ip, now=now)
        if not ok:
            return False, reason, {}
        device, raw_credential, evicted = self.devices.register_device(
            device_id=device_id,
            device_name=device_name,
            max_devices=self.max_devices,
            now=now,
        )
        return True, "ok", {
            "deviceId": device.device_id,
            "credential": raw_credential,
            "deviceName": device.device_name,
            "evictedDeviceIds": evicted,
        }

    def authenticate_headers(
        self,
        headers: dict[str, str] | Any,
        *,
        now: float | None = None,
    ) -> tuple[bool, str, str]:
        """从 HTTP/WS 请求头验证已配对设备。返回 ``(ok, reason, device_id)``。"""
        device_id = ""
        auth_header = ""
        if headers:
            for k, v in headers.items():
                lk = str(k or "").strip().lower()
                if lk == "x-bandori-device":
                    device_id = str(v or "").strip()
                elif lk == "authorization":
                    auth_header = str(v or "").strip()
        ok, reason = self.devices.authenticate(device_id, auth_header, now=now)
        return ok, reason, device_id
