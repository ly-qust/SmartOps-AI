# SmartOps AI 本机工作台改版和复核

## 使用对象与设计取舍

值班人员登录后要先判断影响范围，再进入单机指标或故障证据。旧版需要知道随机端口，关掉验收窗口会停服务，另一个浏览器没有登录态。首页同时显示主机汇总和第一台机器详情，容易把单机当作全部。新版把首页、主机、事件和助手分开，保留现有 Vue 3、Pinia、路由、Element Plus 与 ECharts，避免迁移组件库导致身份、弹窗和权限逻辑变化。

- [1Panel 主页实现](https://github.com/1Panel-dev/1Panel/blob/dev/frontend/src/views/home/index.vue)和[演示入口](https://demo.1panel.cn/)帮助梳理分组导航、状态概览和监控分区。只访问公开页及登录界面。
- [Grafana Play](https://play.grafana.org/)与[时间选择和缩放](https://grafana.com/docs/grafana/latest/dashboards/use-dashboards/)用于对照面包屑、查询范围和图表层次。[Netdata 产品页](https://www.netdata.cloud/product/)及用户参考图用于对照主机筛选、在线与异常状态。
- [Open WebUI 会话组件](https://github.com/open-webui/open-webui/blob/main/src/lib/components/chat/Chat.svelte)和[Dify 运行面板](https://github.com/langgenius/dify/blob/main/web/app/components/workflow/run/index.tsx)用于评估会话索引、输入与过程详情。Dify 云端仅到登录界面，Netdata 和 Open WebUI 的独立演示站 DNS 未通。使用用户截图与公开资料补充，未登录第三方账号，未引入其源码或素材。

## 页面与调用链

- Console.vue、workspace.css、main.ts 和 index.html 统一品牌、登录、账号帮助与工具栏。214px 侧栏可折叠，850px 以下改为遮罩菜单。正文 14px，页标题 23px，控件至少 34px，深蓝导航、青色选中态、蓝色操作，深浅色共用语义变量。偏好在本机保存，不保存会话内容。
- Dashboard.vue 负责会话核验、主机筛选排序、详情跳转、运行状态与单机趋势。Fleet.vue 同步 overview、resources、probes 与最近五条 alerts。活动故障与人工待确认分开计数。Trend.vue 响应主题。聚合图缺测保留断点，不能汇总网卡时转入单机选择。容器、进程、服务、日志继续使用原有授权组件。
- Sites.vue 显示当前读数、本页筛选和告警处理状态。事件 → 证据 → Assistant.vue 取证、流式反馈、展开调用范围和引用回查。CommandAssistant.vue 的主机选择、最近六轮、语音确认、复制脱敏表格和新建会话共用原有命令协议。切换主机后清空，未增加永久对话库。
- [启动说明](../DEPLOYMENT.md#portal)。portal.ps1 预检并离线构建。portal.py 的 initialize 验证隔离实例和绑定，事务创建本机账号与审计，随后更新限定读取器。数据库与文件无法共享一个事务，写入失败时账号可能已创建且读取授权不全，需核对配置，不应重建实例。serve 提供 HTTPS、测试入口和调度，用既有 Ubantu2 采集与命令桥轮询。服务只在回环监听。此入口依赖本机开发环境和仓库内隔离辅助函数，不适用于无人值守生产部署。可替代方案是分离部署 API、反向代理和独立常驻 Agent，需另行授权。

## 验证与问题修复

1. Windows PowerShell 5.1、Node 24.24.0、npm 11.21.3。frontend 下 npm test 共 21 项，npm --offline run build 通过。趋势图异步块约 510 kB，仍有构建体积提示。
2. Edge 的 monitor-states.spec.ts 首轮 6/7，角色信息移入菜单使权限变更不易察觉，恢复桌面角色显示后 7/7。涵盖撤权、延迟响应、缺测网卡、陈旧与恢复。旧脚本曾刷新 output/previews/m1-final/states 内五张截图，现改到独立 portal/states 目录，避免继续覆盖旧图。
3. backend 虚拟环境使用 --isolated-mysql 和独立临时目录。--web-ps-local 配合 isolated_web_ps.py、test_accept_scope.py、test_command_model.py、test_model_analysis.py 共 30 项通过。Edge 执行实际 WSL ps、df、free、ss、uptime，Windows 离线识别为合成中文音频。isolated_assistant.py 单独通过，覆盖本地 HTTP 503、模拟模型 SSE、历史边界和撤权。test_portal.py 单独通过，使用临时数据库和模拟终端输入检查密码哈希、审计、读取器及重复创建拒绝。未代用户设置持久密码。
4. 当前用户已信任核验过的专用 CA，原验收 Edge 已正常退出。普通终端启动固定端口，Chrome 不忽略 TLS 错误，验证安全上下文、麦克风接口与拒绝权限反馈。使用原隔离账号登录，核查 1440×900 的主要路由、1366×768 告警到诊断、1920×1080 网站及助手、390×844 多页和 360×740 工作台。抽查的视口无整页横向溢出。测试了折叠菜单、主题、网站筛选、命令详情折叠、重置、主机助手弹窗及退出登录。截图对比后修复空网络图、状态页重复品牌、移动端面包屑缺字。停止并重启后历史告警保留，心跳序号继续增加，模型预占仍是三条。原库及历史实验账本未操作。
5. 不代表全部 M0～M4 脚本重跑。没有真人录音、真实云端请求、真实手机硬件、多机长稳、所有管理写操作或所有容器与服务采集器的实测。未验证系统剪贴板写入。独立检查了配置路径、绑定、登录、只读调用和退出，没有扩大工具权限或外发名单。当前回归保留既有截图和改动，提交前应单独审查前端、入口与本地证据。

## 证据和个人复验

本机图片保存在 output/previews/portal，避免传播实验标识。旧图为 old.png、old-ai.png 与 login58286.png。新版可查看 [登录](../../output/previews/portal/login18443.png)、[工作台](../../output/previews/portal/home.png)、[实时监控](../../output/previews/portal/dark.png)、[助手结果](../../output/previews/portal/result.png)、[诊断](../../output/previews/portal/analysis.png)和[移动端](../../output/previews/portal/mobile-home.png)。

作者已完成上一版体验及 CA、旧窗口切换授权。本次本人只需在本机首次设置密码后登录。可从浏览器网络面板核对汇总数据、命令返回与退出后的身份失效。工程结果不提升个人学习等级。

**面试复盘**　刷新失败、没有采样与失去权限怎样区分？我会把采样时间、最后成功时间和当前权限分开。临时网络错误允许带时间提示保留同主机旧读数，缺测不补零。一旦权限失效或切换主机，就取消旧请求、清空受限内容，并由后端对每个新请求重新鉴权。关键词是新鲜度、撤权、请求取消。

### 运维助手二次调整

参考 [Grafana Assistant](https://grafana.com/docs/grafana-cloud/platform/grafana-assistant/introduction/) 的上下文与推荐问题组织方式。CommandAssistant.vue 空状态合并主机和提问区，五个固定命令只填入草稿，告警单独跳转。对话后保留最近六轮索引，消息区独立滚动，输入框留在下方。未增加持久会话和外发权限。workspace.css 清理双栏样式。

Chrome 实测固定地址 TLS 1.3 和安全上下文，1560、1366、390、360 宽度检查，内存查询和追问、历史定位、重置与退出通过。原浏览器配置下的不安全提示未复现。前端构建及 21 项单测通过。原 commands.cjs 要求整页滚动，首次失败后改为断言消息滚动、导航与输入区位置不变，隔离 MySQL + Edge + WSL 五命令回归通过。浏览器中文离线引擎不可用，Windows 合成音频验证通过，未采集真人语音。截图在 output/previews/portal/chat-*.png。


### 千问工具选择

检查启动参数、累计上限、语音来源、预占前拦截、提议与执行分离。默认禁用，额度异常在密钥提示前退出。Edge + 回环 HTTPS 模型替身 + 隔离 MySQL + WSL，五条真实命令退出码均为零。第六次使用合成音频听写并编辑为非快捷内存问题，验证未勾选时不能发送及确认执行后 free 返回成功。未测试真实密钥、千问语义准确率或真人语音。未重启现有控制台。
