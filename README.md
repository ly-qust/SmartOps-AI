# SmartOps AI

**本机 Chrome 控制台**　已准备 M4.5 持久实例的 Windows 主机，启动 Docker Desktop。在项目目录用普通 PowerShell 首次执行 `.\deploy\portal.ps1 -Init` 设置 ops-local 密码，再运行 `.\deploy\portal.ps1`。若服务已运行，初始化前用 `.\deploy\portal.ps1 -Stop` 停止。打开 [固定 HTTPS 地址](https://127.0.0.1:18443/#/)。[启动、退出和安全边界](docs/DEPLOYMENT.md#portal) · [改版与验证](docs/reviews/Portal.md)

**M4.5 产品状态**　正式后端入口为 backend 下的 `python -m app`，需要匹配迁移版本的独立 MySQL、TLS 和已授权 Agent。正式命令助手已接入可选的[千问工具提议及确认执行](docs/DEPLOYMENT.md#product-commands)，默认关闭。隔离 Edge 联调使用本机模拟模型和真实 WSL 命令，线上千问与真人语音仍待验收。告警页支持[本地取证后逐次授权千问流式分析](docs/DEPLOYMENT.md#product-diagnosis)，默认只走本地。实验账本不参与正式启动。[产品收尾范围](docs/PLAN.md#m4-product)优先于此前实验安排。暂缓集中实验，不操作原库。

**M4.5 本机体验**　作者已验收 M4.4 离线工程。Windows PowerShell 项目根目录执行 .\deploy\experience.ps1 启动专属回环 Edge 与临时 MySQL，不需要模型密钥。先看[本机前置条件与退出](docs/labs/M4.5-course.md)和[独立审查与课程验收矩阵](docs/reviews/M4.5.md)。未授权付费扩展或部署原库。

**M4.4 开发提示**　[告警助手多轮诊断与 SSE](docs/reviews/M4.4.md) 已在隔离环境验证。　当前代码要求 0012_system_reads，仅在隔离库验证。请勿用旧开发库启动或自行迁移。详见[固定命令实验](docs/labs/M4.2-qwen.md)。下方 0010 为此前阶段基线。

**[M4 智能运维助手](docs/PLAN.md#m4-start) 开发中，近期优先[课程选题三](docs/PRD.md#course)。** 作者已确认 M3 全阶段、M4.0 和 M4.1 工程通过。告警中心 → 网站事件 →「本地诊断 · 联查证据」可使用 [M4.1 手工查证](docs/reviews/M4.1.md) 及 [M4.2 离线单问](docs/reviews/M4.2.md)。作者已验收隔离 Web 千问驱动 WSL 进程查询。新增命令仅限本地规则，真人语音待验证。部署还需 [M3 独立读取器](docs/DEPLOYMENT.md#m35)，仅在一次性 MySQL 验证。原开发库历史记录为 0005_sites，本轮未连接，请勿直接重启新版。

SmartOps AI 是自主研发、面向个人开发者、运维初学者和小团队的 Linux 智能运维产品，目标是支持真实部署、长期维护和开源发布。从真实监控起步，逐步把服务告警、基于证据的诊断、资源预测和审批式自动化接入同一套权限与审计体系。

**M2 网站监控与告警已由作者验收。最小日志已由作者验收，进入 [M3 只读运行状态与日志](docs/PLAN.md#m3-start)。** [测试报告](docs/reviews/M2-logs.md) · [审查和限制](docs/reviews/M2.md) · [实测记录](docs/TESTING.md#m2) · [部署与回退](docs/DEPLOYMENT.md)。[原环境切换与实测](docs/reviews/M2-live.md)。

**M1 已由作者确认验收。** [本轮证据](docs/TESTING.md#m1-final) 覆盖授权管理、资产归档、设备轮换、明细、概览及独立 Ubuntu 30 分钟联调。 真实 Agent 经临时 SSH 反向转发和 HTTPS 上报至 FastAPI。开发机通过 MySQL 8.4 与 Vue 监控台读取同一批数据。WSL2 与 VM 数据分开登记，未启用长期采集。

**完整产品评审**　[需求分析与系统设计](docs/PRD.md) 覆盖 [16 个功能模块](docs/PRD.md#p2)、[架构与设计理由](docs/PRD.md#p33)、[自然语言诊断实例](docs/PRD.md#p35)、[成熟工具整合边界](docs/PRD.md#p38)、[阶段对照](docs/PRD.md#p39) 和 [AI-0 阶段出口](docs/PRD.md#p40)。文中的目标能力与 [现有实现](docs/PRD.md#p31) 分开说明。

[评审修订稿 02](docs/PRD.md#p1) 附 [逐条意见处置表](docs/reviews/PRD-02.md)，区分现有实测、近期承诺草案和长期候选。M2 先验网站故障与邮件，再用单源日志和四个工具评估只读 AI-0。首轮止于人工决定，不依赖应用内变更。可用浏览器本地打开 [离线交互版](output/SmartOps-AI-Requirements.html)，或阅读 [40 页 PDF](output/pdf/SmartOps-AI-Product-Requirements.pdf)。两份均为本次快照，后续需求以 `docs/PRD.md` 为准。

[近期开发规划](docs/PLAN.md) 补充首次私有试用建议。个人实操后补，从 [作者学习进度](docs/learning/PROGRESS.md#current) 继续上次实验。查看 [M1.3 独立审查](docs/reviews/M1.3.md) 了解短测能证明什么、队列、交付、[数据库并发幂等](docs/TESTING.md#mysql-concurrency) 、[故障恢复](docs/TESTING.md#mysql-recovery) 和 [撤销竞争](docs/TESTING.md#revoke-race) 的验证范围和待验证项。Agent `--run` 现在仅在至少采到一批且全部确认、没有致命错误时返回 0。自动化调用请核对 [退出码和汇总](docs/CONTRACTS.md#agent-delivery)。

[交付报告和截图索引](docs/M1.3-REPORT.md) · [专项学习手册](docs/learning/M1.3.md) · [复现实验](docs/LABS.md) · [网络与权限前提](docs/DEPLOYMENT.md)

两轮独立虚拟机限时采集已结束。首次 44 个批次，本次 122 个批次与对应根盘段均保留，临时 VM 凭证已撤销，控制台会显示未知状态。没有默认登录密码。核对本机归档可运行 `uv --directory backend run --locked --offline python -m tests.verify_vm`。

## 快速验证

Windows PowerShell 在项目根执行以下只读检查。本版代码要求 `0006_log_reads`，原项目仍为 `0005_sites`。请先查看[升级与回退说明](docs/DEPLOYMENT.md#log-source)，不要直接切换服务。若 Docker Desktop 尚未启动或项目容器未运行，参考 [双端部署](docs/DEPLOYMENT.md) 和 [L3](docs/LABS.md) 先核对依赖。已有数据卷无需重新初始化。

```powershell
docker compose ps
uv --directory backend run --locked alembic current
uv --directory backend run --locked python ../deploy/check_tls.py
```

新版开发地址为 [监控台](https://127.0.0.1:15173/) 和 [系统状态](https://127.0.0.1:15173/#/status)。没有默认密码，由操作者在本机交互建立管理员。浏览器默认不信任本项目 CA，未改动系统信任库。可直接用上面的命令验证，或按手册在单独的测试配置中信任项目公有 CA。不要忽略浏览器证书错误。

## 从哪里开始

1. 读 [完整产品需求](docs/PRD.md) 和 [阶段验收](docs/ROADMAP.md)，了解用户场景、实际交付边界和复验方法。
2. 沿 [架构图](docs/ARCHITECTURE.md) 追踪一次采样，再对照 [指标定义](docs/METRICS.md) 和 [数据库与 API 草案](docs/CONTRACTS.md)。
3. 打开 [实验手册](docs/LABS.md)，在 PowerShell 跑 L0。当前机器已有 uv 管理的 Python 3.12，实验只读本机磁盘用量，无需 Docker、安装依赖或连接数据库。
4. 查看 [实际检查和测试记录](docs/TESTING.md) 与 [任务清单](docs/TASKS.md)。开发端口仅使用回环 13306、18000、15173。

## 继续阅读

| 关心的问题 | 入口 |
| --- | --- |
| 借鉴了哪些交互和架构，哪些不能直接复用 | [产品调研与来源](docs/RESEARCH.md) |
| 为什么采用这套技术，何时重新评估 | [架构决策](docs/DECISIONS.md) |
| 谁能访问主机，哪些动作永远不能交给模型 | [安全边界](docs/SECURITY.md) |
| 如何隔离现有容器、准备 Linux 实验与私有部署 | [环境与部署方案](docs/DEPLOYMENT.md) |
| 怎样独立排障和讲解项目 | [学习指南](docs/LEARNING.md) · [面试题](docs/INTERVIEW.md) |
| 如何参与开发 | [AGENTS.md](AGENTS.md) |

## 目录演进

M0 保留根文档与 `docs/`。M1.1 提前建立 `experiments/`，因为 Linux 参考实现和独立归档应可复现且不依赖 Agent。M1.2 初始化本地 Git，未提交或推送。项目分发许可证待作者选择。

| 首次需要时 | 计划建立的内容 |
| --- | --- |
| M1 | 已有 `backend/`、`agent/`、`frontend/`、`deploy/`、`.env.example`、`compose.yaml` 和三个锁文件。现有测试随模块保存，跨模块场景扩展后再独立建 `tests/`，根盘调度入口见 [scheduler](experiments/scheduler.py) |
| M5 | 在 `experiments/` 增加预测实验、配置和结果说明，原始私有数据不入 Git |
| M8 | `.github/workflows/` 发布前检查，完善镜像、Nginx、升级、备份与恢复手册 |

Python 项目通过各自的 `uv.lock`、前端通过 `package-lock.json` 冻结安装。`.local/` 含本机凭据、归档和开发运行时，禁止分享或提交。


### 千问工具选择

固定控制台支持[网页模型配置](docs/DEPLOYMENT.md#网页模型配置)。首次默认本地模式。加密保存后自动恢复，真实调用仍需逐次授权。
