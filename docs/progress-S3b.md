已读 directive-S3b.md @ 2026-11-16 23:16，执行 D-001 / D-002

# S3b「说」· 收工（2026-11-16 23:41）

## 做了什么

| 文件 | 行数 | 状态 |
|---|---|---|
| `host/voice/tts_text.py` | 58 | ✅ `normalize_for_tts()` 空实现 + `ENABLED` 开关（默认关；规则留 S7，未提前做） |
| `host/voice/splitter.py` | 198 | ✅ 标点切句 + 中文 ≤30 / 日语 ≤25 + 短句合并；签名与 S4 `brain/ports.py` 兼容 |
| `host/voice/policy.py` | 232 | ✅ 三道检查**顺序写死**（该不该出声 → 服务在不在 → 文本够不够），check1 不过连探针都不调 |
| `host/voice/gsv.py` | 650 | ✅ set_weights / set_refer_audio / tts（**20 参数**、120s 超时）/ probe（**30s 缓存**）/ close_active（shutdown socket 解阻塞） |
| `host/voice/translate.py` | 340 | ✅ 中→日（提示词照抄 `voice-flow.md` §①，不改写）；无 key 时 `available=False` 不发请求 |
| `host/voice/viseme.py` | 363 | ✅ 文本 viseme + 音频 rms → level/form 轨道；闭口 ≤0.04、静音 180ms 归零、句尾 0.2s 零帧 |
| `host/voice/player.py` | 599 | ✅ sounddevice 队列 + generation 打断 + 30Hz 发帧（`at=seq/30`）+ 设备被占切默认重试一次 + 没设备静音降级 + 回调异常不挂死 |
| `host/voice/service_speak.py` | 475 | ✅ 实现冻结 `TtsBackend`；串 三道检查→翻译→归一化→合成→播放→事件；abort 三件事全做 |
| `host/voice/selfcheck_s3b.py` | 959 | ✅ 内置**假 GSV 服务**（只在此文件，不进产品路径）+ `--probe/--speak/--latency/--lip-dump/--abort/--all` |
| `tests/test_voice_gsv_s3b.py` | 772 | ✅ 38 条单测全 PASS（不依赖 pytest） |
| `docs/progress-S3b.md` | 本文件 | ✅ |

- 并发自证：`--all`（假服务）**26/26 PASS**；真机 `--latency --real` **PASS**（30 字级均值 1012ms/最差 1028ms）。
- **真机 GSV 已按 D-002 自己起**：`runtime\python.exe api_v2.py -a 127.0.0.1 -p 9880`（PID 27392，日志 `.s3b-tmp/gsv-server.log`），`/set_*` 与 `/tts` 实测通；我**没有**停它，留给 M2 联调。
- 真机联调抓到 1 个**文档与实现不一致**：`aux_ref_audio_paths` 传 `null` 被 pydantic 400，必须传 `[]`（首脑已同步修正 `resources/tts/spec/gsv-api.md`）；按真机实测提出的 `parallel_infer` 改 `false` 也由首脑落盘（我不碰 resources）。
- 边界自查：**没碰** `shared/**`、`host/voice/service.py`（冻结）、S3a 六个文件、`resources/**`、`docs/` 下除本文件以外的任何文件；没加依赖、没 pip install、没发 `pet.lip` 以外的 `pet.*`。

## 接口变了什么

- **对契约：零改动、零新增字段**（`PROTOCOL_VERSION` 仍 2；`shared/**` 一个字节没动）。
- **`TtsBackend` 严格符合冻结签名**（机器核对见「自证输出 4」）：`name`/`available` 是 property，
  `subscribe/prepare/speak/abort/selfcheck` 5 个方法与 `host/voice/service.py` 逐字一致；**没有加协议方法**。
  实现类内只有一个私有 `_shutdown()`（自证/进程收尾用，S4/S6 不调用、不是协议成员）。
- 给 **S4**：`host.voice.splitter.split_sentences(text, *, max_chars=30, min_chars=4) -> list[str]`
  （与 `brain/ports.py` 临时实现同签名，可直接换 re-export）；`TtsBackend` 已可 `create_tts_backend(cfg)` 构造。
  注意语义：**被跳过的句子不发任何事件**（`speak()` 直接 return），S4 只看 `await speak()` 返回即可，
  `SpeakStart/LipFrame/SpeakEnd` 只在真出声时出现。
- 给 **S6**：`host.voice.service_speak.create_tts_backend(cfg)` 构造 + `await prepare()`；
  `host.voice.service_speak.lip_envelope(character, frame)` 把 `LipFrame` → `pet.lip` 信封
  （内部走 `contracts.pet_lip`，不手写 dict；`contracts.validate()` 通过）。
- 消费侧要向 S2 保证的（已自证）：`at = 本句播放秒数`、同句单调递增、从 0 起、间隔 33.3ms；静音 180ms → 0/中性；闭口 ≤0.04；不倒退。
- **spec 两处已由首脑更新**（我读到的就是新值）：`resources/tts/spec/gsv-api.md` 的 `aux_ref_audio_paths: []`；
  `resources/tts/voices.json` 的 `parallel_infer: false`。代码不写死这两项，均从 `voices.json` 读。

## 自证输出

> 环境：`.venv` Python 3.12.14（自证脚本第一行断言解释器在 `D:\mashiro dsh\.venv` 内）；
> `tools/probe_env.py → PASS` 见 directive-S3b D-002（首脑跑的）；本会话复测 `requests 2.34.2 / sounddevice 0.5.6 /
> soundfile 0.14.0 / numpy 2.5.5` 与之一致。真实 GSV：`127.0.0.1:9880` 本会话已起（D-002 说当时未起）。

### 1) 假服务全链路 `python -m host.voice.selfcheck_s3b --all`（原样，189 行，含 26 项）

