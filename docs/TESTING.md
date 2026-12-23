# 测试方案与实际记录

### 本地控制台与语音复核

Windows PowerShell 5.1 解析 accept.ps1 无错误。Node 24 前端测试 21 项通过，类型检查及独立 console-dist 构建通过。临时 MySQL、Edge、WSL 定向回归 isolated_web_ps --web-ps-local、test_accept_scope、test_command_model、test_model_analysis 使用控制台产物共 30 项通过，33.61 秒。首次 pytest 退出清理旧 pytest-current 时权限不足，改用独立 basetemp 复测，未修改权限。Edge 浏览器中文离线引擎报告 unavailable，Windows 本地合成中文识别回填通过，无自动提交。五种真实命令均返回 0。持久实例有正在运行的验收会话，未中断或并行启动第二个控制台。真人识别未通过，未调用千问。

### M4.5 持久实例准备（2026-12-23）

普通用户 Windows PowerShell 5.1 执行 deploy/accept.ps1（不加 -Live），前端类型检查与构建通过，Trend 分包仍有体积提示。Docker Desktop 本地锁定 MySQL 8.4、回环 HTTPS、Edge、Ubantu2 非 root 采样与 ps -ef、入口日志唯一关联、本地五轮 SSE、503 和恢复通过。重启发现 Agent 新 run_id 不能重置 last_heartbeat_seq，已从同一 Agent 读取上次序号，直接重跑同一 Python smoke 入口成功。复用原卷、账号、Agent、探针，告警 #3 实际生成的基础预览符合授权，累计预占 0/7。停机缺测与中断的 #2 留存。

后台 pytest 定向运行 test_accept_scope、test_model_analysis、test_command_model 共 28 通过，1 个需独立测试库夹具的用例跳过。已检查 Windows System.Speech 存在 zh-CN。未运行 -Live，未验证本次供应商响应、真实麦克风或在线诊断质量。

### 第 4 次 Web 单题已由作者验收，禁止重放

作者执行 web-ps.ps1 -Live，报告 04 Web match，list_processes，tools_indexed，469 ms，估算 0.0007704 元。累计 4/60 次、0.0030852/1 元，与前 3 次累计相加一致。Edge qwen WSL /usr/bin/ps -ef exit=0 rows=35，1 passed in 26.93s。核对固定合成题“列出所有进程。”、千问工具解析、租约、WSL 执行桥及 Edge 断言后，确认隔离 Web 闭环通过。证据来自作者终端与代码，当前进程只读访问私有账本遭 WinError 5，未独立读取账本行，未改权限、重建或重试。第 1 次 invalid 和第 3 次 mismatch 保留，Essentials 继续暂停。剩余预算不构成授权。以下旧待办以此更正为准。

<a id="mysql125"></a>
## 2026-12-22 隔离 MySQL 退出码 125 排查

修复后在 backend 使用项目 Python 运行 `-B -m pytest -p no:cacheprovider --isolated-mysql --mysql-faults -q -rs --tb=short`，205 项通过（80.56 秒）。另跑新增 tests/test_mysql_fixture.py，7 项通过（11.37 秒）。用无效 tmpfs 选项再次验证新版诊断，输出完整 125 多行错误和排查建议。Windows PowerShell 5.1、PowerShell 7 分别运行 `.\deploy\web-ps.ps1`，各 1 项通过（17.81 秒、16.82 秒）。Edge 模拟模型，真实回环 HTTPS、临时 MySQL 和 WSL Ubuntu ps -ef，退出 0，分别 35、34 行。结束后无本夹具容器残留，未启用 -Live。

Windows、Docker Desktop Linux 引擎 29.7.2、compose.yaml 锁定的 MySQL 8.4 镜像，禁止拉取。原始夹具使用当前测试进程的临时目录、只读目录和文件两处 bind、512 MiB 数据 tmpfs、1 GiB 容器上限以及动态 127.0.0.1 端口。捕获完整 docker run 输出时退出 0，stderr 为空。容器内 mysql 身份可读取两个测试密码文件和初始化 SQL，实际端口仅绑定回环。旧版 Windows PowerShell 5.1 模拟 Web 测试也通过。Docker Desktop 同样在成功运行时输出 hostPathOfVolume 警告，不能据此诊断先前失败。

仅在临时探针中将初始化文件挂到已有目录可触发 125，stderr 包含 error mounting 和 not a directory；另将 tmpfs 容量改为无效值同样触发 125，stderr 包含 data=mode=1777,size=invalid 和 invalid argument。两例均为主动注入。没有取得作者原失败当次的 stderr，历史根因未确定。旧版 subprocess 捕获 stderr 后只抛出 CalledProcessError，pytest 默认摘要只展示命令和返回码，导致诊断信息缺失。

现将三个新生成的测试文件通过 docker exec -i 从内存以 tar 传到独立 1 MiB tmpfs，准备完成后执行锁定镜像原入口。宿主临时文件仍供本机客户端使用。无宿主机挂载，无数据库持久卷。夹具按阶段报告错误和脱敏多行 stderr，SQL 客户端异常隐藏语句。七项专项测试覆盖凭据传输白名单、缺失或空文件、错误分类、脱敏、容器内 tmpfs 及无绑定挂载。测试仅停止本次启动的临时容器。

## 第 3 次业务复核后的 Web 联调

2026-12-22。backend 隔离 MySQL 常规回归 198 通过、7 项故障注入未启用。覆盖危险问句、额外参数、无主机授权的操作员、已有主机授权但无命令角色的观察者、模型等待时撤权、第四名额竞争及中断后不可重入。前端 npm run build 成功，既有趋势图分块超过 500 kB 提示保留，npm test 9 项通过。

Edge desktop 和 390 像素宽度下，模拟模型模式运行回环 HTTPS、临时 MySQL、Agent 领取回传与 WSL Ubuntu 真实命令。另用 tests/isolated_web_ps.py --web-ps-local 验证本地模式拒绝管道、真实执行（35 条、退出 0）、条数追问及模拟延迟能力检测后取消。Edge 实测 zh-CN processLocally 能力 unavailable，未开启麦克风。Windows PowerShell 5.1 System.Speech zh-CN 内存合成「列出所有进程」并以三条固定语法识别成功（单例置信度 0.983），仅可行性测试，未接入 Web，未验证真人口音。真实模型 Web 单题尚待本人操作。

## M4.3 首项 · 2026-12-22

独立审查后补充复验。backend 使用 --isolated-mysql -q -s tests/isolated_ps.py tests/test_fixed_ps.py tests/test_runtime_reads.py tests/test_qwen_trial.py，67 通过，19.26 秒。新版通过 runtime_reader.poll 和 poll_once 领取、回传，HTTP 由测试进程内 ASGI 转接。WSL 默认低权限用户两次实际返回 40 行和 36 行，退出 0，未截断。前者直接使用中文固定意图，后者走合成模型提议和一次性消费。新增旧快照拒绝、重复派发拒绝。未调用真实模型。以下为修正前基线。

获准启动 Docker Desktop 后补跑 0010 隔离回归，191 通过、7 项故障注入未开。新增 0011 后在 backend 执行 `.\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider --isolated-mysql -q -rs --tb=short --mysql-faults`，201 通过，含故障注入，76.79 秒。Windows Agent 测试 81 通过、11 跳过。PowerShell 5.1 和 7 的 Check 均通过。

backend 同命令去掉 --mysql-faults，追加 -s tests/isolated_ps.py，2 通过。合成模型响应、隔离 MySQL、ASGI 进程内请求、WSL Ubuntu UID 1000 实际执行 /usr/bin/ps -ef，退出 0，34 条 PID/PPID，未截断。联调用测试客户端领取及回传，未验证独立长驻 Agent 跨机 HTTPS、Web 页面或真实模型三题。真实复核记录以作者反馈为准，测试账本数字不计入真实用量。

## M4.2 ReviewOne 安全回归

backend 下执行 `.\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider -q tests/test_qwen_trial.py --tb=short`，60 项通过。临时 SQLite 与本地 TLS 验证带序号和无序号响应、请求仅一次、审核与预占同时落盘、并发争抢、失败保护、拒绝错误账本及敏感信息不落盘。Windows PowerShell 5.1 和 PowerShell 7 的 ParseFile 均为零错误，Check 均退出 0，未发送 HTTP。本人第二次真实调用待验证。

同环境加 --isolated-mysql 运行后端全套，135 通过，63 项在临时 MySQL 初始化时报错。dockerDesktopLinuxEngine 管道不存在，Docker Desktop 状态不可用。未启动原服务或连接原库。专项测试独立于 MySQL，全套回归待引擎可用后补跑。

## M4.2 千问首条 invalid 复验

详见[真实反馈、离线对照与独立审查](reviews/M4.2-qwen.md)。backend 下运行 `.\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider --isolated-mysql -q -rs --tb=short`，174 通过、7 项故障注入未启用，38.42 秒。两个 PowerShell 版本对新域名 Check 通过。未调用真实模型，未读取或修改原账本。

## M3.2 · 2026-12-20

[真实容器与浏览器验证、命令及独立审查](reviews/M3.2.md)。后端 71 通过 7 跳过、迁移和容器联调各 1 通过，Windows Agent 54 通过 6 跳过、WSL2 60 通过，前端 5 通过且构建成功。实机文件权限部署未测。

<a id="linux-l1"></a>

## M1.1 · 2026-12-16 · Linux 独立采样

环境命令包括 `git status --short --branch`、`uv python list --only-installed`、`Get-PSDrive -PSProvider FileSystem`、`Get-NetTCPConnection -State Listen`、`docker context show`、`docker version`、`docker info`、`docker ps -a`、`docker compose ls -a`、`docker network ls`、`docker volume ls`、`wsl.exe --list --verbose`。只比较所需元数据，未启停旧服务。见 [新旧环境对照](DEPLOYMENT.md)。

| 环境与来源 | 实测结论 | 边界 |
| --- | --- | --- |
| Ubantu2 / WSL2，`python3 -I -B experiments/l1_linux.py --count 4 --interval 2` | UTC 14:31:01～14:31:07，CPU 首点为空，随后约 0.025%、0.125%、0.050%。首点负载约 0.015 / 0.051 / 0.067，可用内存 6,647,394,304 B，Cached 2,241,540,096 B，根盘总量 1,081,101,176,832 B，已用 7,920,971,776 B | 与 /proc、free -b、df -B1 /、ip -s link 在相邻时刻核对。CPU 按首个差分 1/4000 × 100 复算。eth5 接收计数 61,595,804 B 不变，首点 warmup，随后为有效零 |
| WSL2 回环对照 | 进程仅向自己绑定的 127.0.0.1 临时 UDP 端口发送一个 11 字节载荷并收回。最初断言 lo 增长失败。检查各接口后发现实际增量在 loopback0，再测从 53 到 106 B，间隔 1.000491 秒，约 52.97 B/s | 包装开销与接口口径影响计数，不能用载荷长度代替计数器差值。未向其他主机发测试流量 |
| 独立 Ubuntu 虚拟机，作者在 Windows PowerShell 5.1 交互登录并提供截图 | SSH 标准输入运行同一脚本，UTC 14:33:10～14:33:14，3 次采样，CPU 首次为空，随后约 28.90% 与 1.26%；首点负载约 0.010 / 0.115 / 0.238，根分区用量约 47.30%。ens33 接收增长 358 B，2.00228 秒约 178.80 B/s | 非交互 SSH 身份被拒，后由作者交互执行。截图可确认采样，未保存虚拟机原始 JSON。首次 docker ps 格式字符串经旧版 PowerShell 转发丢失引号，虚拟机容器清单待核；已提供独立的无空格格式命令 |
| `archive_disk.py --source-id lab-wsl --scope wsl2` | 本地独立磁盘归档实收 4/4，无空槽与无效点，读回和 Get-FileHash 核对 SHA-256 通过 | 只保存 WSL 这次短窗口，未启动常驻采集、备份和过期清理，不能作为预测研究样本量证明 |
| `python -I -B -m unittest discover -s experiments -v` | 3 个测试通过，覆盖 CPU、网络首次、零、缺失、计数重置、无效间隔、归档缺口与乱序 | 缺失与重置使用明确的测试输入，未人为重置真实网卡 |

