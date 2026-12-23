# 模块学习指南

每次先查 [作者学习进度](learning/PROGRESS.md#current)，从上次停下的一步继续。这里维护知识点与源码路线，学习状态和实操反馈只记在进度表。工程结论查 [任务清单](TASKS.md) 和 [测试记录](TESTING.md)。

<a id="lesson-1"></a>

## M1.3 第 1 课 · 采样一次，可以发送几次

**原理**　Agent 给一次采样的整组数据分配一个批次号。等待回执超时，只说明 Agent 没有及时收到确认。平台可能尚未写入，也可能已经写入、但回执没送到。重试沿用原批次号，让平台有机会认出同一批数据。若每次发送都换号，平台就无法用原编号认出重传。

**例子**　[独立 Ubuntu 短测](M1.3-REPORT.md) 核对了 44 个唯一批次。仅凭这个数字，能不能还原每次发送？先做 [离线分组实验](LABS.md#replay-lab)，把结果和解释反馈后停下。示例没有断言这次短测发生过重传。

**掌握要求**　必须讲清采样、发送尝试与确认的区别。需要会读 PowerShell 的分组计数。数据库如何加锁暂时只需了解。

### 实验反馈后再读

1. 从 [生成批次号](../agent/smartops_agent/sampler.py#L160) 到 [发送循环](../agent/smartops_agent/transport.py#L119)，找出取数与重试的先后顺序。用 [Agent 测试](../agent/tests/test_transport.py#L29) 核对哪些内容在重试时保持不变。
2. 阅读 [后端接收函数](../backend/app/ingest.py#L36) 和 [数据库唯一键](../backend/migrations/versions/0002_monitor.py#L49)。解释为什么要同时看设备绑定、批次号和数据内容。对照 [顺序重放测试](../backend/tests/test_monitor.py#L160)，定位第一次接收、相同内容重传、相同编号但内容改变三个分支。
3. 独立画出“已写入、回执丢失、重发”的顺序，解释哪一步可以确认入库、哪一步可能发生冲突，以及顺序测试的证据边界。最后对照 [专项手册第 08 节](learning/M1.3.md#idempotency) 和 [口述自测](INTERVIEW.md) 复盘。

## M1.3 后续查阅顺序

按 [近期规划第 08 节](PLAN.md) 分轮学习。第 1 课验收后，先看采样与发送线程共用队列，再看 HTTPS 上报、[退出码和交付确认](LABS.md#delivery-lab)，随后深入 [数据库事务与并发幂等](LABS.md#concurrency-lab) 、[数据库故障恢复](LABS.md#recovery-lab) 和 [凭证撤销竞争](LABS.md#revoke-lab)。用 [审查记录](reviews/M1.3.md) 对照故障证据。每次只验证一个问题，修复及涉及真实资源的实验按当前授权另行安排。

专项手册 01～03 可用于画网络图，04～06 用于确认身份和请求边界，07～09 用于分析失败与事务，10～12 用于对照真实读数和图表。必会部分应能口算差分、讲清拒绝原因并在获授权后复演 [L3](LABS.md)。框架装饰器、图表配置和连接池参数能查官方资料即可。用 [交付报告](M1.3-REPORT.md) 的批次前缀检验自己的解释。

12 月 18 日新增实操。追踪 [虚拟机验证工具](../backend/tests/vm_session.py) 的 command、run 和 [只读归档核对](../backend/tests/verify_vm.py) 的 verify。复算第二点 ens33 接收字节变化，解释 15 秒配置值为何只能用于估算。对照 [交付报告](M1.3-REPORT.md) 第 11 节。

## M0 从一次读数到一条证据

先独立运行 [L0](LABS.md)，记下一个真实磁盘读数，画出它从采集端到趋势图的路径。再回答三个问题：谁有权写入这台主机、时间戳是谁生成的、图上没有点可能意味着什么？可从 [架构](ARCHITECTURE.md) 追到 [数据契约](CONTRACTS.md)，最后用 [面试题](INTERVIEW.md) 检验能否脱稿说明。

核心区别是观测范围。Agent 读到主机内部的可见状态，外部探针只知道从特定位置能否访问某项服务。一个进程存在不能证明用户可以访问服务；一次 HTTP 失败也不能证明主机宕机。先分别记录原始事实，再组织诊断证据。

## M1 首个模块预习卡：Linux 采样

M1.1 已完成 L1 独立实验。此处保留基础复习路径。用 [Linux proc](https://docs.kernel.org/filesystems/proc.html) 和 [网卡统计](https://docs.kernel.org/networking/statistics.html) 做无需第三方依赖的基准。

1. **业务目标**。让作者能从一块网卡的两个累计值解释图上的一个速率点，能说清数据何时不可用。
2. **核心原理**。容量是当前量，网卡字节是累计计数。速率等于计数差除以真实间隔。单调时钟适合测时长，UTC 时间适合跨主机关联。心跳反映联系情况，不能代替业务数据。
3. **官方资料**。阅读 [psutil](https://psutil.readthedocs.io/stable/) 的 cpu_percent、virtual_memory、disk_usage、net_io_counters，结合 [Python 时钟](https://docs.python.org/3.12/library/time.html#time.monotonic) 和 [HTTPX 超时](https://www.python-httpx.org/advanced/timeouts/)。
4. **独立实验**。先读 [L1 第一步](LABS.md)。在获授权的 Linux 上运行，不需要平台进程。保存两个计数和实际间隔，独立算出 B/s。
5. **方案比较**。psutil 统一常见字段，Linux 原始文件便于对照，直接解析系统命令会受语言和版本影响。选 psutil 加少量明确的 Linux 数据源。Agent 推送能覆盖无公网 IP 主机，代价是客户端身份与升级管理。
6. **模块与数据流**。采样器读取计数，差分器计算速率并标记质量，序列化层构造批次，发送器有限重试。心跳独立运行，平台鉴权、事务落库，页面查询最近值。
7. **接口与结构**。阅读 [上报契约](CONTRACTS.md)，手画 batch_id、sampled_at、received_at、metrics、devices、quality 的生成位置和信任边界。
8. **异常与安全**。首点无基线、接口消失、计数重置、无权限、时间偏移、重传和凭证撤销都需可解释。Agent 不保存用户密码，不运行服务端下发的任意字符串。
9. **验收**。至少一个有效点能按原始计数复算，首点、重置和无权限能显示原因，真实零值不丢弃，同一批次重复发送不会重复入库。完整阶段还须通过 [M1 门槛](ROADMAP.md)。

## M1.2 开发前学习卡

1. **目标**。从一个全新的开发数据库验证工程可安装、可升级、可发现故障。Agent 独立运行，不接入业务接口。
2. **原理**。进程存活、数据库认证成功、结构达到预期是三个独立条件。锁文件固定解析结果，迁移版本描述数据库结构，TLS 校验服务身份。
3. **资料**。[uv 同步与锁定](https://docs.astral.sh/uv/concepts/projects/sync/) · [FastAPI 测试](https://fastapi.tiangolo.com/tutorial/testing/) · [Alembic](https://alembic.sqlalchemy.org/en/latest/tutorial.html) · [Compose 健康检查](https://docs.docker.com/compose/how-tos/startup-order/) · [Vue](https://vuejs.org/guide/quick-start.html) · [Vite HTTPS](https://vite.dev/config/server-options.html)。
4. **最小实验**。在 Windows PowerShell 执行 `uv python find 3.12 --offline` 和 `docker compose version`，再在独立空库运行迁移前后的 readiness 对照，见 [实验手册](LABS.md)。前两步检查工具，不会升级系统。
5. **备选**。开发只把 MySQL 放入 Compose，其他工程使用本地隔离运行时，方便调试。全容器部署留给 M8。SQLite 无法验证 MySQL 方言和授权。
6. **数据流**。Vite HTTPS → FastAPI → 有界数据库连接池 → 版本检查。Agent 单独读取本机能力，不上传。
7. **接口**。GET `/health/live` 与 `/health/ready` 仅返回 status。依赖异常返回 503，禁止输出服务器地址、配置及堆栈。
8. **风险**。隔离数据库卷、端口、运行与迁移账号，校验目标和实例标识，证书限定回环，锁文件无密钥。
9. **验收**。锁定安装、基础单测、前端类型与构建、独立 Agent、数据库连通、版本迁移与 HTTPS 正反例分别留证。

## M1.1 代码导读

1. [l1_linux.py](../experiments/l1_linux.py) 的 `collect` 把 CPU 累计时间与网卡字节连同单调时间保留到下一轮。`cpu_rate` 只取前八项，避免重复计 guest。`rate` 返回数值与原因，读不到字段时不填零。`memory` 把内核 kB 转为字节，`filesystem` 区分 f_bfree 与普通用户可用 f_bavail。
2. [archive_disk.py](../experiments/archive_disk.py) 的 `summarize` 检查单批顺序、周期和时区，找出缺失序号与过长间隔。仅存磁盘字段，读回校验成功才发布清单。清单支持一致性检查，不能独自证明来源可信。实验一次最多 3,600 点，生产连续采集另行开发。
3. [test_l1.py](../experiments/test_l1.py) 用明确的测试输入制造重置、缺失、无时间差和乱序；测试成功不代表真实机器发生过重置。

**作者实操**　任选两个有效点，独立复算 CPU 和一条网卡的 B/s，核对 0 与 null。用 [L1 手册](LABS.md) 在另获授权的实验环境保存一批匿名磁盘归档，检查 received、missing_slots 和 SHA-256。不要把真实 IP 或凭证写入来源标签。

## M1.2 代码导读

| 从哪里看 | 关键行为与失败条件 |
| --- | --- |
| [初始化](../deploy/init_dev.py) 与 [Compose](../compose.yaml) | 新卷设置独立密码和实例标识。CA 私钥只在内存存在，已有凭据不覆盖。开发容器健康检查使用独立配置副本 |
| [数据库](../backend/app/database.py)、[迁移入口](../backend/migrations/env.py)、[首版迁移](../backend/migrations/versions/0001_archives.py) | connect_engine 选择应用或迁移账号，verify_instance 在 DDL 前验证实例。check_ready 比较版本并尝试只读访问归档表，缺表或错误实例会失败 |
| [FastAPI](../backend/app/main.py) | live 不依赖数据库，ready 失败返回通用 503，只记录异常类别。同步路由使用有界连接池，关闭时释放连接 |
| [Vue 页面](../frontend/src/App.vue) 与 [HTTP 客户端](../frontend/src/health.ts) | refresh 并行检查两个路径，按 HTTP 状态与响应体联合判断，5 秒超时，失败可重试。只保留页面内最近 5 次，刷新浏览器会清空 |
| [独立 Agent](../agent/smartops_agent/__main__.py) | self_check 在 Linux 只读检查四类来源。空闲时读到 0 仍算可用；权限错误单项降级，Windows 不伪装成 Linux |
| [TLS 检查](../deploy/check_tls.py) 与 [浏览器测试](../frontend/e2e/health.spec.ts) | 前者验证信任、主机名和两条真实 HTTP 路径，后者验证界面刷新与布局，互不替代 |

**作者实操**　在 PowerShell 执行 L2 第三组验证，解释为什么数据库能登录但 ready 仍可能 503。对照运行用户与迁移用户权限，观察两次刷新新增历史。无需回退数据库或停服务。

## 推荐学习顺序

| 阶段 | 先理解的问题 | 资料与动手输出 |
| --- | --- | --- |
| M1 身份与 API | 身份认证、主机授权和输入校验分别阻止什么 | [FastAPI 教程](https://fastapi.tiangolo.com/tutorial/)；画浏览器会话与 Agent 两条身份链，写出跨主机拒绝用例 |
| M1 数据 | 唯一约束如何处理并发，为什么主机列在时间前 | [SQLAlchemy Session](https://docs.sqlalchemy.org/en/20/orm/session_basics.html) · [MySQL 多列索引](https://dev.mysql.com/doc/refman/8.4/en/multiple-column-indexes.html)；比较时间窗查询计划 |
| M1 展示 | 怎样避免旧请求覆盖新主机图表 | [Vue 指南](https://cn.vuejs.org/guide/introduction.html) · [ECharts 手册](https://echarts.apache.org/handbook/zh/)；画出切换主机、过期、错误、重试四态 |
| M2～M3 | 什么是一个故障，何时允许通知，权限不足时如何降级 | [Prometheus 告警规则](https://prometheus.io/docs/prometheus/latest/configuration/alerting_rules/) · [Docker 安全](https://docs.docker.com/engine/security/)；手画连续故障与恢复时序 |
| M4 | 工具请求为何必须重新校验 | [OWASP 提示词注入防护](https://cheatsheetseries.owasp.org/cheatsheets/LLM_Prompt_Injection_Prevention_Cheat_Sheet.html)；给每条诊断结论标出证据或缺口 |
| M5 | 时间切分、基线和提前预警是否有效 | [预测教材](https://otexts.com/fpp3/toolbox.html) · [Statsmodels ARIMA](https://www.statsmodels.org/stable/generated/statsmodels.tsa.arima.model.ARIMA.html) · [PyTorch LSTM](https://docs.pytorch.org/docs/stable/generated/torch.nn.LSTM.html)；手算一组误差 |
| M6～M8 | 哪些动作可以重试，怎样证明恢复可用 | [Ansible 幂等性](https://docs.ansible.com/projects/ansible/latest/playbook_guide/playbooks_intro.html) · [AsyncSSH](https://asyncssh.readthedocs.io/en/latest/) · [Compose](https://docs.docker.com/compose/how-tos/project-name/)；写审批失效与隔离恢复演练记录 |

每个模块收尾时，由作者先演示，再解释关键代码、替代方案和失败路径。记录修改文件、关键位置、实际命令、成功、失败、未测、已知问题与下一步。

## M1.3 · 一次成功刷新代表什么

先看[选卡实验](LABS.md)与 [Dashboard.vue](../frontend/src/Dashboard.vue#L42)。必会区分主机身份、设备名与缺失值。会用浏览器网络面板核对 device 参数、采样时间与最后成功刷新时间。暂时了解 Vue 批量渲染。下一步再追踪取消信号如何阻止过期响应写回。作者实操待补。

### M1.3 阶段复盘 · 等待中的时间

必会画出签发、等待、取锁、判断、核销的时间线。会用[并发测试](../backend/tests/test_revocation.py#L51)解释如何确认两个请求确实在等同一主机。暂时了解 Performance Schema 的内部表。个人练习先预测同一码在到期前后分别会产生多少个绑定，再对照[复验说明](LABS.md#m13-gate)。本轮代跑不计学习等级。

## M1.4.1 · 为什么能查看 A 却不能给 A 签发注册码

登录会话确认操作者，角色规定动作，主机授权限定对象。只检查角色会漏掉跨主机访问，只查资源关系会把读权误用为管理权。沿用服务端检查，前端只展示结果。先做[权限交集实验](LABS.md#m14-access)。

源码导读顺序为 [session_user 与 admin](../backend/app/security.py) → [access、VISIBLE 与 visible](../backend/app/queries.py) → [授权回归](../backend/tests/test_host_roles.py)。必会区分身份、动作和对象，会用 401、403、404 排查拒绝，暂时了解 FastAPI 依赖注入细节。[0003_operator](../backend/migrations/versions/0003_operator.py) 追加运维人员，原有角色顺序不变。个人实验后补，见[专项复盘](reviews/M1.4.1.md)。

## M1 收尾导读 · 授权、采集和展示

作者实操后补。已有学习进度和当前起点保持不变。到达本节后先用 [单步实验](LABS.md#m1-readback) 区分主机与绑定，再阅读 [复盘](reviews/M1.md)。

- 深入掌握 [admin 与 agent_identity](../backend/app/security.py) 的锁顺序、撤销后为何拒绝旧凭证、快照幂等、计数差分、心跳和数据时效的区别。
- 理解并会用 [管理操作](../backend/app/management.py)、[读视图](../backend/app/queries.py)、[设备明细](../agent/smartops_agent/details.py) 和 [独立调度](../experiments/scheduler.py)。从 SQL 和原始计数复算一台主机的排名。
- 目前只需了解 Vue 的异步图表加载、ResizeObserver 与主题重绘。作者实际完成实验、解释和修改后再更新学习证据。

## M2 · 一次故障为什么可以有多条检查记录

必须能解释请求尝试、计划时隙、故障、人工处理与邮件五种记录的关系。先做[时隙实验](LABS.md#m2-lab)，再从 site_worker.claim → check → complete → transition 读到 site_mail.deliver。会用时间线和投递记录排查缺测、重试与邮件失败。暂时了解事件循环和数据库执行计划细节。见[复盘](reviews/M2.md)。个人实操后补。

## 同一次请求如何证明

先从[个人实验](labs/M2-log-acceptance.md)区分入口 499、探测超时与最终 503，再读 log_reader.read → log_reads.correlate → sites.checks → LogEvidence.vue。必须掌握标识、时隙、身份和证据的区别。会操作限量查询、核对授权与超时。暂只需了解 Nginx 变量和 SQL 优化细节。

## M3.1 · 领取资格与租约

工程已推进，个人实验留待后补。当前调用链为后端 claim → claim_log → Lease 校验 → commit，Agent 侧为 poll → poll_once → 本地 read_log → read → 回传。可对照[工程测试](reviews/M3.1.md)中错误分配回滚与 409 的区别。

前置知识是 HTTP 请求和数据库事务。租约是一次有截止时间的处理资格。后端提交事务后，客户端抛异常不能撤销这次分配。沿 [claim](../backend/app/log_reads.py) 的更新与提交，再看 [poll](../agent/smartops_agent/log_reader.py) 的类型判断和回传。重点掌握为何先匹配再领取，能解释无任务和读取失败的区别。锁实现留到并发复测。先做[离线实验](LABS.md#m3-claim)。

## M3.2 · 容器身份与采样边界

同名容器替换后完整 ID 改变。理解导出器如何限制读取对象、Agent 为什么只读预过滤文件，以及缺少权限和有效空清单的区别。个人实操后补，见[复盘](reviews/M3.2.md)。

## M3.3 · 进程实例与系统服务

个人学习后补。结合 [采样实现](../agent/smartops_agent/processes.py) 理解为什么 PID 仍相同却不能继续做 CPU 差分。服务按 LoadState、ActiveState、SubState、Result 和退出状态区分，结合[真实与合成证据](reviews/M3.3.md)复盘。

## M3.3 · 同会话跨主机并发

[并发用例](../backend/tests/test_runtime_reads.py) 中的 test_session_limit_across_hosts 用两个独立连接验证最后一个名额。学习时分别定位会话锁和普通计数语句，解释为什么隔离级别影响第二个请求所见的数据。本人后补。

## M3.4 · 后补

从[日志中心复盘](reviews/M3.4.md)的 page 读起。重点理解时间相等时需要第二排序键、文件追加与轮转的差异，以及为何读取、回传、交付都要验权。掌握故障分流与筛选边界后再看 Vue 轮询。

## M3.5 · 后补

从[退出告警复盘](reviews/M3.5.md)理解事件与快照、幂等与并发、采集健康与业务状态。重点解释为何同一容器多次退出要分开、相同退出重复传输要合并，以及为何不能凭退出码推断人为操作。


[M4.4 诊断会话导读](reviews/M4.4.md) 可按浏览器、会话控制、工具门禁和引用回查顺序阅读。个人学习等级不变。


[M4.5 专项复盘与答辩](reviews/M4.5.md) 覆盖锁等待、双端命令授权与故障引用。工程测试不改变作者个人学习等级。

### 控制台导读

对照页面状态与 API 返回，区分授权、可见性和采样新鲜度。未变更个人进度。 [专项记录](reviews/Portal.md)
