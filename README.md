# Live2D Character · Codex Skill

**把立绘交给 Codex，和它一起让角色动起来。** 已有模型？直接告诉它「转头到侧面就不像她了」，再用同一个动作看它改得怎么样。

[▶ 看 B 站成片](https://www.bilibili.com/video/BV1rcUcz3EaS/)　·　[安装 Skill](#安装-skill)　·　[发出第一条指令](#发出第一条指令)　·　[看返修过程](#一次真实返修)　·　[English](README.en.md)

[![用一个 Skill 做 Live2D，点击播放 B 站展示片](https://i0.hdslb.com/bfs/archive/0df46b11767f660bc574c94bd33bd388402cf4e6.jpg)](https://www.bilibili.com/video/BV1rcUcz3EaS/)

[第 8 秒](https://www.bilibili.com/video/BV1rcUcz3EaS/?t=8)，角色转身停下后，留意刘海、卷发和衣摆回落的先后。[第 20 秒](https://www.bilibili.com/video/BV1rcUcz3EaS/?t=20)，看她切换表情时，眼睛和嘴角怎么配合。

这个 Skill 把拆件、补画、绑定、物理和验收的经验交给 Agent。你决定哪些神态要保留、动作做到多大，Codex 根据你的素材和本机工具修改工程，交回预览供你挑选。

> **给从 B 站来的朋友**　请用自己的角色体验。仓库提供通用 Skill、制作单和检查工具，视频角色的原画、拆件、贴图、PSD、模型、案例工程及专用代码均不随附。

## 安装 Skill

复制给 Codex 即可。

```text
请用 $skill-installer 安装 https://github.com/dunredify/live2d-character
仓库根目录就是 Skill，路径为 .，安装名为 live2d-character。
如果已有同名目录，先告诉我，不要覆盖。
```

重启 Codex，在新对话中输入 `$live2d-character`，然后附上立绘或工程。

<details>
<summary>手动安装</summary>

[下载 ZIP](https://github.com/dunredify/live2d-character/archive/refs/heads/main.zip)，解压后将直接包含 `SKILL.md` 的文件夹改名为 `live2d-character`，放入个人技能目录。已有同名目录时先备份。

- Windows 下应能打开 `%USERPROFILE%\.codex\skills\live2d-character\SKILL.md`
- macOS 和 Linux 下应能打开 `~/.codex/skills/live2d-character/SKILL.md`

重启 Codex 后使用。

</details>

## 发出第一条指令

### 我有一张立绘

先看小范围试转，定下眼型和神态。这样在拆件之前就能发现侧脸缺了哪一块。

```text
$live2d-character 用这张立绘做半身 Live2D，保留眼型、发饰和原来的神态。
先给我正脸、左右转头和眨眼的试稿，标出转头时会露底的地方。
我选定后再拆件补画，做一份可以离线打开的互动预览。
```

### 我有一个想修的动作

把可编辑工程、问题截图或短片一起交给 Codex。说明哪里不对，也说清哪些地方不能动。

```text
$live2d-character 角色转头急停时，额前两缕头发像纸片一样一起停住了。
请在副本里复现，保留正脸和转头幅度，只调整这两缕的弯曲和回弹。
用同一段动作并排播放修改前后，再检查快速转头时发梢会不会扫过眼睛。
```

### 我只有 VTube Studio 运行包

```text
$live2d-character 单眨结束后有一只眼睛一直闭着。请先只读检查这个运行包。
找出哪些表情、动作或跟踪输入在控制它，区分能直接确认的原因和需要进宿主复测的部分。
先给我排查结果，不覆盖原包，也不启动摄像头。
```

## 一次真实返修

> 「衣领和脖子那有穿模。」

**复现。** 单看正脸看不出问题。Codex 把低头、歪头和衣领摆动叠在一起，发现前后领画在同一层，靠一个方形缺口露出脖子。衣领一动，缺口就和颈根错开了。

**修改。** 把前领、后领和脖子分开。颈根跟着衣领，脖子上端跟着头。低头时前领和拉链一起下压，保留原来的转头幅度。

**复测。** 用相同的 78 组姿势重放两版模型，逐帧测量下巴与前领的净距。本次工程要求至少留出 1 个画布像素。

| 检查项 | 修改前 | 修改后 |
| :--- | ---: | ---: |
| 下巴与前领重叠 | 19 组 | **0 组** |
| 未重叠，但间距不足 | 2 组 | **0 组** |
| 最小净距 | −6 px | **10 px** |

这是单个工程的 Cubism Core 离线检查结果。负值表示重叠。检查只覆盖选定的姿势和区域，真人面捕仍需在宿主中复测。[查看检查方法](references/boundaries.md) · [查看测量代码](scripts/check_boundaries.py)

## 遇到这些问题时

| 你看到的现象 | 让 Agent 检查什么 |
| --- | --- |
| 正面很好看，一转头就变脸 | [找出第一个失真的角度，保留原本正常的范围](references/turn.md) |
| 角色在笑，但一说话嘴就不动了 | [分开检查嘴角、张口与持续表情](references/performance.md) |
| 头发忽隐忽现，或发根跟着发梢一起飘 | [逐层排查遮罩与光影](references/overlap.md) · [对照发根和发梢](references/motion-check.md) |
| 网页里正常，导入 VTube Studio 后效果不同 | [对照工作台与原生模型](references/workbench.md) · [核对运行包](references/vts.md) |

<details>
<summary>制作流程、工具与交付范围</summary>

- **从立绘开始**　[制作单](assets/brief.md) · [拆件与补画](references/art.md) · [分层 PSD](references/psd.md)
- **让角色动起来**　[工程与绑定](references/rigging.md) · [动作精修](references/motion.md) · [同帧验收](references/qa.md)
- **交付作品**　[展示片与封面](references/showcase.md) · [校验与打包](references/delivery.md) · [完整 Skill](SKILL.md)

脚本由 Agent 按任务调用。项目与姿势工具使用 Python 3.10+，只生成空白结构和试转参数。图层与网格检查按需使用 Pillow、NumPy。PSD、渲染和展示片按需使用 Node.js 20+、`pngjs`、`sharp`、`@napi-rs/canvas` 和 FFmpeg。

实际能做哪些修改取决于素材、可编辑文件和本机工具。检查原生网格需要自行提供兼容且可信的 Cubism Core。仓库不附 SDK、Cubism Editor、原生模型写入器或 VTube Studio。需要可编辑的 `.cmo3` 工程时请提前说明，运行包无法替代源工程。

</details>
