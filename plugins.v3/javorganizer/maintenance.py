"""Bounded, opt-in library inspection. Repair only missing sidecars of known videos."""
from __future__ import annotations

import json
import os
import uuid
import re
import shutil
import sqlite3
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path

from app.chain.storage import StorageChain
from app.schemas import FileItem

from . import upload_limit
from .artwork import generate_artwork_files
from .db import connect_db, is_in_mirror_root
from .nfo import write_nfo
from .parser import is_video_file, parse_file
from .router import build_target_paths
from .safety import match_subs, subtitle_language
from .subtitles import SUB_EXTS


REASONS = {"qb_failed": "整理失败", "qb_timeout": "整理超时", "qb_review": "多文件或番号异常",
           "network": "网络或刮削源异常", "no_meta": "未找到元数据", "number": "需指定番号",
           "verify": "转存待核实", "subtitle": "字幕待核实", "conflict": "目标冲突"}
PARTS = {"video": "视频", "nfo": "NFO", "poster": "封面", "subtitle": "字幕", "translation": "翻译"}


def inspect_files(video, files, number):
    stem = video.stem.casefold()
    names = {f.name.casefold(): f for f in files if f.type == "file" and int(f.size or 0) > 0}
    item = names.get(video.name.casefold())
    subs = match_subs(video.name, number, [x for x in names.values() if Path(x.name).suffix.lower() in SUB_EXTS])
    return {"video": bool(item), "size": int(item.size) if item else 0,
            "nfo": stem + ".nfo" in names,
            "poster": any(stem + "-poster" + ext in names for ext in (".jpg", ".jpeg", ".png", ".webp")),
            "subtitle": bool(subs), "languages": sorted({subtitle_language(x.name) for x in subs})}


def library_rows(plugin, before, limit, ids):
    with connect_db(plugin._history_db) as db:
        db.row_factory = sqlite3.Row
        sql = """SELECT * FROM organize_history WHERE id IN
                 (SELECT max(id) FROM organize_history WHERE status='成功' AND dest_path<>'' GROUP BY dest_path,storage)"""
        args = []
        if ids:
            sql += " AND id IN (" + ",".join("?" for _ in ids) + ")"
            args.extend(ids)
        if before:
            sql += " AND id<?"
            args.append(before)
        return [dict(r) for r in db.execute(sql + " ORDER BY id DESC LIMIT ?", [*args, limit])]


def _files(chain, storage, video):
    if storage == "local":
        folder = video.parent
        if not folder.is_dir() or folder.resolve() != folder:
            raise ValueError("目录不可用")
        return None, [FileItem(storage="local", path=str(f), name=f.name, type="file", size=f.stat().st_size)
                      for f in folder.iterdir() if not f.is_symlink() and f.is_file()]
    folder = chain.get_item(FileItem(storage=storage, path=str(video.parent) + "/"))
    entries = chain.list_files(folder, recursion=False) if folder else None
    if entries is None:
        raise ValueError("云端目录不可用")
    return folder, entries


def _missing_translation(meta):
    return bool(meta and meta.category != "domestic" and (
        not meta.title_zh or re.search(r"[ぁ-ヿ]", meta.title_zh) or (meta.plot and not meta.plot_zh)))


