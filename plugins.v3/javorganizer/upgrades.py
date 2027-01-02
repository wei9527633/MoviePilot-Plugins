"""Verified replacements for automatic transfers. Keep old media until playback and attachments are verified."""
from __future__ import annotations

from collections import defaultdict
from contextlib import contextmanager
import hashlib
import http.server
import json
import secrets
import shutil
import threading
from pathlib import Path
import re
import sqlite3
import tempfile
import time
from urllib.parse import parse_qs, urlsplit

import requests
from app.chain.storage import StorageChain
from app.log import logger
from app.schemas import FileItem

from . import pipeline, upload_limit, replacement_files
from . import subtitles
from .cloud115 import PROVIDERS, stream_url
from .db import connect_db
from .parser import parse_file, is_video_file
from .router import parse_routing_rules
from .safety import main_videos, qb_manifest, same_cloud_file

DEFAULT = "LTX字幕 => LTX字幕\n无码破解 => ltx\nltx => ltx"
ARCHIVE = Path("/JavOrganizer-rollback")


class Review(Exception):
    pass


def require(condition, reason):
    if not condition:
        raise Review(reason)


def rules(plugin):
    base = Path(plugin._default_target_root()).parent
    for rule in parse_routing_rules(plugin._routing_rules_text()):
        if rule.condition == "cracked":
            base = Path(rule.target_dir).parent
            break

    def absolute(value):
        path = Path(value.strip())
        if not path.is_absolute():
            path = base / path
        require(path.is_absolute() and len(path.parts) >= 3 and path.anchor == "/"
                and ".." not in path.parts and not path.is_relative_to(ARCHIVE)
                and not re.search(r"[{}\\\x00-\x1f]", str(path)), "请填写有效的片库分区路径")
        return path

    mapping = {}
    for line in str(plugin._config.get("dest_replace_dirs", plugin._config.get("mteam_ltx_dirs", DEFAULT))).splitlines():
        if not line.strip():
            continue
        parts = line.split("=>")
        require(len(parts) == 2 and all(x.strip() for x in parts), "每行需要旧目录和新版目录")
        src, dst = map(absolute, parts)
        require(src not in mapping, "旧目录重复")
        mapping[src] = dst
    roots = set(mapping) | set(mapping.values())
    require(mapping and not any(a in b.parents for a in roots for b in roots), "目录为空或存在嵌套")
    return mapping


def enabled(plugin):
    return plugin._enabled and plugin._dest_on_exists_mode() == "verified_replace"


def library(plugin, only=None, storage=None):
    storage = storage or plugin._target_storage()
    if storage not in ("local", *PROVIDERS):
        return {}
    mapping = rules(plugin)
    found = defaultdict(set)
    with connect_db(plugin._history_db) as db:
        providers = PROVIDERS if storage in PROVIDERS and plugin._config.get("cloud115_same_account") else (storage, storage)
        rows = db.execute("SELECT number,dest_path FROM organize_history WHERE status='成功' "
                          "AND coalesce(storage,'') IN ('',?,?)" + (" AND upper(number)=?" if only else ""),
                          (*providers, only) if only else providers)
        for number, path in rows:
            parent = Path(path).parent
            if parent.parent in mapping and not parent.name.startswith(".") and parent.is_dir():
                found[number.upper()].add(parent)
    # Include old folders that were moved into a subtitle partition after ingestion.
    for root in mapping:
        if root.is_dir() and root.resolve() == root:
            for folder in root.iterdir():
                if folder.name.startswith(".") or (only and only.split("-")[0] not in folder.name.upper()):
                    continue
                name = re.sub(r"-(?:MT240|JO[0-9a-f]{16})$", "", folder.name)
                parsed = parse_file(name + ".mp4")
                if parsed and (not only or parsed.number.upper() == only) and folder.is_dir():
                    found[parsed.number.upper()].add(folder)
    return {n: sorted(paths, key=lambda p: (list(mapping).index(p.parent), p.name))
            for n, paths in found.items()}


def eligible(paths):
    return bool(paths) and len(paths) == len({p.parent for p in paths}) and all(
        ".." not in p.parts and p.resolve() == p for p in paths)


def ledger(store, history=False):
    if not store:
        return {}
    with connect_db(store.db_path) as conn:
        return {k[4:]: json.loads(v) for k, v in conn.execute(
            "SELECT key,value FROM mteam_state WHERE key LIKE 'ltx:%' " +
            ("OR key LIKE 'old:%' " if history else "") + "ORDER BY updated_at DESC")}


