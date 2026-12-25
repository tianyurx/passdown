# Passdown

Switch AI apps without explaining your project again. English below.

Passdown 是 AI 之间的交班记录：一个 MCP 服务。换一个 AI 或换一台电脑，都从这里接着做，不用从头讲。内容是普通的 Markdown 文件，历史由 git 保存。

**代码和记录分开**：这个仓库只有代码、测试和说明。记录放在你自己的另一个私有仓库，默认是 `~/ai-assets`；放在别处就设环境变量 `AI_ASSETS_DIR`。找不到那个文件夹时会直接报错，不会当成空的资产库。

| 类别 | 存什么 |
| --- | --- |
| 进行中的任务 | 做到哪、下一步、相关文件在哪。换一个 AI 直接接着做 |
| 记忆 | 项目目标、决定和理由、否决的方案、偏好 |
| 技能 | 做法的每个版本。至少 3 题测试过关才启用 |
| 工具 | 用什么、怎么用、需要什么条件，不存密钥 |
| 评测 | 测试题和每次测试的结果 |
| 反馈 | 结果被接受、修改还是退回，改了什么 |
| 经营 | 需求、渠道、成交、服务草稿，不存客户姓名和联系方式 |

**快速查看**：记录仓库的首页是目录，先列项目，再列没做完的事。点项目名看它的每一条，再点开看原文。目录在每次保存时自动更新，不要手改。AI 用 `list_records` 看同一份目录，只打开需要的几条。

**先给对的记录**：AI 打开项目时把你的原话放进 `task`，资产库直接带回最相关的几条，不靠 AI 自己想搜索词；没有就明说没有。按词找，所以每条记录另外存了几个“你可能会怎么问”的词（新记录保存时由 AI 一起写，旧记录的放在 `processing/<项目>/SEARCH-WORDS.tsv`，不改原始记录）。`close` 为真时多半对得上，为假时当作猜测，先读再用。77 个换了说法的问题里有 41 个标为 `close`，其中 38 个带回了正确记录；24 个不相关的问题里误标 1 个（12-23）。每件事都要遵守的规则另外标成“常用规则”，每次都带上。电脑上的小模型加 `"small": true`，内容更短：`python3 server.py open_project '{"project": "my-app", "task": "你的原话", "small": true}'`

**长期规则按项目带**：打开项目时，本项目的长期规则和所有项目通用的偏好会一起带上。项目有多少就带多少，简单的项目很短，规则多的项目会变长，最多 3000 字符（本地小模型 1200）。本项目的规则再多，也会给通用偏好留最多一半位置；放不下时会明说，让 AI 自己去读剩下的。

**已知限制（12-23 在本地模型 qwen3-coder:30b 上测到）**：资产库里没找到记录时，小模型仍可能自己编一条规则；要求中英两版的文案，它可能只写一种语言。涉及价格、日期和规则的内容，用之前先核对。

**记录和整理分开**：`projects/` 只放原始记录。分类、收起、合并这类后期处理用 `save_review`，单独存在 `processing/`，不改原始记录。每次整理都留一份，历史在记录仓库的 `PROCESSING.md`；要撤销，就再整理一次，把那几条标回“继续”。原始记录有了新进展，会自动回到没做完的列表。

**主动推进**：在 Claude Code 或 Codex 里说“继续推进”，AI 用 `next_work` 领下一件不需要你的事，做完存进度，再领下一件，领完就停。发布、花钱、合并、上线、删除、安装、登录和以你名义发消息，仍要你同意。资产库只负责给任务和停止条件，真正在跑的是 AI 应用。要它跑得更久，用应用自带的 `/goal`，例如：

`/goal 用 ai-assets 的 next_work 一件一件推进。出现下面任何一种情况就停：next_work 说 nothing_left；做完 3 件；只剩要我同意的步骤；满 20 轮。`

**第一次用**：在 GitHub 建一个私有仓库 `ai-assets` 放记录，克隆到 `~/ai-assets`，再把 [library-template](library-template) 里的 `.gitattributes` 和 `.gitignore` 放进去并提交到 `main`。两个 AI 同时保存时，目录文件靠它自动合并。

**接上一台电脑**（需要 git 和 Python 3.9 以上，不用装别的）：

```
git clone https://github.com/<你>/ai-assets ~/ai-assets
git clone https://github.com/tianyurx/passdown ~/passdown
claude mcp add --scope user ai-assets -- python3 ~/passdown/server.py
codex mcp add ai-assets -- python3 ~/passdown/server.py
```

**ChatGPT**（按 OpenAI 2026 年 12 月的文档写的，还没有在真实的 ChatGPT 里验证）：

