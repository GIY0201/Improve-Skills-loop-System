# Improve Skills Loop System

[English](README.en.md) · [한국어](README.md) · [日本語](README.ja.md) · **简体中文**

**在同一项目中，告诉一个智能体的规则，其他智能体也能用。** 例如，你让 Claude Code 在摘要标题下方注明来源。下次请 Codex 写摘要时，它也可以沿用这条规则。

![确认在 Claude Code 中提出的来源标注规则后，系统将其作为试用版共享。同一项目中的 Codex 可以在下次写摘要时使用它。](docs/images/loop.zh-CN.svg)

支持 Codex、Claude Code、Antigravity 和 Traycer。同一项目中已连接的工具共享**操作步骤和验证方法**。原始对话保留在原工具中，技能版本及评估结果保存在本地 SQLite 数据库中。

## 快速上手

安装 [uv](https://docs.astral.sh/uv/getting-started/installation/) 并准备好要使用的 AI 工具。需要 Python 3.11 或更高版本。如果尚未安装，uv 会自动下载。请在**要连接的项目目录**中运行以下命令。

```text
uv tool install improve-skills-loop-system
skill-learning setup
```

`setup` 会登记检测到的工具的对话记录目录，并在保留现有设置和钩子的同时添加学习钩子。只想预览改动时，将第二条命令换成 `skill-learning setup --dry-run`。在其他项目中只需重新运行 `setup`。

1. **检查钩子。** 分别在要使用的 Codex 配置中打开 `/hooks`，检查并批准新增钩子。如果 Antigravity 询问是否信任工作区钩子，请先核对内容。Claude Code 无需单独批准。
2. **新建对话。** 工具在会话开始时加载钩子，安装前已打开的对话不会加载新设置。
3. **检查连接。** 用以下命令查看待完成的设置。完成首次任务后，还可以查看当前生效的版本和读取记录。

```text
skill-learning doctor --project .
skill-learning status --project .
```

<details>
<summary>找不到命令或希望用一条命令完成安装和连接</summary>

如果找不到 `skill-learning`，请运行 `uv tool update-shell` 并重新打开终端。首次安装时，也可以用一条命令安装工具并连接当前项目。

**PowerShell**

```powershell
uv tool install improve-skills-loop-system; if ($LASTEXITCODE -eq 0) { & (Join-Path (uv tool dir --bin) "skill-learning.exe") setup }
```

**Bash / Zsh**

```sh
uv tool install improve-skills-loop-system && "$(uv tool dir --bin)/skill-learning" setup
```

</details>

## 规则如何在下次任务中生效

1. **回顾。** 对话累计 3 轮或工具调用累计 6 次时，当前模型可能会在本轮结束时进行简短回顾。英语的“from now on”和韩语的“앞으로”等表达也可触发回顾。只有可复用的用户纠正或实际通过检查的解决方法才会形成草案。
2. **核实。** 引擎确认本轮已结束，并将引用的依据与工具自身记录核对，然后保存步骤和验证方法。回顾使用当前会话的模型和工具权限。
3. **共享试用版。** 同一项目中新连接的配置也会收到试用版。如果某个配置正在试用同一技能的其他版本，需先保留或回滚该版本，再接收新版本。
4. **复用。** 当新请求匹配已保存的任务短语时，钩子会提示智能体读取对应版本。可在 `status` 的 `active` 中查看生效版本，在 `usage` 中查看读取记录。

`skill-learning work --project .` 会重新检查待处理的草案，并列出仍在试用其他版本的配置。

<details>
<summary>用文件验证一条纠正规则</summary>

在示例项目中，将下面五行作为一条消息发送。智能体在本轮修改 `summary.md` 并结束本轮后，运行 `skill-learning work --project .`。`verification` 是相对于项目的路径。检查会查找与 `expected` 完全匹配的一整行。请打开文件确认该行是否紧跟标题。

```text
SKILL CORRECTION summary-source
trigger: 文档摘要
procedure: 将摘要写入 summary.md，在标题正下方单独一行标明来源。
verification: summary.md
expected: 来源 · notes.md
```

</details>

## 支持的工具和连接方式

`setup` 默认连接所有检测到的工具。如需限定范围，可以多次指定 `--target`。例如，`--target codex --target traycer` 会同时连接独立的 Codex CLI 和 Traycer。

| `--target` | 连接目标和钩子位置 | 支持的功能 |
|---|---|---|
| `codex` | Codex CLI · `$CODEX_HOME/hooks.json` | 每轮结束时学习、共享试用版、核实记录和对比运行 |
| `claude` | Claude Code · `.claude/settings.json` | 每轮结束时学习、共享试用版、核实记录和对比运行 |
| `antigravity` | Antigravity App / CLI · `.agents/hooks.json` | 将输入与父级 `Stop` 事件匹配后学习、共享试用版、确认文件读取 |
| `traycer` | Traycer 中默认和托管的 Codex 与 Claude Code 配置 | 各工具对应的功能，以及检测到 ACP 时的记录导入 |
| `traycer-acp` | Traycer Antigravity ACP · 对话记录目录 | 仅导入选定的记录，不安装钩子 |

<details>
<summary>连接示例与 Codex 钩子授权</summary>

```text
skill-learning setup --dry-run
skill-learning setup --project <project-folder> --target codex --target traycer
skill-learning doctor --project .
```

Codex 默认使用 `~/.codex/hooks.json`，只在获准的项目和选定的配置中收集依据。钩子定义更改后需重新批准。无法使用用户级设置时，可用 `skill-learning setup --target codex --codex-scope project` 将钩子安装到 `.codex/hooks.json`，此时 Codex 可能还会询问是否信任项目目录。包含本机路径的设置应留在本地。

`setup` 在终端和 JSON 的 `next_steps` 中列出各配置的启动命令。当 Traycer 托管路径过长时，命令会加入 `--no-daemon` 以避免 `path must be shorter than SUN_LEN` 错误。使用 `doctor` 检查目录信任状态和已批准的钩子数量。

</details>

<details>
<summary>打开新目录时提示连接</summary>

```text
skill-learning onboarding-install --dry-run
skill-learning onboarding-install
```

为检测到的 Codex 和 Claude Code 配置添加启动检查，包括 Traycer 中的配置。在 Codex 的 `/hooks` 中批准并开启新会话。在未连接的目录中，首次任务开始前可以选择连接、仅本次跳过或排除此目录以停止后续询问。

运行 `skill-learning onboarding-exclude --project <folder> --include` 恢复提示，或用 `skill-learning onboarding-install --remove` 移除启动检查。

</details>

<details>
<summary>工具未检测到、Traycer 配置和 ACP 导入</summary>

`No supported client found` 表示未找到用户主目录下的工具目录或 `PATH` 中的可执行文件。先启动一次工具再重试，或选择以下对应命令。

```text
skill-learning setup --target codex
skill-learning setup --target claude
```

首次启动前，Codex 和 Claude 可以使用 `~/.codex/sessions` 和 `~/.claude/projects`，或 `CODEX_HOME` 和 `CLAUDE_CONFIG_DIR` 下的对应位置。Antigravity 需要先启动一次来创建目录。

`--target traycer` 不包含独立客户端。如有需要，请添加 `--target codex` 或 `--target claude`。默认配置使用工具的默认目录，托管配置通过 Traycer 账户下的 `sessions` 或 `projects` 识别。自定义路径请查看 `skill-learning bind --help`。使用 ACP 时，请从已登记的项目中选择对话记录并传入完整路径。

```text
skill-learning import-antigravity --project . --profile traycer-acp --transcript <transcript_full.jsonl>
```

</details>

## 如何决定是否保留试用版

![用同一任务比较上一版和试用版，隐去版本信息后评分两次。是否采用建议由你决定。](docs/images/review.zh-CN.svg)

共享试用版与评估试用版是两个独立步骤。手动或定时运行 `skill-learning review` 后，Codex 或 Claude Code 会在隔离会话中分别用上一版和试用版执行同一任务。首次创建的技能与不使用该技能的结果比较。评估会产生额外的模型调用。

**一个案例即可试跑。** 要获得保留或回滚建议，需准备两个主题，每个主题各有两个案例，且两个主题使用不同的固定材料。评审者在不知道版本的情况下，按同一套问题评分两次，并记录原始资料的内容是否得到保留。通过 `skill-learning assess` 提交结果。

| 建议 | 判断依据 |
|---|---|
| `keep` 保留 | 四个案例都保留了原始资料的内容，且每个案例的得分增幅都超过了重复评分的波动。 |
| `extend` 延长试用 | 依据不足、差异太小或结果不一致。 |
| `rollback` 回滚 | 评估资料齐全的情况下，试用版遗漏或破坏了原始信息，或至少两组得分的降幅超过了评分波动。 |

<details>
<summary>手动运行对比、评分并应用决定</summary>

在项目中运行 `skill-learning status --project .`。将 `active` 中的 `profile` 和 `skill` 用于命令，把 `current` 填入下方的 `trial`。选择当前登录账户可用的 `model` 和 `effort`。将创建试用版时未用过的 1 至 4 个案例保存为 `review.json`。

```json
{
  "trial": "replace-with-current-version",
  "model": "replace-with-model-id",
  "effort": "medium",
  "cases": [
    {
      "id": "case-1",
      "prompt": "请概括 launch.md 中的这条记录。试运行将于周五开始。",
      "rubric": "是否保留了周五开始的信息，并在标题正下方注明来源 launch.md？",
      "materials": {}
    }
  ]
}
```

上例用于试跑。正式评估时，为每个案例指定唯一的 `id` 和所属的 `topic`。在 `materials` 中，将每个 UTF-8 文件的相对路径映射到其 SHA-256 哈希值，路径相对于 `review.json` 所在目录。

```text
skill-learning review --project . --profile standalone --skill summary-source --round round-1 --manifest review.json
```

默认工具为 Codex。使用 Claude Code 时加上 `--tool claude`。重复运行同一轮会复用已完成的结果，仅补跑缺失的对比。更换工具、配置、试用版或评估文件时，请使用新的 `--round` 值。

盲评后按以下格式保存 `scores.json`。`case` 对应案例 ID，两个 `runtime_id` 分别取自 `completed` 中对应结果的 `evidence.runtime_id`。用真实的独立评分替换示例布尔值。每个内层数组按相同题序记录各题是否通过。

```json
{
  "pairs": [
    {
      "case": "case-1",
      "baseline": {
        "runtime_id": "replace-with-baseline-id",
        "scores": [[true, false], [true, false]],
        "preserved": true
      },
      "trial": {
        "runtime_id": "replace-with-trial-id",
        "scores": [[true, true], [true, true]],
        "preserved": true
      }
    }
  ]
}
```

```text
skill-learning assess --project . --review REVIEW_ID --evidence scores.json
```

将 `REVIEW_ID` 换成对比结果的 `id`。建议不会自动切换版本。保留时，将 `VERSION_ID` 替换为 `current` 的值。回滚会恢复该配置之前的选择。下列命令**只执行所选的一条**，使用 Claude Code 时加上 `--tool claude`。延长试用时两条都不执行。

```text
skill-learning keep --project . --profile standalone --skill summary-source --version VERSION_ID
```

```text
skill-learning rollback --project . --profile standalone --skill summary-source
```

</details>

## 定时评估

<details>
<summary>每天检查所有已连接的项目</summary>

在 Windows 上，先预览队列，再为当前登录账户注册一个共用任务。示例在当地时间每天早上 5 点运行。其他系统可使用系统调度器定时运行 `skill-learning daily-review`。

```powershell
skill-learning daily-review --dry-run
skill-learning daily-install --account "$env:USERDOMAIN\$env:USERNAME" --at 05:00
```

默认路径为 `~/.portable-skill-learning/daily-reviews/<project-id>/review-queue/<skill>.json`。在预览列出的项目队列中放入以技能名命名的 JSON 文件和配套材料。每次运行都会查找已连接的项目，每个项目最多启动或继续一项就绪的对比。结果写入状态目录的 `daily-reviews/last-run.json`。

默认工具为 Codex。使用 Claude Code 时，在 JSON 中添加 `"tool": "claude"`。省略 `profile` 时优先使用 `traycer-ambient`，也会检查其他匹配配置。要保留现有队列，请在预览与 `daily-install` 命令中为每个项目添加 `--queue PROJECT DIRECTORY`。

</details>

<details>
<summary>在 Windows 上安排一次性评估</summary>

在项目中打开 PowerShell，替换示例中的配置、技能和日期时间。`--due` 需包含 UTC 偏移量。示例为韩国时间早上 5 点，即北京时间早上 4 点。

```powershell
skill-learning schedule `
  --project . --profile 'standalone' --skill 'example-skill' `
  --round 'round-1' --manifest '.\review.json' `
  --account (whoami) --due '2027-01-15T05:00:00+09:00'
```

在任务计划程序中按返回的任务名检查下次运行时间。指定账户必须处于登录状态，睡眠期间错过的任务可在唤醒后运行。

</details>

<details>
<summary>在 Windows、Linux 或 macOS 上每天运行指定轮次</summary>

以下示例每天在当地时间早上 5 点运行指定的 `review.json`，同一轮已完成的结果会被复用。为每个项目设置不同的任务名和绝对路径。使用已连接的账户，并确保能从其 `PATH` 中找到 `codex`。自定义状态目录时，在 `review` 或 `schedule` 前添加 `--state <absolute-path>`。

**Windows** · 在[任务计划程序](https://learn.microsoft.com/en-us/windows/win32/taskschd/starting-an-executable-daily)中添加每日触发器和“启动程序”操作。程序路径使用 `(Get-Command skill-learning).Source` 的输出，参数参考下例。

```text
review --project "C:\path\to\project" --profile standalone --skill example-skill --round round-1 --manifest "C:\path\to\review.json"
```

**Linux / macOS** · 将以下脚本保存为 `run-skill-review.sh`。通过 `command -v skill-learning` 和 `command -v codex` 查找实际路径，再替换示例的路径、配置和技能。

```sh
#!/bin/sh
set -eu
export PATH="/absolute/path/to/codex-bin:$PATH"
exec "/absolute/path/to/skill-learning" review \
  --project "/absolute/path/to/project" --profile standalone \
  --skill example-skill --round round-1 --manifest "/absolute/path/to/review.json"
```

**Linux · [systemd](https://www.freedesktop.org/software/systemd/man/latest/systemd.timer.html)**

`~/.config/systemd/user/skill-review.service`

```ini
[Service]
Type=oneshot
ExecStart=/bin/sh "/absolute/path/to/run-skill-review.sh"
```

`~/.config/systemd/user/skill-review.timer`

```ini
[Timer]
OnCalendar=*-*-* 05:00:00
Persistent=true

[Install]
WantedBy=timers.target
```

保存两个文件，启用定时器并检查下次运行时间。

```sh
systemctl --user daemon-reload
systemctl --user enable --now skill-review.timer
systemctl --user list-timers skill-review.timer
```

**macOS · [launchd](https://developer.apple.com/library/archive/documentation/MacOSX/Conceptual/BPSystemStartup/Chapters/ScheduledJobs.html)**

`~/Library/LaunchAgents/com.example.skill-review.plist`

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
  <dict>
    <key>Label</key>
    <string>com.example.skill-review</string>
    <key>ProgramArguments</key>
    <array>
      <string>/bin/sh</string>
      <string>/absolute/path/to/run-skill-review.sh</string>
    </array>
    <key>StartCalendarInterval</key>
    <dict>
      <key>Hour</key>
      <integer>5</integer>
      <key>Minute</key>
      <integer>0</integer>
    </dict>
  </dict>
</plist>
```

在已登录的账户中验证文件、加载任务并检查结果。

```sh
plutil -lint "$HOME/Library/LaunchAgents/com.example.skill-review.plist"
launchctl bootstrap "gui/$(id -u)" "$HOME/Library/LaunchAgents/com.example.skill-review.plist"
launchctl print "gui/$(id -u)/com.example.skill-review"
```

</details>

## 更新和卸载

```text
uv tool upgrade improve-skills-loop-system
```

若要改用用户级钩子，请使用原来的 `--target` 选项重新运行 `skill-learning setup`。批准新钩子前仍可使用项目钩子。即使两者都收到同一 Codex 事件，也只会处理一次。已有的学习依据和评估计划会保留。

<details>
<summary>从 GitHub 安装或从旧版 PyPI 包迁移</summary>

如需在发布前安装 `main` 分支的最新提交，需要先安装 Git。

```text
uv tool install "git+https://github.com/GIY0201/Improve-Skills-loop-System.git"
```

从旧包 `portable-skill-learning` 迁移时，请先在每个已连接的项目中运行 `skill-learning teardown`，解除旧钩子连接。已保存的技能和记录会保留。

```text
uv tool uninstall portable-skill-learning
uv tool install improve-skills-loop-system
```

在每个项目中使用原有选项重新运行 `skill-learning setup`。如使用 Codex，批准新钩子，然后开启新会话。

</details>

<details>
<summary>断开项目连接并卸载工具</summary>

在每个已连接的项目中运行 `skill-learning teardown`。该命令会断开用户级钩子连接并移除工具添加的项目钩子，同时保留原有设置和学习依据。断开所有项目后，移除共用的 Codex 学习钩子。

```text
skill-learning codex-user-uninstall
```

如果启用了启动检查，请运行 `skill-learning onboarding-install --remove`。最后运行 `uv tool uninstall improve-skills-loop-system`。

</details>

## 设计思路与开发

设计参考了两个项目。Nous Research 的 [Hermes Agent](https://github.com/NousResearch/hermes-agent) 启发了在工作中把用户纠正和已验证的解决方法整理成技能的做法。Microsoft 的 [SkillOpt](https://github.com/microsoft/SkillOpt) 启发了用未参与修改的任务评估效果的做法。你可以在下次任务中试用规则，再根据对比结果决定是否保留。

在[仓库](https://github.com/GIY0201/Improve-Skills-loop-System)根目录运行测试。各命令的参数可通过 `skill-learning <command> --help` 查看。

```text
uv run --no-project --with pytest python -m pytest
```

[MIT 许可证](LICENSE)
