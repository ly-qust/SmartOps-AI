# 数据库与 API 契约

下节列出 M1 实际接口，后文保留长期逻辑模型与 HTTP 规划。二者有差异时，本期以 [Pydantic 模型](../backend/app/contracts.py)、[迁移序列](../backend/migrations/versions/)、[管理接口](../backend/app/management.py) 和本节为准。开发服务不公开 OpenAPI 与交互调试页。

## M1 已实现接口

HTTPS 同源前缀 `/api/v1`，JSON 写入必须带长度，最大 1 MiB。错误结构和快照限额见文末。无 cookie 的 Agent 依然必须以专属头部证明身份。所有 host_id、agent_id 路径参数用外部 UUID。

| 方法及相对路径 | 输入、权限与响应 |
| --- | --- |
| POST、GET、DELETE `/session` | 登录传 login、password 和许可 Origin。登录和当前身份返回 login、role（admin、operator、viewer）、csrf。退出返回 204。会话写请求需 Origin 和 X-CSRF-Token |
| POST、GET `/hosts` | 管理员创建 name、scope（vm、wsl2、linux、container）、interval_s（5/15/30/60，默认 15），201 返回 id 及所填属性。列表按授权过滤，limit 默认 20 最大 100，传回 next_cursor 作为下次 cursor |
| GET `/hosts/{host_id}`、`/overview` | 前者含 agent_id、hostname、os、last_seen_at、status，后者给出 total、online、offline、unknown。单实例管理员看全部，operator 和 viewer 按 host_grants 过滤。无权详情与指标统一 404 |
| POST `/hosts/{host_id}/enrollments` | 管理员创建，201 仅此次返回 enrollment、expires_at，旧未用码失效，已有绑定则 409 |
| POST `/agents/register` | Authorization 方案 Enrollment，传 hostname、os、version。先锁主机再锁注册码，取锁后检查未使用且尚未过期，否则拒绝。事务核销后 201 返回 agent_id、token、interval_s、scope。注册应答丢失需人工检查绑定 |
| POST `/agents/{agent_id}/revoke` | 管理员撤销提交成功返回 204。保留已提交的历史。旧身份后续上报或重放返回 401，不刷新心跳或泄露批次回执。[并发边界](SECURITY.md) |
| POST `/agent/heartbeats` | Bearer，seq、run_id、sent_at。成功返回 server_time、interval_s、config_version=1。无心跳为 unknown，超过 45 秒为 offline |
| POST `/agent/snapshots` | Bearer，完整版本 1 模型。有效绑定优先，设备按 kind、device_key 排序后比较规范摘要。相同内容返回首次确认，冲突不覆盖 |
| GET `/hosts/{host_id}/metrics/latest` | 最新点按 sampled_at、id 取最大值，含所有设备。无点返回 freshness=missing 与 sampled_at=null。有点返回批次、双时间、周期、指标、质量、设备和 fresh 或 stale |
| GET `/hosts/{host_id}/metrics` | start、end 为带时区时间，默认最近 1 小时，左闭右开，最多 1 小时和 1000 个快照。返回 start、end、items，包括根盘和可选 device 指定的单网卡。暂不提供指标选择、降采样或跨窗分页 |

`0002_monitor` 中设备使用自增 id、唯一 (snapshot_id,kind,device_key) 和受模型约束的 JSON。每个绑定仅一个 90 天令牌。待归档表 archive_queue 以 snapshot_id 唯一，archive_id 为空表示未登记。远程只读任务仍处于协议设计阶段。

### 0004_assets 增量

