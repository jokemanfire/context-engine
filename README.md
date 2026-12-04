# Context Engine · 上下文引擎

## 没有记忆，没有技能，只有上下文。

> 记忆会过期，技能会过时，模型每次只吃一样东西：上下文。
> 不是删掉 MEMORY.md 和 SKILL.md，而是不再为它们各造一套检索、拼接和预算。

把记忆、技能、会话、文档砍成同一种 `ContextChunk`，交给一个装配器：
**一个排序、一次去重、一条硬预算、一条蒸馏线。**

```bash
ctxe pack "上次部署失败怎么排查" --budget 1500     # 一个包，带出处
ctxe mcp                                           # 同一个引擎，MCP 直接调
ctxe distill --out data/ctx-sft.jsonl              # 同一个包，变成训练数据
```

Context Engine 把这些东西统一成**一种中间表示**（`ContextChunk`），由一个装配器负责排序、去重和 token 预算，再用不同接口暴露给不同使用者：

- **Python API**：嵌进自己的 Agent / 服务
- **CLI（`ctxe`）**：人直接查和装配
- **HTTP/JSON**：跨语言、跨进程
- **MCP（stdio）**：让任意 MCP Host 的 Agent 直接调用

它还提供一个**蒸馏接口**：把上下文包导出成 SFT 数据，训练一个「上下文小模型」，在推理侧用同一个 `compress(text, max_tokens)` 契约做压缩。

---

## 为什么是「一个引擎」

| 资产 | 形态 | 生命周期 | 过去 | 现在 |
|---|---|---|---|---|
| 长期记忆 `MEMORY.md` | Markdown | 人工维护、长期 | 单独读取 | `kind=memory` 的块 |
| 技能 `SKILL.md` | Markdown + frontmatter | 按需加载 | 单独索引 | `kind=skill` 的块 |
| 会话记录 | JSONL | 追加、会过期 | 单独截断 | `kind=session` 的块 |
| 项目文档 | Markdown | 随仓库演进 | 塞进提示词 | `kind=doc` 的块 |

它们的差别是**生命周期和治理策略**，不是存储架构。把这些差别编码成 `kind / scope / priority / provenance` 元数据，就能共用一件事：

1. 同一套相关性排序（BM25-lite，CJK 感知）
2. 同一套去重（近重复只保留得分最高的一份）
3. 同一个硬预算装配器（`used_tokens <= budget_tokens`）
4. 同一条蒸馏流水线

分开做，就会得到三份互相不知道对方存在的上下文，重复、超预算、无法整体压缩。

## 架构

```mermaid
flowchart LR
    subgraph Sources
        M[memory<br/>MEMORY.md / USER.md / daily]
        S[skills<br/>SKILL.md trees]
        T[session<br/>JSONL transcripts]
        D[files<br/>docs / instructions]
    end
    M --> A[adapters]
    S --> A
    T --> A
    D --> A
    A --> C[ContextChunk<br/>kind · scope · priority · provenance]
    C --> R[rank<br/>relevance + kind + recency + priority]
    R --> U[dedupe]
    U --> B[assemble<br/>token budget]
    B --> P[ContextPack<br/>render / messages / json]
    P --> I1[Python API]
    P --> I2[CLI]
    P --> I3[HTTP]
    P --> I4[MCP]
    P --> K[distill<br/>SFT jsonl]
    K --> L[LoRA small model]
    L --> X[compress interface]
```

## 快速开始

```bash
git clone https://github.com/jokemanfire/context-engine
cd context-engine
python -m pip install -e .

# 直接跑内置 demo（4 类来源、13 个块）
ctxe -c examples/context-engine.toml stats
ctxe -c examples/context-engine.toml search "上下文引擎如何控制预算"
ctxe -c examples/context-engine.toml pack "上下文小模型怎么蒸馏" --budget 600
```

接入自己的 OpenClaw 风格工作区：

```bash
ctxe init --preset openclaw --home ~/.openclaw/workspace
ctxe pack "上次关于磁盘布局的决策" --budget 1500
```

## 四个接口，一个实现

### Python

