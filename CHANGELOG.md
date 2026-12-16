# CHANGELOG

本文件记录 SciWeaver 的重要变更。格式参考 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)。

---

## [R2.1] — 2026-12-15 后台任务持久化与费用统计修复

### 修复

- **费用重复累计**（`sciweaver/knowledge/model_store.py`）：`usage_summary()` 里
  `total_usd += record.estimated_usd` 原先写在 `by_model / by_task / by_draft`
  三个维度的内层循环里，同一笔请求被累计 3 次（0.002006 算成 0.006018）。
  现在每条请求只计入总费用一次，三个维度各自独立累计；每日预算守卫
  `ModelFactory.daily_spend()` 随之得到真实汇总。
- **页面状态提示**：演示模式说明只在 `models.demo` 为真时显示；模型是否已配置、
  连接测试结果、是否真的收到过模型响应三者分开显示；无任务时不再误显
  「尚未开始」压住已有任务状态。

### 新增

- **后台任务管理器**（`sciweaver/pipeline/task_manager.py` + `task_state.py`）
  - 只用标准库 `ThreadPoolExecutor`（`max_workers=1`）+ SQLite，不引入新框架
  - 后台线程不碰任何 Streamlit API，使用**独立 SQLite 连接**
  - 每次创作生成唯一 `run_id`；单并发；已活跃时拒绝重复提交（`TaskBusyError`）
  - 状态取值：等待执行 / 执行中 / 已完成（待人工审核）/ 需要修改 / 已取消 / 执行失败 / 运行中断
  - 阶段检查点落库；程序重启后把失去执行器的记录标成 `interrupted`，**不自动重试**
  - 协作式取消：`BudgetGuard.cancel_check` 在每次模型请求前检查，取消后不再发新请求
- **runs 表进度字段**（`sciweaver/knowledge/store.py`）：`stage`、`stage_message`、
  `cancel_requested`、`heartbeat_at`、`payload_json`、`draft_id`；
  `PRAGMA table_info` 检查 + `ALTER TABLE` 的幂等迁移
- **任务进度面板**（`app.py`）：当前任务、任务 ID、执行状态、当前阶段、已执行时间、
  模型调用次数、已耗 Token、预估费用、执行日志、取消按钮；侧栏显示运行中任务数
- **阶段自动保存**：研究计划 / 检索 / 证据 / 大纲 / 正文 / 审核 / 反思各阶段
  把中间成果写入 `runs.payload_json`；已有正文时同步写入历史稿件
  （草稿状态「待人工审核」或「待修改」，**不自动标记为已发布**）
- **测试**：`tests/test_task_persistence.py`（15 项，假流水线 + 临时库）、
  `tests/test_task_ui.py`（4 项，AppTest 驱动真实 app.py）

---

## [审查补丁 R1] — 2026-12-14

- 修复网页模型配置到真实写作/审核/排版分析的路由，增加请求级预算与用量记录。
- 真实写作失败不再回退演示成稿；审核失败不再判定通过。
- 写作引用与原文摘录统一编号；反思改稿复核；人工范文编辑特征召回。
- 改善密钥、端点、稿件托管和浏览器定位；不修改 doocs/md 官方源码。
- 新增 19 项离线回归测试。真实 API、Windows UI、官方渲染依赖与微信后台仍需本机验收。

## [Unreleased] — V0.4 阶段 A：模型与 API 设置

> 阶段 A 到此为止：**尚未发起任何真实模型调用**，等用户本人在网页里
> 填好 DeepSeek API Key 后再进入阶段 B。

### 新增

- **「模型与 API 设置」第五页**（`sciweaver/ui/model_settings.py`）
  四个子页：模型配置 / 任务路由 / 用量与成本 / 说明。
  - 支持 DeepSeek 官方、OpenAI 官方、通义千问、本地 OpenAI 兼容服务、
    自定义 OpenAI Compatible API 五种服务商
  - 配置项：名称、服务商、Base URL、模型 ID、最大输出 Token、超时、
    重试次数、单任务预算、推理模式、是否默认模型
  - 「获取模型列表」调用 `GET /models`；服务商不支持时明确提示手动填写
  - 「测试连接」发一次最小请求，结果持久化到配置表
  - 「清除密钥」「删除配置」
- **密钥安全管理**（`sciweaver/llm/secrets.py`）
  - 优先操作系统凭据存储；本机 `keyring` 不可用时回退项目根目录 `.env`
    （收紧文件权限），**并在页面上明确标注"本地明文存储"的风险**
  - API Key 输入框为密码类型，**永不回显明文**
  - 密钥不写入 SQLite（配置表只存 `has_key` + 掩码）、不进日志、
    不进 URL 参数、不混入 Prompt
- **模型配置 / 路由 / 用量三张表**（`sciweaver/knowledge/model_store.py`）
  - `model_configs`（不含密钥）、`model_routes`、`model_usage`
  - 9 个任务可分别路由：研究计划、证据提取、大纲、写作、事实审核、
    润色、排版、视觉审核、编辑反馈
  - 路由回退顺序：任务路由 → 默认模型 → 首个启用的配置
  - 用量记录请求时间、模型、智能体、稿件、阶段、输入/输出/缓存 token、
    推理 token、耗时、成功与否、预估费用
  - 费用按官方价格表估算，**记录价格版本与更新时间**；价格未知时
    返回 `None` 而不是编造
