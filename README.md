# SciWeaver

**科普创作、微信公众号排版与医学期刊编校工作台**

本地优先的独立 Web App，提供三个工作区，三个智能体之间可以传递正文副本：

- **智能体 1 · 科普文章创作** —— 输入一个致癌物名称，系统自主完成研究计划制定、
  权威资料检索、证据整理、大纲撰写、成稿写作、科学性核查与反思改稿，
  输出 Markdown 稿件 + 参考文献 + 审核报告。
- **智能体 2 · 微信公众号排版** —— 粘贴或导入稿件（Markdown / TXT / Word），
  系统解析内容结构、自动选型视觉风格、生成结构化排版方案，以确定性引擎输出内联样式 HTML，
  支持手机和宽屏预览、复制富文本、导出 HTML。
- **智能体 3 · 医学期刊编校** —— 粘贴全文或导入 DOCX、TXT、Markdown。填写伦理、投稿与查重核验结果，点击“开始编校初筛”，下载带行号的 A/B/C 分类报告。按原著格式扫描，其他稿型需人工判断。

本地初筛不发送正文。前置风险触发暂停时不可运行 AI 复核。若要使用 AI，请在「模型与 API 设置 → 任务路由」指定医学期刊编校模型，或使用启用的默认模型。进入「医学期刊编校」，粘贴或上传脱敏稿件，完成初筛后选择全文或指定行，核对接收地址及待发文本。确认授权及可能费用后点击「开始 AI 复核」。不查重，不自动改稿。稿件和报告不写入历史库，模型用量照常记录。服务商可能保留发送的文字。

每批最多 6000 个原文字符和 180 个非空行，每轮最多 12 批。各批独立复核，不确认跨批一致性。中断后可再次确认继续未完成批次。编辑输入或核验条件会清除旧结果。AI 只提供可定位的 B/C 建议，不自动作出退稿或录用决定。引文匹配检查只验证原文位置，医学与统计判断仍须人工核实。

伦理批件异常、重复投稿线索或复制比超过编辑部填写的上限时暂停。未提供材料会列为待核，不视为通过。文献按当前年及前四个自然年估算，无法识别的年份单列。稿约细节以编辑部正式通知为准。报告含稿件摘录，请勿上传到公开仓库。

参与开发请阅读 [协作指南](CONTRIBUTING.md)。

---

## 快速开始

### 0. 环境要求

- Python **3.12 – 3.13**（HelloAgents 框架的要求）
- 网络可访问 `ebi.ac.uk` / `api.openalex.org` / `api.crossref.org` / `ghoapi.azureedge.net`
- 可选：一个 OpenAI 兼容的大模型 API

### 1. 装依赖

```bash
cd E:/SciWeaver

# Windows
python -m venv .venv
.venv\Scripts\activate

# macOS / Linux
python3 -m venv .venv
source .venv/bin/activate

python -m pip install -r requirements.txt
```

### 2. 配置（可选）

不配也能跑 —— 会进入**演示模式**（见下文「演示模式到底演示什么」）。

```bash
cp .env.example .env      # Windows: copy .env.example .env
```

编辑 `.env`：

```ini
LLM_MODEL_ID=deepseek-chat
LLM_API_KEY=sk-xxxxxxxx
LLM_BASE_URL=https://api.deepseek.com
```

变量名与 HelloAgents 框架一致，同一份 `.env` 可同时驱动框架自带的示例。

### 3. 启动

```bash
python -m streamlit run app.py
```

浏览器打开 <http://localhost:8501> 。

### 4. 命令行入口（可选，但推荐用于验证）

网页适合交互探索；**验证真实模型端到端能力**更适合用命令行——可复现、可贴进终端记录、不用开浏览器。

```bash
# 环境自检：模型配置 / 检索接口可达性 / 数据库
python -m sciweaver.cli doctor

# 科普写作端到端（产物落盘：稿件 / 参考文献 / 审核报告 / 运行日志 / JSON 包）
python -m sciweaver.cli write --topic "石棉" --output data/exports/asbestos

# 公众号排版端到端（--theme auto 由智能体按内容结构自动选型）
python -m sciweaver.cli layout --input 稿件.md --theme auto

# 公众号排版（显式用 doocs/md 官方渲染管线 + 官方主题）
python -m sciweaver.cli layout --input 稿件.md --engine doocs --doocs-theme grace
```

