# 现有环境与隔离部署

2026-12-16 分阶段盘点。复现见 [实验手册](LABS.md)，实测见 [测试记录](TESTING.md)。

## M1.1 复核与 M1.2 落地

- Windows PowerShell 7.7，Git 2.51.2，默认 Python 3.8.10、uv 0.10.10、Node 25.0.0 和 npm 11.6.2。本轮复核时 C 盘可用 35,513,331,712 B，D 盘 108,805,644,288 B。开发环境使用 Python 3.12.13、项目级 Node 24.24.0 + npm 11.21.3。无系统级安装或全局版本切换。
- Windows Docker Desktop 当前可用，客户端和引擎均 29.7.2，Compose v5.4.0。WSL2 的 Ubantu2 为正在运行的 Ubuntu 26.04，系统 Python 3.14.4。另一发行版 Ubuntu 保持停止。WSL 的 docker CLI 与 Windows desktop-linux 返回相同引擎 ID。Grafana 与 Node Exporter 运行，Prometheus、Alertmanager、Blackbox Exporter 显示 Exited (127)。未操作这些容器，也未推断退出原因。
- WSL 根挂载点可用 1,018,187,849,728 B，是虚拟文件系统所见，不表示 Windows 实际拥有这些可用空间。独立 Ubuntu 虚拟机经已授权 SSH 连接，由作者交互认证完成 L1，截图显示根分区可用 26,254,618,624 B。虚拟机与 Windows 的 SSH 通路可用，反向 Agent HTTPS 仍待后续实测。SSH 隧道端口与平台服务端口分开。
- Windows 已有 3306/mysqld、3001/ssh，Docker Desktop 另显示 Grafana 发布 3000。本次先复核项目名、端口、网络、卷均无冲突，再创建 `smartops-dev_default`、`smartops-dev_mysql_data` 和 `smartops-dev-mysql-1`。镜像使用本机 MySQL 8.4.9 的摘要，未接管任何旧数据库。数据库仅发布 127.0.0.1:13306，API 18000 和 Vite 15173 同样只监听回环地址。
- `deploy/init_dev.py` 首次生成私有凭证及证书，已对本机 `.local/db`、`.local/tls`、`.local/research` 设置仅当前 Windows 用户继承访问。备份时必须加密保管。已有卷不得重新生成凭证配对；丢失时从原备份恢复。证书与凭证分离，`--rotate-tls` 仅用于主动轮换证书，需重启本项目开发进程并重新核验公有 CA。

## M0 历史快照（以下状态仅代表首次检查）

| 项目 | 本次所见 | 影响 |
| --- | --- | --- |
| 工作区 | Windows NT 10.0.26300，PowerShell 7.7.0。初始目录含隐藏项共 0 项，Git 2.51.2，当前路径不属于 Git 仓库 | 无旧代码或文档可合并，未执行 git init、提交或推送 |
| Python | 默认与 py 启动器为 3.8.10，uv 0.10.10 可用，另有 3.10.20、3.12.13、3.13.12。3.12 隔离解释器未找到 psutil | L0 使用 3.12.13 标准库。M1 创建项目环境，不改系统 Python |
| 前端 | Node 25.0.0、npm 11.6.2、pnpm 11.22.0。所查本地版本目录列出 16.9.1 和 25.0.0 | M1 单独准备 Node 24 LTS，不切换其他项目默认版本 |
| 数据库 | mysql 客户端 9.6.0，MySQL 服务运行，MySQL80 已停止，3306 由 mysqld 监听 | 客户端版本不能证明服务端版本。未登录、建库、改端口或停服务 |
| Docker | CLI 29.7.2，Compose v5.4.0，当前上下文 desktop-linux，Linux 引擎管道无法连接，Desktop 状态获取失败，com.docker.service 已停止 | 容器、镜像、网络、卷、项目和引擎版本均未核实。不能断言容器不存在 |
| Linux | WSL2 中两个用户发行版和 docker-desktop 均停止 | 未启动。真实采样优先选获得授权的独立 Linux 环境。WSL 数据标注虚拟化范围 |
| 其他 | 3001 由 ssh 监听。D 盘可见 Docker Desktop WSL 数据目录和两个 Nginx 1.22.x 目录 | 无法由进程名判断转发目标。未连端口、查转发参数、读取虚拟磁盘或改 Nginx 配置 |

