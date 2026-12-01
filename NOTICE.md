# NOTICE / 许可与出处

本项目是 **BanG Dream!（バンドリ！）同人二创桌面软件，不用于商业用途，最终以 GPL-3.0 开源**。

## 1. 代码许可

本仓库代码以 **GNU General Public License v3.0** 发布（见 `LICENSE`）。

## 2. 移植与依赖的第三方代码

| 组件 | 出处 | 许可 | 用法 |
|---|---|---|---|
| BandoriPet 载体层与业务参考 | https://github.com/HELPMEEADICE/BANDORI-PET-REV （tag `v3.2.0`） | **GPL-3.0** | `pet/` 的渲染/窗口/动作执行器**移植自该项目**；`resources/characters/` 的角色档案文本也来自该项目 |
| Live2D-v2-Lua | https://github.com/HELPMEEADICE/Live2D-v2-Lua | **LGPL-3.0** | `third_party/live2d-v2-lua/`，纯 LuaJIT 的 Live2D Cubism 2.1 / 3（MOC3）运行时 |
| GPT-SoVITS | https://github.com/RVC-Boss/GPT-SoVITS | MIT | TTS 服务端（独立进程，通过 HTTP 调用；**不随本仓库分发**） |
| faster-whisper / CTranslate2 | https://github.com/SYSTRAN/faster-whisper | MIT | ASR |
| sherpa-onnx / silero-vad | https://github.com/k2-fsa/sherpa-onnx · https://github.com/snakers4/silero-vad | Apache-2.0 / MIT | 唤醒词与 VAD |
| PySide6 / Qt | https://www.qt.io/ | LGPL-3.0 / 商业 | GUI |

## 3. 素材版权（**仓库与便携包不随附角色资产**）

- 角色设计、立绘、Live2D 模型、贴图、动作数据、语音：版权归 **Bushiroad / Craft Egg / BanG Dream! Project** 等原权利方所有。
- **仓库与便携包不含任何角色模型与音频**：`resources/models/`、`resources/audio_reference/` 为空，需使用者自备。
- **公共 Release 另附模型包/语音包**（`mashiro-models-*.modelpkg.*`、`mashiro-voice-*.voicepkg.zip`）：manifest 标记 `license.name = personal-fan-use-only`，仅供**个人同人使用**，**请勿再分发、请勿商用**；下载/导入即表示你自行确认所在地区的授权与合法性。
- 本项目与 Bushiroad、Craft Egg、BanG Dream! Project 及任何官方实体**无关联、无授权、无背书**。

## 4. AI 生成内容

对话由使用者自行配置的大语言模型生成，**不代表本项目作者的观点**；TTS 合成音色仅用于个人同人用途，请自行确认所在地区的合法性与授权情况。

## 5. 致谢

- BandoriPet 作者（载体实现、人设文本、大量踩坑经验）
- Live2D-v2-Lua 作者（纯 Lua 的 Cubism 运行时）
- 提供人设包与 TTS 链路的既有 bot 项目（QQ 侧）
- 以及把 APK 做出来的那位——手机端因此不用重写