def save(store, number, row):
    store.set_state("ltx:" + number, json.dumps(row, ensure_ascii=False))


def aligned(files, video):
    env = subtitles._extract_audio_speech_envelope(video, frame_hz=10, timeout=600)
    require(env, "新版音轨不可用")
    for path in files:
        ext = path.suffix.lower()
        require(ext in (".ass", ".ssa", ".srt"), "字幕格式需手工核对")
        body = subtitles._decode_bytes_to_utf8(path.read_bytes())
        cues = sorted(subtitles._extract_cue_intervals(body, ext))
        require(len(cues) >= 30 and cues[-1][1] < len(env) / 10 + 120, "字幕时间范围异常")
        offsets = []
        for i in range(3):
            block = cues[len(cues)*i//3:len(cues)*(i+1)//3]
            start = max(0, int(block[0][0]) - 125)
            end = int(block[-1][1]) + 126
            result = subtitles._estimate_offset_sec(env[start*10:end*10],
                [(a-start, b-start) for a, b in block], verify=True)
            require(result is not None, "字幕与新版音轨匹配度不足")
            offsets.append(result[0])
        require(max(offsets)-min(offsets) <= 0.8, "疑似不同剪辑，字幕偏移不一致")
        shift = sorted(offsets)[1]
        require(cues[0][0]+shift >= -0.2 and cues[-1][1]+shift <= len(env)/10+1, "字幕越界")
        if abs(shift) >= 0.5:
            body = subtitles._shift_subtitle_text(body, ext, shift)
        path.write_text(body, encoding="utf-8")


def local_snapshot(folder, number):
    entries = list(folder.iterdir())
    require(all(not p.is_symlink() and (p.is_file() or p.name == "extrafanart")
                and p.suffix.lower() != ".strm" for p in entries), "非单片本地目录")
    videos = [p for p in entries if is_video_file(p)]
    require(len(videos) == 1, "多版本或分盘需复核")
    video = videos[0]
    parsed = parse_file(video)
    require(parsed and parsed.number.upper() == number and not parsed.part_suffix
            and video.stat().st_size, "旧版身份不明")
    subs = [p for p in entries if p.suffix.lower() in subtitles.SUB_EXTS]
    require(all(p.name.startswith(video.stem + ".") and 0 < p.stat().st_size < 16*1024**2
                for p in subs), "字幕归属不明")
    proof = sorted([[p.name, p.stat().st_ino, p.stat().st_size, p.stat().st_mtime_ns] for p in entries])
    return None, proof, video, subs


def snapshot(chain, op, folder, number):
    require(folder.resolve() == folder and folder.is_dir(), "请核对旧版镜像目录")
    if op is None:
        return local_snapshot(folder, number)
    remote = op.get_item_strict(folder)
    require(remote and remote.type == "dir" and remote.fileid, "旧版目录不存在")
    items = chain.list_files(remote, recursion=False)
    require(items, "无法核对旧目录")
    replacement_files.check_duplicates(items, number)
    videos = [x for x in items if is_video_file(x.name)]
    require(len(videos) == 1, "多版本或分盘需复核")
    video = videos[0]
    parsed = parse_file(video.name)
    require(parsed and parsed.number.upper() == number and not parsed.part_suffix
            and video.fileid and video.size and video.pickcode, "旧版身份不明")
    mirrors = list(folder.glob("*.strm"))
    require(len(mirrors) == 1 and mirrors[0].stem == Path(video.name).stem
            and mirrors[0].is_file() and not mirrors[0].is_symlink()
            and matches(mirrors[0].read_text().strip(), video.pickcode), "旧 STRM 来源不符")
    require(all(x.type == "file" or x.name == "extrafanart" for x in items)
            and not any(x.is_symlink() or is_video_file(x.name) for x in folder.iterdir()),
            "非单片镜像目录")
    require(not mirrors[0].with_suffix(".strm.bak").exists(), "存在旧 STRM 备份")
    subs = [x for x in items if Path(x.name).suffix.lower() in subtitles.SUB_EXTS]
    require(all(Path(x.name).name == x.name and x.fileid and 0 < x.size < 16*1024**2
                and x.name.startswith(Path(video.name).stem + ".") for x in subs), "字幕归属不明")
    local_subs = {x.name for x in folder.iterdir() if x.suffix.lower() in subtitles.SUB_EXTS}
    require(local_subs <= {s.name for s in subs}, "发现本地独有字幕，请先复核")
    proof = [str(remote.fileid), sorted([[x.name, str(x.fileid), x.size] for x in items]),
             sorted([[x.name, x.lstat().st_size, x.lstat().st_mtime_ns] for x in folder.iterdir()])]
    return remote, proof, video, subs


def matches(url, code):
    return bool(code and any(v.casefold() == code.casefold()
        for k, values in parse_qs(urlsplit(url).query).items() if k in ("pickcode", "pick_code", "pc")
        for v in values))


@contextmanager
def audio_input(chain, source, cloud, plugin=None):
    """Keep signed cloud URLs and headers out of ffmpeg arguments and logs."""
    if not cloud:
        yield source
        return
    stream = stream_url(plugin, chain, cloud, plugin._cloud_storage_name() if plugin else "u115")
    require(stream and isinstance(stream, tuple) and len(stream) == 2 and stream[0], "115 音轨不可用")
    url, headers = stream
    parts = urlsplit(url)
    require(parts.scheme in ("http", "https") and parts.hostname and not parts.username, "115 音轨不可用")
    token = "/" + secrets.token_hex(16)
    size = int(cloud.size)
    failed = threading.Event()

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            match = re.fullmatch(r"bytes=(\d+)-(\d*)", self.headers.get("Range", "bytes=0-"))
            if self.path != token or not match or failed.is_set():
                return self.send_error(403)
            start, end = int(match[1]), int(match[2] or size - 1)
            if not 0 <= start <= end < size:
                return self.send_error(416)
            meta = dict(headers or {})
            meta.update({"Range": f"bytes={start}-{end}", "Accept-Encoding": "identity"})
            cr = f"bytes {start}-{end}/{size}"
            try:
                with requests.Session() as client:
                    client.trust_env = False
                    with client.get(url, headers=meta, stream=True, timeout=(5, 20), allow_redirects=False) as r:
                        if r.status_code != 206 or r.headers.get("Content-Range") != cr:
                            failed.set()
                            return self.send_error(502)
                        self.send_response(206)
                        self.send_header("Content-Range", cr)
                        self.send_header("Content-Length", str(end-start+1))
                        self.send_header("Accept-Ranges", "bytes")
                        self.end_headers()
                        for chunk in r.iter_content(256 * 1024):
                            self.wfile.write(chunk)
            except (BrokenPipeError, ConnectionResetError):
                pass  # local seek
            except Exception:
                failed.set()

    with http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}{token}"
            require(not failed.is_set(), "115 音轨读取未完成")
        finally:
            server.shutdown()
            thread.join()


