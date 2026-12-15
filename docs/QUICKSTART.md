# Quickstart: `pipe` & `plite` 跨机器快速上手手册

> 面向任意新机器上的任意 Agent / 开发者。**不绑定特定厂商或模型**——无论本机可用的是 Gemini、GPT、Claude、Grok、DeepSeek、GLM、Qwen、Kimi 还是私有网关模型，3 分钟即可跑通。

---

## 0. 30 秒选型：绝大多数任务默认 `pipe`，低风险单卡可选 `plite`

> **默认主流程**：绝大多数开发任务都应该走 **`pipe`（3-Agent 4-Step）**——1 个前沿模型出方案、1 个最便宜够用的模型写代码、1 个最稳的独立模型同时审方案和审代码，三者优先来自不同厂家。
> - **自动连续运转**：启动后 3 个 Agent 全自动跑完 4 步闭环（方案通过后释放 Planner，Phase II 0 planner token 自动循环执行与评审），**直到 `ACCEPT` 停下等人工最终验收并合入主分支**。
> - **防无限烧 token 熔断**：方案评审或代码评审任一阶段**连续打回 3 次**，立刻停机（`exit 2`）等人介入。

| 维度 | `pipe`（3-Agent 4-Step，**默认主力**） | `plite`（2-Agent 3-Step，**可选轻量伴侣**） |
|---|---|---|
| 适用任务 | 绝大多数功能、重构、跨文件、接口/schema、需独立方案评审 | 仅限严格低风险单卡（小 bugfix / 局部改动），0 HARD 且 ≤1 SOFT |
| 核心流程 | `plan ↔ plan-review` →（0 planner token）`impl ↔ verify ↔ review` | `worker → 外部 verify → 独立 reviewer` |
| 支持的 CLI / 模型 | **任意 CLI + 任意模型**（`runners.json` 自定义 `argv`） | 内置 `agy` / `claude` / `codex`（支持任意底层模型家族，见 §4） |
| 熔断与升档 | 任一评审连续打回 3 次自动停机；可选 `implementer_escalated` 遇阻升档 | 达轮次上限停机；可选 `--escalate-worker-model` 遇阻升档 |
| 合并红线 | 永不自动合并；`ACCEPT` 后由人工终验并走 GO-gate 合并 | 永不自动合并；`APPROVED` 后由人工审查合并并 `mark` |

> **选型铁律**：不确定风险等级、本机只有 `pi` / `opencode` / 其他自定义 CLI、或任务命中任一高风险项（接口/schema 变更、资金/权限、跨仓、模糊验收）⇒ **直接用 `pipe`**。

---

## 1. 新机器安装（一次搞定）

### 1.1 安装 `pipe`（以及全套 `pipeline-*` skills）

```bash
( set -e
  [ -e ~/.agents/pipeline ] || git clone https://github.com/jackypanster/pipeline.git ~/.agents/pipeline
  mkdir -p ~/.agents/skills
  for d in ~/.agents/pipeline/skills/*/; do [ -f "${d}SKILL.md" ] || continue; n=$(basename "$d")
    [ -e ~/.agents/skills/$n ] || [ -L ~/.agents/skills/$n ] || ln -s ../pipeline/skills/$n ~/.agents/skills/$n
  done
  for d in ~/.agents/pipeline/skills/*/; do [ -f "${d}SKILL.md" ] || continue; n=$(basename "$d")
    [ -d ~/.claude ] && mkdir -p ~/.claude/skills && { [ -e ~/.claude/skills/$n ] || [ -L ~/.claude/skills/$n ] || ln -s ../../.agents/skills/$n ~/.claude/skills/$n; }
    [ -d ~/.codex ]  && mkdir -p ~/.codex/skills  && { [ -e ~/.codex/skills/$n ]  || [ -L ~/.codex/skills/$n ]  || ln -s ~/.agents/skills/$n ~/.codex/skills/$n; }
  done
  if [ -d ~/.pi/agent ]; then mkdir -p ~/.pi/agent/skills
    for n in pipe pipeline-impl pipeline-preflight; do
      [ -e ~/.pi/agent/skills/$n ] || [ -L ~/.pi/agent/skills/$n ] || ln -s ../../../.agents/skills/$n ~/.pi/agent/skills/$n
    done
  fi
  echo "pipe install OK" )
```

日后升级只跑一条：`bash ~/.agents/skills/pipeline-update/scripts/update.sh`（不要手动编辑 `~/.agents/pipeline`）。

### 1.2 安装 `plite`（可选，位于 `exp/plite` 分支）

