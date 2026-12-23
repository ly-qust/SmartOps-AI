# 实验手册

M1.3 前置实验沿用 L1 两点差分与 L2 证书验证。新增练习与企业方案对比见 [专项手册](learning/M1.3.md)。

<a id="replay-lab"></a>

## M1.3 第 1 课 · 按批次统计发送尝试

**目标**　区分发送尝试和不同的采样批次。这里把同一个 Agent 绑定下的两个批次号简写为 A 和 B。相同字母表示原样重发，数组的每个元素代表一次发送尝试。不同绑定、内容冲突和实际入库不在这个示例中。

**先预测，后验证**　如果第一次 A 没收到响应，Agent 又发了原来的 A，随后发了 B。先写下预计会看到几行，每行代表什么。

在 Windows PowerShell 的项目根目录 `D:\project\SmartOps-AI` 运行下面一行。命令只处理内存中的示例，在其他目录也可运行。无需管理员权限、网络、数据库或密码，不修改文件和服务。

```powershell
@('A', 'A', 'B') | Group-Object | Select-Object Name, Count
```

- `@(...)` 构造按顺序排列的数组。竖线把左侧结果交给右侧命令。[Group-Object](https://learn.microsoft.com/zh-cn/powershell/module/microsoft.powershell.utility/group-object?view=powershell-5.1) 按相同值分组。`Select-Object` 只显示组名和组内条数。
- 预期看到 Name、Count 两列。每个不同的字母各占一行，Count 合计等于输入元素总数。表格空格和列宽不影响判断。只统计重复情况，不执行数据库写入或验证并发。
- 若提示命令不存在，确认窗口为 PowerShell，提示符通常以 PS 开头。若出现续行提示，按 Ctrl+C 退出未完成输入，检查英文引号、括号和两处竖线。不要在 Ubuntu 或 cmd 里粘贴。
- **停在这里**　只反馈实际分组结果和一句解释。如果最终只看见 A 和 B 两个批次，能否推断 Agent 只发过两次？反馈后更新 [个人学习进度](learning/PROGRESS.md#current)，再结合源码验证。

<a id="queue-lab"></a>

## M1.3 后补实验 · 腾出空位后还会淘汰吗

第 1 课反馈后再做。先用纸笔画容量为 2 的队列，初始为 A、B。分别推演“先取一批再追加 C”和“先追加 C 再取一批”，写下取走、被淘汰、剩余的编号。

在 Windows PowerShell 的项目根目录运行。使用已有 Agent 虚拟环境，`-B` 关闭字节码写入，`-p no:cacheprovider` 禁用测试缓存，`-v` 显示用例名。只在内存里操作合成编号，无需启动 WSL、服务器或数据库。

```powershell
& .\agent\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider -v agent/tests/test_pending.py
```

预期四项通过。路径无效先核对工作目录和项目虚拟环境。超时请保留失败用例与断言，先检查等待和唤醒顺序。结合 [队列源码](../agent/smartops_agent/pending.py) 解释为什么程序不能在锁内等 HTTP。反馈纸笔推演与实测摘要，再登记个人进度。

<a id="delivery-lab"></a>

## M1.3 后补实验 · 同一批发送两次该怎么计数

个人实操留待第 1 课和队列练习之后。先预测首次发送超时、第二次收到 200 且标记重复时，尝试数、确认数、未知数和退出码各是多少。

Windows PowerShell 在项目根目录运行。使用项目 Python，`-B` 与 `-p no:cacheprovider` 禁止写入字节码和 Pytest 缓存，`-s` 显示输出，`--log-cli-level=INFO` 显示汇总。只执行一个内存 HTTP 测试，无需访问网络、数据库或身份文件。

```powershell
& .\agent\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider -s --log-cli-level=INFO agent/tests/test_delivery.py::test_timeout_then_duplicate_is_one_confirmation
```

预期一个测试通过，查看 `delivery` 行核对自己的预测。Pytest 的退出码说明断言是否通过，Agent 的退出码看汇总中的 `exit_code`。未找到用例时核对目录、项目解释器和文件名。若断言失败，先对照 [回执字段](CONTRACTS.md#agent-delivery) 和 [重试循环](../agent/smartops_agent/transport.py#L133)。复述如果第二次改成 401，为什么第一次的写入结果仍不确定。

<a id="concurrency-lab"></a>

## M1.3 后补实验 · 三个请求能写出几份数据

先画出同一绑定三个等价快照的时间线。预测哪个请求获得绑定锁、哪个能插入、后两个应看到什么，再对照 [同步点](../backend/tests/test_snapshot_concurrency.py#L48) 和 [数据库断言](../backend/tests/test_snapshot_concurrency.py#L88)。

仅在获准创建、迁移与回收一次性测试库时，在 Windows PowerShell 项目根目录运行。需项目后端虚拟环境、本机已运行的 Docker Desktop 和 Compose 固定摘要的 MySQL 8.4 镜像。无需启动原 MySQL 容器或其他项目服务。

```powershell
Push-Location backend
try {
    & .\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider --isolated-mysql -qs --tb=short tests
} finally {
    Pop-Location
}
```

`Push-Location` 切入后端，`finally` 恢复目录。`-B` 与 `-p no:cacheprovider` 禁止写字节码与测试缓存，`-qs` 简报并显示同步观测，`--tb=short` 缩短异常堆栈。末尾改为 `tests/test_snapshot_concurrency.py` 可仅跑专项。提交测试不接受原开发库作为替代。

`--isolated-mysql` 使用随机回环端口、临时身份与内存数据目录。数据库容器上限 1 GiB，本地镜像缺失时直接失败。结束时仅回收该次测试资源。若进程被强杀，应先只读核对带 `smartops.test=concurrency` 标签的容器和项目临时目录，确认归属与授权后再处理。

只开隔离库时预期 55 项通过，7 项故障实验跳过。其中并发专项 18 项。每轮等价请求输出三个不同连接，状态码排序后为 200、200、201。若看到 1213，查看报告中的索引锁摘要。若同步点超时，先检查连接数、SQL 匹配位置和前置错误。跳过或超时均不能算作验证通过。复盘时解释为什么一个主表唯一键无法单独证明设备、审计和归档待办都正确。

<a id="recovery-lab"></a>

## M1.3 后补实验 · 同一个 503 背后可能有两种提交结果

先预测连接在提交前断开、提交后驱动丢失确认时四张表的变化。阅读 [故障注入位置](../backend/tests/test_database_recovery.py#L71)，对照 [验收记录](TESTING.md#mysql-recovery)。

仅在获准新建、暂停、恢复并回收临时容器及中断其中测试连接后运行。沿用上节环境，Agent 虚拟环境也须已准备好。Windows PowerShell，项目根目录。

```powershell
Push-Location backend
try {
    & .\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider --isolated-mysql --mysql-faults -qs --tb=short tests/test_database_recovery.py
} finally {
    Pop-Location
}
```

新增开关 `--mysql-faults` 明确启用断连和暂停实验，必须配合隔离库。末尾路径指定七个专项测试，换成 `tests` 可执行后端全量。检查首次重试前四个增量，依次是快照、设备、归档待办和审计。预期提交前全为零，已提交时为 1、2、1、1。跳过不算通过。若异常，检查 Docker 状态、临时实例标签、Agent 环境的 psutil 和 503 耗时。强制终止可能打断清理，应先核实实例归属，切勿操作原项目容器。

<a id="revoke-lab"></a>

## M1.3 后补实验 · 撤销和上报谁先提交

先画出撤销先持锁、上报先持锁两种顺序，再预测持锁者回滚时会怎样。个人操作留待前序课程反馈后安排。

Windows PowerShell，项目根目录。沿用 [隔离库前提](#concurrency-lab)，仅在获准创建、回收临时 MySQL 并操作测试身份时运行。无需启用暂停或断连选项。

```powershell
Push-Location backend
try {
    & .\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider --isolated-mysql -qs --tb=short tests/test_revocation.py
} finally {
    Pop-Location
}
```

末尾路径只选撤销专项。`-qs` 简报并显示持锁方及两次响应，其他参数同并发实验。预期 16 项通过。日志中状态码按撤销、上报排列，不能用列顺序推断提交顺序。若没有观测到锁等待，检查 Docker 响应时间、Performance Schema 和测试同步点是否仍匹配 SQL，不得将超时视为通过。实验用合成身份和主机，不连接真实 Agent。对照 [审查记录](reviews/M1.3.md#revoke-race) 解释为什么撤销失败时需要重新确认状态。

## L0 · 本机磁盘与采样预算（M0 可运行）

**问题**　页面上的“剩余空间”和“可写空间”是否总能用总量减已用来代替？把采样周期从 15 秒改成 5 秒，保存相同天数的成本如何变化？

只读实验。使用当前目录所在文件系统，输出字节、百分比及理论行数。无需管理员权限、第三方包、网络、数据库或 Docker。Windows PowerShell 7 在项目根目录执行整个代码块，找不到离线解释器时停止。

```powershell
$pythonPath = uv python find 3.12 --offline
if ($LASTEXITCODE -ne 0) { throw 'Local Python 3.12 is required' }
@'
from datetime import datetime, timezone
from shutil import disk_usage

total, used, free = disk_usage(".")
assert total > 0 and 0 <= used <= total and 0 <= free <= total
print("observed_at", datetime.now(timezone.utc).isoformat())
print("total_B", total, "used_B", used, "free_B", free)
print("used_pct_of_total", round(100 * used / total, 2))
print("unaccounted_B", total - used - free)

def rows(hosts, period_s, days):
    return hosts * 86400 * days // period_s

for period in (15, 5):
    print("period_s", period, "rows_10_hosts_7_days", rows(10, period, 7))
assert rows(10, 5, 7) == 3 * rows(10, 15, 7)
'@ | & $pythonPath -I -B -
if ($LASTEXITCODE -ne 0) { throw 'L0 failed' }
```

**判读**　[shutil.disk_usage](https://docs.python.org/3.12/library/shutil.html#shutil.disk_usage) 返回本次所见的文件系统容量。先分别记录三项，再计算比例。预留块、配额或系统语义可能令差额非零，单次差额不足以诊断异常。Windows 当前盘的结果不代表待接入 Linux 主机，也不能直接代替 Linux 下 psutil 的 percent 口径。

理论输入为 10 台主机，每个周期每台写一行主机快照，连续 7 天无丢包。15 秒得 403,200 行，5 秒得 1,209,600 行。设备明细、索引、备份和事务开销另算。这是容量算术，不能推断 MySQL 可承载的吞吐。实测记录见 [TESTING](TESTING.md)。

**作者练习**　隔一分钟再做一次。解释两次百分比相同是否说明磁盘完全没有写入。把理论主机数调到 20，写下采样周期和保留天数分别翻倍时的行数变化。不要填充磁盘来制造变化。

## L1 · 独立 Linux 采集与归档（M1.1）

在项目根开始。先读 [环境复核](DEPLOYMENT.md)。脚本仅用标准库，无需 root、数据库、Docker 或网络服务。

**Windows PowerShell，已运行的 WSL2**。以下命令读取 Linux 的 `/` 而非 Windows 项目盘。`-I` 隔离 Python 环境，`-B` 禁止写字节码，`--count` 指样本数，`--interval` 指相邻采样之间的等待秒数。归档命令只写新的私有批次目录。

```powershell
$py = uv python find 3.12 --offline
$samples = wsl.exe -d Ubantu2 -- python3 -I -B experiments/l1_linux.py --count 4 --interval 2
if ($LASTEXITCODE -ne 0) { throw 'Linux sampling failed' }
$samples | ForEach-Object { $_ | ConvertFrom-Json } | Format-Table index,cpu_pct,elapsed_s,load
$samples | & $py -I -B experiments/archive_disk.py --source-id lab-wsl --scope wsl2
& $py -I -B -m unittest discover -s experiments -v
```

**Windows PowerShell 5.1 或 7，独立 Ubuntu 虚拟机**。只有已授权并已核对 SSH 指纹时才执行。输入现有用户名和地址，密码只在本机 SSH 提示中输入。SSH 的 `-T` 禁止伪终端，Python 的 `-` 从管道接收源代码。只读盘点与采样分开，避免其他命令输出混入 JSON。格式参数不含空格以兼容旧版 PowerShell。失败时停止该步，不添加 sudo，不绕过指纹验证。

```powershell
$target = Read-Host 'SSH user@host'
ssh -T -o StrictHostKeyChecking=yes $target 'docker context show; docker ps -a --format={{.Names}}:{{.Status}}; systemctl is-active netdata'
$samples = Get-Content -Raw -Encoding utf8 experiments/l1_linux.py | ssh -T -o StrictHostKeyChecking=yes $target 'python3 -I -B - --count 3 --interval 2'
if ($LASTEXITCODE -ne 0) { throw 'SSH sampling failed' }
$samples | ForEach-Object { $_ | ConvertFrom-Json } | Format-Table index,cpu_pct,elapsed_s,load
$py = uv python find 3.12 --offline
$samples | & $py -I -B experiments/archive_disk.py --source-id lab-vm --scope vm
```

**Ubuntu 本机终端，有项目副本时**。在相同挂载点和时间段对照系统工具。没有项目副本时仅运行最后四行即可。

```bash
python3 -I -B experiments/l1_linux.py --count 3 --interval 2
cat /proc/loadavg
free -b
df -B1 /
ip -s link
```

**看结果**。首行 cpu_pct 和差分速率为空。后续 cpu_ticks 前八个累计值差分，剔除 idle 和 iowait；网络用同一接口字节差除以 elapsed_s。内存的 Cached 不是 free 的 buff/cache 合计。df 可用字节对照 root.available_B。`.local/research/<批次>/` 中 disk.jsonl 只保留磁盘子集，manifest.json 记录来源、范围、粒度、缺测和 SHA-256。received 应与 expected 对照。long_intervals 标记真实间隔超过计划 1.5 倍的样本对。无清单的目录不作为有效归档。

### 可选手算与未来联调

1. **独立采样**。在该 Linux 内，若已有 Python 3，先运行下列只读片段。选同一个网络接口，间隔约两秒。记录实际时间差、字节差和速率，不生成额外流量。
2. **对照**。用 `df -B1 /`、`free -b`、`ip -s link` 在相近时刻记录快照。对照 [指标字典](METRICS.md) 解释预留空间、缓存和累计计数器。工具缺失时记录未测，勿修改系统。
3. **开发后联调**。用锁定环境的 psutil 复测，同一时间窗、同一挂载点和接口与控制台对照。在新建测试主机上签发一次性凭证。注册后记录脱敏的采集时间、接收时间、批次号和读回结果。确认首个差分值缺失、同批重传不重复。
4. **断联实验**。只暂停本次测试客户端发送，不关宿主、网络或原服务。按默认 15 秒心跳观察 45 秒边界和超过 45 秒的差异。恢复心跳但暂不上报指标，再恢复指标，验证在线与陈旧可以并存。撤销测试凭证后请求应被拒绝，审计中不含凭证明文。

```bash
python3 -I -B - <<'PY'
from pathlib import Path
from time import monotonic, sleep

interfaces = sorted(p for p in Path('/sys/class/net').iterdir() if p.name != 'lo')
if not interfaces:
    raise SystemExit('no non-loopback interface')
counter = interfaces[0] / 'statistics' / 'rx_bytes'
first, start = int(counter.read_text()), monotonic()
sleep(2)
second, end = int(counter.read_text()), monotonic()
delta, elapsed = second - first, end - start
print(interfaces[0].name, first, second, elapsed,
      delta / elapsed if delta >= 0 and elapsed > 0 else None, 'B/s')
PY
```

成功标准是能用原始数据独立复算速率。接口消失、读取被拒或计数器回退时记录原因，不补零。第 3～4 步依赖未来实现，当前没有可调用的 API。

## L2 · 从零复现开发环境（M1.2）

仅用于本项目专属环境。以下各终端从项目根开始。当前机器已初始化，已运行的进程不重复启动。首次在其他机器使用时核对 Docker 本机上下文、`smartops-dev` 资源名、13306/18000/15173 端口和磁盘空间，发现冲突立即停止，不能接管已有卷。需准备 Python 3.12.13、uv 和可用的 Linux Docker 引擎。镜像在 Compose 固定摘要，本机已有镜像。

**Windows PowerShell A，依赖与数据库**。`--locked` 要求清单与锁一致；首次初始化仅在新卷执行 SQL，运行账号无迁移权限。`--wait` 等待可登录；Compose 健康不代表迁移已完成。安装前先检查私有目录访问权限。`.env.example` 只示范资源限制，使用默认值无需复制。

```powershell
uv --directory backend sync --locked
uv --directory agent sync --locked
uv --directory backend run --locked python ../deploy/init_dev.py
docker compose config --quiet
docker compose up --wait --wait-timeout 100 mysql
docker compose ps
uv --directory backend run --locked alembic upgrade head
uv --directory backend run --locked alembic current
uv --directory backend run --locked pytest -q
uv --directory backend run --locked python -m app
```

M1.2 历史结果为 healthy、`0001_archives (head)` 和 HTTPS 18000。M1.3 的 head 为 `0002_monitor`，新版启动和授权请继续看 L3。迁移先验证库名、8.4 版本与专属随机标识。禁止向其他数据库试跑。Windows 与 WSL 不能共用同一个 venv。

**Windows PowerShell B，控制台**。在专门的终端中点加载脚本，首次仅下载项目目录中的 Node 24 Windows x64 官方 ZIP 并校验摘要，变更仅影响这个会话。`npm ci` 为本项目重新安装锁定依赖，运行中的前端无需重装。最后一条保持运行。

```powershell
. ./deploy/node24.ps1
Set-Location frontend
npm.cmd ci --ignore-scripts --no-audit --no-fund
npm.cmd audit
npm.cmd test
npm.cmd run build
npm.cmd run dev
```

**Windows PowerShell C，独立 HTTPS 最小实验**。直接请求 API 再经过 Vite 代理。live 只判断 API 是否响应，ready 会查询数据库。空卷仅完成初始化、尚未迁移时预期 live 200、ready 503。升级后两者应为 200。已迁移的库无需回退。`check_tls.py` 还会验证错误信任或错误主机名被拒绝。E2E 需本机已有 Edge，测试使用临时进程并限定开发叶证书公钥，详见 [安全说明](SECURITY.md)。

```powershell
curl.exe --cacert .local/tls/ca.pem -i https://127.0.0.1:18000/health/live
curl.exe --cacert .local/tls/ca.pem -i https://127.0.0.1:15173/health/ready
uv --directory backend run --locked python ../deploy/check_tls.py
. ./deploy/node24.ps1
Set-Location frontend
npm.cmd run test:e2e
```

普通浏览器若提示不受信任，先核对 `Get-FileHash .local/tls/ca.pem`。仅对能够隔离信任的测试配置导入这个公有 CA。若浏览器共用 Windows 系统根库，改用上面的命令或 Playwright，勿把私钥导入浏览器。无需更改系统证书设置。

**Linux 终端 D，Agent 独立实验**。需有项目副本、uv 与 Python 3.12.13。下面第一组适用于原生 Linux 独立检出。第二组是本机现有 WSL 环境专用，二选一。自检只读本机，不发包。

```bash
cd agent
uv sync --locked
uv run --locked pytest -q
uv run --locked python -m smartops_agent --check
```

```bash
cd /mnt/d/project/SmartOps-AI
export UV_PROJECT_ENVIRONMENT="$PWD/.local/agent-linux"
export UV_PYTHON_INSTALL_DIR="$PWD/.local/python-linux"
export UV_CACHE_DIR="$PWD/.local/uv-cache-linux"
export PATH="$PWD/.local/uv-linux/bin:$PATH"
cd agent
uv run --locked pytest -q
uv run --locked python -m smartops_agent --check
```

应看到四项 available 和 ready。partial 需检查字段权限，unsupported 表示非 Linux。手动启动的本项目 API、Vite 可以在各自终端按 Ctrl+C 结束。保留专属数据库卷与私有目录，勿操作原有实验服务。

## 后续独立实验题目

| 阶段 | 实验与产物 |
| --- | --- |
| M2 | 用隔离的自有 HTTP 服务回放正常、失败、重试、维护、恢复，手算可用率和通知数 |
| M3 | 在新建测试服务中写入无敏感价值的标记，核对分页、脱敏和无权用户拒绝 |
| M4 | 给只读工具输入含伪指令的测试日志，核对模型轨迹与后端拒绝记录 |
| M5 | 冻结一段已授权的历史，按时间切分，对比朴素预测和移动平均，再扩展模型 |
| M6 | 重复提交同一巡检，在隔离目标模拟响应丢失，验证不会重复变更 |
| M7 | 在专用测试账户检查主机指纹不一致、会话到期和越界路径拒绝 |
| M8 | 用独立空环境恢复备份，比对记录数、权限和读回结果 |

各实验开始前补齐可独立运行的最小例子、预期和清理范围。未运行的项目不登记为通过。

## L3 · 从本机采样到短窗读回

### 1. Linux 独立采集，无需平台和密钥

按 L2 设置 WSL 的独立虚拟环境，或在已有 uv 与依赖的 Linux 检出中进入 agent。以下命令只读本机，--count 限点数，--interval 单位秒。第一条 CPU 和各网卡速率为 null 与 warmup。比较后两条累计差与 B/s，采样间隔用真实单调时间。df 以字节显示普通用户可用空间，free 关注 available，ip 显示逐接口累计计数。

```bash
uv run --locked python -m smartops_agent --sample --count 3 --interval 15
df -B1 /
free -b
ip -s link
```

### 2. Windows PowerShell，先确认开发入口

当前开发入口已更新。若旧进程仍占端口，应先核实归属，不能重复启动或停止其他服务。以下命令均从项目根开始。已完成迁移、授权时，只需校对 current，无需重复操作。

```powershell
docker --context desktop-linux compose -p smartops-dev ps
Get-NetTCPConnection -State Listen -LocalPort 18000,15173,13306
uv --directory backend sync --locked
uv --directory backend run --locked alembic current
```

**终端 A**。仅在本项目 MySQL 8.4 实例已就绪且身份一致时升级。grants 会通过项目容器为开发账号添加限定表的 DML，未授权的其他实例不可运行。首次自建管理员时将 myadmin 换为个人登录名，密码在提示中输入两次，勿贴回聊天。已创建的账号跳过该步。

```powershell
uv --directory backend run --locked alembic upgrade head
uv --directory backend run --locked python -m app.grants
uv --directory backend run --locked python -m app.admin myadmin
uv --directory backend run --locked python -m app
```

**终端 B**。只在当前 shell 选择项目 Node 24。干净检出在 frontend 中先用 `npm.cmd ci --ignore-scripts --no-audit --no-fund`，已有一致依赖时跳过重装。dev 载入 vite.monitor.ts，使用公有 CA 验证上游。

```powershell
. ./deploy/node24.ps1
Set-Location frontend
npm.cmd run dev
```

**终端 C**。运行 `uv --directory backend run --locked python ../deploy/check_tls.py`，期望 4 次 HTTP 200 与 4 次预期 TLS 拒绝。核对证书信任后在 https://127.0.0.1:15173/ 登录，主机管理 → 添加主机 → 选实际范围和 15 秒 → 详情 → 签发注册码。独立 VM 按 [部署手册双端检查](DEPLOYMENT.md)，不要把 WSL 身份移给 VM。

### 3. 授权 Linux 环境，限时上报与恢复

以下用于已配置的 Linux 检出和获准的通道。示例 URL 仅适用于已建立的 B 隧道，公有 CA 放在受控路径。若使用 vm_lab.py 首次接入已自动完成，不要重复注册。标准输入只用于注册。使用 Bash 的隐藏输入，避免秘密出现在历史、参数、日志和截图中。

```bash
read -rs -p "Enrollment: " ticket
printf '%s\n' "$ticket" | uv run --locked python -m smartops_agent --run --enroll-stdin --duration 660 --state-dir "$HOME/.smartops-m13" --url https://127.0.0.1:18443 --ca "$HOME/ca.pem"
unset ticket
```

注册后以服务器配置周期为准。第一次快照 201，重试同批 200。结束后超过 45 秒刷新应看到离线，15 秒采样时最新点也会陈旧。恢复必须保持 Agent 原有 URL 和状态目录，省略 --enroll-stdin。若使用 vm_lab.py，需经同一转发许可重开限时隧道，Windows 终端运行 `ssh -N -T -o StrictHostKeyChecking=yes -o ExitOnForwardFailure=yes -R 127.0.0.1:18443:127.0.0.1:18000 user@host`，替换为核准目标。仅在 Ubuntu 的本次 Lab directory 执行以下恢复命令。

```bash
export PYTHONPATH="$PWD/agent:$PWD" PYTHONNOUSERSITE=1
.local/python-linux/cpython-3.12.13-linux-x86_64-gnu/bin/python3.12 -B -m smartops_agent --run --duration 90 --state-dir "$PWD/identity" --url https://127.0.0.1:18443 --ca .local/tls/ca.pem
```

确认 seq 延续且第一点重新 warmup。结束后在开启本次隧道的终端按 Ctrl+C 关闭它。检查浏览器 5/15/60 分钟、重载、切换设备、缺口断线和退出。排错先看身份、时差、HTTP 状态与 request_id，不要提供密码、Cookie、注册码、私钥、身份文件或完整 HAR。

### 4. Windows PowerShell，研究留存

```powershell
backend/.venv/Scripts/python.exe -m experiments.register_archives
```

每次处理所有来源中最多 1000 个已提交待办，重复至返回 (0, 0)。若要标记人工事件，在包含该事件的**首次**导出命令追加 `--host 主机UUID --event resume --at 带时区的实际时间`。可选 pause、resume、capacity_change、lab_start。只有同主机段内的事件会写入，跨段或段外事件另记私有实验日志。对照 `.local/research/<archive_id>/manifest.json` 和 `Get-FileHash -Algorithm SHA256` 计算的 disk.jsonl 摘要与数据库登记，不按行序拼接不同段。

长期运行默认关闭。作者选定来源、保留预算和备份位置后才安排每日限时运行。--duration 取 5～86400 秒，Ctrl+C 只结束该实验 Agent，内存待发可能丢失。15 秒周期每日理论 5760 点，按首批 52 点共 18614 B 粗估每主机每天约 1.97 MiB、90 天约 177 MiB，仅含磁盘 JSONL。另计清单、快照、设备、索引、日志和备份。容量不足、主机变动或授权终止时暂停并登记，保留原文件。

未配置常驻任务或自动删除。恢复时先查来源、时间、行数、摘要和批次唯一性，再核对队列。数据库提交失败会遗留未登记文件，不可直接当作研究输入。待办可从保留的快照重新导出。已登记段丢失优先从私有备份恢复并验摘要，原始库与备份同时丢失无法恢复。尚未实测灾备。

## L3 补充 · 复核独立 VM 证据

无需再次连接 VM 即可核对已登记的原始磁盘段。Windows PowerShell 在项目根执行下列命令，需专属 MySQL 可读、本地归档仍在。程序仅选择 Ubuntu-VM 中最新的 vm 范围根盘段，并核对数据库登记、JSONL 和设备行。

```powershell
uv --directory backend run --locked --offline python -m tests.verify_vm
```

确认摘要、主机与绑定、挂载点、文件系统身份、周期、批次、UTC 双时间、根盘指标、质量和实际点数一致。首尾跨度至少 10 分钟，间隔不能超过计划周期的 1.5 倍。该命令专门验证这次连续实验，单独的不足 10 分钟短段会被拒绝，不能当作通用归档健康检查。

阅读 [VM 专用会话](../backend/tests/vm_session.py) 中的 command、BRIDGE 和 run。SSH 只转发 API 端口，相同的 HTTPS 会话通过 VM 回环和属主专用套接字，到 Windows 端才终止。专用会话调用已有的 vm_lab.REMOTE，注册密钥经管道输入。没有 SSH 登录权限时仍可使用当前归档学习。独立 VM 需要重新实验时按 [部署手册](DEPLOYMENT.md) 核对新的授权和绑定。

在已有的授权实验期间，Windows PowerShell 的另一终端可实时核对界面。先确认该次临时测试管理员有效及真实 VM 至少已有两次采样。SMARTOPS_VM_PHASE 的 online 断言要求在轮询期间看见新数据，离线阶段改为 offline，其断言要求保留历史且显示陈旧。默认不用实验管理员登录个人账户。

```powershell
. ./deploy/node24.ps1
$env:SMARTOPS_TEST_URL='https://127.0.0.1:15173'
$env:SMARTOPS_VM_PHASE='online'
Set-Location frontend
npm.cmd run test:e2e -- --grep "independent VM"
```

实验管理员会在 SSH 结束时停用。停采超过 45 秒之后，用有权限的用户检查离线与陈旧。若要自动复验离线页面，只能在专属开发库另行使用短时测试身份，结束时执行 `python -m tests.live_lab --retire`。临时凭证撤销后没有当前绑定，主机状态转为未知，原始历史保留。

## M1.3 · 监控页异常复验（作者待补）

Windows PowerShell 在仓库根目录执行。前提是已有项目 Node 24、前端锁定依赖和 Edge。先确认本地 SDK 存在，缺失时停止，本实验不安装组件。

```powershell
if (!(Test-Path .local/tools/node-v24.24.0-win-x64/node.exe)) { throw '缺少本地 Node' }
. .\deploy\node24.ps1
Set-Location frontend
npm.cmd test
npm.cmd run build
node.exe node_modules/@playwright/test/cli.js test e2e/monitor-states.spec.ts --workers=1 --timeout=16000 --output=test-results/monitor-states
```

点加载脚本只在当前终端选择工具链。先检查序列缺口，再做类型检查并更新 dist，构建失败先修复再继续。最后只选 [异常用例](../frontend/e2e/monitor-states.spec.ts)，单工作进程、每例上限 16000 毫秒，输出限定在专项目录，覆盖同名测试截图。浏览器拦截请求，使用测试主机和固定时间，无需登录、服务或数据库。预期 4 个单测与 6 个浏览器用例通过。启动失败检查 Edge 安装和工作目录，曲线异常检查构建是否最新、画布与设备参数。

先只看 missing.png，再读前两条用例。独立解释为什么 ens33 消失时不能画 eth1 的线，为什么恢复后 0.0 B/s 是有效值。个人反馈前不调整学习等级。

<a id="m13-gate"></a>
## M1.3 综合回归（作者实操后补）

Windows PowerShell，仓库根目录。先按上节完成构建与前端专项，返回仓库根目录。需已有 Ubantu2、项目 Python 环境、Node 24、Edge、开发证书和本地 MySQL 8.4 镜像。数据库故障与回收操作仅限另获授权的隔离回归。

```powershell
wsl.exe -d Ubantu2 --exec sh -c 'cd agent && ../.local/agent-linux/bin/python -B -m pytest -p no:cacheprovider tests -q && cd ../experiments && ../.local/agent-linux/bin/python -B -m pytest -p no:cacheprovider test_l1.py -q'
. .\deploy\node24.ps1
Push-Location backend
try {
    .\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider --isolated-mysql --mysql-faults -qs --tb=short tests
    if ($LASTEXITCODE -ne 0) { throw '后端回归失败' }
    .\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider --isolated-mysql -qs --tb=short tests/isolated_web.py
} finally { Pop-Location }
docker ps -a --filter label=smartops.test=concurrency --format '{{.ID}}'
```

WSL 在指定发行版执行 Agent 和 L1 测试。Python 的 -B 与禁用缓存选项减少写盘，-qs 保留关键输出，--tb=short 缩短失败栈。第一轮允许终止测试连接和暂停临时实例，第二轮必须独立运行，使用新空库、临时回环 HTTPS 和前端 dist。两者都自动回收本次资源，不访问项目原库。应分别看到 34、3、64 和 1 项通过，最后一项内含 3 个 Edge 用例。最后查询通常无输出，若有残留先核对归属。未观察到等待时检查 Docker 与 Performance Schema，TLS 异常检查开发证书和地址，禁止关闭验证。

<a id="m14-access"></a>
## M1.4.1 · 运维人员的动作与主机范围

Windows PowerShell，项目根目录。假设运维人员仅获主机 A 的读取权。先预测读取和签发注册码的四种结果，再运行。

```powershell
$grants = @('A')
$actions = @('read', 'enroll')
foreach ($hostId in 'A', 'B') {
    foreach ($action in $actions) {
        $allowed = ($action -eq 'read') -and ($grants -contains $hostId)
        "$hostId $action $allowed"
    }
}
```

两个 foreach 枚举主机和动作。-eq 判断动作，-contains 判断授权列表是否包含主机，-and 要求同时成立。预期四行且只有一项允许。若出现续行提示，检查英文引号与花括号。仅使用终端内存中的教学数据，不接触数据库或凭证。该示例只演示运维人员的默认策略。请反馈四行实际输出并解释 A 的两种动作为何结果不同。

<a id="m141-regression"></a>
## M1.4.1 工程复验

Windows PowerShell 项目根目录，已有项目 Python、Node、前端依赖、开发证书、Edge 和 Docker 本地镜像。仅在获得独立临时库和临时账号授权后执行。按顺序逐条运行，失败先停止检查。

```powershell
. .\deploy\node24.ps1
Set-Location frontend
npm.cmd test
npm.cmd run build
node.exe node_modules/@playwright/test/cli.js test e2e/monitor-states.spec.ts --workers=1 --timeout=16000 --output=test-results/monitor-states
Set-Location ../backend
.\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider --isolated-mysql -q --tb=short tests/isolated_roles.py
.\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider --isolated-mysql -q --tb=short tests
.\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider --isolated-mysql -q --tb=short -s tests/isolated_web.py
Set-Location ..
```

前端单工作进程、单例 16 秒上限，更新 dist、测试结果和同名回归截图。后三条各自启动并回收独立空库，禁止合并迁移和浏览器用例。-B 与 no:cacheprovider 限制缓存，-q 和 --tb=short 精简报告，-s 显示浏览器输出。依次验证回退、业务与临时回环 HTTPS，结果对照[测试记录](TESTING.md#m141)。遇到拒绝降级先核对测试账号，浏览器异常检查证书、工作目录和构建，勿关闭校验。

<a id="m1-readback"></a>
## M1 收尾 · 一次只练一个问题

先完成 [学习进度](learning/PROGRESS.md#current) 中未做的步骤。到达本节时，在已有 Linux 环境的 agent 目录执行一次 `PYTHONPATH=. ../.local/agent-linux/bin/python -B tests/compare_linux.py`。这条命令适用于项目内已有该私有解释器的 WSL2。PYTHONPATH 只给本次进程添加项目路径，-B 关闭字节码写入。脚本仅在本地读内核统计与 df，不需要凭证，不启动上报，约 5 秒。

先预测首帧 CPU 应为何值，再对照第二帧与 /proc/stat 的独立计算。CPU、负载和可用内存的读取时刻会有小差异。核心数量、容量、可用网卡的累计计数区间通过校验且进程退出 0 才算本次成功。若失败，先查解释器路径、Linux 权限、挂载范围和设备在两次读取间是否变化。只反馈差异及原因，不贴真实设备标识。

<a id="m2-lab"></a>
## M2 · 纸面重放一个故障

无需终端或环境改动。用纸笔模拟 30 秒一槽，连续三次失败触发，连续两次成功恢复。示例输入为 0、30、60、90 秒失败，120 秒成功，150 秒缺测，180、210 秒成功。60 秒后人工关闭，每次失败含一次重试。逐行写下连续计数、实测故障、人工状态和新增邮件数。判定时先合并同槽重试，缺测清零连续计数。若提前恢复，检查是否把人工关闭当成恢复，或跨过缺测累计成功。请保留推演表后续核对，个人尚未复演。

## M2 · 真实故障回放

[实测时间线与隔离实验](reviews/M2-recovery.md)。个人实操后补。先从第四次失败的截图解释为何人工关闭与活动故障同时存在，再核对恢复首点与确认时刻。

## M2 收尾

[最小日志个人验收](labs/M2-log-acceptance.md) · [实测与问题](reviews/M2-logs.md)。

<a id="m3-claim"></a>

## M3.1 · 旧读取器能否处理容器任务

作者选择后补。实验保留旧版错误响应场景，新版也应拒绝不匹配的类型。新版请求会额外携带本地类型和来源，Mock 故意忽略它们。正常情况下新版服务端会在分配前筛选。

Windows PowerShell，在项目根目录运行。Mock 代替 HTTP 客户端，故意返回旧版不支持的类型。空身份仅在内存中使用，无网络、数据库、凭证或真实日志访问。Python 的 -B 禁写字节码，末尾 - 从管道读脚本。

```powershell
Set-Location D:\project\SmartOps-AI\agent
@'
from unittest.mock import Mock
from smartops_agent.log_reader import poll

http = Mock()
reply = http.post.return_value
reply.status_code = 200
reply.raise_for_status.return_value.json.return_value = {"type": "containers.list"}
try:
    poll(http, {"token": ""}, "example", None)
except ValueError as exc:
    print("Agent:", exc)
print("requests:", [call.args[0] for call in http.post.call_args_list])
'@ | .\.venv\Scripts\python.exe -B -
```

预期出现 unexpected task，请求列表仅有 claim。若导入失败，检查当前目录和项目虚拟环境。若输出变化，核对 [poll](../agent/smartops_agent/log_reader.py) 类型分支。此实验只验证客户端。结合 [claim](../backend/app/log_reads.py) 中 commit 的位置，解释为什么旧客户端拒绝任务后，另一读取器不能立即接手。

## M3.2 · 后补复验

[隔离复验命令](reviews/M3.2.md)包含前置条件和影响。一次只核对一个对象。比较同一完整 ID 的镜像、端口和内存限制，再说明为何资源采样时刻与快照生成时间可以不同。未获单独授权时不在真实主机部署。

## M3.3 · 个人后补

[独立组件复验](reviews/M3.3.md)只读 WSL2 测试进程和固定单元。实验重点为说明首次采样、计数归零与进程退出的区别。工程代跑不记入个人验收。

## M3.3 正式链路 · 后补

[完整复验命令](reviews/M3.3.md#integration)与独立组件验证分开。留意浏览器请求、领取类型、实际 Linux PID 和数据库 claims 的对应关系。测试使用临时库，不更新原库。

## M3.4 · 可选后补实验

仅在个人学习恢复后进行。Linux Bash 在 agent 目录用项目虚拟环境执行 `.venv/bin/python -B -m pytest -q -p no:cacheprovider tests/test_log_search.py -k frozen_rows`。只创建隔离临时文件。先预测追加后正逆两种方向的行号，再核对用例均通过。若重复就查 index 与排序键，若轮转未报错就查文件身份和摘要。没有该环境时先核实项目解释器，勿对真实日志实验。

## M3.5 · 可选后补实验

Linux Bash、agent 目录。用项目虚拟环境运行 `.venv/bin/python -B -m pytest -p no:cacheprovider -q tests/test_exits.py`。只用本地样本与临时文件，不访问真实引擎。预测相同 ID 两次退出时哪些操作会继承，检查 project 是否在 die 后清除前次操作。失败先核对纳秒时窗和输入白名单。实机测试另行安排。

## M4.2 真实模型首轮

[北京百炼 Function Calling 实验](labs/M4.2-qwen.md)由作者完成首次隐藏输入与单题核对。个人掌握程度以实际反馈为准。


[M4.3 / M4.4 本地五命令和中文语音隔离回归](reviews/M4.3-local.md) 可全自动运行，无需真实密钥。


[M4.4 隔离复验](reviews/M4.4.md) 包含 503、流式输出、取消与切主机，无需付费调用。


[M4.5 本机启动、退出与课程体验](labs/M4.5-course.md) · [独立审查及 C01～C08 验收矩阵](reviews/M4.5.md)。原库迁移、真实模型扩展和正式部署均未授权。

### 控制台复验

按[本机说明](DEPLOYMENT.md#portal)登录，查看单机数据与工作台，验证退出后无法读取受限详情。 [专项记录](reviews/Portal.md)
