# SciWeaver 架构设计说明（第一阶段产出）

> 版本：v1.0 · 编制日期：2026-12-14 · 状态：架构已确定，工程骨架已落地

---

## 0. 参考项目核实结论（不编造 API）

对两个参考仓库做了实际抓取与安装验证，结论如下。**本项目所有对框架的调用，均以本节核实过的真实符号为准。**

### 0.1 datawhalechina/hello-agents（教程仓库）

| 项目 | 核实结果 |
|---|---|
| 仓库性质 | 教材型教程，配套代码在 `code/chapterN/` 目录，按章节对应框架的历史 Release 版本 |
| 对应框架 | 自研框架 **HelloAgents**，仓库 `jjyaoao/helloagents`，教程正文对应 `learn_version` 分支 |
| PyPI 包名 | `hello-agents`，最新发布版 **1.0.1** |
| Python 要求 | 3.12 – 3.13（badge 与 `.python-version` 均确认） |
| 核心依赖 | `openai>=1.109.1,<1.110`、`python-dotenv`、`pydantic>=2.13.5`、`tiktoken`、`pyyaml` |

**框架 1.0.1 包内真实目录结构（已核实）：**

```
hello_agents/
├── core/          llm.py, llm_adapters.py, agent.py, components.py, runtime.py,
│                  budget.py, config.py, message.py, session_store.py, streaming.py,
│                  lifecycle.py, exceptions.py, subagent_scope.py
├── agents/        simple_agent.py, react_agent.py, reflection_agent.py, plan_solve_agent.py, factory.py
├── tools/         registry.py, base.py, response.py, permissions.py, tool_filter.py,
│                  circuit_breaker.py, mcp.py, builtin/
├── memory/        store.py, profile.py, search.py
├── retrieval/     pipeline.py, store.py, hybrid.py, rerank.py, embeddings.py, graph/
├── context/       builder.py, history.py, token_counter.py, truncator.py, types.py
├── skills/  background/  observability/  storage.py
```

**包顶层真实导出（`hello_agents/__init__.py` 原文核对）：**

```python
HelloAgentsLLM, Config, Message, HelloAgentsException,
SimpleAgent, ReActAgent, ReflectionAgent, PlanSolveAgent,
ToolRegistry, global_registry, CalculatorTool, calculate,
AgentComponents, DEFAULT_COMPONENT, RunBudget, BudgetExceeded
```

**环境变量约定（README + 源码一致）：** `LLM_MODEL_ID`、`LLM_API_KEY`、`LLM_BASE_URL`、`LLM_TIMEOUT`。
框架按 `base_url` 自动选择适配器（OpenAI 兼容 / Anthropic / Gemini），默认 OpenAI 兼容。

**教程 `code/chapter4/` 三个范式的实现手法（本项目沿用其思想）：**

| 范式 | 教程实现要点 | 本项目对应模块 |
|---|---|---|
| ReAct | `Thought/Action/Observation` 三段文本协议，`Action` 支持 `tool[input]` 与 `Finish[答案]`，`max_steps` 截断 | `sciweaver/agents/evidence_agent.py` |
| Plan-and-Solve | Planner 输出 ```python 列表``` → Executor 逐步执行并累积 history | `sciweaver/agents/planner.py` |
| Reflection | 初始执行 → 反思 → 判定收敛 → 优化，`Memory` 保存 execution/reflection 轨迹 | `sciweaver/agents/reflection_loop.py` |
| RAG | 检索管线 + 结构化存储 | `sciweaver/knowledge/` + `sciweaver/agents/retriever.py` |
| Memory | 短期轨迹 + 长期画像 + 语义检索 | `sciweaver/knowledge/store.py`（SQLite）|
| DeepResearch | 多轮检索扩展 + 证据收敛 | `sciweaver/pipeline/research.py` |
| 多智能体协作 | 角色分工 + 消息传递 | `sciweaver/pipeline/orchestrator.py` |

### 0.2 doocs/md（排版参考）

| 项目 | 核实结果 |
|---|---|
| 形态 | pnpm monorepo，`packages/`（core、shared、config、md-cli、mcp-server）+ `apps/`（web、cli、vscode、utools、dsh、api）|
| 主题位置 | `packages/shared/src/configs/theme-css/{base,default,grace,simple}.css` |
| 主题清单 | 经典 `default`、优雅 `grace`、简洁 `simple` |
| 关键设计变量 | `--md-primary-color`、`--md-font-size`、`--md-block-spacing`、`--md-blockquote-background`、`--md-link-color` |
| 排版基线 | h1 居中 + 2px 下边框；h2 主题色实底白字居中；h3 3px 左侧色条；正文 `letter-spacing:0.1em`；引用块 4px 左色条 + 6px 圆角 + 1em 内边距 |

