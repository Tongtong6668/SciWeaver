# SciWeaver 六阶段开发计划

> 状态标记：`[x]` 已完成 · `[~]` 进行中 · `[ ]` 未开始
> 每个阶段结束必须**实际运行验证**，不得仅凭代码通过就宣称完成。

---

## 阶段一 · 需求分析与架构设计 `[x]`

- [x] 抓取并核实 `datawhalechina/hello-agents` 教程仓库结构与 `code/chapter4` 范式实现
- [x] 抓取并核实 `jjyaoao/helloagents` 框架 1.0.1 包结构、顶层导出、环境变量
- [x] 抓取并核实 `doocs/md` 主题 CSS 与设计变量
- [x] 产出 `docs/ARCHITECTURE.md`（架构、数据流、数据模型、错误策略、风险登记）

**验收**：文档中的每个 API 符号均来自实际抓取结果，无臆造。

---

## 阶段二 · Python 工程与可运行网页骨架 `[x]`

- [x] 虚拟环境 + `requirements.txt` + `.env.example` + `.gitignore`
- [x] `sciweaver/` 业务包骨架（config / llm / tools / agents / rendering / knowledge / pipeline）
- [x] SQLite 存储层建表与 CRUD
- [x] 确定性排版引擎：Markdown → AST → 内联样式 HTML，三主题
- [x] Streamlit 四页面：科普文章创作 / 微信公众号排版 / 知识库与风格库 / 历史稿件
- [x] 整体视觉：白 + 浅灰 + 低饱和深绿，杂志风，留白优先
- [x] 实际启动验证：服务可访问、页面可切换、无未捕获异常

**验收**：`python -m streamlit run app.py` 正常启动；四页均可导航；排版页能对示例稿渲染出预览 HTML。

### 阶段二实测记录（2026-12-14）

| 项 | 结果 | 证据 |
|---|---|---|
| 单元测试 | **89 passed** | `python -m pytest` |
| 服务启动 | HTTP 200 | `http://localhost:8501` |
| 页面导航 | 四页均可切换 | 浏览器实际点击验证 |
| 三套主题渲染 | 全部通过 | 浏览器截图 + 渲染确定性单测 |
| 一键复制富文本 | 通过 | 点击后提示「已复制到剪贴板，可直接粘贴进公众号编辑器」 |
| 正文保真校验 | 通过 | 11 类 Markdown 变体逐字比对 |
| 检索工具连通 | Europe PMC / OpenAlex / Crossref / WHO GHO / PubMed 均返回真实记录；IARC 按设计降级并标注 | 真实 HTTP 调用 |
| CLI 端到端 | 通过 | `python -m sciweaver.cli write --topic "石棉"` → 46 条真实文献记录 |

**阶段二修复的真实缺陷（均已修）**

1. 字体栈用了双引号 → 破坏 `style="…"` 属性闭合，样式整体失效 → 改单引号；
2. 斜体正则用 `\w` 做前瞻 → 中文字符被视作单词字符导致 `*斜体*` 不解析 → 改 ASCII 限定；
3. 保真校验与解析器规则不同步 → 表格分隔行与强调标记误判 → 剥离规则与解析器一一对应；
4. `ToolRegistry` 导入路径错误、`Tool.run` 参数形态假设错误、`ToolResponse` 无 `.ok` → 全部按实测签名修正；
5. 演示模式一次跑 36 次检索 → 串行 222 秒 → 改为并行 + 预算收敛 → **74 秒**；
6. Streamlit widget 状态恢复导致「载入示例稿」无效 → 改用版本号换 widget 实例。

---

## 阶段三 · 接入真实模型与文献检索，完成科普写作流程 `[~]`