在当前项目、父目录顶层和 D 盘 Docker、Nginx 目录有限深度内未找到相应 Compose、Prometheus、Grafana 实验配置。此次未扫描整机或其他项目内容。lab-nginx、uptime-kuma、Prometheus、Grafana、Netdata 的实际位置及运行状态均待复核。

## M1 前置复核

当原有 Docker Desktop 在用户许可下可用时，先确认上下文确属本机，再运行以下只读查询。名称和项目可能含隐私，仅在本地核对。若依旧不可用，继续独立 Linux 采样学习，容器联调标为阻塞。

```powershell
docker context show
docker version --format '{{.Server.Version}}'
docker compose ls -a
docker ps -a --format 'table {{.Names}}\t{{.Image}}\t{{.Status}}\t{{.Ports}}'
docker network ls
docker volume ls
Get-NetTCPConnection -State Listen | Where-Object { $_.LocalPort -in 18080,18000,15173,13306 }
```

<a id="m141"></a>
## M1.4.1 升级与回退（仅供授权维护窗口）

本轮只迁移了一次性库。新版就绪检查要求 0003_operator，旧版期望 0002_monitor。切换前核对实例、备份和恢复路径，暂停账号写入，协调后端、前端和迁移版本。不得对现有服务直接热切换。MySQL DDL 不能依赖普通事务回滚。

获授权后在 Windows PowerShell 的项目 backend 目录使用项目虚拟环境的 Python。先用 `python -m alembic current` 确认版本，再用 `python -m alembic upgrade 0003_operator` 修改角色列。核对 current、就绪、旧账号授权和三角色登录。若实例校验或版本不符立即停止。旧客户端可能把运维人员显示成观察者。账号引导工具 `python -m app.admin --help` 可检查 --role 选项，创建时本地交互输入密码，默认仍为管理员。无新增授权管理接口。

回退前停止账号写入，核实所有运维人员账号（含禁用账号）已按单独审批处置。仍有 operator 时降级主动失败，不自动改角色或删除用户。空缺确认后才可用 `python -m alembic downgrade 0002_monitor`，配套恢复前后端版本并核对旧授权。异常时保留现场并按已验证备份恢复。

- 先核对目标归属、监听端口、卷名和网络名。若存在旧实验，只记录经授权的只读对照方式。禁止复用旧凭证、加入旧网络、接管数据卷或重启目标。未授权时不发任何探测。
- 如果确认可用，M2 可在相同观察位置对照 Kuma 的时间线与自建检查，M7 比较 Prometheus、Netdata 与自研指标的范围和单位，Grafana 用于人工核对图表。未发现时使用隔离实验目标，不补造原有环境。

## 隔离拓扑

| 阶段 | 设计 | 验证 |
| --- | --- | --- |
| M1 开发 | 项目名候选 `smartops-dev`，新建独立网络和数据卷。MySQL 8.4 仅内部 3306，必要时仅映射回环 13306。API 回环 18000，Vite 回环 15173 同源代理。开发会话走本地 HTTPS | 端口、项目名、卷名前置重查，冲突换本项目配置。核对连接目标，禁止迁移已有数据库 |
| M1 联调 | 优先在同一隔离 Linux 环境运行服务与非 root Agent，通过本机回环 HTTPS 接入。异机接入仅经已批准的私有网络、证书和访问控制 | 回环只服务本机，不承诺异机可达。分别验证证书、权限、采集范围和数据读回 |
| M2～M7 | 独立授权测试服务，仅批准的地址可探测。预测训练与检索按需使用单独资源限额。写操作执行器独立隔离 | 无 LLM 时采集与告警可运行。无 Docker 或日志权限时返回不可用 |
| M8 私有交付 | Nginx 统一提供前端、API、SSE 与受控升级连接。默认只发布回环 18080 的 HTTPS，数据库不发布端口，调度器固定一个实例 | 在全新环境验证启动、健康检查、升级、备份恢复与回滚。公网部署另需授权 |

