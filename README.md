# MoviePilot-Plugins

个人维护的 **MoviePilot v3** 第三方插件仓库，当前收录四款插件：**番号刮削助手（JavOrganizer）**、**站点自动签到（CustomSiteLogin）**、**媒体库元数据刷新（MetaRefresh）** 与 **精翻字幕助手（EmbySubRefiner）**。

> 本仓库已完成隐私与环境信息脱敏，不包含任何 Cookie、密码、API Key、内网地址或个人账号信息；所有个人配置均保存在本地 MoviePilot 数据库与私密目录中。

---

## 一、订阅到 MoviePilot v3 插件市场

在 **MoviePilot v3 → 插件 → 右上角设定 / 插件仓库（`PLUGIN_MARKET`）** 中添加本仓库地址：

```text
https://github.com/wei9527633/MoviePilot-Plugins/
```

*(如已有其他仓库地址，用英文逗号 `,` 分隔追加在末尾即可。)*

添加后即可在插件市场搜索并安装对应插件，后续点击 **更新** 即可无损升级，原有配置会自动保留。

---

## 二、仓库插件列表

| 插件名称 | 插件 ID | 当前版本 | 核心定位 | 详细说明 |
| :--- | :--- | :--- | :--- | :--- |
| **番号刮削助手** | `JavOrganizer` | `V2.1.0` | 成人影片自动识别、多源聚合刮削、AI 翻译、封面角标、字幕同步、本地 / 115 双存储分流与 Emby 联动 | [`安装与配置说明.md`](./安装与配置说明.md) |
| **站点自动签到** | `CustomSiteLogin` | `V3.0.0` | 色花堂 & 颠影 MADREEL 多账号管理、Chiphell 奖励核验、站点快速切换看板、一键立即执行与卡片式汇总通知 | 见下方简介 |
| **媒体库元数据刷新** | `MetaRefresh` | `V1.2.0` | Emby / Jellyfin / Plex 补缺直刷、单集占位标题自动更新、大库游标巡检、入库事件增量与冷却防重 | 见下方简介 |
| **精翻字幕助手** | `EmbySubRefiner` | `V1.10.0` | 日语多路听写、低声补漏与自动复核实验、Sakura 精翻、日文缓存重翻、断点续跑、115 回传 | 见下方简介 |

---

## 三、插件功能简介

### 1. 番号刮削助手（`V2.1.0`）

在「查看数据」按原因处理失败记录、查看海报和离线断点、检查附件或测试服务。设置分为六组，可切换基础和高级模式。仓库已包含界面产物，开发时可在 `tools/javorganizer-ui` 执行 `npm install && npm run build` 重新生成。

- **2.0 安全与维护**　qB 清理前核实整种入库，115 校验目标文件并保护多语言字幕。详情页展示刮削源状态、限流和复核记录，手动工具支持预览、纠正番号、重试、媒体库检查及按需补缺。

- **双入口入库**：支持 qBittorrent → MoviePilot 原生整理链路与接管、纯本地存储整理，以及 115 网盘生活事件/增量监控、批量离线入库。
- **多源聚合刮削与 AI 翻译**：整合 R18.dev、DMM、FANZA GraphQL、JavBus、JavDB、MGStage、AVBase、Jav321、FC2、Madou、Gfriends，支持 Gemini / OpenAI / DeepSeek / 本地 Sakura 日译中引擎及离线 SQLite 词典包。
- **封面与字幕处理**：智能右半侧/居中 2:3 竖版裁切、多风格多字体中文角标、4 级中文字幕同步与可选音轨自动校轴。
- **媒体库联动与实用工具**：支持特征自动分流、Emby 局部刷新与高清女优头像推送、OneSTRM Webhook 补发、手动整理/批量重译/去重清理及 TG 远程控制。
- **更新日志与配置排查**：具体配置说明见 [`安装与配置说明.md`](./安装与配置说明.md)，历史更新日志请在 MoviePilot 插件市场内直接查看。