```python
from context_engine import ContextEngine, load_config

engine = ContextEngine.from_config(load_config("context-engine.toml"))
engine.index()

bundle = engine.assemble("部署失败怎么排查", budget_tokens=1200)
print(bundle.render())          # 带 provenance 的上下文包
messages = bundle.to_messages() # 直接喂给模型
```

### CLI

```bash
ctxe search "预算" -k 5 --kind skill
ctxe pack "预算" --budget 800 --json
ctxe compress --query "预算" --max-tokens 800 --metrics
```

### HTTP

```bash
ctxe serve --port 8787
curl -s localhost:8787/v1/assemble -H 'content-type: application/json' \
  -d '{"query":"预算如何控制","budget":600}' | jq -r .text
```

`/v1/search`、`/v1/assemble`、`/v1/compress`、`/v1/distill/dataset`、`/v1/stats`、`/v1/reindex`、`/metrics`。

#### 生产部署

默认监听 `127.0.0.1`，没有鉴权。对外开放时**必须**带 token：

```bash
export CTXE_TOKEN=$(openssl rand -hex 32)     # 也可以 --token 直接传
ctxe serve --host 0.0.0.0 --port 8787 --token "$CTXE_TOKEN"
```

- 除 `/healthz`、`/v1/health` 外，所有路由要求 `Authorization: Bearer <token>`，比较用常量时间；未带或错误返回 `401` + `WWW-Authenticate`。
- CORS 默认关闭；要给浏览器控制台用时显式 `--allow-origin https://console.example`（同时放行 `OPTIONS` 预检）。
- 请求体上限默认 2 MB，可用 `--max-body` 调整（超出 `413`，不读入内存）；非法 JSON、`limit` 之类字段类型/范围不对给 `400`；已知路径用错方法给 `405`；未知路径 `404`。
- `--access-log` 每条请求打一行到 stderr（`<addr> <method> <path> <status>`）。
- **`/metrics`** 输出 Prometheus 文本格式：`ctxe_chunks`、`ctxe_requests_total`、`ctxe_responses_total{status=...}`、`ctxe_request_duration_seconds_sum/count`、`ctxe_inflight`（和其余路由一样要 token）。
- 连接空闲 30 秒自动断开（HTTP/1.1 keep-alive + 超时），不会被慢连接占住线程；收到 `SIGTERM`/`SIGINT` 会停止接收新请求并等待处理完再退出。
- 非回环地址且没配 token 时，启动会打印一条 WARNING。


### 索引持久化

默认每次启动都全量扫盘。工作区大了以后，把索引落到本地 SQLite 可以跳过没变过的文件：

```toml
[engine]
cache_path = "/var/lib/ctxe/index.sqlite"   # 或命令行 --cache /var/lib/ctxe/index.sqlite
```

- 启动时先算一遍源文件签名（每个文件的 `mtime` + `size`，加上 sources 配置）；与缓存里的一致就直接加载 chunk，**不读文件内容**。
- 任何文件变化、增删或 sources 配置改动都会让签名失效 → 自动回退全量扫描并重写缓存。
- 缓存文件损坏、无法写、或没有权限时**静默回退**到扫描：缓存只是加速，不参与正确性。
- `ctxe refresh`（`serve --watch` / `/v1/reindex`）之后会把新状态写回缓存，下一个进程直接复用。

### MCP

```json
{
  "mcpServers": {
    "context-engine": {
      "command": "ctxe",
      "args": ["mcp", "-c", "/path/to/context-engine.toml"]
    }
  }
}
```

暴露的工具：`context_search`、`context_assemble`、`context_compress`、`context_stats`、`context_sources`。单行 JSON-RPC 超过 8 MB 会直接回 `-32600 request too large` 并继续读下一行，不会把整行缓进内存。

## 蒸馏成上下文小模型

接口是三层，缺一不可：

```bash
# 1. 导出「完整包 -> 压缩包」SFT 数据（teacher 可换成任意 LLM）
ctxe distill --queries-file examples/queries.txt --out data/ctx-sft.jsonl

# 2. 先用 dry-run 看训练计划（不需要 GPU / 依赖）
ctxe train --dataset data/ctx-sft.jsonl --dry-run
#    真正训练（需要 pip install -e '.[train]'）
ctxe train --dataset data/ctx-sft.jsonl --model Qwen/Qwen2.5-0.5B-Instruct \
  --out checkpoints/ctx-distiller --cpu

# 3. 推理侧用同一个契约替换 teacher
ctxe compress --query "预算" --max-tokens 800 --model checkpoints/ctx-distiller
```