def check_scope(plugin, row):
    require(enabled(plugin), "验证替换已关闭")
    if row.get("origin", "馒头") == "馒头":
        require(plugin._config.get("mteam_enabled"), "馒头任务已停用")
    if row.get("key"):
        require(plugin._cloud_storage_name() == row.get("storage", "u115") in PROVIDERS
                and plugin._config.get("cloud115_enabled")
                and any(Path(root) in Path(row["source"]).parents for root in plugin._cloud115_watch_dirs()),
                "115 监控范围已变化")
    else:
        require(plugin._target_storage() == row.get("storage", "u115"), "入库存储已变化")
    folders = [Path(x) for x in row["old"]]
    mapping = rules(plugin)
    require(eligible(folders) and all(p.parent in mapping for p in folders)
            and str(mapping[folders[0].parent]) == row["destination"], "旧版目录或替换规则已变化")
    require(re.fullmatch(r"[0-9a-f]{1,40}", row["tid"]), "任务标识异常")
    return folders


def cloud_stat(item):
    require(item and item.type == "file" and item.fileid and item.size, "115 来源未确认")
    return f"u115:{item.fileid}:{item.size}"


def copy_subtitles(chain, op, row, folders, stem, tmp, optional=False):
    proofs = {}
    sources = []
    for i, folder in enumerate(folders):
        _, proofs[str(folder)], old, subs = snapshot(chain, op, folder, row["number"])
        if not op:
            require(not old.samefile(row["source"]), "新旧文件相同")
        sources.append((i, folder, old, subs))
    # Always take all snapshots before considering any subtitle fallback.
    if optional and row.get("subtitle_skip"):
        return proofs, {}
    try:
        copied = collect_subtitles(chain, op, sources, stem, tmp)
        if folders[0].parent.name == "LTX字幕":
            require(copied, "字幕分区未找到旧字幕")
    except Review as exc:
        if not optional:
            raise
        row["subtitle_skip"] = str(exc)
        return proofs, {}
    return proofs, copied


