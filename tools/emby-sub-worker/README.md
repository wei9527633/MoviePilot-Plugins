# EmbySubRefiner 局域网算力 Worker 部署说明

配合 MoviePilot v3 插件 **`EmbySubRefiner`（精翻字幕助手）** 使用，支持部署在 **macOS / Linux / Windows**（CPU 或 NVIDIA GPU 均可）。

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