- [x] `llm/client.py` 接入 OpenAI 兼容 API（`LLM_BASE_URL` / `LLM_API_KEY` / `LLM_MODEL_ID`）
- [x] `tools/literature.py`：Europe PMC、OpenAlex、Crossref、WHO GHO、PubMed、IARC 全部实现
- [x] `agents/planner.py`：Plan-and-Solve 研究计划
- [x] `agents/evidence_agent.py`：ReAct 证据搜集（教程式文本协议 + 框架 `ReActAgent` 双后端）
- [x] `pipeline/research.py`：DeepResearch 多轮检索与证据收敛
- [x] `agents/writer.py`：大纲 + 成稿（强制 hazard/risk 分离、禁编造文献）
- [x] 演示模式：无 Key 时全链路可跑，产出带 `[演示数据]` 标记；**检索仍为真实调用**
- [x] 证据等级标注（已运行 / 理论推断 / 未运行）贯穿稿件与报告
- [x] `agents/terminology.py`：中文物质名 → 英文检索词（词典 + 模型），修掉「中文名检索英文库静默返回 0 条」
- [x] `cli.py`：命令行端到端入口（`doctor` / `write` / `layout`），供配 Key 后一条命令实测
- [ ] **未完成**：真实模型（配 Key）下的端到端成稿验证 —— 需用户提供 API Key 后实测
      （验证命令已就绪：`python -m sciweaver.cli write --topic "石棉" --output data/exports/asbestos`）

**验收**：有 Key 时可对真实物质名跑出带真实链接的稿件；无 Key 时明确显示演示模式横幅。

---

## 阶段四 · 公众号排版引擎、预览与导出 `[x]`

- [x] `rendering/themes.py`：academic / minimal / modern 三主题 token 完整化
- [x] `agents/layout_agent.py`：语义分析 → 结构化 `LayoutPlan`
- [x] `rendering/engine.py`：AST + 主题 → 内联样式 HTML；内容保真校验
- [x] Word(.docx) / TXT / Markdown 输入支持（表格**按原位置**保留，标题层级自适应）
- [x] 手机端实时预览（375px 视口 iframe）
- [x] 一键复制富文本、导出 HTML 文件
- [x] 三主题渲染确定性测试（同输入 → 同输出）
- [x] 语法扩展：脚注（`[^1]`）、任务列表（`- [x]`）、HTML 块（剥离标签保留文字）

**验收**：导出的 HTML 粘贴进公众号编辑器后样式不塌陷；正文逐字比对一致。

---

## 阶段五 · 科学性审核、风格记忆与历史稿件管理 `[x]`

- [x] `agents/reviewer.py`：逐句证据对账、引用—证据双向核对、越界结论识别
- [x] `agents/reviewer.py`：审核意见定位到**行号 + 所属章节**，逐条可回原文核对
- [x] `agents/reflection_loop.py`：反思—改稿循环 + 收敛判据 + 轨迹留痕
- [x] 审核报告生成（结论先行 + 逐条证据表，含位置列）
- [x] 风格库：用户风格条目持久化并注入写作提示词
- [x] 历史稿件：列表、检索、预览、恢复、导出、删除（软删）
- [x] 运行日志写入 `runs` 表，支持复盘

**验收**：审核报告中每一条都有明确判定与依据；风格库改动可观测地影响新生成稿件。

---

## 阶段六 · 测试、修复与启动说明 `[~]`

- [x] `pytest` 用例：渲染引擎、解析器、存储层、工具层（离线 mock）、状态机、术语层、CLI
- [x] 错误处理补全与边界测试
- [x] `README.md`：从零启动步骤、配置说明、演示模式说明、目录结构、CLI 用法、网络诊断
- [x] 全流程冒烟测试（无 Key 演示模式）—— `cli write --topic "石棉"` → 46 条真实记录，失败项 1（OpenAlex 429，配置问题）
- [ ] 全流程冒烟测试（有 Key 真实模式）—— **需用户提供 API Key**

**验收**：`pytest` 全绿；README 可让一个没接触过本项目的人独立跑起来。

---

## 阶段三/四/五 收尾时发现并修复的缺陷（2026-12-14 第二轮）