```text
解释器：D:\mashiro dsh\.venv\Scripts\python.exe
tts_text.normalize_for_tts 开关：ENABLED=False（空实现，S7 才填规则）
模式：真实 GSV 9880 可用；其余自证用内置假服务

==============================================================================
自证 1 · --probe：「服务未起 / 权重未设 / 参考音频缺失」三种具体错
==============================================================================
        真实服务 9880：kind=ok / 服务在：http://127.0.0.1:9880（0.02 s）
  PASS  ① 服务未起
        kind=service_down / 服务未起：http://127.0.0.1:1 连不上（ConnectTimeout）
  PASS  ② 权重未设
        kind=weights_unset / 权重未设：权重未设（服务端报错）：GPT weights are not loaded. Please set GPT/SoVITS weights first.
  PASS  ③ 参考音频缺失
        kind=ref_audio_missing / 参考音频缺失：D:\__s3b_missing__\ref.mp3
  -- prepare() 的问题列表 --
23:39:56 INFO  voice.speak      [speak] prepare：voice=mashiro character=mashiro endpoint=http://127.0.0.1:1
23:39:58 WARNING voice.speak      [speak] prepare：服务未起：http://127.0.0.1:1 连不上（ConnectTimeout）
  PASS  prepare() 报「服务未起」
        issues=['服务未起：http://127.0.0.1:1 连不上（ConnectTimeout）', "  ↳ HTTPConnectionPool(host='127.0.0.1', port=1): Max retries exceeded with url: / (Caused by ConnectTimeoutError(<HTTPConnection(host='127.0.0.1', port=1) at 0x2103faa9280>, 'Connection to 127.0.0.1 timed out. (connect timeout=2.0)'))"]
23:39:58 INFO  voice.speak      [speak] prepare：voice=mashiro character=mashiro endpoint=http://127.0.0.1:53338
23:39:58 INFO  voice.gsv        [gsv] GPT 权重已载（0.0 s）：success
23:39:58 INFO  voice.gsv        [gsv] SoVITS 权重已载（0.0 s）：success
23:39:58 INFO  voice.speak      [speak] 权重已设：GPT: success；SoVITS: success
23:39:58 INFO  voice.gsv        [gsv] 默认参考音频已设：success
  PASS  prepare() 报「权重未设」
        issues=['权重未设：权重未设（服务端报错）：GPT weights are not loaded. Please set GPT/SoVITS weights first.']
23:39:58 INFO  voice.speak      [speak] prepare：voice=mashiro character=mashiro endpoint=http://127.0.0.1:58594
23:39:58 WARNING voice.speak      [speak] prepare：参考音频缺失：D:\__s3b_missing__\ref.mp3
  PASS  prepare() 报「参考音频缺失」
        issues=['参考音频缺失：D:\\__s3b_missing__\\ref.mp3', '  ↳ voices.json 的 ref_audio 必须是存在的绝对路径']

==============================================================================
自证 2 · --speak '……嗯。我在。'：证明跳过发生在翻译之前（不翻译、不合成）
==============================================================================
  → speak('……嗯。我在。')
23:39:59 INFO  voice.speak      [speak] utterance=7732e4be lang=ja speed=1.00 text='……嗯。我在。'
23:39:59 INFO  voice.policy     [policy] check1 该不该出声 text='……嗯。我在。' scene=private_owner -> SKIP（固定短句绝不配音）
23:39:59 INFO  voice.policy     [policy] SKIP at check1：固定短句绝不配音 → 不翻译、不合成（就在翻译之前返回）
23:39:59 INFO  voice.speak      [speak] SKIP stage=check1 reason=固定短句绝不配音 → 不翻译、不合成（translator_calls=0 gsv_tts_calls=0）
  PASS  跳过发生在翻译之前：translator_calls = 0
        translator_calls=0
  PASS  跳过发生在合成之前：GSV /tts 请求 = 0
        gsv_tts_requests=0
  PASS  没有出声：无 SpeakStart / LipFrame
        starts=0 frames=0
  PASS  skip 阶段 = check1（该不该出声）
        decision={'should_speak': False, 'stage': 'check1', 'reason': '固定短句绝不配音', 'speakable_chars': 3} reason=check1: 固定短句绝不配音
        SpeakEnd=0（跳过的句子不发声，也不发说话事件）
  -- 反向对照：正常句子应完整走通 --
  → speak('今天也辛苦了，早点休息吧。')
23:39:59 INFO  voice.speak      [speak] utterance=ee6292d9 lang=ja speed=1.00 text='今天也辛苦了，早点休息吧。'
23:39:59 INFO  voice.policy     [policy] check1 该不该出声 text='今天也辛苦了，早点休息吧。' scene=private_owner -> PASS
23:39:59 INFO  voice.policy     [policy] check2 服务在不在 -> PASS
23:39:59 INFO  voice.policy     [policy] check3 文本够不够 可读 11 字（下限 4）-> PASS
23:39:59 INFO  voice.policy     [policy] 三道全过 → 才允许翻译 → 才允许合成
23:39:59 INFO  voice.speak      [speak] 首音 8 ms（utterance=ee6292d9）
23:39:59 INFO  voice.speak      [speak] 使用虚拟输出（静音；口型/时基照常，自证/无设备场景）：(virtual/forced)
23:39:59 INFO  voice.speak      [speak] 播完 utterance=ee6292d9 interrupted=False played=1.10s frames=39 silent=True
  PASS  正常句：翻译 1 次 + 合成 1 次 + SpeakStart/LipFrame/SpeakEnd 齐
        translator_calls=1 gsv_tts=1 starts=1 frames=39 ends=1 interrupted=False
  PASS  POST /tts 的 20 个参数齐全
        参数个数=20 文本='あ、あの……きょうも、おつかれさま、でした……' text_lang=ja media_type=wav speed_factor=1.0 repetition_penalty=1.35

==============================================================================
自证 3 · --latency：30 字句首音时延（假 GSV 服务）
==============================================================================
        【假服务】合成是假的：只证明「分句→翻译→合成→首音」的计时口径；真实首音用 --latency --real
  [假服务（链路自证）] 文本 28 字：あの、きょうは、とても、たのしかったですね……ありがとう
  round | 合成(ms) | 首音(ms) | 预算(ms)
23:40:00 INFO  voice.speak      [speak] utterance=8711c3f7 lang=ja speed=1.00 text='あの、きょうは、とても、たのしかったですね……ありがとう'
23:40:00 INFO  voice.policy     [policy] check1 该不该出声 text='あの、きょうは、とても、たのしかったですね……ありがとう' scene=private_owner -> PASS
23:40:00 INFO  voice.policy     [policy] check2 服务在不在 -> PASS
23:40:00 INFO  voice.policy     [policy] check3 文本够不够 可读 23 字（下限 4）-> PASS
23:40:00 INFO  voice.policy     [policy] 三道全过 → 才允许翻译 → 才允许合成
23:40:00 INFO  voice.speak      [speak] 首音 6 ms（utterance=8711c3f7）
23:40:00 INFO  voice.speak      [speak] 使用虚拟输出（静音；口型/时基照常，自证/无设备场景）：(virtual/forced)
23:40:00 INFO  voice.speak      [speak] 播完 utterance=8711c3f7 interrupted=False played=1.10s frames=39 silent=True
     1  |        1 |        6 |     1500
23:40:00 INFO  voice.speak      [speak] utterance=05808f51 lang=ja speed=1.00 text='あの、きょうは、とても、たのしかったですね……ありがとう'
23:40:00 INFO  voice.policy     [policy] check1 该不该出声 text='あの、きょうは、とても、たのしかったですね……ありがとう' scene=private_owner -> PASS
23:40:00 INFO  voice.policy     [policy] check2 服务在不在 -> PASS
23:40:00 INFO  voice.policy     [policy] check3 文本够不够 可读 23 字（下限 4）-> PASS
23:40:00 INFO  voice.policy     [policy] 三道全过 → 才允许翻译 → 才允许合成
23:40:00 INFO  voice.speak      [speak] 首音 4 ms（utterance=05808f51）
23:40:00 INFO  voice.speak      [speak] 使用虚拟输出（静音；口型/时基照常，自证/无设备场景）：(virtual/forced)
23:40:00 INFO  voice.speak      [speak] 播完 utterance=05808f51 interrupted=False played=1.10s frames=39 silent=True
     2  |        1 |        4 |     1500
23:40:00 INFO  voice.speak      [speak] utterance=a4753582 lang=ja speed=1.00 text='あの、きょうは、とても、たのしかったですね……ありがとう'
23:40:00 INFO  voice.policy     [policy] check1 该不该出声 text='あの、きょうは、とても、たのしかったですね……ありがとう' scene=private_owner -> PASS
23:40:00 INFO  voice.policy     [policy] check2 服务在不在 -> PASS
23:40:00 INFO  voice.policy     [policy] check3 文本够不够 可读 23 字（下限 4）-> PASS
23:40:00 INFO  voice.policy     [policy] 三道全过 → 才允许翻译 → 才允许合成
23:40:00 INFO  voice.speak      [speak] 首音 6 ms（utterance=a4753582）
23:40:00 INFO  voice.speak      [speak] 使用虚拟输出（静音；口型/时基照常，自证/无设备场景）：(virtual/forced)
23:40:00 INFO  voice.speak      [speak] 播完 utterance=a4753582 interrupted=False played=1.10s frames=39 silent=True
     3  |        1 |        6 |     1500
  PASS  假服务（链路自证）：首音均值 5 ms < 1500 ms（最差 6 ms）
        rows_ms=[6, 4, 6]

==============================================================================
自证 4 · --lip-dump：pet.lip.at 单调递增 ≈33 ms / 静音 180 ms 归零 / 闭口音 ≤ 0.04
==============================================================================
23:40:00 INFO  voice.speak      [speak] utterance=fb0e8f67 lang=ja speed=1.00 text='あいうえおまみむめも'
23:40:00 INFO  voice.policy     [policy] check1 该不该出声 text='あいうえおまみむめも' scene=private_owner -> PASS
23:40:00 INFO  voice.policy     [policy] check2 服务在不在 -> PASS
23:40:00 INFO  voice.policy     [policy] check3 文本够不够 可读 10 字（下限 4）-> PASS
23:40:00 INFO  voice.policy     [policy] 三道全过 → 才允许翻译 → 才允许合成
23:40:00 INFO  voice.speak      [speak] 首音 6 ms（utterance=fb0e8f67）
23:40:00 INFO  voice.speak      [speak] 使用虚拟输出（静音；口型/时基照常，自证/无设备场景）：(virtual/forced)
23:40:00 INFO  voice.speak      [speak] 播完 utterance=fb0e8f67 interrupted=False played=1.30s frames=45 silent=True
  seq |   at(s) | level | form 
    0 |  0.0000 | 0.444 | +0.00
    1 |  0.0333 | 0.438 | +0.00
    2 |  0.0667 | 0.444 | +0.00
    3 |  0.1000 | 0.444 | +0.00
    4 |  0.1333 | 0.438 | +0.90
    5 |  0.1667 | 0.444 | +0.90
    6 |  0.2000 | 0.444 | +0.90
    7 |  0.2333 | 0.438 | +0.90
    8 |  0.2667 | 0.444 | -1.00
    9 |  0.3000 | 0.444 | -1.00
   10 |  0.3333 | 0.438 | -1.00
   11 |  0.3667 | 0.444 | -1.00
   ...
   38 |  1.2667 | 0.040 | +0.00
   39 |  1.3000 | 0.000 | +0.00
   40 |  1.3333 | 0.000 | +0.00
   41 |  1.3667 | 0.000 | +0.00
   42 |  1.4000 | 0.000 | +0.00
   43 |  1.4333 | 0.000 | +0.00
   44 |  1.4667 | 0.000 | +0.00
  PASS  at 从 0 起且同句单调递增（不倒退）
        first=0.0000 last=1.4667 frames=45
  PASS  at 间隔 ≈ 33.3 ms（30 Hz）
        mean=33.33 ms max_dev=0.000 ms
  PASS  seq 从 0 连续（句内帧号）
        seq=0..44，共 45 帧
  PASS  静音 ≥180 ms 后 level=0 且 form=0（中性）
        静音窗口=[(0.4, 0.9)] 180ms 后的帧数=9 max_level=0.0 max_|form|=0.0
  PASS  闭口音（ま/ば/ぱ 行）level ≤ 0.04
        闭口帧数=25 max_level=0.04 上限=0.04
  PASS  form 可辨：出现咧唇（≥ +0.5）与圆唇（≤ -0.5）
        form 范围 [-1.00, +0.90]（iy=+0.9 / uw=-1.0 / 闭口=0）
  PASS  pet.lip 用 contracts.pet_lip 构造、过 validate()、可往返
        problems=[] 样例={"v":2,"type":"pet.lip","ts":1794843601.446,"payload":{"character":"mashiro","level":0.4439,"form":0.0,"at":0.0,"seq":0}}

==============================================================================
自证 5a · --abort（播放中）：< 300 ms 静音 + SpeakEnd.interrupted
==============================================================================
23:40:01 INFO  voice.speak      [speak] utterance=bd7aca1a lang=ja speed=1.00 text='ああああああああああ'
23:40:01 INFO  voice.policy     [policy] check1 该不该出声 text='ああああああああああ' scene=private_owner -> PASS
23:40:01 INFO  voice.policy     [policy] check2 服务在不在 -> PASS
23:40:01 INFO  voice.policy     [policy] check3 文本够不够 可读 10 字（下限 4）-> PASS
23:40:01 INFO  voice.policy     [policy] 三道全过 → 才允许翻译 → 才允许合成
23:40:01 INFO  voice.speak      [speak] 首音 27 ms（utterance=bd7aca1a）
23:40:01 INFO  voice.player     [player] 打断：清待播队列 373 块 + abort 输出流
23:40:01 INFO  voice.speak      [speak] abort utterance='' reason='selfcheck: 播放中打断' → generation=1 http_closed=False
23:40:01 INFO  voice.speak      [speak] 使用虚拟输出（静音；口型/时基照常，自证/无设备场景）：(virtual/forced)
23:40:01 INFO  voice.speak      [speak] 播完 utterance=bd7aca1a interrupted=True played=0.27s frames=8 silent=True
        打断前已发 8 帧；打断后 200 ms 内新增 0 帧
  PASS  打断后 300 ms 内静音（无新口型帧，最后一帧 ≤ abort+300 ms）
        abort → 最后口型帧 = 0.0 ms；打断后新增帧 = 0
  PASS  speak() 300 ms 内返回（不抛）
        abort → speak 返回 = 5.5 ms
  PASS  SpeakEnd.interrupted = True
        played_s=0.27

==============================================================================
自证 5b · --abort（合成中）：close 未完成的 HTTP 响应（防挂死/连接泄漏）
==============================================================================
23:40:02 INFO  voice.speak      [speak] utterance=463acdd0 lang=ja speed=1.00 text='ああああああああああああああああああああ'
23:40:02 INFO  voice.policy     [policy] check1 该不该出声 text='ああああああああああああああああああああ' scene=private_owner -> PASS
23:40:02 INFO  voice.policy     [policy] check2 服务在不在 -> PASS
23:40:02 INFO  voice.policy     [policy] check3 文本够不够 可读 20 字（下限 4）-> PASS
23:40:02 INFO  voice.policy     [policy] 三道全过 → 才允许翻译 → 才允许合成
23:40:02 INFO  voice.gsv        [gsv] 打断：close 未完成的 /tts response（防挂死/连接泄漏）
23:40:02 INFO  voice.speak      [speak] abort utterance='' reason='selfcheck: 合成中打断' → generation=1 http_closed=True
23:40:02 INFO  voice.speak      [speak] 合成阶段被打断 → 返回（不抛）
23:40:02 INFO  voice.speak      [speak] 被打断的后台合成结束：tts 被中断（连接已 close）
        假服务已发出 2 个 body 分片（慢流）后被打断
  PASS  合成阶段 speak() 300 ms 内返回（不挂死）
        abort → speak 返回 = 82.6 ms
  PASS  未完成的 HTTP 响应被 close（假服务端看到断连）
        closed_early=True（服务端写 body 时 BrokenPipe）
  PASS  合成被打断 → 没有开始播放（无 LipFrame/SpeakEnd）
        frames=0 SpeakEnd=0
        线程数 before=2 after=4（+1 可能是线程池/假服务收尾，属正常）
------------------------------------------------------------------------------
S3b selfcheck: ALL PASS（26/26）· 真实 GSV 9880 可用；其余自证用内置假服务
```

### 2) 真机 GSV `python -m host.voice.selfcheck_s3b --latency --real`（原样，78 行）

```text
解释器：D:\mashiro dsh\.venv\Scripts\python.exe
tts_text.normalize_for_tts 开关：ENABLED=False（空实现，S7 才填规则）
模式：真实 GSV 9880 可用；--real 用真实服务

==============================================================================
自证 3 · --latency：30 字句首音时延（真实 GSV 9880）
==============================================================================
23:40:04 INFO  voice.speak      [speak] prepare：voice=mashiro character=mashiro endpoint=http://127.0.0.1:9880
23:40:04 INFO  voice.gsv        [gsv] GPT 权重已载（0.3 s）：success
23:40:05 INFO  voice.gsv        [gsv] SoVITS 权重已载（0.8 s）：success
23:40:05 INFO  voice.speak      [speak] 权重已设：GPT: success；SoVITS: success
23:40:05 INFO  voice.gsv        [gsv] 默认参考音频已设：success
23:40:06 INFO  voice.speak      [speak] 预热完成：495 ms（首句不再含模型加载）
        prepare() 就绪（权重已设 + 预热合成 495 ms；之后每次 speak 只含单句合成）
  [真实 GSV · 30 字级] 文本 28 字：あの、きょうは、とても、たのしかったですね……ありがとう
  round | 合成(ms) | 首音(ms) | 预算(ms)
23:40:06 INFO  voice.speak      [speak] utterance=928bbe5b lang=ja speed=1.00 text='あの、きょうは、とても、たのしかったですね……ありがとう'
23:40:06 INFO  voice.policy     [policy] check1 该不该出声 text='あの、きょうは、とても、たのしかったですね……ありがとう' scene=private_owner -> PASS
23:40:06 INFO  voice.policy     [policy] check2 服务在不在 -> PASS
23:40:06 INFO  voice.policy     [policy] check3 文本够不够 可读 23 字（下限 4）-> PASS
23:40:06 INFO  voice.policy     [policy] 三道全过 → 才允许翻译 → 才允许合成
23:40:07 INFO  voice.speak      [speak] 首音 1028 ms（utterance=928bbe5b）
23:40:07 INFO  voice.speak      [speak] 使用虚拟输出（静音；口型/时基照常，自证/无设备场景）：(virtual/forced)
23:40:07 INFO  voice.speak      [speak] 播完 utterance=928bbe5b interrupted=False played=5.82s frames=181 silent=True
     1  |     1020 |     1028 |     1500
23:40:07 INFO  voice.speak      [speak] utterance=f5b08e96 lang=ja speed=1.00 text='あの、きょうは、とても、たのしかったですね……ありがとう'
23:40:07 INFO  voice.policy     [policy] check1 该不该出声 text='あの、きょうは、とても、たのしかったですね……ありがとう' scene=private_owner -> PASS
23:40:07 INFO  voice.policy     [policy] check2 服务在不在 -> PASS
23:40:07 INFO  voice.policy     [policy] check3 文本够不够 可读 23 字（下限 4）-> PASS
23:40:07 INFO  voice.policy     [policy] 三道全过 → 才允许翻译 → 才允许合成
23:40:08 INFO  voice.speak      [speak] 首音 990 ms（utterance=f5b08e96）
23:40:08 INFO  voice.speak      [speak] 使用虚拟输出（静音；口型/时基照常，自证/无设备场景）：(virtual/forced)
23:40:08 INFO  voice.speak      [speak] 播完 utterance=f5b08e96 interrupted=False played=5.46s frames=170 silent=True
     2  |      984 |      990 |     1500
23:40:08 INFO  voice.speak      [speak] utterance=9b04ebdb lang=ja speed=1.00 text='あの、きょうは、とても、たのしかったですね……ありがとう'
23:40:08 INFO  voice.policy     [policy] check1 该不该出声 text='あの、きょうは、とても、たのしかったですね……ありがとう' scene=private_owner -> PASS
23:40:08 INFO  voice.policy     [policy] check2 服务在不在 -> PASS
23:40:08 INFO  voice.policy     [policy] check3 文本够不够 可读 23 字（下限 4）-> PASS
23:40:08 INFO  voice.policy     [policy] 三道全过 → 才允许翻译 → 才允许合成
23:40:09 INFO  voice.speak      [speak] 首音 1020 ms（utterance=9b04ebdb）
23:40:09 INFO  voice.speak      [speak] 使用虚拟输出（静音；口型/时基照常，自证/无设备场景）：(virtual/forced)
23:40:09 INFO  voice.speak      [speak] 播完 utterance=9b04ebdb interrupted=False played=5.82s frames=181 silent=True
     3  |     1014 |     1020 |     1500
  PASS  真实 GSV · 30 字级：首音均值 1012 ms < 1500 ms（最差 1028 ms）
        rows_ms=[1028, 990, 1020]
        （注：S4 会先按分句上限切句——日语 ≤25 字、中文 ≤30 字——所以真实逐句更接近下面这行；本行只作参考，30 字级那行才是卡里的验收项）
  [真实 GSV · 分句上限内（25 字级）] 文本 25 字：きょうは、とても、たのしかったですね……ありがとう
  round | 合成(ms) | 首音(ms) | 预算(ms)
23:40:09 INFO  voice.speak      [speak] utterance=f30f2fe8 lang=ja speed=1.00 text='きょうは、とても、たのしかったですね……ありがとう'
23:40:09 INFO  voice.policy     [policy] check1 该不该出声 text='きょうは、とても、たのしかったですね……ありがとう' scene=private_owner -> PASS
23:40:09 INFO  voice.policy     [policy] check2 服务在不在 -> PASS
23:40:09 INFO  voice.policy     [policy] check3 文本够不够 可读 21 字（下限 4）-> PASS
23:40:09 INFO  voice.policy     [policy] 三道全过 → 才允许翻译 → 才允许合成
23:40:10 INFO  voice.speak      [speak] 首音 839 ms（utterance=f30f2fe8）
23:40:10 INFO  voice.speak      [speak] 使用虚拟输出（静音；口型/时基照常，自证/无设备场景）：(virtual/forced)
23:40:10 INFO  voice.speak      [speak] 播完 utterance=f30f2fe8 interrupted=False played=4.86s frames=152 silent=True
     1  |      834 |      839 |     1500
23:40:10 INFO  voice.speak      [speak] utterance=88e1a298 lang=ja speed=1.00 text='きょうは、とても、たのしかったですね……ありがとう'
23:40:10 INFO  voice.policy     [policy] check1 该不该出声 text='きょうは、とても、たのしかったですね……ありがとう' scene=private_owner -> PASS
23:40:10 INFO  voice.policy     [policy] check2 服务在不在 -> PASS
23:40:10 INFO  voice.policy     [policy] check3 文本够不够 可读 21 字（下限 4）-> PASS
23:40:10 INFO  voice.policy     [policy] 三道全过 → 才允许翻译 → 才允许合成
23:40:11 INFO  voice.speak      [speak] 首音 945 ms（utterance=88e1a298）
23:40:11 INFO  voice.speak      [speak] 使用虚拟输出（静音；口型/时基照常，自证/无设备场景）：(virtual/forced)
23:40:11 INFO  voice.speak      [speak] 播完 utterance=88e1a298 interrupted=False played=5.10s frames=159 silent=True
     2  |      941 |      945 |     1500
23:40:11 INFO  voice.speak      [speak] utterance=c1ec8f6a lang=ja speed=1.00 text='きょうは、とても、たのしかったですね……ありがとう'
23:40:11 INFO  voice.policy     [policy] check1 该不该出声 text='きょうは、とても、たのしかったですね……ありがとう' scene=private_owner -> PASS
23:40:11 INFO  voice.policy     [policy] check2 服务在不在 -> PASS
23:40:11 INFO  voice.policy     [policy] check3 文本够不够 可读 21 字（下限 4）-> PASS
23:40:11 INFO  voice.policy     [policy] 三道全过 → 才允许翻译 → 才允许合成
23:40:11 INFO  voice.speak      [speak] 首音 791 ms（utterance=c1ec8f6a）
23:40:11 INFO  voice.speak      [speak] 使用虚拟输出（静音；口型/时基照常，自证/无设备场景）：(virtual/forced)
23:40:11 INFO  voice.speak      [speak] 播完 utterance=c1ec8f6a interrupted=False played=3.98s frames=126 silent=True
     3  |      787 |      791 |     1500
        真实 GSV · 分句上限内（25 字级）：首音均值 858 ms / 最差 945 ms（预算 1500 ms；仅参考，不计 PASS/FAIL）rows_ms=[839, 945, 791]
------------------------------------------------------------------------------
S3b selfcheck: ALL PASS（1/1）· 真实 GSV 9880 可用；--real 用真实服务
```