## M1.2 · 2026-12-16 · 工程和集成

| 验收项 | 实际操作与证据 |
| --- | --- |
| Git | `git init -b main` 通过。`git check-ignore -v` 核对 .env、私钥、密码、采样、虚拟环境及 node_modules。无远程、无暂存、无提交、无推送 |
| 锁与复装 | 两个 Python 项目分别 `uv lock`、`uv sync --locked`、`uv lock --check` 通过。CPython 3.12.13，uv 0.10.10。使用项目私有 Node 24.24.0、npm 11.21.3。另在新目录执行后端 `uv sync --locked --offline` 和前端 `npm ci --offline --ignore-scripts --no-fund --no-audit`，测试与构建通过。复装使用已有缓存，未在另一台空机器重测 |
| 容器 | `docker compose config --quiet` 通过。`docker compose up --pull never --wait --wait-timeout 100 mysql` 首次检查报错，挂载的 cnf 权限过宽导致 MySQL 忽略配置。改为 umask 077 私有副本后仅重建本次新建的 smartops-dev-mysql-1，保留项目数据卷，`docker compose ps` 为 healthy |
| 数据库 | 运行账号核对 MySQL 8.4.9、smartops_dev、时区 +00:00、实例标识。空卷仅有 dev_identity。迁移前通过 TestClient 观察 live 200、ready 503。`uv run --locked alembic upgrade head` 成功，`alembic current` 确认 0001_archives，重复升级无新增变化。实际查询归档表和版本表成功，应用账号仅拥有本库 SELECT。未回退或清空数据库 |
| 后端 | FastAPI 0.168.1，SQLAlchemy 2.0.59，Alembic 1.20.1。`uv --directory backend run --locked pytest -q` 7 通过。初版 TestClient 的 HTTPX 弃用警告改由 ASGITransport 直测解决，重跑无该警告 |
| Agent | WSL 系统无 3.12，`uv pip install --target .local/uv-linux --python-platform x86_64-unknown-linux-gnu --python 3.12 uv==0.10.10`，WSL 项目私有目录执行 `uv python install --no-bin 3.12.13`。`uv run --locked pytest -q` Linux 3 通过，Windows 2 通过、1 项 Linux 专属测试跳过。Linux `python -m smartops_agent --check` 返回 ready 和四项 available。未在独立虚拟机安装 Agent |
| 前端 | Vue 3.5.47、Vite 8.4.4。Vue Test Utils 两个候选版本间接依赖在 npm audit 中分别出现 5 项、4 项中等级告警。使用 Vue 自带挂载能力后 `npm audit` 报 0 项。`npm test` 2 通过，`npm run build` 类型检查及生产构建通过 |
| HTTPS 与浏览器 | `uv --directory backend run --locked python ../deploy/check_tls.py` 通过。18000 与 15173 分别拒绝不可信 CA 和错误名称，可信 CA 下 live 和 ready 共 4 个 200。`npm run test:e2e` 通过 2 项，Edge 桌面 1280 和窄屏 390 均能重查并产生第二行记录，无横向溢出。测试进程使用指定公钥例外，真实 TLS 信任链由独立脚本验证。未修改系统信任 |

**文档复核**　16 个 Markdown 文件、78 处相对链接、15 个代码块、2 个 JSON 样例、8 段 PowerShell 语法、16 组需求和 9 个阶段通过检查。独立 shell 再次确认系统 Node 仍为 25.0.0。

**M1.2 结束时未测**　真实跨主机 Agent HTTPS 上报、连续 30 分钟采样、身份和权限、归档恢复与清理、调度、业务性能及安全评估。M1.2 没有登录、资产、指标上报或远程执行接口。操作步骤见 [L1/L2](LABS.md)。

## M0 · 2026-12-16 · Windows / PowerShell 7.7.0

工作目录为项目根。检查只针对本地环境和公开资料，未连接业务目标。命令按用途归并，参数中的格式化和隐私过滤部分简写，完整环境结论见 [盘点](DEPLOYMENT.md)。

| 检查 | 实际命令或方法 | 结果 |
| --- | --- | --- |
| 初始目录 | `Get-Location`、`Get-ChildItem -Force`、`Test-Path -LiteralPath`、`Measure-Object` | 初始目录为空，README、AGENTS 和既有设计文档均不存在 |
| Git | `git --version`、`git status --short --branch`、`git rev-parse --show-toplevel` | Git 可用。后两条失败，当前目录不属于仓库，无分支与差异可报告 |
| 运行时 | `python --version`、`py -0p`、`uv --version`、`uv python list --only-installed`、`uv python find 3.12 --offline`、`node --version`、`npm --version`、`pnpm --version`、`mysql --version` | 版本可读取。隔离 Python 检查使用 importlib.util.find_spec，未找到 psutil |
| Docker CLI | `docker context show`、`docker context ls`、`docker compose version` | 成功，当前 desktop-linux，Compose v5.4.0 |
| 引擎与容器 | `docker version --format`、`docker ps -a --format`、`docker compose ls -a`、`docker desktop status` | 失败，Linux 引擎命名管道不存在，Desktop 无法返回状态。容器清单未验证，未尝试启动或切换上下文 |
| 既有实验与端口 | `wsl.exe --list --verbose`、`Get-Service`、`Get-NetTCPConnection -State Listen`、`Get-Process`、对限定目录执行 `Get-ChildItem -Depth 3` | WSL 均停止。3306 和 3001 正被占用，未发现可确认实验服务的配置。仅检查路径和进程名，未读服务密钥 |
| L0 | 读取 [实验手册](LABS.md) 首个 PowerShell 代码块，以 `uv python find 3.12 --offline` 定位解释器，使用 `-I -B -` 从标准输入执行 | 通过，退出码 0。UTC 13:51:57 本机当前卷使用率 84.32%，当次总量减已用与可用差额为 0 B。两种周期的理论行数为 403,200 与 1,209,600，三倍关系断言通过。未保存真实主机标识或凭证 |
| 文档自检 | PowerShell 调用离线 Python 3.12，以 pathlib、re、json、ast 检查文件和示例，用 ScriptBlock.Create 解析两个 PowerShell 片段 | 通过。16 个 UTF-8 Markdown 文件、56 处本地链接、45 个不同外部 URL 的格式、表格列数、6 个代码围栏、2 个 JSON 示例及批次号一致性、16 组需求、9 个阶段、6 个参考产品。L1 的 Python 仅语法检查，未运行。未自动验证全部外链可达性或渲染 Mermaid |

**没有运行**　Linux L1、Agent、API、数据库迁移、前端构建、Pytest、Vitest、Playwright、容器联调、性能和安全实测、模型调用、训练和预测。M0 没有这些产品实现。未验证本机实验容器是否存在。网页调研核对的是公开资料，非六个产品的实测比较。

## 后续测试设计

- 单元测试固定时钟、时区和已标记输入，覆盖差分重置、零值、边界、缺失、时间漂移、状态转换和参数限制。负例与成功路径都须验证。模拟数据仅进入测试。
- 计划在隔离环境进行集成测试，使用 MySQL 8.4，验证空库迁移、事务失败、并发重传、凭证轮换、列表与聚合越权、审计脱敏。以 EXPLAIN、行数、索引大小、吞吐、延迟分位数和资源占用记录测量条件。
- 前端单测覆盖格式化、缺口呈现、请求竞态和权限状态。Playwright 覆盖登录、资产、最新点、历史、离线、恢复、退出。手验常用桌面宽度、小屏和深浅主题。
- 可靠性与安全用例限定在授权沙箱。模拟依赖超时、恢复、重复任务、权限变更、恶意日志、越界地址、非法路径和指纹变化，断言拒绝且无越权副作用。模型不可用时验证监控和通知持续工作。
- 发布前在独立环境验证全新安装、升级失败、恢复备份、CI 冻结安装、依赖与许可检查。不得对已有实验环境执行破坏性演练。

## M5 研究验收协议

1. 记录数据来源、授权、时间段、时区、粒度、快照摘要、设备范围、缺失率、扩容和清理事件。真实与明确标记的实验序列分开报告。原始日志、真实地址、私有数据不入 Git。
2. 按时间先后划分训练、验证、测试，暂定 60% / 20% / 20%，根据样本跨度在实验前确定并冻结分界。训练标签不能跨越切分点。插补、缩放和异常阈值拟合只使用当时可见历史。验证集调参，锁定配置后在保留测试集按相同滚动起点和预测时域比较，不能随机打散。
3. 统一比较末值、移动平均、线性趋势及入选候选方法。保留 ARIMA、LSTM 等候选，记录纳入或排除依据，见 [D18](DECISIONS.md)。记录版本、随机种子、硬件、训练与推理耗时、样本数。误差 e 为预测减真实值，MAE = mean(abs(e))，RMSE = sqrt(mean(e²))。按主机、指标、单位和预测时域分列，报告区间覆盖或无法量化的不确定性。
4. 异常检测先用仅包含过去样本的滚动中位数与绝对偏差作为基线。固定窗口、冷却、阈值、越线事件定义及匹配容差。统计提前量、误报、漏报和有效事件数。无正样本时召回率不可用。没有足够证据时保留局限性，不写虚构效果。

后续每次追加日期、环境、版本、范围、命令、预期、实测、失败、未测、复现步骤与遗留问题。

## M1.3 · 2026-12-16 至 17 · 最小监控链路

[命令、图、证据与截图](M1.3-REPORT.md) · [复现](LABS.md)。时间均为 UTC。使用项目 MySQL，未停服或改用其他库。