常用参数：

| 参数 | 说明 |
|---|---|
| `write --rounds N` | 检索轮数（默认取配置；演示模式固定 1 轮） |
| `write --reflect-rounds N` | 反思改稿轮数 |
| `write --style "..."` | 注入风格库文本 |
| `write --demo` / `--real` | 强制演示 / 真实模式（仅影响本次进程） |
| `doctor --probe "石棉"` | 自检时用于探测各检索接口的关键词 |
| `layout --engine auto\|doocs\|local` | 渲染引擎（默认 auto：官方 doocs/md 优先，不可用时回退自研引擎） |
| `layout --doocs-theme default\|grace\|simple` | doocs/md 官方主题（经典 / 优雅 / 简洁） |

### 5. 跑测试

首次运行请按 [协作指南](CONTRIBUTING.md) 准备 Python 和 doocs/md 依赖。

```bash
python scripts/test_offline.py  # 与 CI 一致的隔离离线测试
```

---

## 排版引擎：官方 doocs/md + 自研回退

排版模块**优先复用成熟开源项目** [doocs/md](https://github.com/doocs/md)（WTFPL v2）
的官方渲染管线，而不是自己再写一个 Markdown → 公众号 HTML 的渲染器。

### 官方管线（默认）

`@md/core` 的渲染能力远比自己实现完整：脚注、KaTeX 公式、Mermaid 图、
PlantUML、Ruby 注音、TOC、Alert 提示块、代码块高亮与行号、三套视觉主题、
公众号富文本复制。复用它比自己重写一遍更省事也更可靠。

**首次准备**（一次性，约 8 分钟）：

```bash
git clone https://github.com/doocs/md.git .vendor/doocs-md
cd .vendor/doocs-md
corepack prepare pnpm@12.29.0 --activate
pnpm install --filter "@md/core..." --filter "@md/shared..." --filter "@md/mcp-server..." --ignore-scripts
```

**官方 Web 编辑器**（完整编辑器：大纲 / 主题面板 / 公众号富文本一键复制）：

```bash
cd .vendor/doocs-md && pnpm install --filter "@md/web..." --ignore-scripts
bash scripts/start_doocs_web.sh --daemon      # → http://127.0.0.1:5173/md/
```

在排版预览下方展开「在本机 doocs/md 编辑器中精修」，点击「准备发送至官方编辑器」。连接成功后点击「打开当前稿件」。稿件会通过本地托管服务
（127.0.0.1:8765，带 CORS 头）暴露，官方编辑器弹出导入框并预填 URL，
点一次「导入」即载入。

### 自研引擎（回退，保留）

`.venv` 里不需要任何 Node 依赖也能用。品牌预设会显示实际使用的渲染引擎。
官方管线不可用（未装 Node / 未装依赖 / 渲染失败）时自动回退。

自研引擎的价值在**保真校验更严**：它做的是「解析结果 == 原稿文字」的
严格相等校验；官方管线会额外生成脚注区块与阅读时长，因此改用
**分段包含性校验**（原稿每段文字是否都出现在渲染产物里）。

### 第三方项目档案

复用的每个开源项目的版本、commit、许可、使用方式与改动记录在
[`docs/THIRD_PARTY.md`](docs/THIRD_PARTY.md)。

---

## 六个页面

智能体 1 负责科普文章创作，智能体 2 负责微信公众号排版，智能体 3 负责医学期刊编校。

| 页面 | 作用 |
|---|---|
| **科普文章创作** | 输入物质名 → 跑完整流水线 → 分页查看计划 / 证据 / 大纲 / 稿件 / 参考文献 / 审核报告 → 送去排版或编校 |
| **微信公众号排版** | 粘贴或上传稿件 → 自动选型 → 并排编辑、专注编辑或宽屏预览 → 一键复制富文本 / 导出 HTML |
| **知识库与风格库** | 写作偏好、风格条目（可注入写作提示词）、检索证据缓存、排版案例库（浏览器实测样式） |
| **模型与 API 设置** | 配置 DeepSeek / OpenAI / 通义千问 / 本地兼容服务；密钥安全管理；测试连接；10 个任务的模型路由；用量与成本统计 |
| **医学期刊编校** | 本地初筛、按需 AI 复核、按行查看与导出报告 |
| **历史稿件** | 按来源和归档状态分页检索、转入排版或编校、下载、归档和查看运行日志 |

---

### 编辑与交接

- 创作任务结束后，在「稿件」上方下载正文或送往排版、编校。需要修订的原稿会保留提示。转稿不会触发研究、模型调用或发布。
- 在排版页用「并排」对照手机预览（375 px），用「专注编辑」集中修改正文，或切换「宽屏预览」（最大 680 px）查看、复制与下载。切换视图不改变导出样式。
- 编校初筛完成后可逐条标为已核对，或只看未核对项。核对标记仅在当前会话中使用，不会改动原文与完整报告。初筛暂停时不能从编校页送去排版。
- 若目标页有不同正文，先比较开头，再选择保留或替换。替换编校稿会清除旧稿的前置核验、结果与授权。离开编校页后再次发送前需重新确认。
- 同一会话内切页可继续编辑。关闭页面或刷新前，请先下载或使用排版页的「保存副本」。此操作会在本机历史稿件中新增一份正文和预设名称，不保存单独填写的署名、图片、个性化样式参数或编校报告。切页后请重新选择二维码。历史卡片只预览开头，传递和下载使用完整正文。

### 智能体 2 的「发表定稿」预设

在「微信公众号排版 → 样式预设」选择「发表定稿」，点「载入示例稿」可以试排虚构的论文。这个预设在本地排版，无需 Node 或模型，其他四款主题和默认选项不变。

首行写题名，下一行写全部作者和单位编号（如“作者甲1)，作者乙1，2)”），再按序列单位。题名居中，用 21px 深红字（#B52B35）。作者 15px，单位 14px。按原文填写“摘要：”“关键词：”“引用格式：”，英文引用另起一行。正文 17px、1.95 倍行距，结构式摘要各分项可分行输入，综述无需拆分。可用 `<sup>+</sup>` 和 `<sub>2</sub>` 标注上下标。英文引文按作者、题名、期刊及年卷期页排版，不自动补写缺失的文献信息。