def _generate(plugin, tmp, path, parsed, parts, meta=None, video=None):
    meta = meta or plugin._scrape_and_translate(parsed)
    if not meta or meta.source == "local":
        return []
    files = []
    if "nfo" in parts:
        files.append(write_nfo(tmp, path.stem, meta, parsed))
    if "poster" in parts:
        cfg = plugin._config
        art = generate_artwork_files(tmp, path.stem, meta.cover_url, meta.poster_url,
            badges=plugin._filter_enabled_badges(parsed.watermark_badges),
            watermark_enabled=cfg.get("watermark_enabled", True),
            watermark_style=cfg.get("watermark_style") or "pill_row",
            watermark_position=cfg.get("watermark_position") or "top_left",
            watermark_font=cfg.get("watermark_font") or "pmzd",
            watermark_custom_font=cfg.get("watermark_custom_font") or "",
            proxy=cfg.get("proxy") or None, use_mp_proxy=cfg.get("use_mp_proxy", True),
            sample_urls=meta.sample_images or [])
        files.extend(f for f in art.values() if f.stem == path.stem + "-poster")
    if "subtitle" in parts and plugin._config.get("sub_enabled", True) and plugin._sub_finder:
        result = plugin._sub_finder.find_and_prepare(cid_provider=plugin._cid_provider(video) if video else None,
                                                     parsed=parsed, out_dir=tmp, stem=path.stem, meta=meta,
                                                     expected_duration_sec=(meta.runtime or 0)*60 or None)
        if result and result.local_path:
            files.append(Path(result.local_path))
    return files


def _publish_translation(plugin, chain, storage, video, meta, parsed):
    """Keep a recoverable original. Stage and verify before making the new NFO visible."""
    with tempfile.TemporaryDirectory(prefix="javtranslate_") as td:
        _publish_file(plugin, chain, storage, video, write_nfo(Path(td), video.stem, meta, parsed))


def _publish_file(plugin, chain, storage, video, generated, mirror=False, expected_size=None):
    token = uuid.uuid4().hex[:12]
    name = generated.name
    if name not in (video.stem + ".nfo", video.stem + "-poster.jpg"):
        raise ValueError("附件名不匹配")
    backup = f"{name}.{token}.bak"
    folder, files = _files(chain, storage, video)
    names = {f.name: f for f in files}
    if (video.name not in names and not (mirror and storage == "local" and name in names)) or not plugin._enabled:
        raise ValueError("视频已变化或任务停止")
    if expected_size is not None and int(names[video.name].size or 0) != expected_size:
        raise ValueError("视频大小已变化")
    if generated.is_symlink() or not generated.stat().st_size:
        raise ValueError("附件无效")
    if storage == "local":
        dest = video.parent / name
        if dest.is_symlink():
            raise ValueError("跳过符号链接")
        with tempfile.NamedTemporaryFile(dir=video.parent, delete=False) as staged:
            staged.write(generated.read_bytes())
        try:
            if dest.exists():
                os.link(dest, video.parent / backup)
                shutil.copymode(dest, staged.name)
                os.replace(staged.name, dest)
            else:
                os.chmod(staged.name, 0o644)
                os.link(staged.name, dest)
        finally:
            Path(staged.name).unlink(missing_ok=True)
        return
    op = plugin._get_cloud_oper(chain, storage)
    if not op:
        raise ValueError("存储不可用")
    temp_name = f"{name}.{token}.tmp"
    if not upload_limit.upload(plugin, chain.upload_file, folder, generated, temp_name):
        raise IOError("上传失败")
    def lookup(filename):
        return chain.get_item(FileItem(storage=storage, path=str(video.parent / filename)))
    staged = lookup(temp_name)
    if not staged or not staged.fileid or int(staged.size or 0) != generated.stat().st_size:
        raise IOError("暂存文件未核实")
    original = names.get(name)
    if original and not op.rename(original, backup):
        raise IOError("备份失败")
    try:
        op.rename(staged, name)
        confirmed = lookup(name)
        if not confirmed or confirmed.fileid != staged.fileid:
            raise IOError("新附件未核实")
    except Exception:
        # Never overwrite an unexpected replacement.
        listing = chain.list_files(folder, recursion=False)
        if original and listing is not None and not any(f.name == name for f in listing):
            saved = lookup(backup)
            if saved and saved.fileid == original.fileid:
                op.rename(saved, name)
        raise


