# wktree — 给一个 worktree 装上它的隔离封套

> 面向使用者的最短路径。本文里的每条命令都可以直接复制；看不懂某一行时，先看 §6 的失败对照表。

## 0 它解决什么

`git worktree` 只隔离**文件**。一个 worktree 里的会话仍然共用你的：

- MCP 服务行（代码图谱、搜索……）
- hooks 配置
- 模型凭据
- `DSH_HOME`（会话、技能、profiles、workspace 登记）
- sandbox 根
- 用户级 `AGENTS.md` 与共享技能根

`wktree` 把这几样**搬进那个 worktree**，然后**启动一个一次性的 DSH 宿主去读内核事实**，
逐轴告诉你「这条轴在这个 worktree 里到底是不是隔离的」。

它**不做**：模型调用、常驻服务、客户端、跨机器。

## 1 前提

| 项 | 怎么验 |
|---|---|
| Linux + `/proc`（`plus`/`minus` 的硬前提） | `uname -s`；`test -f /proc/self/stat && echo ok` |
| git ≥ 2.17（`worktree`） | `git --version` |
| DSH 在 PATH 上（本机实测 `0.2.2-rc.1`；更早版本未测） | `dsh --version` |
| Python ≥ 3.9 | `python3 -V` |
| 端口 18400–18599 有空位（`plus` 会自动挑，这里只确认没人长期占着） | `ss -ltn \| grep -E ':184[0-9][0-9]\|:185[0-9][0-9]'` |

**非 Linux 上 `plus`/`minus` 会以退出码 `69` 明确失败**（读不到 `/proc` 就不假装验证过），
不会静默删任何状态；`create`/`list`/`remove`/`install` 不受平台限制。

不需要任何 MCP 服务：封套本身不依赖它们；只有当你自己的项目 overlay 里写了 MCP 行时才需要对应的服务。

**能力分两层**：`create/list/remove` 只依赖 git 与 Python（非 Linux 真机未实测；本机 Linux 实测），
任何能跑 bash 的 agent（DSH / Claude Code / Codex / 终端）都能用；只有 `plus/minus` 封套需要 DSH——
它起的是 `dsh web` 宿主，证据读的是 `/proc`。

## 2 装

从 PyPI（**发布后可用**；当前先用下面的本地 wheel）：

```bash
pipx install worktree-plus     # 推荐：CLI 装进独立环境
# 或
pip install worktree-plus      # 装进当前 Python 环境
```

从本地构建产物（当前可实测的路径，在仓根执行）：

```bash
python3 -m venv /tmp/wktree-venv
/tmp/wktree-venv/bin/pip install build
/tmp/wktree-venv/bin/python -m build
/tmp/wktree-venv/bin/pip install dist/worktree_plus-0.1.0-py3-none-any.whl
/tmp/wktree-venv/bin/wktree --version   # 期望：wktree 0.1.0 (create/remove/list/plus/minus/install)
```

装好后把 `wktree` 放进 PATH 即可；`python3 -m worktree_plus` 与 `wktree` 等价。

装斜杠命令（装一次，所有项目可用，**不写 `~/.dsh`**）：

```bash
wktree install --user       # 写入 ~/.agents/skills/wktree-manager/SKILL.md
```

之后在 DSH 会话里输入 `/wktree-manager --create feat-x`。
只给某个项目装：`wktree install --project <项目目录>`（写入 `<项目>/.dsh/skills/`）。

## 3 建一个 worktree

在**仓根**执行（`git worktree` 认的是当前目录所在仓库）：

```bash
/wktree-manager --create feat-x
```

或直接用命令：

```bash
wktree create feat-x                 # 新分支 feat-x，路径 = 同级目录 <repo>-feat-x
wktree create --from main hotfix     # 从 main 起
wktree create --path /tmp/try-it     # 指定路径（位置参数是分支名，--path 才是路径）
wktree list                          # 谁在哪
wktree remove feat-x                 # 删掉（脏树要 --force）
```

