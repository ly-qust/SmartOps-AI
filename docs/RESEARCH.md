# 产品调研与复用边界

2026-12-16 查阅官方文档、仓库和许可入口。下表第一列和第二列来自公开资料，后两列是 SmartOps 的设计推论。未对这些产品做本机运行对比或性能测量。

| 产品与一手资料 | 观察到的功能、交互或数据流 | 拟落地的设计 | 取舍与验证 |
| --- | --- | --- | --- |
| 1Panel [主机监控](https://docs.fit2cloud.com/1panel/user_manual/hosts/monitor/) · [容器](https://docs.fit2cloud.com/1panel/user_manual/containers/container/) | 采集间隔和保留天数可配置。容器列表按状态定位目标，再查看资源统计与特定时间段日志 | M1 展示采集设置与最后更新时刻。M3 从异常容器下钻到同期日志 | 清理历史和容器变更有破坏性。首版详情只读，验证观察者不能进入写路径 |
| Netdata [图表、上下文和维度](https://learn.netdata.cloud/docs/dashboards-and-charts/charts) · [术语表](https://learn.netdata.cloud/docs/developer-and-contributor-corner/glossary) | 按指标上下文组织同类图表，图例可切换维度，图表可解释采集状态 | M1 按 CPU、内存、文件系统、磁盘 I/O、网络分区。同一网卡下对照收发，悬浮卡展示单位、来源和缺失原因 | 限制设备维度和同屏序列数。先明确挂载点与物理设备区别，再接外部 API |
| Uptime Kuma [官方仓库功能表](https://github.com/louislam/uptime-kuma#-features) · [Wiki](https://github.com/louislam/uptime-kuma/wiki) | HTTP 关键词、TCP、DNS、Ping 等监控类型，配合延迟图、证书信息、通知与状态页 | M2 把一次计划检查、重试、故障区间、恢复通知做成可追踪时间线 | 黑盒探测有自己的观测位置。Agent 心跳正常时，HTTP 仍可能故障。默认不公开状态页 |
| Prometheus [架构](https://prometheus.io/docs/introduction/overview/) · [命名](https://prometheus.io/docs/practices/naming/) · [告警规则](https://prometheus.io/docs/prometheus/latest/configuration/alerting_rules/) | 按目标抓取时序，标签区分序列，规则可要求条件持续成立后才触发 | M1 固定指标目录、限制维度。M2 引入待触发状态。M7 按源查询外部时序 | 无入站地址的主机用 Agent 主动上报。禁止将 PID、异常文本、请求 ID 用作长期时序标签 |
| Grafana [仪表盘](https://grafana.com/docs/grafana/latest/visualizations/dashboards/) · [变量](https://grafana.com/docs/grafana/latest/visualizations/dashboards/variables/) | 数据源查询生成面板，变量变化可联动图表、标题及链接 | 主机和时间窗放在页面级，图表、排名、事件、AI 证据共享筛选条件。后端统一限制查询量 | 不开放自由 SQL 或 PromQL。切换主机后丢弃迟到的旧响应，验证返回页面仍保留范围 |
| Ansible [Playbook 与幂等性](https://docs.ansible.com/projects/ansible/latest/playbook_guide/playbooks_intro.html) · [检查模式](https://docs.ansible.com/projects/ansible/latest/playbook_guide/playbooks_checkmode.html) | 目标清单、按序任务、期望状态与变更预览。检查模式受模块能力限制 | M6 固定模板和目标快照，预览、审批、执行、复检分开记录 | 重启天然可能产生重复副作用。超时且结果不明时进入人工核查，禁止盲重试。预览不能替代审计 |

## 许可证与来源台账

本轮只参考设计，无源码、图标、截图、字体、模板或二进制复用。下列为上游仓库级许可线索，不能代替对具体发行物和文件的核查。

| 项目 | 本次核对入口及仓库许可标识 |
| --- | --- |
| 1Panel | [1Panel-dev/1Panel](https://github.com/1Panel-dev/1Panel) · GPL-3.0 |
| Netdata | [netdata/netdata 的 LICENSE](https://github.com/netdata/netdata/blob/master/LICENSE) · GPL v3，Dashboard、Cloud、第三方文件单独审查 |
| Uptime Kuma | [louislam/uptime-kuma](https://github.com/louislam/uptime-kuma) · MIT |
| Prometheus | [prometheus/prometheus](https://github.com/prometheus/prometheus) · Apache-2.0 |
| Grafana | [grafana/grafana](https://github.com/grafana/grafana) · AGPL-3.0，商业发行物单独审查 |
| Ansible | [ansible/ansible](https://github.com/ansible/ansible) · GPL-3.0，Collection 按各自许可核查 |

准备引入依赖或复制文件前，登记上游 URL、精确版本或提交、文件路径、用途、改动、许可原文、版权与 NOTICE 保留位置、分发方式及兼容性结论。有疑义时暂停该项复用。发布前复核传递依赖、镜像和前端素材。项目本身的开源许可证由作者在发布前确认。
