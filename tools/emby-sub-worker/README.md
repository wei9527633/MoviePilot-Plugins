# EmbySubRefiner 局域网算力 Worker 部署说明

配合 MoviePilot v3 插件 **`EmbySubRefiner`（精翻字幕助手）** 使用，支持部署在 **macOS / Linux / Windows**（CPU 或 NVIDIA GPU 均可）。

## 1.10.0 日语自动复核（实验）

更新 Worker 时复制本目录的 Python 文件、整个 `review/` 目录及安装脚本。先安装低声补漏环境。插件中将源语言设为日语、方案设为低声补漏，并使用本机精翻。自动复核开关默认打开。直接调用 Worker 需在任务元数据中发送 `"auto_review": true`。仅从日文缓存重翻时没有原声，跳过本步。自定义翻译服务不会被本地模型覆盖。

复核会额外生成通用 Qwen 全片候选，结合 Whisper、日语 Qwen 和 MOSS，对有分歧的句子进行不同长度的原声复听、假名及音素对齐、语境检查和中文复译。来源相同的多个窗口只算一票。首轮复核保留时间轴。随后做整段对白检查，比较双窗音素、相邻问答、称呼、意图与片内用词。对首轮未检查的高风险条目，按分数最多补听 100 条。保留首轮多路候选，针对近音实词、请求、间接问句与指代冲突再补听最多 60 条。另查截短的短句、跨行问句和反复出现的片内用词。多路支持后才复译。必要时可向空档扩展一句或合并相邻两条，中日轨同步校验，不覆盖其他字幕。不需要额外安装整段语言模型。可能漏改或误改，建议开启旧字幕备份。耗时和断点占用会增加。任务成功或未启用断点时清理临时文件，取消时保留启用的断点。

同一模型在多个窗口的输出只计一次，两个 Qwen 版本按同一家族计票。整段检查会将拟改的日文和原文交给假名与音素模型打分。出现人称颠倒、重要否定丢失、时间冲突或多个可信改法冲突时保留首轮结果。不同类型的修改有各自的声学阈值。对白中的人物关系依据台词推断，未使用声纹识别。工作目录中的 `机器证据/对白复核.json` 记录候选、评分差与拦截原因，随任务临时文件一同清理。

### 在 Apple Silicon 上配置复核

1. 将本机可用的日语审校 GGUF 放入 `ensemble-v1/review/gemma.gguf`，或用 `REVIEW_MODEL` 指定。翻译使用 `~/SakuraLLM/models/Sakura*.gguf`，多模型时请用 `REVIEW_SAKURA_MODEL` 指定 GGUF 路径。用 `LLAMA_SERVER` 指定支持聊天接口及 `--reasoning off --no-mmproj` 的可执行文件，默认 `~/SakuraLLM/bin/llama-server`。
2. 同一目录还需日语假名 CTC 模型 `kana.onnx` 和 `vocab.json`，以及日语 HuBERT phoneme CTC v4 的 `ph_model_q4.onnx` 和 `ph_vocab.json`。可用 `REVIEW_ACOUSTIC` 指定这四个文件的目录。模型和词表需自行准备，具体文件哈希见 `install_review.sh`，仓库不含权重。
3. 在 Worker 目录执行 `bash install_review.sh` 校验资源并安装隔离依赖。使用自定义环境变量时也要在 Worker 启动环境中设置。重启后检查 `/health` 的 `review_ready`、`scene_review_ready` 和 `dialogue_review_ready`。复核模型只在回环地址临时启动。若本地翻译服务由外部进程常驻，Worker 不会关闭它，复核会跳过以避免同时加载大模型。
4. 任务结果的 `review` 对象包含状态，完成时还有检查、修改、保留提案数量和耗时。模型缺失、复核异常时使用原精翻结果，处理历史显示原因。整段阶段返回 scene、scene_checked、scene_changed、merged，其中修改按提案计，合并一组计一处。仅整段检查失败时保留首轮复核结果。取消任务不会转为成功。切换模型后应避免复用旧模型的断点。

## 1.7.0 可选日语低声补漏（实验）

在插件的算力设置中固定源语言为日语，选择「低声补漏（实验）」。已有任务配置不会自动切换。请先在非正式片库试用，自动添加的短答可能存在错听、重复和时间偏移。可随时切回原方案。