def collect_subtitles(chain, op, sources, stem, tmp):
    copied = {}
    for i, folder, old, subs in sources:
        for sub in subs:
            name = stem + sub.name[len(Path(old.name).stem):]
            work = tmp / str(i)
            work.mkdir(exist_ok=True)
            saved = chain.download_file(sub, work) if op else shutil.copy2(sub, work)
            require(saved and Path(saved).resolve().parent == work.resolve() and Path(saved).is_file()
                    and (not op or Path(saved).stat().st_size == sub.size), "旧字幕复制失败")
            local = folder / sub.name
            if local.exists():
                require(not local.is_symlink() and local.read_bytes() == Path(saved).read_bytes(),
                        "本地与云端字幕不一致")
            if name in copied:
                require(copied[name].read_bytes() == Path(saved).read_bytes(), "多版字幕冲突")
            else:
                copied[name] = Path(saved)
    return copied


def stage(plugin, chain, op, row, video, mapping, cloud=None, meta=None):
    number = row["number"]
    local = row.get("storage") == "local"
    require(local == (op is None) and (not cloud or not local), "存储不可用")
    src_stat = cloud_stat(cloud) if cloud else plugin._source_stat(video)
    parsed = parse_file(video)
    require(parsed and parsed.number.upper() == number and not parsed.part_suffix, "新版番号或分盘不符")
    if row.get("origin", "馒头") == "馒头":
        parsed = plugin._enrich_parsed_from_mteam(parsed)
        if row.get("is_ltx", True):
            parsed.is_ltx = parsed.is_cracked = True
            parsed.crack_model = "LTX"
    folders = check_scope(plugin, row)
    require(mapping == rules(plugin), "目录规则已变化")
    require(not any(p in video.parents for p in folders), "来源与旧版目录重叠")
    dest = Path(row["destination"]) / (number + ("-JO" + row["token"] if "token" in row else "-MT240"))
    require(dest.resolve() == dest and not dest.exists() and (local or not op.get_item_strict(dest)),
            "新版目录已存在")
    optional = bool(parsed.is_ltx)
    if row.get("subtitle_skip"):
        require(optional and row.get("source") == str(video) and row.get("stat") == src_stat,
                "字幕重试来源已变化")
    stem = parsed.output_stem
    require(Path(stem).name == stem and Path(number).name == number, "文件名异常")
    row.update(source=str(video), stat=src_stat, target=str(dest / (stem + video.suffix)))
    target = Path(row["target"])
    with tempfile.TemporaryDirectory() as tmp:
        proofs, copied = copy_subtitles(chain, op, row, folders, stem, Path(tmp), optional)
        if copied:
            try:
                with audio_input(chain, video, cloud, plugin) as audio:
                    aligned(copied.values(), audio)
            except (Review, ValueError, TimeoutError) as exc:
                if not optional:
                    raise
                row["subtitle_skip"] = str(exc) if isinstance(exc, Review) else "字幕校轴失败"
                copied = {}
            else:
                parsed.has_chinese_sub = True
        skip = bool(row.get("subtitle_skip"))
        if skip:
            logger.info(f"[JavOrganizer] {number} LTX 跳过旧字幕，继续验证新版视频")
        meta = meta or plugin._scrape_and_translate(parsed)
        require(meta and meta.source != "local", "新版资料不完整")
        check_scope(plugin, row)
        require(src_stat == (cloud_stat(op.get_item_strict(video)) if cloud else plugin._source_stat(video)),
                "来源变化")
        row.update(phase="staging", proofs=proofs, badges=parsed.watermark_badges,
                   remove_old=replacement_files.delete_verified(plugin),
                   subs=list(copied), digests={n: hashlib.sha256(p.read_bytes()).hexdigest()
                                             for n, p in copied.items()})
        save(plugin._mteam_store, number, row)
        prepared = None
        if local:
            dest.mkdir(parents=True)
            require(plugin._transfer_local_file(video, target, mode="link") in ("link", "copy")
                    and target.stat().st_size == video.stat().st_size, "本地新版核验失败")
            row["target_stat"] = plugin._source_stat(target)
            folder = FileItem(storage="local", type="dir", path=str(dest), name=dest.name)
            item = FileItem(storage="local", type="file", path=str(target), name=target.name,
                            basename=stem, extension=video.suffix.lstrip("."), size=target.stat().st_size)
            for name, path in copied.items():
                shutil.copy2(path, dest / name)
        else:
            folder = plugin._ensure_cloud_folder(chain, str(dest))
            require(folder and chain.list_files(folder, recursion=False) == [], "新版目录非空")
            if cloud:
                require(op.copy(cloud, dest, target.name), "115 新版复制未确认")
            else:
                if not copied and not skip:
                    prepared = pipeline.during_upload(plugin, video, parsed, meta, target.name)
                require(upload_limit.upload(plugin, chain.upload_file, folder, video, target.name), "新版上传未确认")
            item = op.get_item_strict(target)
            require(item and item.fileid and item.pickcode and (same_cloud_file(cloud, item, False)
                    if cloud else item.size == video.stat().st_size), "新版文件核验失败")
            row.update(fileid=str(item.fileid), code=item.pickcode, size=item.size)
            for name, path in copied.items():
                require(upload_limit.upload(plugin, chain.upload_file, folder, path, name), "字幕回传未确认")
                check = Path(tmp) / "check"
                check.mkdir(exist_ok=True)
                uploaded = op.get_item_strict(dest / name)
                readback = chain.download_file(uploaded, check) if uploaded else None
                require(readback and Path(readback).read_bytes() == path.read_bytes(), "字幕回读不一致")
        plugin._post_process_item("验证替换", parsed, None if cloud else video, item, folder,
                                  pre_scraped_meta=meta, sub_searched=bool(copied) or skip, sync_emby=False,
                                  reuse_folder=folders[0], prepared=pipeline.collect(prepared))
        if plugin._config.get("emby_refresh_enabled"):
            plugin._refresh_emby(item)
        row.update(phase="verify", since=time.time())
        save(plugin._mteam_store, number, row)