「编校署名」可直接修改或清空。可在本机数据目录的 `publication_credits.txt` 中按“统筹｜”“三审｜”“复审｜”“初审｜”“排版｜”分五行设置默认值，竖线后可留空。设置后会替换来稿中的旧署名，未配置时沿用来稿署名。个人信息请勿提交到公开仓库。

可上传本篇的 PNG 或 JPEG 二维码（最大 2 MB），以 166px 居中显示。填写文章链接后还可点击二维码。只填链接时显示“点击阅读原文”。换稿或修改正文后，需核对署名并重新添加本篇链接和二维码。

「复制微信正文」和「导出微信正文 HTML」保留红色题名及以下正文。完整预览另含 26px 的“论文推荐｜题名”和可选的公众号作者。若微信过滤内嵌图片，请在原位置重新上传并核对扫码目标。下载源稿保留输入文本。

## 演示模式到底演示什么（重要）

没有 API Key 时系统进入演示模式。这里的边界划得很清楚：

| 环节 | 演示模式下的实际行为 |
|---|---|
| **文献检索** | **真实执行**。Europe PMC / OpenAlex / Crossref / PubMed / WHO GHO 都是真实公开接口，返回真实文献记录与真实 DOI |
| **IARC 分类** | 官方站点不可达时降级为检索 IARC 相关出版物，**并在输出里明确写「降级说明」**；检索不到时结论标为【未运行】，绝不编造分类 |
| **研究计划** | 使用内置模板计划，标注为「演示模式：模板计划，非模型规划结果」 |
| **正文写作** | 占位文本，稿件开头带 **【演示数据】** 横幅，**不是成稿** |
| **科学性审核** | 确定性规则检查照常执行（引用对账、危害—风险混淆扫描、越界措辞、误导性建议、AI 腔检测），模型语义审查跳过并标注 |
| **反思改稿** | 跳过，但保留完整审核意见清单 |

**铁律：模拟数据永远不会被冒充成真实检索结果。** 演示模式下你拿到的文献是真的，文章是假的，两者分开标注。

---

## 三套排版主题

| 主题 | 视觉策略 | 适合 |
|---|---|---|
| **学术科普** | 深绿 `#2F5D50` 主色，标题左侧 3px 竖条，层级靠字号与留白拉开 | 含证据与引文的严谨科普 |
| **极简杂志** | 近黑 `#1F2624` 单色，去掉一切色块与线条，只用字号、字重与宽松留白分层 | 观点型长文 |
| **现代医学** | 石青 `#33605E` 主色，标题下压一条细发丝线，表格为三线表 | 含表格与数据的专业向内容 |

