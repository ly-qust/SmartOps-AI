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