def audit(plugin, lock, action, ids, limit, before):
    rows = library_rows(plugin, before, limit, ids)
    report = []
    chain = None
    for row in rows:
        if not plugin._enabled:
            break
        path = Path(row["dest_path"])
        if not path.is_absolute() or ".." in path.parts or not is_video_file(path.name):
            continue
        storage = row["storage"] or (plugin._cloud_storage_name() if row["entry_type"] == "115转存" else plugin._target_storage())
        rec = {"id": row["id"], "number": row["number"], "path": str(path), "storage": storage,
               "quality": plugin._extract_quality_label(path.name), "version": row["badges"], "written": []}
        report.append(rec)
        try:
            if storage != "local":
                chain = chain or StorageChain()
                time.sleep(0.5)
            with lock:
                folder, entries = _files(chain, storage, path)
            rec.update(inspect_files(path, entries, row["number"]))
            meta = plugin._scraper.get_cached(row["number"])
            rec["translation"] = None if not meta else not _missing_translation(meta)
            parsed = parse_file(path.name)
            if action == "audit" or not rec["video"]:
                continue
            if not parsed or parsed.number != row["number"]:
                rec["error"] = "历史番号与文件名不符，需复核"
                continue
            if action in ("rescrape", "poster"):
                if action == "poster" and rec["poster"] and not any(f.name == path.stem + "-poster.jpg" for f in entries):
                    rec["error"] = "原海报不是标准 JPG 文件，已保留原件"
                    continue
                fresh = (plugin._scraper.scrape(parsed, force_refresh=True) if action == "poster"
                         else plugin._scrape_and_translate(parsed, force_refresh=True))
                if not fresh or fresh.source == "local" or fresh.number.upper() != parsed.number.upper():
                    rec["error"] = "没有取得匹配的在线资料，保留原附件"
                    continue
                with tempfile.TemporaryDirectory(prefix="javrefresh_") as td:
                    part = "poster" if action == "poster" else "nfo"
                    files = _generate(plugin, Path(td), path, parsed, {part}, meta=fresh)
                    if not files:
                        rec["error"] = "没有取得新版附件，保留原文件"
                        continue
                    with lock:
                        _publish_file(plugin, chain, storage, path, files[0], expected_size=rec["size"])
                        rec["written"].append(files[0].name)
                        rec[part] = True
                        if storage != "local" and is_in_mirror_root(path, plugin._config) and plugin._config.get("mirror_local_media", True):
                            mirror = path.parent / files[0].name
                            if mirror.is_file() and not mirror.is_symlink() and path.parent.resolve() == path.parent:
                                _publish_file(plugin, None, "local", path, files[0], mirror=True)
                continue
            if action == "translate":
                if not meta or not plugin._translator.is_ai_ready():
                    rec["error"] = "缺少元数据缓存或翻译服务未就绪"
                    continue
                title, plot, used = plugin._translator.translate_title_and_plot(meta.original_title or meta.title, meta.plot)
                if used and title and (plot or not meta.plot or plugin._translator.plot_translate_mode != "follow_ai"):
                    meta.title_zh = title
                    meta.title_zh_by_ai = True
                    if plot:
                        meta.plot_zh = plot
                    with lock:
                        _publish_translation(plugin, chain, storage, path, meta, parsed)
                    plugin._scraper.save_cache(meta)
                    rec["nfo"] = True
                    rec["translation"] = not _missing_translation(meta)
                    rec["written"].extend(["翻译缓存", "NFO"])
                else:
                    rec["error"] = "补翻失败，保留原译文"
                continue
            missing = {key for key in ("nfo", "poster", "subtitle") if not rec[key]}
            if action == "subtitle":
                missing &= {"subtitle"}
            if not missing:
                continue
            with tempfile.TemporaryDirectory(prefix="javrepair_") as td:
                tmp = Path(td)
                files = _generate(plugin, tmp, path, parsed, missing, video=next((x for x in entries if x.name == path.name), None))
                with lock:
                    folder, latest = _files(chain, storage, path)
                    check = inspect_files(path, latest, parsed.number)
                    if not check["video"] or check["size"] != rec["size"]:
                        raise ValueError("视频已变化")
                    for f in files:
                        if not plugin._enabled or f.resolve().parent != tmp.resolve() or not f.stat().st_size:
                            continue
                        kind = "nfo" if f.suffix == ".nfo" else "subtitle" if f.suffix in SUB_EXTS else "poster"
                        if check[kind] or any(x.name.casefold() == f.name.casefold() for x in latest):
                            continue
                        if storage == "local":
                            with f.open("rb") as src, (path.parent / f.name).open("xb") as dst:
                                shutil.copyfileobj(src, dst)
                        else:
                            if not upload_limit.upload(plugin, chain.upload_file, folder, f, f.name):
                                continue
                            time.sleep(0.5)
                        rec["written"].append(f.name)
                    _, after = _files(chain, storage, path)
                    rec.update(inspect_files(path, after, parsed.number))
        except Exception as e:
            rec["error"] = type(e).__name__
    return {"items": report, "before": rows[-1]["id"] if not ids and len(rows) == limit else 0}