**本项目借鉴点：** 采用「单一主题色 + 字号/行距/块间距三个全局变量 + 语义化内联样式」的确定性渲染思路。
**刻意不借鉴点：** doocs 的 `grace` 主题含阴影、渐变分割线、彩色卡片等装饰，本项目按需求明确排除。

### 0.3 实测 API 签名（安装 hello-agents 1.0.1 后 `inspect` 得出）

```python
# 顶层导出
from hello_agents import (
    HelloAgentsLLM, Config, Message, HelloAgentsException,
    SimpleAgent, ReActAgent, ReflectionAgent, PlanSolveAgent,
    ToolRegistry, global_registry, CalculatorTool, calculate,
    AgentComponents, DEFAULT_COMPONENT, RunBudget, BudgetExceeded,
)

# HelloAgentsLLM
HelloAgentsLLM(model=None, api_key=None, base_url=None, temperature=0.7,
               max_tokens=None, timeout=None, provider=None, budget=None, **kwargs)
#   .think(messages, temperature=None) -> str
#   .invoke(messages, **kwargs) -> LLMResponse
#   .raw_llm 属性由本项目封装层暴露，供框架原生类型使用

# 智能体
ReActAgent(name, llm, tool_registry=None, system_prompt=None, config=None,
           max_steps=5, components=None)
ReflectionAgent(name, llm, system_prompt=None, config=None, max_iterations=3,
                tool_registry=None, enable_tool_calling=True,
                max_tool_iterations=3, components=None)
PlanSolveAgent(name, llm, system_prompt=None, config=None, planner_prompt=None,
               executor_prompt=None, tool_registry=None, ...)
#   .run(input_text, **kwargs) -> str（取自 self.last_run.answer）
#   RunResult 字段：answer / status / stop_reason / model_calls / tool_calls / usage

# 工具
from hello_agents.tools.base import Tool, ToolParameter, ToolResponse
from hello_agents.tools.registry import ToolRegistry

ToolRegistry(circuit_breaker=None, *, policy=None)
  .register_tool(tool: Tool, auto_expand: bool = True, *, replace: bool = False)
  .register_function(func, name=None, description=None, *, replace=False)
  .execute_tool(name: str, input_text: Any) -> ToolResponse
  .get_tools_description() -> str
  .list_tools() -> list

class Tool(ABC):
    def __init__(self, name: str, description: str, expandable: bool = False)
    @abstractmethod
    def run(self, parameters: Dict[str, Any]) -> ToolResponse
    @abstractmethod
    def get_parameters(self) -> List[ToolParameter]

ToolParameter(name, type, description, required=True, default=None, json_schema=None)
ToolResponse.success(text, data=None, stats=None, context=None) -> ToolResponse
ToolResponse.partial(text, data=None, stats=None, context=None) -> ToolResponse
ToolResponse.error(code, message, stats=None, context=None) -> ToolResponse
# ToolResponse 字段：status / text / data / error_info / stats / context
```

**实测踩到的三个坑（已在项目内规避）：**

1. `ToolRegistry` 在 `hello_agents.tools.registry`，**不在** `hello_agents.tools.base`；
2. `ToolRegistry.execute_tool(name, input_text)` 传给 `Tool.run` 的是**原始字符串**，
   而非参数字典 —— 适配器必须同时兼容 `str` / `dict` / JSON 字符串三种形态；
3. `ToolResponse` 没有 `.ok` 属性，成功与否看 `status`（枚举 `ToolStatus.SUCCESS` / `ERROR`）。

---

## 1. 产品定位

SciWeaver 是一个**本地优先**的科普内容生产系统，包含两个既可独立使用、也可串联的智能体：

- **Agent 1 · 致癌物科普文章创作**：输入一个致癌物名称 → 自主研究 → 证据整理 → 大纲 → 成稿 → 事实核查 → 反思改稿 → 输出 Markdown + 参考文献 + 审核报告。
- **Agent 2 · 微信公众号智能排版**：输入稿件（粘贴 / Markdown / TXT / Word） → 语义理解 → 主题选型 → 结构化排版方案 → 确定性 HTML 渲染 → 手机预览 → 复制富文本 / 导出 HTML。

