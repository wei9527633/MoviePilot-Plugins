"""待处理记录只按服务端的编号和快照操作，客户端不传文件路径。"""
import hashlib
import json
import sqlite3
import time
from contextlib import ExitStack
from pathlib import Path

from .cloud115 import PLUS, PROVIDERS
from .parser import is_video_file, parse_file
from .safety import qb_manifest
from . import upgrades
from .router import parse_routing_rules


def signature(row):
    fields = ("id", "file_key", "src", "target", "reason", "attempts", "retry_at", "corrected")
    return hashlib.sha256(json.dumps([row[k] for k in fields]).encode()).hexdigest()[:24]


def local_key(src):
    return "qb:" + hashlib.sha256(str(src).encode()).hexdigest()


def report_timeout(watcher, source):
    with sqlite3.connect(watcher.db_path) as db:
        db.execute("""INSERT OR IGNORE INTO issues(file_key,src,reason,attempts,retry_at,target)
                      VALUES(?,?,'qb_timeout',1,-1,?)""",
                   (local_key(source), str(source), "等待整理超过 45 分钟，可能仍在排队或上传"))


def record_local(watcher, source, result):
    key = local_key(source)
    if result.get("success"):
        with sqlite3.connect(watcher.db_path) as db:
            db.execute("DELETE FROM issues WHERE file_key=?", (key,))
        return
    reason = result.get("reason")
    if reason in ("invalid_local_file", "not_jav", "replacement_changed") or not source.is_file():
        return
    label = {
        "storage_cooldown": "存储接口冷却中", "no_online_meta": "未匹配到在线资料",
        "existing_unverified": "目标已存在，尚未验证", "replacement_review": "同番号替换需核对版本及下载状态",
        "cannot_create_115_dir": "无法建立目标目录", "upload_failed": "上传未确认",
        "provider_unavailable": "存储接口不可用",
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
    with sqlite3.connect(plugin._history_db) as hist:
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
        db = stack.enter_context(sqlite3.connect(plugin._watcher.db_path))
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
