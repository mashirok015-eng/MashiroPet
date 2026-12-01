"""S2 载体：不依赖 GUI 的部分（动作名归一化 + 契约 v2 消息构造）。

跑法::

    cd app
    ..\\.venv\\Scripts\\python.exe tests/test_render_s2.py

设计原则：**这个文件必须在没有 PySide6 / PyOpenGL / lupa 的环境里也能跑绿**，
因为 GUI 依赖装齐之前，这里是我唯一能自证的部分。所以它只碰
``pet/naming.py`` + ``shared/contracts.py`` + ``shared/paths.py``（都是纯标准库）。
"""

from __future__ import annotations

import sys
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))


def _force_utf8_stdio() -> None:
    """中文输出在 cp936 控制台/被管道捕获时会变乱码；统一按 UTF-8 写出（贴日志用）。"""
    import sys as _sys

    for stream in (_sys.stdout, _sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:                              # noqa: BLE001
            pass


_force_utf8_stdio()

from pet.naming import (                              # noqa: E402
    build_motion_groups,
    is_expression_name,
    is_idle_motion,
    normalize_motion_group,
)
from shared import paths                              # noqa: E402
from shared.config import ConfigManager               # noqa: E402
from shared.contracts import PROTOCOL_VERSION, Msg, pet_ready, validate   # noqa: E402

FAILS: list[str] = []


def check(label: str, got, want) -> None:
    if got == want:
        return
    FAILS.append(f"{label}: got {got!r}, want {want!r}")


# --------------------------------------------------------------------------- #
# 1. 契约 §2.6 的示例逐字对照（改这里 = 改契约，须先改 contracts.md）
# --------------------------------------------------------------------------- #
def test_contract_examples() -> None:
    check("smile01", normalize_motion_group("smile01"), "smile")
    check("smile02", normalize_motion_group("smile02"), "smile")
    check("angry01", normalize_motion_group("angry01"), "angry")
    for suffix in ("_C", "_L", "_R"):
        check(f"mtn_smile01{suffix}", normalize_motion_group(f"mtn_smile01{suffix}"), "smile")
    check("nf_left", normalize_motion_group("nf_left"), "nf")
    check("nf_right", normalize_motion_group("nf_right"), "nf")
    # 方向变体 + 尾数字（Cubism 2.1 真实存在：nf_left01 / nnf_right01）
    check("nf_left01", normalize_motion_group("nf_left01"), "nf")
    check("nnf_right01", normalize_motion_group("nnf_right01"), "nnf")
    # 表情不算动作
    check("exp_smile01", normalize_motion_group("exp_smile01"), "")
    check("mashiro_smile01.exp", normalize_motion_group("mashiro_smile01.exp"), "")
    # 退化输入（不会出现在真模型里，只保证不炸）
    check("empty", normalize_motion_group(""), "")
    check("none", normalize_motion_group(None), "")
    check("mtn_ 只剩前缀", normalize_motion_group("mtn_"), "mtn")


def test_is_expression_name() -> None:
    check("exp_ prefix", is_expression_name("exp_idle01"), True)
    check(".exp suffix", is_expression_name("mashiro_smile01.exp"), True)
    check("motion", is_expression_name("smile01"), False)
    check("mtn motion", is_expression_name("mtn_smile01_C"), False)


def test_is_idle_motion() -> None:
    for name in ("idle01", "mtn_idle01_C", "mashiro_idle01", "sys-idle-02"):
        check(f"idle {name}", is_idle_motion(name), True)
    for name in ("smile01", "mtn_angry01_C", ""):
        check(f"not idle {name}", is_idle_motion(name), False)


# --------------------------------------------------------------------------- #
# 2. 真模型回归（不渲染，只读 model.json / *.model3.json）
# --------------------------------------------------------------------------- #
def _manifest(character: str, costume: str, *, optional: bool = False) -> dict:
    """按 **config.json** 里的 `models.models_dir` 找清单（D-009：换模型只该改配置）。

    ``optional=True`` 时（例如 mana/moc3 资产不在本仓库）缺失只打印 SKIP，不记 FAIL。
    """
    cfg = ConfigManager()
    models_dir = str(cfg.get("models.models_dir", "resources/models"))
    cands = paths.model_candidates(character, costume, models_dir)
    if not cands:
        if optional:
            print(f"     SKIP 可选资产缺失: {models_dir}/{character}/{costume}")
        else:
            FAILS.append(f"manifest 缺失: {models_dir}/{character}/{costume}")
        return {}
    return paths.parse_model_manifest(cands[0])


def _active_model() -> tuple[str, str]:
    cfg = ConfigManager()
    return (str(cfg.get("models.active_character", "mashiro")),
            str(cfg.get("models.active_costume", "casual_winter-2023")))


def _models_dir() -> str:
    cfg = ConfigManager()
    return str(cfg.get("models.models_dir", "resources/models"))


def _assert_groups_are_lossless(label: str, motion_names: list[str]) -> dict[str, list[str]]:
    groups = build_motion_groups(motion_names)
    placed = [name for names in groups.values() for name in names]
    check(f"{label} 无重名重复入组", len(placed), len(set(placed)))
    check(f"{label} 未丢动作", set(placed), set(motion_names))
    for group, names in groups.items():
        if not group:
            FAILS.append(f"{label} 出现空组名")
        if group != group.lower():
            FAILS.append(f"{label} 组名未小写: {group!r}")
        if group.startswith("mtn_") or group.endswith(("_c", "_l", "_r")):
            FAILS.append(f"{label} 组名残留前后缀: {group!r}")
        if group[:1].isdigit():
            FAILS.append(f"{label} 组名以数字开头: {group!r}")
        if not names:
            FAILS.append(f"{label} 组 {group!r} 是空列表")
    return groups


def test_moc_active_model() -> None:
    """正文模型（D-009：`mashiro` / `casual_winter-2023`，**33 动作** / 14 组 / 11 表情）。

    数字写死在这里是**故意的**：模型换了而测试没改，就该红（D-009 的原话「数字对不上就是没换模型」）。
    task-37 起用户可在运行期换装并持久化 `models.active_costume` —— 这里**固定校验基准服装**
    `casual_winter-2023`（回归参照），config 里的当前服装只做「是合法服装」的弱校验。
    """
    character, configured = _active_model()
    check("config 里的角色", character, "mashiro")
    from pet.modelinfo import list_costumes

    check("config 里的服装是合法服装（运行期可能已被用户切走）",
          configured in list_costumes(character, _models_dir()), True)
    costume = "casual_winter-2023"

    manifest = _manifest(character, costume)
    if not manifest:
        return
    check(f"{costume} format", manifest["format"], "moc")
    motions = manifest["motion_names"]
    check(f"{costume} motion 数", len(motions), 33)
    check(f"{costume} expression 数", len(manifest["expression_names"]), 11)

    groups = _assert_groups_are_lossless(character, motions)
    check(f"{costume} 组数", len(groups), 14)
    check(f"{costume} smile 组", sorted(groups.get("smile", [])), ["smile01", "smile02", "smile03"])
    # 方向变体必须并进主组（契约 §2.6）
    check(
        f"{costume} nf 组",
        sorted(groups.get("nf", [])),
        ["nf01", "nf02", "nf03", "nf04", "nf05", "nf_left01", "nf_right01"],
    )
    check(f"{costume} uziuzi 组数", len(groups.get("uziuzi", [])), 4)
    # 这套衣服**没有** sys-urafes-KM-*（那 4 个动作就是 37→33 的差）
    check(f"{costume} 没有 sys-urafes-km 组", "sys-urafes-km" in groups, False)
    # 表情不许混进动作组
    for expr in manifest["expression_names"]:
        if is_expression_name(expr) and expr in {n for names in groups.values() for n in names}:
            FAILS.append(f"表情 {expr!r} 混进了动作组")


def test_换装不改规则() -> None:
    """D-009 第 2 条：换模型**只该改数字，不该改规则**。

    做法：把两套衣服都跑一遍归一化，断言 ① 共有动作的归属完全一致
    ② 两套的动作差集正好是 `sys-urafes-KM-*` 那 4 个 ③ 组名集合的差异只来自这 4 个动作。
    （task-37 起不读 config 当前服装 —— 用户运行期换装会改它，这里固定基准两套。）
    """
    character, _configured = _active_model()
    active_costume = "casual_winter-2023"
    other_costume = "casual-2023"

    active = _manifest(character, active_costume)
    other = _manifest(character, other_costume)
    if not active or not other:
        return
    check("两套衣服动作数差 4", len(other["motion_names"]) - len(active["motion_names"]), 4)

    active_names = set(active["motion_names"])
    other_names = set(other["motion_names"])
    extra = sorted(other_names - active_names)
    check("多出来的正好是 sys-urafes-KM-005..008", extra,
          ["sys-urafes-KM-005", "sys-urafes-KM-006", "sys-urafes-KM-007", "sys-urafes-KM-008"])

    groups_active = build_motion_groups(active["motion_names"])
    groups_other = build_motion_groups(other["motion_names"])

    def group_of(groups: dict[str, list[str]], name: str) -> str:
        for group, members in groups.items():
            if name in members:
                return group
        return ""

    # ① 共有动作：两套衣服必须归到同一个组（规则与服装无关）
    for name in sorted(active_names & other_names):
        check(f"{name} 跨服装归到同一组",
              group_of(groups_active, name), group_of(groups_other, name))

    # ② 多出来的 4 个动作必须归进 sys-urafes-km
    for extra_name in extra:
        check(f"{extra_name} 归到 sys-urafes-km",
              normalize_motion_group(extra_name), "sys-urafes-km")

    # ③ 去掉那 4 个动作的贡献后，两套的组集合与成员应当完全一致
    other_without = build_motion_groups([n for n in other["motion_names"] if n not in extra])
    check("去掉差异后组集合一致", set(other_without), set(groups_active))
    for group in set(groups_active) & set(other_without):
        check(f"组 {group} 成员一致", other_without[group], groups_active[group])


def test_moc3_model_mana() -> None:
    manifest = _manifest("mana", "casual_spring_01", optional=True)
    if not manifest:
        return
    check("mana format", manifest["format"], "moc3")
    motions = manifest["motion_names"]
    if len(motions) < 1:
        FAILS.append("mana 没有动作")
        return

    groups = _assert_groups_are_lossless("mana", motions)
    # moc3 的 mtn_ / _C/_L/_R 必须被剥干净
    check("mana 出现 smile 组", "smile" in groups, True)
    check("mana 出现 angry 组", "angry" in groups, True)
    for name in groups.get("smile", []):
        check(f"mana smile 成员合法: {name}", name.startswith("mtn_smile"), True)
    # 表情（exp_*）一个都不许进组
    for name in motions:
        check(f"mana 动作名不是表情: {name}", is_expression_name(name), False)


# --------------------------------------------------------------------------- #
# 3. pet.ready 真的能按契约 v2 构造并通过 validate()
# --------------------------------------------------------------------------- #
def test_pet_ready_message() -> None:
    character, costume = _active_model()
    manifest = _manifest(character, costume)
    if not manifest:
        return
    groups = build_motion_groups(manifest["motion_names"])
    env = pet_ready(
        character=character,
        model_path=f"{costume}/model.json",
        model_format=manifest["format"],
        motion_names=manifest["motion_names"],
        expression_names=manifest["expression_names"],
        hit_areas=manifest["hit_areas"],
        motion_groups=groups,
    )
    check("ready.type", env.type, Msg.PET_READY)
    check("ready.v", env.v, PROTOCOL_VERSION)
    check("ready 带 motion_groups", "motion_groups" in env.payload, True)
    check("ready validate", validate(env), [])
    # 序列化 → 反序列化 往返（这是 host 侧真正看到的东西）
    line = env.to_line()
    back = type(env).from_line(line)
    check("ready roundtrip groups", back.payload["motion_groups"], env.payload["motion_groups"])
    check("ready roundtrip validate", validate(back), [])


def main() -> int:
    test_contract_examples()
    test_is_expression_name()
    test_is_idle_motion()
    test_moc_active_model()
    test_换装不改规则()
    test_moc3_model_mana()
    test_pet_ready_message()

    character, costume = _active_model()
    print(f"PROTOCOL_VERSION = {PROTOCOL_VERSION}")
    print(f"激活模型 = {character}/{costume}（来自 config.json）")
    if FAILS:
        print(f"\nFAIL ({len(FAILS)}):")
        for item in FAILS:
            print("  -", item)
        return 1
    print("render_s2 self-check: ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