串联方式：Agent 1 产出的 Markdown 直接送入 Agent 2，无需人工搬运。

---

## 2. 整体架构

```
┌─────────────────────────────────────────────────────────────────────┐
│                        Streamlit Web UI（app.py）                   │
│   ① 科普文章创作   ② 微信公众号排版   ③ 知识库与风格库   ④ 历史稿件  │
└───────────────────────────┬─────────────────────────────────────────┘
                            │  仅通过服务层调用，不直连任何外部依赖
┌───────────────────────────▼─────────────────────────────────────────┐
│                         服务编排层 pipeline/                          │
│  orchestrator.py  ── 阶段状态机（Plan → Retrieve → Outline → Write  │
│                          → Review → Reflect → Layout）              │
│  research.py      ── Plan-and-Solve 研究计划 + DeepResearch 多轮检索  │
└───┬───────────────┬───────────────┬───────────────────┬────────────┘
    │               │               │                   │
┌───▼──────┐  ┌─────▼─────┐  ┌──────▼──────┐   ┌────────▼────────┐
│ agents/  │  │ tools/    │  │ knowledge/  │   │ rendering/      │
│ planner  │  │ literature│  │ SQLite 存储 │   │ 确定性排版引擎   │
│ evidence │  │  (PubMed  │  │ 稿件/偏好/  │   │ themes.py        │
│  (ReAct)│  │   IARC/   │  │ 风格库/证据 │   │ markdown_parser  │
│ writer   │  │   EuropePMC)│ │  缓存/日志  │   │ engine.py        │
│ reviewer │  │ web/      │  └─────────────┘   └─────────────────┘
│ reflection│ └───────────┘         │
│ layout   │                    ┌────▼─────┐
└──────────┘                    │ llm/     │  ← 唯一外部模型出口
                                 │ client.py│     （OpenAI 兼容）
                                 │ prompts  │
                                 └──────────┘
```

### 分层原则

| 层 | 允许依赖 | 说明 |
|---|---|---|
| `ui/` | `pipeline/`、`services/` | 只做展示与输入收集，不含业务逻辑 |
| `pipeline/`、`agents/` | `tools/`、`llm/`、`knowledge/` | 业务编排层 |
| `tools/`、`llm/`、`knowledge/`、`rendering/` | 仅标准库 + 第三方库 | 可独立测试，不依赖 UI |

**可替换性保证：** `llm/client.py` 定义 `LLMClient` Protocol；`rendering/` 与 `ui/` 均不直接 import `openai`。换模型服务只改 `llm/` 内部实现，换前端只改 `ui/`。

---

## 3. 数据流

### 3.1 Agent 1：科普文章创作

```
用户输入物质名
   │
   ├─[1] Plan-and-Solve ── 生成研究计划（检索目标清单，含 IARC/WHO/PubMed 三类来源）
   │
   ├─[2] DeepResearch 循环（最多 N 轮）
   │      └─ 每轮: ReAct Agent 调用 tools/ 中的检索工具 → Observation 累积
   │         收敛判据: 连续 2 轮新增证据 < 阈值
   │
   ├─[3] 证据整理 ── 归一为 Evidence(claim, source, url, quote, year, evidence_level)
   │
   ├─[4] 大纲生成 ── 仅依据已有证据，缺失项标记为"待补充"，不得虚构
   │
   ├─[5] 成稿写作 ── 强制区分「致癌危害(hazard)」与「实际暴露风险(exposure/risk)」
   │
   ├─[6] 科学性核查 ── 逐句比对证据表：是否有证据支撑 / 是否编造文献 / 结论是否越界
   │
   ├─[7] Reflection 改稿 ── 按核查意见修订，最多 K 轮，轨迹写入 Memory
   │
   └─[8] 交付 ── Markdown 稿件 + 参考文献(可追溯链接) + 审核报告(核查项逐条)
```

**证据等级标注（贯穿全流程，写入稿件与审核报告）：**

| 标签 | 含义 | 允许的写法 |
|---|---|---|
| `已运行` | 本次流程中真实调用工具/模型得到的结果 | 可写入正文并附来源 |
| `理论推断` | 基于已运行结果的合理推论，标注推断依据 | 必须显式写明"推断"及依据 |
| `未运行` | 未真实获取、仅占位或缺失 | **禁止进入正文结论**，只进"待补充"清单 |