数据格式就是标准 chat SFT：

```json
{"messages":[
  {"role":"system","content":"You are a context distiller..."},
  {"role":"user","content":"Budget: 320 tokens.\n\n<context-pack>..."},
  {"role":"assistant","content":"<compressed pack>"}
],"meta":{"query":"...","teacher":"heuristic-extractive","source_tokens":1184,"target_tokens":302}}
```

压缩契约只有一个方法：

```python
class StudentContextModel(Protocol):
    def compress(self, text: str, max_tokens: int) -> str: ...
```

`HeuristicStudent` 是无依赖基线（也是默认 teacher），`TransformersStudent` 加载蒸馏后的 checkpoint。**仓库没有声称已经训练出可用的生产小模型**——训练脚本、数据管线、评测口径是完整的，权重需要你自己跑。

## 会话是动态的：增量刷新

会话 JSONL 每轮都在长。引擎不要求你重启进程，也不每次全量重建：

- 每个文件记 `(mtime, size)` 指纹；
- `engine.refresh()` 只重扫变化的文件，按 `provenance.path` 替换那部分块，其余块原样保留；
- 删除文件时，对应块一起移除；
- 可配置查询前自动刷新（带节流）：

```toml
[engine]
auto_refresh = true
refresh_interval_seconds = 2.0
```

长驻 HTTP 服务还可以显式开一个刷新循环：

```bash
ctxe serve --port 8787 --watch --watch-interval 2
# 或 POST /v1/reindex 触发一次增量刷新
```

### 两种存储粒度（可选）

| granularity | 块 | 追加时 | 适合 |
|---|---|---|---|
| `window`（默认） | 每 N 轮 / 2400 字一个窗口 | 重算该文件的窗口，尾窗口吸收新 turn | 喂给模型，保留上下文 |
| `line` | 每行一个块，`locator=line:<n>` | 只解析新增字节，旧块 id 不变 | 审计、精确召回、超长会话 |

```toml
[[sources]]
type = "session"
path = "~/.openclaw/agent/sessions"
granularity = "line"      # 不写就是 window
```

行级是 **append-only**：文件变大且来源支持追加时，`refresh()` 只读新增字节、追加新块；
文件被重写（变小/内容替换）才回退为整文件重扫。代价是单行块缺少上下文，所以默认仍是窗口。

这不是流式数据库；如果单个会话文件特别大，按会话切文件比调大窗口更划算。

## 检索是插件，不是内建真理

BM25 和向量检索各有硬伤：前者对不上同义改写，后者把 `ctx_engine` 和 `ctx-engine` 混为一谈，
两者都表达不了「这两块在讲同一个实体」。所以检索被拆成可插拔通道：

```toml
[retrieval]
strategies = ["bm25", "entity"]   # 内置还有 hash-vector
fusion = "weighted"               # weighted | rrf

[retrieval.weights]
bm25 = 1.0
entity = 0.6
```

- `bm25`：词面精确匹配；
- `entity`：标识符/路径/版本/中文术语 + 共现图，查询实体一跳扩展，能给出「为什么相关」；
- `hash-vector`：离线字符 n-gram 余弦，证明向量通道的位置；
- 自己的 embedding / reranker / 图数据库，实现 `index()` + `search()` 两 method 即可：

```toml
[retrieval]
strategies = ["bm25", "entity", "embedding"]
plugins = ["mypkg.retrieval:EmbeddingRetriever"]
```

```bash
ctxe retrievers
ctxe search "上下文引擎 预算" --explain
```

`--explain` 会显示每个通道的 score / rank / contribution；HTTP `POST /v1/search` 和 MCP
`context_search` 同样接受 `strategies`，返回 `explain`。插件是普通 Python 代码，没有沙箱，
只加载可信来源。详见 [docs/RETRIEVAL.md](docs/RETRIEVAL.md)。

