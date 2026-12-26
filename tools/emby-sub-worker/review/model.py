"""Loopback only, no external API. Keep models sequential on unified memory."""

import os, json, time, subprocess, socket, contextlib, urllib.request, hashlib
from pathlib import Path
from prepare import CACHE


@contextlib.contextmanager
def server(path):
    path = Path(path).resolve()
    assert path.is_file()
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    prefix = "http://127.0.0.1:" + str(port)
    client = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def get(tail, data=None):
        req = urllib.request.Request(
            prefix + tail,
            data=json.dumps(data).encode() if data is not None else None,
            headers={"Content-Type": "application/json"},
        )
        with client.open(req, timeout=180) as response:
            return json.load(response)

    cmd = [
        os.environ.get("LLAMA_SERVER", str(Path.home() / "SakuraLLM/bin/llama-server")),
        "-m",
        str(path),
        "--host",
        "127.0.0.1",
        "--port",
        str(port),
        "-c",
        "4096",
        "-np",
        "1",
        "-fa",
        "on",
        "-ngl",
        "99",
        "--reasoning",
        "off",
        "--no-mmproj",
    ]
    with (CACHE / "llm.log").open("ab") as log:
        p = subprocess.Popen(cmd, stdout=log, stderr=log)
        try:
            for i in range(100):
                if p.poll() is not None:
                    raise RuntimeError("llama-server exited")
                try:
                    if get("/health").get("status") == "ok":
                        break
                except OSError:
                    time.sleep(0.5)
            else:
                raise TimeoutError("model load")

            def ask(prompt, system="", limit=360):
                obj = dict(
                    temperature=0,
                    seed=23,
                    max_tokens=limit,
                    messages=([dict(role="system", content=system)] if system else [])
                    + [dict(role="user", content=prompt)],
                )
                k = hashlib.sha256(
                    json.dumps([path.name, path.stat().st_size, obj]).encode()
                ).hexdigest()
                dest = CACHE / ("llm-" + k + ".json")
                if dest.exists():
                    try:
                        return json.loads(dest.read_text())["response"]
                    except (ValueError, KeyError):
                        pass
                for attempt in range(2):
                    try:
                        r = get("/v1/chat/completions", obj)["choices"][0]
                        if r["finish_reason"] != "stop":
                            raise ValueError("incomplete")
                        text = r["message"]["content"].strip()
                        if not text:
                            raise ValueError("empty")
                        dest.write_text(
                            json.dumps(
                                dict(request=obj, response=text, model=path.name),
                                ensure_ascii=False,
                            )
                        )
                        return text
                    except (ValueError, OSError):
                        time.sleep(1)
                return ""

            yield ask
        finally:
            p.terminate()
            try:
                p.wait(12)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()


def gemma():
    if os.environ.get("REVIEW_MODEL"):
        return os.environ["REVIEW_MODEL"]
    raise RuntimeError("请设置 REVIEW_MODEL 指向本地审校 GGUF")
