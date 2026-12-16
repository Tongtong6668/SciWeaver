# 第三方开源项目档案

本文件记录 SciWeaver **实际复用**的开源项目：来源、版本、许可、使用方式、
以及本项目做了什么改动。原则：保留版权与许可证声明；不把第三方源码整体
并入本仓库；每次改动都写清楚。

---

## 1. doocs/md —— 微信公众号 Markdown 渲染与排版

| 项目 | 内容 |
| :--- | :--- |
| 仓库 | https://github.com/doocs/md |
| 文档 | https://doocs.github.io/md/ |
| Commit | `29239cdbe9e41e564288b5091e372a51af0c0d00`（2026-12-13） |
| 版本 | `@md/core` v2.1.0 / `@md/mcp-server` v2.1.1 / monorepo v2.1.0 |
| 许可 | **WTFPL v2**（Do What The Fuck You Want to Public License） |
| 本地位置 | `.vendor/doocs-md/`（**未入库**，见 `.gitignore`） |
| 包管理器 | pnpm 12.29.0（通过 corepack 激活） |
| Node 要求 | ≥ 22.22.2（本机 v22.23.4） |

### 复用了什么

| 复用点 | 官方位置 | 用途 |
| :--- | :--- | :--- |
| `buildRenderedOutput()` | `packages/mcp-server/src/render-article.ts` | **主复用点**：Markdown → 公众号兼容内联样式 HTML，含主题 CSS 合并 |
| `initRenderer()` | `packages/core/src/renderer/` | 官方渲染器实例（脚注 / KaTeX / Mermaid / PlantUML / Ruby / TOC / Alert 扩展） |
| `generateCSSVariables()` / `generateHeadingStyles()` | `packages/core/src/theme/cssVariables.ts` | CSS 变量与标题样式生成 |
| `processCSS()` | `packages/core/src/theme/cssProcessor.ts` | CSS 后处理（作用域化） |
| 官方 Web 版 | `apps/web`（vite dev server） | 完整编辑器：三栏布局、主题面板、大纲、公众号富文本一键复制 |
| 深链导入协议 | `apps/web/src/composables/useDeepLinkImport.ts` | `?open=<URL>` 打开并拉取远程稿件 |

### 本项目新增的文件（未修改官方源码）

| 文件 | 说明 |
| :--- | :--- |
| `scripts/render-bridge.mjs` | Node 桥接脚本：调用官方 `buildRenderedOutput()`，读 Markdown → 写 HTML（**入库**；放 `.vendor/` 下会被 gitignore 掉） |
| `sciweaver/rendering/doocs.py` | Python 适配层：定位 Node/tsx、调用桥接、保真校验、回退策略、深链生成、本地稿件托管服务 |
| `scripts/start_doocs_web.sh` | 一键启动官方 Web 版 |

**官方源码零改动**——所有适配都在外部桥接层完成。

### 官方能力覆盖情况（已实测）

| 能力 | 状态 | 说明 |
| :--- | :--- | :--- |
| Markdown 输入 | 已运行 | 桥接脚本读 `.md` 文件 |
| 主题选择 | 已运行 | 三套：`default`（经典）/ `grace`（优雅）/ `simple`（简洁） |
| 实时预览 | 已运行 | 官方 Web 版三栏实时同步 |
| 表格 | 已运行 | 三线表渲染正确 |
| 脚注 | 已运行 | `[^id]` → `<sup>` 上标 + 脚注区块 |
| 代码块 | 已运行 | highlight.js 高亮，支持行号 / macOS 标题栏 |
| 图片 | 已运行 | 支持图注格式预设（alt / title / filename 等） |
| 引用块 | 已运行 | 支持背景色预设 |
| 公众号富文本复制 | 已运行 | 官方 Web 版顶栏「复制」按钮 |
| KaTeX 公式 | 未运行 | 官方 core 已内置，本轮未单独验证 |
| Mermaid 图 | 未运行 | 官方 core 已内置，本轮未单独验证 |
| `?open=` 深链自动导入 | 部分运行 | 对话框自动弹出、URL 预填成功；**自动执行**因官方组件懒挂载时序问题未触发，需手动点一次「导入」（已实测） |

### 已知限制

1. **Windows 路径不能直接传给 Node 的 `--import`**：必须转成 `file:///` URL，
   否则报 `ERR_UNSUPPORTED_ESM_URL_SCHEME`（已在 `_file_url()` 处理）。