## 技能不会被蒸馏吃掉

技能是严格过程，不能"大概压缩一下"。引擎给每块内容标 `fidelity`：

| fidelity | 含义 | 典型来源 | 装配 | 蒸馏 |
|---|---|---|---|---|
| `exact` | 逐字保留 | 技能正文、技能卡、规则、事实、代码块 | 整组进或整组丢，绝不截断 | 逐字保留，装不下就报错 |
| `structured` | 保留键和结构 | 记忆、技能索引卡 | 可截断 | 可压缩 |
| `compressible` | 可改写 | 会话、背景文档 | 可截断 | 可压缩 |

具体保证：

1. **技能原子化**：同一个 `group_id` 的所有分节一起进退，不会出现"只加载了技能的前半段"。
2. **索引卡兜底**：每个技能额外生成一张 ~40 token 的卡（名称、何时用、路径），技能正文放不下时卡片仍在，告诉模型"有这个技能，按需打开"。
3. **压缩即报错**：protected 内容超过预算时 `ProtectionError`，不静默丢；`--allow-overflow` 才返回原文。
4. **训练数据不碰技能**：`ctxe distill` 默认剔除 `exact` 正文，只蒸馏可压缩部分，并逐条校验 protected 块零丢失（`--require-integrity`）。
5. **代码块保护**：``` 围栏内容整块保留，不做句子切分。

### 技能不是纯文本：工具与资源

SKILL.md 会声明工具（`allowed-tools`、`command-tool`、正文里的 `mcp__*`）和资源
（`scripts/`、`references/`、`assets/`）。引擎按 AgentSkills / OpenClaw frontmatter 解析：

- 必填 `name`、`description` 缺失会记 `validation_errors`，`ctxe stats` 里能看到 `invalid_skills`；
- 工具名去掉作用域后保存（`Bash(git:*)` → `Bash`），资源指针检查是否真实存在；
- 索引卡里直接带 `tools:` 和 `resources:`，正文被预算挤掉时模型仍知道要什么；
- 装配时可传可用工具列表，技能需要的工具不在列表里就整组不装配，并给出 warning，
  而不是让模型拿着半份流程去猜。

```bash
$ ctxe pack "部署失败怎么排查" --budget 1200 --tool Bash --tool read
# available_tools 里没有技能声明的工具时：
$ ctxe pack "部署失败怎么排查" --tool read --json | jq .warnings
["skill group skill:deploy needs unavailable tools: Bash"]
```

索引卡长这样（`exact`，约 50 token）：

```
skill: deploy
when: 部署失败时按序排查
tools: Bash, mcp__git__push
resources: scripts/check.py, references/rollback.md
load: /path/to/skills/deploy/SKILL.md
```

```bash
# 技能正文放不下：装配给出 violation，压缩直接失败，而不是给模型半份技能
$ ctxe pack "预算" --budget 80 --json | jq .violations
["protected group skill:context-engineering needs 236 tokens, 15 left"]

