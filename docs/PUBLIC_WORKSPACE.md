# 公开工作区与管理员入口

原有 `app.py` 使用本机模型设置和稿件库，只适合在受信任的本机环境运行。不要将它暴露给匿名用户。

## 访客

使用独立工作目录和干净的进程环境。只复制 `sciweaver/` 的 Python 源码和 `public_app.py`，不复制数据库、凭据、日志、历史稿件、静态目录、其他页面或个人设置。安装 requirements.txt 中的依赖后，使用以下命令在本地回环地址启动。

```shell
python -m streamlit run public_app.py --server.address=127.0.0.1 --server.port=8527 --server.enableAgentApi=false --server.enableStaticServing=false --server.enableCORS=true --server.enableXsrfProtection=true --server.fileWatcherType=none --server.disconnectedSessionTTL=45 --client.showErrorDetails=none --browser.gatherUsageStats=false
```

在公网入口提供 HTTPS 和 WebSocket 转发，设置与外部主机相同的 browser.serverAddress 以及对应的 browser.serverPort。不要为该服务配置站长模型密钥。按实际负载设置入口请求频率、并发、消息大小和超时限制。

- 访客无需登录。稿件和密钥由当前 Streamlit 会话持有。离开共用设备前请清空会话。中断连接后会话可能短暂驻留。下载的文件由用户自行保管。
- 排版和编校初筛无需模型。科普创作、AI 排版建议与 AI 复核需要访客提供密钥。密钥经过服务器内存，转发给所选服务商。不要在代理或应用日志里记录请求内容。使用限额密钥并先脱敏。
- 每任务使用独立客户端，固定 OpenAI、DeepSeek 或通义千问的官方端点。每任务最多发起 60 次模型请求，失败也计数。访客模式不使用站长费用账本或美元预算，实际费用以服务商账单为准。文献检索仍访问公共文献服务。
- 访客版沿用现有写作与审核流程。品牌主题使用 Python 渲染，外链图片需在微信编辑器插入。发表定稿提供标题、二维码、署名和预览。

## 管理员

在独立进程启动 `admin_app.py`，使用相同的防护参数，将端口改为 8528 并添加 `--server.baseUrlPath=admin`。管理员进程需额外安装 `PyJWT[crypto]>=2.10.1,<3`。仅向此进程提供下列变量。

- `SCIWEAVER_ACCESS_TEAM` 是 Access 团队短名称。
- `SCIWEAVER_ACCESS_AUD` 是对应 Access 应用的 Audience。
- `SCIWEAVER_ADMIN_FILE` 指向项目外部的私有文件，每行一个邮箱。可在同目录的 publication_credits.txt 写入专属编校署名，格式为每行一个“角色｜姓名”。

Access 应用只覆盖管理路径 /admin 及其子路径。按邮箱精确放行。隧道首先匹配管理路径并强制校验对应应用的 Access 令牌，其余路径送到公开服务。禁止从其他路径或域名直连管理员进程。管理员还会核验签名、签发者、有效期、受众与邮箱，验证失败时拒绝访问。管理员也需自备模型密钥，无法浏览访客稿件。

上线前用未登录窗口检查首页、管理路径及其子路径，并分别测试两名管理员和一名未获准的用户。不要将真实地址或令牌放进仓库。