2. **官方源码是 TypeScript**：必须经 `tsx` loader 运行，不能直接 `node` 跑。
3. **首次 `pnpm install` 约 7 分钟**；`vite` 首次依赖预打包在本机（4 核）约需
   1 分钟，之后启动 55 秒。
4. **跨端口取稿件需要 CORS 头**：官方编辑器在 5173、稿件托管在 8765，
   浏览器按跨源处理，托管服务已带 `Access-Control-Allow-Origin: *`。

### 许可证义务

WTFPL v2 不要求署名，但本项目仍在
`sciweaver/rendering/doocs.py` 与 `scripts/render-bridge.mjs` 的文件头
写明来源仓库、commit 与许可。

---

## 2. biopython —— PubMed 检索接口（评估中，尚未接入）

| 项目 | 内容 |
| :--- | :--- |
| 仓库 | https://github.com/biopython/biopython |
| 版本 | 1.85（PyPI `biopython==1.85`） |
| 许可 | **BSD-3-Clause**（含双许可条款） |
| 本地位置 | `.vendor/venv-biopython/`（独立虚拟环境，**未入库**） |

### 评估结果（已运行官方最小示例）

```python
Entrez.email = 'sciweaver@example.org'
h = Entrez.esearch(db='pubmed', term='asbestos[MeSH Terms] AND carcinogen*', retmax=5)
r = Entrez.read(h)
Entrez.esummary(db='pubmed', id=r['IdList'][0])
```

实测输出：`esearch count = 1737`，返回 5 条 PMID 及完整题录（期刊、日期）。

**对比现有自研 `PubMedTool`**：自研工具走 `requests` + `eutils` 端点，
单次返回 8 条；`Bio.Entrez` 走 `urllib` 栈，返回 1737 条命中数，
且**不受本机 TLS 握手问题影响**（`urllib` 与 `requests` 的 TLS 栈不同）。

### 结论

**保留自研工具为主，`Bio.Entrez` 作为增强候选**。理由：

1. 自研 `PubMedTool` 已实测可用（`doctor` 显示"已运行 · 返回 8 条"），
   不需要为了换库而重写已验证的代码。
2. `Bio.Entrez` 的价值在于**命中数更全**（可用于评估检索式质量）和
   **独立的 TLS 栈**（本机网络环境下的备用通道）。
3. 引入 biopython 会给现有轻量依赖树增加约 3 MB（biopython 1.85 + numpy），
   需要一个独立虚拟环境或新增生产依赖。

**尚未实施**：按用户指令"不要立即修改现有 SciWeaver 核心代码"，
本轮只做评估，未接入 `ToolBox`。

---

## 3. gpt-researcher —— 研究引擎与检索器（已评估，未接入）

| 项目 | 内容 |
| :--- | :--- |
| 仓库 | https://github.com/assafelovic/gpt-researcher |
| 文档 | https://docs.gptr.dev/ |
| Commit | `38bfe6814ef4`（main 分支 HEAD，2026-11-28） |
| 版本 | PyPI `gpt-researcher==0.17.0` |
| 许可 | **Apache-2.0**（以仓库 `LICENSE` 文件为准；PyPI 元信息写 MIT，**已过时**，勿据此引用） |
| Python 要求 | ≥ 3.12（本机 3.13.14 ✅） |
| 本地位置 | `.vendor/venv-gptr/`（独立虚拟环境，**未入库**） |
| 依赖规模 | 378 个包（含 langchain 1.6.0 / litellm 1.113.4 / langgraph 1.3.3 / onnxruntime / spacy / weasyprint） |

### 已实测的官方接口（`inspect.signature` 核对，非凭记忆）

`GPTResearcher.__init__` 真实参数：

```
query / report_type='research_report' / report_format='markdown' / report_source='web'
tone / source_urls / document_urls / complement_source_urls=False / query_domains
documents / vector_store / config_path / websocket / agent / role / parent_query
subtopics / visited_urls / verbose=True / context / headers / max_subtopics=5
log_handler / prompt_family / mcp_configs / mcp_max_iterations / mcp_strategy
research_observer / kwargs
```

方法：`conduct_research()` / `write_report()` / `get_research_context()` / `get_costs()` /
`get_research_images()` / `get_research_sources()` / `get_source_urls()`
（**无** `get_research_plan()`，文档里的说法不可靠）。