**明确排除**：Emoji 装饰、彩色卡片、渐变、阴影、装饰性分割线、圆角气泡。

三个主题共用同一套 token（颜色 / 字体 / 行距 / 字距 / 块间距），渲染引擎不含魔法分支值。

---

## 工程结构

```
SciWeaver/
├── app.py                        # Streamlit 入口，六页导航 + 全局样式
├── requirements.txt
├── .env.example
├── pyproject.toml                # pytest 配置（pythonpath）
├── docs/
│   ├── ARCHITECTURE.md           # 架构设计（第一阶段产出）
│   ├── DEVELOPMENT_PLAN.md       # 六阶段计划与状态
│   └── THIRD_PARTY.md            # 第三方开源项目档案（版本 / commit / 许可 / 改动）
├── sciweaver/
│   ├── config.py                 # 环境变量装配（敏感信息只从这里进）
│   ├── cli.py                    # 命令行入口：doctor / write / layout
│   ├── ingest.py                 # 稿件导入：粘贴 / md / txt / docx
│   ├── llm/
│   │   ├── client.py             # LLMClient 协议 + HelloAgents 客户端 + 演示客户端
│   │   ├── prompts.py            # 全部提示词集中管理
│   │   ├── secrets.py            # API Key 管理（系统凭据优先，回退受保护的 .env）
│   │   ├── openai_compat.py      # OpenAI 兼容直连（thinking / 错误分类 / 重试策略）
│   │   ├── connection_test.py    # 连接测试与模型列表
│   │   └── factory.py            # 按任务路由造客户端 + 预算守卫
│   ├── tools/
│   │   ├── base.py               # 工具协议 / ToolResult / HTTP 客户端（限速 + 有限重试 + 总时限）
│   │   ├── literature.py         # EuropePMC / OpenAlex / Crossref / WHO GHO / PubMed / IARC
│   │   └── registry.py           # ToolBox + HelloAgents ToolRegistry 适配
│   ├── agents/
│   │   ├── types.py              # 数据结构 + 三类执行状态标注
│   │   ├── terminology.py        # 中文物质名 → 英文检索词（词典 + 模型）
│   │   ├── planner.py            # Plan-and-Solve 研究计划
│   │   ├── evidence_agent.py     # ReAct 证据搜集（含框架后端）
│   │   ├── writer.py             # 证据整理 / 大纲 / 成稿 / 参考文献
│   │   ├── reviewer.py           # 科学性核查（确定性规则 + 模型语义审查）+ 位置定位
│   │   ├── reflection_loop.py    # Reflection 反思改稿
│   │   ├── layout_agent.py       # 排版方案
│   │   ├── layout_cases.py       # 排版案例库（浏览器实测样式提取）
│   │   └── semantic_layout.py    # AI 语义排版与配图规划
│   ├── rendering/                # 确定性排版引擎（不依赖 LLM / DB / UI）
│   │   ├── themes.py             # 三套主题 token
│   │   ├── markdown_parser.py    # Markdown → AST
│   │   ├── engine.py             # AST → 内联样式 HTML + 保真校验（自研，回退用）
│   │   ├── brand_themes.py       # 卫途品牌四主题（官方底板 + customCSS）
│   │   ├── browser_styles.py     # 浏览器计算样式实测（getComputedStyle）
│   │   └── doocs.py              # doocs/md 官方渲染管线适配（首选）
│   ├── knowledge/
│   │   ├── store.py              # SQLite：稿件 / 偏好 / 风格 / 缓存 / 日志
│   │   ├── editorial.py          # 风格库 / 证据卡片 / 排版案例
│   │   └── model_store.py        # 模型配置 / 任务路由 / 用量统计
│   ├── ui/model_settings.py      # 「模型与 API 设置」页
│   └── pipeline/                 # 编排层
│       ├── research.py           # DeepResearch 多轮检索与收敛
│       └── orchestrator.py       # 端到端状态机
├── scripts/
│   ├── make_sample_docx.py       # 生成 Word 导入测试样例
│   ├── probe_styles.py           # 样式实测探针（子进程跑 Chromium）
│   └── start_doocs_web.sh        # 一键启动 doocs/md 官方 Web 版
├── tests/                        # pytest 用例
├── CHANGELOG.md                  # 变更记录
├── assets/favicon.svg
└── data/                         # 运行时生成（SQLite、导出物），已 gitignore
```