> 对照说明（假 vs 真）：假服务只验证**链路/事件/时基/打断**；真实服务验证**参数、首音、权重/参考音频**。
> 真机差异两处已修：`aux_ref_audio_paths` 必须 `[]`（pydantic 400）；`parallel_infer=false` 后
> 30 字级首音从 1.23–1.56s 降到 **0.99–1.03s**（改前数据见 directive 讨论；改后见上表）。

### 3) 单测 `python tests\test_voice_gsv_s3b.py`（原样，38 条全 PASS，exit 0）

```text
  PASS  test_gsv_close_active_idempotent_when_idle（519 ms）
  PASS  test_gsv_close_active_unblocks_streaming_read（519 ms）
  PASS  test_gsv_payload_has_20_params_incl_list_aux（3 ms）
  PASS  test_gsv_probe_cache_30s（510 ms）
  PASS  test_gsv_probe_reports_three_specific_errors（3556 ms）
  PASS  test_gsv_speed_clamped_to_architecture_range（7 ms）
  PASS  test_gsv_tts_posts_20_params_and_returns_wav（520 ms）
  PASS  test_lip_envelope_uses_contracts_and_validates（0 ms）
  PASS  test_player_abort_stops_frames_quickly（40 ms）
  PASS  test_player_all_devices_dead_falls_back_to_silent_virtual（41 ms）
  PASS  test_player_lip_at_monotonic_30hz（28 ms）
  PASS  test_player_retries_default_device_once（64 ms）
  PASS  test_policy_check1_skips_before_probe_and_translate（0 ms）
  PASS  test_policy_check2_service_down（0 ms）
  PASS  test_policy_check3_too_short（0 ms）
  PASS  test_policy_extra_skip_phrases（0 ms）
  PASS  test_policy_fixed_short_phrases_never_voiced（0 ms）
  PASS  test_policy_normal_passes_all_three（0 ms）
  PASS  test_policy_three_checks_order_constant（0 ms）
  PASS  test_service_abort_during_synthesis_returns_fast_and_closes_http（531 ms）
  PASS  test_service_abort_without_speaking_is_noop（514 ms）
  PASS  test_service_service_down_skips_before_translate（2004 ms）
  PASS  test_service_skip_before_translate_and_synth（530 ms）
  PASS  test_splitter_limits_zh_30_ja_25（0 ms）
  PASS  test_splitter_merges_short_pieces（0 ms）
  PASS  test_splitter_signature_matches_s4（0 ms）
  PASS  test_splitter_splits_on_terminators_and_keeps_punctuation（0 ms）
  PASS  test_translate_aux_client_request_shape_and_cleaning（504 ms）
  PASS  test_translate_clean_translation（0 ms）
  PASS  test_translate_needs_translation（0 ms）
  PASS  test_translate_unavailable_raises_without_request（0 ms）
  PASS  test_tts_backend_protocol_and_frozen_signature（514 ms）
  PASS  test_tts_text_empty_implementation_and_switch（0 ms）
  PASS  test_viseme_closed_visemes_force_low_level（1 ms）
  PASS  test_viseme_schedule_covers_duration（0 ms）
  PASS  test_viseme_silence_zero_after_180ms（1 ms）
  PASS  test_viseme_text_mapping（0 ms）
  PASS  test_viseme_track_has_tail_and_zero_tail（1 ms）
voice S3b tests: ALL PASS（38 条）
```

### 4) `TtsBackend` 冻结签名机器核对（`isinstance` + 逐成员签名比对）

```text
TtsBackend 成员： ['abort', 'available', 'name', 'prepare', 'selfcheck', 'speak', 'subscribe']
实现缺失： []
isinstance(impl, TtsBackend) = True
  subscribe: protocol(self, on_event: 'EventListener') -> 'None'  impl(self, on_event: 'EventListener') -> 'None'  一致
  prepare: protocol(self) -> 'list[str]'  impl(self) -> 'list[str]'  一致
  speak: protocol(self, req: 'SpeakRequest') -> 'None'  impl(self, req: 'SpeakRequest') -> 'None'  一致
  abort: protocol(self, utterance_id: 'str' = '', reason: 'str' = '') -> 'None'  impl(self, utterance_id: 'str' = '', reason: 'str' = '') -> 'None'  一致
  selfcheck: protocol(self) -> 'list[str]'  impl(self) -> 'list[str]'  一致
  name: protocol=property impl=property 一致
  available: protocol=property impl=property 一致
实现上的公开可调用成员： ['abort', 'prepare', 'selfcheck', 'speak', 'subscribe']
TtsBackend 冻结签名核对：PASS（6 成员逐字一致，未加协议方法；私有 _shutdown 仅供自证收尾）
```

## 卡在哪

1. **翻译没有真实 LLM key**（`app/config.json` 不存在、环境无 `BANDORIPET_LLM_*`/`DEEPSEEK_API_KEY`）：
   `translate.py` 真实现已就绪（OpenAI 兼容、提示词照抄 `voice-flow.md` §①、清洗前缀/引号/围栏），
   自证用假翻译器证明「链路通 + 跳过发生在翻译前」。给 key（或本地端点）即能跑真翻译，不需要改代码。
2. **真实声卡回放未做专项取证**：本机有输出设备，但 selfcheck 的口型/时基用「虚拟输出」保证确定性，
   真实 `sounddevice.OutputStream` 路径只做了单测级验证（假 sd 模块：设备被占 → 切默认重试一次成功；全挂 → 静音降级不崩）。
   需要一个能听声音的联调窗口确认「无爆音/无重叠」——这属于 M2 联调，不是本分支代码缺口。
3. **`probe_env.py` 的 PASS 是首脑 D-002 的证据**（`tools/probe_env.py` 归首脑/不归我写）；我复测依赖版本一致
   （requests 2.34.2 / sounddevice 0.5.6 / soundfile 0.14.0 / numpy 2.5.5）。
4. **真 GSV 服务现在还在跑**（PID 27392，占 GPU ~3.7 GB，日志 `.s3b-tmp/gsv-server.log`）。不用可 `Stop-Process -Id 27392`；
   M2 联调前留着也行（权重/参考音频已由 prepare() 设好）。
5. 真机首音依赖 `voices.json` 的 `parallel_infer=false`（首脑已落盘）：如果哪天被改回 true，30 字级会回到 ~1.3–1.6s，
   仍可用但余量变小；我代码里**没有写死**，完全读 `voices.json`。

## 下一步

1. 首脑给 LLM key / 本地端点 → 跑一次真中→日翻译 + 真 GSV 出声（只差配置，不改代码）。
2. S4 接线：`brain/ports.py` 的临时 `split_sentences` 换成 `from host.voice.splitter import split_sentences`（同签名）；
   `TtsBackend` 用 `create_tts_backend(cfg)` + `await prepare()`。
3. S6 接线：事件回调里用 `lip_envelope(character, frame)` 转 `pet.lip` 发总线（S3b 不直连总线）；宿主在 TTS 开始/结束时调 S3a 的 `set_paused`。
4. S7：填 `tts_text._apply_rules()`（把 `ENABLED=True`），规则只作用于朗读轨。
5. M2 联调：真实声卡回放（爆音/重叠/口型对齐）+ 夜间长跑；GSV 真实服务的超时/重启恢复（本分支已把失败都降级成「只出文字」）。

---

# 补充修复（2026-11-17 00:05 · D-002 之后 · 真 key 实测缺陷）

> 首脑在真 LLM key 下用 S6 实测发现：`translate.py` 的 `max_tokens=400` 被 deepseek-flash 的
> `reasoning_content` 吃光 → `content=''` → 整句 `SKIP stage=translate 翻译返回空内容` → 整条语音链静音。
> **只改 `host/voice/translate.py` + `tests/test_voice_gsv_s3b.py`**（未碰 shared/resources/brain/main/其它 voice 文件）。

## 做了什么

1. **默认关思考**：请求体带 `thinking={"type":"disabled"}`；网关不认该字段返回 400 时**自动去掉字段重试一次**
   （不因此整句失败），并在 `last_debug.thinking_rejected` 留痕。
2. **空译文不再静默 SKIP**：`content` 空（无论 `finish_reason=length` 还是只有 `reasoning_content`）→
   记 **WARNING**（`finish_reason` / `completion_tokens` / `只有 reasoning=`）→ **自动重试一次**
   （关思考 + `max_tokens` 提到 2000）；仍空才抛 `TranslateError`，消息里带上面三项，
   上层 `service_speak` 的 skip 日志因此能显示「翻译失败（原因…）」而不是「不需要翻译」。
3. **`max_tokens` 从配置读**：`voice.translate_max_tokens`，缺省 **800**（`DEFAULT_MAX_TOKENS`），不再写死 400；
   `RETRY_MAX_TOKENS=2000`；新增 `last_debug` 只读诊断属性。
4. 单测 +3 条（38→**41 条全 PASS**）：① 只返回 reasoning → 重试后成功（并断言两次请求的 max_tokens/thinking 与配置键读取）；
   ② 重试仍空 → WARNING + 可读失败原因；③ 网关 400 拒绝 thinking 字段 → 去掉后重试成功。

## 自证输出

### 真 key 真实中→日翻译（`AuxLlmTranslator`，原样）

