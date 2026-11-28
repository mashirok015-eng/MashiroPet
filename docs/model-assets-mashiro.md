# 模型资产清单 · 仓田真白 casual_winter-2023（供用户核对表现）

> 生成时刻：2026-11-17 21:20（首脑）。机器只读解析，**视觉表现/覆盖关系需要用户补**。
> 路径：`D:\mashiro dsh\dig\models\mashiro\casual_winter-2023\data\`
> 说明：`face参数` 非空 = 这个动作**会动脸部参数** → 大概率覆盖/干扰表情文件。

## A. 表情 `.exp.json`（11 个）

| # | 表情文件 | 机器读取到的改动 | 视觉表现（请用户填） | 可用/禁用 | 适合情绪（请用户填） |
|---|---|---|---|---|---|
| 1 | **angry01.exp** | EYE_L_OPEN×0.76；EYE_L_SMILE=1；EYE_R_OPEN×0.76；EYE_R_SMILE=1；EYELID=-1；EYE_FORM=-0.15；BROW_L_Y=-0.84；BROW_R_Y=-0.84；BROW_L_ANGLE=-0.67；BROW_R_ANGLE=-0.67；BROW_L_FORM=-1；BROW_R_FORM=-1 |  | ✅/❌ |  |
| 2 | **cry01.exp** | EYE_L_OPEN×0.75；EYE_R_OPEN×0.75；TEAR=0.5；BROW_L_Y=-0.51；BROW_R_Y=-0.51；BROW_L_FORM=-1；BROW_R_FORM=-1；MOUTH_FORM_01=-0.5 |  | ✅/❌ |  |
| 3 | **default.exp** | （空） |  | ✅/❌ |  |
| 4 | **idle01.exp** | （空） |  | ✅/❌ |  |
| 5 | **kime01.exp** | EYE_L_OPEN×0.96；EYE_L_SMILE=1；EYE_R_OPEN×0.96；EYE_R_SMILE=1；EYELID=-0.22；BROW_L_ANGLE=-0.58；BROW_R_ANGLE=-0.55；BROW_L_FORM=0.13；BROW_R_FORM=0.13；MOUTH_FORM_01=-1；MOUTH_SCALE=-0.35 |  | ✅/❌ |  |
| 6 | **sad01.exp** | EYE_L_OPEN×0.75；EYE_R_OPEN×0.75；BROW_L_Y=-0.59；BROW_R_Y=-0.61；BROW_L_X=-0.5；BROW_L_ANGLE=-0.09；MOUTH_FORM_01=-0.5 |  | ✅/❌ |  |
| 7 | **serious01.exp** | EYELID=-0.14；BROW_L_Y=-0.07；BROW_R_Y=-0.05；BROW_L_X=-0.12；BROW_R_X=-0.13；BROW_L_ANGLE=-0.44；BROW_R_ANGLE=-0.44；BROW_L_FORM=0.1；BROW_R_FORM=0.1；MOUTH_FORM_01=-1 |  | ✅/❌ |  |
| 8 | **smile01.exp** | EYE_L_OPEN×0.75；EYE_L_SMILE=1；EYE_R_OPEN×0.75；EYE_R_SMILE=1；EYELID=-0.3；EYE_HIGHLIGHT=0.46；BROW_L_FORM=1；BROW_R_FORM=1；MOUTH_FORM_01=1；MOUTH_SCALE=-0.38 |  | ✅/❌ |  |
| 9 | **smile02.exp** | EYE_L_OPEN×0；EYE_L_SMILE=1；EYE_R_OPEN×0；EYE_R_SMILE=1；BROW_L_Y=0.46；BROW_R_Y=0.45；BROW_L_ANGLE=-0.05；BROW_R_ANGLE=-0.05；BROW_L_FORM=1；BROW_R_FORM=1；MOUTH_FORM_01=1 |  | ✅/❌ |  |
| 10 | **smile03.exp** | EYE_L_OPEN×0.93；EYE_L_SMILE=1；EYE_R_OPEN×0.92；EYE_R_SMILE=1；EYELID=-0.3；EYE_HIGHLIGHT=0.46；MOUTH_FORM_01=1；MOUTH_SCALE=-0.5 |  | ✅/❌ |  |
| 11 | **surprised01.exp** | EYE_L_OPEN×1.5；EYE_L_SMILE=1；EYE_R_OPEN×1.5；EYE_R_SMILE=1；EYE_SCALE=-0.2；BROW_L_Y=1；BROW_R_Y=1；BROW_L_FORM=1；BROW_R_FORM=1；MOUTH_FORM_01=-1；MOUTH_SCALE=-0.44 |  | ✅/❌ |  |

## B. 动作 `.mtn`（33 个；按动作组归类）

| # | 动作文件 | 时长 | loop | face参数（会覆盖表情？） | 视觉表现（请用户填） | 大动作/小动作 | 与表情叠加注意（请用户填） |
|---|---|---|---|---|---|---|---|
| 1 | **angry01** | 3.57s | 否 | 左眉角度、左眉形、左眉左右、左眉上下、右眉角度、右眉形、右眉左右、右眉上下、CHEEK2、眼皮、眼球左右、眼球上下、EYE_FORM、眼睛高光、左眼睁闭、左眼弯笑、右眼睁闭、右眼弯笑、EYE_SCALE、HAIR_FRONT、嘴形、MOUTH_FORM_Y、张嘴、嘴巴缩放 |  |  |  |
| 2 | **bye01** | 3.67s | 否 | 左眉角度、左眉形、左眉左右、左眉上下、右眉角度、右眉形、右眉左右、右眉上下、CHEEK2、眼皮、眼球左右、眼球上下、EYE_FORM、眼睛高光、左眼睁闭、左眼弯笑、右眼睁闭、右眼弯笑、EYE_SCALE、HAIR_FRONT、嘴形、MOUTH_FORM_Y、张嘴、嘴巴缩放 |  |  |  |
| 3 | **cry01** | 4.33s | 否 | 左眉角度、左眉形、左眉左右、左眉上下、右眉角度、右眉形、右眉左右、右眉上下、CHEEK2、眼皮、眼球左右、眼球上下、EYE_FORM、眼睛高光、左眼睁闭、左眼弯笑、右眼睁闭、右眼弯笑、EYE_SCALE、HAIR_FRONT、嘴形、MOUTH_FORM_Y、张嘴、嘴巴缩放 |  |  |  |
| 4 | **idle01** | 7.0s | 否 | 左眉角度、左眉形、左眉左右、左眉上下、右眉角度、右眉形、右眉左右、右眉上下、CHEEK2、眼皮、眼球左右、眼球上下、EYE_FORM、眼睛高光、左眼睁闭、左眼弯笑、右眼睁闭、右眼弯笑、EYE_SCALE、HAIR_FRONT、嘴形、MOUTH_FORM_Y、张嘴、嘴巴缩放 |  |  |  |
| 5 | **kandou01** | 3.83s | 否 | 左眉角度、左眉形、左眉左右、左眉上下、右眉角度、右眉形、右眉左右、右眉上下、CHEEK2、眼皮、眼球左右、眼球上下、EYE_FORM、眼睛高光、左眼睁闭、左眼弯笑、右眼睁闭、右眼弯笑、EYE_SCALE、HAIR_FRONT、嘴形、MOUTH_FORM_Y、张嘴、嘴巴缩放 |  |  |  |
| 6 | **kime01** | 4.1s | 否 | 左眉角度、左眉形、左眉左右、左眉上下、右眉角度、右眉形、右眉左右、右眉上下、CHEEK2、眼皮、眼球左右、眼球上下、EYE_FORM、眼睛高光、左眼睁闭、左眼弯笑、右眼睁闭、右眼弯笑、EYE_SCALE、HAIR_FRONT、嘴形、MOUTH_FORM_Y、张嘴、嘴巴缩放 |  |  |  |
| 7 | **nf01** | 3.57s | 否 | 左眉角度、左眉形、左眉左右、左眉上下、右眉角度、右眉形、右眉左右、右眉上下、CHEEK2、眼皮、眼球左右、眼球上下、EYE_FORM、眼睛高光、左眼睁闭、左眼弯笑、右眼睁闭、右眼弯笑、EYE_SCALE、HAIR_FRONT、嘴形、MOUTH_FORM_Y、张嘴、嘴巴缩放 |  |  |  |
| 8 | **nf02** | 3.57s | 否 | 左眉角度、左眉形、左眉左右、左眉上下、右眉角度、右眉形、右眉左右、右眉上下、CHEEK2、眼皮、眼球左右、眼球上下、EYE_FORM、眼睛高光、左眼睁闭、左眼弯笑、右眼睁闭、右眼弯笑、EYE_SCALE、HAIR_FRONT、嘴形、MOUTH_FORM_Y、张嘴、嘴巴缩放 |  |  |  |
| 9 | **nf03** | 3.67s | 否 | 左眉角度、左眉形、左眉左右、左眉上下、右眉角度、右眉形、右眉左右、右眉上下、CHEEK2、眼皮、眼球左右、眼球上下、EYE_FORM、眼睛高光、左眼睁闭、左眼弯笑、右眼睁闭、右眼弯笑、EYE_SCALE、HAIR_FRONT、嘴形、MOUTH_FORM_Y、张嘴、嘴巴缩放 |  |  |  |
| 10 | **nf04** | 3.57s | 否 | 左眉角度、左眉形、左眉左右、左眉上下、右眉角度、右眉形、右眉左右、右眉上下、CHEEK2、眼皮、眼球左右、眼球上下、EYE_FORM、眼睛高光、左眼睁闭、左眼弯笑、右眼睁闭、右眼弯笑、EYE_SCALE、HAIR_FRONT、嘴形、MOUTH_FORM_Y、张嘴、嘴巴缩放 |  |  |  |
| 11 | **nf05** | 3.77s | 否 | 左眉角度、左眉形、左眉左右、左眉上下、右眉角度、右眉形、右眉左右、右眉上下、CHEEK2、眼皮、眼球左右、眼球上下、EYE_FORM、眼睛高光、左眼睁闭、左眼弯笑、右眼睁闭、右眼弯笑、EYE_SCALE、HAIR_FRONT、嘴形、MOUTH_FORM_Y、张嘴、嘴巴缩放 |  |  |  |
| 12 | **nf_left01** | 3.57s | 否 | 左眉角度、左眉形、左眉左右、左眉上下、右眉角度、右眉形、右眉左右、右眉上下、CHEEK2、眼皮、眼球左右、眼球上下、EYE_FORM、眼睛高光、左眼睁闭、左眼弯笑、右眼睁闭、右眼弯笑、EYE_SCALE、HAIR_FRONT、嘴形、MOUTH_FORM_Y、张嘴、嘴巴缩放 |  |  |  |
| 13 | **nf_right01** | 3.67s | 否 | 左眉角度、左眉形、左眉左右、左眉上下、右眉角度、右眉形、右眉左右、右眉上下、CHEEK2、眼皮、眼球左右、眼球上下、EYE_FORM、眼睛高光、左眼睁闭、左眼弯笑、右眼睁闭、右眼弯笑、EYE_SCALE、HAIR_FRONT、嘴形、MOUTH_FORM_Y、张嘴、嘴巴缩放 |  |  |  |
| 14 | **nnf01** | 3.57s | 否 | 左眉角度、左眉形、左眉左右、左眉上下、右眉角度、右眉形、右眉左右、右眉上下、CHEEK2、眼皮、眼球左右、眼球上下、EYE_FORM、眼睛高光、左眼睁闭、左眼弯笑、右眼睁闭、右眼弯笑、EYE_SCALE、HAIR_FRONT、嘴形、MOUTH_FORM_Y、张嘴、嘴巴缩放 |  |  |  |
| 15 | **nnf02** | 3.57s | 否 | 左眉角度、左眉形、左眉左右、左眉上下、右眉角度、右眉形、右眉左右、右眉上下、CHEEK2、眼皮、眼球左右、眼球上下、EYE_FORM、眼睛高光、左眼睁闭、左眼弯笑、右眼睁闭、右眼弯笑、EYE_SCALE、HAIR_FRONT、嘴形、MOUTH_FORM_Y、张嘴、嘴巴缩放 |  |  |  |
| 16 | **nnf03** | 3.67s | 否 | 左眉角度、左眉形、左眉左右、左眉上下、右眉角度、右眉形、右眉左右、右眉上下、CHEEK2、眼皮、眼球左右、眼球上下、EYE_FORM、眼睛高光、左眼睁闭、左眼弯笑、右眼睁闭、右眼弯笑、EYE_SCALE、HAIR_FRONT、嘴形、MOUTH_FORM_Y、张嘴、嘴巴缩放 |  |  |  |
| 17 | **nnf04** | 3.57s | 否 | 左眉角度、左眉形、左眉左右、左眉上下、右眉角度、右眉形、右眉左右、右眉上下、CHEEK2、眼皮、眼球左右、眼球上下、EYE_FORM、眼睛高光、左眼睁闭、左眼弯笑、右眼睁闭、右眼弯笑、EYE_SCALE、HAIR_FRONT、嘴形、MOUTH_FORM_Y、张嘴、嘴巴缩放 |  |  |  |
| 18 | **nnf05** | 3.77s | 否 | 左眉角度、左眉形、左眉左右、左眉上下、右眉角度、右眉形、右眉左右、右眉上下、CHEEK2、眼皮、眼球左右、眼球上下、EYE_FORM、眼睛高光、左眼睁闭、左眼弯笑、右眼睁闭、右眼弯笑、EYE_SCALE、HAIR_FRONT、嘴形、MOUTH_FORM_Y、张嘴、嘴巴缩放 |  |  |  |
| 19 | **nnf_left01** | 3.57s | 否 | 左眉角度、左眉形、左眉左右、左眉上下、右眉角度、右眉形、右眉左右、右眉上下、CHEEK2、眼皮、眼球左右、眼球上下、EYE_FORM、眼睛高光、左眼睁闭、左眼弯笑、右眼睁闭、右眼弯笑、EYE_SCALE、HAIR_FRONT、嘴形、MOUTH_FORM_Y、张嘴、嘴巴缩放 |  |  |  |
| 20 | **nnf_right01** | 3.67s | 否 | 左眉角度、左眉形、左眉左右、左眉上下、右眉角度、右眉形、右眉左右、右眉上下、CHEEK2、眼皮、眼球左右、眼球上下、EYE_FORM、眼睛高光、左眼睁闭、左眼弯笑、右眼睁闭、右眼弯笑、EYE_SCALE、HAIR_FRONT、嘴形、MOUTH_FORM_Y、张嘴、嘴巴缩放 |  |  |  |
| 21 | **sad01** | 3.67s | 否 | 左眉角度、左眉形、左眉左右、左眉上下、右眉角度、右眉形、右眉左右、右眉上下、CHEEK2、眼皮、眼球左右、眼球上下、EYE_FORM、眼睛高光、左眼睁闭、左眼弯笑、右眼睁闭、右眼弯笑、EYE_SCALE、HAIR_FRONT、嘴形、MOUTH_FORM_Y、张嘴、嘴巴缩放 |  |  |  |
| 22 | **sad02** | 3.67s | 否 | 左眉角度、左眉形、左眉左右、左眉上下、右眉角度、右眉形、右眉左右、右眉上下、CHEEK2、眼皮、眼球左右、眼球上下、EYE_FORM、眼睛高光、左眼睁闭、左眼弯笑、右眼睁闭、右眼弯笑、EYE_SCALE、HAIR_FRONT、嘴形、MOUTH_FORM_Y、张嘴、嘴巴缩放 |  |  |  |
| 23 | **serious01** | 3.77s | 否 | 左眉角度、左眉形、左眉左右、左眉上下、右眉角度、右眉形、右眉左右、右眉上下、CHEEK2、眼皮、眼球左右、眼球上下、EYE_FORM、眼睛高光、左眼睁闭、左眼弯笑、右眼睁闭、右眼弯笑、EYE_SCALE、HAIR_FRONT、嘴形、MOUTH_FORM_Y、张嘴、嘴巴缩放 |  |  |  |
| 24 | **serious02** | 3.67s | 否 | 左眉角度、左眉形、左眉左右、左眉上下、右眉角度、右眉形、右眉左右、右眉上下、CHEEK2、眼皮、眼球左右、眼球上下、EYE_FORM、眼睛高光、左眼睁闭、左眼弯笑、右眼睁闭、右眼弯笑、EYE_SCALE、HAIR_FRONT、嘴形、MOUTH_FORM_Y、张嘴、嘴巴缩放 |  |  |  |
| 25 | **smile01** | 3.93s | 否 | 左眉角度、左眉形、左眉左右、左眉上下、右眉角度、右眉形、右眉左右、右眉上下、CHEEK2、眼皮、眼球左右、眼球上下、EYE_FORM、眼睛高光、左眼睁闭、左眼弯笑、右眼睁闭、右眼弯笑、EYE_SCALE、HAIR_FRONT、嘴形、MOUTH_FORM_Y、张嘴、嘴巴缩放 |  |  |  |
| 26 | **smile02** | 4.67s | 否 | 左眉角度、左眉形、左眉左右、左眉上下、右眉角度、右眉形、右眉左右、右眉上下、CHEEK2、眼皮、眼球左右、眼球上下、EYE_FORM、眼睛高光、左眼睁闭、左眼弯笑、右眼睁闭、右眼弯笑、EYE_SCALE、HAIR_FRONT、嘴形、MOUTH_FORM_Y、张嘴、嘴巴缩放 |  |  |  |
| 27 | **smile03** | 4.7s | 否 | 左眉角度、左眉形、左眉左右、左眉上下、右眉角度、右眉形、右眉左右、右眉上下、CHEEK2、眼皮、眼球左右、眼球上下、EYE_FORM、眼睛高光、左眼睁闭、左眼弯笑、右眼睁闭、右眼弯笑、EYE_SCALE、HAIR_FRONT、嘴形、MOUTH_FORM_Y、张嘴、嘴巴缩放 |  |  |  |
| 28 | **surprised01** | 3.13s | 否 | 左眉角度、左眉形、左眉左右、左眉上下、右眉角度、右眉形、右眉左右、右眉上下、CHEEK2、眼皮、眼球左右、眼球上下、EYE_FORM、眼睛高光、左眼睁闭、左眼弯笑、右眼睁闭、右眼弯笑、EYE_SCALE、HAIR_FRONT、嘴形、MOUTH_FORM_Y、张嘴、嘴巴缩放 |  |  |  |
| 29 | **thinking01** | 5.13s | 否 | 左眉角度、左眉形、左眉左右、左眉上下、右眉角度、右眉形、右眉左右、右眉上下、CHEEK2、眼皮、眼球左右、眼球上下、EYE_FORM、眼睛高光、左眼睁闭、左眼弯笑、右眼睁闭、右眼弯笑、EYE_SCALE、HAIR_FRONT、嘴形、MOUTH_FORM_Y、张嘴、嘴巴缩放 |  |  |  |
| 30 | **uziuzi01** | 4.17s | 否 | 左眉角度、左眉形、左眉左右、左眉上下、右眉角度、右眉形、右眉左右、右眉上下、CHEEK2、眼皮、眼球左右、眼球上下、EYE_FORM、眼睛高光、左眼睁闭、左眼弯笑、右眼睁闭、右眼弯笑、EYE_SCALE、HAIR_FRONT、嘴形、MOUTH_FORM_Y、张嘴、嘴巴缩放 |  |  |  |
| 31 | **uziuzi02** | 4.17s | 否 | 左眉角度、左眉形、左眉左右、左眉上下、右眉角度、右眉形、右眉左右、右眉上下、CHEEK2、眼皮、眼球左右、眼球上下、EYE_FORM、眼睛高光、左眼睁闭、左眼弯笑、右眼睁闭、右眼弯笑、EYE_SCALE、HAIR_FRONT、嘴形、MOUTH_FORM_Y、张嘴、嘴巴缩放 |  |  |  |
| 32 | **uziuzi03** | 4.17s | 否 | 左眉角度、左眉形、左眉左右、左眉上下、右眉角度、右眉形、右眉左右、右眉上下、CHEEK2、眼皮、眼球左右、眼球上下、EYE_FORM、眼睛高光、左眼睁闭、左眼弯笑、右眼睁闭、右眼弯笑、EYE_SCALE、HAIR_FRONT、嘴形、MOUTH_FORM_Y、张嘴、嘴巴缩放 |  |  |  |
| 33 | **uziuzi04** | 4.87s | 否 | 左眉角度、左眉形、左眉左右、左眉上下、右眉角度、右眉形、右眉左右、右眉上下、CHEEK2、眼皮、眼球左右、眼球上下、EYE_FORM、眼睛高光、左眼睁闭、左眼弯笑、右眼睁闭、右眼弯笑、EYE_SCALE、HAIR_FRONT、嘴形、MOUTH_FORM_Y、张嘴、嘴巴缩放 |  |  |  |

## C. 已知约束（用户 2026-11-17 21:16 口述，已记录）

- `serious01` 表情**极其严厉，不可使用**。
- `excited` 情绪 → 表情用 **smile02**。
- `concerned`（担心）→ 表情用 **idle**（= idle01）。
- `tired` → **不要 sad**。
- 思考（thoughtful）示例组合：`think(mtn) + 无表情`，或 `nf_right(mtn) + smile01`。
- 有些 mtn 会**覆盖表情**（如 think 使角色脸部呈微笑）；**不许改动作文件**去强行适配。