---

## 关键设计约束

### 1. 危害 ≠ 风险（Agent 1 的核心）

文章必须区分两件事：

- **危害识别（hazard）**：物质本身是否有致癌性 —— 物质属性
- **暴露与风险（exposure / risk）**：特定人群在特定场景下接触多少、风险多大 —— 受剂量与途径影响

提示词强制两者分开陈述，审核环节逐句扫描「只要接触…就会得癌」类句式并标为高严重度。

### 2. 中文物质名 → 英文检索词（术语层）

Europe PMC / PubMed / OpenAlex / Crossref 全是英文库，IARC 官方列表页也是英文的。
**用中文名直接检索只会静默返回 0 条**——工具报「无匹配记录」，看上去像「这个物质没有文献」，
实际是检索词错了。这类静默失败比报错更危险，所以术语层是显式的一层：

| 情况 | 行为 | 状态标注 |
|---|---|---|
| 命中内置词典（覆盖 IARC 1 类与常见职业致癌物） | 用英文主名 + 同义词构造检索式 | 已运行 |
| 词典未收录，但模型可用 | 交给模型翻译 | 已运行（来源标为模型） |
| 都没有 | 仍用原始选题检索，并**明确记一条失败** | 未运行 |

同义词、IARC 官方列表匹配、ReAct 提示词都走同一份翻译结果，不会各查各的。

### 3. 不编造文献

- 参考文献只能来自检索到的真实记录，编号一一对应
- 审核做「引用—证据」双向对账：正文引用了清单里没有的编号 → 高严重度；清单里有但正文没用 → 提示
- 证据不足时写进「待补充」，不写进正文结论

### 4. 排版不改一个字

渲染前后做正文保真校验（逐字比对解析结果与原稿），不一致直接阻止导出并抛 `RenderError`。

### 5. 三类执行状态标注

系统内所有结论只允许三种状态：**已运行 / 理论推断 / 未运行**。写计划、证据、审核报告都带标注。

### 6. 可替换性

`llm/client.py` 定义 `LLMClient` 协议；`rendering/` 与 UI 层都不直接 import `openai`。
换模型服务只改 `llm/` 内部实现，换前端只改 `app.py`。

---

## 检索接口实测状态（2026-12-14 本机）

| 工具 | 端点 | 状态 |
|---|---|---|
| Europe PMC | `www.ebi.ac.uk/europepmc/webservices/rest` | ✅ 已运行（`resultType=core` 查询需 10–13 秒，已单独放宽超时与限速） |
| OpenAlex | `api.openalex.org/works` | ⚠️ 已运行但易 429（匿名池按出口 IP 限流；**必须配置 `OPENALEX_MAILTO`** 才稳） |
| Crossref | `api.crossref.org/works` | ✅ 已运行 |
| WHO GHO | `ghoapi.azureedge.net/api` | ✅ 已运行（`OCC_9`–`OCC_12` 职业致癌物负担） |
| PubMed | `eutils.ncbi.nlm.nih.gov` | ✅ 已运行（直连，见下） |
| IARC | `monographs.iarc.who.int` | ✅ 已运行（经降级路径，标注已实现） |
| PubMed Central 全文 | `eutils.ncbi.nlm.nih.gov` efetch | ⚠️ **已评估未接入**：官方 gpt-researcher 的 `pubmed_central` 检索器可取**全文**（实测 5.2 s / 3 条，首条即石棉致癌机制综述），但它属于 gpt-researcher 的 378 包依赖树，未并入主依赖；配 Key 后可作「全文补齐」第二通道 |

不可达的接口**会如实报错**，不会用假数据顶替。

### 网络诊断：为什么检索会「时好时坏」

本机排查（2026-12-14）发现三个叠加因素，都会表现成「检索失败」或「检索到 0 条」：

1. **本地拦截式代理会掐断 TLS 握手**。环境里的 `HTTP_PROXY` / `HTTPS_PROXY` 指向本地代理时，
   部分主机的握手被中断（`SSLError` / `ReadTimeout`），而直连稳定。
   工具层默认 `trust_env=False` 直连。
2. **OpenSSL 3.5 的 ClientHello 带 ML-KEM 混合密钥交换**，部分链路识别不了直接丢弃握手。
   工具层因此把 SSL 曲线限定为 P-256。
