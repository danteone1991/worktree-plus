# worktree-plus

[![PyPI](https://img.shields.io/pypi/v/worktree-plus.svg)](https://pypi.org/project/worktree-plus/)

Python CLI (`wktree`). Not the Node.js package worktree-plus (`wtp`) and not the DSH Web plugin @xzhi/dsh-simple-worktree-plus.

Give a git worktree its own isolation envelope — and read the evidence back from `/proc`.

`worktree-plus` 把 git worktree 之外的**判断面**（MCP 服务、hooks、模型凭据、`DSH_HOME`、
sandbox 根、用户级 `AGENTS.md`）搬进那棵 worktree，然后启动一个一次性 DSH 宿主，
把每条轴到底隔没隔离从 `/proc` 读回来。

命令名 `wktree`，六个动词：`create` / `remove` / `list` / `plus` / `minus` / `install`。

## 六轴

| 轴 | 隔离什么 | 证据强度 |
|---|---|---|
| `dsh-home` | `DSH_HOME` 指向封套私有的 home | effect（读宿主 environ） |
| `agents` | `DSH_AGENTS_HOME` 指向封套私有的 agents 根 | effect |
| `mcp` | 共享 home 的 MCP 行不加载，只带本项目 `.dsh/*.patch.yml` | carrier（读 argv/文件） |
| `hooks` | hooks 只来自本项目 overlay；没配置就报 skip | carrier |
| `sandbox` | 宿主运行在这棵 worktree 里（`/proc/<pid>/cwd`） | effect |
| `credentials` | 封套里没有模型凭据材料，也没有意外的 `*_API_KEY` | carrier |

外加两条全局行：`boot`（探针宿主真的起来了，且每条挂载的行都激活了）与 `config-surface`（共享配置面没被写）。

## 与 `git worktree` 的差别

`git worktree` 只隔离**文件**；同一个会话仍然共用你的 MCP 服务行、hooks、模型凭据、
`DSH_HOME`、sandbox 根与用户级 `AGENTS.md`。
`wktree create/list/remove` 与 `git worktree` 行为一致（且不写任何配置）；
`wktree plus` 才是产品差异：**把判断面搬进树**，并给出每条轴读了什么、排除了哪种失败。

## 与 worktrunk / gwq / git-wt 的区别

worktrunk、gwq、git-wt 都是 **worktree 管理器**：让新建、切换、删除 worktree 更快，
给并行 agent 安排工作目录。worktree-plus 不抢这个位置——`create/list/remove` 只做到与
`git worktree` 一致且不写配置；产品差异在 `plus`：把 MCP / hooks / 凭据 / `DSH_HOME` /
sandbox 根 / 用户级 `AGENTS.md` 这层**判断面**搬进那棵树，并从 `/proc` 读回逐轴证据。
`plus/minus` 是 Linux + `/proc` 硬前提（非 Linux 以 69 明确失败），不做跨平台 worktree 管理。

## 安装

从 PyPI（已发布 `0.1.0`）：

```bash
pipx install worktree-plus     # 推荐：CLI 装进独立环境
# 或
pip install worktree-plus
```

从本仓构建的本地 wheel 安装（当前可实测的路径，在仓根执行）：

```bash
python3 -m venv /tmp/wktree-venv
/tmp/wktree-venv/bin/pip install build
/tmp/wktree-venv/bin/python -m build
/tmp/wktree-venv/bin/pip install dist/worktree_plus-0.1.0-py3-none-any.whl
/tmp/wktree-venv/bin/wktree --version
```

`python3 -m worktree_plus` 与 `wktree` 等价。斜杠命令 `/wktree-manager` 装一次即可：

```bash
wktree install --user                     # 写到 ~/.agents/skills/wktree-manager/SKILL.md
wktree install --project <项目目录>        # 或只写到 <项目>/.dsh/skills/
```

## 快速开始

```bash
# 1) 在仓根建一棵 worktree（新分支 feat-x，路径 = 同级目录 <repo>-feat-x）
wktree create feat-x

# 2) 看它落在哪（平表：main + linked）
wktree list

# 3) 给它加封套：起一个一次性宿主、读 /proc、停掉、打印证据表
wktree plus --path <worktree>

# 4) 用封套启动：私有 home，默认端口 18400（WKTREE_PORT 可改）
bash <state>/launch.sh

# 5) 收口：停掉记录的宿主、删状态目录；不动 worktree，也不删分支
wktree minus --path <worktree>
```

`<worktree>` 是第 1 步打印的路径；`<state>` 是第 3 步打印的 `state:` 行。

## 怎么读 `--plus` 的证据

打印表只有 `axis / status / strength / observed` 四列；完整证据在 `<state>/evidence.json`。

| 字段 | 含义 |
|---|---|
| `status` | `pass` / `skip`（该轴没配置）/ `fail`；任何一行 `fail` → 退出码 1、`ok=false`、给 `hint` |
| `strength` | `effect` = 从运行中的进程读回（`/proc`）；`carrier` = 读宿主启动时的 env/argv/文件 |
| `observed` | 实际读到的事实 |
| `expected` | 要求的事实 |
| `excludes` | 这条检查排除了哪种失败——**没有 `excludes` 的证据等于没说它证明了什么** |

`--json` 输出同一份数据，适合脚本消费。`--axes dsh-home,sandbox` 只决定出哪些证据行，
不删你的 overlay，也不改封套形状。

## 安全边界

- **不写 `~/.dsh`**：`config-surface` 行在探针前后比对共享 home 的配置面（顶层文件 + `profiles/` + `skills/`）；顶层 `.credentials.yaml` 与 `.anonymous-user-id` 属活宿主的运行态，不判。
- **不存凭据**：模型 key 只经环境变量进宿主；`--credential-env` 的进出记录只有指纹与元数据。
- **探针宿主即起即停**：`plus` 起的是几秒钟的一次性宿主，结束后端口回到空闲。
- **Linux + `/proc` 是 `plus`/`minus` 的硬前提**：非 Linux（或 `/proc` 缺失）时以退出码 `69` 明确失败，
  不会静默删状态；`create`/`list`/`remove`/`install` 只需 git+Python（非 Linux 真机未实测；本机 Linux 实测）。
- **DSH 版本口径**：本机实测 `0.2.2-rc.1`（Linux）；更早版本未测。

## 能力分层

- `create` / `list` / `remove` / `install`：只依赖 git 与 Python，任何能跑 bash 的 agent
  （DSH / Claude Code / Codex / 终端）都能用。
- `plus` / `minus`：需要 DSH 在 PATH 上（起的是 `dsh web` 宿主，证据读 `/proc`）。

## 限制

- **工作区桶不可变**：DSH 会话的 workspace 桶取自会话出生 cwd；切 cwd 不改桶，要独立桶就在新路径开新会话。
- **bwrap 的 `/tmp` 是每条 bash 命令私有的 tmpfs**：`touch /tmp/x` 返回 0 但不会留到命令之外；
  判断写没写成看真实文件系统，别只看退出码（Landlock 后端行为不同，别推广）。
- **v0.1.0 不做封套内增/删轴**：`--axes` 只筛选证据行，不改变封套的产品形状。

## 开发

```bash
python3 -m unittest discover -s tests -p 'test_*.py'          # 单元测试（不依赖平台）
WKTREE_INTEGRATION=1 python3 -m unittest tests.integration.test_envelope_real -v   # 真宿主（约 5 s，端口 18400–18599）
```

## 文档与许可

- 使用手册：[docs/wktree.md](docs/wktree.md)
- [CHANGELOG.md](CHANGELOG.md) · [CONTRIBUTING.md](CONTRIBUTING.md) · [SECURITY.md](SECURITY.md)
- 许可证：[MIT](LICENSE)
