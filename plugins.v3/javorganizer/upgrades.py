"""Staged M-Team upgrades. Never reuse or delete an old movie folder."""
from __future__ import annotations

from collections import defaultdict
import json
from pathlib import Path
import re
import sqlite3
import tempfile
import time
from urllib.parse import parse_qs, urlsplit

import requests
from app.chain.storage import StorageChain
from app.log import logger

from . import subtitles
from .parser import parse_file, is_video_file
from .router import parse_routing_rules
from .safety import qb_manifest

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
    for line in str(plugin._config.get("mteam_ltx_dirs", DEFAULT)).splitlines():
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


def library(plugin):
    if plugin._target_storage() != "u115":
        return {}
    mapping = rules(plugin)
    found = defaultdict(set)
    with sqlite3.connect(plugin._history_db) as db:
        rows = db.execute("SELECT number,dest_path FROM organize_history WHERE status='成功' "
                          "AND coalesce(storage,'') IN ('','u115')")
        for number, path in rows:
            parent = Path(path).parent
            if parent.parent in mapping and not parent.name.startswith("."):
                found[number.upper()].add(parent)
    # Subtitle migration may have changed the folder since the history was written.
    for root in mapping:
        if root.is_dir() and root.resolve() == root:
            for folder in root.iterdir():
                if folder.name.startswith(".") or folder.is_symlink() or not folder.is_dir():
                    continue
                parsed = parse_file(folder.name + ".mp4")
                if parsed:
                    found[parsed.number.upper()].add(folder)
    return {n: sorted(paths, key=lambda p: (list(mapping).index(p.parent), p.name))
            for n, paths in found.items()}


def eligible(paths):
    return len(paths) == len({p.parent for p in paths}) and not any(
        ".." in p.parts or p.name.endswith("-MT240") for p in paths)


def ledger(store):
    if not store:
        return {}
    with sqlite3.connect(store.db_path) as conn:
        return {k[4:]: json.loads(v) for k, v in conn.execute(
            "SELECT key,value FROM mteam_state WHERE key LIKE 'ltx:%' ORDER BY updated_at DESC")}


def save(store, number, row):
    store.set_state("ltx:" + number, json.dumps(row, ensure_ascii=False))


def aligned(files, video):
    env = subtitles._extract_audio_speech_envelope(video, frame_hz=10, timeout=600)
    require(env, "本地音轨不可用")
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
            require(result is not None, "字幕与本地音轨匹配度不足")
            offsets.append(result[0])
        require(max(offsets)-min(offsets) <= 0.8, "疑似不同剪辑，字幕偏移不一致")
        shift = sorted(offsets)[1]
        require(cues[0][0]+shift >= -0.2 and cues[-1][1]+shift <= len(env)/10+1, "字幕越界")
        if abs(shift) >= 0.5:
            body = subtitles._shift_subtitle_text(body, ext, shift)
        path.write_text(body, encoding="utf-8")


def snapshot(chain, op, folder, number):
    require(folder.resolve() == folder and folder.is_dir(), "请核对旧版镜像目录")
    remote = op.get_item_strict(folder)
    require(remote and remote.type == "dir" and remote.fileid, "旧版目录不存在")
    items = chain.list_files(remote, recursion=False)
    require(items and len({x.name for x in items}) == len(items), "无法核对旧目录")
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


