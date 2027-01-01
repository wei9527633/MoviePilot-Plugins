# 精翻字幕助手 2.1.4 的配套服务

Mac 后台 2.1.5 支持番号刮削助手 2.4 的动态保活。队列状态不会单独启动模型。已结束任务默认立即清理，另每天清理超过 24 小时的已结束临时音轨，保留可续传任务。群晖开启保留复听音轨的项目会继续保留。

2.1.3 在 Mac 端对照日语原文与中文译文，精简连续重复的短词和语气词。双语校对的两条时间轴保持一致。已有字幕不会自动改写。只更新 MoviePilot 插件会保留当前引擎，工作台在新版引擎连接后显示版本。

## 使用配套 Mac 安装盘

适用于另行获得精翻字幕引擎 2.1 安装盘的用户。插件仓库只包含插件和升级源码。推荐使用官方 MoviePilot v3.3.10 容器、Apple 芯片 Mac 和同一可信局域网。在 MoviePilot 连接 Emby 并授权 115 开放平台。支持 Emby 的 STRM 影片及其在 115 的对应目录。

1. 在 Mac 上将引擎拷贝到应用程序，打开后选择群晖可达的地址。首次安全检查可能需要几分钟。保持 Mac 唤醒。
2. 管理员打开插件设置，点击「准备网盘组件」。需要联网访问 Python 软件源。插件通过 uv 在专用目录安装依赖，已有可用环境会继续使用。
3. 引擎就绪后复制配对码，十分钟内在「制作引擎」中粘贴并配对。使用 HTTPS 访问 MoviePilot 或通过可信内网连接。配对仅需一次，Mac 地址变化时重新配对。勿将 18081 端口开放到公网。
4. 检查「片库交付」的三个根目录。默认关闭回传。启用前请配置 MoviePilot 片库挂载、OneStrm 快速扫描 Webhook 和同步范围。选择 Emby 账号、开启监听并保存。首次扫描仅登记旧收藏。
5. 旧版协议 2 的配对文件和地址保持有效，已有用户无需重新配对。

## 手动维护已有 Studio 服务

本目录用于升级已经具备 Studio 3.0.0 本机运行环境的 Apple Silicon Mac。仅有源码不能独立推理。模型权重、推理库、个人字典、账号授权和配对密钥均需另行准备。插件与 Worker 一起升级，旧版客户端和旧 Worker 使用不同协议。

## Mac

1. 等待 Studio 和旧 Worker 空闲，停止旧监听，备份原服务目录中的启动脚本和服务程序。保留原 App、项目及模型。不要同时打开 App 的自动监听。
2. 将本目录的 `worker_server.py`、`start_worker.sh` 和 `studio_moss_300/*.py` 覆盖到原 Worker 对应位置。保留该目录中的 `venv`、`ensemble-v1/env`、MOSS 的模型对、`llama-b12977`、`src` 和 `deps`。确认可调用 Qwen3-ASR 1.7B、CrispASR 和 pywhispercpp。Whisper 使用上级目录中的 `models/whisper/ggml-large-v3-turbo.bin`。Sakura 由 `~/SakuraLLM/start_sakura.sh` 按需启动。
3. 首次配对时，在服务目录中生成私密文件。已有配对时保留原文件。在可信局域网内安全复制同一文件到群晖。限制防火墙只允许 MoviePilot 所在主机访问服务，HTTP 不提供传输加密。
   ```sh
   (umask 077 && set -C && openssl rand -hex 32 > worker.key)
   chmod 700 start_worker.sh
   ```
4. 用原 launchd 作业重新启动服务。检查 `http://127.0.0.1:8081/health`，确认 protocol 为 2，asr_modes 同时包含 studio_moss 和 whisper。Mac 需要保持唤醒。

## MoviePilot v3

- 安装 `plugins.v3/embysubrefiner`，保留 `connectors` 和 `ui/remoteEntry.js`。修改 UI 后可在 `tools/embysubrefiner-ui` 运行 `npm install` 和 `npm run build`。
- 在 MoviePilot 容器内建立专用运行环境。部署机使用 Python 3.14，需可调用同目录下的 ffmpeg 和 ffprobe。升级容器后核对虚拟环境及媒体目录挂载。
  ```sh
  umask 077
  root=/config/embysubrefiner-v2
  mkdir -p "$root/private"
  uv venv --python "$(command -v python)" "$root/runtime"
  uv pip install --python "$root/runtime/bin/python" p115client==0.0.9.8.6 p115oss==0.1.2 requests==2.34.2 pillow==13.0.0 python-concurrenttools==0.2.2 python-download==0.0.4.1
  ```
- 将配对文件放到 `private/worker.key`。需要回传时在 `private/onestrm.url` 保存现有快速扫描 Webhook 地址，含 token、不预填目录。两个文件仅供运行用户读取。Emby 与 115 开放平台使用 MoviePilot 的授权。可将本机 Studio 的 `terms.json`、`dict_pack.db` 放在 `dictionary/`。
- 在插件设置选择 Emby 服务和账号、原声语言、Worker 地址与目录映射。首次扫描只登记已有收藏。制作旧片时可从当前收藏手动入队。任务配置保存在入队时，变更交付范围会暂停旧任务。
- 首次验证可关闭回传。启用回传后，插件会校验 115 同名影片，按配置处理图片、NFO 和目录。OneStrm 必须能访问最终目录。只有核验原片标识、STRM、成品字幕、NFO 和全部图片后，才逐文件清理指定旧目录。无法确认时保留旧目录。
- SQLite 保存进度和收藏快照，`projects/` 保存字幕和回执，`replay/` 保存选留音轨，Mac 工作缓存位于 Worker 下的 `tmp/studio-v2/`。每小时单声道音轨约 115 MB。校对草稿可导出，保存草稿不会直接覆盖片库。

## 回退

停止插件监听并确认没有正在交付的任务，保留新数据。恢复备份中的旧插件运行目录、持久目录、原配置和实例开关。恢复配套旧 Worker 和启动脚本，重启服务。确认健康检查正常后，仅恢复一个监听入口。原 Studio 若被重新安装，可能改写 Worker，切换前务必备份。

## 日语翻译与局部复听

日语 MOSS 批次只引用已经翻译的前文。批头与前一句相隔至少 10 秒时，会截断此前的参考。拆批重试也不会附上下一批日文。改动后首次恢复旧断点会重做翻译，已完成的听写断点可复用，旧听写断点不会补跑新增的原声检查。

启用自动复核后，疑词与断句共用原有的 Qwen 复听时间和窗口上限。疑词筛查和片内姓名读音比较用听写环境中的 `pykakasi`，缺少它时跳过这两项。重复语气词只对同一说话人的连续肯定应答放宽合并间隔。翻译后检查提前出现的对白、人物指代和否定范围。语义重译与原有译文检查共用 24 次、90 秒的调度预算。新增语义检查每次只请求一次，超时或证据不足时保留原译。

升级时请同时复制 `studio_moss_300` 下的所有 Python 文件。可在仓库根目录运行 `python3 -B tests/test_embysubrefiner_semantics.py` 验证日语翻译和复听规则，无需启动模型。