| # | 缺陷 | 影响 | 修复 |
|---|---|---|---|
| 1 | 中文物质名直接拿去英文库检索 | 静默返回 0 条，看起来像「该物质没有文献」 | 新增术语层：词典 → 模型 → 标【未运行】 |
| 2 | IARC 官方列表页用中文名匹配 | 永远匹配不到，降级路径也失效 | 传英文名（主名 + 同义词）匹配 |
| 3 | 本地拦截式代理掐断 TLS 握手 | 多个接口间歇性 SSLError / 超时 | 默认 `trust_env=False` 直连 |
| 4 | OpenSSL 3.5 ClientHello 带 ML-KEM 混合密钥交换 | 部分链路直接丢弃握手 | 静态限定 P-256 曲线（后按路线调整收敛为静态配置，见下） |
| 5 | 公开接口速率限制未处理 | 429/503 被当成「没检索到」 | 按主机限速 + 尊重 `Retry-After` + 单次调用总时限 |
| 6 | IARC 单次调用可吃掉 167 秒 | 一轮检索被拖垮 | 降级路径逐段设时限 + 用 `resultType=lite` |
| 7 | Word 导入把表格全堆到文末 | 正文与表格对应关系被打乱（= 稿件被改写） | 按 body 顺序遍历，表格留在原位 |
| 8 | Crossref 年份显示字符串 "None" | 参考文献出现 "None" | 修正 `date-parts` 为 null 的处理 |
| 9 | 参考文献无编号字段 | 导出的清单没有序号 | `build_references` 增加 `index` |
| 10 | 审核意见无法回原文定位 | 核对时要全文搜索 | 意见带行号 + 章节 |

---

## 路线调整 · 成熟开源项目复用（2026-12-14 第三轮）

| 阶段 | 状态 | 结论 |
|---|---|---|
| 1 · 工程检查点 | `[x]` | `backups/20261214_pre_vendor_reuse/`（45 文件 MD5 + 数据库副本 + SQL dump），git 提交 `6eb873b` |
| 2 · 检查现有功能，不重复装依赖 | `[x]` | 复用项目自带 `.venv`；`requirements.txt` 未膨胀 |
| 3 · 独立运行 doocs/md 官方版本 | `[x]` | 官方 Web 版跑在 `127.0.0.1:5173/md/`；`@md/core` 渲染管线经 `buildRenderedOutput()` 程序化调用成功 |
| 4 · 真实中文稿件排版验证 | `[x]` | 含表格 / 脚注 / 引用 / 列表的科普稿，三套主题渲染正确，**保真校验零缺失** |
| 5 · SciWeaver 排版入口 | `[x]` | 排版页双引擎（官方优先 / 自研回退）+ CLI `--engine` + 官方编辑器深链 |
| 6 · Biopython 与 GPT Researcher 官方最小示例 | `[x]` | 两者均在独立虚拟环境完成**有限兼容性验证**；GPT Researcher 的模型侧调用因无 Key **未运行**（阻塞原因已归档） |
| 7 · 无 Key 则停止真实模型测试并记录阻塞 | `[x]` | `.env` 不存在，全部 Key 未设置；已按指令停止，未反复试跑 |
| 8 · 运行地址 / 截图 / 启动命令 / 测试结果 | `[x]` | 三个服务在跑；测试 105 → **129 项全绿** |

### 本轮收敛掉的低价值工作

| 原做法 | 改为 | 依据 |
|---|---|---|
| 运行时自适应传输阶梯（成功档按主机记忆） | 静态 `TOOL_TRANSPORT`（默认 `direct_p256`） | 指令：停止自主编写越来越复杂的 HTTP 传输机制 |
| 证书校验失败时换策略重试 | **直接报错** | 指令：不关闭 TLS 证书验证，不掩盖问题 |
| 自研脚注 / 任务列表 / HTML 块解析 | 交给官方 `@md/core` | 指令：不继续从零实现扩展语法 |
| 无 Key 时反复扩展模拟测试 | 停止，只记录阻塞原因 | 指令 |

### 引入的第三方项目（详见 `docs/THIRD_PARTY.md`）

| 项目 | 许可 | 接入方式 | 状态 |
|---|---|---|---|
| doocs/md | WTFPL v2 | 官方 `@md/core` + 官方 Web 版（源码零改动） | **已接入并实际运行** |
| gpt-researcher | Apache-2.0 | 独立 venv 评估，未接入 | **已评估，未接入** |
| biopython | BSD-3-Clause | 独立 venv 评估，未接入 | **已评估，未接入** |


---

## 阶段七 · 成熟开源项目复用优先（2026-12-14 第三轮）`[x]`

用户下发路线调整：停止自研底层功能，改为**优先复用成熟 GitHub 开源项目**。
本阶段记录该轮的实际执行结果。

### 保护现有成果