- **OpenAI 兼容直连客户端**（`sciweaver/llm/openai_compat.py`）
  - 走官方 OpenAI SDK，复用项目已有依赖（`openai==1.109.1`），
    不新增任何 SDK
  - `extra_body` 传 thinking 参数、`reasoning_effort`、`response_format`
  - `content` 与 `reasoning_content` **严格分离**——推理内容绝不混入正文
  - 错误分类：401 认证 / 402 余额 / 403 权限 / 404 模型不存在 /
    429 限流 / 400 参数 / 超时 / TLS
  - **认证、余额、参数错误不重试**；超时与限流才重试，且尊重 `Retry-After`
  - 不关闭 TLS 校验
- **连接测试与模型列表**（`sciweaver/llm/connection_test.py`）
- **模型工厂与预算守卫**（`sciweaver/llm/factory.py`）
  单任务预算 / 每日预算 / 请求次数上限；达上限后停止后续请求但保留已有成果。
  `vision_capable()` 在模型不支持图片输入时不提供视觉审核入口。
- **CHANGELOG.md**（本文件）

### 修复

- **「清除密钥」清不彻底**（`sciweaver/llm/secrets.py`）
  项目根目录的 `.env` 会在启动时被 `load_dotenv` 注入 `os.environ`
  （见 `sciweaver/config.py`），原实现只删 `.env` 文件、不清进程环境变量，
  密钥仍留在环境里——`load_secret` 照样读得到。
  现在三处一起清：`.env` 文件、系统凭据、进程环境变量。
- **保存密钥后当前进程读到的还是旧值**（`sciweaver/llm/secrets.py`）
  保存时同步写入 `os.environ`，不必重启即可用新密钥测试连接。
- **配置表单与所选配置不同步**（`sciweaver/ui/model_settings.py`）
  Streamlit 的 widget 一旦创建，`value` / `index` 参数就失效
  （session_state 优先）。原实现切换"要编辑的配置"后，表单还停留在上一个
  配置上；换服务商时 Base URL 也不跟随。现改为在对应 widget 渲染**之前**
  写回 session_state——已实例化的 widget 再赋值会抛
  `StreamlitWidgetAlreadyInstantiatedError`，这个顺序不能反。
- **连接状态无据可查**（`sciweaver/knowledge/model_store.py`）
  原实现只有「未配置密钥 / 配置不完整 / 已配置（待测试连接）」，
  缺「连接成功 / 连接失败」。现在测试结果落库
  （`last_test_at` / `last_test_ok` / `last_test_message`），
  且改了地址 / 模型 / 服务商后自动作废旧状态。

### 安全

- **不静默回退**：配置状态明确区分「未配置 API / 已配置但未测试 /
  连接成功 / 连接失败 / 真实模型模式 / 演示模式」
- **非官方 Base URL 提示**：地址不是该服务商官方地址时，明确告知
  "API Key 与请求内容将发送至该地址"
- **公网 HTTP 拦截提示**：公网接口使用明文 HTTP 时报错要求改 https；
  仅本机回环（127.0.0.1 / localhost）允许 HTTP
- **视觉能力约束**：不支持图片输入的模型会明确提示
  "不会用于视觉截图审核任务"，不假装做了 AI 视觉审核
- `.env` 已在 `.gitignore` 中（`*.env` 规则 + `!.env.example` 放行示例）

### 测试

- 新增 `tests/test_model_config.py`（36 项）：密钥掩码、`.env` 往返、
  清除密钥同时清环境变量、密钥不入库、配置增删改查、非官方地址标记、
  HTTP/回环判定、连接状态四态、状态作废与保留、旧库迁移幂等、
  路由回退、视觉约束、预算守卫、用量统计、价格版本、
  错误分类与重试策略、thinking 模式不传 temperature
- 模型设置页 UI 测试 4 项（含源码级断言密码框）
- 全量 288 + 36 项回归

### 依赖

- **未安装任何新依赖**。复用项目已有的 `openai==1.109.1`。
- **未发起任何真实 API 调用**——阶段 A 只做到配置与连接测试的准备，
  真实调用等用户在网页填写密钥后进行（阶段 B）。

---

## [0.3.0] — V0.3 收尾：品牌主题与案例库浏览器实测

### 新增

- **卫途品牌四主题**（`sciweaver/rendering/brand_themes.py`）
  卫途品牌风、科学杂志风、现代医学风、极简编辑风。全部基于 doocs/md 官方
  `default` 底板 + 官方 CSS 变量 + `customCSS` 组合，不另起渲染引擎。
  - 修复：`customCSS` 原用 `#nice-body` 选择器，该 id 在官方源码与产物中
    均不存在 → 四套主题全部退化成官方默认样式。改为 `.container` 前缀。
  - 修复：`blockSpacing` 官方语义是**倍率**（0.75/0.9/1/1.15/1.35），原传
    `"18px"` 使 `calc(1.5em * 18px)` 非法 → 浏览器丢弃全部块间距声明。
    改为倍率，真实段距由 `customCSS` 的 `margin` 显式控制。