升级时同时更新插件和 Worker。Worker 需要本目录的 Python 文件、安装脚本、依赖和两份模型清单。运行下方安装命令会额外下载约 239 MB 的 SenseVoice 模型及词表，设置 `SUB_INSTALL_QUIET=0` 可跳过该模型。重启 Worker 后检查 `/health` 中的 `asr_modes` 是否包含 `quiet`。缺少模型时，其他已安装的模式仍可用。

1. 以 WhisperJAV 的 MOSS 优先双路合并结果为底稿。复用两条原始分路生成四路候选，只在底稿空档中考虑补句。
2. 使用 ReazonSpeech 和 SenseVoice 在空档中定位词语，再用 3.2 秒窗口核对短答。困难窗口按 5 秒切片，分别检查原音、软压缩、均衡和轻度降噪。不同版本的同一模型只记一票。
3. 同一时段优先使用有词级时间的候选，再补充有至少两个模型家族支持的四路台词。只使用当前任务产生的结果。完整流程耗时高于四路。
4. 底稿和补句分别翻译，补句逐条带入附近上下文，保留底稿时间，跳过空译或碰撞。短句可能很短。此模式保留双路分句，停用默认的中文合并、删重和时长延伸，短促语气词和噪声可能更多。
5. 启用断点后，每 64 个扫描窗口保存一组结果，重试会复用已完成的组。首次听写保留底稿和补句分组，日文 SRT 缓存仅保存合并后的台词。使用「仅重翻中文」会整轨重译，可能与分开翻译不同。

## 可选日语多路听写

已有 Worker 继续使用原来的 Python 环境。将本目录中的 Python 文件、安装脚本、依赖清单和模型清单一起复制到 Worker 目录，保留原有启动脚本和模型。仅使用原版 Whisper 时可跳过多路安装。

在 Apple Silicon Mac 上安装好 `uv`，预留约 15 GB 空间，在 Worker 目录运行以下命令。

```bash
bash install_ensemble.sh
```

脚本用独立的 Python 3.13 环境安装 WhisperJAV 1.10.4、CrispASR 和 ReazonSpeech，首次需联网下载依赖和模型，并校验模型的 SHA-256。默认目录为 `ensemble-v1`，也可在安装和启动时设置同一个绝对路径 `SUB_ENSEMBLE_DIR`。请遵守各上游模型的授权条款。其他平台的多路环境未经验证。

重启 Worker 后检查 `/health` 的 `asr_modes`。在插件的算力设置中固定源语言为日语，选择听写方案。未指定方案的日语任务默认使用低声补漏，已明确指定的配置继续生效。自动检测和其他语言使用原版。选择多路但环境未就绪时，插件会提示错误。切换回原版无需删除多路环境。

| 方案 | 听写流程 |
| --- | --- |
| `quiet` | MOSS 优先底稿、四路候选和低声补漏，只在空档新增字幕 |
| `quad` | 三路加 ReazonSpeech 原音 5 秒窗、1 秒步长扫描。对孤立候选错开半秒再听，窗口重复只算一个模型的证据 |
| `triple` | Whisper 主听、日语 Qwen、MOSS 交叉复核，对分歧或空档局部复听 |
| `gap` | 保留 Whisper，日语 Qwen 与 MOSS 一致时补空档 |
| `dual` / `moss` | WhisperJAV 双路合并，分别以日语 Qwen 或 MOSS 为主 |
| `qwen` | WhisperJAV 通用 Qwen3-ASR 单路 |
| `whisper` | 原版 Whisper，沿用既有模型、VAD 和语言设置 |

动态增益只用于 Whisper 主听。三路、四路的局部复听用通用 Qwen 和日语强制对齐，使用 whisper.cpp 后端时还会用原音 Whisper 复听。推荐在 Mac 上安装 pywhispercpp，使用 large-v3-turbo，Whisper VAD 设为 0。三路和四路新增台词须有不同模型家族的支持，四路不会直接写入 ReazonSpeech 的候选。短答优先保留。复核仍可能保留原版误听，或漏掉只有一个模型识别的轻声。各阶段串行执行，避免同时加载多个大模型。