- 桌面应用和 Codex 共用同一份 MCP 设置。上面的 `codex mcp add` 做完，桌面应用的 设置 → MCP servers 里就有它，能读也能存。
- 网页版只能连网上的地址。不用把记录放到别人的服务器上：用 OpenAI 的 [Secure MCP Tunnel](https://developers.openai.com/api/docs/guides/secure-mcp-tunnels)，让它的 `tunnel-client` 在你的电脑上启动这个服务（`--mcp-command "python3 ~/passdown/server.py"`），再在 ChatGPT 的 Plugins → Add custom MCP server 里选 Tunnel。电脑要开着。
- 网页版里 Pro 只能用读的工具（打开项目、看目录、查记录、取技能），不能保存；Business、Enterprise 和 Edu 可以保存。手机应用不能添加。

**自动更新**：在 Claude Code 和 Codex 的 `SessionStart` 和 `Stop` 两个钩子里都运行 `python3 ~/passdown/server.py hook`。开始时自动带出项目记录；文件改了却没更新资产库时，会让 AI 先补上再结束。只聊天、没改文件的时候不拦。同一个会话最多每 15 分钟提醒一次。会话没存就关掉的，下一个 AI 打开同一个文件夹时会看到上次留下的提交标题和文件名，再补一条短记录；不存聊天原话。不想接资产库的项目，把名字写进记录仓库的 `EXCLUDE.txt`，一行一个。没有钩子的手机应用只能靠说明提醒，不保证每次都存。

**固定说明（建议加上）**：钩子没开或用不了时，AI 常常拖到最后才存，中途换走就会丢进度。把下面三句放进应用自己的全局说明文件：Codex 是 `~/.codex/AGENTS.md`，Claude Code 是 `~/.claude/CLAUDE.md`。12-25 用关掉钩子的 Codex 试过：不加时 6 次里只有 2 次每一轮都存，加了之后 6 次每一轮都存；项目里有 11 件事没做完、又没说接哪件时，不加 5 次里只有 1 次提到其他几件，加了 3 次都提到。

```
# ai-assets library

- When the person starts or continues work, call the ai-assets tool open_project first.
- In every turn in which you changed files, or the person decided, rejected or corrected something: call save_records before your final answer. Save the decision, and a work record under the same name as before (all that is done so far and checked, the next step, where). Never leave it for the end of the conversation: this app can be closed at any moment, and the next AI app knows only what is saved.
- When they continue without naming a task and open_project lists several unfinished ones (open_work), say which one you take and name the others in one line, so they can pick another.
```

**接手时带什么**：除了没做完的事，还带最近做完的几件（`finished`），接手的 AI 才说得全做到哪了。没做完的不止一件、你又没说接哪件时，会列出全部（`open_work`），让 AI 说明接哪件、还有哪些。同一件事的新进度如果漏了旧进度里的内容，保存时会提醒补全。

它用电脑上已有的 GitHub 登录，自己不保存任何凭据。如果记录仓库变成公开的，它会拒绝保存。

**要知道的五件事**

- 每条记录是一个文件，从不改写。改动是一条新记录，所以能撤销，两个 AI 同时写也不会互相覆盖。
- 先存到这台电脑，再发到 GitHub。没发出去会明说，下次保存或打开项目时自动补发；会话中途被关掉，已写下的记录也会在下次补上。只发记录，仓库里你自己没推的其他提交不会被带出去。
- 放在记录仓库文件夹里、还没提交或没推送的其他文件（方案、图片、代码），每次打开项目时会自动检查，并复制到 GitHub 上单独的 `backup/…` 分支。你的文件和主分支都不动，旧的备份也留着。像密钥的文件和超过 20 MB 的文件不复制，会点名告诉你；超过一天没提交的也会提醒。想每天再兜底一次，就让电脑的定时任务运行 `python3 ~/passdown/server.py backup`：它不用 AI，也不花额度。只能在文件所在的那台电脑上跑，云端看不到你电脑里的文件。
- 删掉的内容仍留在 git 历史里，所以疑似密码、密钥和卡号会直接拒收。这种识别不可能全对，不要主动写进来。
- 测试由你自己的 AI 出答案和打分，没有第三方复核。电脑上有 Claude Code 2.1.269 以上时，用它自带的 `claude plugin eval` 跑更可靠：每题在空白环境里各答一遍，一遍带技能，一遍不带，再由另一个模型逐条打分。`test_skill` 加 `folder: true` 会写好题目并给出命令，`record_test` 直接读它的报告。它用你自己的订阅额度，题目放在 `~/.cache/ai-assets/tests`，不进仓库。

---

Passdown is the handover note between your AI apps: an MCP server for a personal AI library. Another AI app or another computer goes on from here, with nothing to explain twice. Plain Markdown files, with git as the history.

This repository holds only code, tests and docs. The records are in a separate private repository of your own: `~/ai-assets`, or the folder in `AI_ASSETS_DIR`. If that folder is missing, the server says so instead of showing an empty library. For a new library, create a private repository, clone it to `~/ai-assets`, and commit the files from [library-template](library-template) to `main`.

It keeps work in progress (what is done, the next step, where the files are) and six kinds of records: memory, skills (used only after passing at least 3 tests), tools, tests, feedback, and demand/channels/services. The front page of the records' repository is the directory: projects, unfinished work, and one line per record; it is rebuilt at every save, and AI apps read the same list with `list_records`. Sorting old records (`save_review`) is stored apart in `processing/` and never changes them. `next_work` hands an app the next task that needs nothing from the person, when they ask it to keep going. To connect a computer, run the four commands above; it needs git and Python 3.9+, uses the GitHub sign-in already on the computer and stores no credentials. It refuses to save when the records' repository is public. A save is committed on the computer first and then sent; what couldn't be sent, or was cut off when a session closed, goes out at the next save or `open_project`. Only records go to the main branch, never other commits of yours in that repository. Other files in that folder that are not committed or pushed are copied to a separate `backup/…` branch each time a project is opened; files that look like keys or are over 20 MB are named instead. For a daily check as well, let the computer's scheduler run `python3 ~/passdown/server.py backup`; it uses no AI. Run `python3 ~/passdown/server.py hook` from the SessionStart and Stop hooks of Claude Code and Codex: a session then starts with what is saved, and is asked to save when files changed (at most once in 15 minutes). If a session closes without saving, the next one in that folder is told the commit titles and file names it left, never what was said. Projects named in `EXCLUDE.txt` are left alone. Phone apps have no such hooks; there it depends on the app following the instructions. Without hooks an app tends to save late, and a switch in the middle loses work: put the three lines above (under "固定说明") into the app's own global instructions, `~/.codex/AGENTS.md` for Codex and `~/.claude/CLAUDE.md` for Claude Code. Tried on 2026-12-25 with Codex and its hooks off: it saved in every turn in 2 of 6 runs without them and in 6 of 6 with them. `open_project` also returns the last pieces of finished work (`finished`) and, when several tasks are unfinished and the message names none, all of them (`open_work`), so the next app can say how far things are and what else is open.

ChatGPT (written from OpenAI's documentation of December 2026; not yet checked in a real ChatGPT): the desktop app shares its MCP settings with Codex, so after `codex mcp add` it is there too, under Settings → MCP servers, to read and to save. ChatGPT on the web only connects to an address on the internet. Your records need not go to anyone's server for that: OpenAI's [Secure MCP Tunnel](https://developers.openai.com/api/docs/guides/secure-mcp-tunnels) lets its `tunnel-client` start this server on your own computer (`--mcp-command "python3 ~/passdown/server.py"`); then choose Tunnel under Plugins → Add custom MCP server. The computer has to be on. On the web, Pro can only use the tools that read (open a project, list, find, use a skill) and cannot save; Business, Enterprise and Edu can save. The phone apps cannot add a server.

A record is never rewritten: a change is a new record, so it can be undone and two apps can write at once. Deleted text stays in the git history, so things that look like passwords, keys or card numbers are refused; that check can't catch everything. Tests are run and marked by your own AI app; nobody else checks them. With Claude Code 2.1.269 or later, `test_skill` with `folder: true` writes the tests for its built-in `claude plugin eval`, which answers each one in an empty environment with and without the skill and has a second model mark every line; `record_test` reads its report. It uses your own plan.

Tests: `python3 -m unittest`

License: [MIT](LICENSE)

## 参考过的开源项目 / Learned from

- [beads](https://github.com/gastownhall/beads)（MIT）：先列出没有阻碍的任务，再认领。只借了做法，没有复制代码。
没有复制代码，只借鉴做法。Ideas only, no code copied: [ai-memory](https://github.com/akitaonrails/ai-memory) (MIT; hooks at the start and end of a session, handoffs), [Engram](https://github.com/rwnalds/engram) (MIT; replaced notes are kept out of search), [claude-mem](https://github.com/thedotmack/claude-mem) (Apache-2.0; what is worth saving and what to skip), [GBrain](https://github.com/garrytan/gbrain) (MIT; one library for chat apps and coding apps), Anthropic's skill-creator (Apache-2.0; test folders, with and without the skill), the feedback-learning skill in [microsoft/vscode](https://github.com/microsoft/vscode) (search first, save the general rule).
