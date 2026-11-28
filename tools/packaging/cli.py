# -*- coding: utf-8 -*-
"""``tools/pack.py`` 的 argparse 实现（V1：模型包/语音包；V2：便携版预检）。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Sequence

from . import __version__
from . import models, portable, voices
from .jsonio import PackageError, human_bytes
from .report import VerifyReport


def _say(message: str) -> None:
    print(message, flush=True)


def _configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except (OSError, ValueError):                  # pragma: no cover - 非标准流
            pass


def _dump(data: Any) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2), flush=True)


def _emit_report(report: VerifyReport, *, as_json: bool) -> int:
    if as_json:
        _dump(report.as_dict())
    else:
        _say(report.summary())
        for message in report.warnings:
            _say(f"  [warn] {message}")
        for message in report.errors:
            _say(f"  [error] {message}")
    return 0 if (report.ok and not report.errors) else 1


# --------------------------------------------------------------------------- #
# model
# --------------------------------------------------------------------------- #
def _cmd_model_build(args: argparse.Namespace) -> int:
    result = models.build_model_package(
        args.src,
        args.out,
        character=args.character,
        package_id=args.id,
        version=args.version,
        display_name=args.display_name,
        only=args.only,
        formats=args.format,
        license_name=args.license_name,
        license_note=args.license_note,
        license_url=args.license_url,
        notes=args.notes,
        min_app_version=args.min_app_version,
        created_at=args.created_at,
        source_date_epoch=args.source_date_epoch,
        compresslevel=args.compresslevel,
        self_check=not args.no_self_check,
        log=None if args.json else _say,
    )
    if args.json:
        _dump(result)
        return 0
    _say(f"[build] 模型包已生成：{result['manifest']['id']} v{result['manifest']['version']}")
    for output in result["outputs"]:
        _say(f"  - {output}（{human_bytes(Path(output).stat().st_size)}）")
    _say(f"  - 清单旁注：{result['sidecar']}")
    for warning in result["warnings"]:
        _say(f"  [warn] {warning}")
    return 0


def _cmd_model_verify(args: argparse.Namespace) -> int:
    if not Path(args.package).is_file():
        raise PackageError(f"包文件不存在：{args.package}")
    return _emit_report(
        models.verify_model_package(args.package, deep=not args.no_deep), as_json=args.json
    )


def _cmd_model_install(args: argparse.Namespace) -> int:
    result = models.install_model_package(
        args.package,
        args.dest,
        force=args.force,
        dry_run=args.dry_run,
        verify=not args.no_verify,
        keep_old=args.keep_old,
        log=None if args.json else _say,
    )
    if args.json:
        _dump(result)
        return 0
    if result.get("dry_run"):
        _say(f"[install] dry-run：将安装到 {result['target']}")
        for line in result.get("plan", []):
            _say(f"  - {line}")
        return 0
    _say(f"[install] 完成：{result['character']} → {result['target']}")
    for warning in result.get("warnings", []):
        _say(f"  [warn] {warning}")
    candidates = result.get("runtime_candidates") or {}
    if candidates:
        _say(f"  [check] 运行时能找到 {len(candidates)} 套服装的模型清单")
    return 0


# --------------------------------------------------------------------------- #
# voice
# --------------------------------------------------------------------------- #
def _cmd_voice_build(args: argparse.Namespace) -> int:
    result = voices.build_voice_package(
        args.from_voices,
        args.out,
        voice_id=args.voice_id,
        package_id=args.id,
        version=args.version,
        app_root=args.app_root,
        include_weights=args.include_weights,
        include_candidates=not args.no_candidates,
        license_name=args.license_name,
        license_note=args.license_note,
        license_url=args.license_url,
        notes=args.notes,
        label=args.label,
        created_at=args.created_at,
        source_date_epoch=args.source_date_epoch,
        self_check=not args.no_self_check,
        log=None if args.json else _say,
    )
    if args.json:
        _dump(result)
        return 0
    manifest = result["manifest"]
    _say(f"[build] 语音包已生成：{manifest['id']} v{manifest['version']}")
    for output in result["outputs"]:
        _say(f"  - {output}（{human_bytes(Path(output).stat().st_size)}）")
    for warning in result["warnings"]:
        _say(f"  [warn] {warning}")
    return 0


def _cmd_voice_verify(args: argparse.Namespace) -> int:
    if not Path(args.package).is_file():
        raise PackageError(f"包文件不存在：{args.package}")
    return _emit_report(
        voices.verify_voice_package(args.package, deep=not args.no_deep), as_json=args.json
    )


def _cmd_voice_install(args: argparse.Namespace) -> int:
    result = voices.install_voice_package(
        args.package,
        app_root=args.app_root,
        voices_file=args.voices_file,
        force=args.force,
        set_default=args.set_default,
        dry_run=args.dry_run,
        verify=not args.no_verify,
        log=None if args.json else _say,
    )
    if args.json:
        _dump(result)
        return 0
    if result.get("dry_run"):
        _say(f"[install] dry-run：音色 {result['voice_id']!r}")
        for line in result.get("plan", []):
            _say(f"  - {line}")
        return 0
    _say(f"[install] 完成：音色 {result['voice_id']!r} → {result['voices_file']}")
    if result.get("backup"):
        _say(f"  [backup] {result['backup']}")
    for warning in result.get("warnings", []):
        _say(f"  [warn] {warning}")
    for error in result.get("audit_errors", []):
        _say(f"  [error] {error}")
    return 0 if not result.get("audit_errors") else 1


def _cmd_voice_audit(args: argparse.Namespace) -> int:
    return _emit_report(
        voices.audit_installed_voice(
            args.app_root, voices_file=args.voices_file, voice_id=args.voice_id
        ),
        as_json=args.json,
    )


# --------------------------------------------------------------------------- #
# portable（V2 可选）
# --------------------------------------------------------------------------- #
def _cmd_portable_check(args: argparse.Namespace) -> int:
    result = portable.portable_check(args.root)
    if args.json:
        _dump(result)
    else:
        _say(f"[portable] 预检：{'通过（无 fail）' if result['ok'] else '有失败项'}")
        for item in result["checks"]:
            mark = {"ok": "OK ", "warn": "WARN", "fail": "FAIL"}[item["status"]]
            _say(f"  [{mark}] {item['name']}: {item['detail']}")
        for blocker in result["blockers"]:
            _say(f"  [BLOCK] {blocker['id']}（{blocker['file']}）：{blocker['detail']}")
        for note in result["notes"]:
            _say(f"  [note] {note}")
        _say("[portable] 代码侧冻结支持已实现；下一步见 portable plan")
    return 0


def _cmd_portable_plan(args: argparse.Namespace) -> int:
    print(portable.portable_plan(args.root), end="", flush=True)
    return 0


def _cmd_portable_spec(args: argparse.Namespace) -> int:
    from .jsonio import write_bytes_atomic

    path = Path(args.out)
    if path.exists() and not args.force:
        raise PackageError(f"spec 已存在：{path}（覆盖请加 --force）")
    write_bytes_atomic(path, portable.portable_spec_text(args.root).encode("utf-8"))
    _say(f"[portable] 已生成 spec：{path}")
    _say("  下一步：.venv\\Scripts\\pyinstaller.exe --noconfirm --clean --distpath dist\\portable packaging\\MashiroPet.spec")
    _say("          powershell -NoProfile -ExecutionPolicy Bypass -File .\\packaging\\stage_portable.ps1 -Version 1.0.0")
    return 0


# --------------------------------------------------------------------------- #
# parser
# --------------------------------------------------------------------------- #
def _add_license_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--license-name", default="personal-fan-use-only")
    parser.add_argument("--license-url", default="")
    parser.add_argument("--license-note", default=None)


def _add_version_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--id", default=None, help="包 id（默认 <character>-models / <voice>-voice）")
    parser.add_argument("--version", default="1.0.0", help="包版本（semver，默认 1.0.0）")
    parser.add_argument("--notes", default=None)
    parser.add_argument("--created-at", default=None, help="覆盖清单 created_at（UTC）")
    parser.add_argument(
        "--source-date-epoch",
        type=int,
        default=None,
        help="可复现构建：用 epoch 秒生成 created_at",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pack.py",
        description=f"MashiroPet 打包工具 v{__version__}（模型包 / 语音包 / 便携版预检）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "示例：\n"
            "  python tools/pack.py model build --src resources/models_patched/mashiro --format both\n"
            "  python tools/pack.py model verify dist/mashiro-models-1.0.0.modelpkg.zip\n"
            "  python tools/pack.py model install dist/mashiro-models-1.0.0.modelpkg.zst "
            "--dest resources/models_patched\n"
            "  python tools/pack.py voice build --voice-id mashiro\n"
            "  python tools/pack.py voice install dist/mashiro-voice-1.0.0.voicepkg.zip\n"
            "  python tools/pack.py portable check\n"
        ),
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="group", required=True, metavar="{model,voice,portable}")

    model = sub.add_parser("model", help="模型包 build / verify / install")
    model_sub = model.add_subparsers(dest="command", required=True)

    build = model_sub.add_parser("build", help="从模型目录构建模型包")
    build.add_argument("--src", required=True, help="<models_dir>/<character>/ 目录")
    build.add_argument("--out", default="dist", help="输出目录（默认 dist/）")
    build.add_argument("--character", default=None, help="运行角色名（默认取源目录名）")
    build.add_argument("--display-name", default=None)
    build.add_argument("--only", nargs="+", default=None, help="只打包这些服装（空格分隔）")
    build.add_argument("--format", choices=("zip", "zst", "both"), default="zip")
    build.add_argument("--min-app-version", default=None)
    build.add_argument("--compresslevel", type=int, default=6)
    build.add_argument("--no-self-check", action="store_true", help="构建后不立刻 verify")
    build.add_argument("--json", action="store_true")
    _add_version_args(build)
    _add_license_args(build)
    build.set_defaults(func=_cmd_model_build)

    verify = model_sub.add_parser("verify", help="校验模型包")
    verify.add_argument("package")
    verify.add_argument("--no-deep", action="store_true", help="跳过模型引用深检（只查哈希）")
    verify.add_argument("--json", action="store_true")
    verify.set_defaults(func=_cmd_model_verify)

    install = model_sub.add_parser("install", help="安装模型包到 models_dir")
    install.add_argument("package")
    install.add_argument("--dest", required=True, help="models_dir（例如 resources/models_patched）")
    install.add_argument("--force", action="store_true")
    install.add_argument("--dry-run", action="store_true")
    install.add_argument("--no-verify", action="store_true", help="跳过安装前校验（不推荐）")
    install.add_argument("--keep-old", action="store_true", help="保留被覆盖的旧目录/.zst")
    install.add_argument("--json", action="store_true")
    install.set_defaults(func=_cmd_model_install)

    voice = sub.add_parser("voice", help="语音包 build / verify / install / audit")
    voice_sub = voice.add_subparsers(dest="command", required=True)

    vbuild = voice_sub.add_parser("build", help="从 voices.json 的一个音色构建语音包")
    vbuild.add_argument("--from-voices", default="resources/tts/voices.json")
    vbuild.add_argument("--out", default="dist")
    vbuild.add_argument("--voice-id", default=None)
    vbuild.add_argument("--app-root", default=None, help="项目根（默认本仓库根）")
    vbuild.add_argument("--include-weights", action="store_true", help="把 GPT/SoVITS 权重打进包（大）")
    vbuild.add_argument("--no-candidates", action="store_true", help="不打包候选参考音频")
    vbuild.add_argument("--label", default=None, help="覆盖音色显示名")
    vbuild.add_argument("--no-self-check", action="store_true")
    vbuild.add_argument("--json", action="store_true")
    _add_version_args(vbuild)
    _add_license_args(vbuild)
    vbuild.set_defaults(func=_cmd_voice_build)

    vverify = voice_sub.add_parser("verify", help="校验语音包")
    vverify.add_argument("package")
    vverify.add_argument("--no-deep", action="store_true", help="跳过音频扩展名/文件头检查")
    vverify.add_argument("--json", action="store_true")
    vverify.set_defaults(func=_cmd_voice_verify)

    vinstall = voice_sub.add_parser("install", help="安装语音包并合并 voices.json")
    vinstall.add_argument("package")
    vinstall.add_argument("--app-root", default=None)
    vinstall.add_argument("--voices-file", default=None)
    vinstall.add_argument("--force", action="store_true", help="覆盖已有音色条目")
    vinstall.add_argument("--set-default", action="store_true", help="把 default_voice 设为该音色")
    vinstall.add_argument("--dry-run", action="store_true")
    vinstall.add_argument("--no-verify", action="store_true")
    vinstall.add_argument("--json", action="store_true")
    vinstall.set_defaults(func=_cmd_voice_install)

    vaudit = voice_sub.add_parser("audit", help="检查已安装音色的文件是否齐全")
    vaudit.add_argument("--app-root", default=None)
    vaudit.add_argument("--voices-file", default=None)
    vaudit.add_argument("--voice-id", default=None)
    vaudit.add_argument("--json", action="store_true")
    vaudit.set_defaults(func=_cmd_voice_audit)

    portable_parser = sub.add_parser("portable", help="V2 便携版：预检 / 计划 / spec 草稿")
    portable_sub = portable_parser.add_subparsers(dest="command", required=True)
    pcheck = portable_sub.add_parser("check", help="构建预检（不写文件）")
    pcheck.add_argument("--root", default=None)
    pcheck.add_argument("--json", action="store_true")
    pcheck.set_defaults(func=_cmd_portable_check)
    pplan = portable_sub.add_parser("plan", help="打印构建计划")
    pplan.add_argument("--root", default=None)
    pplan.set_defaults(func=_cmd_portable_plan)
    pspec = portable_sub.add_parser("spec", help="生成 PyInstaller spec 草稿")
    pspec.add_argument("--out", default="packaging/MashiroPet.spec")
    pspec.add_argument("--root", default=None)
    pspec.add_argument("--force", action="store_true")
    pspec.set_defaults(func=_cmd_portable_spec)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    _configure_stdio()
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    try:
        return int(args.func(args))
    except PackageError as exc:
        print(f"[pack] ERROR: {exc}", file=sys.stderr, flush=True)
        return 2
    except KeyboardInterrupt:                          # pragma: no cover
        print("[pack] interrupted", file=sys.stderr, flush=True)
        return 130


if __name__ == "__main__":                             # pragma: no cover
    raise SystemExit(main())