| 事实 | 值 |
|---|---|
| 写什么 | CLI 只写 `.git/worktrees/<路径基名>`；不写任何配置。走官方 `create_worktree` 时另会建 `.agents/worktrees/<name>` 与其中的 `.gitignore(*)`（被 git 忽略） |
| 退出码 | `0` 成功 / `1` git 拒绝或证据行失败 / `2` 命令行语法错 / `64` 用法（坏分支名、目标已存在、main worktree、没有匹配的 worktree） / `69` 环境不满足（不在 git 树里、18400–18599 全被占、缺技能模板、非 Linux 的 `plus`/`minus`） |
| 切换 | 斜杠命令用 `working_directory` 把会话切到新树；CLI 打印 `worktree/branch/base/switch/git` 五行，自己不切 |

`wktree list` 输出的是**一张平表**（`main` 一张 + 若干 `linked`，每项是 head 前 12 位、路径、分支），
**没有结构图**——git 的模型本身就是一个 main 加 N 个 linked，没有层级可画。

切到一棵**已经存在**的树没有 `wktree switch` 这个动词：用会话的 `working_directory` 工具切 cwd
（DSH 的工作区桶取自出生 cwd，切 cwd 不改桶，见 §7）。

> 若你的 profile 装了官方 `@deepseek-ai/dsh-experimental-tool-worktree`，
> `/wktree-manager --create` 会优先用它的 `create_worktree` 工具（建在 `.agents/worktrees/<name>`）；
> 没有该插件时自动退回 `wktree create`。

## 4 给这棵树加封套

```bash
wktree plus --path <worktree>
```

它会做四件事，大约 3–5 秒（`boot` 1.4 s + 固定等待 2.5 s 让启动日志落盘）：

1. 在 `${XDG_STATE_HOME:-~/.local/state}/wktree/<worktree 目录名>-<branch>-<hash>/` 建私有
   `dsh-home/` 与 `agents/`（0700）。注意目录名取的是 **worktree 的目录基名**，所以
   `<repo>-<branch>` 这种树会得到 `repo-branch-branch-hash`（分支名出现两次）；以输出里的
   `state:` 行为准，别自己拼；
2. 把你项目 `.dsh/*.patch.yml` 原样带进 overlay 列表（没有就不带）；
3. 在私有 home 里把这个 worktree 注册成一个 workspace（`storages/workspace.json`），这样
   `launch.sh` 起的 GUI 里能直接建会话——空 home 的目录选择器在无桌面环境里会失败；
   再用 `DSH_HOME`/`DSH_AGENTS_HOME` 起一个 `dsh web --no-open` 的临时宿主，读 `/proc`；
4. 停掉它，打印证据表并写 `evidence.json`（`log_tail` 已把 token 抹成 `<redacted>`）。

输出长这样：

```text
worktree: /path/to/repo-feat-x
state:    /home/you/.local/state/wktree/repo-feat-x-feat-x-1a2b3c4d
probe:    listening=True boot=1.4s stopped=True

axis           status strength observed
dsh-home       pass   effect   DSH_HOME=~/.local/state/wktree/…/dsh-home
agents         pass   effect   DSH_AGENTS_HOME=~/.local/state/wktree/…/agents
mcp            pass   carrier  home has no cordis.patch.yml; patches=0
hooks          skip   carrier  no .dsh/hooks.json in this worktree
sandbox        pass   effect   host cwd=/path/to/repo-feat-x; DSH_PERMISSION_MODE=workspace-write (unset)
credentials    pass   carrier  files=['.credentials.yaml(161B)']; model-credential material=none; unexpected *_API_KEY in env=none
boot           pass   effect   0 failed entries
config-surface pass   carrier  changed=none

evidence: /home/you/.local/state/wktree/…/evidence.json
launch:   bash /home/you/.local/state/wktree/…/launch.sh
```

状态目录里你会看到这些文件（都由 `plus` 生成）：

| 文件 | 用途 |
|---|---|
| `dsh-home/` `agents/` | 私有 `DSH_HOME` 与 agents 根（0700） |
| `env.sh` | 两个 `export`，`source` 后可自己起宿主 |
| `launch.sh` | 用私有 home 起宿主；`WKTREE_PORT` 可改端口 |
| `evidence.json` / `evidence.jsonl` | 本次与历史证据；`evidence.json` 里 `contract` 说明怎么读（schema、轴、两种 strength 的含义），`probe` 记录探针宿主的命令行、环境变量名、端口、用时 |
| `plan.json` | 这次封套的决定（路径、overlay 列表、轴） |
| `probe.log` | 探针宿主的启动日志（**唯一保留原始 token 的文件**） |
| `credentials/enter-*.json` `exit-*.json` | 只在 `--credential-env` 时出现；含指纹、env 名、TTL、目的、退出残留列表，**不含明文** |