### 3.2 Agent 2：微信公众号排版

```
输入稿件（粘贴 / .md / .txt / .docx）
   │
   ├─[1] 解析 ── Markdown → 结构化 AST（确定性，不用模型）
   │
   ├─[2] 语义分析 ── 统计标题层级、字数、图表/引用/列表密度 → 推断主题与阅读节奏
   │
   ├─[3] 主题选型 ── academic / minimal / modern（可手动覆盖）
   │
   ├─[4] 排版方案 ── 结构化 LayoutPlan（每段的语义角色、强调级别、留白策略）
   │
   ├─[5] 渲染 ── AST + 主题 token → 微信公众号内联样式 HTML（确定性，同输入同输出）
   │
   └─[6] 交付 ── 手机端实时预览 / 一键复制富文本 / 导出 HTML
```

**内容保真硬约束：** 排版阶段**不改写任何正文文字**。渲染前后做正文文本比对，不一致即报错（`RenderError`）。仅允许的改动是 Markdown 语法标记 → 语义标签。

---

## 4. 视觉设计规范（自研三主题）

设计原则：专业人工编辑质感。明确排除：Emoji 滥用、彩色卡片、渐变、装饰性分割线、圆角气泡、多重阴影。

**共用基底：** 白底 `#FFFFFF` / 浅灰底 `#F7F8F7` / 正文墨色 `#1F2624` / 次级灰 `#5C6764` / 深绿主色 `#2F5D50`（低饱和）。

| 主题 | 主色 | 标题处理 | 适用 |
|---|---|---|---|
| `academic` 学术科普 | 深绿 `#2F5D50` | h2 左侧 3px 竖条 + 深绿文字，h3 常规深绿小字，层次靠留白与字号 | 严谨科普、含证据与引文 |
| `minimal` 极简杂志 | 近黑 `#1F2624` | 全部标题无色，靠字号与上下留白分层，正文 17px/1.9 | 随笔、观点、轻科普 |
| `modern` 现代医学 | 石青 `#33605E` | h2 底部 1px 细线 + 小写编号感，引用块左细线，表格三线表 | 医学专业向、含表格与数据 |

排版引擎输出的 HTML 使用**内联 style**（微信公众号编辑器会剥离 `<style>` 与 class），同时保留一份 `<style>` 供浏览器预览。

---

## 5. 数据模型（SQLite）

| 表 | 用途 | 关键字段 |
|---|---|---|
| `drafts` | 历史稿件 | `id, agent, title, topic, content_md, content_html, status, created_at, updated_at, meta_json` |
| `preferences` | 用户偏好（全局） | `key, value_json, updated_at` |
| `style_profiles` | 风格库条目 | `id, name, tone, forbidden_terms, preferred_phrases, sample_text, is_active` |
| `evidence_cache` | 文献证据缓存 | `id, agent, source, identifier, title, url, snippet, year, payload_json, fetched_at` |
| `runs` | 运行日志（可追溯） | `id, agent, topic, status, started_at, finished_at, stats_json, log_text` |
| `articles` | 引用文献条目 | `id, run_id, authors, title, journal, year, doi, pmid, url` |

状态机：`drafts.status ∈ {draft, in_progress, review, published, archived}`。

---

## 6. 模块清单

| 模块 | 职责 | 对应需求条款 |
|---|---|---|
| `sciweaver/llm/client.py` | OpenAI 兼容客户端，封装 `LLMClient` Protocol | 环境变量配置 / 可替换模型服务 |
| `sciweaver/llm/prompts.py` | 全部提示词集中管理，带版本号 | 模块独立 |
| `sciweaver/tools/base.py` | 工具协议 + `ToolResult` | ReAct 落地 |
| `sciweaver/tools/literature.py` | PubMed E-utilities、Europe PMC、IARC 检索 | 权威资料检索 |
| `sciweaver/tools/web.py` | 通用网页搜索（需 API Key） | 检索补充 |
| `sciweaver/agents/planner.py` | Plan-and-Solve 研究计划 | 自主制定研究计划 |
| `sciweaver/agents/evidence_agent.py` | ReAct 证据搜集 | 提取整理科学证据 |
| `sciweaver/agents/writer.py` | 大纲 + 成稿 | 生成高质量中文科普 |
| `sciweaver/agents/reviewer.py` | 事实核查 | 核查科学事实与参考文献 |
| `sciweaver/agents/reflection_loop.py` | 反思改稿循环 | Reflection 机制 |
| `sciweaver/agents/layout_agent.py` | 排版方案生成 | 结构化排版方案 |
| `sciweaver/rendering/themes.py` | 三套主题 token | 视觉风格选择 |
| `sciweaver/rendering/markdown_parser.py` | Markdown → AST | 确定性解析 |
| `sciweaver/rendering/engine.py` | AST → 内联样式 HTML | 确定性渲染 / 导出 |
| `sciweaver/knowledge/store.py` | SQLite 存储层 | 历史稿件 / 偏好 |
| `sciweaver/pipeline/orchestrator.py` | 端到端状态机 | 两智能体串联 |
| `sciweaver/pipeline/research.py` | DeepResearch 多轮检索 | 证据收敛 |
| `sciweaver/demo/fixtures.py` | 演示模式数据（全部带 `[DEMO]` 标记） | 无 Key 时可跑 |

