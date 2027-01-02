"""Resume interrupted post-processing without treating the uploaded video as an old edition."""
import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
import time
from pathlib import Path

from app.chain.storage import StorageChain
from app.schemas import FileItem

from . import maintenance, pipeline, upgrades, upload_limit
from .artwork import generate_artwork_files
from .cloud115 import PLUS, PROVIDERS
from .db import connect_db, is_in_mirror_root
from .nfo import write_nfo
from .parser import is_video_file, parse_file
from .subtitles import SUB_EXTS

PROGRESS = {}


class Pending(Exception):
    """Message suitable for the operator, without private paths or provider responses."""


def require(value, message):
    if not value:
        raise Pending(message)


def key(src):
    return "post:" + hashlib.sha256(str(src).encode()).hexdigest()


def checkpoint(plugin, src, number, item):
    store = getattr(plugin, "_mteam_store", None)
    if not store or not src or not src.is_file() or item.storage not in PROVIDERS:
        return
    require(item.fileid and int(item.size or 0) == src.stat().st_size, "未能确认已上传视频")
    store.set_state(key(src), json.dumps(dict(number=number, path=str(item.path), storage=item.storage,
        fileid=str(item.fileid), stamp=plugin._source_stat(src))))


def clear(plugin, src):
    store = getattr(plugin, "_mteam_store", None)
    if store and src:
        with connect_db(store.db_path) as db:
            db.execute("DELETE FROM mteam_state WHERE key=?", (key(src),))


def expects_cleanup(store, number):
    with connect_db(store.db_path) as db:
        return bool(db.execute("SELECT 1 FROM mteam_state WHERE key LIKE 'owner:%' AND value=? COLLATE NOCASE LIMIT 1",
                               (number,)).fetchone())


def is_retry(plugin, src):
    watcher = getattr(plugin, "_watcher", None)
    if not watcher or not isinstance(watcher.db_path, (str, Path)):
        return False
    with connect_db(watcher.db_path) as db:
        return bool(db.execute("SELECT 1 FROM issues WHERE src=? AND reason IN "
                               "('qb_failed','qb_timeout','qb_review')", (str(src),)).fetchone())


def plan(plugin, src, number):
    """Only the original upload, or an exact legacy source/target pair, can enter recovery."""
    store = getattr(plugin, "_mteam_store", None)
    if not store:
        return None
    saved = store.get_state(key(src))
    if saved:
        return json.loads(saved)
    if plugin._target_storage() not in PROVIDERS:
        return None
    watcher = getattr(plugin, "_watcher", None)
    if not watcher or not isinstance(watcher.db_path, (str, Path)):
        return None
    with connect_db(watcher.db_path) as db:
        issue = db.execute("SELECT source_stamp FROM issues WHERE src=? AND reason IN "
                           "('qb_failed','qb_timeout','qb_review')", (str(src),)).fetchone()
    if not issue:
        return None
    with connect_db(plugin._history_db) as db:
        rows = db.execute("SELECT DISTINCT dest_path,storage FROM organize_history WHERE number=? "
                          "AND src_path=? AND dest_path<>'' AND entry_type IN ('qB整理','补刮附件') "
                          "AND status IN ('成功','失败')", (number, str(src))).fetchall()
    if not rows:
        return None
    require(len(rows) == 1, "同一来源对应多个目标，已保留文件")
    path, storage = rows[0]
    return dict(number=number, path=path, storage=storage or plugin._target_storage(),
                fileid="", stamp=issue[0])


def stream_ok(target, item):
    path = target.with_suffix(".strm")
    return (path.is_file() and path.resolve() == path and 0 < path.stat().st_size < 8192
            and upgrades.matches(path.read_text().strip(), getattr(item, "pickcode", None)))


def verify(plugin, src, parsed, row, chain):
    provider = plugin._target_storage()
    path = Path(row["path"])
    dest = parse_file(path.name)
    require(provider in PROVIDERS and (provider == row["storage"] or
            (plugin._config.get("cloud115_same_account") and row["storage"] in PROVIDERS)), "入库接口已变化")
    require(row["stamp"] and plugin._source_stat(src) == row["stamp"] and src.resolve() == src,
            "无法核实原下载文件，已保留")
    require(path.is_absolute() and ".." not in path.parts and dest and dest.number == parsed.number == row["number"]
            and is_video_file(path.name) and not path.is_relative_to(upgrades.ARCHIVE), "原目标与当前番号不一致")
    op = plugin._get_cloud_oper(chain, provider)
    require(op, "115 存储接口不可用")
    folder = chain.get_item(FileItem(storage=provider, path=str(path.parent) + "/"))
    if (not folder and provider == PLUS and op.get_item_strict(path.parent) is None
            and op.get_item_strict(path) is None):
        return None
    require(folder and folder.fileid and Path(folder.path) == path.parent, "无法核实原目录")
    files = chain.list_files(folder, recursion=False)
    require(files is not None, "115 目录查询失败")
    videos = [it for it in files if it.type == "file" and is_video_file(it.name)]
    if not videos:
        require(provider == PLUS and op.get_item_strict(path) is None, "无法严格确认原视频缺失，等待重试")
        return None
    require(len(videos) == 1 and videos[0].name == path.name, "目录包含其他版本或分盘，未改动")
    item = videos[0]
    require(item.fileid and Path(item.path) == path and int(item.size or 0) == src.stat().st_size,
            "原视频路径或大小不一致")
    if row["fileid"]:
        require(str(item.fileid) == row["fileid"], "115 视频身份已变化，未改动")
    else:
        require(stream_ok(path, item), "旧记录缺少可核实的 STRM，未改动")
    return folder, item, files


