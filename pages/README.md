# SciWeaver · Cloudflare Pages

此目录与仓库根目录的 Streamlit 版并存。构建时从上级目录读取医学初筛、发表定稿和模型提示词，不能单独复制 pages 目录部署。

## Git 集成

Cloudflare Pages 连接本仓库。生产分支选 pages-cloud，根目录为 pages，构建命令用 npm run build，输出目录 dist，Node.js 24。生产和预览的配置应隔离。仅 dist 内静态资源公开，接口位于 functions/api。不要将仓库根目录、.env 或本机资料作为发布目录。

管理员走 /admin。把下列值保存到 Pages 生产环境的加密 Secret 并重新部署。不要在代码、日志、聊天或仓库变量明文区填写密码。

- ADMIN_EMAILS 为允许的管理邮箱，英文逗号分隔。
- ADMIN_PASSWORD 为独立固定密码，12 至 256 个字符。两个邮箱共用同一个密码，邮箱只起白名单作用。
- SESSION_SECRET 为独立随机密钥，至少 32 个字符，轮换可让所有旧会话失效。
- PUBLICATION_CREDITS 为可选署名，每行使用“角色｜姓名”。

会话 Cookie 有效期 8 小时，退出清除当前浏览器 Cookie。应用只提供实例级频率限制。公开推广前应在域名层增加 /api/login 限速。管理员能导入专属署名，无权查看其他会话。访客通过 /api-settings 管理多套配置。临时配置仅存在当前页面内存中。选择保存到本机后，浏览器通过 Web Crypto 加密密钥，将密文和不可导出的 CryptoKey 保存在本站 IndexedDB 中。配置名称、服务商、模型、末四位、测试状态与调用时间在本机可见。此方式不隔离同一浏览器配置文件的使用者，也无法防止同源脚本使用密钥。测试连接及执行任务时，所选密钥通过同源函数发往白名单服务商。清空会话保留本机配置，共用设备请用临时配置。函数不落库。用户应在导出前复核原始证据、Word 样式及署名。刷新、关闭标签页会清除本次任务。

先在 pages.dev 测试三条路径、管理员与 Word 下载后，再从 Pages 添加 sci.weitu888.top 自定义域名。切换前备份 sci 旧记录，只替换该子域记录。回退需恢复原隧道记录并启动原本机服务。

## 本地验证

在 pages 目录执行 npm ci、npm run build。设置 CHROME_PATH 指向本机 Chromium 可执行文件，执行 npm test。运行 npx wrangler pages dev dist 可检查实际 Pages 路由。不要把真实密码写入测试。

## 迁移范围

浏览器端采用同源 Pyodide 加载既有基础文本校稿与发表定稿规则，无需联网下载第三方脚本。DOCX 仅读取正文和表格中的段落，不保留批注、图片或排版。新增两种轻量配色。暂未移植二维码和 Word 字形检查。创作采用 Europe PMC 的 MED 摘要记录，按 PMID 和标题去重，调用原版计划、证据、大纲、写作、核查和修订提示词。与完整 Python 流程的多库检索、全文提取、规则审核存在差异。任何结果都需人工复核，模型审阅不构成科学验证。
