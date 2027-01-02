"""待处理记录只按服务端的编号和快照操作，客户端不传文件路径。"""
import hashlib
import json
import sqlite3
import time
from contextlib import ExitStack
from pathlib import Path

from .cloud115 import PLUS, PROVIDERS
from .db import connect_db
from .parser import is_video_file, parse_file
from .safety import main_videos, qb_manifest
from . import upgrades, recovery
from .router import parse_routing_rules


def signature(row):
    fields = ("id", "file_key", "src", "target", "reason", "attempts", "retry_at", "corrected")
    return hashlib.sha256(json.dumps([row[k] for k in fields]).encode()).hexdigest()[:24]


def local_key(src):
    return "qb:" + hashlib.sha256(str(src).encode()).hexdigest()


def report_timeout(watcher, source):
    with connect_db(watcher.db_path) as db:
        db.execute("""INSERT OR IGNORE INTO issues(file_key,src,reason,attempts,retry_at,target)
                      VALUES(?,?,'qb_timeout',1,-1,?)""",
                   (local_key(source), str(source), "等待整理超过 45 分钟，可能仍在排队或上传"))


def record_local(watcher, source, result):
    key = local_key(source)
    if result.get("success"):
        with connect_db(watcher.db_path) as db:
            db.execute("DELETE FROM issues WHERE file_key=?", (key,))
        return
    reason = result.get("reason")
    if reason in ("invalid_local_file", "not_jav", "replacement_changed", "bonus") or not source.is_file():
        return
    label = {
        "storage_cooldown": "存储接口冷却中", "no_online_meta": "未匹配到在线资料",
        "existing_unverified": "目标已存在，尚未验证", "replacement_review": "同番号替换需核对版本及下载状态",
        "cannot_create_115_dir": "无法建立目标目录", "upload_failed": "上传未确认",
        "provider_unavailable": "存储接口不可用", "post_failed": "视频已传，附件或同步未完成",
        "resume_pending": result.get("detail") or "补刮未完成",
        "plus_upload_unverified": "无法核实上传结果，保留源文件",
    }.get(reason, "整理失败，请核实文件和入库状态")
    st = source.stat()
    stamp = f"{st.st_dev}:{st.st_ino}:{st.st_size}:{st.st_mtime_ns}"
    watcher.report(key, str(source), "qb_failed", label, source_stamp=stamp)


class Refused(ValueError):
    pass


def require(ok, message):
    if not ok:
        raise Refused(message)


def cloud_delete(plugin, row, path):
    from . import StorageChain, FileItem
    provider = plugin._cloud_storage_name()
    watcher = plugin._watcher
    require(provider in PROVIDERS and not plugin._detect_115_risk_cooldown(), "115 暂不可用")
    require(any(Path(d) in path.parents and Path(d) != Path("/") for d in plugin._cloud115_watch_dirs())
            and not {v.casefold() for v in path.parts}.intersection(v.casefold() for v in plugin._cloud115_exclude_dirs()), "不在当前 115 监控范围")
    sc = StorageChain()
    op = plugin._get_cloud_oper(sc, provider)
    require(op is not None, "存储接口不可用")
    item = op.get_item_strict(path) if provider == PLUS else sc.get_item(FileItem(storage=provider, path=str(path)))
    require(item and item.type == "file" and str(item.path) == str(path) and item.name == path.name
            and str(item.fileid or "").isdecimal() and int(item.fileid) > 0
            and getattr(item, "storage", provider) == provider
            and watcher.file_key(provider, item) == row["file_key"], "文件已移动、身份不符或不存在")
    require(op.delete(item), "115 未确认删除")