| 层次 | 实际操作与结果 |
| --- | --- |
| M1.2 前置复核 | CPython 3.12.13、Node 24.24.0、npm 11.21.3。核对两项目 uv.lock、sync --locked --check、npm ls 与锁文件。后端 7，通过 Linux Agent 3、Windows 2 另跳 1、L1 3、Vitest 2、Playwright 2。类型及生产构建通过。旧 API 与 Vite 各自 live、ready 均 200，TLS 信任和名称负例各 2 个。Git main 无提交与远程，本地保留 56 文件快照 |
| 依赖与迁移 | 起初拉取依赖遇到 DNS/TLS 错误，恢复连接后实际生成后端、Agent 和前端锁文件。新增 Argon2、HTTPX 和前端路由、状态、图表与组件。npm audit 0 项，非整体安全结论。原 M1.2 的 0001_archives 通过校验后增量升级，alembic current 为 0002_monitor (head)。SHOW GRANTS 权限与报告一致，容器 healthy。未在任意旧库迁移，未执行降级或新卷重建 |
| 后端单元和事务 | Pytest 共 14 通过。7 项健康、实例与安全错误，7 项 ASGI + 真 MySQL 事务验证。SMARTOPS_MYSQL_TEST=1 使用隔离库迁移账号外事务与 SAVEPOINT，合成数据最终回滚。登录、退出、CSRF、空闲过期、重签、单次核销、授权观察者范围、Cookie 和 Agent 身份隔离、撤销、无效令牌、非法百分比、重复设备、伪造主机、超大请求、重复与冲突、过时补传、乱序心跳、时差、过大窗口均符合预期。普通接口和捕获日志未发现测试设备令牌。模拟设备写入异常返回 503，无 received_at，主表回滚 |
| Linux 与单元测试 | L1 unittest 3 通过。Linux Agent Pytest 9 通过，Windows 5 通过、4 项 Linux 专属跳过。真实 Linux 采样结合确定性计数器测试。MockTransport 验证队列上限、原载荷 3 次退避、401 停发和发前保存序号。未人为重置网卡或切断 MySQL |
| 前端 | Vitest 3 通过，包含缺口与真实零值。类型检查早期不完整夹具引起 TS2352，修正后 vue-tsc 与 Vite 8.4.4 生产构建通过。Trend 分块 509.23 kB，gzip 171.66 kB，仍有体积警告。直接用 Node 载入 Vite 扩展配置时省略扩展名导致解析失败，补齐 .ts 后实测临时 Vite 代理 ready 200，匿名 session 与 hosts 均 401 |
| HTTPS 和浏览器 | 真实 Windows 临时回环 62666、53139 的 live 与 ready 全为 200，分别拒绝不可信根和错误名称。Playwright 3 项通过，Edge 1280 与 390 宽度验证健康检查，另测真实登录、概览、主机详情、实时图、刷新后有库中历史、窄屏和退出。生产构建由独立测试服务同源提供。浏览器限定叶公钥，证书链负例用 Python SSL 单测连接。原 18000、15173 仍跑旧版，迁移后两者 live 200、ready 503，未擅自重启 |
| 独立 VM | 本地 --pack-only 验证 5104 个路径，WSL2 验证解包，远端脚本通过 sh -n 与内嵌 Python 编译。未建立隧道或传输文件；没有 VM 的 TLS、上报或磁盘归档通过证据。M1.1 截图只证明只读采样 |

### WSL2 真实运行，使用 smartops_app

1. 辅助登录初次因重复打开 HTTPX Client 失败，改为 closing 释放。15 秒周期、660 秒运行中前 4 批写入因追加表 FOR UPDATE 权限不足返回 503，未返回写入成功。修正为绑定行排他锁与追加表 FOR SHARE。重新载入临时测试实例时短时拒绝连接，重试恢复。11:36:24.508781～11:46:09.535079 共 40 批入库。该次保留失败记录。
2. 11:46:10.150592 第 44 次心跳，11:46:56.950253 读回 offline 与 stale。保留原身份恢复 64 秒，seq 45～49、5 批。11:47:18 验证 online 与 fresh。批次 e60dacc1… 在 SQL 与授权 GET 中读数一致。
3. 从旧批 d3f698da… 的查询模型重构上报仍为 409，排序前后与库内原摘要均不符，原载荷未留存，不能断言根因。改按设备键排序规范摘要，另以真实原始批次 5b101e47… 验证首次 201、原样与倒序重复 200 且接收时间不变、改 load_1 得 409、加 host_id 得 422。随后另运行 90 秒、6 批，seq 至 55。此时 52 个唯一批次、364 个设备。两个根盘段 45、7 点，SHA-256 复核通过，重跑登记 (0, 0)。段内分别识别约 3、1 个空槽，第一段记录 resume，段间覆盖未知。
4. 索引检查采用 queries.RANGE_SQL，以主机和实际两分钟区间 EXPLAIN。31 点时 type=range，key=ix_host_time，rows=8，Using index condition。另一窗口估算 5 行。小样本只证明该计划选择，不能得出吞吐量或优化倍数。

### 修复后再测与收尾

- 重新使用 WSL2 原状态运行 630 秒，seq 56～97。42 次快照 POST 均 201，11:58:14.550090～12:08:29.565049，首尾相距 615.014959 秒，最大间隔 15.001441 秒。运行结束后再查 offline / stale。独立 VM 与 30 分钟目标仍未验收。
- 末次登记 (42, 1)，再跑 (0, 0)。总计 94 条快照、94 个不同批次、658 条设备、待登记数 0。三段分别 45、7、42 点，共 33,649 字节磁盘 JSONL。逐段核对数据库 SHA-256、清单计数与实际行数均一致，末段无段内缺口。所有段 scope=wsl2，无独立 VM 数据。
- 再次运行 alembic upgrade head 无新变更，current 仍为 0002_monitor。Docker 专属库健康。旧 API 和 Vite 未重启。两次临时测试入口均已退出。以新版 tests.live_lab 重新启动单一临时回环实例验证新就绪检查、两次 TLS 预期拒绝、登录和 overview（1 主机，1 离线），正常退出后复查启用的临时管理员数 0，未撤销的临时会话数 0。测试用 WSL2 Agent 已结束，原绑定和私有状态保留供复验。
- 未使用系统级证书例外、未做真实停库、未运行模型、未开启持续采样。后续实机验证按 [部署手册](DEPLOYMENT.md) 进行。

## M1.3 · 2026-12-18 · 独立 Ubuntu 实机续测

本节更新前一日的未测项，原有失败与 WSL2 结果不变。

- 原项目进程核对通过后已按授权切换。跨日复查 Docker Desktop 停止、专属库不可用、SSH 超时。新版入口在数据库不可用期间两个 live 均为 200，两个 ready 均为 503。作者手动启动 Docker Desktop 和 VMware Ubuntu。核验容器、镜像摘要、所属项目、原卷及回环端口后，仅执行 container start。容器 healthy，数据库仍为 0002_monitor。两个入口共 4 次 HTTP 200、4 次 TLS 预期拒绝。未重建数据卷、迁移或切换任何其他服务。
- 目标网卡匹配 VMware NAT 租约。SSH 启动初期出现连接关闭，随后严格验证主机指纹，BatchMode 被拒。作者在 Windows OpenSSH 窗口完成交互认证。复用原有 5104 项离线包，校验 Agent 文件、公开 CA、路径及链接。不需要额外启动 WSL。VM 端确认 Ubuntu 与非 WSL 内核、SSH 私有套接字、127.0.0.1:18443、CA 文件校验成功。错误信任根及 wrong.invalid 均被拒绝，可信 CA 与 IP SAN 下 ready 200，Linux 自检 ready。
- 后端原有 14 项与新增 SSH 目标约束、离线包和转发配置测试 7 项，SMARTOPS_MYSQL_TEST=1 合计 21 项通过。L1 unittest 3 项通过。两个 uv 项目的锁与开发环境无差异。Agent 正式源码未变更，独立 VM 使用上次锁定依赖和同一源文件直接运行，未在客户机安装 Pytest。
- 前端 Vitest 3 项、vue-tsc 与生产构建通过。Trend 509.23 kB 的体积警告保留。Edge 在 15173 实测，健康页 1280、390 及独立 VM 在线测试共 3 项通过。验证从 WSL2 切到 Ubuntu-VM、重载后同批次存在、ens33、三项资源百分比一致、真实下一轮出现更新采样、窄屏与退出。截图见 [报告](M1.3-REPORT.md)。

### VM 运行与收尾证据

| 项目 | 2026-12-18 UTC 的结果 |
| --- | --- |
| 运行 | 注册 11:42:17.377174，配置 660 秒，15 秒一次。SSH 完成状态 0。44 个唯一批次、220 条设备明细、44 条成功的 snapshot.insert 审计。末次心跳序号 44，last_seen_at 为 11:53:04.295118。注册、绑定和主机创建按主机审计。统计依据为服务端已提交记录，未保存每次 SSH 控制台输出 |
| 覆盖 | 首点 11:42:17.493561，末点 11:53:02.588067。两端相隔 645.094506 秒，44 点之间有 43 个间隔。最大间隔 15.009837 秒。仅第一点 CPU、网卡速率 warmup。所有时间戳中 received_at 减 sampled_at 为 12.747～83.351 ms，含双方时差，不能视为 RTT |
| 授权查询 | 浏览器在线复验通过。整窗 GET 200 返回 44 个点。逐个确认批次、双时间、CPU、内存与 SQL 一致。EXPLAIN 为 range、ix_host_time、rows=44、Using index condition。数据量很小 |
| 归档 | 以真实首点时间记录 lab_start 事件。drain 返回 (44, 1)，第二次 (0, 0)。磁盘 JSONL 15,663 字节，scope=vm、mount=/，无缺口、不可用或容量变更。`uv --directory backend run --locked --offline python -m tests.verify_vm` 逐行核对数据库设备值、质量、时间、批次、文件系统身份、SHA-256 和数据库清单。WSL2 的 94 点仍为另 3 段，待登记 0 |
| 停采 | 11:54:00 再查得 offline / stale。另用短时测试身份执行 SMARTOPS_VM_PHASE=offline 的 Playwright 断言，通过。显示“数据已陈旧”，未将旧点显示为实时。保留截图和历史 |
| 最小权限收尾 | 限时 SSH 已退出，第一次测试账号已自动停用。离线验证后核对绑定所属、注册窗口和首批前缀，仅撤销本次 VM 令牌，HTTP 204。当前绑定为空，主机返回 unknown，GET 历史仍有 44 点。再停用离线验证账号。启用的测试管理员、未撤销的测试会话、该 VM 的有效凭证均为 0。原 WSL2 绑定未改动。没有再次登录删除远端临时目录或检查退出后的 ss |
 
结果满足本期授权范围。未开启常驻采集、未做无隧道直连或跨机 30 分钟测试。

## 2026-12-18 · M1.3 交付后独立复核

**范围**　Windows PowerShell 7.7.0、已有项目 Python 虚拟环境、已运行的 Ubantu2 和项目 MySQL 8.4.9。未启动新采集，未复用设备身份，未变更数据库或服务。以下是审查执行记录，作者的学习实验单独验收。与较早的同数量测试范围不同，不合并计数。

| 检查 | 实际命令或方法 | 实际结果及边界 |
| --- | --- | --- |
| VM 来源对账 | Windows 的 backend 目录运行 `.venv/Scripts/python.exe -B -m tests.verify_vm` | 通过。44 个唯一批次，根盘文件 15,663 字节，逐行时间、设备、质量、来源和 SHA-256 一致。不可用及容量变化均为 0，首尾差 645.094506 秒，最大间隔 15.009837 秒。660 秒为历史运行配置 |
| 数据库现状 | 项目根目录 `backend/.venv/Scripts/python.exe -B -` 读取内存检查脚本。使用 app_engine 和 verify_instance 校验实例后只做 SELECT，按 scope 统计不同快照、批次与关联设备 | smartops_dev，版本 0002_monitor。VM 44 / 44 / 220，WSL2 94 / 94 / 658。VM 成功插入审计 44，撤销审计 1，未撤销的 VM 设备凭证 0。未见接收时间晚于或等于对应撤销时间的记录。该查询不能证明并发安全 |
| 约束与关联 | 只读查询 information_schema.statistics，按快照对 archive_queue 做左连接 | uq_agent_batch 的 non_unique 为 0，列顺序为 agent_id、batch_id。VM 44 个、WSL2 94 个不同快照分别关联 44、94 个不同待办条目，并已登记到 1、3 个归档段。未发起并发写 |
| 归档现状 | 同上，读取 research_archives 和本机对应目录。逐段比对数据库清单与 JSON、SHA-256、received、唯一批次数，以及按 sampled_at 与待办 ID 排序的批次列表 | VM 1 段 44 点。WSL2 3 段分别 45、7、42 点，前两段各有一个已记录的段内缺口区间。四段均一致。未登记待办 0，带可读 Agent 来源清单且未登记的目录 0。未演练恢复 |
| 后端只选两份测试 | Windows 的 backend 目录运行 `.venv/Scripts/python.exe -B -m pytest -q -p no:cacheprovider tests/test_health.py tests/test_vm_session.py` | 14 通过，覆盖健康检查和 VM 辅助脚本等。没有重跑依赖写库的 test_monitor.py |
| Linux Agent | Windows 项目根目录运行 `wsl.exe -d Ubantu2 --exec sh -c 'cd agent && ../.local/agent-linux/bin/python -B -m pytest -p no:cacheprovider tests/test_transport.py -q'` | 3 通过。顺序容量、模拟 401、模拟 503 原载荷退避与发前序号保存。未覆盖真实断库 |
| 双线程队列 | [实际复现脚本和输出](reviews/M1.3.md) 使用事件控制已满与取出顺序 | 复现缺陷。已消费 0，剩 19，缺 1。不是持续压力测试 |
| 退出结果 | 同一脚本，合成 1 批，内存 HTTP 全部 503。短时 0.5 秒先观察退出，再用 8.5 秒覆盖完整重试 | 前者 1 次快照请求，后者 4 次且重试耗尽，均未确认，队列空，run 返回 0。未断开真实 MySQL |