def preview(plugin, lock, paths):
    out = []
    for raw in paths.splitlines():
        if not raw.strip():
            continue
        lp = Path(raw.strip())
        if not lp.is_absolute() or ".." in lp.parts or lp == Path("/"):
            raise ValueError("请输入绝对文件或目录路径")
        if lp.exists():
            targets = plugin._scan_local_manual_targets(lp, 0)
        else:
            with lock:
                sc = StorageChain()
                item = sc.get_item(FileItem(storage=plugin._cloud_storage_name(), path=str(lp)))
                targets = plugin._scan_u115_manual_targets(sc, item, str(lp), 0) if item else []
        for folder, _, video, subs, single in targets:
            parsed = parse_file(video.path, extra_context=Path(folder).name)
            dest = ""
            matched = []
            if parsed:
                matched = match_subs(video.name, parsed.number, subs, single)
                plugin._apply_sibling_sub_badge(parsed, matched)
                local = video.storage == "local" and plugin._target_storage() == "local"
                root = plugin._config.get("target_local_root") if local else None
                _, dest, _ = build_target_paths(parsed=parsed, default_root=root or plugin._default_target_root(),
                    raw_rules=plugin._routing_rules_text(), meta=plugin._scraper.get_cached(parsed.number),
                    preserve_suffix=plugin._config.get("preserve_suffix", True), **plugin._naming_kwargs())
                if local and not root and not plugin._config.get("routing_rules"):
                    dest = str(lp.parent / Path(dest).name) if lp.is_file() else str(Path(folder) / Path(dest).name)
            out.append({"path": video.path, "dest": dest, "subs": [s.name for s in matched],
                        "cleanup": bool(single and dest and Path(dest).parent != Path(folder)
                                        and plugin._config.get("cloud115_clean_empty", True))})
            if len(out) >= 50:
                return {"items": out, "limited": True}
    return {"items": out}


def dashboard(plugin):
    watcher = getattr(plugin, "_watcher", None)
    store = getattr(plugin, "_mteam_store", None)
    engine = getattr(plugin, "_scraper", None)
    trans = getattr(plugin, "_translator", None)
    data = {"issues": watcher.issues() if watcher else [], "sources": engine.health() if engine else {},
            "issue_total": watcher.issue_count() if watcher else 0,
            "ai_until": getattr(trans, "cooldown_until", 0), "cooldown": {}, "review": 0, "report": {}}
    if store:
        data["cooldown"] = json.loads(store.get_state("cooldown", "{}"))
        data["report"] = json.loads(store.get_state("maintenance", "{}"))
        with connect_db(store.db_path) as db:
            data["review"] = db.execute("SELECT count(*) FROM qb_cleanup_queue WHERE status='review'").fetchone()[0]
    return data