def reupload(plugin, src, parsed, row, chain, meta, prepared=None):
    path = Path(row["path"])
    require(row["fileid"] and row["storage"] == PLUS and plugin._target_storage() == PLUS,
            "旧记录无法核实目标，未重新上传")
    require(not path.with_suffix(".strm").exists(), "原播放文件仍在，未重新上传")
    parent = plugin._ensure_cloud_folder(chain, str(path.parent))
    require(parent and Path(parent.path) == path.parent, "无法确认原上传目录")
    current = chain.list_files(parent, recursion=False)
    op = plugin._get_cloud_oper(chain, PLUS)
    require(current is not None and not any(is_video_file(f.name) for f in current)
            and op.get_item_strict(path) is None and plugin._source_stat(src) == row["stamp"]
            and plugin._enabled, "原视频状态变化，未重新上传")
    PROGRESS[str(src)] = "重新上传缺失视频"
    if not any(Path(f.name).suffix.lower() in SUB_EXTS for f in current) and not (
            path.parent.is_dir() and any(f.suffix.lower() in SUB_EXTS for f in path.parent.iterdir())):
        prepared = pipeline.during_upload(plugin, src, parsed, meta, path.name, prepared)
    uploaded = upload_limit.upload(plugin, chain.upload_file, parent, src, path.name)
    item = op.get_item_strict(path)
    require(uploaded and item and item.fileid and str(uploaded.fileid) == str(item.fileid)
            and Path(item.path) == path and plugin._source_stat(src) == row["stamp"],
            "视频重传未确认，保留下载")
    checkpoint(plugin, src, parsed.number, item)
    result = verify(plugin, src, parsed, plan(plugin, src, parsed.number), chain)
    require(result, "视频重传后无法确认，保留下载")
    return result, prepared


def missing_art(plugin, tmp, meta, badges, path):
    cfg = plugin._config
    return generate_artwork_files(tmp, path.stem, meta.cover_url, meta.poster_url, badges=badges,
        watermark_enabled=cfg.get("watermark_enabled", True), watermark_thumb=cfg.get("watermark_thumb", True),
        watermark_style=cfg.get("watermark_style") or "pill_row",
        watermark_position=cfg.get("watermark_position") or "top_left",
        watermark_font=cfg.get("watermark_font") or "pmzd", watermark_custom_font=cfg.get("watermark_custom_font") or "",
        proxy=cfg.get("proxy") or None, use_mp_proxy=cfg.get("use_mp_proxy", True),
        sample_urls=meta.sample_images or [], download_extrafanart=cfg.get("extrafanart_enabled", False),
        extrafanart_max=int(cfg.get("extrafanart_max") or 6))


def mirror(source, target):
    require(not target.is_symlink() and target.parent.resolve() == target.parent, "镜像路径不安全")
    if target.exists():
        require(target.is_file() and target.stat().st_size, "镜像中有空文件或目录冲突")
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as td:
        staged = Path(td) / target.name
        shutil.copyfile(source, staged)
        os.link(staged, target)