### 2. 站点自动签到（`V3.0.0`）

- **单账号操作**　在「查看数据」选择站点，在账号卡片上点「只读核验」或「手动补签」。核验不提交签到或抽奖，不消耗自动重试次数。访问站点可能触发其每日登录奖励。色花堂关闭签到开关时仅检查登录。
- **日历与统计**　点近 30 天的日期可看当天日志。成功率按本月有记录的日期计算，按账号每天计一次。色花堂的签到状态以站点为准，奖励需累计天数增加一天并有累计奖励差额。颠影收益只计已确认的签到积分，不含转盘。
- **异常处理**　色花堂自动尝试每天最多 5 次。连接异常通常在 5～15 分钟后重试，502、503 等在 30～60 分钟后重试。中断或提交结果不明时先复核，站点限额和未决提交保护仍生效。颠影缺少 Cookie 时请更新含 portal_token 的登录凭据。本地 CookieCloud 有新快照时会检查，远程来源在下次计划执行时重新读取。
- **定时维护**　北京时间 22:30 查漏并汇总，可在设置中分别关闭。开启结果通知后才会发送每日汇总。每天 03:15 清理超过保留期的色花堂余额截图，默认保留 30 天，填 0 关闭。升级沿用原配置及记录。
- **多站点与开箱即用**：覆盖 **色花堂**（`sehuatang.org/.net` 登录奖励 + 验证码自动签到）、**Chiphell**（登录与邪恶指数 +1 流水独立核验 + 主页读 UID）、**颠影 MADREEL**（普通/幸运签到 + 每日转盘抽奖 + 手动一键补跑）；内置 OCR 点选模型与 `pyproject.toml`（`numpy>=2.5,<3`），插件市场安装即用。
- **全站多账号与凭据隔离**：色花堂支持多手动账号独立配置与 300～600 秒随机错峰签到；颠影支持主账号（本地/远程 CookieCloud）+ 多额外账号绑定 UID 防串号管理，自动兼容迁移旧版私密凭据。
- **极简卡片式汇总通知**：支持按渠道选择推送目标；色花堂多账号、颠影主副账号及全站汇总均整合为单条卡片消息，清晰展示每日登录到账时间、今日收益增量、累计天数与余额变化。
- **可视化分站点看板**：详情页提供按站点、按账号的每日统计与运行日志筛选，敏感 Cookie/凭据严格不回显。

### 3. 媒体库元数据刷新（`V1.2.0`）

- **补缺直刷与精准预检**：`missing` 模式采用 `FullRefresh + ReplaceAll=false`，确保真正联网补缺且不覆盖已有 NFO / 封面；先逐条预检再做父子去重，修复完整剧集误跳过缺失单集的问题，并支持自定义检查维度（封面图 / 背景图 / 简介 / 外部 ID）。
- **单集占位标题自动更新**：可选开关（默认开启），仅检测标题为空或仍为 `第 X 集` / `Episode X` / `EP05` / `S01E05` / 纯数字的单集，单独发 `ReplaceAllMetadata=true&ReplaceAllImages=false` 只更新文字元数据不动图，TMDB 更新正式标题后自动补齐且不重复覆写。
- **冷却防重与一键清空**：对刷过仍缺失的条目记录冷却期（默认 7 天），避免冷门条目反复无效请求；看板提供「清空冷却与游标」按钮，支持随时重置。
- **大库游标巡检与事件增量**：新增 `missing_scan` 全库轻量缺项游标巡检（分批拉取、不触发全库扫盘），并监听 `TransferComplete` 入库事件延迟精准匹配刷新新入库条目，摆脱 `DateCreated` 时间戳不准的问题。

### 4. 精翻字幕助手（`V1.10.0`）