def emby(plugin, target, code, required):
    host, key = plugin._get_emby_credentials()
    require(host and key, "缺少 Emby 配置")
    response = requests.get(host + "/emby/Items", params={
        "Recursive": "true", "Fields": "Path,MediaSources,MediaStreams",
        "SearchTerm": (parse_file(target).number if parse_file(target) else target.stem), "IncludeItemTypes": "Movie,Video"},
        headers={"X-Emby-Token": key}, timeout=12, allow_redirects=False)
    response.raise_for_status()
    for item in response.json()["Items"]:
        if item.get("Path") != str(target.with_suffix(".strm") if code else target):
            continue
        sources = item.get("MediaSources") or []
        seen = {Path(t.get("Path") or "").name for t in item.get("MediaStreams") or []
                if t.get("Type") == "Subtitle" and t.get("IsExternal")}
        if len(sources) != 1 or not set(required) <= seen:
            continue
        path = sources[0].get("Path", "")
        if (matches(path, code) if code else path == str(target)):
            return True
    return False


def finish(plugin, chain, op, row, source):
    target = Path(row["target"])
    number = row["number"]
    local = row.get("storage") == "local"
    require(local == (op is None), "存储不可用")
    check_scope(plugin, row)
    stat = cloud_stat(op.get_item_strict(source)) if row.get("key") else plugin._source_stat(source)
    require(str(source) == row["source"] and stat == row["stat"], "新版来源变化")
    require(target.resolve() == target and target.parent.parent == Path(row["destination"]),
            "新版路径变化")
    required = set(row["subs"])
    if local:
        require(plugin._source_stat(target) == row["target_stat"], "新版文件变化")
    else:
        item = op.get_item_strict(target)
        require(item and str(item.fileid) == row["fileid"] and item.pickcode == row["code"]
                and item.size == row["size"], "新版文件变化")
        entries = chain.list_files(op.get_item_strict(target.parent), recursion=False)
        by_name = {x.name: x for x in entries or []}
        require(entries and len(entries) == len(by_name) and
                [x.name for x in entries if is_video_file(x.name)] == [target.name], "新版文件不唯一")
        required.update(x for x in by_name if Path(x).suffix.lower() in subtitles.SUB_EXTS)
        mirror = target.with_suffix(".strm")
        if not (mirror.is_file() and mirror.resolve() == mirror
                and matches(mirror.read_text().strip(), item.pickcode)):
            return False
    required.update(x.name for x in target.parent.iterdir() if x.suffix.lower() in subtitles.SUB_EXTS)
    for name in required | {target.stem + ext for ext in (".nfo", "-poster.jpg", "-thumb.jpg")}:
        path = target.parent / name
        if not (path.is_file() and path.resolve() == path and path.stat().st_size
                and (local or (name in by_name and path.stat().st_size == by_name[name].size))):
            return False
        digest = row["digests"].get(name)
        if digest:
            require(hashlib.sha256(path.read_bytes()).hexdigest() == digest, "字幕内容变化")
    if not emby(plugin, target, row.get("code"), required):
        return False
    folders = check_scope(plugin, row)
    if row.get("remove_old") is True:
        if local:
            require(target.is_file() and target.resolve() == target
                    and plugin._source_stat(target) == row["target_stat"], "播放核验期间新版文件变化")
        require(replacement_files.delete_verified(plugin), "旧版清理设置变化，已保留")
        require(set(row["proofs"]) == {str(p) for p in folders}, "旧版目录变化")
        if row["phase"] == "switching":
            plan = row["cleanup_plan"]
            archive = ARCHIVE / row["tid"] / "0" / folders[0].name
            require(len(folders) == 1 and folders[0] == target.parent == Path(plan["path"])
                    and str(archive) == row["holding"] and not local, "切换记录变化")
            replacement_files.discard(plugin, chain, op, row, plan, archive)
        else:
            plans = []
            for folder in folders:
                require(folder != target.parent, "新旧目录重叠")
                remote, proof, video, _ = snapshot(chain, op, folder, number)
                require(proof == row["proofs"][str(folder)], "旧目录已变化")
                plans.append(replacement_files.plan(chain, remote, folder, video, row))
            # Single compatible STRM paths are switched in place, then verified again.
            same = (not local and not row.get("subtitle_skip") and len(plans) == 1 and folders[0].parent == target.parent.parent
                    and Path(plans[0]["name"]).stem == target.stem)
            row.update(phase="archiving", rollback=[])
            save(plugin._mteam_store, number, row)
            if same:
                archive = ARCHIVE / row["tid"] / "0" / folders[0].name
                row.update(holding=str(archive))
                save(plugin._mteam_store, number, row)
                replacement_files.switch(plugin, chain, op, row, plans[0], target, archive)
                return False
            for plan in plans:
                replacement_files.discard(plugin, chain, op, row, plan)
        row.update(removed=True, reason="旧片和旧镜像已清理")
    else:
        moves = []
        for path, expected in row["proofs"].items():
            folder = Path(path)
            remote, proof, old, subs = snapshot(chain, op, folder, number)
            require(proof == expected, "旧目录已变化")
            hidden = folder.with_name("." + folder.name + ".rollback-" + row["tid"])
            archive = ARCHIVE / row["tid"] / str(len(moves)) / folder.name if not local else hidden
            require(not hidden.exists() and not hidden.is_symlink()
                    and (local or not op.get_item_strict(archive)), "回退目录已存在")
            moves.append((folder, remote, archive, hidden))
        require(set(row["proofs"]) == {str(p) for p in check_scope(plugin, row)}, "旧版清单已变化")
        row.update(phase="archiving", rollback=[[str(p), str(b), "" if local else str(h)] for p, _, b, h in moves])
        save(plugin._mteam_store, number, row)
        for folder, remote, archive, hidden in moves:
            require(enabled(plugin), "替换已关闭")
            if not local:
                require(plugin._ensure_cloud_folder(chain, str(archive.parent))
                        and op.move(remote, archive.parent, folder.name), "旧片归档未确认，勿重复移动")
                restored = op.get_item_strict(archive)
                require(restored and restored.fileid == remote.fileid, "归档身份未确认")
            folder.rename(hidden)
            for strm in hidden.glob("*.strm"):
                strm.rename(strm.with_suffix(".strm.bak"))
    row.update(phase="done")
    save(plugin._mteam_store, number, row)
    plugin._add_history(row.get("origin", "馒头") + "替换", number, number, str(source), str(target),
                        row["badges"], "保留旧字幕" if row["subs"] else ("已跳过旧字幕" if row.get("subtitle_skip") else ""), "成功",
                        "旧版已清理" if row.get("removed") else "旧片已归档，可回退", row.get("storage", "u115"))
    if row.get("key"):
        plugin._watcher.mark_processed(row["key"], str(source), str(target), "done")
    else:
        if local:
            item = FileItem(storage="local", type="file", path=str(target), name=target.name,
                            size=target.stat().st_size)
        if row.get("origin", "馒头") == "馒头":
            plugin._mteam_store.mark_number_done(number)
        if plugin._config.get("qb_auto_delete_enabled", True):
            plugin._queue_verified_source(source, number, item,
                                          int(plugin._config.get("qb_auto_delete_delay", 5) or 5))
    return True