def repair(plugin, src, parsed, meta, chain, folder, item, files, prepared=None):
    cfg = plugin._config
    path = Path(item.path)
    stem = path.stem
    badges = plugin._filter_enabled_badges(parsed.get_watermark_badges(
        use_crack_model_badge=cfg.get("watermark_crack_model", True)))
    mirror_enabled = cfg.get("mirror_local_media", True) and is_in_mirror_root(path, cfg)
    seen = {x.name.casefold(): x for x in files}
    require(len(seen) == len(files), "目标存在同名文件")
    checked = maintenance.inspect_files(path, files, parsed.number)
    names = [stem + ext for ext in (".nfo", "-poster.jpg", "-thumb.jpg", "-fanart.jpg")]
    if checked["poster"]:
        names[1] = next(f.name for f in files if f.type == "file" and f.size
                        and f.name.casefold().startswith(stem.casefold()+"-poster.")
                        and Path(f.name).suffix.lower() in (".jpg",".jpeg",".png",".webp"))
    with tempfile.TemporaryDirectory(prefix="javrepair_") as td:
        tmp = Path(td).resolve()
        generated = {}
        if not checked["nfo"]:
            generated[names[0]] = write_nfo(tmp, stem, meta, parsed)
        extra_names = []
        if cfg.get("extrafanart_enabled") and meta.sample_images:
            limit = max(1, min(12, int(cfg.get("extrafanart_max") or 6)))
            count = min(limit, len(set(meta.sample_images) - {meta.cover_url, ""}))
            extra_names = [f"extrafanart/fanart{i+1}.jpg" for i in range(count)]
        extra_dir = seen.get("extrafanart")
        existing_extra = set()
        if extra_dir and extra_names:
            require(extra_dir.type == "dir" and extra_dir.name == "extrafanart", "剧照目录冲突")
            listing = chain.list_files(extra_dir, recursion=False)
            require(listing is not None, "剧照目录查询失败")
            existing_extra = {"extrafanart/" + f.name for f in listing if f.type == "file" and f.size}
        if any(name.casefold() not in seen for name in names[1:]) or set(extra_names) - existing_extra:
            for art in missing_art(plugin, tmp, meta, badges, path).values():
                if art.parent == tmp and art.name in names:
                    generated[art.name] = art
                elif art.parent.name == "extrafanart":
                    generated["extrafanart/"+art.name] = art
        remote_subs = [f.name for f in files if Path(f.name).suffix.lower() in SUB_EXTS]
        local_subs = mirror_enabled and path.parent.is_dir() and any(
            f.suffix.lower() in SUB_EXTS for f in path.parent.iterdir())
        if mirror_enabled and not local_subs and remote_subs:
            for name in remote_subs:
                require(Path(name).name == name, "字幕名称异常")
                if name.casefold().startswith(stem.casefold() + "."):
                    names.append(name)
        if not remote_subs and not local_subs and cfg.get("sub_enabled", True) and getattr(plugin, "_sub_finder", None):
            PROGRESS[str(src)] = "匹配缺失字幕"
            searched, sub = pipeline.consume(plugin, prepared, src, parsed, tmp, stem)
            if not searched and parsed.category == "domestic":
                sub = plugin._sub_finder._from_local_sibling(src, tmp, stem, parsed.number)
            elif not searched:
                sub = plugin._sub_finder.find_and_prepare(parsed=parsed, out_dir=tmp, stem=stem,
                    source_video=src, cid_provider=None, expected_duration_sec=(meta.runtime or 0)*60 or None, meta=meta)
            if sub and sub.local_path:
                p = Path(sub.local_path)
                require(p.parent == tmp and p.suffix.lower() in SUB_EXTS and p.name.startswith(stem + "."),
                        "字幕生成路径异常")
                generated[p.name] = p
                names.append(p.name)
        PROGRESS[str(src)] = "补齐附件和本地镜像"
        extra = [k for k in extra_names if k in generated or k in existing_extra]
        for parent, wanted in [(folder, names), (extra_dir, extra)]:
            if not wanted:
                continue
            if not parent:
                parent = plugin._ensure_cloud_folder(chain, str(path.parent / "extrafanart"))
            require(parent, "无法确认附件目录")
            current = chain.list_files(parent, recursion=False)
            require(current is not None, "附件目录查询失败")
            entries = {x.name.casefold(): x for x in current}
            require(len(entries) == len(current), "附件重名，已保留原件")
            if parent is folder:
                video = entries.get(path.name.casefold())
                require(video and str(video.fileid) == str(item.fileid), "补刮期间视频已变化")
            for rel in wanted:
                require(Path(rel).parent == Path("extrafanart" if parent is not folder else "."), "附件相对路径异常")
                name = Path(rel).name
                require(Path(name).name == name and name not in ("", ".", ".."), "附件名称异常")
                old = entries.get(name.casefold())
                target = path.parent / rel
                if old:
                    require(old.type == "file" and old.size and old.name == name, "已有附件状态异常，未覆盖")
                    if mirror_enabled and target.exists():
                        require(target.resolve() == target and target.is_file() and target.stat().st_size,
                                "本地附件状态异常，已保留原件")
                    elif mirror_enabled:
                        with tempfile.TemporaryDirectory(dir=tmp) as cache:
                            local = chain.download_file(old, Path(cache))
                            require(local and Path(local).stat().st_size == int(old.size), "读取原附件失败")
                            mirror(Path(local), target)
                    continue
                p = generated.get(rel)
                require(p and p.is_file() and p.resolve().is_relative_to(tmp) and p.stat().st_size,
                        "附件生成不完整，请检查封面来源")
                require(plugin._enabled and cfg is plugin._config, "设置已变化，请重试")
                if p.suffix.lower() in SUB_EXTS:
                    require(not any(Path(k).suffix.lower() in SUB_EXTS for k in entries), "已有新字幕，未覆盖")
                uploaded = upload_limit.upload(plugin, chain.upload_file, parent, p, name)
                require(uploaded and uploaded.fileid and int(uploaded.size or 0) == p.stat().st_size,
                        "附件上传未确认，原视频已保留")
                if mirror_enabled:
                    mirror(p, target)
            after = chain.list_files(parent, recursion=False)
            found = {x.name for x in after or [] if x.type == "file" and x.size}
            require(all(Path(rel).name in found for rel in wanted), "云端附件未齐，稍后重试")
    return badges