| 相对路径 | 约束和效果 |
| --- | --- |
| GET、POST /users | 仅管理员。按 cursor 分页 100 条。创建需 login、password（14～128 字符）、role，返回 201 和整数 id |
| PATCH /users/{uid} | role 和 enabled 同传，拒绝修改自己。成功 204，目标全部旧会话失效 |
| GET /users/{uid}/grants | 每页最多 100 台，含未授权及已归档主机，按 next_cursor 继续 |
| PUT /users/{uid}/grants/{host_id} | 管理员向非管理员授予或撤销直接读取，enabled 必须为布尔值。停用授权行仍保留。管理员全局范围不依赖授权行 |
| GET /audit | 管理员按 before 向前读取，每次 50 条，不包含常规 snapshot.insert。可用 actor、subject、host、action、result、occurred_at 区分主体和目标 |
| PATCH /hosts/{host_id} | 管理员全量提交 name、group_name、tags（至多 16 个，保序去重）、notes、interval_s。已绑定时修改周期返回 409 |
| POST /hosts/{host_id}/archive | 归档、撤销当前绑定、失效未用注册码同事务。授权历史仍可读。列表默认不含归档，archived=true 只列归档 |
| POST /agents/{agent_id}/rotation | 管理员签发 ticket 和 expires_at，10 分钟内仅原设备可换，新申请覆盖未兑旧码 |
| POST /agent/rotate | 原 Bearer 和 ticket 换 token、expires_at。保留设备 ID、批次和心跳高水位，旧身份、过期码、重复兑换均拒绝 |
| GET /resources | 限当前授权且未归档的资产。返回 start、end、items（含本分钟共 15 个 UTC 分钟桶）、ranks 与 events（最多 12 项）。设备展开超过 30000 行拒绝 422。口径见 [METRICS](METRICS.md) |

最新快照增加 current_binding 与 details。历史只返回基础设备，扩展明细不重复传输。旧 Agent 可省略 details，旧明细可省略 quality。摘要兼容两种缺省情况。主机详情增加分组标签、备注、归档时间、有效期、最近使用时间和待兑换期限，不含凭证明文或摘要。

## M1 评审补充

**心跳与重启**。绑定代次使用服务端签发的 agent_id。每次启动生成随机 run_id 供诊断，不能据此重置序号。单写者持久化 (agent_id, last_reserved_seq)，从 1 开始，发送前先原子写入并同步落盘，允许跳号。写失败停止心跳并报告本地故障。进程重启或凭证轮换延续同一序列；状态文件遗失、损坏、回滚导致持续冲突时需管理员撤销旧绑定，以新的一次性凭证注册并从 1 开始。禁止自动降序或复用旧队列。

仅接收当前有效绑定、seq 严格递增且 sent_at 与服务器接收 UTC 相差不超过 30 秒的心跳。在事务内锁定绑定、校验后更新 seq 与 last_seen_at，重复或乱序返回 409，时钟偏差返回 422 和 server_time，二者均不改变在线时间。断线期间丢弃旧心跳，M1.3 在下一次调度发送新心跳，恢复时立即触发仍是目标，不入重试队列。用单调时钟安排发送；提示校时，不自动改系统时间。快照独立按下面的 10 分钟规则补传，撤销后拒绝旧批次。

### 只读取证协议草案 · 最小日志起用

**M3.1 已实现的领取约定**　原 POST 路径不变。零长度正文或 `{}` 沿用 logs.tail。新版单源读取器发送 `{"type":"logs.tail","source":"edge"}`，source 是本机配置的来源标识，仅用于缩小范围。省略 type 时默认为 logs.tail。其他类型只能提交 type。未知字段、非法类型、显式 null 或非法来源返回 422。身份校验和队列自身的资源授权独立生效。合法但未启用的 containers.list、processes.list、services.status 或来源不匹配返回 204，不分配租约。分配器输出无效返回 503 并回滚。新增类型的建单、存储和结果接口尚未实现。旧服务端忽略领取正文，禁止先启用非日志读取器。

M1.3 未注册以下路由。后端按授权用户、绑定、资源、规范参数和诊断步骤去重。创建 `POST /hosts/{host_id}/read-requests` 返回 202、read_id 与截止时间。状态由后端持有，发起者以 `GET /read-requests/{id}` 查阅，以 `POST /read-requests/{id}/cancel` 请求终止该读取。此处为后台取证协议，AI-0 不提供会话取消。模型只能提议业务工具，不能轮询。参数只允许已登记 ID 和有界字段。首轮仅 logs.tail，M3 再增 processes.list、containers.list、services.status。

| 环节 | 约束与终态，数值为建议待验证 |
| --- | --- |
| queued → running | Agent 通过出站 HTTPS，每 5 秒加抖动 POST `/agent/read-requests/claim`。空时 204。核权并原子返回 read_id、lease_id、expires_at、type、params、max_bytes。15 秒租约失效可在原期限内重新排队一次，旧租约失效，最多领取两次 |
| running → succeeded 或 failed | POST `/agent/read-requests/{id}/result` 带租约、状态、观测时间、内容、截断标志和错误码。上限 64 KiB。原绑定和授权有效、同次已完成租约及摘要重复仅确认一次，内容冲突或旧租约拒绝。明确执行错误或重领耗尽标失败 |
| expired 或 cancelled | 到达远程剩余预算截止时过期，取消读取或撤权即终止。终态不可覆盖。所有回传先复核绑定及当前权限，已撤权禁止交付，过期、取消或无效租约返回冲突。M4 会话取消另行停止模型调用。成功结果最多暂存 5 分钟，过期清除内容，历史只留许可元数据 |