完成听写后沿用原来的 Sakura 或自定义翻译服务。启用“仅重翻中文”时，多路只读取当前方案的本地日文缓存，原版也会读取影片同目录的日文字幕。关闭该开关可重新听写。断点按方案隔离，Worker 任务接口返回 `asr_mode` 和各阶段用时 `asr_seconds`，其中 `whisper_sec` 为整个听写阶段耗时，单位为秒。

## 1. 安装依赖

```bash
python3 -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate
pip install -r requirements.txt
```

**Apple Silicon（M1/M2/M3/M4）可选 Metal GPU 加速**：

安装 `pywhispercpp` 后，`WHISPER_BACKEND=auto` 会自动启用原生 Metal GPU 听写：独立子进程**单次加载模型**并按 **6～8 分钟静音谷**切片（2.5s 重叠去重拼接），启用全套防幻觉解码参数与块级体检多级自动降级重试，结束后子进程退出立即释放全部统一内存；`vad_threshold > 0` 或自定义 HuggingFace 模型时自动回退至 `faster-whisper`：

```bash
pip install pywhispercpp
```

> 若使用 Python 3.9 且 `pywhispercpp` 导入时提示 `utils.py` 联合类型语法错误，在其文件首行补上 `from __future__ import annotations` 即可。

## 2. 启动 Worker

默认监听 `0.0.0.0:8081`，并默认连接本机 `http://127.0.0.1:8080` 的 OpenAI 兼容模型（如 Sakura / llama-server）：

```bash
python3 worker_server.py
```

### 常用环境变量

| 变量名 | 默认值 | 说明 |
| :--- | :--- | :--- |
| `SUB_WORKER_PORT` | `8081` | Worker HTTP 端口 |
| `WHISPER_BACKEND` | `auto` | 推理后端：`auto`（Apple Silicon 装了 `pywhispercpp` 时优先 Metal GPU）/ `whispercpp` / `faster-whisper` |
| `WHISPER_CPP_MODELS_DIR` | `~/.cache/whisper.cpp` | `whisper.cpp` GGML 模型缓存目录 |
| `WHISPER_DEVICE` | `cpu` | `faster-whisper` 推理设备，NVIDIA 显卡可设为 `cuda` |
| `WHISPER_COMPUTE_TYPE` | `int8` | `faster-whisper` 精度，CUDA 推荐 `float16` |
| `WHISPER_CPU_THREADS` | `6` | CPU 模式下 `faster-whisper` 线程数 |
| `SAKURA_URL` | `http://127.0.0.1:8080` | 默认本地 OpenAI 兼容翻译端点 |
| `SAKURA_MODEL` | `Sakura-GalTransl-14B-v3.8` | 默认翻译模型名 |
| `SAKURA_API_KEY` | 空 | 默认翻译 API Key（可选） |
| `SAKURA_START_SCRIPT` | 空 | 可选：本地 llama-server 启动脚本路径；配置后支持按需拉起、队列清空自动关闭释放内存 |

## 3. 在 MoviePilot 插件中配置

1. 填入 **字幕精翻 Worker 地址**：例如 `http://你的电脑局域网IP:8081`
2. **Whisper 听写模型**：下拉选择 `small` / `large-v3-turbo` / `medium` / `large-v3`，或直接输入任意 HuggingFace `faster-whisper` 模型 ID
3. **自定义翻译模型（可选）**：如果想直接使用 **Ollama / vLLM / DeepSeek / OpenAI / 硅基流动** 等接口，直接在插件页填写：
   - **自定义翻译 API 地址**（如 `http://192.168.x.x:11434/v1` 或 `https://api.deepseek.com/v1`）
   - **自定义翻译模型名**（如 `qwen2.5:14b`、`deepseek-chat`）
   - **自定义翻译 API Key**（本地模型可留空）
   - **外部翻译 API 代理**（可选，仅访问外网接口时生效；局域网地址永远直连）
   填写后 Worker 会直接调用该接口，不会启动本地默认 Sakura。
4. **高级调优参数**：支持在插件页按需调整 **音轨源语言**（日语 / 自动检测 / 英语 / 韩语）、**每批翻译行数**（默认 18，内置片内高频短句复用缓存）、**双向滑动上下文行数**（同时参考前文 + 后文，默认 3）、**LLM 失败重试次数**（指数退避，默认 3）、**阶段断点缓存**（默认开启：Whisper 分块级与翻译批次级原子落盘续跑，完成后自动清理，保留 72 小时）。