- **品牌主题手机端预览**（`sciweaver/rendering/preview.py`）
  375px 阅读外壳，留白放在外壳而非内容本身（与官方 Web 版一致，
  避免粘贴到公众号时双重缩进）。
- **AI 语义排版与配图规划**（`sciweaver/agents/semantic_layout.py`）
  13 种语义角色识别 → 逐块排版指令 + 配图规划。只给建议不改稿，
  不删参考文献、不改科学结论。
- **视觉 AI 味审核**（`sciweaver/agents/visual_audit.py`）
  10 项检测（大量 Emoji / 彩色卡片 / 渐变 / 不必要边框 / 随机加粗 /
  连续分割线 / 装饰密度 / 信息密度等）+ 排版参数差异比对 +
  审美偏好候选（需用户确认后才进长期库）。
- **排版案例库**（`sciweaver/agents/layout_cases.py`）
  支持导入 HTML / 截图 / 已有 Markdown 案例 / 本人已发布文章 / 公众号链接。
- **浏览器计算样式实测**（`sciweaver/rendering/browser_styles.py` +
  `scripts/probe_styles.py`）
  用 Chromium 的 `getComputedStyle()` 提取**真正生效**的样式，
  替代正则扫描 CSS 声明的推断方式。
- **知识库页「排版案例库」子页**（`app.py`）
  导入 HTML 案例 → 浏览器实测 → 保存 → 查看各视口实测结果。

### 修复

- **排版参数提取的错误推断**（`layout_cases.py`）
  原实现用正则全扫 CSS 声明，把**已被覆盖的官方底板值**当成最终样式：
  - `paragraph_gap` 取到 `--md-block-spacing` 换算值 24px，
    实际生效的是 `.container p { margin: 18px 0 }` → 18px
  - `letter_spacing` 取到全文第一条 `letter-spacing`（来自
    `.mermaid-diagram .nodeLabel p` 的 `unset !important`），
    实际是 `.container p` 的 `0.05em` → 0.8px
  - `heading_levels` 误报"色块"：官方 `h2 { background: #28594B }`
    已被 `.container h2 { background: transparent }` 覆盖，实际透明
  - `quote_style` 误报"圆角"：官方 `border-radius: 6px` 已被
    `.container blockquote { border-radius: 0 }` 覆盖，实际 0
  - 根因：正则 `\s*:\s*(?!transparent|none)` 的**回溯漏洞**——
    `\s*` 可退到零宽，负向前瞻在空格处即通过。
  现改为浏览器实测，结果与浏览器实际显示一致。
- **`extract_from_markdown_case` 导入路径错误**（`layout_cases.py`）
  `from .brand_themes` → `from ..rendering.brand_themes`
  （原路径不存在，Markdown 案例提取直接抛 `ModuleNotFoundError`）。
- **Playwright 路由回调签名处理**（`scripts/probe_styles.py`）
  Playwright 路由回调传 `(route, request)` 两个位置参数，
  原实现写成 `def _route(route, ...)` 导致 `route` 被 `request` 覆盖，
  外部样式拦截时抛 `AttributeError` 并使探针无产出。

### 安全

- **导入 HTML 的安全约束**（`scripts/probe_styles.py`）
  - 浏览器上下文设 `java_script_enabled=False` → 页面 `<script>` 与内联
    事件**不执行**（`page.evaluate` 仍可用，它是调试协议注入）
  - 所有 http/https/ws/wss 请求一律 abort；`file://` 仅允许临时目录内
  - 外部样式未能加载时，提取结果标记为**不完整**，不当作已验证样式
  - API Key 不写入日志、不进 URL、不混入 Prompt

### 测试

- 288 项测试全绿（原 235 + 新增 53）
- 新增 `tests/test_layout_cases.py`（20 项）：官方 CSS 覆盖关系、
  `border:none` 后接 `border-left`、`!important`、样式继承、
  媒体查询多视口、未出现元素不推断、脚本不执行、外部样式标记不完整、
  四套卫途主题实测结果
- 新增知识库页案例库子页 UI 测试（2 项）

### 依赖

- **未安装任何新依赖**。Playwright 复用 WorkBuddy 内置 Python 环境
  （3.13.14）中已有的包，Chromium 1255 二进制本机已缓存，
  通过子进程调用（与既有 doocs/md 渲染桥接调 node 的模式一致）。
- 已删除自研 CSS 层叠解析器（`sciweaver/rendering/css_cascade.py`）——
  浏览器实测才是正解，不自造半吊子 CSS 引擎。

---

## [0.2.0] — 复用 doocs/md 官方渲染管线

- 收敛自研传输机制到 doocs/md 官方 `buildRenderedOutput()`
- 评估 GPT Researcher 官方 SDK 与检索层（**未接入**）

## [0.1.0] — 工程骨架

- HelloAgents + Streamlit + SQLite 基础架构
