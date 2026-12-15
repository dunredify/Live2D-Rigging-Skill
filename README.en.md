# Live2D Rigging Skill · From Illustration to Animation

**Work with an AI assistant to rig blinks, head turns and hair movement from your illustration.** Already have a rig? Try “She doesn’t look like herself in profile.” Then compare the same head turn before and after the fix.

[▶ Watch on Bilibili](https://www.bilibili.com/video/BV1rcUcz3EaS/) · [Install](#install) · [Try a prompt](#try-a-prompt) · [A real repair](#a-real-repair) · [简体中文](README.md)

[![Watch the Live2D character showcase on Bilibili](https://i0.hdslb.com/bfs/archive/0df46b11767f660bc574c94bd33bd388402cf4e6.jpg)](https://www.bilibili.com/video/BV1rcUcz3EaS/)

[At 0:08](https://www.bilibili.com/video/BV1rcUcz3EaS/?t=8), watch the bangs, curls and hem settle at different times after a turn. [At 0:20](https://www.bilibili.com/video/BV1rcUcz3EaS/?t=20), watch the eyes and mouth change together across expressions.

You choose which features to preserve and how far the character should turn. The skill guides your AI assistant through layer separation, painting hidden areas, rigging, physics and review. What the agent can edit depends on your source files and local tools.

> Bring artwork you have permission to use. This repository contains the skill, a project brief, guides and utilities. The character in the video, artwork, textures, PSDs, models and character-specific projects and code are excluded.

## Install

Send this to Codex.

```text
Use $skill-installer to install https://github.com/dunredify/Live2D-Rigging-Skill
The skill lives at the repository root. Use path . and name live2d-character.
If that name already exists, tell me before overwriting anything.
```

Restart Codex. Start a new chat, type `$live2d-character` and attach your illustration or project.

<details>
<summary>Manual installation</summary>

[Download the ZIP](https://github.com/dunredify/Live2D-Rigging-Skill/archive/refs/heads/main.zip). Extract it, rename the folder containing `SKILL.md` to `live2d-character`, and place it in your skills directory. Back up an existing installation first.

- Windows should have `%USERPROFILE%\.codex\skills\live2d-character\SKILL.md`
- macOS and Linux should have `~/.codex/skills/live2d-character/SKILL.md`

Restart Codex.

</details>

## Try a prompt

### Start with an illustration

```text
$live2d-character Make a half-body Live2D character from this illustration.
Keep the eye shape, hair clips and expression. Show me the front view, a turn
in each direction and a blink. Mark any gaps that need painting.
Wait for my choice before separating the layers and making an offline preview.
```

### Repair one motion

Attach an editable project and a screenshot or short clip. Describe what should stay unchanged.

```text
$live2d-character The two front locks stop like stiff sheets when the head stops.
Work on a copy. Keep the front view and turn range, and adjust only the two locks.
Show both versions side by side with identical motion. Check whether the tips
sweep over the eyes during a fast turn.
```

### Inspect a VTube Studio package

```text
$live2d-character One eye stays closed after a wink. Inspect this package read-only.
Trace the expressions, motions and tracking inputs that control that eye.
Separate confirmed findings from checks that need VTube Studio.
Leave the original untouched and keep the camera off.
```

## A real repair

> “The collar clips through the neck.”

**Reproduce.** The front view hid the problem. Codex combined a downward tilt, head roll and collar motion. The front and back of the collar shared one layer. A rectangular cutout slipped out of alignment with the base of the neck as the collar moved.

**Edit.** Codex split the collar into front and back layers. The base of the neck followed the collar while the top followed the head. The front edge and zipper dipped together as the chin lowered. The head kept its turn range.

**Retest.** Both versions ran through the same 78 poses. This project required at least one canvas pixel between the chin and the front collar.

| Check | Before | After |
| :--- | ---: | ---: |
| Poses with overlap | 19 | **0** |
| Poses with insufficient clearance but no overlap | 2 | **0** |
| Minimum clearance | −6 px | **10 px** |

Negative clearance means overlap. These offline Cubism Core measurements cover the selected poses and region in one project. Live tracking needs a separate test in the host. [Method](references/boundaries.md) · [Checker](scripts/check_boundaries.py)

## Troubleshooting

The detailed guides are in Chinese. You can ask Codex to follow them and explain its findings in English.

| Symptom | What to ask the agent to check |
| --- | --- |
| The face changes at wider turns | [Locate the first distorted angle and preserve the working range](references/turn.md) |
| A smile freezes the mouth during speech | [Separate smile, jaw and persistent expression drivers](references/performance.md) |
| Hair flickers or the roots move like the tips | [Isolate masks and shadows](references/overlap.md) · [Measure motion](references/motion-check.md) |
| The web preview and VTube Studio disagree | [Compare inputs](references/workbench.md) · [Check the runtime package](references/vts.md) |

<details>
<summary>Production guides, dependencies and deliverables</summary>

- **Art** · [Brief](assets/brief.md) · [Layer separation](references/art.md) · [PSD](references/psd.md)
- **Motion** · [Rigging](references/rigging.md) · [Animation](references/motion.md) · [Review](references/qa.md)
- **Delivery** · [Showcase](references/showcase.md) · [Packaging](references/delivery.md) · [Skill instructions](SKILL.md)

Codex can run the utilities as needed. Python 3.10+ suffices for project scaffolding and pose lists. Layer and mesh checks may also need Pillow or NumPy. PSD, rendering and video tools use Node.js 20+, `pngjs`, `sharp`, `@napi-rs/canvas` or FFmpeg depending on the task.

Native mesh checks require a compatible, trusted Cubism Core library. The SDK, Cubism Editor, native model writer and VTube Studio are separate. Ask for an editable `.cmo3` project up front if you need one. A runtime package alone cannot replace the source project.

</details>