- [x] Git 检查点：`6eb873b`（51 个文件入库）
- [x] `backups/20261214_pre_vendor_reuse/`：45 文件 MD5 清单 + 数据库字节副本 + SQL dump
- [x] 现有 SQLite / 历史稿件 / 知识库 / 审核 / 风格记忆全部保留
- [x] 未修改 WEITU / XTT / Supabase / Cloudflare / DNS

### 收敛自研传输机制

- [x] 运行时自适应的「传输阶梯」→ **静态配置** `TOOL_TRANSPORT`
      （`direct_p256` 默认 / `direct_default` / `proxy`）
- [x] 有限重试 + 单次超时 + 任务总时限 + 尊重 `Retry-After` 全部保留
- [x] 证书校验失败改为**直接报错**（不再靠换策略掩盖）
- [x] 不关闭 TLS 校验、不降级 HTTPS、不改系统代理
- [x] 顺带修 `HTTPClient.close()` 从未真正关闭会话的缺陷

### 复用 doocs/md 官方渲染管线

- [x] 克隆官方仓库（commit `29239cd`，WTFPL v2）到 `.vendor/doocs-md`
- [x] 找到官方程序化入口 `buildRenderedOutput()`（`packages/mcp-server/src/render-article.ts`）
- [x] `.vendor/bridge/render-bridge.mjs` 桥接脚本（**官方源码零改动**）
- [x] `sciweaver/rendering/doocs.py` 适配层：Node/tsx 定位、调用、保真校验、回退、深链
- [x] 排版页双引擎：官方 doocs/md（默认）+ 自研引擎（回退，可手动切换）
- [x] CLI `layout --engine auto|doocs|local` + `--doocs-theme`
- [x] 官方 Web 版在本机运行（`http://127.0.0.1:5173/md/`），真实中文稿实测通过
- [x] 官方编辑器的 `?open=` 深链集成（本地托管服务 + CORS 头）
- [x] `docs/THIRD_PARTY.md` 第三方项目档案

### 评估但未接入

- [x] `Bio.Entrez`（biopython 1.85，独立 venv）：官方最小示例**已运行**，
      `esearch count = 1737`，结论是**保留自研工具为主**（理由见 `docs/THIRD_PARTY.md`）
- [ ] GPT Researcher 官方最小示例 —— **阻塞**：本机无 `LLM_API_KEY`，
      按用户指令「没有 API Key 就停止真实模型测试并记录阻塞原因」，不做无 Key 的反复试跑
- [ ] STORM —— 按指令仅作备选参考，未引入
- [ ] `wechat-md-mcp` —— doocs/md 官方接口已满足全部需求，**无需引入**

### 停止的工作

- [x] 停止无休止的 TLS / 代理 / 传输组合测试
- [x] 停止自研 Markdown 扩展语法（官方 core 已内置脚注 / KaTeX / Mermaid / TOC / Alert 等）
- [x] 停止在无 Key 时反复扩展模拟测试

### 实测记录（2026-12-14）

| 项 | 结果 | 证据 |
|---|---|---|
| 官方管线渲染 | 三套主题全部通过 | `render_with_fallback` 三次调用，fallback 均 False |
| 官方管线保真校验 | 零缺失 | `verify_oocs_fidelity` 三主题全绿 |
| 官方 Web 版 | HTTP 200，编辑器完整可用 | `http://127.0.0.1:5173/md/`，浏览器截图 |
| 真实中文稿排版 | 通过 | 石棉科普稿（表格 / 脚注 / 引用 / 列表）在官方编辑器中正确渲染 |
| 深链导入 | 导入框自动弹出 + URL 预填 + 导入成功 | 浏览器实测；自动执行受官方懒挂载时序影响，需手点一次「导入」 |
| 自研引擎 | 未受影响，105 项测试全绿 | `python -m pytest` |
| 检索接口 | 六个全通，收敛后无回退 | `python -m sciweaver.cli doctor` |
| Bio.Entrez | 1737 条命中 | 独立 venv 官方最小示例 |

---

## 阶段依赖

```
阶段一 ──► 阶段二 ──► 阶段三 ──┐
                 ▲              ├──► 阶段六
                 └── 阶段四 ────┘
                    阶段五 ─────┘
```

阶段三与阶段四可并行；阶段五依赖三、四的产物结构稳定。