def qb_delete(plugin, row, path):
    require(row["reason"] == "qb_failed" and row["file_key"] == local_key(path)
            and plugin._is_in_local_watch(str(path)) and path.resolve() == path
            and str(path) not in plugin._rescue_inflight and path.is_file()
            and row["source_stamp"] == plugin._source_stat(path), "来源仍在处理或文件身份无法确认")
    matches = []
    for name, qb in plugin._get_qb_services(allow_fallback_all=True):
        tasks, failed = qb.get_torrents()
        require(not failed and tasks is not None, "无法读取下载清单")
        for task in tasks:
            if Path(task.save_path) not in path.parents:
                continue
            root = getattr(task, "content_path", "")
            if root and path != Path(root) and Path(root) not in path.parents:
                continue
            matches.append((name, qb, task))
    require(len(matches) == 1, "无法确认唯一的 qB 任务")
    name, qb, task = matches[0]
    h = str(task.hash).lower()
    parsed = parse_file(path)
    require(parsed and not parsed.part_suffix and h and
            plugin._mteam_store.get_state(f"owner:{name}:{h}") == parsed.number.upper()
            and str(task.state).lower() in ("pausedup", "stoppedup", "uploading", "stalledup", "queuedup", "forcedup")
            and qb_manifest(qb, task, plugin._watch_local_dirs()) == {path: path.stat().st_size}
            and plugin._source_stat(path) == row["source_stamp"], "非插件所属单文件任务或清单有变化")
    require(qb.delete_torrents(delete_file=True, ids=[h]), "qB 未确认删除")
    plugin._mteam_store.set_state(f"owner:{name}:{h}", "")


def remove_source(plugin, row):
    path = Path(row["src"])
    require(path.is_absolute() and str(path) == row["src"] and ".." not in path.parts
            and is_video_file(path.name) and row["retry_at"] != 0, "无效路径或已安排重试")
    require(row["reason"] in ("network", "no_meta", "number", "qb_failed", "conflict"),
            "待核实、超时和多文件记录仅允许移除记录")
    protected = [Path(plugin._default_target_root()), upgrades.ARCHIVE]
    protected.extend(Path(rule.target_dir) for rule in parse_routing_rules(plugin._routing_rules_text()))
    if upgrades.enabled(plugin):
        mapping = upgrades.rules(plugin)
        protected.extend([*mapping, *mapping.values()])
    require(not any(p in path.parents for p in protected), "来源属于片库或回退目录")
    with connect_db(plugin._history_db) as hist:
        require(not hist.execute("SELECT 1 FROM organize_history WHERE status='成功' AND (src_path=? OR dest_path=?)",
                                 (str(path), str(path))).fetchone(), "影片已有成功入库记录")
    require(not any(str(path) in (r.get("source"), r.get("target")) and r.get("phase") != "done"
                    for r in upgrades.ledger(plugin._mteam_store).values()), "替换任务仍在处理")
    if row["file_key"].startswith("qb:"):
        qb_delete(plugin, row, path)
    else:
        cloud_delete(plugin, row, path)


def remove(plugin, selected, stamps, with_file, cloud_lock):
    signatures = stamps.split(",")
    require(len(selected) == len(signatures) and all(signatures), "请刷新待处理列表")
    require(not with_file or len(selected) == 1, "请逐项确认源文件")
    with ExitStack() as stack:
        def hold(lock):
            require(lock.acquire(blocking=False), "正在整理或上传，请稍后重试")
            stack.callback(lock.release)
        if with_file:
            hold(plugin._ltx_lock)
            hold(plugin._scan_lock)
            hold(plugin._local_scan_lock)
            hold(plugin._cleanup_lock)
            hold(plugin._rescue_exec_lock)
            hold(plugin._rescue_lock)
            hold(cloud_lock)
        db = stack.enter_context(connect_db(plugin._watcher.db_path))
        db.row_factory = sqlite3.Row
        db.execute("BEGIN IMMEDIATE")
        for ident, stamp in zip(selected, signatures):
            row = db.execute("SELECT * FROM issues WHERE id=?", (ident,)).fetchone()
            require(row and signature(row) == stamp, "记录已变化，请刷新后核对")
            if with_file:
                remove_source(plugin, row)
            if not row["file_key"].startswith("qb:"):
                db.execute("""INSERT INTO cloud115_processed(file_key,src_path,dest_path,status,created_at)
                    VALUES(?,?,?,'dismissed',?) ON CONFLICT(file_key) DO UPDATE SET status='dismissed'
                    WHERE status='skipped_no_meta'""", (row["file_key"], row["src"], "", int(time.time())))
            db.execute("DELETE FROM issues WHERE id=?", (ident,))
    return len(selected)