```bash
( set -e
  PLITE_REPO="$HOME/workspace/pipeline-plite"
  [ -d "$PLITE_REPO" ] || git clone -b exp/plite https://github.com/jackypanster/pipeline.git "$PLITE_REPO"
  SRC="$PLITE_REPO/experiments/plite-skill"
  mkdir -p ~/.agents/skills ~/.local/bin
  [ -e ~/.agents/skills/plite ] || [ -L ~/.agents/skills/plite ] || ln -s "$SRC" ~/.agents/skills/plite
  [ -e ~/.local/bin/plite ]     || [ -L ~/.local/bin/plite ]     || ln -s "$SRC/scripts/plite.py" ~/.local/bin/plite
  [ -d ~/.claude ]   && mkdir -p ~/.claude/skills   && { [ -e ~/.claude/skills/plite ]   || [ -L ~/.claude/skills/plite ]   || ln -s ../../.agents/skills/plite ~/.claude/skills/plite; }
  [ -d ~/.codex ]    && mkdir -p ~/.codex/skills    && { [ -e ~/.codex/skills/plite ]    || [ -L ~/.codex/skills/plite ]    || ln -s ~/.agents/skills/plite ~/.codex/skills/plite; }
  [ -d ~/.pi/agent ] && mkdir -p ~/.pi/agent/skills && { [ -e ~/.pi/agent/skills/plite ] || [ -L ~/.pi/agent/skills/plite ] || ln -s ../../../.agents/skills/plite ~/.pi/agent/skills/plite; }
  echo "plite install OK" )
```

日后升级 `plite`：`git -C ~/workspace/pipeline-plite pull --ff-only`。若新机器 shell 未将 `~/.local/bin` 加入 `$PATH`，可执行 `export PATH="$HOME/.local/bin:$PATH"`，或直接用 `python3 ~/.agents/skills/plite/scripts/plite.py ...` 调用。

### 1.3 盘点本机可用 CLI 与模型（新机器必做）

```bash
which agy codex claude pi opencode aider 2>/dev/null || true
agy models 2>/dev/null | head -n 30 || true
cat ~/.codex/config.toml 2>/dev/null || true
cat ~/.pi/agent/settings.json 2>/dev/null || true
```

---

## 2. 三厂家分工与跨机器选配原则

**核心分工（优先 3 个角色来自 3 个不同厂家，按每台机器实际拥有的 CLI/模型灵活搭配）**：
1. **`planner`（出方案）**：选本机**最前沿的推理模型**（如 Gemini 4 / Claude 5.5 / Fable 5.2）。只在 Phase I 消耗一次 token，方案通过即退场。
2. **`implementer`（写代码执行）**：选本机**最便宜且够用的主力编码模型**（如 DeepSeek V4 / Qwen / GLM）；如遇打回或 verify 失败，可按需配 `implementer_escalated` 自动升档。
3. **`reviewer`（审方案 + 审代码）**：选本机**最稳的独立评审模型**（如 GPT 6.2）。

**唯一不可妥协的铁律：评审者不能审自己写过的方案或代码。**
- `pipe` 强制校验：`reviewer.model_id` 必须不同于 `planner`、`implementer`、`implementer_escalated` 以及本 feature 历史上所有参与过的贡献模型（跨 `resume` / 跨机器克隆均生效）。
- `plite` 强制校验：`reviewer` 的**模型家族**必须不同于 `worker`、`escalated_worker` 以及历史上所有 `contributing_families`。

### 按本机资源速配参考

| 本机主要额度 | `planner`（最前沿出方案） | `implementer`（最便宜写代码） | `reviewer`（最稳独立评审） | `implementer_escalated`（可选遇阻升档） |
|---|---|---|---|---|
| 三厂家主力（推荐） | `agy` `Gemini 4 Neon (High)` 或 `claude` `claude-5.5` / `fable-5.2` | `pi` `deepseek/deepseek-v4` | `codex` `gpt-6.2-astra` | `agy` `Orchestrator (Neon)` |
| AGY + Codex + Pi（零 Claude） | `agy` `Gemini 4 Neon (High)` | `pi` `group/pi-main` | `codex` `gpt-6.2-astra` | `agy` `Orchestrator (Neon)` |
| Claude + Codex（无 Pi） | `claude` `opus` | `claude` `sonnet` | `codex` `gpt-6.2-astra` | `claude` `opus` |
| 全 Pi 多厂家网关 | `pi` `google/gemini-4` 或 `anthropic/claude-5.5` | `pi` `deepseek/deepseek-v4` | `pi` `openai/gpt-6.2` 或 `xai/grok-4` | `pi` `zhipu/glm-4.7` |

> **关键防自审提醒**：`planner`、`implementer`、`implementer_escalated` 可按额度灵活搭配，但 **`reviewer` 必须独占独立模型（且强烈建议独立厂家）**；绝不能让同一模型既出方案/写代码又当评审。