def stage(plugin, chain, op, row, video, mapping):
    number = row["number"]
    src_stat = plugin._source_stat(video)
    parsed = parse_file(video)
    require(parsed and parsed.number.upper() == number and not parsed.part_suffix, "新版番号或分盘不符")
    parsed = plugin._enrich_parsed_from_mteam(parsed)
    parsed.is_ltx = parsed.is_cracked = True
    parsed.crack_model = "LTX"
    folders = [Path(x) for x in row["old"]]
    require(all(p.parent in mapping and ".." not in p.parts for p in folders)
            and str(mapping[folders[0].parent]) == row["destination"], "目录规则已变化")
    dest = Path(row["destination"]) / (number + "-MT240")
    require(dest.resolve() == dest and not dest.exists() and not op.get_item_strict(dest),
            "新版目录已存在")
    proofs, copied = {}, {}
    stem = number + "-LTX"
    with tempfile.TemporaryDirectory() as tmp:
        for i, folder in enumerate(folders):
            if not folder.exists() and not op.get_item_strict(folder):
                continue  # Stale history after a move.
            _, proofs[str(folder)], old, subs = snapshot(chain, op, folder, number)
            for sub in subs:
                name = stem + sub.name[len(Path(old.name).stem):]
                work = Path(tmp) / str(i)
                work.mkdir(exist_ok=True)
                saved = chain.download_file(sub, work)
                require(saved and Path(saved).is_relative_to(work) and Path(saved).is_file()
                        and Path(saved).stat().st_size == sub.size, "旧字幕下载失败")
                local = folder / sub.name
                if local.exists():
                    require(not local.is_symlink() and local.read_bytes() == Path(saved).read_bytes(),
                            "本地与云端字幕不一致")
                if name in copied:
                    require(copied[name].read_bytes() == Path(saved).read_bytes(), "多版字幕冲突")
                else:
                    copied[name] = Path(saved)
        require(proofs and str(folders[0]) in proofs, "首选旧目录已迁移，请复核")
        if folders[0].parent.name == "LTX字幕":
            require(copied, "字幕分区未找到旧字幕")
        if copied:
            aligned(copied.values(), video)
            parsed.has_chinese_sub = True
        meta = plugin._scrape_and_translate(parsed)
        require(meta and meta.source != "local", "新版资料不完整")
        require(plugin._enabled and plugin._config.get("mteam_enabled")
                and plugin._config.get("mteam_replace_ltx") and src_stat == plugin._source_stat(video),
                "来源变化或替换已停用")
        row.update(phase="staging", source=str(video), stat=src_stat, proofs=proofs,
                   target=str(dest / (stem + video.suffix)), subs=list(copied))
        save(plugin._mteam_store, number, row)
        folder = plugin._ensure_cloud_folder(chain, str(dest))
        require(folder and chain.list_files(folder, recursion=False) == [], "新版目录非空")
        require(chain.upload_file(folder, video, Path(row["target"]).name), "新版上传未确认")
        item = op.get_item_strict(Path(row["target"]))
        require(item and item.fileid and item.size == video.stat().st_size and item.pickcode,
                "新版文件核验失败")
        row.update(fileid=str(item.fileid), code=item.pickcode)
        for name, path in copied.items():
            require(chain.upload_file(folder, path, name), "字幕回传未确认")
            check = Path(tmp) / "check"
            check.mkdir(exist_ok=True)
            uploaded = op.get_item_strict(dest / name)
            readback = chain.download_file(uploaded, check) if uploaded else None
            require(readback and Path(readback).read_bytes() == path.read_bytes(), "字幕回读不一致")
        plugin._post_process_item("馒头升级", parsed, video, item, folder,
                                  pre_scraped_meta=meta, sub_searched=bool(copied), sync_emby=False)
        if plugin._config.get("emby_refresh_enabled"):
            plugin._refresh_emby(item)
        row.update(phase="verify", since=time.time())
        save(plugin._mteam_store, number, row)


def emby(plugin, target, code, required):
    host, key = plugin._get_emby_credentials()
    require(host and key, "缺少 Emby 配置")
    response = requests.get(host + "/emby/Items", params={
        "Recursive": "true", "Fields": "Path,MediaSources,MediaStreams",
        "SearchTerm": target.stem.removesuffix("-LTX"), "IncludeItemTypes": "Movie,Video"},
        headers={"X-Emby-Token": key}, timeout=12, allow_redirects=False)
    response.raise_for_status()
    for item in response.json()["Items"]:
        if item.get("Path") != str(target.with_suffix(".strm")):
            continue
        sources = item.get("MediaSources") or []
        seen = {Path(t.get("Path") or "").name for t in item.get("MediaStreams") or []
                if t.get("Type") == "Subtitle" and t.get("IsExternal")}
        if len(sources) == 1 and matches(sources[0].get("Path", ""), code) and set(required) <= seen:
            return True
    return False