def review(store, row, exc):
    reason = str(exc) if isinstance(exc, Review) else type(exc).__name__
    if row["phase"] != "done":
        row.update(phase="review", reason=reason)
        save(store, row["number"], row)
    logger.warning(f"[JavOrganizer] {row['number']} 替换需核对，保留文件：{reason}")


def storage(plugin, row):
    if row["storage"] == "local":
        return None, None
    chain = StorageChain()
    require(row["storage"] == plugin._cloud_storage_name() in PROVIDERS, "接口已变化")
    op = plugin._get_cloud_oper(chain)
    require(op and callable(getattr(op, "get_item_strict", None)), "存储不支持严格核验")
    return chain, op


def check_download(plugin, video):
    """Local watch also sees unfinished qB files before the completion event."""
    require(video.resolve() == video and video.stat().st_size > 0 and plugin._is_in_local_watch(str(video)),
            "本地来源不明确")
    for _, qb in plugin._get_qb_services(allow_fallback_all=True):
        tasks, failed = qb.get_torrents()
        require(not failed, "无法检查下载状态")
        for task in tasks or []:
            if Path(task.save_path) not in video.parents:
                continue
            content = getattr(task, "content_path", "")
            if content and Path(content) != video and Path(content) not in video.parents:
                continue
            files = qb.get_files(task.hash)
            require(files, "下载清单不完整")
            matches = [x for x in files if Path(task.save_path) / x.name == video]
            if matches:
                require(len(matches) == 1 and float(task.progress) == float(matches[0].progress) == 1
                        and video.stat().st_size == int(matches[0].size)
                        and not str(task.state).lower().startswith(("paused", "stopped", "checking", "error", "missing"))
                        and main_videos(qb_manifest(qb, task, plugin._watch_local_dirs())) == [video],
                        "下载未完成、暂停或多片")
                return
    require(plugin._is_file_settled(video), "本地文件尚未稳定")