---

## 3. `pipe` 快速上手

### 3.1 首次配置本机 `~/.config/pipeline/runners.json`（严禁提交到 Git）

**第一步：先跑自动探测，一键生成最简 3-Agent 基础配置**（自动读取本机 `agy` / `claude` / `pi` / `codex` 及 `~/.codex/config.toml`、`~/.pi/agent/settings.json` 中的模型；如果本机 CLI 不足 3 个，会明确打印 `NEEDS_EDIT` 提示你只需改哪几行）：

```bash
RUNNER=~/.agents/skills/pipeline-coordinate/scripts/run-loop.py
python3 "$RUNNER" init-config
```

**最简 3-Agent 基础模板（只需 3 块：`planner` / `implementer` / `reviewer`，首次使用无需写其他字段）**：

```json
{
  "planner": {
    "model_id": "Gemini 4 Neon (High)",
    "argv": ["agy", "--output-format", "json", "--mode", "auto", "--model", "Gemini 4 Neon (High)", "--dangerously-skip-permissions", "-p", "{prompt}"],
    "prompt_via": "arg",
    "timeout_s": 900
  },
  "implementer": {
    "model_id": "deepseek/deepseek-v4",
    "argv": ["pi", "-p", "--no-session", "--no-mcp", "--mode", "json", "--model", "deepseek/deepseek-v4", "--", "{prompt}"],
    "prompt_via": "arg",
    "timeout_s": 1800
  },
  "reviewer": {
    "model_id": "gpt-6.2-astra",
    "argv": ["codex", "exec", "--json", "-s", "read-only", "-m", "gpt-6.2-astra", "-"],
    "prompt_via": "stdin",
    "timeout_s": 600
  }
}
```

配置要点：
1. **换模型时同步修改 `model_id` 和 `argv`**。直接调用 `agy`、`claude`、`pi`、`mcode` 或 `codex` 时，在 `--` 之前写一次 `--model <模型名>`（Codex 也可用 `-m`）。模型名须与 `model_id` 一致，否则启动前退出并返回 64。用 JSON 字符串数组传参，不写 shell 语法。自定义包装器需自行保证绑定一致，runner 无法核实别名背后实际提供服务的模型。
2. **传参方式**：支持 `prompt_via: "arg"`（在 `argv` 中放 `{prompt}` 或 `{prompt_file}`）或 `prompt_via: "stdin"`（如 `codex exec --json -s read-only -m <model> -`）。
3. **进阶可选 `implementer_escalated`**：首次使用可完全省略。需要「平时用最便宜模型、仅在 **Step 4 打回**或 **`verify` 失败**时自动切更强模型」时，再按 [runners.example.json](../skills/pipe/runners.example.json) 补一个 `implementer_escalated` 块（切勿填 `null`）。
4. **真实 token 遥测**：`codex --json`、`claude --output-format json`、`agy --output-format json`、`pi --mode json` 会自动解析真实 token/cost；其他纯文本 CLI 也能正常运行（仅 `usage` 记为 `null`）。更多跨 CLI 预设见 [runners.example.json](../skills/pipe/runners.example.json)。

### 3.2 目标仓库首次接入（仅需一次）

```bash
cd /path/to/target-repo
mkdir -p .pipeline
[ -e .pipeline/roles.yaml ] || cp ~/.agents/pipeline/roles.yaml .pipeline/roles.yaml
# 把 .pipeline/roles.yaml 里的 <autonomous-coding-skill> 替换为本机实际技能名后 commit
```

