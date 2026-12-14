# live2d-character

用 Codex 制作和返修 Live2D 角色。可以从一张立绘开始，也可以把现有工程交给 Codex，指定一个需要修复的动作，比如「向画面右侧转头时，远侧眼角挤到了头发里」。

> **从 B 站来的朋友请注意**  
> 本仓库只发布通用 Skill、空白制作单、技术文档和检查脚本。**不包含视频中的角色或其他案例**，也不提供案例原画、拆件、贴图、PSD、绑定工程、成品模型、演示页面或案例专用代码。请使用自己有权使用的素材。

## 安装

把下面这句话发给 Codex。

```text
请用 $skill-installer 从 https://github.com/dunredify/live2d-character 安装 Skill。
SKILL.md 位于仓库根目录，路径为 .，安装名为 live2d-character。已有同名目录时请先告知我。
```

也可以点击 **Code → Download ZIP**，解压后将含有 `SKILL.md` 的目录改名为 `live2d-character`，放到 Codex 的个人技能目录。默认路径为 `~/.codex/skills/live2d-character/`，Windows 下为 `%USERPROFILE%\.codex\skills\live2d-character\`。重启 Codex 后，在新对话中输入 `$live2d-character`。

## 第一次用

**有一张角色图** · 附上立绘，先定脸和活动范围。只有文字设定时，可以先讨论造型与需要补齐的视角。

```text
$live2d-character 请用附件里的角色做半身 Live2D，保留原图的眼型和神态。
先给我看正面、左右转头和眨眼的试稿，标出哪些地方会露底。
我选定后再继续拆件，先交付能离线打开的互动预览。
```

**有现成模型** · 附上可用工程和问题截图，写明画面方向、触发动作和想保留的部分。

```text
$live2d-character 请在副本上检查这套模型。转身急停时，刘海像粘住了。
保留正脸、配色和转头范围，比较发根和发梢的运动。
给我修复前后同一动作的对照，标出已验证的范围。
```

## 能做什么

| 目标 | 对应资料 |
| --- | --- |
| 设计原画、试转和补画 | [空白制作单](assets/brief.md) · [原画与拆件](references/art.md) · [分层 PSD](references/psd.md) |
| 调整转面、眨眼、口型与表情 | [工程绑定](references/rigging.md) · [动作精修](references/motion.md) · [转面检查](references/turn.md) · [眼口检查](references/performance.md) |
| 检查发丝、衣物、光影和穿插关系 | [局部返修](references/overlap.md) · [动态网格](references/motion-check.md) · [接缝](references/boundaries.md) |
| 核对模型与交付文件 | [工作台](references/workbench.md) · [VTube Studio](references/vts.md) · [验收](references/qa.md) · [展示片](references/showcase.md) · [打包](references/delivery.md) |

## 工具和依赖

Skill 为 Codex 提供工作步骤和辅助脚本。绘图、补画、绑定与导出取决于你的素材、可用工具和逐步确认的效果。**创建项目只生成空白工程结构和试转参数**。转头角度、表情数量与物理效果按每个角色单独设计。

- **创建项目与生成姿势**需要 Python 3.10+，只用标准库。下面的命令在仓库根目录运行，目标位置需为新目录或空目录。请把角色工程放在仓库外，避免误提交原画。
- **图层和动态检查**按任务使用 Pillow、NumPy。**PSD、离线渲染和展示片**按需使用 Node.js 20+、`pngjs`、`sharp`、`@napi-rs/canvas` 及 FFmpeg。各文档列出了具体依赖。
- **原生模型**需要可用的创作或导出环境。检查 `.moc3` 网格时需自行提供可信且兼容的 Cubism Core。仓库不附带 SDK、Cubism Editor、原生模型写入器或 VTube Studio。可编辑的 `.cmo3` 工程与直播用的运行包是两种交付物。

```sh
python -B -X utf8 scripts/project.py init ../my-character --id my-character --scope bust --target web
python -B -X utf8 scripts/project.py poses ../my-character/motion.json --profile daily --out ../my-character/qa/poses.json
```

进入 [SKILL.md](SKILL.md) 查看完整流程。