$ ctxe pack "预算" --budget 80 --strict
error: protected group skill:context-engineering needs 236 tokens, 15 left (budget=80)
```

## 静态源与动态源

输入源在外部接口上只分两类，区别不是格式，而是**什么时候需要重建索引**：

| 类别 | 什么时候变 | 典型来源 | 索引策略 |
| --- | --- | --- | --- |
| `static` | 只有人改文件时才变 | 项目文档、指令文件（AGENTS.md / CLAUDE.md）、技能手册 | 索引一次；`refresh` 只补扫 `mtime`/`size` 变了的文件 |
| `dynamic` | 引擎运行期间自己会变 | 会话日志（append-only）、agent 会重写的记忆文件 | 按需/定时 `refresh`；append-only 的只读新增字节 |

适配器自带默认分类：`files` / `skills` 是 `static`，`memory` / `session` / `dsh_session` 是 `dynamic`。
`[[sources]]` 里写 `class = "static"` 或 `class = "dynamic"` 可以覆盖；不写等于 `auto`（跟随适配器）。

接口上能看到这个区分：

- `GET /v1/sources`（`ctxe sources`）每个源带 `class`、`chunks`、`tokens`，并额外给出 `by_class` 分组。
- `GET /v1/stats`（`ctxe stats`、MCP `context_stats`）多一个 `by_class`：每类的源数 / 块数 / token 数。
- `search` / `assemble` 支持 `classes`（HTTP 也认 `class`），只从某一类里取；MCP 新增 `context_sources` 工具。
- 每个 chunk 的 `metadata` 带 `source_class` 与 `source_key`，pack 里能直接分清哪条是静态规则、哪条是运行时内容。
- `assemble` 的结果带 `by_class`：这个 pack 里 static / dynamic 各占多少块、多少 token（`/v1/assemble` 的 JSON 和文本响应都有）。

刷新也跟着分类走：`auto_refresh = true` 时只在检索前重扫 dynamic 源（static 是人改的，不必每次查都扫）；
要连 static 一起刷就再加 `auto_refresh_static = true`，而配置里一个 dynamic 源都没有时自动退回全量刷新。
`POST /v1/reindex` 可以带 `classes` 只刷一类，`ctxe serve --watch` 默认也只刷 dynamic，`--watch-class` 覆盖。

## 自进化（可选，默认关）

引擎可以按反馈学习**每种上下文 kind 的排序权重**，但这是显式开启、范围很窄的功能：

```toml
[evolution]
enabled = false          # 默认关：不记录、不学习、不提升
min_samples = 20         # 少于这个样本数不允许 promote
ema_alpha = 0.20         # 每步向目标权重靠拢的比例
max_step = 0.20          # 单次 promote 每个权重最多变化 ±20%
path = "~/.context-engine/evolution.json"   # 状态文件；不给就放索引缓存旁边
```

开启后：

- `assemble` 返回的 pack 带 `pack_id`；调用方用 `POST /v1/feedback` 上报这次实际用了/引用了/改写了/否决了哪些 chunk（MCP 对应 `context_feedback`）。
- `GET /v1/evolution` 看当前版本、样本数、权重和历史；`POST /v1/evolution/preview` 只算候选权重不生效；`POST /v1/evolution/promote` 显式提升，写入状态文件并把版本号 +1，保留最近 5 个旧版本可回滚。
- 关掉时所有写接口返回 `409 EvolutionDisabled`，`pack_id` 为空，磁盘上不会出现状态文件。

边界（故意的）：

- 只动排序权重，**不改代码、不改 prompt、不写 MEMORY.md / SKILL.md**；
- 反馈必须是外部信号（调用方实际用了什么），不是模型自评；
- 每次提升都有样本数、版本与历史，不能静默漂移；
- `min_samples` 与 `max_step` 限制单次数据的影响，避免一次反馈把排序带偏。

## 设计不变量

1. **可溯源**：每个块都能回答「从哪个文件、哪一节来」。
2. **严格内容不降级**：`exact` 块只允许整块保留或整块放弃，任何"差不多"的压缩都是错误。
3. **预算硬约束**：装配结果 `used_tokens <= budget_tokens`；装不下的块记录 `reason=budget`，不静默丢弃。
4. **接口零业务逻辑**：CLI / HTTP / MCP 只做参数转换，行为差异必须回到引擎配置里。
5. **差异即策略**：新增一种上下文，先想清楚它的 `kind / scope / priority / 生命周期`，而不是新建一套系统。

## 目录

```
src/context_engine/
  ir.py            # ContextChunk / Provenance / ContextBundle
  engine.py        # index / search / assemble / persist
  rank.py          # kind/recency/priority 策略混合
  retrieval.py     # 可插拔检索：bm25 / entity / hash-vector / 插件 + 融合
  dedup.py         # 近重复抑制
  tokenizer.py     # 混合中英 token 估算（可替换）
  errors.py        # ProtectionError：严格内容不可降级
  sources/         # memory / skills / session / files
  distill/         # dataset / compress / train / evaluate / integrity
  interfaces/      # cli / http / mcp
