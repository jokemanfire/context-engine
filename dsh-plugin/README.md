# dsh-plugin-context-engine

把 [Context Engine](https://github.com/jokemanfire/context-engine) 接进
[DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness)：DSH 的 agent
通过 MCP 直接调用引擎的检索、装配、压缩与统计工具。

本包是一个 **DSH bundle**：它用 `cordis.patch.yml` 往 profile 里挂一个 Host 行，
由 Host 行启动仓库自带的 stdio 启动器，把 `ctxe mcp` 接到 DSH 的官方 MCP client 上。
本包不包含引擎本体。

## 前置

1. DSH（`dsh` 在 PATH 上）。
2. Python 3.10+ 和一份 Context Engine。

> PyPI 上同名的 `context-engine` 是另一个项目；请从本仓库安装：

```bash
pipx install git+https://github.com/jokemanfire/context-engine
# 或者：pip install git+https://github.com/jokemanfire/context-engine
ctxe --version
ctxe init --preset dsh --home ~/.dsh --dir ~/ctxe
```

## 安装

从 GitHub 安装（不需要先把插件发布到 npm）：

```bash
dsh plugin --profile web add 'github:jokemanfire/context-engine#path:/dsh-plugin'
```

本地检出：

```bash
dsh plugin --profile web add link:/path/to/context-engine/dsh-plugin
```

装完后 profile 的 Plugins 页面会出现 `context-engine` 这个 MCP server。当前引擎
暴露的工具是：

`context_search`、`context_assemble`、`context_compress`、`context_decompress`、
`context_archive_search`、`context_cache_report`、`context_stats`。

## 配置

启动器读取环境变量：

| 变量 | 默认 | 说明 |
|---|---|---|
| `CTXE_BIN` | `ctxe` | 引擎可执行文件；也可以指向一个包装脚本 |
| `CTXE_CONFIG` | `context-engine.toml` | 配置路径（相对 MCP server 的工作目录） |
| `CTXE_ARGS` | 空 | 追加到 `mcp` 后面的参数（空格分隔） |

`cordis.patch.yml` 默认设置 `CTXE_CONFIG: 'context-engine.toml'`。如果 `ctxe` 不在
PATH 上，或配置文件不在工作区，在 profile 的 `cordis.patch.yml` 里覆盖这一行：

```yaml
- id: context-engine
  config:
    env:
      CTXE_BIN: /path/to/ctxe
      CTXE_CONFIG: /path/to/context-engine.toml
```

Host 行还接受 `serverName`（默认 `context-engine`）、`cwd`、`startupTimeoutMs`、
`toolCallTimeoutMs` 和 `failOnStartupError`。

## 发布

npm 发布是可选的；从 GitHub 路径安装同样可用。

```bash
cd dsh-plugin
node --test          # 启动器单测
npm pack --dry-run   # 看会发布哪些文件
npm publish --access public
```

发布后也可以直接安装包名：

```bash
dsh plugin --profile web add dsh-plugin-context-engine
```

## 边界

- 本包不含引擎本体：`ctxe` 的版本、配置和索引由你管理。
- 引擎的 MCP 接口提供检索、装配、压缩和统计工具，不提供写入/摄取工具。
- 如果 `ctxe` 不在 PATH 上且没有设置 `CTXE_BIN`，启动器会以退出码 127 结束并打印
  安装提示，DSH 会把这个 server 标成加载失败。