`-B` 抑制字节码写入，`-m` 运行模块，`-q` 精简测试输出，`-p no:cacheprovider` 不生成 pytest 缓存。`wsl.exe -d` 指定发行版，`--exec sh -c` 在其内切换到 agent 目录运行命令。测试可能使用临时目录。若校验失败先检查工作目录、解释器、实例标识与归档路径，保留差异和原始材料，不能通过重建库或覆盖文件取得通过。

**未执行**　多连接并发、在途撤销、真实中断重连与原批恢复、持续溢出压力、归档破坏与恢复、30 分钟跨机验收。此次仅更新文档并审查，未重新构建前端或运行浏览器、完整回归、性能及安全测试。详见 [待办](TASKS.md)。

### 文档及 Git 复核

Windows 项目根目录检查 `git status --short --branch`、`git diff --stat`、`git diff --cached --stat`、`git diff --check`、`git diff --cached --check`、`git ls-files --cached --others --exclude-standard -z`、`git remote` 与 `git tag --list`。检查前后均为 main 无提交、无远程、无标签、暂存 0。候选文件从 88 个增至 89 个，新增独立审查。普通和暂存差异为空，不能覆盖未跟踪文件。

- 另对 Git 候选文件执行只读路径与内容检查。比对 4 项本机秘密值，仅输出匹配位置或统计，检查私钥头、常见凭证格式、明文连接地址、私网 IP 与个人主目录。部署与学习文档中原有的三处固定私网地址已改为运行时查询。复查未命中上述规则。`git check-ignore` 验证 11 个敏感或生成路径示例均被忽略。有限规则无法替代提交前人工检查。
- 检查 19 份 Markdown 的本地链接、代码块、旧定位用词和规划编号。224 个本地引用均可定位，其中 6 个截图只在本机可见。16 项需求、M0～M8 和 12 个专项学习主题均保留。初次英文子串检查误匹配 CSS 的 font-synthesis，改用独立单词匹配后通过，未修改样式。未逐条检查外部网络链接。
- 教学命令在 PowerShell 7.7.0 复核，返回两个分组，计数合计 3。作者尚未反馈，不计作学习通过。

## 完整需求评审稿 01 · 历史文档与阅读器验证

以下计数及结果仅对应初稿，链接指向的快照现已更新。修订版检查见下节。

本次只验证 [需求源文档](PRD.md) 及其两份导出物。Windows 项目根目录用 PowerShell 运行本地 Python 和 Node 24 的一次性检查。未启动业务服务、未连接主机或模型，未执行产品验收。503 诊断和页面中的三种响应均为教学示例。

- 用 pypdf 读取 [PDF](../output/pdf/SmartOps-AI-Product-Requirements.pdf)，与 Markdown 和 [离线版](../output/SmartOps-AI-Requirements.html) 逐章核对。三者均有 40 章，81 条功能规则、48 个模块场景、7 个跨模块场景、8 个待决项和 13 个工具名均在对应章节。去除排版空白和外链箭头后，逐页比对的 1,011 个表格单元格均匹配。
- 检查 PDF 的 244 处内部跳转目标均存在，目录指向全部 16 个模块，两个导出版本均保留 11 个官网地址。用 Poppler 渲染页面，检查中文、表格、图和页脚。未做纸张打印测试。
- 用 Playwright 驱动 Edge 在 1360×936 和 390×844 视口检查全部章节，未见横向溢出、脚本异常或阅读时的外部请求。搜索 `F10-3` 到第 15 页、目录和键盘翻页、三种示例切换与跳转通过。[桌面截图](../output/previews/requirements-desktop.png) 与 [移动宽度截图](../output/previews/requirements-mobile.png) 均来自文档阅读器。移动宽度只模拟视口，未测真机及其他浏览器。

## 评审修订稿 02 · 定向修订与文档验证

本轮只处理 [主稿](PRD.md)、[近期规划](PLAN.md) 和配套文档。仓库没有常驻快照生成脚本。复用上轮会话保留的临时排版流程，按修订稿同步文字、图注、导航和演示分支。未添加构建工具。仅凭仓库内容无法一键复现本轮导出。

| 范围 | 方法与结果 |
| --- | --- |
| [主稿 PDF](../output/pdf/SmartOps-AI-Product-Requirements.pdf)、[离线阅读器](../output/SmartOps-AI-Requirements.html) | Windows 项目根目录用本地 Python、ReportLab 和 pypdf 导出与读取。40 章、40 页、40 个书签。目录 16 个模块与正文页码一致，288 个 PDF 内部跳转均有目标，11 个官网地址在两个导出物均保留。只核对地址，未联网复查可用性 |
| 正文与表格 | 核对 81 条 F、58 条 A、7 条 E、8 条 B、8 条 T 和 14 个只读工具名的唯一性及所在页。忽略空白和链接图标，主稿 1,051 个表格单元格与 PDF、HTML 对应页一致。[近期规划 PDF](../output/pdf/SmartOps-AI-Development-Plan.pdf) 8 页，203 个表格单元格一致。上一轮初检的表格缺列已修正。用 pdfinfo 和 pdftoppm 检查页数与排版 |
| 离线阅读 | Playwright 驱动 Edge，通过本地文件打开。1360×936 和 390×844 两种视口逐章检查，无页面横向溢出或脚本错误。初测沿用旧断言，预期 F10-3 仅一页而失败。新阶段表也引用该编号。核对实际目标后复测，F10-3 命中第 15、39 页，A08-5 命中第 13、39 页。目录跳转、键盘翻页及三种示例切换通过。监听未见页面发起外部请求。[桌面截图](../output/previews/requirements-desktop.png) 和 [小屏截图](../output/previews/requirements-mobile.png) 只展示阅读器 |
| 算例与边界 | 静态复算整 31 天在 5、15、30、60 分钟下分别为 8928、2976、1488、744 桶。按建议值复算 A09-4 的截止与迟到边界。A10-5 的 4 种工具各一次加一次有效空结果重试共 5 次。6 次申请、30 秒活动和 60 秒远程等均为待验证配置。核对只读六态和示例 JSON 的语法。没有执行告警、队列、日志或模型逻辑 |

[意见处置与文件索引](reviews/PRD-02.md) 记录条款差异。T1～T8 是未来验收设计。未改代码、未启动服务、未连接主机或调用模型，未跑业务测试或构建。A05-4 真实请求关联、A08-5 越权、A10-5 真实模型或隔离工具计时、E07 恢复演练均未运行。未验证实际性能、费用、诊断质量、移动真机或打印。此次复核不改变阶段状态。

## 2026-12-19 · M1.3 第 1 课材料核对