def finish(plugin, chain, op, row, source):
    target = Path(row["target"])
    number = row["number"]
    item = op.get_item_strict(target)
    require(str(source) == row["source"] and plugin._source_stat(source) == row["stat"]
            and item and str(item.fileid) == row["fileid"] and item.size == source.stat().st_size
            and item.pickcode == row["code"], "新版文件或 qB 来源变化")
    entries = chain.list_files(op.get_item_strict(target.parent), recursion=False)
    by_name = {x.name: x for x in entries or []}
    required = set(row["subs"]) | {x for x in by_name if Path(x).suffix.lower() in subtitles.SUB_EXTS}
    for name in required | {target.stem + ext for ext in (".nfo", "-poster.jpg", "-thumb.jpg")}:
        local = target.parent / name
        if not (name in by_name and by_name[name].size and local.is_file()
                and local.resolve() == local and local.stat().st_size == by_name[name].size):
            return False
    mirror = target.with_suffix(".strm")
    if not (mirror.is_file() and mirror.resolve() == mirror and matches(mirror.read_text().strip(), item.pickcode)
            and emby(plugin, target, item.pickcode, required)):
        return False
    require(all(target.parent.joinpath(name).stat().st_size > 0 for name in required), "字幕为空")
    moves = []
    for path, expected in row["proofs"].items():
        folder = Path(path)
        remote, proof, old, subs = snapshot(chain, op, folder, number)
        require(proof == expected, "旧目录已变化")
        backup = ARCHIVE / row["tid"] / str(len(moves))
        local = folder.with_name("." + folder.name + ".rollback-" + row["tid"])
        require(not local.exists() and not local.is_symlink() and not op.get_item_strict(backup / folder.name),
                "回退目录已存在")
        moves.append((folder, remote, backup, local))
    require(plugin._enabled and plugin._config.get("mteam_enabled")
            and plugin._config.get("mteam_replace_ltx"), "已停用")
    row.update(phase="archiving", rollback=[[str(p), str(b/p.name), str(l)] for p, _, b, l in moves])
    save(plugin._mteam_store, number, row)
    for folder, remote, backup, local in moves:
        require(plugin._ensure_cloud_folder(chain, str(backup)) and op.move(remote, backup, folder.name),
                "旧片归档未确认，保留两版，勿重复移动")
        restored = op.get_item_strict(backup / folder.name)
        require(restored and restored.fileid == remote.fileid, "归档身份未确认")
        folder.rename(local)
        for strm in local.glob("*.strm"):
            strm.rename(strm.with_suffix(".strm.bak"))
    row.update(phase="done")
    save(plugin._mteam_store, number, row)
    plugin._add_history("馒头升级", number, number, str(source), str(target), ["LTX"],
                        "保留旧字幕" if row["subs"] else "", "成功", "旧片已归档，可回退", "u115")
    plugin._mteam_store.mark_number_done(number)
    if plugin._config.get("qb_auto_delete_enabled", True):
        plugin._queue_verified_source(source, number, item, int(plugin._config.get("qb_auto_delete_delay", 5) or 5))
    return True


def process(plugin, cloud_lock, post_lock):
    store = plugin._mteam_store
    if plugin._target_storage() != "u115":
        return
    services = dict(plugin._get_qb_services())
    mapping = rules(plugin)
    checked = 0
    for num, row in reversed(list(ledger(store).items())):
        phase = row["phase"]
        if phase not in ("submitted", "verify"):
            continue
        if checked >= 5 or not plugin._enabled or not plugin._config.get("mteam_enabled"):
            return
        try:
            qb = services[row["downloader"]]
            tasks, failed = qb.get_torrents()
            if failed:
                return
            matches_qb = [t for t in tasks if "JO-Upgrade-" + row["tid"] in
                          {v.strip() for v in t.tags.split(",")}]
            if not matches_qb or any(t.progress != 1 or str(t.state).lower().startswith(
                    ("paused", "stopped", "checking", "error", "missing")) for t in matches_qb):
                continue
            require(len(matches_qb) == 1, "qB 来源不唯一")
            task = matches_qb[0]
            require(Path(task.save_path) == Path(row["root"]) and store.get_state(
                f"owner:{row['downloader']}:{task.hash.lower()}") == num, "qB 所有权未确认")
            files = qb_manifest(qb, task, plugin._watch_local_dirs())
            videos = [x for x in files if is_video_file(x.name)]
            require(len(videos) == 1, "新版分盘或清单不完整")
            require(files[videos[0]] >= 50 * 1024**2, "新版影片过小")
            require(all(Path(x).parent in mapping for x in row["old"])
                    and str(mapping[Path(row["old"][0]).parent]) == row["destination"], "目录规则已修改")
            checked += 1
            with post_lock, cloud_lock:
                chain = StorageChain()
                op = plugin._get_cloud_oper(chain)
                if phase == "submitted":
                    stage(plugin, chain, op, row, videos[0], mapping)
                    break
                if finish(plugin, chain, op, row, videos[0]):
                    break
                save(store, num, row)
                require(time.time() - row["since"] < 86400, "新版附件、STRM 或播放来源待确认")
        except Exception as exc:
            reason = str(exc) if isinstance(exc, Review) else type(exc).__name__
            if row["phase"] != "done":
                row.update(phase="review", reason=reason)
                save(store, num, row)
            logger.warning(f"[JavOrganizer] {num} 升级需核对，保留文件：{reason}")