def accept(plugin, parsed, video, post_lock, cloud_lock, *, cloud=None, key="", meta=None, siblings=None):
    """Return None only if this input should use the normal transfer path."""
    if not enabled(plugin):
        return None
    number = parsed.number.upper()
    dest_storage = plugin._cloud_storage_name() if cloud else plugin._target_storage()
    store = plugin._mteam_store
    with plugin._ltx_lock:
        old = library(plugin, number, dest_storage).get(number)
        if not old:
            return None
        held = dict(success=False, reason="replacement_review", number=number)
        if cloud:
            plugin._watcher.report(key, str(video), "verify", str(old[0]))
        if any(root in video.parents for root in rules(plugin)):
            return held
        rows = ledger(store, history=True)
        previous = rows.get(number)
        if previous and previous["phase"] not in ("done", "duplicate"):
            return held
        if not cloud and any(r.get("target") == str(video) for r in rows.values()):
            return held
        stat = cloud_stat(cloud) if cloud else plugin._source_stat(video)
        if any(r.get("stat") == stat for r in rows.values()):
            return dict(success=True, skipped=True, reason="already_verified", number=number)
        if not cloud:
            with connect_db(plugin._history_db) as db:
                if db.execute("SELECT 1 FROM organize_history WHERE status='成功' AND src_path=? "
                              "AND upper(number)=? AND entry_type NOT LIKE '%替换' LIMIT 1",
                              (str(video), number)).fetchone():
                    return dict(success=True, skipped=True, reason="existing_source", number=number)
            try:
                check_download(plugin, video)
            except Review as exc:
                return dict(held, reason=str(exc))
        token = secrets.token_hex(8)
        row = dict(number=number, origin="115 转存" if cloud else "qB / 本地", phase="checking",
                   storage=dest_storage, key=key, stat=stat, source=str(video), old=list(map(str, old)),
                   destination=str(rules(plugin)[old[0].parent]), tid=token, token=token, at=time.time())
        if previous:
            store.set_state("old:" + previous["tid"], json.dumps(previous, ensure_ascii=False))
        try:
            require(not siblings, "新版含独立字幕，请核对后处理")
            require(not parsed.part_suffix and eligible(old), "分盘或多版需复核")
            with post_lock, cloud_lock:
                chain, op = storage(plugin, row)
                stage(plugin, chain, op, row, video, rules(plugin), cloud, meta)
            return dict(success=True, number=number, mode="verify", dest=row["target"])
        except Exception as exc:
            review(store, row, exc)
            return held


