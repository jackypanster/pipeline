# Quickstart: `pipe` & `plite` 跨机器快速上手手册

> 面向任意新机器上的任意 Agent / 开发者。**不绑定特定厂商或模型**——无论本机可用的是 Gemini、GPT、Claude、Grok、DeepSeek、GLM、Qwen、Kimi 还是私有网关模型，3 分钟即可跑通。

---

## 0. 30 秒选型：`pipe` 还是 `plite`？

| 维度 | `pipe`（3-Agent 4-Step） | `plite`（2-Agent 3-Step 轻量伴侣） |
|---|---|---|
| 适用任务 | 中/高风险、多文件、新接口/schema、需独立评审方案 | 低风险单卡（小 bugfix / 小功能 / 局部重构），0 HARD 且 ≤1 SOFT |
| 核心流程 | `plan ↔ plan-review` →（0 planner token）`impl ↔ verify ↔ review` | `worker → 外部 verify → 独立 reviewer` |
| 支持的 CLI / 模型 | **任意 CLI + 任意模型**（`runners.json` 自定义 `argv`） | 内置 `agy` / `claude` / `codex`（支持任意底层模型家族，见 §4） |
| 遇阻自动升档 | `runners.json` 可选配置 `implementer_escalated` | `--escalate-worker-model`（及可选 `--escalate-worker`） |
| 合并红线 | 永不自动合并；`ACCEPT` 后由人工 GO-gate 确认 | 永不自动合并；`APPROVED` 后由人工审查合并并 `mark` |

> **选型铁律**：本机只有 `pi` / `opencode` / 其他自定义 CLI、或任务命中任一高风险项（接口/schema 变更、资金/权限、跨仓、模糊验收）⇒ **直接用 `pipe`**。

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
    [ -d ~/.claude ] && mkdir -p ~/.claude/skills && { [ -e ~/.claude/skills/$n ] || ln -s ../../.agents/skills/$n ~/.claude/skills/$n; }
    [ -d ~/.codex ]  && mkdir -p ~/.codex/skills  && { [ -e ~/.codex/skills/$n ]  || ln -s ~/.agents/skills/$n ~/.codex/skills/$n; }
  done
  if [ -d ~/.pi/agent ]; then mkdir -p ~/.pi/agent/skills
    for n in pipe pipeline-impl pipeline-preflight; do
      [ -e ~/.pi/agent/skills/$n ] || ln -s ../../../.agents/skills/$n ~/.pi/agent/skills/$n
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
  [ -e ~/.agents/skills/plite ] || ln -s "$SRC" ~/.agents/skills/plite
  [ -e ~/.local/bin/plite ]     || ln -s "$SRC/scripts/plite.py" ~/.local/bin/plite
  [ -d ~/.claude ]   && mkdir -p ~/.claude/skills   && { [ -e ~/.claude/skills/plite ]   || ln -s ../../.agents/skills/plite ~/.claude/skills/plite; }
  [ -d ~/.codex ]    && mkdir -p ~/.codex/skills    && { [ -e ~/.codex/skills/plite ]    || ln -s ~/.agents/skills/plite ~/.codex/skills/plite; }
  [ -d ~/.pi/agent ] && mkdir -p ~/.pi/agent/skills && { [ -e ~/.pi/agent/skills/plite ] || ln -s ../../../.agents/skills/plite ~/.pi/agent/skills/plite; }
  echo "plite install OK" )