examples/          # demo 语料 + 配置
tests/             # 54 个单元与端到端测试
docs/              # 架构、蒸馏、社区提案
```

## 测试

```bash
make test
# 或
PYTHONPATH=src python -m unittest discover -s tests -v
```

覆盖：IR 往返、分块、四类 source、排序、去重、预算、截断、持久化、HTTP、MCP 全链路、蒸馏数据、压缩指标；
以及技能原子性、工具/资源解析与可用工具过滤、`ProtectionError`、`allow-overflow`、代码块保留与
`verify_preservation` 零丢失校验。检索契约、实体关联、融合排序与插件加载。增量刷新：追加/修改/删除、
自动刷新节流、行级 append-only、静态/动态源分类与过滤、按类增量刷新、可选自进化。共 118 个测试。

## 现状与边界

- token 估算是启发式（1 CJK ≈ 1 token，4 其它字符 ≈ 1 token），可通过 `set_tokenizer()` 换成 tiktoken / 厂商 tokenizer。
- 内置检索是词法 BM25、实体图和字符 n-gram 向量；真正的 embedding 以插件接入，不动上层。
- 蒸馏的默认 teacher 是抽取式基线，不是大模型；换成任意 LLM 只需实现 `compress()`。
- 评测指标（压缩比、fact recall）是便宜可复现的代理指标，不是人工评测。

## 接入 DeepSeek Harness（dsh）

DSH 用**每会话一个 append-only JSONL** 存历史（`session.v3.jsonl`：第一行是 header，其余是
`turn/start`、`user/message`、`assistant/message`、`turn/end` 这类事件）。Context Engine 直接把这些
日志当成 `session` 来源，不需要 DSH 改一行代码。

```bash
# DSH 部署根 = 存放 session-log root 的目录；工作区用 DSH_WORKSPACE 或当前目录
ctxe init --preset dsh --home ~/.dsh -o context-engine.toml
ctxe -c context-engine.toml stats
ctxe -c context-engine.toml pack "上次部署失败怎么排查" --budget 1200
```

`dsh` preset 装配四类来源中的三类：

| 来源 | 路径 | chunk |
| --- | --- | --- |
| 工作区指令 | `<workspace>/AGENTS.md`、`CLAUDE.md` | `kind=instruction`，`fidelity=exact` |
| 项目文档 | `<workspace>/docs` | `kind=doc` |
| 会话 | `<home>/sessions/**/*.jsonl` | `kind=session`，按窗口合并 |

两条边界要注意：

- **压缩要关掉**。DSH 的 JSONL 后端默认 `compression: 'zstd'`，本引擎只读明文 `*.jsonl`；压缩日志会被跳过。
- **只取 message 事件**。`turn/start`、`step/end`、`turn/end` 这些不进入上下文，避免把编排事件当成对话。

另一种接法是把引擎当 MCP 服务挂给 DSH 的 agent（引擎自带 `ctxe mcp`）：

```jsonc
// DSH 的 MCP server 配置里加一项，路径换成你的 context-engine.toml
{
  "mcpServers": {
    "context-engine": {
      "command": "ctxe",
      "args": ["mcp", "-c", "/path/to/context-engine.toml"]
    }
  }
}
```

暴露的工具：`context_search`、`context_assemble`、`context_compress`、`context_stats` —— agent 可以在
动手前先要一个带出处的上下文包，而不是自己 grep 历史。两种接法互不冲突：preset 负责「把 DSH 的资产
索引进来」，MCP 负责「让 DSH 的 agent 按需取」。

可运行的例子（DSH 的 manager 行 + 一次真实 initialize/tools/list/tools/call 记录）：
[`examples/dsh-mcp/`](examples/dsh-mcp/)。

不在范围内：改 DSH 的装配/压缩逻辑、双向写回、把 DSH 的 context 插件搬进本仓库。本仓库只做
一种中间表示和一次装配，DSH 仍是它自己的运行时。

## 贡献与通明湖社区

Apache-2.0。社区贡献路径、以及「是否适合进入通明湖社区」的提案与待决问题见 [docs/PROPOSAL.md](docs/PROPOSAL.md)。

- 设计说明：[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)
- 检索插件：[docs/RETRIEVAL.md](docs/RETRIEVAL.md)
- 蒸馏细节：[docs/DISTILLATION.md](docs/DISTILLATION.md)
- 贡献指南：[CONTRIBUTING.md](CONTRIBUTING.md)