def retry_local(plugin, row):
    src = Path(row["src"])
    require(row["file_key"] == local_key(src) and plugin._is_in_local_watch(str(src))
            and src.is_absolute() and src.resolve() == src, "来源已不在监控目录")
    with connect_db(plugin._history_db) as db:
        done = db.execute("SELECT 1 FROM organize_history WHERE status='成功' AND src_path=? LIMIT 1",
                          (str(src),)).fetchone()
    original = parse_file(src)
    if done and not (original and recovery.plan(plugin, src, original.number)):
        record_local(plugin._watcher, src, {"success": True})
        return "已成功入库，已移除旧记录"
    require(str(src) not in plugin._rescue_inflight, "已在排队或整理中，无需重复提交")
    directory = src.is_dir()
    if directory:
        videos = main_videos(p for p in src.rglob("*") if p.is_file())
        require(len(videos) == 1, f"目录中发现 {len(videos)} 个视频，无法确定唯一主片")
        src = videos[0]
        require(src.resolve() == src and plugin._is_in_local_watch(str(src)), "视频路径已变化")
        require(str(src) not in plugin._rescue_inflight, "已在排队或整理中")
    require(src.is_file() and is_video_file(src.name), "源视频不存在或已移动")
    require(directory or not row["source_stamp"] or plugin._source_stat(src) == row["source_stamp"], "源文件已更换")
    parsed = parse_file(src)
    require(parsed and not parsed.part_suffix, "无法识别唯一番号或属于分盘视频")
    number = parsed.number.upper()
    matches = []
    for name, qb in plugin._get_qb_services(allow_fallback_all=True):
        tasks, failed = qb.get_torrents()
        require(not failed and tasks is not None, "无法读取下载清单")
        for task in tasks:
            if Path(task.save_path) not in src.parents:
                continue
            root = getattr(task, "content_path", "")
            if root and Path(root) != src and Path(root) not in src.parents:
                continue
            files = qb.get_files(task.hash)
            require(files, "无法确认下载进度")
            if not any(Path(task.save_path) / f.name == src for f in files):
                continue
            manifest = qb_manifest(qb, task, plugin._watch_local_dirs())
            require(main_videos(manifest) == [src]
                    and not str(task.state).lower().startswith(("checking", "missing", "error")),
                    "下载未完成、含多部视频或清单已变化")
            owner = plugin._mteam_store.get_state(f"owner:{name}:{str(task.hash).lower()}")
            require(not owner or owner == number, "种子番号和文件名不一致")
            matches.append(task)
    require(len(matches) <= 1, "多个下载任务使用同一个文件")
    require(matches or (not directory and row["source_stamp"] and plugin._is_file_settled(src)), "文件未稳定或下载任务已变化")
    require(recovery.plan(plugin, src, number) or number not in plugin._auto_skip_numbers(), "同番号已入库，当前目录未启用验证替换")
    if directory:
        require(matches and owner == number, "无法确认该目录与下载任务的归属")
        with connect_db(plugin._history_db) as db:
            require(not db.execute("SELECT 1 FROM organize_history WHERE status='成功' AND src_path=?",
                                   (str(src),)).fetchone(), "文件已经入库")
        with connect_db(plugin._watcher.db_path) as db:
            changed = db.execute("UPDATE OR IGNORE issues SET file_key=?,src=?,source_stamp=? WHERE id=? AND file_key=?",
                                 (local_key(src), str(src), plugin._source_stat(src), row["id"], row["file_key"])).rowcount
            require(changed, "该文件已有待处理记录，请刷新")
    require(plugin._start_local_transfer(src), "已在排队或整理中，无需重复提交")
    return "已提交原文件整理"