- **日语自动复核（实验）** 在低声补漏和本机精翻后保留多路听写候选，结合独立声学评分核对问答、动作方向、指代和否定。证据不足时保留首轮结果。证据充分时可扩展截短的语句或合并相邻两条。设置页可关闭，需[安装复核模型](./tools/emby-sub-worker/README.md)。未安装时保留原精翻结果。
- **日语低声补漏（实验）** 以 MOSS 优先双路为底稿，使用四路候选、密集扫描和局部增强找回空档中的台词。短答可能误补，建议先在测试片库使用。新方案保留底稿时间，不启用下文的中文合并和最小停留时长平滑。需同时[更新 Worker 并安装 SenseVoice](./tools/emby-sub-worker/README.md)。

- **分区设置页 + 预抽流水线 + 两级断点续跑**：采用与 `JavOrganizer` 一致的「顶部状态条 + 左侧 5 大竖排导航 + 右侧 2 列卡片」；批量队列支持单槽预抽下一部 WAV 无缝接力（不增加 115 并发）；Worker 支持 Whisper 分块级与翻译批次级原子断点缓存（完成后自动清理，过期 72 小时自动回收）。
- **多语种 Whisper 与自定义翻译 API**：支持日语（默认）/ 自动检测 / 英语 / 韩语，预设 `small` / `large-v3-turbo` / `medium` / `large-v3` 或任意 `faster-whisper` 模型 ID；支持自定义 OpenAI 兼容翻译 API（Ollama / vLLM / DeepSeek / OpenAI 等）及外网 API 可选代理（局域网永远直连）。
- **双向滑动上下文 + 提速缓存 + 指数退避重试**：默认每批 18 句并内置片内高频短句安全复用缓存，同时向翻译模型注入前 N 句译文与后 N 句原文；遇限流或超时自动指数退避重试。
- **静音谷分块、防偏轴、块级自救与中文双保险**：抽音轨默认串入 `aresample=async=1:first_pts=0` 与无进度看门狗超时；`whisper.cpp` Metal GPU 端支持单次加载模型 + 6–8 分钟静音谷切片（2.5s 重叠去重拼接）+ 全套防幻觉解码参数 + 块级体检异常自动降级重跑（默认关闭 VAD 防止轻声对白被误切）；翻译输出后再走中文喘息/刷屏/周期幻觉兜底过滤及最小停留时长平滑（≥0.85s）。
- **动态词典、纠偏、角标与独立算力端**：自动复用 `JavOrganizer` 内置术语表（`SAKURA_BUILTIN_GLOSSARY`）、`overrides.json` 纠偏词条、离线女优库与角标样式字体，仓库附带脱敏版 [`tools/emby-sub-worker/`](./tools/emby-sub-worker/) 部署包（支持 CPU / Apple Silicon Metal GPU / NVIDIA CUDA 及可选托管启停本地模型）。

---

## 四、目录结构

```text
MoviePilot-Plugins/
├── package.v3.json                  # MoviePilot v3 插件市场清单
├── README.md                        # 仓库总览说明
├── 安装与配置说明.md                 # JavOrganizer 安装、配置与排错指南
├── icons/
│   ├── javorganizer.png             # JavOrganizer 专属图标（512×512 PNG）
│   ├── customsitelogin.png          # CustomSiteLogin 专属图标（512×512 PNG）
│   ├── metarefresh.png              # MetaRefresh 专属图标（512×512 PNG）
│   └── embysubrefiner.png           # EmbySubRefiner 专属图标（512×512 PNG）
├── plugins.v3/
│   ├── javorganizer/                # JavOrganizer 插件源码
│   ├── customsitelogin/             # CustomSiteLogin 插件源码
│   ├── metarefresh/                 # MetaRefresh 插件源码
│   └── embysubrefiner/              # EmbySubRefiner 插件源码
├── tools/
│   └── emby-sub-worker/             # EmbySubRefiner 局域网算力 Worker 部署包
└── tests/
    ├── test_core.py                 # JavOrganizer 核心单元测试
    ├── test_metarefresh.py          # MetaRefresh 单元测试
    ├── test_embysubrefiner.py       # EmbySubRefiner 单元测试
    └── customsitelogin/             # CustomSiteLogin 单元测试
```