`agents` 行的 `observed` 会同时报两件事：私有 agents 根里有没有 `AGENTS.md`、以及共享 agents 根
（`~/.agents/AGENTS.md`）是否存在。封套不删共享的那份，只是让链路不再指向它。

`hooks` 行只反映**你自己的** `.dsh/*.patch.yml` 有没有被带进去；`plus` 不生成任何 hooks 配置。
DSH 自己的 cordis hooks 就在项目 overlay 里，这是唯一的来源。

`sandbox` 行证明**宿主跑在这棵树里**（`/proc/<pid>/cwd`）；出厂策略（`sandbox-policy`）又把这个目录
当作沙箱根（`workspaceRoot`）。如果你的 overlay 自己覆写了 `workspaceRoot`，这一行会在 `observed`
里点名那次覆写，但不裁决它对不对。

`workspace-write` 下有一条会误导读数的事实（2026-12-04 机制复现，Linux + bubblewrap 0.6.1）：
每条 bash 命令在一个独立的 mount namespace 里跑，`/tmp` 被挂成**这条命令私有的 tmpfs**——
`touch /tmp/x` 返回 0、在**同一条**命令里 `ls` 也看得见，但下一条命令和真实盘上都没有。
它不是越界被静默拒绝：`/tmp` 本来就是 `workspace-write` 允许写的临时区（两个 Linux 后端都授它），
写确实写进了会消失的地方。真正越出授权的路径（如 `~`、`/usr`）是**明确失败**：退出码 1 + `只读文件系统`。
同一模式换后端（Landlock）`/tmp` 写就会留下——这是**后端相关**的，别推广成「workspace-write 都这样」。
判断写没写成，看真实文件系统，别只看退出码。

### 怎么读这张表

| 列 | 含义 |
|---|---|
| `axis` | 哪条轴。`boot` 与 `config-surface` 是全局行，永远在 |
| `status` | `pass` / `skip`（该轴在这棵树里没配置）/ `fail` |
| `strength` | `effect` = 读运行中的进程（`/proc`）；`carrier` = 读启动参数与文件 |
| `observed` | 实际读到的事实；`expected` 与 `excludes` 在 JSON 里 |
| 整体 | 任何一行 `fail` → 退出码 1，`ok=false`，并给一条 `hint` |

**`excludes` 是最该看的一项**——它写明「这条检查排除了哪种失败」。它**不在打印的表里**，
在 `evidence.json` 的每一行上（打印表只放 `observed`）。没有 `excludes` 的证据，等于没说它证明了什么。

## 5 用封套启动，和收口

```bash
bash <state>/launch.sh          # 用私有 home 起你自己的宿主（默认端口 18400）
source <state>/env.sh           # 或者只导环境变量，自己决定怎么起
wktree minus --path <worktree>  # 收口：停掉记录的宿主、删状态目录
```

`minus` 只拆封套：先按 `<state>/host.pid`（`launch.sh` 写入，含 pid 与进程启动时刻）找到宿主：
启动时刻不符 = 陈旧记录，不杀；相符则 SIGTERM，3 秒不退再 SIGKILL。
**若杀不掉，状态目录保留**并返回 `alive: true`，不会留下一个还在跑、却已经没有记录的宿主。
确认停掉后再删掉 `<state>` 整个目录（含 `dsh-home/`、凭据进出记录），
**不动 worktree，也不删分支**。成功时退出码 0、打印 `removed <state 路径>`；`killed: true` 表示确实停掉了一个在跑的宿主。

要跑模型调用时，凭据只从环境进：

```bash
export DEEPSEEK_API_KEY=""      # 示例用空值；只在这一个 shell 里写真的，别落盘
wktree plus --credential-env    # 进入/退出记录 + 残留扫描
```

