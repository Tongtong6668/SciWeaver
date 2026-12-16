# 参与 SciWeaver 开发

## 公开协作

在 [GitHub 项目页](https://github.com/Tongtong6668/SciWeaver) 点击 Fork，克隆自己的副本。将原仓库添加为 upstream，开发前同步主分支。

~~~powershell
git remote add upstream https://github.com/Tongtong6668/SciWeaver.git
git fetch upstream
git switch main
git merge --ff-only upstream/main
~~~

仓库、Issue、PR 和 CI 日志均公开。只用虚构样本，不提交未发布稿件、作者信息、编辑部内部文件、模型密钥或本地数据库。维护者保留的原始工程包含私有历史，禁止推送旧分支、标签或镜像。

## 新协作者上手

在项目根目录执行以下 PowerShell 命令。推荐 Python 3.13。

~~~powershell
py -3.13 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
$env:PYTHONUTF8 = "1"
# 首次安装排版依赖，使用 Node.js 24.15.0
git clone https://github.com/doocs/md.git .vendor/doocs-md
git -C .vendor/doocs-md checkout --detach 29239cdbe9e41e564288b5091e372a51af0c0d00
Push-Location .vendor/doocs-md
npx --yes pnpm@12.29.0 install --frozen-lockfile --ignore-scripts --filter "@md/core..." --filter "@md/shared..." --filter "@md/mcp-server..."
Pop-Location
python scripts/test_offline.py
~~~

安装依赖需要访问包源。离线测试无需配置 .env、模型密钥或运行数据库。脚本禁用 dotenv，清理模型相关环境变量，使用临时数据目录，并限制当前 Python 进程的外部套接字访问。它允许本机回环通信，不能隔离任意子进程。只运行已审查的代码。

离线集排除 network 和 slow。界面预览断言需要 doocs/md。首次安装后，日常回归只需运行 python scripts/test_offline.py。涉及渲染的改动需补做相应专项验证。不要在含生产配置的目录直接运行全套测试。

## 日常流程

1. 在 Issue 中说明目标、验收方式和负责模块。多人同时修改同一文件前先协调。
2. 从最新 main 创建短期分支，例如 feature/research-cache 或 fix/layout-list。使用 git switch main、git pull --ff-only 和 git switch -c 分支名。
3. 小步提交。先执行 git status --short，再按路径 git add。逐项复核 git diff --cached 和 git diff --cached --check。遵守 [AGENTS.md](AGENTS.md) 的数据与科学质量要求。
4. 运行离线测试，记录通过、跳过和未覆盖范围。推送功能分支到自己的 Fork，再向 Tongtong6668/SciWeaver 的 main 发起 PR。截图和日志先脱敏。
5. main 已启用分支保护，常规合并要求至少一名其他开发者审核、offline 检查通过，禁止强推和删除。涉及医学判断、数据迁移或费用的变更由负责人复核。合并后同步 main。

## 自动检查与异常处理

PR、main 推送及手动触发会运行 .github/workflows/offline.yml。工作流在 Windows 下安装依赖并执行同一离线脚本，不需要仓库密钥。如发现误提交的密钥，暂停推送，私下通知负责人，先撤销或轮换，再评估历史清理。不要将密钥复制到 Issue、PR 或聊天记录。