> **依赖说明**：无头 `pipe`（`run-loop.py`）本身不依赖外部委托 skill；但跑到 `ACCEPT` 后若使用交互式 `pipeline-review` 走 GO-gate 合并（或人工中转各阶段），`pipeline-preflight` 会校验 `.pipeline/roles.yaml` 及对应委托 skill（`think`、`check`、`hunt`、`grill-me`，见 [README.md](../README.md#dependencies)）已安装。

### 3.3 日常 5 条命令

```bash
RUNNER=~/.agents/skills/pipeline-coordinate/scripts/run-loop.py

# 1. 启动全 4 步（推荐 --background；要求主干工作区干净）
python3 "$RUNNER" run --repo /path/to/repo --feature my-feat --idea "明确需求与验收目标" --background

# 2. 查看进度、心跳（elapsed/idle）、打回次数与 token 消耗
python3 "$RUNNER" status --repo /path/to/repo --feature my-feat [--json]

# 3. 查看实时日志
python3 "$RUNNER" logs --repo /path/to/repo --feature my-feat --tail 80

# 4. 回答 NEEDS_HUMAN 问题 / 中断后恢复（可先换 runners.json 中未冲突的模型）
python3 "$RUNNER" resume --repo /path/to/repo --feature my-feat [--answer "回答内容"] --background

# 5. 优雅停止后台任务（连同子进程组一并清理）
python3 "$RUNNER" stop --repo /path/to/repo --feature my-feat
```

退出码速查：`0` = `ACCEPT`（待人工 GO-gate 合并）｜`2` = 3 次打回熔断或重试上限｜`3` = `NEEDS_HUMAN` / `plan_fact` / `plan_design` / `env` 人工介入｜`4` = 模型冲突 / 脏工作区 / CLI 崩溃｜`64` = 配置或参数错误。

`run` / `resume` 前，若启动 `pipe` 的会话模型明显与 `planner` 或 `implementer` 相同，会先提醒（与 `reviewer` 相同没问题）；提醒不阻塞、不改配置。`ACCEPT` 后绝不新开或跳转窗口、终端、会话。启动 `pipe` 的会话直接接管交互式 `pipeline-review`，核对 reviewer 独立性和固定 SHA，展示 Review 与 diff 供人工终验，然后等待下一条直接输入的 `go` / `merge` / `confirm`。身份冲突、SHA 不一致或其他回复都会停止或撤销门禁；后台通知和 Agent 输出不算人工确认。

---

## 4. `plite` 快速上手（低风险单卡快跑）

### 4.1 任意底层模型与家族声明

`plite` 通过 `agy` / `claude` / `codex` 三种 CLI 驱动，自动识别 7 个模型家族前缀：
- `google`（`gemini` / `google` / `neon` / `argon`）
- `openai`（`gpt` / `o1` / `o3` / `o4` / `codex` / `openai`）
- `anthropic`（`claude` / `anthropic` / `opus` / `sonnet` / `haiku` / `fable`）
- `deepseek`（`deepseek`）｜`xai`（`grok` / `xai`）｜`zhipu`（`glm` / `zhipu`）｜`qwen`（`qwen`）

如果通过代理网关使用了**无法从名字自动识别的模型别名**（如 `kimi-k2`、`internal-coder-v2`），显式传入 `--worker-family` / `--reviewer-family` / `--escalate-worker-family` 即可。

### 4.2 日常 4 条命令

> 若 `plite` 未在 `$PATH` 中，把下面命令开头的 `plite` 替换为 `python3 ~/.agents/skills/plite/scripts/plite.py` 即可。

```bash
# 1. 启动低风险任务（含遇阻自动升档示例）
plite run \
  --repo /path/to/repo \
  --risk low \
  --task "给 status 命令补 --json 输出" \
  --acceptance "status --json 输出合法 JSON 且包含 ok/version；现有测试全绿" \
  --verify "pytest -q" \
  --worker agy --worker-model gemini-pro-orchestrator-neon \
  --escalate-worker-model gemini-4-neon-high \
  --reviewer codex

# 自定义/非默认家族示例（例如 DeepSeek 写、Grok 审；未知别名补 --*-family）
plite run ... \
  --worker claude --worker-model deepseek-v3 \
  --escalate-worker-model deepseek-reasoner \
  --reviewer codex --reviewer-model grok-4

# 2. 中断恢复（不传 --worker/--reviewer 可原样保留配对与升档目标；换额度时再显式指定）
plite resume --run-id <run_id>
plite resume --run-id <run_id> --reviewer codex --reviewer-model gpt-6.2-astra

# 3. 人工合入后回填观测数据
plite mark --run-id <run_id> --merged-sha <sha> --regression none_observed

# 4. 查看历史汇总与 token/成本统计
plite summary
```

---

## 5. 给所有新机器 Agent 的 4 条红线

1. **绝不提交本机模型配置**：`~/.config/pipeline/runners.json` 只留在本机；仓库文件里不硬编码具体厂商/模型名。
2. **绝不绕过隔离或自动合并**：遇到模型冲突（exit 4 / `PLITE ERROR`）或 3 次熔断（exit 2）必须停下报给人类；合并永远由人类确认。
3. **纯文档/Skill 改写别用 feature-mode `pipe`**：修改 `SKILL.md` / 文档请直接改或走 `pipeline-improve`，避免触发无意义的代码变异测试。要评审合入的 `pipeline-improve` 改动由独立的非交互作者运行改稿（只做授权范围内的事），发起对话不写稿、保持独立，之后在本对话评审并收 `go`；没有独立作者通路就停下。
4. **别手改 `~/.agents/pipeline`**：这是只读消费克隆；改协议或脚本请改源码仓并走 `pipeline-update` 同步。
