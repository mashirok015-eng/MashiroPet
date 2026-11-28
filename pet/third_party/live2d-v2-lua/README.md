# Live2D-v2-Lua（fork / 原样落地）

本目录是 **Live2D-v2-Lua** 的**未经修改**拷贝，作为本项目（S2 载体）的渲染引擎。

## 来源

| 项 | 值 |
|---|---|
| 上游 | https://github.com/HELPMEEADICE/Live2D-v2-Lua |
| 本地克隆 | `D:\mashiro dsh\dig\upstream`（`git clone --depth 1`） |
| 落地 commit | `c46c254c14cffda57bb4eefe0fdca4ae3cc73206`（2026-08-12，「优化性能」） |
| 许可 | **LGPL-3.0**（见本目录 `LICENSE`；勿被 README 里「源自 MIT 项目」的说法误导） |
| 落地内容 | `live2d/**`（108 个 `.lua`）+ `live2d_embed.lua` / `live2d_moc3_embed.lua` / `live2d_moc3_pet_embed.lua` |

## 我们对它的改动：**0 行**

两项原计划在 BandoriPet 里由运行时字符串补丁完成的工作，实测在 upstream HEAD 里**已经不存在问题**，因此
**一行都不用改**（证据行号见下，可直接 `git diff` 对照）：

| 原补丁 | BandoriPet 为什么要它 | upstream HEAD 现状 | 结论 |
|---|---|---|---|
| GLSL：给 `precision mediump float;` 包 `#ifdef GL_ES` | 桌面 GL 不认 `precision` 限定符，不包住会编译失败 | **已经包好了**：`live2d/core/graphics/draw_param_opengl.lua:443-445`、`:491-493`、`live2d/cubism3/opengl_renderer.lua:54-56` | 不需要改。`live2d_lua_source_patch.py` 仍在，但它的判断是幂等的（发现已包住就直接返回），运行时等于 no-op |
| GL loader：补 `PFNGL*PROC` typedef + `loadCoreFromHostContext()` | 老引擎没有 GL 1.1 核心函数的 cdef，需要从宿主 GL 上下文借函数指针 | **已经有完整 GL 1.1 原型**：`live2d/gl_loader.lua:65-97`（`glClear`/`glClearColor`/`glTexImage2D`/`glReadPixels`… 全在） | 不需要改。`live2d_lua_adapter_base._patch_lua_gl_loader()` 仍保留（它对 marker 不匹配的情况会静默跳过），**起不来时优先查这里** |

> ⚠️ 第二条是**已知的「过期补丁」**：`_patch_lua_gl_loader` 里的 typedef marker
> `*PFNGLGENERATEMIPMAPPROC` 在 upstream 里搜不到，所以那段 typedef 插入不会生效；而
> `loadCoreFromHostContext()` 的插入仍会执行，它引用的 `PFNGLCLEARPROC` 等类型不存在，
> 17 个 `pcall(loadGL, …)` 会全部静默失败。**功能上无害**（上游自己已定义核心函数），
> 但如果 bring-up 时出现 GL 调用失败，第一件事就是把它换成对内联警告/上游 marker 的适配。

## 本目录**不要改**的原因

`docs/port-notes.md` 是「我们改了什么、为什么」的唯一记录；本目录保持 0 diff，
才能让将来换引擎（live2d-py / 原生插件）时用 `git diff` 一眼看出全部改动。

> 模型 / 贴图 / 语音版权属 BanG Dream! 版权方：本仓库**不分发模型资源**。