[AI-0 预算](PRD.md#p36) 全部为建议待验证。从范围确定起计，模型响应暂定 4 轮含最终回答，每轮可提多项。四种工具合计暂定 6 次申请，逐项计数，成功、失败、超时、有效空结果、参数或权限拒绝均占一次。只允许一次有效空结果重试，另耗一次，仍限原授权和时窗。拒绝不重试，用户拒绝发送不退已用次数。同一调用的传输重放或租约重领不另计，不延长截止。

暂按本地单次查询或入队 5 秒、模型与本地活动合计 30 秒、远程累计 60 秒、同意等待 120 秒试算。所有等待计入端到端 210 秒，远程重试共享剩余预算。AI-0 前按 A10-5 以真实授权模型或隔离工具回放至少一轮，分记模型、本地、轮询排队、执行、回传、同意和总耗时，未测项不填零。超时首先标预算或工具问题，保留证据缺口，不直接归因模型。

### U01 最小数据契约 · 目标设计

从告警进入时预填并显示网站、关联主机、起止时间与时区，服务端重验 host_id、service_id、位置和 UTC 半开区间。范围已明确就直接使用，只有自由提问缺信息或确有歧义才追问未定项。工具只能缩小范围。以下为逻辑字段，非 M1.3 公开 API。每次调用留 call_id、版本、来源、观测时间、质量、单位、截断或拒绝原因及 evidence_id。报告链接按当前权限解析原记录，撤权不返回受限数据，到期显示失效。错误和空值不可填零。

| 工具 | 有界输入和返回定位 |
| --- | --- |
| get_alerts | service_id、from、to，限已选事件所在单窗，按现行列表上限截断并标记，返回 event_id、规则版本、事实转换和处理时间，与检查 ID 关联 |
| get_service_checks | service_id、from、to、limit，建议不超 1 小时和 200 条。按位置、计划时刻、check_id 稳定排序。返回 check_id、时隙、位置、最终状态、状态码、尝试和最终 request_id。关联的 upstream_status 可空，沿用日志来源的权限，不得借检查或报告绕过预览同意。超限明示截断和未覆盖区间，不触发新探测 |
| get_metrics_history | metrics、device、from、to、step_s。首轮仅同窗 CPU、内存原始数据，短查不超 1 小时、1000 快照，按批次、时间和记录定位，保留数值、单位、质量及覆盖缺口 |
| get_logs | source_id、from、to、limit。单源精确 request_id 优先。无法配置标识时可用窗口和 status_code 筛选候选，不得自动确认为同一请求。标识或后续字面 keyword 限 64 字符，拒绝控制符和正则，按字面转义并绑定参数。建议 10 分钟、50 行、64 KiB。返回 fragment_id、时间、匹配类型、脱敏字段、scope_id 和截断标志。轮转、拒绝、超时、空结果分列。分页、level 和关键词后置 |

**U01 关联前提（O02、A05-4）**　优先选可配置的获授权 Nginx 入口。探测端每次 HTTP 尝试生成不含身份信息的唯一标识，随约定请求头传入，例如 `X-SmartOps-Probe-Id`。一个时隙一个 check_id，每次重试换标识。白名单 access.log 格式只含时间、站点、收到的标识、入口响应码与上游状态。标识不是认证材料，禁止用平台调用号、时间或客户端 IP 代替。

检查按尝试留标识和结果，最终尝试的 request_id 单独保存。先在同站点、位置与时窗核对可信入口的唯一匹配，成功后才把上游状态和片段引用记入检查的受限关联字段，不改原探测事实。没有上游数据时留空，不用入口码反推。无法配置、标识丢失或冲突时，同窗同码最多是“不确定候选关联”，不能写入同一请求证据。error.log 只留后续评估，AI-0 不推断应用内部根因。

A05-4 演练用真实授权请求核对尝试记录、检查与访问日志。并发同码请求必须各归各号。先超时再成功或失败时，只关联最终尝试，早先尝试的晚到日志不得顶替。完全超时且无日志时标缺口。去掉标识的反例不能形成精确关联。E4 仅指授权范围摘要。按 [同意策略](SECURITY.md) 校验该来源读取权和 AI 外发权。

**M6 草稿边界**　模型只返回 template_id、version、target_ids、action、params、evidence_ids、risk、verify。后端拒绝多余或越权字段，解析精确目标、规范参数、预期影响、期限与复检项，前端展示并要求确认。未确认不写任务、不派发。确认后平台重验当前授权才受理申请。人工批准冻结摘要，执行前复核，变化则失效。平台审计预览、确认、审批与拒绝，目标机隔离执行器回报执行证据，平台记录独立复检。结果未知不得盲重试。

## M1.2 已实现的开发接口与存储

回环 HTTPS GET `/health/live` 返回 200 与 `{"status":"alive"}`。GET `/health/ready` 需要 MySQL 8.4、实例标识、目标版本、归档表及快照表均可读，通过返回 200 ready，依赖不可用返回 503 unavailable。两者不在业务前缀下，无主机信息、无缓存、无参数。开发入口只允许本机 Host，不得直接作为公网探针。

MySQL 新卷首次初始化生成 `dev_identity` 实例标识，迁移进程验证后才允许执行 DDL。Alembic 维护 `alembic_version`。`0001_archives` 建立 `research_archives`，字段为 archive_id、source_id、scope、mount、start_at、end_at、sha256、manifest，按来源和起点索引。L1 文件未自动导入，M1.3 已接入新采集批次登记，就绪检查新增快照表读校验。

## MySQL 逻辑模型

InnoDB，内部主键 BIGINT，外部资源 ID 为不可枚举的随机 UUID，仍须鉴权。时间列为 UTC DATETIME(6)，API 使用带 Z 的 RFC 3339。容量和累计计数为非负 BIGINT，比例及速率为有限 DOUBLE。关系通过外键约束。资产归档先撤销凭证，历史按保留策略清理，不连带删除审计。

| M1 表 | 核心字段 | 约束和访问路径 |
| --- | --- | --- |
| users / sessions | login、password_hash、role、disabled_at；user_id、token_digest、expires_at、revoked_at | 登录名和会话摘要分别唯一，按用户撤销，过期索引 |
| host_groups / hosts | group_id、public_id、name、tags、note、mode、hostname、os、addresses、hardware、interval_s、archived_at | 组名和主机 public_id 各自唯一，(group_id, archived_at, id)；IP 变化不改变身份 |
| host_grants | user_id、host_id、permission | 唯一 (user_id, host_id, permission)，反查索引 (host_id, user_id) |
| enrollments / agents | host_id、secret_digest、expires_at、used_at；host_id、public_id、version、capabilities、last_seen_at、last_heartbeat_seq、revoked_at | 注册摘要唯一并原子核销。一个主机最多一个当前绑定，以 hosts.active_agent_id 指向，事务锁主机验证归属。索引 last_seen_at |
| agent_credentials | agent_id、key_id、token_digest、expires_at、revoked_at | key_id 唯一，可短期双钥轮换，撤销绑定使全部失效 |
| metric_snapshots | id、host_id、agent_id、batch_id、payload_digest、sampled_at、received_at、interval_s、各主机级数值列、quality | 唯一 (agent_id, batch_id)。索引 (host_id, sampled_at, id) 与 (sampled_at, id)，分别用于窗口和分批清理 |
| metric_devices | snapshot_id、kind、device_key、设备级可空数值列、quality | 主键 (snapshot_id, kind, device_key)，快照删除时清理从属明细。按时间先选快照再关联 |
| audit_events | request_id、actor_type/id、host_id、action、safe_summary、result、occurred_at | 索引 (host_id, occurred_at, id)、(actor_id, occurred_at, id)，仅追加，拒绝也记录 |

quality 保存缺失字段的原因映射，不能覆盖数值列。kind 限定 core、filesystem、block、network。设备键按类型规范化并限制长度与数量。主机 CPU、内存、负载等固定字段用列，标签和低频清单可用受限 JSON。挂载点容量来自 filesystem 行。按 [指标字典](METRICS.md) 映射字段，禁止请求自选 SQL 列名。

| 后续阶段 | 新增模型与关键不变量 |
| --- | --- |
| M2 | probe_targets、checks 唯一 (target, location, scheduled_at)，rules、alerts、alert_events、notification_outbox。故障按规则、目标与位置唯一活动，邮件按事件、转换、渠道与接收范围去重。网站检查的截止与迟到窗按 [B05 提案](PRD.md#p24) 判定。metric_rollups 按源、主机、指标、设备、桶与粒度唯一，后置 |
| 最小日志 → M3 | 单源受限日志，后续 runtime_sources、log_sources 绑定主机和许可范围，日志默认按需读取，不复制全量原文 |
| AI-0 → M4 | 单问与证据先行，后续完整会话。model_profiles 仅存密钥引用，conversations、messages、tool_calls、reports 按所有者与主机过滤，tool_call_id 唯一 |
| M5 | datasets、model_runs、forecasts、anomalies 记录来源、切分点、训练耗时、误差、生成时间、预测目标时间和版本 |
| M6～M8 | documents、versions、chunks 继承文档 ACL。templates、schedules、task_runs、approvals、execution_events 按模板版本和目标摘要关联，幂等键唯一。另设 SSH 会话元数据、配置版本和备份记录 |

## HTTP 契约

统一前缀 `/api/v1`，JSON 采用 snake_case。会话写请求要求 CSRF 校验，Agent 路由仅接受专用身份。所有列表按可见范围过滤后分页，默认 20、上限 100，返回 items 和 next_cursor。以下是拟定的初始限制，需在集成时验证。

| 阶段与方法 | 相对路径 | 入参、权限与返回 |
| --- | --- | --- |
| M1 POST / DELETE / GET | `/session` | 登录、退出、当前身份。登录设置 HttpOnly 会话，退出服务端撤销；登录失败统一响应 |
| M1 GET / POST | `/hosts` | 按组、标签和文本筛选；管理员提交 name、group_id、tags、note、mode 和 interval_s，创建返回 201 |
| M1 GET / PATCH / DELETE | `/hosts/{host_id}` | 详情需 read，编辑需 manage，归档限管理员。只接受允许修改的字段 |
| M1 POST | `/hosts/{host_id}/enrollments` | 管理员，生成 10 分钟有效的一次性注册密钥，仅当次安全交付 |
| M1 POST | `/agents/register` | 注册身份加版本、清单和能力证明；成功返回 agent_id、专属凭证及配置，密钥不进入浏览器普通查询 |
| M1 POST | `/agents/{agent_id}/rotate`、`/agents/{agent_id}/revoke` | 管理员授权轮换或撤销，轮换密钥仅交付到经认证的 Agent，失败可重新绑定 |
| M1 POST | `/agent/heartbeats` | Agent 提交递增 seq、sent_at 和状态。原子检查序号再更新 last_seen_at，返回 server_time、interval_s、config_version 和是否需要轮换，不含密钥 |
| M1 POST | `/agent/credentials/renew` | 已认证且管理员允许轮换的 Agent 单次领取新令牌。新钥首次成功心跳确认轮换，立即废止旧钥。逾期未确认需重新绑定 |
| M1 POST | `/agent/snapshots` | Agent 专属令牌决定主机，禁止请求指定 host_id。首次 201，同批同内容 200，冲突 409 |
| M1 GET | `/overview`、`/hosts/{host_id}/metrics/latest` | 仅授权范围，返回在线状态、新鲜度、时间戳、来源和质量 |
| M1 GET | `/hosts/{host_id}/metrics` | metrics、device、start、end、step_s、cursor，按 [查询规则](METRICS.md) 返回短窗序列。M2 只复用短窗，聚合及 `/metrics/export` 后置 |
| M1 GET | `/audit-events` | 管理员按主机、动作、时间分页；不可借审计查看凭证 |
| M2 | `/probes`、`/checks`、`/alerts`、`/alerts/{id}/ack` | 读检查和事件，授权后新增探测或确认，关闭当前人工处理须记操作者、原因和时间。探测继续，实测不变。静默、冷却与维护后置 |
| 最小日志、AI-0 至 M5 | `/hosts/{host_id}/containers`、`/processes`、`/services`、`/logs`、`/predictions`（均在主机下），`/conversations/{id}/turns` | 单源日志和单问先行，日志另验权限。M3 运行证据，M5 预测。M4 多轮对话 POST，流式事件 tool_start、tool_result、delta、report、error、done |
| M6～M7 | `/documents`、`/tasks`、`/tasks/{id}/approvals`、`/ssh-sessions` | 文档权限、任务幂等、审批摘要、会话短期授权分别校验 |

### 快照请求样例

```json
{
  "schema_version": 1,
  "batch_id": "1b4e0551-a230-4b2a-99a1-80c5426d9143",
  "sampled_at": "2026-01-01T00:00:00Z",
  "interval_s": 15,
  "metrics": {"cpu_pct": null, "mem_total_bytes": 8589934592, "mem_available_bytes": 4294967296},
  "quality": {"cpu_pct": "warmup"},
  "devices": [
    {"kind": "network", "device_key": "eth0", "metrics": {"rx_bytes_s": 0}, "quality": {}}
  ]
}
```

上例仅为 M0 的局部结构示意，不能直接提交。M1.3 全字段必传，必须含根盘，缺失数值传 null 并给出原因。Linux 在 agent 目录运行 `uv run --locked python -m smartops_agent --sample --count 1` 获得完整有效形状。下例响应与时间使用同一假设时钟。

```json
{"batch_id":"1b4e0551-a230-4b2a-99a1-80c5426d9143","received_at":"2026-01-01T00:00:02Z","duplicate":false}
```

- 绑定和有效凭证检查先于幂等查重。Agent 重试复用同一批次和原载荷。M1.3 先锁绑定，再查该绑定的 batch_id，按设备键排序后比较规范摘要。同内容返回 200 和首次接收时间，异内容返回 409，首次提交返回 201。数据库联合唯一键以绑定为边界，不同绑定可复用相同批次号。独立事务的响应、唯一写入与竞争回滚见 [实测](TESTING.md#mysql-concurrency)。连接池耗尽时返回 503。连接中断与确认丢失时的同批恢复见 [隔离实验](TESTING.md#mysql-recovery)。确认未知时按原批次和原内容重试，预算耗尽后不保证自动补齐。
- 初始上限为 1 MiB 和 512 个设备维度。拒绝额外身份字段、非法数值及重复设备。新批次采集时间超前超过 30 秒或滞后超过 10 分钟拒绝并提示校时。心跳序号跨重启保存，旧心跳不刷新在线状态，重新绑定重置序列。
- 错误统一为 `error.code`、`error.message`、`request_id`，不返回堆栈。401 身份无效，403 动作禁止，不可见资源统一 404，409 冲突，413 过大，422 校验失败，429 限流，503 依赖暂不可用。
- M1.3 连接与读取超时分别为 3 秒、5 秒。快照遇传输异常、429、500、502、503、504 最多重试 3 次。退避 1、2、4 秒，支持数字秒形式的 Retry-After（上限 600 秒）。401 或 403 触发停发。心跳与快照各有独立线程。
- 最多排队 20 批，另可有 1 批正在发送。每次尝试前检查入队时长，超过 600 秒放弃。重试耗尽不会重新入队，进程退出不保留队列。追加时仍满才淘汰最旧待发批次，记录 `reason=queue_full` 与被淘汰的批次号。`overflow_drops` 仅统计当前队列实例的溢出，重启归零。严格的心跳恢复优先级仍是设计目标。

<a id="agent-delivery"></a>

## Linux Agent 限时上报的退出码与交付汇总

仅适用于 `--run`。保持原有 HTTP 契约和重试上限。一次执行结束时，工作线程退出后在标准错误日志中输出一行 `delivery` 加 JSON。启动前异常、进程被强杀或日志丢失时可能没有汇总，此时不能推断成功。

| 退出码 | 含义与处理 |
| --- | --- |
| 0 | 至少采到一批且本次所有快照均有匹配回执，无致命错误。心跳状态另查，不保证主机在线或归档完成 |
| 1 | 启动或运行致命错误、身份被拒或计数不一致。优先于交付不完整，先排查运行错误 |
| 2 | 参数或运行平台不符合要求 |
| 3 | 没有样本，或至少一批丢弃、结果未知。按批次查看日志，不要把整次运行标作成功 |
| 130 | 用户中断，不能按正常交付判定 |

- `sampled = confirmed + dropped + unknown`。按快照批次计数。`attempts` 单列快照发送次数，包含重试，不计心跳和注册。`duplicates` 是已确认批次中由等价重放确认的数量。
- `confirmed` 需要本批 `batch_id`、UTC 接收时间及匹配布尔值。首次 201 对应 `duplicate=false`，重放 200 对应 `true`。即使上一次超时，后续有效确认也只计一批。
- `dropped` 为未发或只有明确拒绝的批次。`unknown` 表示发生过传输异常、服务端错误、无效回执等，不能确定是否落库。后续拒绝不能消除之前的不确定性。不要更换批次号直接重发。
- `reasons` 对每个未确认批次只记一个结束原因。包括 `queue_full`、`expired`、`shutdown`、`retry_exhausted`、`rejected`、`invalid_ack`、`unexpected_status`、`send_error`。例如连续 429 与连续 503 都可能耗尽重试，前者计丢弃，后者计未知。按逐批日志的结果、原因和编号追查。
- 汇总限于本次进程。未发队列不落盘。遇到未知结果，需在获授权环境按相同设备绑定和批次号核对服务端记录、内容及首次接收时间。

## M2 已实现接口 · 0005_sites

下列路径沿用 /api/v1、会话、CSRF、Origin、禁止缓存和请求体限制。未认证 401，无动作权 403，对象不可见 404，状态冲突 409，参数或策略错误 422。M2 会话附带 sites 能力标记，旧 API 不显示新菜单。具体模型见 [sites.py](../backend/app/sites.py)。

| 路径 | 行为 |
| --- | --- |
| GET /probes/options | 仅管理员，返回获准目标、位置和接收组别名，端点之外不返回出口机密 |
| POST /probes | 管理员提交 name、endpoint、可选 route、hosts 和 rule。目标与位置唯一，成功 201 返回公开 UUID |
| GET /probes | 授权范围内的状态、规则、版本、当前故障和下次时刻，cursor 每页 100 条 |
| PUT /probes/{pid}/rule | 管理员或 configure 授权。无活动故障和进行中检查时重置计数、递增版本。周期 10/30/60/300 秒，超时 1～15 秒，重试 0～2，触发恢复各 1～30，2xx 正常码和三级级别 |
| PUT /probes/{pid}/mail | 管理员选择已核准 route 或传 null。故障期间拒绝更改，发送前再次核对待办接收范围 |
| GET /probes/{pid}/grants、PUT /probes/{pid}/grants/{uid} | 仅管理员。rights 为 read、configure、ack、note、close 的子集，空列表收回，非空必须有 read |
| GET /checks | pid 必填，start/end 为带时区短窗。包含计划、截止、接收、最终判定、原因、迟到标志、缺口数及各尝试。仅返回可读关联主机 |
| GET /alerts | 可选 pid、aid 及 before，倒序每页 50 条。故障事实与 handling 独立 |
| GET /alerts/{aid} | 最近 100 条事件与通知状态。渠道接受不等于最终送达 |
| POST /alerts/{aid}/ack、note、close | 路径末段对应独立权限。提交 note（1～512 字符，不能全空白）。记录操作者与时间。关闭后重复变更拒绝 |

[迁移](../backend/migrations/versions/0005_sites.py) 将每个监测项与一套当前规则放在 probes，probe_hosts 关联零至多台主机，probe_grants 为独立授权。site_checks 唯一键为监测项、位置、计划时刻。alerts 按未恢复的监测项限制唯一，alert_events 追加写。notification_outbox 对事件、转换、渠道、接收范围唯一。网站和通知配置依据部署端摘要重新核验，不把私有密钥复制到业务表。

## 0006_log_reads · 上述单源协议的实际落地

上文只读取证路由已实现。来源由本地配置指定，申请体仅 source 与 check_id，身份取当前用户和会话，检查必须有最终标识。按会话、来源绑定、检查去重未完成请求。单会话最多 4 个有效请求。领取仅 logs.tail，空队列 204，任务截止 40 秒、租约 15 秒、最多两次。时窗为时隙开始前 5 秒至截止后 5 秒，右端不含。读取超时与租约超时分别记录。过期在下一次领取、查询或交付时判定。

返回体仅 lease_id、observed_at、status、entries，截断以 status=truncated 表示。单次 64 KiB 上限、最多 64 行。每行只接收 at、source、request_id、status、upstream。原始行不落库。相同租约与摘要成功重放返回 204，冲突、旧租约或过期返回 409，无权不交付。只保留判定、摘要与已核对的时间和上游状态等证据元数据。checks 增加 incident_id、phase、source 与 log_ref，未授权时来源、引用及上游为空。Agent 回传不接收由客户端声明的事件归属。

## 0007_containers · M3.2

已启用 containers.list。用户 POST `/hosts/{host_id}/containers` 正文仅 `{}`，返回 202 和 read_id、expires_at。同一会话同配置未完成任务复用。未配置或权限不足 403。Agent POST 原领取入口，正文 `{"type":"containers.list"}`，params 仅含登记 ids，空领 204。40 秒截止、租约最长 15 秒、最多两次。POST `/agent/read-requests/{rid}/container-result` 含 lease_id、observed_at、status、sampled_at 和 items，限制 64 KiB。校验 [Result 和 Item](../backend/app/containers.py)，拒绝额外字段。重放同摘要返回 204，冲突 409，未知绑定 404。

原会话 GET `/hosts/{host_id}/containers/{rid}` 复核当前权限。state 为 queued、running、succeeded、expired、failed 或 cancelled。succeeded 表示回传已接收，只有 status=ok 才能统计清单。restricted、unavailable、stale 不得算作空。缓存 295 秒，每 2 秒清扫，容量 128，过期、重启或淘汰需重查。历史仅保留任务元数据与摘要。

## 0008_runtime · M3.3

共用表 runtime_reads，kind 由路由和服务端登记表决定。保留所有容器路由、配置与结果结构。站点日志仍使用独立 log_reads。POST `/hosts/{host_id}/processes` 或 `/hosts/{host_id}/services` 只允许空对象，非空对象和查询参数均拒绝并记录 read_only_scope。返回 202、read_id、expires_at。GET 对应路径追加 `/{read_id}`，仅原会话复核当前权限后可读。

Agent 沿用 `/agent/read-requests/claim`，分别以 processes.list、services.status 领取，params 只含 ids。向 `/agent/read-requests/{rid}/process-result` 或 `/agent/read-requests/{rid}/service-result` 回传 [结构化字段](../backend/app/runtime_contracts.py)。未知类型、额外字段、非法身份或实例、未来时间、来源变化、跨类型和过期租约均拒绝。40 秒截止、15 秒租约、最多领取两次、每次最多 64 KiB。容器、进程与服务合计每会话最多 4 个进行中的任务。成功回传的 status 另分 ok、restricted、unavailable、进程 limit 和服务 unsupported。成功服务结果必须覆盖登记单元，每个单元独立报告可用性。

## 0009_log_search · M3.4

在 /api/v1 下，GET `/hosts/{host_id}/logs` 只列获准 source、kind、target。POST 同路径提交 source、带时区的 start 和 stop（左闭右开，最多 600 秒），可选 level、字面 keyword（最多 64 字符，拒绝控制符及正则操作符）、order（asc 或默认 desc）、limit（1～50，默认 20）。续页只传 after，值为同会话上一页 read_id。返回 202、read_id 与 expires_at。GET 同路径追加 /{read_id} 取结果，成功时返回 status、observed_at、partial、items、has_more，不交付内部游标。无权限 403，其他会话或主机 404，续页无效 409，超出共用四个并发名额 429。

领取 type=logs.search。回传 POST `/agent/read-requests/{rid}/log-page`，按 [Result](../backend/app/log_search.py) 验证租约、时间、页内唯一位置、查询范围、跨页顺序及游标。每项仅 at、level、message、position。沿用 40 秒截止、15 秒租约、最多两次、64 KiB 限制。status 分 ok、rotated、truncated、restricted、timeout、unavailable、invalid。只有 ok 的空列表表示窗口内未命中，partial 表示可能漏掉早期数据。

## 0010_container_exits · M3.5

POST `/api/v1/agent/container-exits` 使用当前 Agent 身份。正文为 ids、sampled_ns、status、events。最多 8 个完整 ID、128 条退出、64 KiB。各事件只含 id、died_ns、exit_code、operation、operation_ns。历史窗口 300 秒，样本最多陈旧 75 秒，未来容差 5 秒。平台按已登记起点过滤。返回 inserted，重放为 0，同一事实的退出码冲突返回 409。身份失效 401、越权 403、超限 413、格式或时间异常 422。只允许上报事实，不能传入计划、严重性和任意命令。

GET `/api/v1/hosts/{host_id}/container-exits` 以有效用户会话及当前主机与容器读权查询。按纳秒倒序最多 50 条，more 表示仍有更早记录。ns 以字符串保留精度，at 为 UTC。verdict 取 unexpected、planned、unknown，分别表示警告、计划内和意图未知。采集健康度 status 独立为 ok、partial、restricted、unavailable、stale 或 unknown。日志跳转仍调用独立授权的 logs.search。
