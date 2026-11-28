MashiroPet 便携版 v1.0.0（仓田真白）

【第一次使用】
  1) 双击 1-setup.cmd → 打开配置向导
     - 填你自己的 LLM API key（DeepSeek 等），保存并测试连接
     - “导入模型包(.zip)”选择 mashiro-models-1.0.0.modelpkg.zip
     - “导入语音包(.zip)”选择 mashiro-voice-1.0.0.voicepkg.zip
     - （可选）“导入 SenseVoice 目录…” 选择 funasr-llamacpp 文件夹
  2) 想要语音输出：先安装 GPT-SoVITS（下载/配置见 INSTALL-GUIDE.md §4）
     每次先双击 3-start-tts.cmd，等它显示 127.0.0.1:9880 后再启动
  3) 双击 2-start.cmd 启动桌宠

【常用操作】左键=动作 / 拖动 / Ctrl+滚轮缩放 / 双击=聊天窗 / 右键=菜单

【日志】_data\logs\run-*.log（出问题把最后几十行发给开发者）

【注意】本目录不含模型/语音权重/ASR 模型，需从 GitHub Release 下载后在向导里导入；
        版权素材仅限个人同人使用，请勿二次分发。