def resume(plugin, src, parsed, row, post_lock, cloud_lock, prepared=None):
    name = str(src)
    PROGRESS[name] = "核对原视频和附件"
    chain = StorageChain()
    config = plugin._config
    with post_lock, cloud_lock:
        require(plugin._enabled and config is plugin._config, "设置已变化，请重试")
        inventory = verify(plugin, src, parsed, row, chain)
        parsed = plugin._enrich_parsed_from_mteam(parsed)
        meta = plugin._scraper.get_cached(parsed.number) or plugin._scrape_and_translate(parsed)
        require(meta and meta.number == parsed.number and meta.source != "local", "未匹配到原视频资料")
        if inventory is None:
            inventory, prepared = reupload(plugin, src, parsed, row, chain, meta, prepared)
        folder, item, entries = inventory
        path = Path(item.path)
        checkpoint(plugin, src, parsed.number, item)
        PROGRESS[name] = "补齐缺失的 NFO 和图片"
        badges = repair(plugin, src, parsed, meta, chain, folder, item, entries, prepared)
        webhook = plugin._config.get("webhook_url")
        if webhook and not stream_ok(path, item):
            require(not path.with_suffix(".strm").exists(), "STRM 指向其他视频，已保留文件")
            PROGRESS[name] = "通知 OneStrm 补建播放文件"
            plugin._send_webhook(webhook, item, str(path.parent), target_diritem=folder, source_path=name)
            for _ in range(3):
                if stream_ok(path, item):
                    break
                time.sleep(1)
            if not stream_ok(path, item):
                proof = plan(plugin, src, parsed.number)
                require(proof and proof.get("fileid") == str(item.fileid), "等待播放文件时上传记录变化")
                proof["await_stream"] = time.time()
                plugin._mteam_store.set_state(key(src), json.dumps(proof))
                raise Pending("已通知 OneStrm，等待 STRM 生成后重试")
        if plugin._config.get("emby_refresh_enabled"):
            PROGRESS[name] = "确认 Emby 播放来源"
            require(item.pickcode, "缺少 115 播放标识")
            if not upgrades.emby(plugin, path, item.pickcode, []):
                plugin._refresh_emby(item)
                for _ in range(3):
                    time.sleep(1)
                    if upgrades.emby(plugin, path, item.pickcode, []):
                        break
                else:
                    raise Pending("已刷新 Emby，等待确认播放来源")
        PROGRESS[name] = "核验入库结果"
        proof = plan(plugin, src, parsed.number)
        require(proof and verify(plugin, src, parsed, proof, chain), "入库后原视频核验失败")
        require(plugin._enabled and config is plugin._config, "设置已变化，请重试")
        require(plugin._source_stat(src) == row["stamp"], "来源变化，保留下载")
        with connect_db(plugin._history_db) as db:
            done = db.execute("SELECT 1 FROM organize_history WHERE status='成功' AND src_path=? "
                              "AND dest_path=? AND storage=?", (name, str(path), item.storage)).fetchone()
        if not done:
            plugin._add_history("补刮附件", parsed.number, meta.display_title, name, str(path),
                                badges, "", "成功", "复用已核实视频，补齐缺失附件", item.storage)
            with connect_db(plugin._history_db) as db:
                require(db.execute("SELECT 1 FROM organize_history WHERE status='成功' AND src_path=? "
                                   "AND dest_path=? AND storage=?", (name, str(path), item.storage)).fetchone(),
                        "保存入库结果失败")
        plugin._mteam_store.mark_number_done(parsed.number)
        plugin._update_pending_115_upload(str(path.parent), add=False)
        if plugin._config.get("qb_auto_delete_enabled", True):
            PROGRESS[name] = "登记延迟清理"
            delay = max(1, int(plugin._config.get("qb_auto_delete_delay", 5) or 5))
            queued = plugin._queue_verified_source(src, parsed.number, item, delay, retry=True)
            if queued is False or (queued is None and expects_cleanup(plugin._mteam_store, parsed.number)):
                raise Pending("附件已补齐，qB 来源未核实，保留下载")
        clear(plugin, src)
    return dict(success=True, reason="repaired", dest=str(path), storage=item.storage)