```text
==============================================================================
① 配置默认（deepseek-chat / 800 / 关思考）
  model=deepseek-chat  endpoint=https://api.deepseek.com/v1  max_tokens=800  disable_thinking=True
==============================================================================
00:03:15 INFO  voice.translate [translate] zh='今天也辛苦了，早点休息吧。' → ja='きょうもおつかれさま……はやくやすんでね……かも'（第 1 次：max_tokens=800 thinking=True）
  [    955 ms] zh='今天也辛苦了，早点休息吧。'
               ja='きょうもおつかれさま……はやくやすんでね……かも'
               debug={'attempt': 1, 'max_tokens': 800, 'thinking': True, 'thinking_rejected': False, 'finish_reason': 'stop', 'completion_tokens': 17, 'reasoning_only': False}
00:03:15 INFO  voice.translate [translate] zh='那个……明天要不要一起去看Morfonica的练习？' → ja='あ、あの……明日、一緒にMorfonicaの練習、見に行かない……かも？'（第 1 次：max_tokens=800 thinking=True）
  [    680 ms] zh='那个……明天要不要一起去看Morfonica的练习？'
               ja='あ、あの……明日、一緒にMorfonicaの練習、見に行かない……かも？'
               debug={'attempt': 1, 'max_tokens': 800, 'thinking': True, 'thinking_rejected': False, 'finish_reason': 'stop', 'completion_tokens': 22, 'reasoning_only': False}
00:03:16 INFO  voice.translate [translate] zh='对不起，我刚才有点走神了。' → ja='あ、あの…ごめん……さっきちょっとぼーっとしてた……かも。'（第 1 次：max_tokens=800 thinking=True）
  [    892 ms] zh='对不起，我刚才有点走神了。'
               ja='あ、あの…ごめん……さっきちょっとぼーっとしてた……かも。'
               debug={'attempt': 1, 'max_tokens': 800, 'thinking': True, 'thinking_rejected': False, 'finish_reason': 'stop', 'completion_tokens': 23, 'reasoning_only': False}

==============================================================================
② deepseek-flash + max_tokens=400 + 默认关思考（旧配置的模型/预算）
  model=deepseek-flash  endpoint=https://api.deepseek.com/v1  max_tokens=400  disable_thinking=True
==============================================================================
00:03:17 INFO  voice.translate [translate] zh='今天也辛苦了，早点休息吧。' → ja='きょうもおつかれさま……はやくやすんでね……かも'（第 1 次：max_tokens=400 thinking=True）
  [    630 ms] zh='今天也辛苦了，早点休息吧。'
               ja='きょうもおつかれさま……はやくやすんでね……かも'
               debug={'attempt': 1, 'max_tokens': 400, 'thinking': True, 'thinking_rejected': False, 'finish_reason': 'stop', 'completion_tokens': 17, 'reasoning_only': False}
00:03:17 INFO  voice.translate [translate] zh='那个……明天要不要一起去看Morfonica的练习？' → ja='あ、あの……明日、一緒にMorfonicaの練習、見に行かない……かも？'（第 1 次：max_tokens=400 thinking=True）
  [    599 ms] zh='那个……明天要不要一起去看Morfonica的练习？'
               ja='あ、あの……明日、一緒にMorfonicaの練習、見に行かない……かも？'
               debug={'attempt': 1, 'max_tokens': 400, 'thinking': True, 'thinking_rejected': False, 'finish_reason': 'stop', 'completion_tokens': 22, 'reasoning_only': False}

==============================================================================
③ deepseek-flash + 400 + 不关思考（复现 reason 吃光预算 → 自动重试）
  model=deepseek-flash  endpoint=https://api.deepseek.com/v1  max_tokens=400  disable_thinking=False
==============================================================================
00:03:20 WARNING voice.translate [translate] 空译文（第 1 次，max_tokens=400，thinking=False）：finish_reason='length' completion_tokens=400 只有 reasoning=True → 自动重试（关思考 + max_tokens 提到 2000）
00:03:21 INFO  voice.translate [translate] zh='今天也辛苦了，早点休息吧。' → ja='あ、あの…今日もお疲れさま……。は、早めに休んだほうがいい……かも。'（第 2 次：max_tokens=2000 thinking=True）
  [   3618 ms] zh='今天也辛苦了，早点休息吧。'
               ja='あ、あの…今日もお疲れさま……。は、早めに休んだほうがいい……かも。'
               debug={'attempt': 2, 'max_tokens': 2000, 'thinking': True, 'thinking_rejected': False, 'finish_reason': 'stop', 'completion_tokens': 27, 'reasoning_only': False}
00:03:24 WARNING voice.translate [translate] 空译文（第 1 次，max_tokens=400，thinking=False）：finish_reason='length' completion_tokens=400 只有 reasoning=True → 自动重试（关思考 + max_tokens 提到 2000）
00:03:25 INFO  voice.translate [translate] zh='那个……明天要不要一起去看Morfonica的练习？' → ja='あ、あの……明日、一緒にMorfonicaの練習、見に行かない…かも？'（第 2 次：max_tokens=2000 thinking=True）
  [   3990 ms] zh='那个……明天要不要一起去看Morfonica的练习？'
               ja='あ、あの……明日、一緒にMorfonicaの練習、見に行かない…かも？'
               debug={'attempt': 2, 'max_tokens': 2000, 'thinking': True, 'thinking_rejected': False, 'finish_reason': 'stop', 'completion_tokens': 22, 'reasoning_only': False}
```

> 结论：① 配置默认 **680–955 ms**，第 1 次即成功；② 把模型/预算换回旧配置（flash+400）**只要关思考就 599–630 ms 成功**；
> ③ 极端复现（flash+400+允许思考）第一次确实 `finish_reason=length / completion_tokens=400 / 只有 reasoning=True`，
> **自动重试救回**（+3.6–4.0 s，含第一次的 3.2 s 白花）。触发条件已闭环。

### 单测（41 条全 PASS，exit 0；只列新增 3 条 + 总数）

```text
  PASS  test_translate_empty_after_retry_warns_and_raises_readable_error（514 ms）
  PASS  test_translate_empty_content_with_reasoning_retries_and_succeeds（517 ms）
  PASS  test_translate_thinking_field_rejected_then_retried_without（506 ms）
  ...
voice S3b tests: ALL PASS（41 条）
```

### 回归（没动别人的文件）

```text
python -m host.voice.selfcheck_s3b --all → S3b selfcheck: ALL PASS（26/26）· 真实 GSV 9880 可用
```

## 卡在哪

- 无阻塞。唯一留下的是**成本/延迟**：空译文重试会让该句多花一次 LLM 调用（实测第一次 ~3.2 s 白花）。
  默认配置（关思考 + 800）已不再触发；若以后把 `voice.translate_max_tokens` 调小或网关不支持
  `thinking` 字段，重试路径仍能兜住（只慢，不静音）。
- `voice.translate_max_tokens` 目前**不在 `shared/config.py` 的 DEFAULTS 里**（shared 归首脑，我没动）：
  代码缺省 800；要调就在 `app/config.json` 加 `"voice": {"translate_max_tokens": …}`，`cfg.get` 能读到。

## 下一步

- 首脑若要把 `voice.translate_max_tokens` 写进 `shared/config.py` DEFAULTS（可选，纯默认值，不改行为）→ 由首脑改；
- S6 真链路复测四组对照（A/B/C/D）确认「不再静音」；其余同上一轮「下一步」。

---

# 第三轮（2026-11-17 00:25 · 首脑纠偏：口型**改成移植 BandoriPet**，不重写）

> 用户指出「口型直接套 BandoriPet 架构，不用另造轮子」；首脑判定口型应属 **T1 移植型**，
> 我上一轮自研的 `viseme.py` 算法（时间均摊 / rms 裁剪 / 180ms 硬归零 / 尾部零帧）**全部作废**，
> 本轮改成移植 `dig/app-320/tts_manager.py`（BandoriPet，GPL-3.0，NOTICE 已声明）。

## 做了什么（移植清单，diff 依据）

**只新写接口壳，算法逐字照抄、系数一个没改**：

| 本文件（`host/voice/`） | 源文件 `dig/app-320/tts_manager.py` | 处理 |
|---|---|---|
| `viseme._WORD_RE` | :28 | 逐字搬 |
| `viseme._VISEME_POSES` | :257 | 逐字搬（`VISEME_TARGETS` 同对象） |
| `viseme.estimate_viseme_units` | :267 `_estimate_viseme_units` | 逐字搬（仅改公开名） |
| `viseme.latin_word_visemes` | :289 `_estimate_latin_word_visemes` | 逐字搬（改名） |
| `viseme.kana_visemes` | :322 `_estimate_kana_visemes` | 逐字搬（改名） |
| `viseme.estimate_units_per_second` | :341 `_estimate_units_per_second` | 逐字搬（改名） |
| `LipSyncState.prepare_lip_sync_text` | :767 | 逐字搬（保留 `_state_lock=RLock`） |
| `LipSyncState.allocate_chunk_visemes` | :797 | 逐字搬 |
| `LipSyncState.feed_audio` | :847 `_audio_callback` 的**能量/口型段** | 只搬这段：`level=max(level,min(max(rms*4.0,peak*0.35),0.55))` + `_update_mouth_pose_for_range`；音频拷贝/队列填充留在 `player.py`（我们已有） |
| `LipSyncState._update_mouth_pose_for_range` | :880 | 逐字搬（`start_frame+frames//2` 探针） |
| `LipSyncState.emit_level` | :892 `_emit_level` | 逐字搬：`level*=0.55`、闭口 `min(level*0.2,0.04)`、`activity=min(1,level/0.18)`、`mouth_form=base*max(0.25,activity)`；**只去掉** Qt 信号 emit 与 queue-done 记账，改成返回 `LipPose(level, mouth_open, mouth_form)` |

**新写的接口壳（唯一允许新写部分，已标在文件里）**：

| 壳 | 为什么 |
|---|---|
| `LipSyncState.begin_chunk(frame_count, rate, text, language)` | 我们「一句音频 = 一块」：把 `prepare_lip_sync_text` + `_allocate_chunk_visemes` 串成一次调用 |
| `LipSyncState.feed_audio(chunk)` | 把原 `_audio_callback` 里的能量/口型段抽成回调线程可调的方法（音频拷贝留在 player） |
| `LipSyncState.emit_level()` | 原 `_emit_level` 去掉 Qt 信号/队列判定后的纯函数形态；done 判定移到 player（`audio送完 + chunk播完 + level<0.01` → 发 `(0,0)` 收尾） |
| `allocate_visemes()` / `pose_name()` | 自证/单测的只读查询壳（分类帧用） |
| `Player` 的 `at`/33 ms/首帧门控/null sink | 事件壳与调度（首脑点名允许新写）：`at=已播采样数/sample_rate`、等 `已播>0` 才发首帧、33 ms 定时、`mute` |
| `translate.py` 的空译文重试 | 上一轮已验收，本轮未动 |

**删掉的自研件**（换引擎 diff 时注意）：`build_track` / `VisemeSpan` / `viseme_schedule` / `viseme_at` /
`text_visemes` / 静音 180ms 硬归零 / 句尾补零帧 —— 全部替换为上面 BandoriPet 移植件。
`player.py` 同步变化：环形采样缓冲（任意 PortAudio 块长都能喂，修了真实设备「请求 256 帧、回调却给 1280 帧」的
音频丢帧隐患）、`OutputStream(latency="low")`、null sink（`voice.mute` / `BANDORIPET_NO_AUDIO=1`）、
33 ms 定时 + 首帧门控 + `at` 实际位置 + 收尾 `(0,0)`。
`service_speak.py`：把 TTS 日语文本按假名判成 `language="japanese"`（原 `_estimate_units_per_second` 8/s），
`voice.mute` 解析成 player 的 null sink，并记录 muted/null sink 日志。

