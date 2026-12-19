# MoviePilot-Plugins

个人维护的 **MoviePilot v3** 第三方插件仓库，当前收录三款插件：影片刮削整理插件 **JavOrganizer**、站点自动签到插件 **CustomSiteLogin（自定义网站自动登录）** 与媒体库元数据智能刷新插件 **MetaRefresh（媒体库元数据刷新）**。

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
| **JavOrganizer** | `JavOrganizer` | `V1.4.14` | 成人影片自动识别、多源聚合刮削、AI 翻译、封面角标、字幕同步、本地 / 115 双存储分流与 Emby 联动 | [`安装与配置说明.md`](./安装与配置说明.md) |
| **自定义网站自动登录** | `CustomSiteLogin` | `V1.9.1` | 色花堂 & 颠影 MADREEL 多账号管理、Chiphell 奖励核验、手动一键补跑、远程 CookieCloud 与卡片式汇总通知 | 见下方简介 |
| **媒体库元数据刷新** | `MetaRefresh` | `V1.2.0` | Emby / Jellyfin / Plex 补缺直刷、单集占位标题自动更新、大库游标巡检、入库事件增量与冷却防重 | 见下方简介 |

---

## 三、插件功能简介

### 1. JavOrganizer（`V1.4.14`）

- **双入口入库**：支持 qBittorrent → MoviePilot 原生整理链路与接管、纯本地存储整理，以及 115 网盘生活事件/增量监控、批量离线入库。
- **多源聚合刮削与 AI 翻译**：整合 R18.dev、DMM、FANZA GraphQL、JavBus、JavDB、MGStage、AVBase、Jav321、FC2、Madou、Gfriends，支持 Gemini / OpenAI / DeepSeek / 本地 Sakura 日译中引擎及离线 SQLite 词典包。
- **封面与字幕处理**：智能右半侧/居中 2:3 竖版裁切、多风格多字体中文角标、4 级中文字幕同步与可选音轨自动校轴。
- **媒体库联动与实用工具**：支持特征自动分流、Emby 局部刷新与高清女优头像推送、OneSTRM Webhook 补发、手动整理/批量重译/去重清理及 TG 远程控制。
- **更新日志与配置排查**：具体配置说明见 [`安装与配置说明.md`](./安装与配置说明.md)，历史更新日志请在 MoviePilot 插件市场内直接查看。

### 2. 自定义网站自动登录（`V1.9.1`）

- **多站点与开箱即用**：覆盖 **色花堂**（`sehuatang.org/.net` 登录奖励 + 验证码自动签到）、**Chiphell**（登录与邪恶指数 +1 流水独立核验 + 主页读 UID）、**颠影 MADREEL**（普通/幸运签到 + 每日转盘抽奖 + 手动一键补跑）；内置 OCR 点选模型与 `pyproject.toml`（`numpy>=2.5,<3`），插件市场安装即用。
- **全站多账号与凭据隔离**：色花堂支持多手动账号独立配置与 300～600 秒随机错峰签到；颠影支持主账号（本地/远程 CookieCloud）+ 多额外账号绑定 UID 防串号管理，自动兼容迁移旧版私密凭据。
- **极简卡片式汇总通知**：支持按渠道选择推送目标；色花堂多账号、颠影主副账号及全站汇总均整合为单条卡片消息，清晰展示每日登录到账时间、今日收益增量、累计天数与余额变化。
- **可视化分站点看板**：详情页提供按站点、按账号的每日统计与运行日志筛选，敏感 Cookie/凭据严格不回显。

### 3. 媒体库元数据刷新（`V1.2.0`）

- **补缺直刷与精准预检**：`missing` 模式采用 `FullRefresh + ReplaceAll=false`，确保真正联网补缺且不覆盖已有 NFO / 封面；先逐条预检再做父子去重，修复完整剧集误跳过缺失单集的问题，并支持自定义检查维度（封面图 / 背景图 / 简介 / 外部 ID）。
- **单集占位标题自动更新**：可选开关（默认开启），仅检测标题为空或仍为 `第 X 集` / `Episode X` / `EP05` / `S01E05` / 纯数字的单集，单独发 `ReplaceAllMetadata=true&ReplaceAllImages=false` 只更新文字元数据不动图，TMDB 更新正式标题后自动补齐且不重复覆写。
- **冷却防重与一键清空**：对刷过仍缺失的条目记录冷却期（默认 7 天），避免冷门条目反复无效请求；看板提供「清空冷却与游标」按钮，支持随时重置。
- **大库游标巡检与事件增量**：新增 `missing_scan` 全库轻量缺项游标巡检（分批拉取、不触发全库扫盘），并监听 `TransferComplete` 入库事件延迟精准匹配刷新新入库条目，摆脱 `DateCreated` 时间戳不准的问题。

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
│   └── metarefresh.png              # MetaRefresh 专属图标（512×512 PNG）
├── plugins.v3/
│   ├── javorganizer/                # JavOrganizer 插件源码
│   ├── customsitelogin/             # CustomSiteLogin 插件源码
│   └── metarefresh/                 # MetaRefresh 插件源码
└── tests/
    ├── test_core.py                 # JavOrganizer 核心单元测试
    ├── test_metarefresh.py          # MetaRefresh 单元测试
    └── customsitelogin/             # CustomSiteLogin 单元测试
```