- 在 Windows 项目根目录，从 [实验手册](LABS.md#replay-lab) 提取并核对单行分组命令。用 Windows PowerShell 5.1 与 PowerShell 7.7.0 的 `-NoProfile -NonInteractive` 模式各执行一次，均得到两组，组内计数合计 3。只检查本地示例，作者进度另记。
- 逐处核对采样、重试、接收、联合唯一键和两个已有测试的源码入口。用本地 Python 检查 Markdown 相对路径、所改文档的锚点与源码行号、五级状态及记录取值，均通过。
- 未启动服务、连接主机或数据库，未执行构建、业务测试或故障演练。分组实验无法验证数据库写入、并发幂等或断联恢复，M1.3 整体验收仍待完成。

<a id="queue-regression"></a>

## 2026-12-19 · M1.3 队列竞争专项回归

Windows PowerShell 在项目根目录执行。使用已有 Windows 与运行中 Ubantu2 的项目 Python 3.12.13，未安装依赖。以下命令仅运行 Agent 测试，`-B` 和 `-p no:cacheprovider` 关闭字节码与 Pytest 缓存，`-q` 简报，`-rs` 列跳过原因。Linux 文件锁用例使用临时文件，HTTP 用内存模拟。若路径失效先检查工作目录、已有虚拟环境和 WSL 状态。

```powershell
wsl.exe -d Ubantu2 --exec sh -c 'cd agent && ../.local/agent-linux/bin/python -B -m pytest -p no:cacheprovider -q'
Push-Location agent
try { & .\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider -q -rs } finally { Pop-Location }
```

| 检查 | 实际观察 |
| --- | --- |
| 修复前 | Linux 原有 9 项通过。按 [历史复现](reviews/M1.3.md) 的队列部分控制线程先后，取走 0 后只剩 19，缺 1。另加的慢发送用例在旧版缺少溢出计数时失败 |
| [队列测试](../agent/tests/test_pending.py) | 追加 100 批保留最后 20 批。验证空队列等待与唤醒、超时、替换途中锁互斥，以及 500 轮双线程积压的编号、顺序和计数 |
| [慢发送](../agent/tests/test_transport.py#L55) | 阻塞模拟响应时先取 0，追加 20 后仍有 20 批，无溢出。再追加 21，仅淘汰 1，日志含批次号和原因，计数为 1 |
| 修复后 | Linux 14 通过。Windows 9 通过、5 项 Linux 专属跳过。Windows 单跑 [后补实验](LABS.md#queue-lab) 4 通过。Linux 在内存中编译 Agent 源码通过 |
| 补充复测 | 在 WSL 的 agent 目录通过同一 Python 用 `runpy.run_path('tests/test_pending.py')` 载入并重复调用替换互斥和持续积压用例各 30 次。积压用例共 30,000 个合成编号，逐轮验证取走、淘汰和待发合并后无重复无遗漏 |

只核对进程内的队列行为，未实测网络、数据库、退出交付、长时负载或独立虚拟机。未重新打包、部署或改变个人掌握等级。后续 VM 复测须用包含 `pending.py` 的新包。见 [专项复审](reviews/M1.3.md#queue-fix)。

<a id="delivery-regression"></a>

## 2026-12-19 · M1.3 限时上报退出码专项回归

在 Windows 项目根目录使用上一节的两条 Agent 全量测试命令，WSL2 额外传入 `--tb=short` 缩短失败堆栈。均使用已有 Python 3.12.13。新增 [交付测试](../agent/tests/test_delivery.py) 使用合成批次与内存 HTTP，覆盖完整确认、拒绝、确认丢失、超时后重复确认、部分成功、异常回执、过期、积压、在途停止和中断。

| 检查 | 实际结果 |
| --- | --- |
| 修复前 | 在 Ubantu2 的 agent 目录用 `../.local/agent-linux/bin/python -B -` 执行历史审查中的 8.5 秒 503 实验部分。四次快照请求，队列空，退出 0。新增用例在旧版本缺少收尾接口时失败 |
| 修复后同一实验 | 一批、四次尝试、零确认、零明确丢弃、一批未知，原因 `retry_exhausted`，退出 3。失败的心跳未计入快照尝试 |
| 全量回归 | WSL2 Linux 34 通过。Windows 29 通过、5 项依赖 Linux 的测试跳过。Windows 的真实上报入口仍拒绝非 Linux 平台，返回 2 |
| Linux 子进程 | 通过一次性 Python 驱动启动三个独立子进程，以 `runpy.run_module("smartops_agent", run_name="__main__")` 执行 5 秒上报模式。使用临时测试身份、合成采样和模拟 HTTP，保留线程、文件锁与 CLI。有效回执返回 0，持续超时返回 3，401 返回 1。三个进程的实际返回码均与各自日志相符 |
| 部分成功与未知 | 三批中两批确认、一批 422，退出 3。首发超时、重发获等价回执，确认一批，退出 0。首发超时后遇 401，结果仍未知，另两批未发，退出 1 |
| [单项复演](LABS.md#delivery-lab) | Windows 1 通过。日志为尝试 2、确认 1、重复确认 1、未知 0。助手代跑不计入作者学习等级 |

仅验证本地 Agent 交付判断。未执行真实 HTTPS 上报、提交后断联、MySQL 核对、独立 VM 部署、长期运行或 M1.7 验收。未修改后端、前端、依赖或迁移。下次独立 VM 验证需要重新打包 Agent。详见 [复审与待验证项](reviews/M1.3.md#delivery-fix)。

<a id="mysql-concurrency"></a>

## 2026-12-19 · M1.3 快照并发幂等

Windows PowerShell，项目 backend 虚拟环境，Docker Desktop 本地已有 MySQL 8.4.9。按 [复演步骤](LABS.md#concurrency-lab) 使用一次性容器，空实例执行 Alembic 至 0002_monitor。进程内 ASGI 送入合成快照，真实 MySQL 独立连接和提交。新用例使用 smartops_app，合成主机取 vm 范围以覆盖归档待办。既有顺序测试仍使用迁移账号和保存点，不计为并发证据。

**修复前**　先用 `--isolated-mysql -qs --tb=short tests/test_snapshot_concurrency.py` 运行。首轮三项失败，其中两项因测试误把 MySQL 枚举排序当成字母排序。修正为按设备键核对后，复测 3 通过、1 失败。跨绑定两次均出现一个 201、一个 503。数据库返回 1213，死锁信息中两项均为 `uq_agent_batch / X insert intention waiting`。

**修复后**　首次完整回归 37 项通过，新增回滚与鉴权两项后最终 39 项通过，耗时 15.23 秒。含 18 个专项用例。未开启数据库选项时 14 通过、25 跳过。

| 场景 | 最终实测 |
| --- | --- |
| 同一绑定，同一批次，原文及设备逆序 | 每轮 3 个连接，5 轮各一个 201、两个 200，重放均返回首次接收时间与重复标记 |
| 同一绑定，同一批次，负载及网卡数值不同 | 每轮 2 个连接，5 轮各一个 201、一个 409，保存获胜请求的数值，冲突审计与拒绝请求 ID 对应 |
| 不同绑定，相同批次号 | 每轮 2 个连接，查重后同步插入，5 轮各两个 201，独立保存，无 1213 |
| 首写回滚后另一请求接手 | 在插入归档待办前注入一次异常，实际事务回滚。一个 503 无回执，另一个 201 |
| 有效重放与无效令牌并发 | 已有批次分别返回 200 和 401。无效请求未获得批次编号、接收时间或重复标记 |
| 连接池全部占用 | 占用 3 个连接，约 2.01 秒后 503，归还后同批重试 201，再发 200 |

逐个成功绑定检查一条主记录、两条设备明细及数值、一条未登记归档待办和一条成功审计。三组主场景每轮均核验连接 ID、快照事务隔离级别和连接归还后全部 3 个槽位的默认隔离级别。最后一轮全套测试中，等价重放的绑定查询耗时范围为 0.54～8.60 ms，包含 SQL 执行、网络和锁等待，不能作为纯锁等待或生产性能指标。

复核临时测试容器无残留，原项目 MySQL 全程未启动。未进行真实网络断连、提交后丢应答、凭证撤销竞争、真实 VM 上报或长时间压力测试。未导出研究文件。见 [独立复审](reviews/M1.3.md#mysql-concurrency)。

<a id="mysql-recovery"></a>

## 2026-12-19 · M1.3 数据库故障恢复

Windows PowerShell，项目 backend 环境。按 [实验手册](LABS.md#recovery-lab) 使用 `--isolated-mysql --mysql-faults`。临时 MySQL 8.4.9 中真实迁移、提交、断开指定连接、暂停与恢复。合成快照经 Agent 队列、发送与结算方法，通过内存 HTTP 适配器进入真实 FastAPI 路由。驱动确认和 API 回执丢失在真实提交后注入，未物理切断 HTTPS。

| 故障点 | 实测结果 |
| --- | --- |
| 写完设备明细终止连接 | 503 → 201。首次重试前快照、设备、归档待办、审计新增均为零 |
| 提交前终止连接 | 503 → 201。四表增量仍为零，原批次重发后写入成功 |
| 提交完成后驱动抛出 2013 | 503 → 200。重试前四表增量 1、2、1、1，首次成功审计对应原请求 |
| API 首次回执被丢弃 | 服务端 201 → 200。Agent 首次遇读取超时，重发内容完全相同，确认一批，退出 0 |
| 数据库短暂停顿 | 存活 200、就绪 503。首次快照请求 503，恢复后同批 201，就绪恢复 200 |
| 四次 HTTP 回执全部丢失 | 服务端 201、200、200、200，原接收时间一致，数据库一份。Agent 零确认、一批未知，退出 3 |
| 首批成功后持续暂停至预算耗尽 | 首批 201，第二批四次 503。两批五次尝试，确认一批、未知一批，退出 3。恢复后仅首批入库 |

初版 5 项通过。扩展后首轮全量 46 项通过，但暂停场景第一条 503 用时 6.03 秒，超出 Agent 读取等待。按 [D22](DECISIONS.md#d22) 修改并加入时间断言。以 `tests` 为目标复测 46 项全部通过，耗时 53.23 秒。四次 503 分别为 4.03、2.03、2.02、2.05 秒。仅适用于这次本机空闲连接池实验。无开关时 14 通过、32 跳过。单开故障开关被拒绝，Pytest 返回 4。

未测磁盘或数据文件损坏、断电、数据库进程崩溃重启、真实跨机链路及高负载延迟。真实数据库提交不等于归档文件已完成。实操与工程验收分别记录。

<a id="revoke-race"></a>

## 2026-12-19 · M1.3 凭证撤销竞争

Windows PowerShell 在 backend 目录执行 [专项命令](LABS.md#revoke-lab)，全量回归将最后的路径替换为 `tests`。本机 MySQL 8.4.9 隔离容器，合成身份、真实管理员登录与 CSRF 校验，进程内 ASGI 请求。两个应用连接执行事务，第三方观察通过容器内只读查询 Performance Schema 核对等待连接与持锁连接 ID。未向应用账号增加权限。

修复前四项中两项失败。撤销先拿锁时，两条上报路径均出现 1213，撤销 503，快照 201 或心跳 200。修复后原四项通过。扩展回滚测试后，首次 51 通过、4 失败、7 跳过，原因是监听器把主动注入的异常计为意外错误。改为只排除该异常对象，其余数据库异常仍使测试失败。

| 实测顺序 | 撤销与快照 | 撤销与心跳 | 覆盖 |
| --- | --- | --- | --- |
| 撤销先持锁并提交 | 204、401 | 204、401 | 各 3 轮 |
| 上报先持锁并提交 | 204、201 | 204、200 | 各 3 轮 |
| 撤销先持锁，注入异常回滚 | 503、201 | 503、200 | 各 1 轮，绑定仍有效，再次撤销 204 |
| 上报先持锁，注入异常回滚 | 204、503 | 204、503 | 各 1 轮，撤销提交后旧身份重试被拒 |

最终专项 16 项全部通过。每项在撤销成功后再发两批快照和一个新心跳，48 次全部 401。核验绑定和凭证撤销时间、主机解绑、心跳序号与时间、快照及关联记录、成功与拒绝审计。独立连接持锁均有匹配的等待记录。回滚为注入写后异常引发真实事务回滚，未刻意制造第二次真实死锁。

后端隔离回归 55 通过、7 跳过，19.57 秒。跳过需额外授权的数据库故障测试。无隔离开关时 14 通过、48 跳过。临时容器无残留，原项目 MySQL 维持停止。未做真实 HTTPS、独立 VM、持续压力、凭证轮换或多 API 进程测试。

<a id="monitor-states"></a>
## 2026-12-19 · M1.3 监控页异常回归

Windows 本地 Node 24.24.0、npm 11.21.3。[命令与复验步骤](LABS.md) 使用 npm.cmd test（Vitest 4/4）、npm.cmd run build（vue-tsc 与 Vite 成功，Trend 分块 509.23 kB 超过建议值）。[Playwright 专项](../frontend/e2e/monitor-states.spec.ts) 使用真实 Edge 和 dist，最终 5/5，14.9 秒。所有接口返回、主机、时钟及数值均为隔离测试输入。桌面 1360×940、移动视口 390×844，整页截图。首轮视觉问题及复核见[审查](reviews/M1.3.md#monitor-states)。

| 用例 | 实际观察 |
| --- | --- |
| [网卡消失](../output/previews/m1.3-monitor/missing.png) | 保留 ens33 和历史，速率为破折号，恢复后显示真实零值语义。空历史时仍可主动选择 eth1 |
| [刷新失败](../output/previews/m1.3-monitor/failure.png) 与[恢复](../output/previews/m1.3-monitor/recovered.png) | 503 后保留 15 分钟、24.0% 与 10:15:00。断网时选卡失败不混图，重试成功更新到测试值 88.0% |
| [陈旧](../output/previews/m1.3-monitor/stale.png) 与[窄屏](../output/previews/m1.3-monitor/mobile.png) | 周期 15 秒，45 秒仍新鲜，46 秒自动标旧。状态提示、曲线与页面宽度通过检查 |
| 请求挂起 | 历史请求触发客户端 8 秒超时，保留历史，重试成功 |
| 主机与权限 | A 请求挂起后切 B，B 首次读取失败不显示 A 指标。403、404 清空，401 返回登录 |

未启动服务或连接真实主机，未复跑依赖在线环境的浏览器套件，未测其他浏览器或手机真机。不替代 M1.7。

<a id="m13-gate"></a>
## 2026-12-19 · M1.3 综合回归

[复跑命令与影响](LABS.md#m13-gate) · [源码复审与准入判断](reviews/M1.3.md#m13-gate)。Windows、WSL2 Ubantu2、项目 Python 环境、本地 Node 24.24.0、npm 11.21.3、Edge、MySQL 8.4.9。结果按最后一轮分组，重跑与嵌套测试不相加。

| 范围 | 本轮可复核结果 |
| --- | --- |
| Linux | Agent 34/34，L1 3/3。另在 WSL2 用 Sampler.snapshot(5) 连采两次，经管道交给 Windows 的 Snapshot.model_validate_json 校验，间隔 5.001998 秒，CPU 从 warmup 到 2.44%，根盘 0.8%，6 行网卡均有接收速率。仅本机内存传递，未写库 |
| 后端全量 | 原有 62 项通过。新增行锁等待过期用例先失败，预期 401 实得 201。修复后 63 项通过。扩展为两个请求同时等待的过期与有效两种情况，最终 64/64，56.84 秒，含 --mysql-faults。两名等待者由 Performance Schema 观察确认，过期场景仅推进注册函数使用的时钟 11 分钟。过期两次 401，绑定、凭证、成功审计均 0，有效时 201 和 401 各一次，三者均 1 |
| 并发与故障 | 同批三请求 201/200/200，冲突 201/409，跨绑定均 201。提交前断连 503→201，提交后模拟丢确认 503→200，HTTP 丢回执 201→200。持续暂停时 1 批确认、1 批未知，退出 3。撤销与上报 16 个次序和回滚用例均通过 |
| 前端 | 对照真实 Agent 空计数结构补测，旧页面两个用例失败。修复后 Vitest 4/4，vue-tsc 与生产构建通过，仍有趋势分块大于 500 kB 的提示。Edge 隔离响应 6/6，15.4 秒。重新检查[网卡缺失截图](../output/previews/m1.3-monitor/missing.png)和其他四张状态图。原专项 5 项是当时的记录 |
| [独立 HTTPS 测试](../backend/tests/isolated_web.py) | 另建空库，真实 TLS、FastAPI、MySQL 与 dist 同源，最终 1/1，18.44 秒，内含 Edge 3/3，6.8 秒。Python 信任开发 CA，拒绝无根和错误主机名，Edge 限定开发公钥。临时管理员建主机、签发、注册、心跳，HTTPX 用合成快照重发得 201/200。实际 drain 两次为 (1,1)、(0,0)，临时文件摘要与数据库匹配。Edge 真实登录、详情、刷新、历史批次与 21.5% CPU、退出、两种宽度健康页均通过。最后撤销 204、重放 401。未把合成点写到真实归档 |
| 历史证据只读重核 | 本地 5 段 JSONL 的行数、摘要均与各自 manifest 一致。Agent 四段按段检查批次唯一、时间有序及文件系统身份。VM 44 点跨度 645.094506 秒，最大步长 15.009837 秒。WSL2 分段 42、7、45 点，最大步长分别为 15.001441、29.311609、53.452565 秒，不当成无缺口连续采样。另有 L1 四点。VM 运行 660 秒、220 条设备与逐行 SQL 对照沿用 12 月 18 日记录，未重查原库 |

收尾核对测试容器标签无残留，两次回环 HTTPS 端口无监听，原项目 MySQL 仍为 exited。未登录独立 VM、改动原库、执行长测、真实跨机断联或灾备。

## 2026-12-19 · M1.4.1 开发前实验

助手在 Windows PowerShell 执行[权限交集实验](LABS.md#m14-access)，A read 为 True，其余三项为 False。只验证教学示例，不计入作者掌握等级或产品测试。未运行迁移、服务或产品回归。

<a id="m141"></a>
## 2026-12-19 · M1.4.1 隔离验收

Windows PowerShell、项目 Python 3.12.13、Node 24.24.0、npm 11.21.3、Edge、本地 MySQL 8.4 镜像。[复验命令](LABS.md#m141-regression) · [源码复审](reviews/M1.4.1.md)。原库未迁移。

| 检查 | 实际结果 |
| --- | --- |
| [旧用户与迁移](../backend/tests/isolated_roles.py) | 单独 1/1，13.16 秒。0002 上创建两种角色和授权，升级、回退、再升级后主键、登录名、角色与授权不变。有运维人员时回退被拒，版本仍就绪 |
| 后端 | 61 通过、7 跳过，22.52 秒。未开启本轮未授权的终止连接与暂停数据库实验。测试含无会话、无授权、分页统计、详情和指标越权、创建与签发撤销拒绝、拒绝审计、同会话降权与禁用、撤权提交后并发读取 |
| 前端 | Vitest 4/4，类型检查和生产构建通过。趋势分块 509.23 kB 仍提示体积。Edge 隔离响应 7/7，19.5 秒，含收缩名单后历史失败和弹窗降权 |
| HTTPS 综合 | 独立 pytest 1/1，27 秒，内含 Edge 6/6，12.7 秒。合成主机与临时账号经真实 FastAPI 和 MySQL，3 个角色登录、健康页两宽度、历史与退出通过。不可信根与错误主机名被拒。截图为测试数据，浏览器使用现有开发叶证书公钥限定 |

[管理员，两台](../output/previews/m1.4.1/admin.png) · [运维人员，一台](../output/previews/m1.4.1/operator.png) · [只读观察者，一台](../output/previews/m1.4.1/viewer.png)。一次组合命令因工作目录错误未启动测试，纠正后执行以上复验。未连接真实主机，未测其他浏览器、手机真机、授权变化中的在途事务强制中断及高负载。

<a id="m1-final"></a>
## 2026-12-19 至 20 · M1 工程回归

本轮作者批准继续完成 M1。仅对本项目专库执行升级。核对实例标记与容器身份后保留 0002 备份（215057 字节，校验摘要，未恢复演练），升级到 0004_assets，补充受限 DML。升级前后 2 台主机、5 个账号、138 条快照数量相同。下列破坏性故障模拟均在一次性实例进行，未暂停项目库。

| 核验范围 | 已执行命令和结果 |
| --- | --- |
| 依赖 | Windows CPython 3.12.13 和项目 Node 24.24.0、npm 11.21.3。在全新私有临时目录复制清单与锁文件，两个 Python 工程分别 uv sync --locked --offline，前端 npm ci --offline --ignore-scripts --no-fund --no-audit 和 npm run build 成功。使用本机缓存，非空机器联网安装 |
| 数据库 | Windows PowerShell 的 backend 目录用项目虚拟环境 python -B -m pytest -p no:cacheprovider --isolated-mysql --mysql-faults -q，70 通过。包括隔离断连、并发批次、撤销、同票并发兑换、授权变化、管理员互降、扩展校验、心跳超时与恢复。另以 --isolated-mysql tests/isolated_roles.py 独立运行 1 通过，验证空库降级、保留既有授权升级和有数据时的降级拒绝 |
| Agent | WSL2 的 agent 目录用 Linux 私有 Python -B -m pytest tests -p no:cacheprovider -q，38 通过。CLI 测试曾改变日志等级导致队列日志多一行 INFO，定位并恢复夹具后原断言通过。轮换本地文件替换用 HTTPX 隔离响应，服务端验证用 MySQL 真事务 |
| 设备 | [真实对照脚本](../agent/tests/compare_linux.py) 在 WSL2 采样，CPU 0.643310% 对照 /proc/stat 0.643182%，负载首值 0.385742 对照 0.39。可用内存均为 5738864640 B，根盘与 df 均为 1081101176832 B。20 核、6 个接口计数落在独立读取区间，31 个块设备名称匹配。另将两次真实采样中的第二帧交给后端 Snapshot 校验成功。未逐一对照每个块设备延迟 |
| 浏览器 | 在根目录加载 deploy/node24.ps1 后进入 frontend，npm test 4 通过，npm run build 成功。Trend 异步包 509.47 kB 有体积警告。Playwright Edge 单 worker 跑 e2e/monitor-states.spec.ts，7 个故障夹具通过。独立运行后端 --isolated-mysql tests/isolated_web.py -s，1 通过，内部 HTTPS Edge 7 个用例通过。生命周期用例改为新建独立资产，修正窄屏画布尺寸检查后复跑通过。Windows 偶见 Uvicorn 测试进程优雅关闭超时报 Cancel 0，线程退出断言通过 |
| 归档调度 | 隔离 Web 套件用临时文件和一个合成批次。验证外部锁竞争、休眠中第二实例、注入写入错误、虚拟等待 5/10/20 秒、恢复登记 1 条、重跑零条及 SHA-256。未进行已发布文件损坏恢复或长期容量测试 |
| 真实权限 | 新建临时观察者，初始可见 0 台。授权 VM 后只见该台且能读取最新明细。另一台 WSL2 的详情、短窗、最新均 404。撤回 VM 授权再查 404，禁用账号再查会话 401。账号保留停用记录。第一次脚本重复进入已打开的 HTTPX 客户端而中止，改用 closing 后完成 |

[隔离账号管理](../output/previews/m1-final/access.png) · [合成单点概览](../output/previews/m1-final/overview.png) · [归档移动端](../output/previews/m1-final/archived-mobile.png)。这些截图仅用于交互验收。真实机信息、账号材料及实机截图留在 Git 忽略的 .local。

### M1.7 · 独立 Ubuntu 联调记录

- Windows 项目 backend 目录执行 `python -B -m tests.vm_session --acceptance <已授权用户@独立Ubuntu>`，使用项目解释器。仅在已核实指纹、私有回环环境和授权时运行。通过 OpenSSH 私有反向套接字传递 TLS，虚拟机仅监听回环 18443。证书链和 IP SAN 正向通过，非受信 CA 与错误名称拒绝，Linux 自检 ready。没有修改系统网络、SSH 策略或原有实验服务。
- 先运行 29 秒采 2 帧，同一身份重启后限时 1800 秒再采 120 帧。间隔 15 秒，期望共 122。启动第二段时仅阻断测试桥接 4 秒。第三批到达耗时 7.027055 秒，下一批 0.008620 秒。首段与重启后首帧 CPU 均为空。心跳序号最终高水位 122，不能据此断言每个心跳均送达。设备临时进程经 SSH 返回 0，临时管理员停用。没有再次登录远端检查文件系统残留。
- UTC 2026-12-19 15:35:48.449166 至 16:06:04.926037，整次绑定跨度 1816.476871 秒，最大相邻间隔 15.089620 秒。唯一批次 122，设备 610，扩展快照 122。CPU 2 核，内存 4051046400 B 对照 3956100 KiB，根盘 df 为 52518420480 B，末帧 26 个块设备。到达时间差最小 0.007412 秒，排序上中位 0.016321 秒，最大 7.027055 秒，含时钟差。
- 结束后 Windows 项目根用后端解释器两次执行 `-B -m experiments.scheduler --once`，先登记 122 条、1 段，再登记 0。backend 目录 `python -B -m tests.verify_vm --minutes 30` 确认该绑定全部行与清单、JSONL、SHA-256 对应，43431 字节、无缺口、无不可用根盘点、无容量变化。5 分钟 EXPLAIN 为 range，ix_host_time，估算 20 行。此验证器针对最新单段实验，不用于验证多个分段拼接。
- Edge 通过 Vite 的在线切换、历史、数值、自动更新和退出。另在回环临时 HTTPS 进程验证最终概览 5 张图、排名及真实设备明细。回访时距结束超过 12 小时，已验证离线、陈旧、当前空窗、按原时间查询持久化批次及移动端。随后管理员撤销本轮绑定返回 204，核对设备与凭证撤销时间、历史绑定标识、状态回到未知，临时账号在用数为 0。
- 本项目 API 已重新加载新版本。18000 与 15173 的 live、ready 各 200，错误名称和非信任链均拒绝。原项目 MySQL 与数据卷保留。没有长期部署 Agent 或常驻调度，没有启用自动删除。

<a id="m2"></a>
## M2 网站与告警 · 2026-12-20

Windows PowerShell，在仓库根执行 `. .\deploy\node24.ps1` 载入项目 Node 24。以下按目录分组，后端每行使用前缀 `.\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider --isolated-mysql -q --tb=short`，-B 和 no:cacheprovider 避免缓存，短追踪保留失败定位。涉及新建和回收临时 MySQL 8.4、测试身份、回环目标和本地邮件接收器，复演前重新确认隔离授权，原库不参与。先构建前端再做浏览器联调。

|目录|命令或追加参数|最后实测|
|---|---|---|
|frontend|npm run build|通过，Trend 块 509.47 kB，构建体积警告仍在|
|frontend|npm test|5 通过|
|frontend|node node_modules/@playwright/test/cli.js test e2e/monitor-states.spec.ts --output ../.local/m1-states --workers=1|单进程 M1 状态夹具 7 通过|
|backend|不追加|68 通过，7 跳过，31.33 秒。本轮未启用 --mysql-faults，未重做 M1 破坏性故障实验|
|backend|tests/isolated_roles.py|1 通过，13.38 秒，独立权限与迁移回退验证|
|backend|tests/isolated_sites.py -s|1 通过，23.62 秒，内含 Edge 用例 1 通过|
|backend|tests/isolated_clock.py -s|1 通过，164.30 秒，-s 显示逐槽进度|

时钟实验用真实调度循环、临时数据库、HTTPS 和本地 SMTP，管理请求走进程内 ASGI。六次观察约在 0.56、30.98、60.53、90.44、120.34、150.67 秒。前四槽最终 503，后两槽 200，含重试共 10 个不同请求标识。第三槽触发，人工关闭后仍未恢复，第六槽确认恢复，同一故障记录，实收两封。EXPLAIN 返回 ref / probe_id，小样本按站点索引查找，未证明长历史下的范围扫描性能。

浏览器通过回环 HTTPS 访问实际构建产物和 API，使用隔离测试身份与明确标识的合成主机指标，网站响应由本地服务真实返回。覆盖建站、授权、确认、备注、关闭、持续故障、角色隔离与 390px 布局。见[网站](../output/previews/m2/site.png)、[告警](../output/previews/m2/incident.png)、[手机](../output/previews/m2/mobile.png)。原 M1 全套角色浏览器场景未重跑。

test_sites.py 另用受控时间覆盖并发领取、截止点、迟到与超窗、缺测、策略拒绝、重定向、证书错误、重试与投递失败。test_monitor.py 核对相邻窗口、同刻数据及文件系统变化。失败时先核对 Docker、私有解释器、前端 dist、Edge 和测试时钟，再按[复审](reviews/M2.md)区分测试环境与业务问题。未连接实际业务站、外部收件人或原库。

## M2 原环境 · 2026-12-20

[原库切换、逐槽结果和 Edge 截图](reviews/M2-live.md)。14 表恢复及副本升级回退通过，原库已升至 0005_sites。真实 Ubuntu Nginx 首四槽均 HTTP 200，退掉临时账号后第五槽仍成功。此次为运行验收，未改产品代码，未重跑全套自动化测试。

## M2 真实故障与恢复 · 2026-12-20

[专项报告、命令与 Edge 截图](reviews/M2-recovery.md)。临时入口正式轮 30 秒间隔，7 次检查、11 次请求、1 个事件、2 封本地实收。首次试跑退出失败已修复。正式 1 项通过，另有网站专项 4 项及前端 5 项通过，构建通过。

## 最小日志 · 2026-12-20

[专项报告、实际命令与截图](reviews/M2-logs.md)。后端 70 通过 7 跳过、迁移 1 通过、Agent 34 通过 6 跳过、前端 5 通过及构建成功。独立入口 HTTPS 浏览器验收 1 通过。人工留窗流程未代替作者执行。

## M3 启动基线 · 2026-12-20

后续 [M3.1 工程回归与独立审查](reviews/M3.1.md) 记录相对下列基线的变更。后端隔离库 70 通过、7 跳过，Agent Windows 47 通过、6 跳过，WSL2 53 通过，前端 5 通过且构建成功。个人实验后补。

Windows PowerShell，main 7a7ad46，项目两套 Python 3.12.13，终端默认 Python 3.8.10、Node v25.0.0。开发 MySQL 8.4 容器健康。backend 用项目解释器调用 app_engine 和 verify_instance 后只读 SELECT version_num FROM alembic_version，实测 0005_sites，源码 SCHEMA_HEAD 为 0006_log_reads。保持现有服务，不直接重启新版。

agent 目录执行 `.\.venv\Scripts\python.exe -B -m pytest -q -rs -p no:cacheprovider`，34 通过，6 项 Linux 专用跳过。[兼容性实验](LABS.md#m3-claim) 实测 unexpected task，仅调用 claim。模拟响应只验证旧客户端行为。未做 M3 服务端分配、迁移、前端构建或实机联调。

## M3.3 分项验证 · 2026-12-20

[采集、字段校验与独立组件实测](reviews/M3.3.md)。Windows Agent 70 通过 8 跳过、WSL2 78 通过，后端 73 通过 7 跳过，前端 8 通过及构建成功，独立 Edge 1 通过。未验证正式 API 链路。

## M3.3 方案 A · 最终隔离回归

[完整报告、命令、并发问题复现和真实截图](reviews/M3.3.md#integration)。后端 75 通过、7 跳过，WSL2 78 通过，Windows Agent 70 通过、8 跳过，前端 8 通过与构建成功。进程与服务真实浏览器链路、原容器浏览器回归、0008 带数据回退和历史迁移保护分别通过。原库未操作。

## M3.4 · 2026-12-20

[专项证据、命令、独立审查与截图](reviews/M3.4.md)。后端 76 通过、7 跳过，WSL2 Agent 85 通过，Windows Agent 75 通过、10 跳过。前端 8 通过与构建成功。日志中心、容器、进程与服务三套 HTTPS 浏览器测试分别通过，三套迁移保护分别通过。原开发库未连接。

## M3.5 与 M3 全阶段审核 · 2026-12-20

[专项联调及截图](reviews/M3.5.md) · [全阶段矩阵、命令与限制](reviews/M3.md)。后端 77 通过、7 跳过，WSL2 Agent 90 通过，Windows Agent 79 通过、11 跳过，前端 9 通过并构建成功。四套迁移保护、四套回环 HTTPS 浏览器联调独立通过。一次性容器真实退出，打开浏览器前首次写入一条，重放新增零条。原库未连接。

## M4.0 单问申请校验 · 2026-12-21

[复验命令、逐步耗时与审查](reviews/M4.0.md)。Windows 项目 Python 3.12.13，30 项通过。A10-5 仅覆盖离线本地回放，合成输入共五次申请。未连接原库、未调用模型、无外发。未执行前端、迁移、真实授权或全链路验收。

## M4.1 本地取证 · 2026-12-21

[隔离验证、复测与独立审查](reviews/M4.1.md)。一次性 MySQL 后端 106 通过、7 个故障注入跳过，前端 9 通过，类型检查和构建通过。独立 HTTPS、WSL2、日志读取器与 Edge 套件 1 通过，含独立会话并发撤权、单主机自动进入与多主机澄清。原库未连接，无模型调用。

## 课程选题三验收口径

以 [C01～C08](PRD.md#course) 逐项记录环境、目标身份、真实输入、命令、时间、退出状态、输出保护和复验步骤。离线关键词、协议夹具、真实 LLM、真实 Agent 命令、真人中文转写分别记。原 M3 进程清单不能证明 ps -ef 已执行。现阶段课程八项均未整体通过，真实模型和语音保持未测。

## M4.2 离线与协议夹具 · 2026-12-21

[独立审查、脚本、证据及限制](reviews/M4.2.md)。常规后端 131 通过、7 个故障注入跳过，前端 9 通过并构建成功。M4.1 独立回归 1 通过，M4.2 独立套件 1 通过。实测回环 503、WSL2 采样、双权限、撤权和并发一次确认。兼容接口为本机测试服务，未调用真实模型、执行课程系统命令或采集语音。

## M4.2 北京百炼合成题实验准备 · 2026-12-21

Windows PowerShell 7.7，Python 3.12.13，Docker 29.7.2。在 backend 下执行 `.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider --isolated-mysql -q -rs --tb=short`，152 通过、7 跳过（未启用 --mysql-faults），40.36 秒。uv lock --check --offline --no-python-downloads 通过。原库未参与。

[test_qwen_trial.py](../backend/tests/test_qwen_trial.py) 使用临时目录和本地 TLS 服务验证请求白名单、分块响应、重定向、响应上限、异常工具、混合 DNS、并发预占、重启和未结算锁定。仅验证协议和控制逻辑。复核入口到发送的调用链，业务路由没有真实出口，预占提交先于 POST。未验证真实鉴权、返回格式、价格账单、模型质量和本人终端输入体验。

本机 [Plan、Status、Check](labs/M4.2-qwen.md) 实跑。20 题、0/60、0 元。DNS 返回 198.18.0.0/15 特殊地址，预检拒绝，未发送 HTTP，未输入 Key。未改变网络、部署或前端。

### 后续复验 · Windows PowerShell 5.1 与 PowerShell 7

作者切换 Redir-Host 后，本机 Windows PowerShell 5.1.26100.10248（代码页 936）直接运行原脚本复现 ParserError。Parser.ParseFile 报 9 处错误，严格 UTF-8 解码后 ParseInput 零错误。无 BOM 导致中文误解码，破坏 throw 字符串的结束引号，后续 Python 入口被当作 PowerShell 语法解析。仅在文件头增加 EF BB BF，后续字节比对相同。

修复后 powershell.exe 5.1.26100.10248 和 pwsh.exe 7.7.0 的 ParseFile 均为零错误。两者分别用 `-NoProfile -NonInteractive -File .\deploy\qwen-trial.ps1 -Mode Check` 实测公网 DNS、对端地址和 TLS 校验通过，Plan、Status 也均退出 0。未发送 HTTP，未读取真实密钥，0/60、0 元。backend 下执行 `.\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider -q tests/test_qwen_trial.py --tb=short`，22 项通过，含新增编码保护。未运行真实 One 或 Run。


## M4.3 本地五命令与 M4.4 离线输入

[回归步骤与审查](reviews/M4.3-local.md)。Windows PowerShell 5.1 运行 deploy/web-ps.ps1 -Local，最终 1 passed in 30.49s。Python 3.12 隔离 MySQL --mysql-faults 214 通过，新增撤权与跨类型断言后 tests/test_fixed_ps.py 3 通过。Windows Agent 82 通过 11 跳过。Node 24.24.0 前端构建通过，趋势图分包超过 500 kB 的警告仍在，Vitest 9 通过。


## M4.4 单实例诊断会话

[实测步骤与风险复核](reviews/M4.4.md)。Windows PowerShell 5.1、Python 3.12、Node 24.24.0、Edge、Docker 与 WSL。pytest 使用新建临时目录。回环 HTTPS 测试使用自有 CA 或 Edge 固定公钥。未调用付费模型或打开真人麦克风。

- 隔离 MySQL --mysql-faults 214 passed in 71.93s，含命令取消幂等、迟到拒绝、取消和提交并发。
- 前端构建通过，趋势图分包仍超过 500 kB。6 个测试文件共 17 项通过，包括逐字节拆包、错轮、取消和缺少结束事件。
- tests/isolated_assistant.py 最终 1 passed in 38.56s。真实 HTTP 503、入口日志、WSL 采样和本机协议夹具。验证角色、引用、日志同意、实际步骤流、连续追问、并发、断流、取消、停用与切主机。首次试验的锁等待和测试证书错误见审查记录。截图 output/previews/assistant/stream-1440.png 和 stream-390.png。
- deploy/web-ps.ps1 -Local 1 passed in 29.28s。合成语音与真实 WSL 五命令均通过，主机详情助手固定目标且清空上个页面会话。


## M4.5 复审与基础部署验证

Windows PowerShell 5.1，Python 3.12，Docker Desktop Linux 引擎与锁定 MySQL 8.4，Edge、WSL Ubantu2 和 Ubuntu，Node 24.24.0。后端在 backend 下用项目虚拟环境运行 python -B -m pytest -p no:cacheprovider --isolated-mysql，各专项独立启动全新临时库。脚本从项目根目录执行。详见[独立审查](reviews/M4.5.md)。

| 实际验证 | 结果 |
|---|---|
| --mysql-faults -q | 222 passed in 79.59s |
| tests/isolated_m4_migration.py | 1 passed in 11.99s，分级迁移回退与历史保护 |
| tests/isolated_assistant.py | 1 passed in 38.89s，采样期间同账号停用、两轮禁止日志、千问格式回环双工具、Edge 断流和取消 |
| tests/isolated_evidence.py | 1 passed in 28.84s，含撤权与原始回查 |
| tests/isolated_web_ps.py --web-ps-local | 1 passed in 35.27s，合成转写、真实五命令及弹窗目标复核 |
| agent 项目 python -B -m pytest -p no:cacheprovider -q | Windows 86 通过、11 跳过，WSL Ubantu2 97 通过 |
| frontend npm run build 与 npm test | 构建成功，趋势图分包大于 500 kB 警告仍在，6 文件 17 项通过 |
| Node --check 及两种未捕获异常合成哨兵 | 全部 CJS 语法通过，未捕获异常和 Promise 拒绝均只输出固定位置 |
| deploy/experience.ps1 -Smoke | 1 passed in 50.07s，独立 Edge、真实 ps、五轮 SSE、告警前后对比、拒绝日志、真实 503→200、回收与父进程环境恢复 |

真实付费调用新增 0 次。未访问真实账本。原 M4.4 回归入口会刷新 output/previews/assistant/stream-* 和 output/previews/commands/local-* 脱敏预览，沿用原有文件名。未提交截图。

### M4.5 人工反馈回归

同上 Windows、WSL、Edge 和隔离 MySQL 环境。为避开已有 pytest 临时目录访问冲突，每组使用独立 TEMP/TMP。

- frontend 下 npm run build 通过（Trend 约 510 kB 的既有分块警告），npm test 19 通过。含静音、弱音、延迟起声、裁剪和格式边界。
- backend 下项目虚拟环境 python -B -m pytest -p no:cacheprovider --isolated-mysql --mysql-faults 共 237 通过，72.65 秒。随后细化 weak/no_match 断言，重跑 tests/test_fixed_ps.py tests/test_course_stream.py 共 18 通过。模拟 HTTPS 对端须在客户端收到首段后才发后段，单字节分片、错模型、换 ID、截断和错误后继续输入等均覆盖。
- 同一隔离参数单跑 tests/isolated_web_ps.py --web-ps-local 通过，33.07 秒。Edge 合成中文经 Windows 本机识别，未自动发送。WSL ps、df、free、ss、uptime 各返回 35、20、1、7、1 行，退出码 0。验证追问、拒绝、菜单和时区。tests/isolated_assistant.py 通过，37.04 秒，含中断、撤销上下文和危险请求。预览保存在本机 output/previews 下 assistant 与 commands 的 ux-*.png。
- 根目录 Windows PowerShell 5.1 执行 .\deploy\experience.ps1 -Smoke 通过，55.12 秒。真实回环 503 → 200、日志拒绝、五轮 SSE、四次探测零缺测。早一轮直接冒烟也是四次零缺测。未测长期休眠、物理麦克风、真人、线上模型及供应商流式响应。本轮新增真实模型请求 0，新增费用 0。

### M4.5 集中入口隔离回归

Windows PowerShell 5.1、Python 3.12、Node 24、Edge、WSL2 非 root、独立 Docker MySQL 8.4。部署脚本均在项目根目录执行。

- .\deploy\qwen-trial.ps1 -Mode Check 公网地址、TLS 通过，未向模型接口发送 HTTP 请求。Windows 拒绝开发进程只读打开原账本，未调整权限，历史数据仍以作者提供的记录为准。
- backend 下项目虚拟环境 python -B -m pytest -p no:cacheprovider --isolated-mysql --mysql-faults 共 244 通过，72.95 秒。包括临时账本完整八次、拒绝第九次、原暂停和并发竞争、异常保留预占、模拟 h11 增量、语音跨会话与过时识别。frontend 生产构建与 npm test 19 通过，Trend 分块警告仍在。
- .\deploy\experience.ps1 -Rehearse 八项彩排 1 通过，41.26 秒。模拟模型、合成中文流、Windows 本地识别和浏览器自动确认仅走演练分支。五种命令由 WSL 实际执行，网页核对退出码 0，诊断使用隔离真实回环 503，另以合成增量模拟第七题。未读取密钥。此前仅前七项的演练记录由本次覆盖。
- .\deploy\experience.ps1 -Smoke 常规离线部署回归 1 通过，56.96 秒。Edge、WSL、日志拒绝、五轮本地 SSE 和 503 恢复正常，4 次检查无缺测。仅验证本机部署链路。
- 本轮未执行 -Course，新增付费请求 0。待作者使用日常控制台完成真实账本核验、隐藏输入、真实供应商返回、真人语音和报告复核。操作见[手册](labs/M4.5-course.md)。

M4.5 账本访问排障。Windows PowerShell 5.1 与 Python 3.12.13 均以普通 LIYU\sxl-0 身份运行。项目和 .local 可读，从 qwen-m42 开始列目录和查询所有者、DACL 均返回拒绝访问。Python lstat 在连接前失败，直接 SQLite mode=ro 也不能打开。未发现 Python 或 sqlite3 常驻进程；Restart Manager 查询返回 5，不能排除占用。未更改权限。独立 LedgerCheck 在原路径返回 2，未读取实际记录。在 backend 下运行 python -I -B -X utf8 -m pytest -p no:cacheprovider -q tests/test_course_run.py tests/test_qwen_trial.py，75 通过，使用临时账本与离线连接，无 MySQL 或真实模型。

### M4.5 正式入口依赖核对

项目 Python 3.12 隔离导入 app.main，在审计钩子中拒绝打开历史实验文件、连接 SQLite 和网络。应用路由注册及 OpenAPI 枚举通过，未加载 app.course* 或 app.qwen_trial，未注入 course、ps_selector。正式默认策略 offline-v1、费用上限 0。该检查只验证导入和路由，不代表 MySQL 就绪或千问可用。现有真实千问记录属于独立实验。作者要求保留历史并暂缓该入口。

### 正式命令助手 · 首轮隔离验证

Windows PowerShell、Node 24、Python 3.12、Edge、Docker Desktop 临时 MySQL 8.4 与 WSL Ubuntu。未使用原数据库、真实模型、用户密钥或历史实验账本。仅核对 backend 下 python -m app --help 和缺项拒绝路径。交互式真实密钥及常规服务长期运行待验收。

- 前端 npm.cmd run build 通过，Trend 仍有约 510 kB 分块警告。npm.cmd test 19 通过。
- 在 backend 下用虚拟环境执行 python -B -m pytest -p no:cacheprovider --isolated-mysql --ignore=tests/test_qwen_trial.py --ignore=tests/test_course_run.py。179 通过，7 项数据库故障注入未选用。早期专项测试的重复状态清理产生 KeyError，修正夹具后专项 16 通过，后续扩展合并到上述回归。
- 同一隔离参数指定 tests/isolated_command_model.py -s，最终 1 通过，38.39 秒。真实 Edge → 正式 API → 仅回环 HTTPS 的模拟模型 → 用户确认按钮自动化 → 已授权低权 WSL 命令 → Web。uptime、df -h、free -h、ss -tuln、ps -ef 均退出 0，分别 1、20、1、7、37 行。前四个为自由中文样例，最后一个为合成中文经过 Windows 离线引擎。模拟服务按关键词返回结构化提议，只验证协议和业务联通，不能说明千问准确率或真人语音成功率。
- 覆盖未授权和未同意、非法参数和工具、过期与并发消费、撤销、拒绝重放、超时计费与重新加载配置不重置次数。不包括真实供应商账单、跨多个物理实例计费或高并发压测。

### 正式诊断第二步 · 隔离验收记录

Windows、Node 24、Python 3.12、Edge、临时 Docker MySQL 8.4、WSL Linux。项目虚拟环境在 backend 下执行 python -B -m pytest -p no:cacheprovider --isolated-mysql --ignore=tests/test_qwen_trial.py --ignore=tests/test_course_run.py，192 通过，7 项数据库故障注入按范围跳过，45.80 秒。前端 npm.cmd run build 及 npm.cmd test 20 通过，原有 Trend 分块警告仍在。后端 --help 显示新增开关，单独启用诊断但缺少账号与费用限制时拒绝启动。

- 上述隔离参数单独运行 tests/isolated_assistant.py -s，1 通过，52.50 秒。Edge 真实网页、回环 503 和证据回查，模型由本机 HTTPS 夹具发送分段 SSE。确认首段显示时尚无终帧；回查 E2 对应最终检查；追问仅在勾选后包含前文与 CPU、内存；取消第三次生成后不保留片段。已验证篡改预览、伪造历史、跨账号、取消先到拒绝，连接完成后撤销策略时模型端未收到 HTTP 请求。脱敏预览 output/previews/assistant/model-analysis-390.png 仅本机保留。
- 同参数单跑 tests/isolated_command_model.py -s，1 通过，36.86 秒。共用费用控制改动后真实 WSL uptime、df、free、ss、ps 均退出 0，分别返回 1、20、1、6、36 行。模型模拟，中文语音为合成音。另测命令在发送前撤权不发包。
- 供应商真实请求 0，新增费用 0。未连接原数据库或历史实验账本。未验证线上模型实际支持率、真人收音、长期运行、独立持久部署。短时本机协议联调不能替代上述验收。

### 固定本机控制台

真实 Chrome 多尺寸、Edge 状态回归、临时 MySQL 引导及五条 WSL 命令的结果和限制见专项记录。 [专项记录](reviews/Portal.md)

[助手独立滚动与真实命令回归](reviews/Portal.md#运维助手二次调整)完成。

### 本机中文自由听写

Windows PowerShell 5.1 合成非口令中文“今天天气很好我们去公园散步”经本机听写得到原文，标记需核对。Edge 合成麦克风验证追加且不自动发送，隔离 MySQL 与 WSL 命令、边界及授权测试通过。前端构建与 21 项测试通过。真人麦克风准确度未验收。

### SenseVoice 本机识别

i7-13700H。相同 Windows 中文合成音频，8 条自由听写逐字一致数，SenseVoice 8，Windows 5。示例“我想知道哪些端口正在监听”，Windows 把“监听”写为“舰艇”。热推理 48～63 毫秒，独立进程一次含校验与加载约 1.79 秒。非真人准确率。前端 22 项及构建通过。隔离 Edge、WSL、临时 MySQL 与语音边界、授权共 5 项通过。安装脚本在已有资源上复验，未实测全新机器。


### 千问工具选择

Windows PowerShell 5.1 脚本解析通过。Node 24 前端构建和 22 项测试通过。临时 MySQL 下 test_command_model、test_accept_scope、test_portal 共 18 项通过。isolated_command_model 单独通过，详见 [复核](reviews/Portal.md#千问工具选择)。

### 网页模型配置

前端 npm run build 和 npm test（22 项）通过。后端使用 --isolated-mysql 和独立临时目录，test_command_model、test_accept_scope、test_portal、test_model_analysis 共 31 项通过。isolated_models.py 和 isolated_command_model.py 各单独通过一项。详见[安全复核](reviews/Model-center.md)。

### 模型配置页面一致性复测

移除单页 1110px 限宽，采用工作台共享内容区和正文字号。Node 24 构建、22 项前端测试及 isolated_models.py 通过。Edge 在 1920、2560、1366、1024、390 宽度检查内容对齐和横向溢出，人工检查 1920 深色和 390 浅色截图。18443 全新 Chrome 会话未添加证书豁免，返回 secure，实际证书与项目证书匹配，加载修订后的静态资源。用户日常 Chrome 显示红色警告，原因未确认，禁止据新会话结论输入敏感信息。
