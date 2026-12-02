# dsh-plugin-context-engine

把 [Context Engine](https://github.com/jokemanfire/context-engine) 接进
[DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness)：一个装配器把 memory /
skills / 会话 / 文档变成同一种 `ContextChunk`，DSH 的 agent 通过 MCP 直接取用。

本包只是一个 **DSH bundle**：它用 `cordis.patch.yml` 往 profile 里 `insert` 一行
`@deepseek-ai/dsh-mcp-manager/server`，由 DSH 的 MCP 客户端去启动引擎的 stdio server。

## 前置

1. DSH（`dsh` 在 PATH 上）。
2. Context Engine 装在 PATH 上，并有一份 `context-engine.toml`：

   ```bash
   pip install context-engine     # 或 pipx install context-engine
   ctxe --version
   ctxe init --preset dsh --home ~/.dsh --dir ~/ctxe
   ```

## 安装

```bash
dsh plugin --profile web add dsh-plugin-context-engine    # 发布到 npm 之后
# 或者从本地检出安装：
dsh plugin --profile web add link:/path/to/context-engine/dsh-plugin
```

装完在 profile 的 Plugins 页面能看到 `context-engine` 这个 MCP server，DSH 的 agent
就多出四个工具：`context_search`、`context_assemble`、`context_compress`、`context_stats`。

## 配置

启动时读取环境变量：

| 变量 | 默认 | 说明 |
|---|---|---|
| `CTXE_BIN` | `ctxe` | 引擎可执行文件 |
| `CTXE_CONFIG` | `context-engine.toml` | 配置路径（相对 MCP server 的工作目录） |
| `CTXE_ARGS` | 空 | 追加到 `mcp` 后面的参数（空格分隔） |

`cordis.patch.yml` 里给了 `CTXE_CONFIG: 'context-engine.toml'`；如果配置文件不在
profile 目录，把它改成绝对路径，或者改 `CTXE_BIN` 指向一个包装脚本。

## 发布

```bash
cd dsh-plugin
node --test          # 启动器单测
npm pack --dry-run   # 看会发布哪些文件
npm publish --access public
```

发布后把 README 的安装命令换成 `dsh plugin --profile <name> add dsh-plugin-context-engine`。
DSH 的插件管理会检查 `dsh.bundle.patch` 声明和 `engines.dsh` 兼容性；升级走
`dsh plugin --profile <name> update`。

## 边界

- 本包不含引擎本体，只负责把 `ctxe mcp` 挂进 DSH；引擎的版本、配置和索引由你管理。
- 引擎的 MCP 接口是只读的（search/assemble/compress/stats），没有写工具。
- 如果 `ctxe` 不在 PATH 上，启动器会以退出码 127 结束并打印安装提示，DSH 的
  MCP 页面会把该 server 标成加载失败。
