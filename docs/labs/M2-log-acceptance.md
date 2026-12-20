# M2 收尾 · 亲手核对一次入口故障

## 先看这一个问题

同一时隙内，一个 HTTP 请求超时，另一个请求返回 503，还有一个并发请求也返回 503。你怎样证明哪一行是监控重试？先看每次尝试的 X-Request-ID，再检查同站点、同位置、时间范围、唯一性和响应码。超时不提供 HTTP 状态。只靠时间与状态码不能把两个请求认作同一个。

## 一次隔离复演

在 **Windows PowerShell 新终端** 打开项目根。保持 Docker Desktop、原有 Ubuntu 系统 Nginx 和项目 Node、Python 环境可用。需要已有的项目 CA、本地 Edge、MySQL 8.4 镜像、已授权的 Windows nginx.exe 和 .local/sites.json 中的 ubuntu-nginx 别名。若目录有变先修改路径。不要在 Ubuntu 中执行下面的命令。

这会构建前端，创建一次性 MySQL、临时账号、回环 HTTPS 服务和代理。代理只访问已批准的 Ubuntu 根路径。故障由临时代理切换上游产生，不停止 Ubuntu。原站会产生少量正常访问日志。关掉测试标签页后脚本回收资源，请等 PowerShell 返回。测试登录仅在临时浏览器上下文中有效。

```powershell
Set-Location D:\project\SmartOps-AI
. .\deploy\node24.ps1
$env:PYTHONUTF8='1'
$env:SMARTOPS_NGINX_EXE='D:\nginx\nginx-1.22.1\nginx.exe'
$env:SMARTOPS_UPSTREAM_ALIAS='ubuntu-nginx'
Set-Location frontend
npm run build
if ($LASTEXITCODE -ne 0) { throw 'Build failed' }
Set-Location ../backend
$env:SMARTOPS_HANDS_ON='1'
try {
    .\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider --isolated-mysql -qs --tb=short tests/isolated_logs.py
} finally {
    Remove-Item Env:SMARTOPS_HANDS_ON -ErrorAction SilentlyContinue
}
```

加载脚本仅改变本次终端工具链。UTF8 用于中文输出。两个 Nginx 环境变量分别选择可执行文件、已授权上游。-B 和 no:cacheprovider 控制缓存，--isolated-mysql 只用临时库，-qs 显示精简过程，--tb=short 缩短异常栈。SMARTOPS_HANDS_ON=1 让 Edge 留给你操作，最多 10 分钟。去掉此设置才是自动浏览器断言模式。人工模式即使 pytest 结束成功也不证明你已验收。

### 在自动打开的 Edge 操作

1. 等待生成三次检查。告警中心应有“入口关联演练”。打开检查时间线，先展开最早的第 1 条，点“核对访问日志”。说出为何首次超时不能填入 499，以及最后哪个标识关联到了上游 503。
2. 展开第 2 条并核对。这里缺少标识，必须显示“不确定候选关联”。若显示唯一匹配或上游值，记录为失败。
3. 核对第 3 条的 200 和恢复标记。从事件编号跳回告警，刷新后验证唯一证据仍可见。三次应属于同一个事件，依次对应触发、事件期间、恢复。
4. 只记录上述结论或脱敏截图，关闭测试标签页。出现问题时保留失败步骤与错误类别，不发送凭证或原始日志。

如果未出现浏览器，先看构建结果、镜像、路径、上游是否仍返回 200。若无核对按钮，检查是否打开了临时窗口、来源权限与绑定。若结果不完整，核对日志格式、轮转与时钟。不要给 Agent 提权或跳过 TLS 校验。此实验使用 10 秒间隔、连续一次失败/成功转换，方便独立核对；不会改变原计划 30 秒的配置。

## 新会话交接

作者已确认 M2 网站监控与告警验收。最小日志需本人另行确认，个人掌握等级未调整。新会话先核对 [TASKS](../TASKS.md)、[专项报告](../reviews/M2-logs.md)、实际 Git 和库版本。未收到作者明确的通过结论及 M3 开发指令前不要推进。AI-0 另保留在规划中。