封套**从不写盘存凭据**；`enter`/`exit` 记录里只有指纹与元数据。退出时的残留扫描是两段：状态目录与工作树**逐文件全量**扫（跳过 `.git` `node_modules` 等依赖目录），`/tmp` 只扫本次运行后动过的文件——后者是时间窗口，不是全盘保证。

## 6 常见失败

> 下表的退出码与失败读数均于 2026-12-04 实测（Linux + DSH 0.2.2-rc.1）。

| 现象 | 原因 | 怎么办 |
|---|---|---|
| `hooks fail … ERR_MODULE_NOT_FOUND` | 你的 overlay 引用了 DSH 全局安装里没有的插件 | 装进封套的 home：`DSH_HOME=<state>/dsh-home dsh plugin --profile web add <包名>`；或把那一行从你的 overlay 里去掉。`--axes` 只决定出哪些证据，不删你的 overlay |
| `boot fail: 1 entry did not activate` | 同上，任何没解析到的行 | 同上 |
| `boot fail: host did not start (listening=False, boot_seconds=None)` | 探针宿主没起来（DSH 启动崩溃、端口或 overlay 问题；日志见 `<state>/probe.log`） | 先看 `<state>/probe.log` 里的 Traceback/Error；修好 DSH 或 overlay 后重跑 `wktree plus` |
| `sandbox fail` | 宿主 cwd 不是这棵工作树 | 用 `--path` 指到树根；别在子目录里跑 |
| `credentials fail` | 封套里出现了模型凭据材料 | 删掉那文件；私 home 里只允许宿主自己写的 `browser-session` 授权 |
| `69 not inside a git work tree` | 指错了目录 | `--path` 指到 worktree 根 |
| `69 … require Linux and /proc` | 在非 Linux 上跑 `plus`/`minus`，或容器没挂 `/proc` | 换 Linux（或把 `/proc` 挂回来）；文件相关的动词在别的平台照常可用 |
| 端口被占 | 18400–18599 被别的进程用了 | `wktree plus` 会自动挑空位；**全被占时 `plus` 以 `69` 失败**；`launch.sh` 用 `WKTREE_PORT=…` 覆盖 |

## 6.1 一条安全提醒

探针宿主启动时会把带一次性 token 的连接地址打进 `<state>/probe.log`。`evidence.json` 与打印输出里的
`log_tail` 已经把它抹成 `token=<redacted>`；**`probe.log` 是唯一保留原样的文件**。那个宿主已停、
token 随进程失效，但分享证据前仍建议先清 `probe.log`。

## 7 边界（写死的，不商量）

- **不写 `~/.dsh`**：`config-surface` 行每次比对**配置面**的 mtime/size——顶层文件 + `profiles/` + `skills/`。
  其它目录（`sessions/` `storages/` `llm-deepseek/` `logs/` …）是活宿主一直在写的运行态，不判；
  顶层 `.credentials.yaml`、`.anonymous-user-id` 同样是活宿主的运行态，不判。
- **不改权限模式**：探针会**继承**你 shell 的 `DSH_PERMISSION_MODE`（没设则不传，走出厂默认 `workspace-write`）；
  `sandbox` 行记原值，没设时显示合成的 `workspace-write (unset)`——那是标签，不是环境里的真值。
- **写盘判据看真实文件系统**：`workspace-write` 下真正越出授权的路径（如 `~`、`/usr`）**明确失败**
  （exit 1，`只读文件系统`）；但 Linux 的 bubblewrap 后端把 `/tmp` 挂成每条 bash 命令私有的 tmpfs，
  `touch /tmp/x` 返回 0、下一条命令就没了（§4 实测）。不要用退出码判断"写成了"。
- **不复制凭据**：模型 key 只经环境变量进宿主，且进出都有记录。
- **桶不可变**：DSH 会话的工作区桶取自出生 cwd；切 cwd 不改桶。要独立桶就在新路径开新会话。
- **不做常驻**：没有守护进程；`plus` 起的是几秒钟的探针宿主。
- **平台闸门**：`plus`/`minus` 读 `/proc` 才有证据；非 Linux 或 `/proc` 缺失时以 `69` 失败，不静默降级。
