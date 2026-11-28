# MANIFEST（2026-11-14）

persona/compiled.md   = 运行时人设，指纹 c7fead2bc1ec，2337 tok
                        （原始版 + 高二 + 称呼一句；差异见 persona/CHANGES.md）
persona/sections/     = 7 份源文件（改完要重新编译）
tts/                  = GPT-SoVITS 接入：接口、参数、参考音频、启动脚本、策略

校验：
  人设：与原始版逐行 diff 只有 2 行（高一→高二、称呼那句）
  TTS ：ref-audio 里 8 条 mp3 + 一整包建议参考语音（供挑音色）