def daily(plugin):
    today = datetime.now().date()
    day = str(today - timedelta(days=1))
    store = plugin._mteam_store
    if store.get_state("daily") == day or datetime.now().hour < 8:
        return
    with connect_db(plugin._history_db) as db:
        success, failed, subs = db.execute("""SELECT sum(status='成功'),sum(status='失败'),
            sum(status='成功' AND subtitle_source<>'') FROM organize_history WHERE created_at LIKE ?""",
            (day+"%",)).fetchone()
    stats = dashboard(plugin)
    plugin._send_plugin_notify(f"番号刮削助手 · {day}",
        f"成功 {success or 0} · 失败 {failed or 0} · 字幕 {subs or 0}\n"
        f"115 待处理 {stats['issue_total']} · 删种待复核 {stats['review']} · 待补传 {len(plugin._get_pending_115_uploads())}\n"
        f"翻译服务{'冷却中' if stats['ai_until'] > time.time() else '未冷却'} · "
        f"冷却中的刮削源 {sum(s['until_ts'] > time.time() for s in stats['sources'].values())}")
    store.set_state("daily", day)


def cards(plugin):
    data = dashboard(plugin)
    def when(ts):
        if not isinstance(ts, (int, float)):
            return "未知"
        if ts == -1:
            return "手动复核"
        return datetime.fromtimestamp(ts).strftime("%m-%d %H:%M") if ts > time.time() else "就绪"

    def table(title, headings, rows):
        def line(cells, tag):
            return {"component": "tr", "content": [{"component": tag, "text": str(x)} for x in cells]}
        return {"component": "VCard", "props": {"class": "my-3", "variant": "outlined"}, "content": [
            {"component": "VCardTitle", "props": {"class": "text-subtitle-1"}, "text": title},
            {"component": "VTable", "props": {"density": "compact", "height": "280" if len(rows)>7 else "auto"},
             "content": [{"component": "thead", "content": [line(headings, "th")]},
                         {"component": "tbody", "content": [line(r, "td") for r in rows]}]}]}

    cooldown = data["cooldown"]
    result = [{"component": "VAlert", "props": {"variant": "tonal", "type": "info"},
               "text": f"馒头 {when(cooldown.get('until',0))} " +
               (f"（限流于第 {cooldown['page']} 页）" if cooldown else "") +
               f" · 翻译 {when(data['ai_until'])} · 删种待复核 {data['review']} · 115 待处理 {data['issue_total']}"}]
    if data["sources"]:
        result.append(table("刮削源统计", ["来源", "请求", "命中率", "异常", "平均耗时", "下次可用"], [
            [name, h["calls"], f"{100*h['hits']/h['calls']:.1f}%", h["errors"],
             f"{h['elapsed']/h['calls']:.2f}s", when(h["until_ts"])] for name,h in data["sources"].items()]))
    if data["issues"]:
        result.append(table("115 失败与复核 · 在手动工具中按编号处理", ["编号","来源","原因","次数","下次尝试","目标"], [
            [r["id"], r["src"], REASONS.get(r["reason"],r["reason"]), r["attempts"], when(r["retry_at"]), r["target"]]
            for r in data["issues"]]))
    report = data["report"]
    if report:
        result.append({"component": "VAlert", "props": {"variant":"tonal","type":"warning" if report.get("error") else "info"},
                       "text": report.get("error") or report.get("message") or
                       f"最近检查 {len(report.get('items', []))} 项 · 下一页游标 {report.get('before') or '已到底'}"})
        rows = report.get("items", [])
        if report.get("action") == "preview":
            result.append(table("整理预览 · 仅使用缓存，最终分流以实际刮削为准", ["文件","预计目标","附带字幕","可能清理来源"], [
                [r["path"], r["dest"] or "无法识别", len(r["subs"]), "是" if r["cleanup"] else "否"] for r in rows]))
        elif rows:
            result.append(table("媒体库检查与版本比较", ["历史 ID","番号","路径","规格 / 版本","体积","字幕","缺项或异常","已补"], [
                [r["id"], r["number"], r["path"], (r["quality"] or "未知")+" "+(r["version"] or ""),
                 f"{r.get('size',0)/1024**3:.2f} GB", ", ".join(r.get("languages",[])),
                 r.get("error") or "、".join(v for k,v in PARTS.items() if r.get(k) is False) or "完整",
                 "、".join(r["written"])] for r in sorted(rows,key=lambda x:x["number"])]))
    return result