def mteam_video(plugin, row):
    services = dict(plugin._get_qb_services())
    qb = services[row["downloader"]]
    tasks, failed = qb.get_torrents()
    if failed:
        return None
    # New jobs bind the original infohashes before qB receives the torrent.
    # Older jobs can use the stored ID mapping, or the legacy tag until migration.
    identities = set(row.get("hashes", []))
    found = []
    for task in tasks:
        h = str(task.hash).lower()
        if identities:
            if h in identities:
                found.append(task)
            continue
        legacy = "JO-Upgrade-" + row["tid"] in {v.strip() for v in task.tags.split(",")}
        if legacy or (Path(task.save_path) == Path(row["root"]) and
                      plugin._mteam_store.get_state("infohash:" + h) == row["tid"]):
            found.append(task)
    if (len(found) == 1 and row["phase"] == "submitted"
            and plugin._mteam_store.previously_ingested(str(found[0].hash))):
        row.update(phase="duplicate", reason="与已入库种子相同，跳过替换")
        save(plugin._mteam_store, row["number"], row)
        return None
    if not found or any(t.progress != 1 or str(t.state).lower().startswith(
            ("paused", "stopped", "checking", "error", "missing")) for t in found):
        return None
    require(len(found) == 1, "qB 来源不唯一")
    task = found[0]
    require(Path(task.save_path) == Path(row["root"]) and plugin._mteam_store.get_state(
        f"owner:{row['downloader']}:{task.hash.lower()}") == row["number"], "qB 所有权未确认")
    files = qb_manifest(qb, task, plugin._watch_local_dirs())
    videos = main_videos(files)
    require(len(videos) == 1 and files[videos[0]] >= 50 * 1024**2, "新版过小、分盘或清单不完整")
    return videos[0]


def process(plugin, cloud_lock, post_lock):
    store = plugin._mteam_store
    checked = 0
    # A long download backlog must not delay playback checks for hours.
    pending = reversed(list(ledger(store).items()))
    for num, row in sorted(pending, key=lambda pair: pair[1]["phase"] == "submitted"):
        if row["phase"] not in ("submitted", "verify", "switching"):
            continue
        if row["phase"] == "submitted":
            ahead = getattr(plugin, "_lookahead", None)
            if pipeline.lane.defer_stage(ahead and ahead.status()["state"] != "idle"):
                continue
        if not enabled(plugin):
            return
        if checked >= 4 and row["phase"] != "submitted":
            continue
        if checked >= 5:
            return
        try:
            row.setdefault("storage", "u115")
            if row["storage"] in PROVIDERS and (row["storage"] != plugin._cloud_storage_name()
                                               or plugin._detect_115_risk_cooldown()):
                continue
            if row.get("origin", "馒头") == "馒头":
                if not plugin._config.get("mteam_enabled"):
                    continue
                video = mteam_video(plugin, row)
                if not video:
                    continue
            else:
                video = Path(row["source"])
                if not row.get("key"):
                    check_download(plugin, video)
            checked += 1
            with post_lock, cloud_lock:
                chain, op = storage(plugin, row)
                if row["phase"] == "submitted":
                    if pipeline.lane.defer_stage(False):
                        continue
                    pipeline.lane.staged()
                    stage(plugin, chain, op, row, video, rules(plugin))
                    break
                if finish(plugin, chain, op, row, video):
                    continue
                save(store, num, row)
                require(time.time() - row["since"] < 86400, "附件或播放来源待确认")
        except Exception as exc:
            review(store, row, exc)