def resume_stream(plugin):
    """Recheck one delayed STRM per tick, without sleeping under transfer locks."""
    with connect_db(plugin._watcher.db_path) as db:
        db.row_factory = sqlite3.Row
        rows = db.execute("SELECT * FROM issues WHERE reason='qb_failed' AND retry_at=-1 "
                          "AND target=? ORDER BY id", ("已通知 OneStrm，等待 STRM 生成后重试",)).fetchall()
    for row in rows:
        src = Path(row["src"])
        if str(src) in plugin._rescue_inflight:
            continue
        try:
            proof = json.loads(plugin._mteam_store.get_state(recovery.key(src), "{}"))
            if not (proof.get("await_stream") and 0 <= time.time() - proof["await_stream"] < 3600
                    and proof.get("fileid") and proof.get("stamp") == row["source_stamp"]
                    and src.is_file() and plugin._source_stat(src) == proof["stamp"]):
                continue
            stream = Path(proof["path"]).with_suffix(".strm")
            if not (stream.is_file() and stream.resolve() == stream and 0 < stream.stat().st_size < 8192):
                continue
            if plugin._detect_115_risk_cooldown():
                return
            retry_local(plugin, row)
            return
        except (OSError, Refused, ValueError, KeyError):
            continue


def retry_one(plugin, selected, stamp, cloud_lock):
    from . import StorageChain, FileItem, maintenance
    require(len(selected) == 1, "请逐条发送重试请求")
    watcher = plugin._watcher
    with connect_db(watcher.db_path) as db:
        db.row_factory = sqlite3.Row
        row = db.execute("SELECT * FROM issues WHERE id=?", selected).fetchone()
    require(row and signature(row) == stamp, "记录已变化，请刷新")
    require(row["retry_at"] != 0, "已安排重试")
    if row["reason"].startswith("qb_"):
        return retry_local(plugin, row)
    if row["reason"] in ("network", "no_meta"):
        require(watcher.retry(selected), "记录已变化")
        return "已安排下一轮 115 监控重试"
    require(row["reason"] in ("verify", "conflict", "subtitle"), "请先修正番号")
    require(plugin._scan_lock.acquire(blocking=False), "监控正在运行，请稍后重试")
    try:
        require(cloud_lock.acquire(blocking=False), "115 正在整理，请稍后重试")
        try:
            provider = plugin._cloud_storage_name()
            require(provider in PROVIDERS and not plugin._detect_115_risk_cooldown(), "115 暂不可用")
            if row["reason"] == "subtitle":
                providers = (
                    PROVIDERS
                    if provider in PROVIDERS and plugin._config.get("cloud115_same_account")
                    else (provider, provider)
                )
                with connect_db(plugin._history_db) as db:
                    match = db.execute(
                        "SELECT id FROM organize_history WHERE status='成功' AND dest_path=? "
                        "AND coalesce(storage,'') IN ('',?,?) ORDER BY id DESC LIMIT 1",
                        (row["target"], *providers),
                    ).fetchone()
                require(match, "找不到对应的入库记录，已保留字幕任务")
                result = maintenance.audit(plugin, cloud_lock, "subtitle", [match[0]], 1, 0)
                items = result.get("items") or []
                require(len(items) == 1 and not items[0].get("error") and items[0].get("video")
                        and (items[0].get("subtitle") or items[0].get("written")), "仍未找到可用字幕")
                watcher.acknowledge(selected)
                return "已确认入库视频和字幕"
            sc = StorageChain()
            def lookup(path):
                if provider == PLUS:
                    return plugin._get_cloud_oper(sc, provider).get_item_strict(Path(path))
                return sc.get_item(FileItem(storage=provider, path=path))
            src = row["src"]
            item = lookup(src)
            require(item and item.type == "file" and str(item.path) == src and item.fileid
                    and watcher.file_key(provider, item) == row["file_key"], "未确认 115 原文件，可能已经转存")
            require(any(Path(p) in Path(src).parents for p in plugin._cloud115_watch_dirs()), "来源已不在监控目录")
            if row["target"] and lookup(row["target"]):
                parsed = parse_file(src)
                require(row["reason"] == "conflict" and parsed and upgrades.enabled(plugin)
                        and upgrades.library(plugin, parsed.number.upper(), provider),
                        "目标仍存在，已保留两端文件")
            with connect_db(watcher.db_path) as db:
                changed = db.execute("UPDATE issues SET retry_at=0 WHERE id=? AND file_key=? AND reason=? AND retry_at<0",
                                     (row["id"], row["file_key"], row["reason"])).rowcount
            require(changed, "记录已更新")
            return "已安排 115 监控重新整理"
        finally:
            cloud_lock.release()
    finally:
        plugin._scan_lock.release()
