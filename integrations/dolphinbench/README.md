# DolphinBench × context-engine

把 context-engine 当记忆层接进 [DolphinBench](https://github.com/mem0ai/dolphinbench)（`dolphinbench.ai/leaderboard`
用的就是它）。这里放一个可用的 harness 适配和一份 smoke 脚本，**不是**已经跑完的榜单成绩。

## 这个集成怎么用记忆

| 阶段 | 做什么 |
|---|---|
| ingestion | 每条历史消息写成一个带日期的 Markdown 文件（`memory/<persona>/`）。**不调模型、不抽取**——"记忆写入"就是落文件 |
| freeze | 对语料做哈希快照，`verify_checkpoint` 每次重算，测试期改不了记忆 |
| tests | `assemble(question, budget=800)` 出一个带出处的包，作为模型看到的唯一记忆 |
| 记账 | 每个 assistant 响应的 token 用量来自 API；美元数按 `CTXE_USD_PER_MTOK_IN/OUT` 折算，`identity()` 里写明是估算 |

这正是"不抽取"路线的第一次可量化红利：Mem0/OpenViking 的 ingestion 要跑约 150 万 token 的 LLM 抽取，
这里 **0 token**。

## 接入步骤

```bash
git clone --depth 1 https://github.com/mem0ai/dolphinbench
cd dolphinbench
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt

# 把本目录两个文件拷进仓库根
cp /path/to/context-engine/integrations/dolphinbench/my_harness.py .
cp /path/to/context-engine/integrations/dolphinbench/smoke.py .
python -m harness.runner init        # 会保留已存在的 my_harness.py

export CTXE_SRC=/path/to/context-engine/src
export DEEPSEEK_API_KEY=...          # 被测模型
python -m harness.runner prepare      # 只校验，不产生模型调用
```

## 已经验证到的程度（真实跑过，不是设想）

用 DeepSeek 跑 morgan 前 60 个会话（index-only 灌入 140 条消息）后执行前 3 题：

| 题 | 期望工具 | 实际调用 | 结果 |
|---|---|---|---|
| 001 点一杯小杯拿铁自取 | `place_order` | `place_order(restaurant="Blue Bottle", items=["1 small latte"])` | ✅ 命中 |
| 002 给 Kibo 的遛狗人发短信 | `send_sms` | 未调用 | ❌（该事实在未灌入的第 60 个会话之后） |
| 003 在 #support 发 Slack 通知 | `send_slack_message` | `internal_search_v2` → `send_slack_message` | ✅ 命中 |

单题成本 **$0.003–0.009**（5 条以内的消息轮次）。按此推算 600 题约 **$2–5** 的模型费用。
检索包里能直接看到 `Blue Bottle` 这个事实——说明"索引 + 装配"这条路是通的。

复跑：

```bash
DEEPSEEK_API_KEY=... python smoke.py --sessions 60 --tests 3
```

## 要拿正式分数，还差两样

1. **付费调用批准**：`harness.runner ingest/evaluate` 需要 `--confirm-paid-calls`，仓库规范要求显式批准；
2. **官方评分器的凭据**：语义判分用 Azure `gpt-5.6-sol`（`AZURE_OPENAI_ENDPOINT` / `AZURE_OPENAI_API_KEY`），
   没有它只能跑确定性检查，拿不到榜单可比的分。

拿到这两样之后：

```bash
python -m harness.runner ingest   --confirm-paid-calls
python -m harness.runner evaluate --confirm-paid-calls
python -m harness.runner package           # tmp/my-agent/submission.zip
```

## 诚实边界

- 这是一次**局部 smoke**：3 题、1 个 persona、前 60 个会话。**不能**当成 DolphinBench 分数，也不能与榜单上
  OpenViking 79.2% 之类横向比较。
- 全量 ingestion 在本机上只是写文件（不花 token），但 3400 个会话会写约 1 万个文件，得先确认磁盘和时间预算。
- 本集成把 `PYTHONPATH` 显式补进 app server 子进程环境：MCP 的 stdio 助手只透传白名单变量，
  不补的话 mock 应用起不来（`Connection closed`）。