依据 [Compose 项目隔离](https://docs.docker.com/compose/how-tos/project-name/) 和 [端口发布](https://docs.docker.com/engine/network/port-publishing/) 设计。避免固定 container_name、外部公共卷和依赖已有服务。非 root、禁 privileged、按需只读文件系统、限制 CPU/内存、日志轮换、运行时注入密钥。应用账号仅业务表读写，迁移用单独账号。先校验配置与备份，再执行一次性迁移，再启动 API 和调度器。就绪检查应覆盖数据库和迁移版本，不依赖模型。

公开演示需使用另一套网络、数据库、密钥和明确标注的实验数据，关闭真实目标接入、真实终端、文件写入及变更执行。本阶段不部署。

## M1.3 · Windows 与独立 Ubuntu 的两种接法

12 月 17 日复核 Windows 的 VMnet8 与实验 VM 在同一私有网段，具体地址不入库。三个 Windows 防火墙配置文件均启用。API 18000、Vite 15173、专属数据库 13306 仅回环。此前作者从 Windows SSH 登录成功只证明到 VM 的方向。现有证书覆盖 localhost 和 127.0.0.1，不覆盖 VMnet8 地址。12 月 18 日已验证 B 的反向 HTTPS，直接路由接入未测。

| 方案 | 流向与收益 | 代价与边界 |
| --- | --- | --- |
| A 专用私网入口 | Ubuntu → VMnet8 的指定 IP 与项目专用端口 → 受限 HTTPS 入口 → API。适合多次实验和较长期运行 | 需明确批准绑定、仅允许目标 VM 来源的入站规则、新 IP 或 DNS 证书、新 Host 白名单及验证回滚。不公开 Vite 或 MySQL。未采用 |
| B 临时 SSH 反向转发 | Windows 发起 SSH，远端 127.0.0.1:18443 → SSH → Windows 127.0.0.1:18000，Agent 在 VM 主动建立端到端 TLS。复用回环 SAN 和现有 SSH 身份 | 选作短实验。需要转发授权、主机指纹和在线 SSH，会话断开转发消失。目标机本地其他用户也可能访问端口，仍须设备鉴权。端口连通不证明私网直连可用 |
| 正式部署目标 | 私网 DNS、受管 PKI、分离入口与源访问策略，Agent 主动出站 | 要有证书更新、网络审计和运维监控，不能依赖个人 SSH 会话或公开开发服务器 |

### 12 月 18 日实测的 B 方案

用户自行启动 Docker Desktop 和 VMware 虚拟机。对照宿主 VMnet8 的历史租约、VMware 配置和当前邻居信息确认客户机身份，再用已记录的 SSH 主机密钥验证。先确认专属容器名称、Compose 标签、镜像摘要、原卷及回环端口，再只对该已停止容器执行 `docker --context desktop-linux container start <核对后的容器ID>`。不运行 compose up、不重建、不切换上下文。API 与 Vite 的 live、ready 和业务代理已恢复。

实际使用 [vm_session.py](../backend/tests/vm_session.py) 的 `command` 与 `BRIDGE`。使用 [OpenSSH 的远端 Unix 套接字转发](https://man.openbsd.org/ssh.1) `-R <随机私有套接字>:127.0.0.1:18000`，避免依赖 sshd 的 TCP GatewayPorts 设置。VM 上由 [asyncio](https://docs.python.org/3.12/library/asyncio-stream.html) 只绑定回环 TCP，检查套接字属主和权限、Ubuntu 身份、非 WSL 内核、监听地址与公有 CA 哈希。转发器不解密 HTTPS。目标要求 Python 3、x86_64、ss、tar 和允许远端 StreamLocal 转发。系统配置和防火墙保持原样。

本次启动命令在 Windows PowerShell 的项目根目录执行。仅在复现实验取得授权后使用，先将目标变量设为已核验的 user@host。旧离线包需与当前 Agent 源码、公有 CA 一致。通过 `checked_bundle` 校验包结构、链接与关键文件，故无需为本次运行启动 WSL。首次打包仍需按下文准备已有 Linux 环境。

```powershell
Set-Location backend
.venv/Scripts/python.exe -B -u -m tests.vm_session $target
```

主机密码由 OpenSSH 本地提示接收。测试工具在确认回环后用随机测试管理员经 Vite API 建立或复用**未绑定的** Ubuntu-VM，注册密钥走 SSH 标准输入。已有绑定会拒绝重复注册。只运行一个实验会话，不能同时开 tests.live_lab。运行 660 秒，SSH 最长 900 秒。测试账号在退出时停用。工作目录和身份文件留在 VM 作者私有目录中，不自动删除。无常驻进程或自启任务。临时凭证是否已撤销见 [测试结果](TESTING.md)。

### 双端检查清单

**Windows PowerShell，项目根目录**。查虚拟网卡、实际监听、防火墙状态及公有 CA 指纹，最后一次请求必须在新版 API 得到 ready。只读，不变更规则。

```powershell
Get-NetIPAddress -AddressFamily IPv4 | Where-Object InterfaceAlias -Match 'VMnet8'
Get-NetTCPConnection -State Listen -LocalPort 18000,15173,13306
Get-NetFirewallProfile | Select-Object Name,Enabled
Get-FileHash -Algorithm SHA256 .local/tls/ca.pem
curl.exe --noproxy "*" --cacert .local/tls/ca.pem https://127.0.0.1:18000/health/ready
```

**Ubuntu 虚拟机自己的终端**。确认路由和预选端口空闲，核对 UTC。若已有监听不要占用。由 VM 管理者确认实际 sshd 策略对本次登录允许远端转发且 GatewayPorts 为 no 或 clientspecified。yes 会强制通配，无法确认则暂不转发。[sshd 配置](https://man.openbsd.org/sshd_config.5) · [ssh -R](https://man.openbsd.org/ssh.1) 在 Ubuntu Bash 任意目录使用。`read -r -p` 提示输入上一步查到的 Windows VMnet8 IPv4 地址，保存在本次终端变量中。`ip route get` 查询内核会选的出口，预期有可用设备和源地址。路由不可达先核对网卡和网段。`ss -ltn` 仅列本机 TCP 监听，18443 应无监听行。`date -u` 显示 UTC，和 Windows 时间对照。均不修改路由和监听配置。

```bash
read -r -p 'Windows VMnet8 IPv4 > ' vmnet_ip
ip route get "$vmnet_ip"
ss -ltn 'sport = :18443'
date -u
```

**另一条人工复现路径，使用 TCP 类型的 -R**。仅在已核实 sshd 策略、允许转发、传输和运行后做。需要已运行的 Ubantu2、Linux x86_64 CPython 3.12.13 与锁定依赖。按 [L3](LABS.md) 建立另一台获授权的实验资产，签发注册码，再运行以下命令（不带 --pack-only 才实际连接）。不要与上面的自动实验同时运行。

```powershell
backend/.venv/Scripts/python.exe -I -B deploy/vm_lab.py --port 18000
```

确认策略后在本地输入获准的 user@host 和 10 分钟内有效的 VM 注册码，SSH 如需密码仅在 OpenSSH 自己的提示中输入。脚本使用严格主机指纹、禁止转发 SSH Agent、转发失败即退出。虚拟机私有新目录 `~/smartops-m13.XXXXXXXX` 内仅放运行时、依赖、Agent、公开 ca.pem 及该次运行的专属状态，不含平台私钥。验证远端监听、CA 文件摘要、错误 CA 和主机名拒绝、正确 HTTPS、采集自检，再限时运行 660 秒。失败时检查私网连接、主机指纹、端口冲突、转发限制、架构和磁盘余量，不能跳过验证。

**Ubuntu 第二个终端，限隧道存续期间**。进入脚本输出的 Lab directory，检查仅回环、指纹与 Windows 相符、正常请求 200、错误 SAN 请求失败。--resolve 强制走本机，不对外解析。隧道结束后再执行 ss，应不再看到该监听。实验目录由作者管理，未自动清理。

```bash
ss -ltn 'sport = :18443'
sha256sum .local/tls/ca.pem
curl --noproxy '*' --cacert .local/tls/ca.pem -i https://127.0.0.1:18443/health/ready
curl --noproxy '*' --cacert .local/tls/ca.pem --resolve wrong.invalid:18443:127.0.0.1 https://wrong.invalid:18443/health/ready
```

## M1 历史版本 · 0004_assets

上文 0003_operator 为历史升级步骤。本版使用项目专库 MySQL 8.4、单 API、独立前端和按需独立归档进程。应用账号由 [app.grants](../backend/app/grants.py) 在匹配项目专库 UUID 后配置。已有环境不要重建容器或重新初始化数据库。

1. 授权维护时先停本项目写入，确认实例标记、备份校验和可恢复路径。Windows PowerShell 在 backend 目录执行 `.\.venv\Scripts\python.exe -B -m alembic current`，只读检查当前版本。-B 禁写字节码，-m 按模块运行。实例不符或出现未知版本立即停止。
2. 仅在确认迁移时运行 `.\.venv\Scripts\python.exe -B -m alembic upgrade 0004_assets` 和 `.\.venv\Scripts\python.exe -B -m app.grants`。前者执行迁移序列，后者调整专库运行权限。再次 current 应为 0004_assets。DDL 若部分成功，应先对照实际表结构修复，不能盲目 stamp 或覆盖已有库。
3. API 从 backend 目录运行 `.\.venv\Scripts\python.exe -B -m app`，前端从项目根加载 `. .\deploy\node24.ps1`，再进 frontend 运行 `npm run dev`。仅在没有同一监听器时启动，两个独立终端，Ctrl+C 收尾。项目根运行 `.\backend\.venv\Scripts\python.exe -B deploy/check_tls.py` 核对两端健康、信任链和主机名拒绝。失败时核查端口、开发证书、专库、迁移及账号权限。
4. 同一台 Linux 上也使用同一 Agent。注册和上报沿用 M1.3 的地址、受信 CA 及属主私有目录。更换周期需先停 Agent，撤销绑定后再调整和重新接入。轮换仅用已有身份和相同 URL，将首次注册参数换为 `--rotate-stdin`，从安全通道向标准输入送入短期轮换码，不能与 `--enroll-stdin` 同用。
5. Windows PowerShell 项目根运行 `.\backend\.venv\Scripts\python.exe -B -m experiments.scheduler --once` 会写入私有归档并登记至多 1000 个待办。去掉 --once 后立即运行并每 60 秒再查，满批仅等 1 秒，Ctrl+C 结束。0 表示单轮成功，2 表示另一个持锁，1 表示失败。常驻失败按 5、10、20 秒退避后退出。排查目录权限、磁盘余量和数据库可达性。单进程模式不自动安装服务、清理数据或删除文件。
6. 仅在隔离副本验证降级。已有角色、扩展快照、归档状态或授权变更时降级保护将阻止有损回退。开发原库已有扩展数据，需要回退时保留现库，另建隔离实例恢复升级前备份，核对增量及损失窗口并重新授权后再切换。备份哈希不等于恢复演练。

<a id="m2-cutover"></a>
## M2 内部部署与回退

首次隔离回归后已另行获准升级开发专库，见[切换报告](reviews/M2-live.md)。M2 代码要求 0005_sites，旧库为 0004_assets。**不要在原库仍为旧版本时直接重启新版 API。** 下列步骤只适用于另获授权的维护窗口或独立副本。所有终端使用项目私有工具链。未授权站点与收件人不得配置。

1. Windows PowerShell 项目根按 M1 流程复核专库身份、离线备份及恢复路径。停止本项目写入，再进 backend，使用 `.\.venv\Scripts\python.exe -B -m alembic current` 确认起点，执行 `.\.venv\Scripts\python.exe -B -m alembic upgrade 0005_sites` 和 `.\.venv\Scripts\python.exe -B -m app.grants`。前者添加 7 张表，后者仅调整本项目运行账号 DML。再次 current 应显示 0005_sites。若不符停止切换，检查目标实例、迁移日志及部分成功 DDL。
2. 参考 [脱敏配置](../deploy/sites.example.json) 在私有 .local 目录另备候选文件。示例域名不可用。每项使用真实获授权的 ASCII 主机名、小写别名、端口、固定路径、实际位置和全部许可 IP。若需自签 CA 可设 ca 为本机绝对路径。邮件采用 smtps，默认不提供账号，需认证时从本地安全输入配置 username、password。一个 route 指向一个邮箱或预设邮件组。不要将候选文件放进版本库，限制系统文件权限。
3. Windows PowerShell 的 backend 目录执行 `.\.venv\Scripts\python.exe -B -m app.site_config ../.local/candidate.json`。只校验格式和 CA，不发请求。确认数量和接收范围，保留旧配置的受限备份。再加 --apply 才原子替换 .local/sites.json。若显示 Invalid，检查文件权限、地址、认证和证书。不要直接编辑生效文件。改变出口身份后旧计划会拒绝执行，不能靠重用别名扩大授权。
4. 按上文启动匹配的 API 与前端，在另一个 backend 终端运行 `.\.venv\Scripts\python.exe -B -m app.site_worker`。进程会真实访问核准网站并投递已启用邮件。--once 只处理一轮到期工作，常驻模式用 Ctrl+C 结束。不安装系统服务。网站监控 → 添加网站 → 选择目标、关联主机和邮件组 → 核对检查时间线、收件箱与恢复。检查停滞时依次核对版本、进程、授权策略、解析结果、证书和系统时间。
5. 卸载时先停网站调度进程、核对发送中及待发邮件，保留私有配置与数据库备份，再停项目进程。不得删除原数据卷。仅空计划库允许受控回退至 0004_assets，命令为后端同一解释器运行 -m alembic downgrade 0004_assets。已有计划会触发保护，应保留现库，另开副本恢复旧备份并确认回退损失窗口，配套回退前后端。当前没有一键生产卸载或公网安装验证。

<a id="log-source"></a>
## 最小日志 · 仅供另获授权的安装窗口

开发原库仍为 0005_sites。个人验收走[临时环境](labs/M2-log-acceptance.md)。不要直接用新版 API、调度器或旧版 head 指令切换原库。正式升级先重做当时的备份与副本恢复演练，停止本项目写入和调度，确认实例与版本，再在 Windows PowerShell 的 backend 目录以项目解释器依次执行 `-m alembic upgrade 0006_log_reads`、`-m app.grants`、`-m alembic current`。新增 log_reads 与其应用 DML。核对 0006_log_reads、就绪与旧网站读回后再配套启动。非空读取记录阻止降级，须保留现库另走副本恢复，禁止自动覆盖。

1. 在可信入口参考 [Nginx 模板](../deploy/nginx-access.example.conf) 配置独立五列 access.log，别名 entry。保持原日志及轮转，审批后再验配置和重载。不得用默认 combined 日志代替。只读用户只获此文件或筛选副本及父目录遍历权。与平台时钟对齐。
2. 平台私有 .local/log-source.json 使用以下结构。三个 UUID 来自实际 probes、hosts、agents 的 public_id，readers 为 users.id 的数字数组，须同时拥有该站点和主机读权。尖括号为占位。用受限权限、原子替换，缺失或不合法时关闭入口。
```json
{"source":"entry","probe_id":"<网站UUID>","host_id":"<主机UUID>","agent_id":"<当前Agent UUID>","readers":[1]}
```
3. Linux 目标机普通用户在 agent 目录使用项目解释器，命令模板为 `.venv/bin/python -B -m smartops_agent.log_reader --state-dir <已注册身份目录> --ca <CA文件> --source entry --directory <日志目录>`。本机从 identity.json 读取已绑定的 HTTPS 地址与令牌，独立进程每 5 秒加抖动领取一次。只读指定目录下的 access.log，Ctrl+C 停止本进程，不影响采样。无权时先核对 ACL、活动身份和配置，不提权。路径和参数占位替换后才可执行。
4. 文件从尾部最多读取 1 MiB、4096 行、2 秒，最多回传 64 个匹配条目。覆盖不足、读中轮转、超时、无权限与零命中分开提示。以上步骤本轮未对真实 Ubuntu 或原库执行。