```

### 1.3 盘点本机可用 CLI 与模型（新机器必做）

```bash
which agy codex claude pi opencode aider 2>/dev/null || true
agy models 2>/dev/null | head -n 30 || true
cat ~/.codex/config.toml 2>/dev/null || true
cat ~/.pi/agent/settings.json 2>/dev/null || true
```

---

## 2. 任意模型选配规则（Grok / DeepSeek / Gemini / GPT / GLM / Qwen / Claude）

**唯一不可妥协的铁律：评审者不能审自己写过的方案或代码。**
- `pipe` 强制校验：`reviewer.model_id` 必须不同于 `planner`、`implementer`、`implementer_escalated` 以及本 feature 历史上所有参与过的贡献模型（跨 `resume` / 跨机器克隆均生效）。
- `plite` 强制校验：`reviewer` 的**模型家族**必须不同于 `worker`、`escalated_worker` 以及历史上所有 `contributing_families`。
- **强烈建议不同厂商家族交叉**（如 Google ↔ OpenAI、DeepSeek ↔ Grok、GLM/Qwen ↔ OpenAI/Anthropic），避开同家族盲区。

### 按本机资源速配参考

| 本机主要额度 | `planner`（强推理） | `implementer`（R1 省钱/快） | `implementer_escalated`（遇阻升档） | `reviewer`（独立强审） |
|---|---|---|---|---|
| AGY + Codex + Pi（零 Claude） | `agy` `Gemini 4 Neon (High)` | `pi` `group/pi-main` | `agy` `Orchestrator (Neon)` | `codex` `gpt-6.2-astra` |
| DeepSeek + Grok（经 `pi`/网关） | `pi` `deepseek/deepseek-reasoner` | `pi` `deepseek/deepseek-chat` | `pi` `deepseek/deepseek-reasoner` | `pi` `xai/grok-4` |
| 国产多模型（GLM + Qwen + DeepSeek） | `pi` `zhipu/glm-4.7` | `pi` `qwen/qwen3-coder` | `pi` `zhipu/glm-4.7` | `pi` `deepseek/deepseek-reasoner` |
| Claude + Codex | `claude` `opus` | `claude` `sonnet` | `claude` `opus` | `codex` `gpt-6.2-astra` |

> **关键防自审提醒**：`planner`、`implementer`、`implementer_escalated` 可以共享/梯次搭配，但 **`reviewer` 必须独占独立模型（且强烈建议独立厂商家族）**；绝不能让 `grok-4` 既当 `planner` 又当 `reviewer`。

---

## 3. `pipe` 快速上手

### 3.1 配置本机 `~/.config/pipeline/runners.json`（严禁提交到 Git）

可先自动探测生成模板，再按本机真实 CLI/模型修改：

```bash
RUNNER=~/.agents/skills/pipeline-coordinate/scripts/run-loop.py
python3 "$RUNNER" init-config
```

**通用 JSON 结构（任意 CLI 均可接入）**：

```json
{
  "planner": {
    "model_id": "deepseek/deepseek-reasoner",
    "argv": ["pi", "-p", "--no-session", "--no-mcp", "--mode", "json", "--model", "deepseek/deepseek-reasoner", "--", "{prompt}"],
    "prompt_via": "arg",
    "timeout_s": 900
  },
  "implementer": {
    "model_id": "qwen/qwen3-coder",
    "argv": ["pi", "-p", "--no-session", "--no-mcp", "--mode", "json", "--model", "qwen/qwen3-coder", "--", "{prompt}"],
    "prompt_via": "arg",
    "timeout_s": 1800
  },
  "implementer_escalated": {
    "model_id": "zhipu/glm-4.7",
    "argv": ["pi", "-p", "--no-session", "--no-mcp", "--mode", "json", "--model", "zhipu/glm-4.7", "--", "{prompt}"],
    "prompt_via": "arg",
    "timeout_s": 1800
  },
  "reviewer": {
    "model_id": "xai/grok-4",
    "argv": ["pi", "-p", "--no-session", "--no-mcp", "--mode", "json", "--model", "xai/grok-4", "--", "{prompt}"],
    "prompt_via": "arg",
    "timeout_s": 600
  }
}
```

配置要点：
1. **`argv` 必须显式绑定模型参数**（`--model` / `-m`），且不含 shell 语法（直接 JSON 字符串数组，不用 `shell=True`）。
2. **传参方式**：支持 `prompt_via: "arg"`（在 `argv` 中放 `{prompt}` 或 `{prompt_file}`）或 `prompt_via: "stdin"`（如 `codex exec --json -s read-only -m <model> -`）。
3. **可选 `implementer_escalated`**：省略即禁用（切勿填 `null`）。配置后，R1 始终用轻量的 `implementer`，仅在 **Step 4 打回**或**确定性 `verify` 失败**时自动切换至 `implementer_escalated`。
4. **真实 token 遥测**：`codex --json`、`claude --output-format json`、`agy --output-format json`、`pi --mode json` 会自动解析真实 token/cost；其他纯文本 CLI 也能正常运行（仅 `usage` 记为 `null`）。更多预设见 [runners.example.json](../skills/pipe/runners.example.json)。

### 3.2 目标仓库首次接入（仅需一次）

```bash
cd /path/to/target-repo
mkdir -p .pipeline
[ -e .pipeline/roles.yaml ] || cp ~/.agents/pipeline/roles.yaml .pipeline/roles.yaml
# 把 .pipeline/roles.yaml 里的 <autonomous-coding-skill> 替换为本机实际技能名后 commit
```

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
3. **纯文档/Skill 改写别用 feature-mode `pipe`**：修改 `SKILL.md` / 文档请直接改或走 `pipeline-improve`，避免触发无意义的代码变异测试。
4. **别手改 `~/.agents/pipeline`**：这是只读消费克隆；改协议或脚本请改源码仓并走 `pipeline-update` 同步。