**静音开关（用户投诉「测试语音直接外放」）**
- 键名：**`voice.mute`**（布尔，缺省 false；请首脑加到 `shared/config.py` DEFAULTS —— 我没动 shared/**）；
- 环境变量：`BANDORIPET_NO_AUDIO=1`（`1/true/yes/on`）命中同样走 null sink；
- 自证默认 **null sink**（口型/时基照常、不出声）；只有显式 `--lip-dump --real-audio` 才真写设备。

## 接口变了什么

- **契约零改动**（`shared/**` 一个字节没动；`pet.lip` 仍走 `contracts.pet_lip`）。
- `host.voice.viseme` 对外 API 变了（只影响我自己的 player/tests/selfcheck，已全部同步）：
  `LipSyncState` + `allocate_visemes` + pose 表；旧的 `build_track/viseme_schedule/...` 删除。
- `Player.play()` 新增 `language: str = ""` 参数（口型单元速率用；service_speak 传 `"japanese"`）。
- `voice.mute` / `BANDORIPET_NO_AUDIO` 见上（键名给首脑）。
- 真机 `at` 修复（首脑根因 a）：**首帧不提前发**（等 `已播采样数>0`，`at` 用那一刻位置，不再名义 0）；
  帧间隔由 33 ms 定时器 + 实际播放位置决定（不再 `seq/30`）；音频结束后的收尾帧按 33 ms 延续时基，
  最后一帧 `(0,0)`。

## 自证输出

### ① `--lip-dump --real-audio`（**真实设备**，原样；BandoriPet 移植件）

```text
自证 4 · --lip-dump：移植 BandoriPet 口型（抬升即时 / ~100ms 衰减 / aa·iy·uw form / at=实际播放位置）
        音频输出：真实设备（--real-audio）
00:22:48 INFO  voice.speak      [speak] 首音 227 ms（utterance=6a87c83a）
00:22:49 INFO  voice.speak      [speak] 播完 utterance=6a87c83a interrupted=False played=1.30s frames=49
  播放墙钟 1.94 s；共 49 帧（移植版：33 ms 定时发帧）
  seq |    at(s) |  Δat(ms) | level | form 
    0 |  0.0160 |        - | 0.550 | +0.00      ← 抬升即时（首帧就 0.55）
    1 |  0.0480 |     32.0 | 0.550 | +0.00
    2 |  0.0800 |     32.0 | 0.550 | +0.00
    3 |  0.1120 |     32.0 | 0.550 | +0.00
    4 |  0.1440 |     32.0 | 0.495 | +0.82      ← iy（咧唇）
    5 |  0.1760 |     32.0 | 0.495 | +0.82
    6 |  0.2080 |     32.0 | 0.495 | +0.82
    7 |  0.2400 |     32.0 | 0.495 | +0.82
    8 |  0.2720 |     32.0 | 0.495 | -1.00      ← uw（圆唇）
    9 |  0.3200 |     48.0 | 0.495 | -1.00
   10 |  0.3360 |     16.0 | 0.495 | -1.00
   11 |  0.3840 |     48.0 | 0.495 | -1.00
   12 |  0.4160 |     32.0 | 0.495 | +0.00      ← aa（0.00）
   13 |  0.4480 |     32.0 | 0.272 | +0.00
   ...
   43 |  1.3990 |     33.0 | 0.018 | +0.00      ← 音频结束后的收尾衰减（×0.55/帧）
   44 |  1.4320 |     33.0 | 0.010 | +0.00
   45 |  1.4650 |     33.0 | 0.006 | +0.00
   46 |  1.4980 |     33.0 | 0.003 | +0.00
   47 |  1.5310 |     33.0 | 0.002 | +0.00
   48 |  1.5640 |     33.0 | 0.000 | +0.00      ← 收尾 (0,0)
  PASS  首帧 at 来自实际播放位置（>0，不许名义 0）
        first_at=0.0160s（回调产出后的位置）
  PASS  at 同句单调递增（不倒退）
        first=0.0160 last=1.5640 frames=49
  PASS  at 相邻差值 ≈ 33 ms（真实播放节奏，非 seq/30）
        Δat min=4.0 / med=32.0 / max=48.0 ms（验收：max 不得超 ~50 ms）
  PASS  seq0→seq1 间隔 < 60 ms（不许 200ms+ 空档）
        seq0→seq1 = 32.0 ms
  PASS  at 不是 seq/30 名义时间（多数帧偏离名义值）
        47/49 帧偏离 seq/30
  PASS  seq 从 0 连续（句内帧号）
        seq=0..48，共 49 帧
  PASS  抬升即时：首帧 mouth_open 就 ≥ 0.3（不是从 0 缓慢爬）
        前 3 帧 mouth_open=[0.55, 0.55, 0.55]
  PASS  收尾 ~100 ms 衰减：音频结束后 mouth_open 单调递减（×0.55/帧）
        audio_end 后帧数=8 opens=[0.04, 0.0333, 0.0183, 0.0101, 0.0055, 0.003]
  PASS  收尾 ~100 ms 后 mouth_open 已很小（≤0.02）
        100ms 后 max_open=0.01830125000000001
  PASS  收尾最后一帧 = (0.0, 0.0)（原 mouth_pose_changed.emit(0,0)）
        last=(0.0, 0.0)
  PASS  aa/iy/uw 三种 form 差异可辨（目标 0.00 / +0.82 / -1.00）
        aa=0.0 iy=0.82 uw=-1.0（原 _VISEME_POSES）
  PASS  闭口音 level ≤ 0.04 且非恒零（随音量微动）
        mbp 帧数=29 max=0.04 非零取值=[0.0, 0.0001, 0.0002, 0.0003, 0.0005, 0.0009]
  PASS  文本兜底：viseme 空但音频有能量 → mouth_open>0 且 form=0（neutral）
        mouth_open=0.495 mouth_form=0.000
  PASS  pet.lip 用 contracts.pet_lip 构造、过 validate()、可往返
        problems=[] 样例={"v":2,"type":"pet.lip","ts":1794846169.95,"payload":{"character":"mashiro","level":0.55,"form":0.0,"at":0.016,"seq":0}}
------------------------------------------------------------------------------
S3b selfcheck: ALL PASS（14/14）· 真实 GSV 9880 未起/不可用；其余自证用内置假服务；音频=真实设备（--real-audio）
```

> 说明：`Δat min=4.0ms` 是真实设备回调成批投递（MME/WASAPI 周期里连续回调）+「音频结束→收尾帧」
> 交界的正常抖动；**max=48ms（<50）、seq0→seq1=32ms（<60）、中位数 32ms**，首帧空档已从 200ms+ 修掉。

### ② `--lip-dump`（默认 **null sink**，不出声）

```text
S3b selfcheck: ALL PASS（14/14）· ... 音频=null sink（不出声，口型/时基照常）
  PASS  at 相邻差值 ≈ 33 ms  Δat min=32.0 / med=32.0 / max=37.3 ms
  PASS  seq0→seq1 = 32.0 ms；抬升即时 [0.55,0.55,0.55]；收尾 (0,0)；aa/iy/uw=0.0/0.82/-1.0
```

### ③ 单测 `python tests\test_voice_gsv_s3b.py`（45 条全 PASS，exit 0）

```text
voice S3b tests: ALL PASS（45 条）
# 其中移植锁定用例：test_viseme_poses_match_bandoripet_table / test_viseme_text_mapping_ported /
# test_viseme_allocate_chunk_visemes_ported / test_viseme_emit_level_peak_hold_ported /
# test_viseme_closed_mbp_small_but_not_constant / test_viseme_text_fallback_neutral_from_audio /
# test_viseme_stop_condition_ported / test_player_at_matches_real_playback_position /
# test_player_tail_ends_with_zero_pose / test_player_null_sink_mute_switch
```

### ④ 回归

```text
python -m host.voice.selfcheck_s3b --all → S3b selfcheck: ALL PASS（33/33）· 音频=null sink
```

## 卡在哪

1. **真实设备 Δat 有 ±16 ms 抖动**（min 4 / med 32 / max 48ms）：来源是 PortAudio 回调成批投递
   （MME 周期 ~10–30ms）与定时器抖动，不是 `seq/30` 名义推进；首脑口径 max<~50ms、seq0→seq1<60ms 均满足。
   若要更平滑，只能换 WASAPI 低延迟设备（产品默认设备是用户环境决定；`voice.device` 可配）。
2. **`voice.mute` 还没进 `shared/config.py` DEFAULTS**：代码用 `cfg.get("voice.mute", False)` 读，
   密钥加进去即可生效；`BANDORIPET_NO_AUDIO=1` 已可用（本轮自证默认 null sink 就是走它）。
3. **真 GSV 9880 当前没起**：本轮口型自证用假 GSV 的固定 wav（口型算法与音频来源无关）；
   真合成那轮（`--latency --real`）之前已验收，如服务重启可复跑。

## 下一步

1. S6 接线：`lip_envelope()` → `pet.lip`；S2 按 `at` 排程（本分支已保证 `at`=实际播放位置、间隔≈33ms、收尾 `(0,0)`）。
2. M2 真机联调：真实声卡回放 + 真实 GSV 短句，确认 pet 侧不再「全判迟到」。
3. 首脑把 `voice.mute` 写入 `shared/config.py` DEFAULTS（默认 false）；其余同前。

---

已读 D-006g（语音卫生/朗读轨）@ 2026-11-17 19:44，执行 task-6

# S7 语音卫生（2026-11-17 19:44 · D-006g · task-6）

> 用户真机反馈（19:36）：「**语音**结巴和「かも」口癖还是经常出现，估计是传给 TTS 的指示和翻译出了问题」。
> 根因已由首脑核实：翻译提示词**主动要求**加结巴/省略号/句尾かも（翻译层人为制造），朗读轨
> `tts_text` 还是空实现，文本轨残留「那个……」独立句。本轮只改 3 个产品文件 + 2 个测试
> （写作用域见 task-6）；**人设 / `resources` spec / `shared` 未动**，`service_speak.py` 接线没改。

## 做了什么

1. **`host/voice/translate.py`：改提示词（核心修复）**。删掉 §① 第 3 条「用真白的口吻：结巴
   『あ、あの…』、惊呼『えっ…！？』、省略号『……』、句尾『…かも』」这条**主动加口癖**的指令
   （真机日志 `run-20261117-193239.log` @19:33 铁证：中文原文没有任何停顿/かも，日语却每句都带）。
   改成**忠实翻译**导向：不得自行添加结巴 / 填充词 / 多余省略号 / 句尾かも，只在中文原文确有
   停顿迟疑时才用省略号，原文有「吧 / 可能 / 也许」才可译出不确定语气；保留「完整翻译、只输出
   日语、自然口语（别用完整です・ます腔）、称呼读法」。文件头注明**已获首脑批准修改**（用户 19:36
   反馈裁决）与原规则误伤点（`resources/tts/spec/voice-flow.md` §① 的同步由首脑做）。
2. **`host/voice/tts_text.py`：实装朗读轨归一化（`ENABLED=True`，S7 空实现 → 规则）**，只作用于
   喂 TTS 的日语文本（聊天文字不动）：
   - 句首填充词**逐轮剥离**：`あ、あの…` / `あの…` / `えっと` / `あのー` / `その…` / `えっ…` 等；
     只有填充词后面跟标点/省略号/空白才剥（`あの子` `あの日の` 这类正文不误伤）；
   - 省略号统一并收敛：`…` / `……` / `・・・` → `……`，句首与标点后紧贴的多余省略号去掉，
     **每句最多 1 个**（与文本轨 `clean_reply` 口径一致）；
   - 重复假名结巴收敛：`じゅ…じゅ` → `じゅ`、`じゅじゅ` → `じゅ`（`いい` / `そうそう` 等正常词不动）；
   - **かも 上限**：同句里句尾式「かも」最多 1 次（超出去掉后面多余的；**不删光**，保留辨识度；
     `かもしれない` 这种正常语法不算口癖）；
   - 兜底：规则后为空/只剩标点 → 返回原文（绝不把整句吞掉）；规则可关（`ENABLED` / `enabled=`）。
3. **`host/brain/postprocess.py`：文本轨补规则**（用户 01:46 裁决 **C 单轨**，文本轨也压，已授权）。
   新增 `_FILLER_ELLIPSIS_RE`：填充词后跟**省略号/句末**（`.那个……` / `，那个…` / 独立句「那个……」）
   也整段去掉（保留前面标点）；旧 `_LEADING_FILLER_RE` / `_INLINE_FILLER_RE` **保留不动**；
   继续保证「诶 / 欸」不算填充词。
4. **测试**：`tests/test_voice_gsv_s3b.py` 45 → **48 条全 PASS**（新增 tts_text 三组规则断言、
   翻译提示词的忠实性断言、S3b 集成断言「喂给 TTS 的确实是归一化后文本」）；
   `tests/test_brain_s4.py` **全 PASS**（新增 `test_postprocess_filler_before_ellipsis_and_sentence_end`：
   真机残留独立句、诶/欸不误删、正常指示代词不动、幂等）。
5. **量化（S7 协议：固定 6 句 × 4 指标 × 3 轮，真模型）**：见下。临时脚本
   `app/.s7-tmp/quant_s7.py`（不进产品路径）；真调用 36 次（≤40）。

## 接口变了什么

- **契约 / 事件 / 接线零改动**（`shared/**`、`service_speak.py` 一个字节没动；
  `normalize_for_tts` 签名不变，`service_speak.py:283` 既有接线开开关即生效）。
- `tts_text.ENABLED`：`False` → **`True`**（S7 规则生效）；公开 API 仍只有
  `ENABLED` / `normalize_for_tts` / `is_enabled`，新增规则常量均为私有。
- `translate.TRANSLATE_PROMPT` 文本变了（语义：主动加口癖 → 忠实翻译）；请求形态 / 清洗 / 空译文
  重试逻辑未变（`_build_payload` 仍取该常量，老测试照过）。
- `postprocess` 新增私有 `_FILLER_ELLIPSIS_RE`（`clean_reply` 多一步），对外签名不变。

## 自证输出

### ① 量化：固定 6 句 × 4 指标 × 3 轮（真模型；`app/.s7-tmp/quant_s7.py` 原样输出节选）

```text
==============================================================================
S7 量化：固定 6 句 × 4 指标 × 3 轮 · 真模型翻译（复用 host/voice/translate.py 真实路径）
==============================================================================
model=deepseek-chat  endpoint=https://api.deepseek.com/v1  api_key=*******************************ec99  max_tokens=800  temperature=0.3
轮数=3  句数=6  真模型调用预算=6×3×2=36 次（统计口径：HTTP POST 次数）

## 4 指标对照（省略号率/结巴率 = 命中的句数 ÷ 成功翻译句数）

| 版本 | 平均字数 | 省略号率 | 结巴率 | 句尾かも条数 | かも总出现次数 |
|---|---|---|---|---|---|
| 旧 prompt（原文） | 27.1 | 100%（18/18） | 83%（15/18） | 15 | 15 |
| 新 prompt（忠实翻译） | 18.3 | 17%（3/18） | 17%（3/18） | 0 | 3 |
| 旧 prompt + tts_text 归一化 | 22.7 | 100%（18/18） | 0%（0/18） | 15 | 15 |
| 新 prompt + tts_text 归一化 | 17.6 | 0%（0/18） | 0%（0/18） | 0 | 3 |

真模型 HTTP POST 次数 = 36（预算 ≤40；总耗时 25.1s，平均 696 ms/次）
```

> 读法：主修复靠**提示词**（句尾かも 15 → 0、省略号率 100% → 17%、结巴率 83% → 17%、
> 平均字数 -32%）；`tts_text` 是**确定性兜底**：旧 prompt 的输出即使还在，归一化后结巴率也压到 0%
> （省略号/かも 按协议「每句最多 1 个，不删光」，所以旧 prompt+归一化仍保留 1 个省略号/句尾かも）。
> 新 prompt 残留的 3/18 省略号与 17% 结巴全部来自原句本身就有「那个……」的第 4 句（带停顿），
> 归一化后 → 0%。

### ② 6 条 after 样例（新 prompt 第 1 轮，原样 → 归一化；「还是不是她」留用户判断）

```text
[普通寒暄] zh=浅仓同学，晚上好。
  ja(新)   = 浅倉さん、こんばんは。
  归一化后 = 浅倉さん、こんばんは。    原始标记: 无
[问句] zh=今天上课累不累？
  ja(新)   = 今日の授業、疲れた？
  归一化后 = 今日の授業、疲れた？    原始标记: 无
[带「吧/可能」] zh=明天可能会下雨吧。
  ja(新)   = 明日は雨が降るかもしれないね。
  归一化后 = 明日は雨が降るかもしれないね。    原始标记: 无
[带停顿] zh=那个……我今天，有点不太舒服。
  ja(新)   = あの……今日、ちょっと体調がよくないんだ。
  归一化后 = 今日、ちょっと体調がよくないんだ。    原始标记: 省略号、结巴
[无表情句] zh=我知道了。
  ja(新)   = わかった。
  归一化后 = わかった。    原始标记: 无
[长句] zh=浅仓同学，明天要不要一起去看看Morfonica的练习？听说她们在准备新的演出。
  ja(新)   = 浅倉さん、明日一緒にMorfonicaの練習を見に行かない？新しい演奏の準備をしてるって聞いたよ。
  归一化后 = 浅倉さん、明日一緒にMorfonicaの練習を見に行かない？新しい演奏の準備をしてるって聞いたよ。    原始标记: 无
```

同一脚本里**旧 prompt 第 1 轮**的复现（对照，证明根因就是翻译层加的）：

```text
[普通寒暄] ja(旧) = あ、あの…浅倉さん、こんばんは……
[问句]     ja(旧) = あ、あの…今日の授業、疲れた……かも？
[带「吧」] ja(旧) = あ、あの…明日は雨が降る……かも。
[带停顿]   ja(旧) = あ、あの……わたし、今日、ちょっと具合がよくない……かも。
[无表情]   ja(旧) = わ、わかった……かも
```

> 对照：新 prompt 的 3 次「かも」全部是第 3 句原文「可能」的忠实译法（`かもしれない`，句中语法），
> **不是**句尾口癖（句尾かも 0 条）；第 4 句开头的「あの……」是忠于原文「那个……」，
> 朗读前被 `tts_text` 剥掉 —— 文本保留人设、朗读轨收敛，两层各司其职。

### ③ 单测（两条命令原样，均 exit 0）

```text
> python tests\test_voice_gsv_s3b.py
voice S3b tests: ALL PASS（48 条）

> python tests\test_brain_s4.py
brain tests: ALL PASS
```

### ④ 量化断言（脚本内置，原样）

```text
## 量化断言
  PASS  新 prompt 平均字数不高于旧 prompt
  PASS  新 prompt 省略号率不高于旧 prompt
  PASS  新 prompt 结巴率不高于旧 prompt
  PASS  新 prompt 句尾かも条数不高于旧 prompt
  PASS  归一化后省略号率 ≤ 原始
  PASS  归一化后结巴率 ≤ 原始
  PASS  归一化后句尾かも条数 ≤ 原始
  PASS  真模型 POST 次数 ≤40
  PASS  36 条翻译全部成功

S7 量化：ALL PASS
```

## 卡在哪

1. **「わ、わかった」这类「假名 + 顿号 + 同音」结巴不在本轮朗读轨规则内**：task-6 只要求收敛
   「同假名 + 省略号」与「连续同假名」两种；旧 prompt 会产出这种（样例见上），**新 prompt 已不产生**。
   若真机仍听到，下一轮可加 `([ぁ-ん])、(?=\1)`（确定性、零误伤，本轮按任务边界未扩）。
2. **归一化是「上限收敛」不是「删光」**：每句最多 1 个省略号、1 次句尾かも（她的辨识度）。
   所以「旧 prompt + 归一化」行仍保留 100% 省略号 / 15 条かも —— 这是规则语义（兜底只保证
   不结巴、不刷屏），主修复仍靠提示词（新 prompt 原文句尾かも = 0）。
3. **「还是不是她」需要用户人工判断**：本轮只给确定性（规则）与量化（真模型）证据，不替用户盖戳。
4. `voice.translate_max_tokens` 仍不在 `shared/config.py` DEFAULTS（shared 归首脑，未动）：代码缺省 800。
5. `resources/tts/spec/voice-flow.md` §① 的提示词文本**代码侧已改、spec 未同步**：本任务禁写
   `resources/**`，由首脑同步（否则下次有人"按 spec 恢复"会把口癖指令加回来）。

## 下一步

1. 首脑同步 `resources/tts/spec/voice-flow.md` §①（把「主动加口癖」改成「忠实翻译」+ 禁加清单）。
2. 用户真机复听：语音结巴 / かも / 省略号应明显减少；若仍有，先看日志 `[translate]` 行确认是否
   还在用旧提示词（代码已改，重开应用即生效）。
3. 若用户仍嫌「かも」出现多：它是句尾 1 次上限（不删光）——按 S7 协议这已是「克制」档；
   再收紧要用户裁决（改上限=改辨识度）。

---

已读 D-006i（连续播放）@ 2026-11-17 20:08，执行 task-8

# D-006i 连续播放（2026-11-17 20:08 · task-8）

> 用户 @19:55：「现在语音是一句一合成……每句话之间还有隔断，我建议还是保留分句合成，
> 但是**等所有句子都合成完之后再链接播放**」。首脑裁决：做「**并行预合成 + 全就绪后无缝连播**」——
> 保留分句合成精度，句间不再等下一句合成；某句失败只跳过该句；打断仍有效；
> 加开关 `voice.continuous_playback`（默认 True，False=回退旧逐句）。
> 本轮只动 `host/voice/service_speak.py` / `host/voice/player.py` / `host/integrate.py` +
> `tests/test_voice_gsv_s3b.py` + 本文件末尾；**没碰 shared/resources/pet/ui/人设，没起/停 GSV，测试全程 null sink 不出声**。

## 做了什么

1. **`host/voice/service_speak.py`**：把 `speak()` 的 ①policy → ②translate → ③normalize → ④synth
   拆成可复用单句步骤（`_evaluate_policy` / `_translate_step` / `_normalize_step`），新增
   **`async def speak_batch(requests) -> int`**（D-006i）：
   - 每句独立走**同一套**步骤，`asyncio.Semaphore` 控并发：`BATCH_CONCURRENCY=2`
     （配置 `voice.batch_concurrency` 可覆盖，钳 1–4），避免打爆 GSV / 翻译 API；
   - **全部预合成完才打开播放器**：一次 `player.play_sequence` 按序连播 → 句间没有「等下一句合成」空档；
   - 某句被 policy 跳过 / 翻译失败 / 合成失败 → **只跳过该句**（`_skip` 的 stage 日志口径不变），其它照播；
     全失败 → 与旧行为一致只出文字（不抛）；
   - 打断沿用 `abort()` 语义（generation+1 → close 未完成 HTTP → player.abort）：预合成阶段被打断 →
     丢弃音频、不播放、不补发事件（与 `speak()` 旧语义一致）；播放阶段被打断 → 尽快停 + 清队列 +
     **一条** `SpeakEnd(interrupted=True)`；
   - 事件：`SpeakStart` = 首句开播前（`utterance_id` 用首句的，`text` 为整段拼接文本）；
     `SpeakEnd` = 整段播完/打断；`LipFrame` 的 `at`/`seq` **跨句连续**；
   - `speak()` 单句路径行为不变（改成调同一套 helper）——48 条旧测试 + selfcheck 33/33 均全 PASS。
2. **`host/voice/player.py`**：新增 `SequenceItem(wav, text, language)` + **`Player.play_sequence(items)`**：
   - 所有 wav 先解码 → 统一单声道/采样率（不一致时线性重采样兜底）→ 拼成**一条**采样流，**一次**打开输出流；
   - 口型 viseme 队列**按段切换**（每段一次 `begin_chunk`，音频块跨段时按采样边界切开），
     `at = 已播采样数 / rate` 跨句**连续不 reset**、`seq` 连续；`on_start` 只在首段真正出声时回调一次；
   - 打断复用同一套 `abort()`（generation/abort 输出流/丢未播采样）；返回的 `PlayResult.interrupted` 照旧；
   - **单段 `play()` 语义与 30 Hz 口型时钟没改**（把原 `play()` 主体抽成 `_play_pb` 共用，行为对齐）。
3. **`host/integrate.py::_speak_reply`**：按开关分流——`voice.continuous_playback=True`（默认）→
   分句后一次 `await speak_batch(reqs)`（日志「连续播放模式」）；`False` → 旧逐句 `await speak()`
   （日志「逐句播放模式…回退旧行为」）。`pet.lip` / `SpeakEnd` / 打断 / `[voice]` 日志字段兼容。
4. **测试 `tests/test_voice_gsv_s3b.py`**：48 → **56 条**（新增 8 条 D-006i：先合成后播/队列预填、
   中句失败跳过、播放中 abort、预合成中 abort、`play_sequence` 的 at 连续、并行时间线证据、
   并发钳制、integrate 开关 True/False 对照）；**原有 48 条全 PASS**。

## 接口变了什么

- **冻结协议 `TtsBackend`（`host/voice/service.py`）零改动**：`speak_batch` 是 `GsvSpeakBackend`
  的**附加方法**（不属于协议），`integrate` 用 `getattr(self.tts, "speak_batch", None)` 探测，
  旧后端/自证假后端没有该方法时自动回退逐句路径。
- `player.play_sequence` / `player.SequenceItem` 新增；单段 `play()` 签名、语义、`PlayResult`、
  30 Hz 口型算法**均未改**。
- 配置新键：`voice.continuous_playback`（缺省 **True**）、`voice.batch_concurrency`（缺省 2，钳 1–4）。
  代码用 `cfg.get(..., 默认)` 读，**没改 `shared/config.py`**（DEFAULTS 由首脑加；没有键也默认开/默认 2）。
- 事件语义：一次 `speak_batch` = 整段 **1 条 `SpeakStart` + N×`LipFrame` + 1 条 `SpeakEnd`**
  （`SpeakEnd.played_s` 为整段播放秒数）；单句 `speak()` 仍是 1 句 1 对 Start/End（旧测试锁着）。

## 自证输出

### ① 调用顺序：先全部合成完，再开播（原样）

```text
  [D-006i] 3 句预合成完才播放：tts@play=3 队列=3 段 Start=1 End=1 frames=9
  PASS  test_batch_prepares_all_then_plays_continuous（549 ms）
```

> `RecordingPlayer.play_sequence` 被调用的那一刻 `fake.tts_count()==3`（3 句全部合成完），
> 播放队列已 3 段；全程 `play()` 调用 **0 次**（不再逐句播）。事件正好 1 个 Start + 1 个 End。

### ② 时间线：并行预合成本身（fake GSV，每句合成≈0.5s，并发上限 2；原样）

```text
  [D-006i] timeline（fake GSV，每句合成≈0.5s；并发上限 2）:
    synth#1: start=0.019s done=0.550s dur=530.6ms
    synth#2: start=0.019s done=0.567s dur=547.6ms
    synth#3: start=0.550s done=1.116s dur=566.2ms
    预合成全部就绪@1117ms → play_sequence（队列 3 段）@1117ms → 首音@1118ms
    首音等待=1117ms；串行估算=1644ms；并行节省≈528ms（dur 中位=548ms）
```

> 并发 2 → 两波：前两句同时（0.53/0.55s），第三句在第二波（0.55→1.12s）；**每句 done 都早于
> `play_sequence` 调用时刻**（断言锁「所有合成完才开播」）。首音等待 ≈ 两波时长，比串行总和省 528ms；
> 若并发上限提到 3，3 句一波 ≈0.55s（但真机 GSV 并发风险见「卡在哪」）。

### ③ 句间口型时基：`at` 跨句连续、无等待空档（`play_sequence`，3 段×0.3s；原样）

```text
  [D-006i] play_sequence：3 段×0.3s，at=0.005..1.164s，跨句 max Δat=42.7 ms（帧≈33ms）
```

> `at` 从 0.005 连续走到 1.164s（**不按句 reset**）；跨句最大帧间隔 42.7ms ≈ 正常 33ms 节拍，
> 没有「等下一句合成」的大空档；`seq` 跨句连续、末帧 (0,0) 收尾（断言已锁）。

### ④ 失败与打断（原样）

```text
  [D-006i] 中句失败跳过：合成尝试=3 实播=2 段 skip=synth: 合成失败（tts_failed）：模拟合成失败：二番目の文が失敗します。
  PASS  test_batch_skips_failed_middle_sentence（547 ms）
  [D-006i] abort：speak_batch 返回耗时=2 ms End.interrupted=True 帧冻结@2
  PASS  test_batch_abort_mid_playback_clears_queue_and_ends_interrupted（547 ms）
  [D-006i] 预合成中 abort：返回耗时=21 ms，未播放（Start/End/帧=0）pending=0→0 shutdown=0ms
  PASS  test_batch_abort_during_synthesis_returns_fast_no_events（557 ms）
```

> 中句失败：只跳过该句（实播 2 段，顺序保持 1→3）；播放中 abort：2ms 返回、`End.interrupted=True`、
> 口型帧立刻冻结（200ms 后无新增）；预合成中 abort：21ms 返回、完全未开播（不补发 Start/End，沿用旧语义）。

### ⑤ 开关回退（原样）

```text
  [D-006i] 开关：True→play_sequence×1（队列 2 段）/ Start×1 End×1；False→play()×2，每次 play 时已合成句数增量=[1, 2]
  PASS  test_integrate_continuous_switch_batch_vs_per_sentence（815 ms）
```

> `voice.continuous_playback=False` 真回退旧行为：`play()` 逐句、**合成→播放交替**
> （第一次 play 时只合成好第 1 句、第二次 play 时第 2 句），Start/End 各 2 条。

### ⑥ 回归（三条命令，均 exit 0；全程 null sink / 假服务，不真出声、不碰 9880）

```text
> python tests\test_voice_gsv_s3b.py
voice S3b tests: ALL PASS（56 条）

> python -m host.voice.selfcheck_s3b --all
S3b selfcheck: ALL PASS（33/33）· 真实 GSV 9880 可用；其余自证用内置假服务；音频=null sink（不出声，口型/时基照常）

> python tests\test_brain_s4.py
brain tests: ALL PASS
```

## 卡在哪

1. **真实 GSV 能否同时吃 2 个 `/tts` 没在真机并发验证**（本轮用假 GSV，遵守「不碰 9880」）：
   api_v2 单模型推理，服务端可能排队（首音变成两波）或并发不稳。若真机出现合成失败/串音，
   在 `config.json` 设 `{"voice": {"batch_concurrency": 1}}` 即可（仍「全就绪再连播」，只是首音等待=串行总和），
   **代码不用改**。这条要用户真机复听确认。
2. **`GsvClient` 是「单句串行够用」的实现**：并发 2 时 `abort()` 的 `close_active()` 只 close 最近一条
   response，另一条靠 `_cancel` 标记在读取循环里提前结束。**功能已验证**（2ms 返回 / End interrupted /
   帧冻结）；被打断的旧 HTTP 线程会自行收敛（与 S3b 单句 abort 的既有行为一致，不挂死主流程）。
3. **句间没有额外静音垫**：拼接是采样级无缝（同一输出流），呼吸感完全由每句 TTS 自然尾音决定。
   若用户觉得「句间太赶」，那是另一层（句间 50–100ms 淡出/静音垫），本轮**故意不做**（会重新引入"隔断"）。
4. 配置键 `voice.continuous_playback` / `voice.batch_concurrency` **没写进 `shared/config.py` DEFAULTS**
   （shared 归首脑）：现在没有键也默认开 / 并发 2；首脑加进 DEFAULTS 后自动生效。
5. 测试里「预合成中 abort」后，后台合成线程会被 `asyncio.run` 收尾等一小会：已把假流压到 8 块×20ms，
   单测 557ms 稳定；真机长驻循环没有这个收尾等待。

## 下一步

1. **用户重开应用真机听一次**（最关键）：确认 (a) 句间不再有「等合成」的停顿；(b) 2 路并发下 GSV
   有没有合成失败/串音。若 (b) 有问题 → `config.json` 加 `"voice": {"batch_concurrency": 1}` 再听。
2. 首脑（可选）把 `voice.continuous_playback`（默认 true）/`voice.batch_concurrency`（默认 2）
   写进 `shared/config.py` DEFAULTS；同时可把 `resources/tts/spec/voice-flow.md` 的播放流水更新成新时序。
3. 若用户希望句间加点「呼吸」停顿：下一轮做句间 50–100ms 静音垫（声明式、默认 0）。

---

已读首音长尾数据 @ 2026-11-17 20:33，执行 D-006k（task-10）

# D-006k hybrid 播放模式（2026-11-17 20:33 · task-10）

> 首脑给的真机数据：D-006i「全就绪再连播」在长尾时**首音被拖到 3.4s／9.8s**（第二句翻译 API 单句 5.9s →
> 整段 9.8s 不出声）。用户诉求：气泡+语音一起出（S6b 负责），语音侧要**首音尽快**。
> 首脑裁决方案：`voice.playback_mode` 三档，默认 **hybrid**——分句并行预合成，**首段就绪立刻开播**，
> 后续段合成完就追加到**同一条连续播放流**（采样级无缝、口型 at/seq 跨句连续）。
> **本轮没改 `host/integrate.py`**（S6b 在改它）：模式选择全部放在 `service_speak` 内部，
> integrate 现有「continuous_playback=True → speak_batch / False → 逐句」分流不动。
> 只写 `host/voice/service_speak.py` / `host/voice/player.py` / `tests/test_voice_gsv_s3b.py` + 本文件末尾；
> **没起/停 GSV（9880 只读请求）、没真出声（null sink）、没碰 shared/resources/pet/ui/人设**。

## 做了什么

1. **`host/voice/service_speak.py`：`voice.playback_mode` 三档 + hybrid 编排**（默认 hybrid）：
   - `_resolve_playback_mode()`：`hybrid` / `all_ready` / `sequential`，坏值/缺省回落 `hybrid`；
     在 `__init__` 里 `cfg.get("voice.playback_mode", "hybrid")` 读（不写 `shared/config.py`）。
   - 预合成拆成**每句一个 task**（`_create_prepare_tasks`：policy→translate→normalize→synth，
     Semaphore 限并发，单句失败/跳过返回 None，不抛）。all_ready 用它 gather 后走旧路径。
   - **hybrid**：按**句序** await 这些 task——**首个就绪的段立刻 `player.start_stream()` 开播**；
     后续段每就绪一个就 `stream.append()` 追加到同一条播放流（播放中追加，采样级无缝）；
     某段在前段播完时还没就绪 → 播放器写静音等它（唯一可能的句间空隙），
     service 打日志 `[speak] hybrid 等待下一段 X ms（合成长尾）`（数字来自播放器实测空档）；
     中句失败只跳过；打断：播放中/等待中都会尽快停并打 `[speak] hybrid 播完` +
     `SpeakEnd(interrupted=True)`（开播前打断不补发事件，沿用旧语义）。
   - `all_ready`：保留 D-006i 行为（全部就绪后一次 `play_sequence`，A/B 用）；
     `sequential`：旧逐句 `speak()`（等价 integrate 的 `continuous_playback=False`）。
2. **`host/voice/player.py`：边播边续能力（只在 hybrid 用，不动单段路径）**：
   - 新增 `_LivePlayback`（追加式采样流）+ `_LiveStream` 句柄 + `Player.start_stream(wav, text)`
     / `_run_live_stream()`：首段 wav 立刻开播；`append()` 追加后续段（解码/采样率兜底重采样）；
     `finish()` 后播空队列即收尾；`wait()` 阻塞返回 `PlayResult`；`abort()` 复用整套打断。
   - 采样级无缝：**一次打开输出流**，段边界只切 viseme 队列（每段 `begin_chunk`），
     `at=已播采样数/rate` 与 `seq` **跨段连续不 reset**；`on_start` 只在首段真正出声时回调一次。
   - 队列空且未 finish → 写静音等（记 `gaps_ms`，就是「合成长尾空档」）；`realtime=False`（自证假时间）
     不灌静音，避免 `played_s` 被冲成天文数字（本轮自测发现并修掉）。
   - **单段 `play()` 语义/30 Hz 口型时钟、`play_sequence()`、`PlayResult` 均未改**（旧 56 条测试照过）。
3. **`host/integrate.py` 未动**（写作用域禁止）；integrate 现有分流原样：continuous_playback=True（默认）
   → `speak_batch`（内部再按 playback_mode 选 hybrid/all_ready/sequential）；False → 逐句。
4. **测试 `tests/test_voice_gsv_s3b.py`：56 → 63 条**（+7 条 D-006k：hybrid 首段即开播/播放中追加、
   长尾等待不丢段（含日志口径断言）、中句失败跳过、播放中 abort、长尾等待中 abort、
   playback_mode 配置解析+sequential 回退、integrate 默认走 hybrid）；**原 56 条全 PASS**
   （D-006i 的 6 条 all_ready 验收用例显式 pin `_playback_mode="all_ready"`——它们是 all_ready 的验收，
   新默认改 hybrid 后显式指定模式，**验收强度没放宽**）。

## 接口变了什么

- **新配置键 `voice.playback_mode`**（`hybrid` 默认 / `all_ready` / `sequential`）：
  代码 `cfg.get(..., "hybrid")` 已可读；**未写进 `shared/config.py` DEFAULTS**（shared 归首脑）。
  `voice.continuous_playback` / `voice.batch_concurrency` 语义不变（integrate 侧开关 + 预合成并发）。
- `player.Player.start_stream()` / `_LiveStream` 新增（hybrid 内部用）；`SequenceItem`、`play_sequence()`、
  单段 `play()` 签名与语义**未变**；冻结 `TtsBackend` 协议**未变**（`speak_batch` 仍是附加方法）。
- 事件：hybrid 一次 `speak_batch` = **1 条 `SpeakStart`**（首段开播前，`utterance_id`=首句，
  `text`=首段日文——其余段此时还没有文本）+ N×`LipFrame`（at/seq 全局连续）+ **1 条 `SpeakEnd`**（整段播完/打断，
  `played_s`=整段实际播放秒数，含长尾静音）。`sequential` 仍每句一对 Start/End。
- 新增只读 stats：`batch_first_segment_ms`（首段就绪耗时）；`batch_segments` / `speak_starts` 等沿用。

## 自证输出

### ① hybrid 首段就绪即开播（fake GSV，合成延迟 30/250/300ms；原样）

```text
  [D-006k] hybrid 首段就绪即开播：首音=44ms（合成延迟 30/250/300ms，all_ready 会等 ~350ms）；播放中 append=[207, 307]ms；at=0.005..1.768s 长尾等待=0ms
  PASS  test_hybrid_starts_on_first_segment_then_appends_while_playing（2045 ms）
```

> 播放在「段2/段3 尚未合成」时就已开始（`start_stream` 调用时假合成完成数=1）；两段在播放期间
> append（首音后 207/307ms）；3 段 0.5s 音频全部播完（`at` 到 1.768s），**长尾等待=0**、句间无缝。

### ② 长尾等待（段2 比段1 播完晚 461ms 才就绪；原样）

```text
  [D-006k] hybrid 长尾等待：段2 晚 461ms 就绪 → 播放器等它后继续，无丢段（at=0.005..1.427s）
  PASS  test_hybrid_waits_for_late_segment_without_dropping（2077 ms）
```

> 播放器写静音等段2（唯一可能的空隙，实测 461ms），到来后继续播；**不丢段**，`at` 跨空档仍连续递增；
> 日志口径断言：`[speak] hybrid 等待下一段 461 ms（合成长尾）`（`_LogCapture` 抓 `voice.speak` INFO）。

### ③ 失败 / 打断（原样）

```text
  [D-006k] hybrid 中句失败跳过：实播 2 段，段序=['今日はいい天気ですね。', 'また明日会いましょう。']，skip=synth: 合成失败（tts_failed）：模拟合成失败：明日も元気でいきましょう。
  PASS  test_hybrid_skips_failed_segment（530 ms）
  [D-006k] hybrid 播放中 abort：返回=3ms End.interrupted=True 帧冻结@2
  PASS  test_hybrid_abort_during_playback_ends_interrupted（518 ms）
  [D-006k] hybrid 长尾等待中 abort：返回=6ms End.interrupted=True 帧冻结@15
  PASS  test_hybrid_abort_during_long_tail_gap（1046 ms）
```

> 中句失败只跳该句（实播 2 段、段序对）；播放中 abort 3ms 返回、`SpeakEnd(interrupted=True)`、
> 口型帧冻结（200ms 后无新增）；**长尾等待中（段2 还在合成）** abort 6ms 返回、同样 interrupted、帧冻结。

### ④ 模式回退（原样）

```text
  [D-006k] sequential 回退：play()×3 Start/End=3/3
  PASS  test_playback_mode_config_and_sequential_fallback（2053 ms）
  [D-006k] integrate 默认走 hybrid：start_stream×1 Start×1 End×1
  PASS  test_integrate_uses_hybrid_by_default（532 ms）
```

> `sequential` = 旧逐句（`play()`×3、每句一对 Start/End）；`all_ready` 保留旧连播路径
> （6 条 D-006i 用例显式 pin all_ready 后全 PASS）；integrate 不改代码、默认分流进 hybrid。

### ⑤ 真机 GSV 9880 延迟测量（**只读 /tts 请求，没起停服务**；null sink 不出声）

**A. 单请求 vs 2 路并发**（同一 `GsvClient`，与 service 并发 synth 用法一致；文本「今日はいい天気ですね。」）：

```text
endpoint: http://127.0.0.1:9880
probe(deep=False): ok
warmup: 2476 ms
single(ms): [2672, 2756, 2327] p50= 2672
parallel round1(ms): [6102, 3734] errors: []
parallel round2(ms): [5159, 5159] errors: []
parallel p50= 5159 range= 3734 .. 6102
errors total: []
```

> 结论：**2 路并发没有吞吐收益**（服务端串行推理，单请求 p50 2672→5159ms，几乎 ×2，且无报错），
> 对 hybrid 的**首段**反而更慢（并发把第一句也拖慢）。→ **`batch_concurrency` 默认值建议 = 1**
> （用户 `config.json` 现在已经是 1，真机 20:18 日志也是「并发上限 1」，方向一致）。
> 若以后想再加首音，可把翻译与合成拆成两个上限（翻译并行 2 / 合成串行 1）——本轮不做。

**B. 真实端到端 hybrid vs all_ready 首音**（真 GSV 合成 2 句，FakeTranslator 隔离翻译；`batch_concurrency=1`；
null sink 不出声；原样）：

```text
--- real GSV 9880 · hybrid ---
{'mode': 'hybrid', 'played': 2, 'synth_ms': [4294, 3716], 'synth_done_ms': [4325, 8041],
 'first_audio_ms': 4330, 'starts': 1, 'ends': [(False, 6.76)], 'batch_concurrency': 1}
--- real GSV 9880 · all_ready ---
{'mode': 'all_ready', 'played': 2, 'synth_ms': [3833, 3420], 'synth_done_ms': [3858, 7278],
 'first_audio_ms': 7285, 'starts': 1, 'ends': [(False, 6.16)], 'batch_concurrency': 1}
```

> 同一次 2 句合成（≈4.3s + 3.7s）：**hybrid 首音 4330ms = 首段合成完就出声**；
> all_ready 首音 7285ms = 等两段都合成完。**首音 −3.0s（−41%）**；句数越多/长尾越极端差距越大
> （首音从「所有段之和」变成「第一段」）。另有多次重复（hybrid 3575 / all_ready 7237ms）趋势一致。
> 配置已读：`playback_mode=hybrid continuous_playback=True batch_concurrency=1`。

### ⑥ 回归（均 exit 0；不真出声、不碰 9880 的起停）

```text
> python tests\test_voice_gsv_s3b.py
voice S3b tests: ALL PASS（63 条）      ← 连跑 2 次均 PASS

> python -m host.voice.selfcheck_s3b --all
S3b selfcheck: ALL PASS（33/33）· 真实 GSV 9880 可用；其余自证用内置假服务；音频=null sink（不出声，口型/时基照常）

> python tests\test_brain_s4.py
brain tests: ALL PASS
```

## 卡在哪

1. **`batch_concurrency` 建议固定 1（真 GSV）**：上面 A 实测 2 路并发单请求耗时×2（服务端串行），
   对首段/首音只有坏处。用户 config 已是 1；若首脑要改 DEFAULTS，建议默认 **1**（而不是 2）。
   「翻译并行、合成串行」的分离限流是可选的下一轮优化（本轮按任务只留一个阀）。
2. **hybrid 仍可能出现句间空隙**：只在「某段就绪晚于前段播完」时（真机长尾 case：翻译 5.9s 那句）。
   这是任务允许的唯一空隙，播放器会写静音等、日志留痕；**首音不再被它拖住**。
3. **真机 GSV 单句合成 p50 ≈2.7–4.3s**（本轮实测，比句音频时长还可能长）——首音下界 = 首段
   `翻译 + 合成`。若用户仍嫌首音慢，下一步只能从翻译长尾/GSV 速度入手（或首句更短：调 `split_max_chars`）。
4. `voice.playback_mode` **未进 `shared/config.py` DEFAULTS**（shared 归首脑）；没有键也默认 hybrid。
5. hybrid 的 `SpeakStart.text` 只有首段日文（整段文本在首音时还没合成完）——气泡同步归 S6b，语音侧不消费该字段。
6. 真机 20:18 的 9.8s case 若在 hybrid 下复现：首音 ≈ 首段（翻译1.1s+合成）≈4s 级，第二句 5.9s 翻译长尾
   变成句间空隙而非首音等待。

## 下一步

1. **用户重开应用真机听**：`config.json` 已有 `"voice": {"playback_mode": "hybrid", "continuous_playback": true, "batch_concurrency": 1}`
   → 首音应≈首段合成（真机约 4s 级；旧 all_ready 在同 case 要 7.3–9.8s）。看日志：
   `[speak] hybrid 首段就绪（等待 X ms）→ 立即开播` 与 `[speak] hybrid 首音 X ms`；
   若出现 `[speak] hybrid 等待下一段 X ms（合成长尾）` 就是后段翻译/合成长尾造成的句间空隙（可接受）。
2. 首脑（可选）把 `voice.playback_mode`（默认 hybrid）/ `batch_concurrency`（建议 1）写进 `shared/config.py`
   DEFAULTS，并同步 `resources/tts/spec/voice-flow.md` 播放流水（hybrid 时序）。
3. 若用户仍嫌首音慢：下一轮把「翻译并行 / 合成串行」拆开限流，或首句优先调度（首句先翻译先合成，
   其余段延迟启动），进一步压首段耗时。

---

已读「个别句子空隙」@ 2026-11-19 17:03，执行 task-12/D-006o

# D-006o 句间空隙 → hybrid 预取 2 段 + 翻译并行/合成串行（2026-11-19 17:03 · task-12）

> 用户真机反馈（@16:58，实例 16:35 启动，`playback_mode=hybrid`、`batch_concurrency=1`）：
> **「个别句子出现空隙」**。根因（设计已确定）：hybrid 首段就播、后续段合成完才 append——
> 某段没赶上上一段播完，播放器只能写静音等。真机 GSV 单句合成 p50≈2.7s、翻译 API 偶有 5.9s 长尾，
> 而 `batch_concurrency` 实测 1 路最优（2 路并发单请求反而 ×2）→ 不能靠加并发解决。
> 首脑裁决两刀（D-006o）：① **hybrid 预取**：开播前多等一段（默认 2 段 / 1500ms 超时）；
> ② **翻译并行 / 合成串行**分离限流（翻译 API 可并行，GSV 单模型保持串行）。
> 本轮只写 `host/voice/service_speak.py` / `tests/test_voice_gsv_s3b.py` + 本文件末尾；
> **没动 `host/integrate.py`（S6c 在改）、没动 player.py/shared/resources/pet/ui/人设；GSV 9880 只读、没起停；测试/自证全程 null sink 不出声。**

## 做了什么

1. **`host/voice/service_speak.py`：新增 3 个配置读取**（`cfg.get(..., 默认)`，不写 `shared/config.py`）：
   - `voice.hybrid_prefetch_segments`（默认 **2**，钳 1–4；1 = 旧「首段就绪即开播」）；
   - `voice.hybrid_prefetch_timeout_ms`（默认 **1500**，钳 0–10000；超时仍开播，不卡死）；
   - `voice.translate_concurrency`（默认 **2**，钳 1–4；只限**翻译阶段**，合成仍走 `batch_concurrency`）。
2. **预合成改两阶段（`_create_prepare_tasks` 重构）**：
   - 阶段 A 翻译：policy→translate→normalize，`translate_concurrency` 限并发 → **第 2 句不再被第 1 句翻译阻塞**；
   - 阶段 B 合成：`batch_concurrency` 限并发（真机 GSV 1 路）+ **按句序闸门**（`asyncio.Event` 链）——
     第 i 句等前一句合成结束才开始，保证 hybrid 预取/追加严格按句序、首段不被后段插队；
     新增 `_prepare_result()` 统一取 task 结果（单句异常按跳过处理）。
3. **hybrid 预取（`_speak_hybrid` 重构）**：按句序收预合成结果，**「已就绪段数 ≥ 预取段数」或「首段就绪后等待超时」才开播**；
   单句不受影响（立即播）；超时仍开播（后续段照旧边播边续）。新增日志：
   `[speak] hybrid 预取 N 段就绪（首段 X ms + 预取等待 Y ms = Z ms，阈值 2 段/1500 ms）→ 开播`、
   `[speak] hybrid 预取超时（等待 X ms，只就绪 1/2 段）→ 先开播，后续段边播边续`、
   `[speak] hybrid 可播段不足（…）→ 直接开播`；`SpeakStart/SpeakEnd/打断`语义不变。
4. **测试 `tests/test_voice_gsv_s3b.py`：63 → 68 条**（+5 条 D-006o）：预取 2 段等齐才开播（第二句 800ms）、
   预取超时（第二句 3s）后先开播不丢段、单句立即开播、翻译并发峰值≥2 / 合成并发峰值=1 且按句序、
   配置缺省 2/1500/2 + 覆盖 + 钳制。D-006k 的 3 条「首段即开播 / 开播后等长尾 / 长尾等待中 abort」
   用例按新默认**显式 pin `_hybrid_prefetch_segments=1`**（它们验的是「无预取」机制，验收强度未放宽）；
   D-006i 的 all_ready 时间线用例按新设计改为断言「阶段 B 合成按句序串行」。（**63 条原用例全部保留**）

## 接口变了什么

- **新配置键 3 个**：`voice.hybrid_prefetch_segments=2` / `voice.hybrid_prefetch_timeout_ms=1500` /
  `voice.translate_concurrency=2`（代码缺省即此值；`shared/config.py` DEFAULTS 由首脑加）。
  真机 `config.json` 目前已有：`playback_mode=hybrid, continuous_playback=true, batch_concurrency=1,
  hybrid_prefetch_segments=2, hybrid_prefetch_timeout_ms=1500, translate_concurrency=2`（实测打印确认）。
- **公开接口/事件零变化**：`speak_batch` 签名、`SpeakStart`/`SpeakEnd`/`LipFrame` 语义不变；
  `host/voice/player.py`、`host/integrate.py` 本轮零改动。
- 行为变化：hybrid **首音 = 首段合成 + 预取等待（≤ timeout）**；2 句回复零空隙；单句仍立即播；
  超时后没赶上的段照旧会出现物理下限空隙（日志如实记录）。
- 新增只读 stats：`batch_prefetch_ms`（预取实际等待；`batch_first_segment_ms` 沿用=开播时刻）。

## 自证输出

### ① 单测：63 → 68 条 ALL PASS（连跑 2 次；D-006o 新用例原样）

```text
  [D-006o] hybrid 预取 2 段：第二句 800ms 才就绪 → 开播等它，首音=862ms，长尾等待=0ms（零空隙）
  PASS  test_hybrid_prefetch_waits_two_segments_before_start（3561 ms）
  [D-006o] hybrid 预取超时：等 1500ms 只就绪 1/2 段 → 先开播（首音1544ms），长尾段后追加；空隙=808ms（物理下限）
  PASS  test_hybrid_prefetch_timeout_opens_with_partial_ready（4079 ms）
  [D-006o] hybrid 单句立即开播：首音=43ms（不等待）
  PASS  test_hybrid_single_sentence_starts_immediately（531 ms）
  [D-006o] 分离限流：翻译并发峰值=2（阶段A 并行），合成并发峰值=1（阶段B 串行且按句序）
  PASS  test_translate_parallel_synth_serial_limits（1014 ms）
  [D-006o] 配置：缺省 2/1500/2；覆盖 3/800/3 生效；坏值钳到 4/0/1
  PASS  test_hybrid_prefetch_config_defaults_and_clamp（505 ms）
voice S3b tests: ALL PASS（68 条）
```

### ② 真机 GSV 9880 实测：旧 hybrid vs 新预取 vs all_ready（**只读 /tts，没起停；null sink 不出声**）

方法：真 `GsvSpeakBackend` + 真 GSV 合成；翻译用假翻译器固定延迟 0.3s（隔离翻译方差，只看 GSV 与播放编排）；
播放 `Player(mute=True, realtime=True)` 按真墙钟播（能量出「句间空隙」）。配置实测打印：

```text
config: {'playback_mode': 'hybrid', 'batch_concurrency': 1, 'hybrid_prefetch_segments': 2,
         'hybrid_prefetch_timeout_ms': 1500, 'translate_concurrency': 2}
GSV 9880 probe: ok
```

原样结果（`first_audio_ms`=首音等待；`gaps_ms/gaps_n`=句间空隙合计/次数；`synth_ms`=每句合成耗时）：

```text
2 句 old_hybrid  : first_audio=3084ms  gaps=740ms ×1   synth=[2753,2729]     wall=7863ms
2 句 new_prefetch: first_audio=4580ms  gaps=0ms  ×0   synth=[2760,2279]     wall=8637ms
2 句 all_ready   : first_audio=5521ms  gaps=0ms  ×0   synth=[2479,2715]     wall=9665ms
3 句 old_hybrid  : first_audio=2826ms  gaps=792ms ×2   synth=[2505,2525,2457] wall=9869ms
3 句 new_prefetch: first_audio=5935ms  gaps=0ms  ×0   synth=[4110,2524,2481] wall=13542ms
3 句 all_ready   : first_audio=7623ms  gaps=0ms  ×0   synth=[2518,2415,2361] wall=13900ms
```

> **读法**：
> * **旧 hybrid 的空隙真机可复现**：2 句 740ms、3 句 792ms（GSV 单句合成 2.5–4.1s > 单段音频 1.9–2.4s，
>   每到一个句边界必然要等）——正是用户说的「个别句子出现空隙」。
> * **新预取把空隙压到 0**（2 句/3 句都 0 次）；代价是首音变晚：2 句 +1.5s（3084→4580ms）、
>   3 句 +3.1s（2826→5935ms，该轮第 1 句合成偏慢 4.1s）。
> * **同零空隙下新预取首音仍比 all_ready 快 0.94s（2 句）/1.7s（3 句）**：预取只等多 1 段，不是等全部。
> * 2 句那轮第二句合成 2.28s > 预取超时 1500ms → 实际走了「**超时先开播**、第二段在播放中追加」，
>   但首段音频 3.8s 足够长 → 仍零空隙；说明**超时是安全网、不是常态失败**。

### ③ 回归（均 exit 0）

```text
> python tests\test_voice_gsv_s3b.py
voice S3b tests: ALL PASS（68 条）              ← 连跑 2 次

> python tests\test_bubble_sync.py        → bubble sync tests: ALL PASS（7 项）
> python tests\test_integrate_quit.py     → integrate quit tests: ALL PASS（6 项）
> python tests\test_ui_s6.py              → ui tests: ALL PASS（60 项）
> python -m host.voice.selfcheck_s3b --all → S3b selfcheck: ALL PASS（33/33）
> python tests\test_brain_s4.py           → brain tests: ALL PASS
```

## 卡在哪

1. **预取 2 段 + 1500ms 超时是「首音 vs 零空隙」的折中**：真机 GSV 单句 2.5–4.1s > 1500ms 超时，
   所以大多数 2+ 句会走「超时先开播、后续段播放中追加」路径；2 句靠首段音频够长仍零空隙。
   若用户觉得首音变慢 → 调小 `hybrid_prefetch_timeout_ms`（如 800，首音更早、空隙风险↑）；
   若更在意绝对零空隙 → 调大到 3000（首音≈两句合成）。**建议先保持 1500，由用户真机听感裁决。**
2. **4+ 句长回复仍可能追上不**：GSV 合成 ≈2.5s/句持续慢于段音频 ≈1.9–2.4s/句时，后续段会越拖越后 →
   物理下限空隙。可选下一轮：`hybrid_prefetch_segments=3`、或缩短 `split_max_chars`、或按句数动态预取。
3. **翻译单句 5.9s 长尾本身没被消除**：新设计只保证「第 2 句翻译不被第 1 句阻塞」；若第 2 句翻译就长尾 5.9s，
   预取超时后开播、该段仍会等 → 空隙。这类只能靠翻译重试/降级（S4 层）解决，不归本轮。
4. 真机实测用的是**假翻译器 0.3s**（隔离翻译方差）；真实翻译方差更大，上面第 3 条风险实际更高。
5. 三个新配置键**未进 `shared/config.py` DEFAULTS**（shared 归首脑；用户 `config.json` 已有值且与我们默认一致）。

## 下一步

1. **用户重启验**（hybrid + 预取 2 段/1500ms + 翻译并行 2）：重点听句间空隙是否消失；若首音偏慢可先调
   `"voice": {"hybrid_prefetch_timeout_ms": 800}` 再听（二选一：首音/零空隙）。
2. 首脑把 `voice.hybrid_prefetch_segments` / `hybrid_prefetch_timeout_ms` / `translate_concurrency`
   写进 `shared/config.py` DEFAULTS，并同步 spec（hybrid 预取时序）。
3. 若长回复（4+ 句）仍有空隙：下一轮按句数/预计音频时长动态预取，或调 `split_max_chars` 让每段更短。






