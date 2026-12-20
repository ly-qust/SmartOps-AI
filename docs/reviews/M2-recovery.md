# M2 真实故障与恢复专项 · 2026-12-20

## 边界和证据

用户授权一次性资源。Windows 的独立 Nginx 进程只监听回环随机端口，使用新前缀、独立配置与日志。正常时透传至原私有策略中已获授权的 Ubuntu 系统 Nginx 根路径。临时入口进入维护时直接返回 503，无上游请求。撤掉维护标记后恢复转发。故障发生在临时入口，未停止 Ubuntu 服务，未修改原站计划、原库或任何已有 Nginx 配置。

临时 MySQL 8.4 通过独立凭证和随机回环端口运行 0005_sites。独立 HTTPS API 提供实际构建的前端，Edge 固定项目证书公钥。本次浏览器以临时管理员身份自动点击确认、备注、人工关闭，非作者个人实操。独立测试进程使用项目 site_worker.run 常驻循环和真实时钟，API 与调度器同一测试进程。SMTP 收件器只绑定本机，无外发。

## 阅读和复验

1. [测试入口](../../backend/tests/isolated_nginx.py) 的 proxy 先做 200 → 503 → 200 三次预检。正式监控开始后按检查的每次尝试核对临时日志里的状态、上游状态与 X-Request-ID。仅限本次隔离断言，未开启产品日志采集，页面中上游状态仍可为无证据。
2. [页面验收](../../frontend/e2e/nginx-recovery.cjs) 只通过正常登录和页面操作，不改写 API 回包。对照 [site_worker.transition](../../backend/app/site_worker.py) 分清重试、计划时隙和故障事件。确认、备注和人工关闭由 [sites.act](../../backend/app/sites.py) 记录。独立检查决定是否恢复。
3. [site_mail.deliver](../../backend/app/site_mail.py) 领取待办，发送事务在网络等待前释放数据库锁。测试逐封解析本地 SMTP 收件内容，核对故障与恢复主题及事件号，并对照数据库投递次数。未测试外部邮件路由、垃圾邮件过滤或阅读回执。

## 排障记录

- 隔离 Nginx 初次启动失败。error.log 显示缺少 temp/client_body_temp 的父目录。在临时前缀下同时建立 logs 和 temp 后三次预检通过。
- 首轮 10 秒快速试跑完成 UI 操作，Edge 退出时出现 WinError 10054，临时服务线程未在 15 秒内退出，整轮判失败。复跑将浏览器上下文显式关闭，仅测试服务线程用 SelectorEventLoop，保留退出断言，恢复 30 秒正式参数。未改变产品的事件循环、TLS 验证或告警阈值。

## 正式轮时间线（北京时间）

|计划时刻或操作时间|证据|判定|
|---|---|---|
|13:26:14|200，代理上游 200|正常基线|
|13:26:44|503 两次|第一次失败|
|13:27:14|503 两次|第二次失败|
|13:27:44|503 两次|第三次失败，事件 #1，触发通知|
|13:27:50|drill-admin 确认、备注、关闭，逐条核对说明|人工处理已结束，实测故障仍在|
|13:28:14|503 两次|第四次失败，沿用 #1，仍只有一封故障通知|
|13:28:44|200，代理上游 200|恢复首点，故障仍在|
|13:29:14|200，代理上游 200|连续成功达标，#1 恢复，发送恢复通知|

[异常及两次尝试](../../output/previews/m2-recovery/fault.png) · [人工关闭后仍故障](../../output/previews/m2-recovery/closed.png) · [恢复](../../output/previews/m2-recovery/recovered.png) · [五分钟回看](../../output/previews/m2-recovery/history.png)

计时采用计划时刻。首次失败到触发 60 秒，触发到确认恢复 90 秒，首次失败到确认恢复 150 秒。只能说明探测时序，不能确定实际停机时长。回看先切到前一空窗，再选恢复时段和触发时段，展开失败项检查最终尝试。两窗口有重叠，回看仅覆盖网站检查，无 Agent 数据。

## 结果与独立复核

正式轮 1 passed in 200.83s。7 个时隙，11 个独立请求标识逐条匹配访问日志，含 8 个入口 503 和 3 个上游 200。仅有一个事件，动作按触发、确认、备注、关闭、恢复排序。SMTP 本地收到「[SmartOps] 故障 · Nginx 入口演练 · #1」和「[SmartOps] 恢复 · Nginx 入口演练 · #1」，各投递一次。临时容器、账号、回环代理、收件器及 API 已回收。现场复查原库 25/25 正常、0 告警、0 邮件待办。

复核 A09-1、A09-2、A09-4 与 E03。对照实际代码，按时隙结算能合并重试，关闭只写处理字段与审计，恢复由后续连续成功写入。异常分支另跑 test_sites.py，4 项通过（15.27 秒），其中受控时间覆盖缺测重计、迟到、超窗、渠道故障与权限。未在此次 Nginx 现场注入这些额外异常。未发现需改动产品逻辑的问题。中风险的临时服务退出失败和环境目录问题已修复复测。低风险的 Trend 构建块 509.47 kB 警告仍在。前端构建通过，单测 5 项通过。未跑 M1 全量回归或外部邮箱。个人实操后补。

## 再次运行条件

需另行确认目标与临时资源授权。Windows PowerShell 在项目根加载项目 Node、构建 Vue、运行测试，再转到 backend 用私有 Python 执行两个显式测试入口。环境变量仅指向获准使用的本地 nginx.exe 和已有白名单中的 HTTP IPv4 根路径目标别名，不能填公网 URL、口令或原库地址。需要项目 TLS 材料、本地 Docker 镜像与 Edge。以下为本轮命令的可复演形式，先替换占位路径。

```powershell
. .\deploy\node24.ps1
$env:PYTHONUTF8='1'
$env:SMARTOPS_NGINX_EXE='<本机已核准的 nginx.exe 绝对路径>'
$env:SMARTOPS_UPSTREAM_ALIAS='ubuntu-nginx'
Set-Location frontend
npm run build
npm test
Set-Location ../backend
.\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider --isolated-mysql -qs --tb=short tests/test_sites.py
.\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider --isolated-mysql -qs --tb=short tests/isolated_nginx.py
```

每步退出码为 0 再继续。-B 与 no:cacheprovider 禁用缓存，--isolated-mysql 使用临时实例，-qs 展示精简进度和收件信息，--tb=short 保留定位所需的错误栈。生成前端构建产物并更新专项截图。本次入口只支持 Windows。出现异常先核对临时进程是否已退出、收件器是否只用了回环地址及目标是否仍有授权，不对原站做恢复性变更。