### 免 Key 检索层实测（用官方 `get_retriever()` dispatch）

| 检索器 | 结果 | 耗时 | 备注 |
| :--- | :--- | :--- | :--- |
| `pubmed_central` | ✅ 3 条**全文** | 5.2 s | 官方 PMC 全文检索，首条即「Multiple mechanisms for the carcinogenic effects of asbestos…」 |
| `openalex` | ✅ 3 条 | 1.6 s | 首条即「IARC Monographs on the evaluation of carcinogenic risk… — asbestos」 |
| `semantic_scholar` | ⚠️ 0 条 | 10.0 s | `Read timed out`（本机链路不稳） |
| `arxiv` | ⚠️ 0 条 | 166.8 s | HTTP 429，官方重试未退避到位，**极慢** |

官方内置检索器共 21 个（`retrievers/utils.py: VALID_RETRIEVERS`），
其中 `pubmed_central` / `openalex` / `arxiv` / `semantic_scholar` / `duckduckgo` / `searx` 免 Key，
其余（tavily、serper、bing、brave、exa、bocha 等）需要各自 API Key。

### 结论

**暂不接入，保留现有自研工具层为主。** 理由：

1. **检索层有可复用价值**：官方 `pubmed_central` 拿的是**全文**，
   而本项目自研 `PubMedTool` 只取元数据——这是真实的能力缺口，
   可在配 Key 后作为「全文补齐」的第二通道接入。
2. **依赖代价过大**：378 个包、含 onnxruntime/spacy/weasyprint/langchain 全家桶，
   与本项目「轻量、可复现」的定位不符；引入即需独立虚拟环境，无法进主依赖树。
3. **模型侧完全阻塞**：本机无任何 Key（`OPENAI_API_KEY` / `LLM_API_KEY` /
   `TAVILY_API_KEY` / `NCBI_API_KEY` 全部未设置），`conduct_research()` +
   `write_report()` 这条主链路**无法运行**。
4. **官方示例存在质量问题**：`arxiv` 检索器在 429 后没有正确退避，单次耗时 166 秒，
   直接嵌入会拖垮整轮检索。

**阻塞原因（明确记录）**：`.env` 不存在，所有模型与检索器 Key 均未设置。
按用户指令「无 Key 明确标记阻塞，不反复运行」，本轮**未执行**任何
`conduct_research()` / `write_report()` 调用，只测了不依赖 Key 的检索层。

**待配 Key 后的接入路径**：`GPTResearcher(query=..., report_type="research_report")`
→ `await conduct_research()` → `await write_report()` →
`get_research_context()` / `get_research_sources()` 取引用。
官方支持 `OPENAI_BASE_URL` 指向 OpenAI 兼容端点，与本项目 `LLM_BASE_URL` 约定一致。

**未改动 SciWeaver 核心代码**——按指令只做评估。

---

## 4. hello-agents —— 智能体核心（既有依赖，保留）

| 项目 | 内容 |
| :--- | :--- |
| 仓库 | https://github.com/jjyaoao/helloagents |
| 版本 | `hello-agents==1.0.1`（PyPI） |
| 许可 | 见上游仓库 |
| 复用点 | `ReActAgent` / `ReflectionAgent` / `PlanSolveAgent` / `ToolRegistry` / `Tool` / `ToolResponse` |

本项目从第一阶段起就依赖它，**本轮未改动**。它是用户最初指定的参考项目，
智能体核心逻辑（ReAct 协议、反思收敛、工具注册）直接来自该框架。

---

## 5. 未引入的项目

| 项目 | 状态 | 原因 |
| :--- | :--- | :--- |
| [stanford-oval/storm](https://github.com/stanford-oval/storm) | 未引入 | 用户指令：仅作备选参考，「不要同时引入两个大型研究框架」。 |
| [rookit-ljt/wechat-md-mcp](https://github.com/rookit-ljt/wechat-md-mcp) | 未引入 | 用户指令：仅在 doocs/md 官方接口不满足时才考虑。doocs/md 官方管线已满足全部核心需求，**无需引入**。 |

---

## 附：引入顺序原则（本项目遵循的优先级）

1. 官方稳定安装包 / SDK
2. 官方 CLI / HTTP API / MCP
3. 官方源码中的独立功能模块
4. 下载源码二次开发
5. 确实没有成熟实现时才自主编写

**不得仅参考 README 后再从头重写已有功能。**