---

## 7. 错误处理策略

| 场景 | 策略 |
|---|---|
| 无 API Key | 进入**演示模式**：所有产出带 `[演示数据]` 横幅，工具返回明确标注的假数据，检索结果**不冒充真实结果** |
| LLM 超时/限流 | 指数退避重试 3 次，仍失败则抛出带阶段名的 `AgentError`，UI 显示已完成的部分产出 |
| 检索工具无网络 | 返回 `ToolResult(ok=False, error=...)`，ReAct 记为 Observation 并继续，不中断整体流程 |
| 解析失败 | JSON/结构化输出解析失败时重试 1 次，再失败回退到宽松正则抽取，并记录 `未运行` 标记 |
| 渲染内容不一致 | 抛 `RenderError`，阻止导出，避免交付被篡改的稿件 |
| SQLite 写入失败 | 事务回滚 + 记录到 `runs`，不吞异常 |

---

## 8. 风险登记

| # | 风险 | 等级 | 缓解 |
|---|---|---|---|
| R1 | 检索 API（PubMed/IARC）限流或网络不可达 | 高 | 工具层独立重试 + 缓存到 `evidence_cache`；演示模式可跑通全链路 |
| R2 | LLM 编造文献 | 高 | 引用必须带 `evidence_id`，成稿后做"引用—证据"双向对账，未匹配项进审核报告 |
| R3 | 微信公众号样式被编辑器剥离 | 中 | 全量内联 style；另存一份带 `<style>` 的预览版 |
| R4 | 大纲—成稿—核查文本超长 | 中 | 分阶段落库，每阶段产物独立存储，可断点续跑 |
| R5 | 4 核 / 16 GB 机器并发内存吃紧 | 中 | LLM 调用串行；长文本分块；不引入本地嵌入模型 |

---

## 9. 阶段计划与验收

| 阶段 | 内容 | 验收标准 | 状态 |
|---|---|---|---|
| 一 | 需求分析、参考仓库核实、架构与计划 | 本文档 + 目录骨架 | ✅ 完成 |
| 二 | Python 工程、可运行网页骨架 | `streamlit run app.py` 可打开，4 个页面均可导航，无报错 | ✅ 完成（84 项测试通过） |
| 三 | 接入真实模型与文献检索，完成科普写作流程 | 有 Key 时走真检索；无 Key 时明确演示模式 | 🟡 检索与流水线已通；真实模型成稿待配 Key 实测 |
| 四 | 排版引擎、手机预览、复制与导出 | 三主题渲染确定性；导出 HTML 可直接粘贴进公众号编辑器 | ✅ 基本完成 |
| 五 | 科学性审核、风格记忆、历史稿件管理 | 审核报告逐条可追溯；风格库生效 | 🟡 审核与存储已通；风格库注入待真实模型验证 |
| 六 | 测试、修复、启动说明 | `pytest` 全绿；README 给出从零启动步骤 | 🟡 测试与 README 已完成 |

---

## 10. 交付物清单（工程骨架）

```
SciWeaver/
├── app.py                    # Streamlit 入口，四页导航
├── requirements.txt
├── .env.example
├── .gitignore
├── README.md
├── docs/ARCHITECTURE.md      # 本文件
├── docs/DEVELOPMENT_PLAN.md  # 六阶段任务分解
├── sciweaver/                # 业务包
├── tests/                    # pytest 用例
├── data/                     # SQLite 与导出物（运行时生成）
└── scripts/                  # 辅助脚本
```