3. **公开接口有速率限制**。Europe PMC / Crossref / OpenAlex 连打会返回 429 / 503 / 超时——
   那不是「没检索到」。工具层按主机限速、尊重 `Retry-After`、并给每次调用设总时限。

**传输方式是静态配置，不是运行时自适应**（2026-12-14 路线调整时收敛）：

| `TOOL_TRANSPORT` | 行为 |
|---|---|
| `direct_p256`（默认） | 直连 + P-256 曲线 —— 本机实测唯一稳定的方式 |
| `direct_default` | 直连 + 默认曲线 |
| `proxy` | 走环境变量代理（仅在明确需要时手动开启） |

工具层**不做**运行时探测与自动切换，**不关闭** TLS 证书验证（证书校验失败直接报错），
**不**把 HTTPS 降级成 HTTP，也**不**改系统代理或网络设置。

排查命令：`python -m sciweaver.cli doctor`。

---

## 已知限制

1. **IARC 官方站本机不可达**，分类结论只能靠降级路径（Europe PMC 检索 IARC 出版物），
   且已显式标注「不等同于 IARC 官方分类结论」，正式发布前必须人工到 IARC Monographs 核实。
2. **OpenAlex 需要 `OPENALEX_MAILTO`** 才能稳定；不配时 429 会被如实记为失败项。
3. **演示模式下的正文是结构占位**，不是成稿 —— 要真稿必须配模型。
4. **术语词典覆盖 IARC 1 类与常见职业致癌物**，词典外的物质依赖模型翻译；
   模型也不可用时，英文库的召回会不完整（已标【未运行】）。
5. **Word 导入**支持标题层级、加粗/斜体、列表、引用、题注与表格（表格按原位置保留），
   文本框、分栏、页眉页脚等复杂排版不支持。
6. **反思改稿的收敛判据**是「审核无高/中严重度问题」或「达到轮数上限」，
   不是语义层面的"真的改好了"。
7. **排版引擎的 Markdown 支持范围**：标题、段落、列表（含任务列表）、引用、表格、代码块、
   图片、强调、链接、分隔线、脚注、HTML 块（剥离标签保留文字）。
8. **doocs/md 官方管线的扩展语法（KaTeX / Mermaid / PlantUML）本轮未单独验证**，
   官方 `@md/core` 已内置，渲染时自动生效。
9. **官方编辑器的 `?open=` 深链只自动打开导入框**，自动执行导入因官方组件懒挂载的
   时序问题未触发，需要手动点一次「导入」（已实测，不影响功能）。

---

## 参考项目

- [datawhalechina/hello-agents](https://github.com/datawhalechina/hello-agents) —— 《从零开始构建智能体》教程，
  本项目的 Plan-and-Solve / ReAct / Reflection 实现思路与其第四章一致
- [jjyaoao/helloagents](https://github.com/jjyaoao/helloagents) —— HelloAgents 框架（PyPI `hello-agents` 1.0.1），
  本项目直接使用其 `ReActAgent` / `ToolRegistry` / `HelloAgentsLLM`
- [doocs/md](https://github.com/doocs/md) —— 公众号 Markdown 排版工具（WTFPL v2），
  **本项目直接复用其 `@md/core` 渲染管线与官方 Web 编辑器**，不再自研微信 Markdown 渲染器。
  自研引擎保留为回退方案。详见 [`docs/THIRD_PARTY.md`](docs/THIRD_PARTY.md)
- [biopython/biopython](https://github.com/biopython/biopython) —— `Bio.Entrez` 成熟 PubMed 检索接口，
  已完成评估（见 `docs/THIRD_PARTY.md`），本轮未接入
- [assafelovic/gpt-researcher](https://github.com/assafelovic/gpt-researcher) —— 研究引擎与 21 个检索器
  （**Apache-2.0**，以仓库 LICENSE 为准；PyPI 元信息写的 MIT 已过时）。
  已完成独立虚拟环境评估：官方 `pubmed_central` 检索器可取**全文**，
  但依赖树 378 包且模型侧完全阻塞（本机无任何 API Key），本轮未接入。详见 `docs/THIRD_PARTY.md`

---

## 许可

本项目为内部工具，代码可自由取用。示例稿件中的科学表述以 IARC / WHO 原文为准。
