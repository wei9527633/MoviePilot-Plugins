"""115 Cloud transfer monitor (115 Life Events + MP u115 OpenAPI incremental snapshot) & cloud organizer."""
from __future__ import annotations

import logging
import re
import sqlite3
import threading
import time
from collections import OrderedDict
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Dict, List, Optional, Tuple

import requests

try:
    from app.log import logger
except Exception:  # pragma: no cover
    logger = logging.getLogger("javorganizer.cloud115")

from .db import connect_db, init_db_wal
from .parser import extract_number, is_video_file, parse_file
from .safety import assign_subs
from .subtitles import SUB_EXTS

NATIVE = "u115"
PLUS = "115网盘Plus"
PROVIDERS = (NATIVE, PLUS)


def stream_url(plugin, chain, item, storage):
    """Get a signed read URL from the selected provider without logging credentials."""
    if storage != PLUS:
        return chain.get_file_stream_url(item)
    from app.core.config import settings
    op = plugin._get_cloud_oper(chain, PLUS)
    if not op or not item.pickcode:
        return None
    info = op.client.download_url(item.pickcode, user_agent=settings.USER_AGENT)
    if not info:
        return None
    headers = {"user-agent": settings.USER_AGENT}
    headers.update({k.lower(): v for k, v in (info.get("headers") or {}).items()})
    return info.geturl(), headers


LIFE_HISTORY_URL = "https://life.115.com/api/1.0/web/1.0/life/life_list"
MIN_VIDEO_SIZE_BYTES = 50 * 1024 * 1024
NETWORK_RETRY_DELAYS = (300, 600)

SYSTEM_JUNK_DIRS = {"@eadir", ".@__thumb", "#recycle", "__macosx"}
JUNK_AD_DIRS = {"2048", "宣传文件", "广告", "推广", "广告文件", "最新地址", "网址", "福利"}
SYSTEM_JUNK_FILES = {".ds_store", "thumbs.db", "desktop.ini"}
PROTECTED_WATCH_DIRS = {"115bot", "download", "downloads", "temp", "tmp"}

JUNK_EXTS = {
    ".mht", ".mhtml", ".chm", ".apk", ".url", ".lnk", ".html", ".htm",
    ".torrent", ".exe", ".bat", ".cmd", ".scr", ".vbs", ".rtf", ".doc", ".docx",
}
JUNK_TEXT_EXTS = {".txt", ".nfo", ".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp"}
_ARTWORK_PROTECTED_NAMES = {
    "poster.jpg", "fanart.jpg", "thumb.jpg", "folder.jpg",
    "banner.jpg", "landscape.jpg", "clearart.png", "disc.png",
}
_ARTWORK_PROTECTED_SUFFIXES = (
    "-poster.jpg", "-fanart.jpg", "-thumb.jpg", "-landscape.jpg", "-clearart.png", "-disc.png",
)
_MANUAL_CLEANABLE_META_EXTS = {".nfo", ".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".strm"}

_JUNK_TRAD_TRANS = str.maketrans(
    "區報網獲遊戲傳廣發佈樂門賭場訊載碼論壇資視頻檔點擊進開機請關閉連結寶館廳灣臺體愛後無號譽證服務歸來國陸畫",
    "区报网获游戏传广发布乐门赌场讯载码论坛资视频档点击进开机请关闭连结宝馆厅湾台体爱后无号誉证服务归来国陆画",
)


def _normalize_junk_name(name: str) -> str:
    """Strip all whitespace (incl. fullwidth spaces) and normalize Traditional Chinese."""
    cleaned = re.sub(r"\s+", "", str(name or "").strip()).translate(_JUNK_TRAD_TRANS)
    return cleaned.lower()


_JUNK_DOMAIN_RE = re.compile(
    r"(?:[a-z0-9-]+\.)+(?:com|net|org|cc|la|xyz|vip|me|tv|top|club|icu|buzz|info|pw|app|site|online)(?![a-z0-9])",
    re.IGNORECASE,
)
JUNK_NAME_RE = re.compile(
    r"(?:1024|社区|最新地址|最新位址|位址获取|免翻墙|发布器|bt合集|合集发布|98t|98堂|草榴|核基地|2048|"
    r"宣传|推广|扫码|网址|地址发布|回家|防走失|收藏不迷路|不迷路|av解说|美女荷官|澳门|葡京|威尼斯|"
    r"彩票|棋牌|直播app|下载app|美少女直播|全网h直播|聚合全网|信誉保证|服务全球|最新情报|"
    r"成人游戏|成人色情|18禁游戏|18禁成人|三国志h|斗罗大陆|小舞归来|纯精殿|宣传文件|免费看|在线观看|同城约炮|裸聊|"
    r"www\.[a-z0-9-]+\.[a-z]{2,})",
    re.IGNORECASE,
)


def is_junk_ad_file(name: str, size: Optional[int] = None) -> bool:
    """Return True if filename/size looks like a bundled forum ad or tiny promo clip."""
    raw = str(name or "").strip()
    if not raw:
        return False
    base = PurePosixPath(raw).name
    low = base.lower()
    norm = _normalize_junk_name(base)
    ext = Path(low).suffix
    if ext in SUB_EXTS:
        return False
    if low in _ARTWORK_PROTECTED_NAMES or low.endswith(_ARTWORK_PROTECTED_SUFFIXES):
        return False
    if ext in JUNK_EXTS:
        return True
    if ext in JUNK_TEXT_EXTS and (JUNK_NAME_RE.search(norm) or _JUNK_DOMAIN_RE.search(norm)):
        return True
    if is_video_file(low):
        if size is not None and 0 < int(size) < MIN_VIDEO_SIZE_BYTES:
            if JUNK_NAME_RE.search(norm) or _JUNK_DOMAIN_RE.search(norm) or extract_number(raw) is None:
                return True
        return False
    return False


def is_disposable_cloud_entry(item: Any, allow_subtitles: bool = False) -> bool:
    """Return True if a 115 directory entry is system/ad junk (and optionally a leftover subtitle)."""
    itype = str(getattr(item, "type", "") or "").lower()
    name = str(getattr(item, "name", "") or "").strip()
    low = PurePosixPath(name).name.lower() if name else ""
    if not low:
        return False
    if itype == "dir":
        return low in SYSTEM_JUNK_DIRS or _normalize_junk_name(name) in JUNK_AD_DIRS
    if itype == "file":
        if low in SYSTEM_JUNK_FILES or is_junk_ad_file(name, getattr(item, "size", None)):
            return True
        if allow_subtitles and Path(low).suffix in SUB_EXTS:
            return True
    return False


def is_cleanable_watch_subfolder(dir_name: str, sub_entries: List[Any], clean_junk: bool = True) -> bool:
    """Never discard orphan subtitles, videos or an unavailable listing."""
    if sub_entries is None or any(Path(e.name).suffix.lower() in SUB_EXTS or is_video_file(e.name) for e in sub_entries):
        return False
    dname = str(dir_name or "").strip()
    if not dname or dname.startswith(".") or dname.lower() in PROTECTED_WATCH_DIRS:
        return False

    for entry in sub_entries:
        etype = str(getattr(entry, "type", "") or "").lower()
        ename = str(getattr(entry, "name", "") or "").strip()
        elow = PurePosixPath(ename).name.lower() if ename else ""
        enorm = _normalize_junk_name(ename)
        if etype == "dir":
            if elow not in SYSTEM_JUNK_DIRS and not (clean_junk and enorm in JUNK_AD_DIRS):
                return False
        elif etype == "file":
            if is_video_file(ename) and not is_junk_ad_file(ename, getattr(entry, "size", None)):
                return False

    if not sub_entries:
        return True

    if all(
        (str(getattr(x, "type", "") or "").lower() == "dir" and str(getattr(x, "name", "") or "").strip().lower() in SYSTEM_JUNK_DIRS)
        or (str(getattr(x, "type", "") or "").lower() == "file" and str(getattr(x, "name", "") or "").strip().lower() in SYSTEM_JUNK_FILES)
        for x in sub_entries
    ):
        return True

    if not clean_junk:
        return False

    if not all(is_disposable_cloud_entry(x, allow_subtitles=True) for x in sub_entries):
        return False

    file_entries = [x for x in sub_entries if str(getattr(x, "type", "") or "").lower() == "file"]
    if not file_entries:
        return True
    if extract_number(dname) is not None:
        return True
    if any(extract_number(str(getattr(f, "name", "") or "")) is not None for f in file_entries):
        return True
    return all(
        str(getattr(f, "name", "") or "").strip().lower() in SYSTEM_JUNK_FILES
        or is_junk_ad_file(str(getattr(f, "name", "") or ""), getattr(f, "size", None))
        for f in file_entries
    )


def is_cleanable_manual_source_dir(dir_name: str, sub_entries: List[Any]) -> bool:
    """
    Return True when a source folder after manual organization can be safely deleted:
    - no real subdirs (only optional system dirs like @eaDir)
    - no remaining real video files (ad promo clips <50MB ignored)
    - only disposable system/ad files or old artwork/NFO/STRM metadata remain.
    """
    if sub_entries is None or any(Path(e.name).suffix.lower() in SUB_EXTS or is_video_file(e.name) for e in sub_entries):
        return False
    dname = str(dir_name or "").strip()
    if not dname or dname.startswith(".") or dname.lower() in PROTECTED_WATCH_DIRS:
        return False

    for entry in sub_entries:
        etype = str(getattr(entry, "type", "") or "").lower()
        ename = str(getattr(entry, "name", "") or "").strip()
        elow = PurePosixPath(ename).name.lower() if ename else ""
        if etype == "dir":
            if elow not in SYSTEM_JUNK_DIRS:
                return False
        elif etype == "file":
            if is_video_file(ename) and not is_junk_ad_file(ename, getattr(entry, "size", None)):
                return False
            ext = Path(elow).suffix
            if not is_disposable_cloud_entry(entry, allow_subtitles=True) and ext not in _MANUAL_CLEANABLE_META_EXTS:
                return False
    return True


_FOLDER_ITEM_CACHE: "OrderedDict[Tuple[str, str], Tuple[float, Any]]" = OrderedDict()
_FOLDER_CACHE_LOCK = threading.Lock()
_FOLDER_CACHE_TTL = 300.0
_FOLDER_CACHE_MAX = 2000
_LIFE_SESSION = requests.Session()


def _cache_get_folder(storage_name: str, path_str: str) -> Optional[Any]:
    key = (storage_name, path_str)
    with _FOLDER_CACHE_LOCK:
        entry = _FOLDER_ITEM_CACHE.get(key)
        if not entry:
            return None
        ts, item = entry
        if (time.time() - ts) > _FOLDER_CACHE_TTL:
            _FOLDER_ITEM_CACHE.pop(key, None)
            return None
        _FOLDER_ITEM_CACHE.move_to_end(key)
        return item


def _cache_set_folder(storage_name: str, path_str: str, item: Any) -> None:
    if not item:
        return
    key = (storage_name, path_str)
    with _FOLDER_CACHE_LOCK:
        _FOLDER_ITEM_CACHE[key] = (time.time(), item)
        _FOLDER_ITEM_CACHE.move_to_end(key)
        while len(_FOLDER_ITEM_CACHE) > _FOLDER_CACHE_MAX:
            _FOLDER_ITEM_CACHE.popitem(last=False)


class _StorageChainOperAdapter:
    """Adapter delegating move/copy/rename/delete/upload to MoviePilot StorageChain."""

    def __init__(self, storagechain: Any):
        self._sc = storagechain

    def move(self, item: Any, dest_dir: Path, new_name: str) -> bool:
        try:
            return bool(self._sc.move_file(item, dest_dir, new_name))
        except Exception as e:
            logger.debug(f"[JavOrganizer] StorageChain move_file 失败: {e}")
            return False

    def copy(self, item: Any, dest_dir: Path, new_name: str) -> bool:
        try:
            if hasattr(self._sc, "copy_file"):
                return bool(self._sc.copy_file(item, dest_dir, new_name))
        except Exception as e:
            logger.debug(f"[JavOrganizer] StorageChain copy_file 失败: {e}")
        return False

    def rename(self, item: Any, new_name: str) -> bool:
        try:
            return bool(self._sc.rename_file(item, new_name))
        except Exception as e:
            logger.debug(f"[JavOrganizer] StorageChain rename_file 失败: {e}")
            return False

    def delete(self, item: Any) -> bool:
        try:
            return bool(self._sc.delete_file(item))
        except Exception as e:
            logger.debug(f"[JavOrganizer] StorageChain delete_file 失败: {e}")
            return False

    def upload(self, target_dir: Any, local_path: Path, new_name: Optional[str] = None) -> Any:
        try:
            return self._sc.upload_file(target_dir, local_path, new_name)
        except Exception as e:
            logger.debug(f"[JavOrganizer] StorageChain upload_file 失败: {e}")
            return None


class Cloud115Watcher:
    """Monitors custom 115 directories for newly saved/transferred JAV files."""

    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.last_cleanable_dirs: List[Tuple[Any, List[Any]]] = []
        self.last_cookie_error: str = ""
        self._init_db()

    def _init_db(self) -> None:
        init_db_wal(self.db_path)
        with connect_db(self.db_path) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS cloud115_processed (
                    file_key TEXT PRIMARY KEY,
                    src_path TEXT NOT NULL,
                    dest_path TEXT,
                    status TEXT NOT NULL,
                    created_at INTEGER NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS cloud115_state (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                )
                """
            )
            conn.execute("""CREATE TABLE IF NOT EXISTS issues (
                id INTEGER PRIMARY KEY AUTOINCREMENT, file_key TEXT UNIQUE, src TEXT, reason TEXT, attempts INTEGER,
                retry_at INTEGER, corrected TEXT DEFAULT '', target TEXT DEFAULT '')""")
            if "source_stamp" not in {r[1] for r in conn.execute("PRAGMA table_info(issues)")}:
                conn.execute("ALTER TABLE issues ADD COLUMN source_stamp TEXT DEFAULT ''")
            conn.execute("""INSERT OR IGNORE INTO issues(file_key,src,reason,attempts,retry_at)
                SELECT file_key,src_path,'no_meta',1,-1 FROM cloud115_processed
                WHERE status='skipped_no_meta'""")
            # Keep explicitly requested retries (retry_at=0) across reloads.
            conn.execute("""UPDATE issues SET retry_at=-1 WHERE retry_at>0 AND
                (reason='no_meta' OR (reason='network' AND attempts>?))""", (len(NETWORK_RETRY_DELAYS),))
            conn.commit()

    def issue_count(self):
        with connect_db(self.db_path) as conn:
            return conn.execute("SELECT count(*) FROM issues").fetchone()[0]

    def issues(self, limit=100):
        with connect_db(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            return [dict(r) for r in conn.execute("SELECT * FROM issues ORDER BY id DESC LIMIT ?", (limit,))]

    def report(self, key, src, reason, target="", source_stamp=""):
        with connect_db(self.db_path) as conn:
            old = conn.execute("SELECT attempts,reason,retry_at FROM issues WHERE file_key=?", (key,)).fetchone()
            n = old[0] + 1 if old and old[1] == reason else 1
            retry = -1
            manual = old is not None and old[2] == 0
            if reason == "network" and not manual and 1 <= n <= len(NETWORK_RETRY_DELAYS):
                retry = int(time.time()) + NETWORK_RETRY_DELAYS[n - 1]
            conn.execute("""INSERT INTO issues(file_key,src,reason,attempts,retry_at,target)
                VALUES (?,?,?,?,?,?) ON CONFLICT(file_key) DO UPDATE SET reason=excluded.reason,
                attempts=excluded.attempts,retry_at=excluded.retry_at,target=excluded.target,src=excluded.src""",
                (key, src, reason, n, retry, target))
            if source_stamp:
                conn.execute("UPDATE issues SET source_stamp=? WHERE file_key=?", (source_stamp, key))

    def retry(self, ids, number=""):
        with connect_db(self.db_path) as conn:
            count = 0
            for ident in ids:
                row = conn.execute("SELECT file_key,reason FROM issues WHERE rowid=?", (ident,)).fetchone()
                if not row or row[1] not in ("network", "no_meta", "number"):
                    continue
                if row[1] == "number" and not number:
                    continue
                conn.execute("UPDATE issues SET retry_at=0,corrected=COALESCE(NULLIF(?,''),corrected) WHERE file_key=?", (number, row[0]))
                count += 1
            return count

    def acknowledge(self, ids):
        with connect_db(self.db_path) as conn:
            count = 0
            for ident in ids:
                row = conn.execute("SELECT file_key,src,target FROM issues WHERE rowid=? AND retry_at=-1 AND reason IN ('verify','subtitle','conflict')", (ident,)).fetchone()
                if row:
                    conn.execute("""INSERT OR IGNORE INTO cloud115_processed(file_key,src_path,dest_path,status,created_at)
                                    VALUES(?,?,?,'reviewed',?)""", (*row, int(time.time())))
                    conn.execute("DELETE FROM issues WHERE rowid=?", (ident,))
                    count += 1
            return count

    def correction(self, key):
        with connect_db(self.db_path) as conn:
            row = conn.execute("SELECT corrected FROM issues WHERE file_key=?", (key,)).fetchone()
            return row[0] if row else ""

    def count_new(self, keys) -> int:
        """Existing issues, including manual retries, are not new arrivals."""
        with connect_db(self.db_path) as conn:
            return sum(
                conn.execute("SELECT 1 FROM issues WHERE file_key=?", (key,)).fetchone() is None
                for key in keys
            )

    def is_processed(self, file_key: str) -> bool:
        with connect_db(self.db_path) as conn:
            issue = conn.execute("SELECT retry_at FROM issues WHERE file_key=?", (file_key,)).fetchone()
            if issue:
                return issue[0] < 0 or issue[0] > time.time()
            return conn.execute(
                "SELECT 1 FROM cloud115_processed WHERE file_key = ?", (file_key,)
            ).fetchone() is not None

    def mark_processed(self, file_key: str, src_path: str, dest_path: str, status: str) -> None:
        with connect_db(self.db_path) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO cloud115_processed (file_key, src_path, dest_path, status, created_at) VALUES (?, ?, ?, ?, ?)",
                (file_key, src_path, dest_path, status, int(time.time())),
            )
            if status != "skipped_no_meta":
                conn.execute("DELETE FROM issues WHERE file_key=?", (file_key,))
            conn.commit()

    def _get_state(self, key: str, default: str = "") -> str:
        with connect_db(self.db_path) as conn:
            row = conn.execute("SELECT value FROM cloud115_state WHERE key = ?", (key,)).fetchone()
        return row[0] if row else default

    def _set_state(self, key: str, value: str) -> None:
        with connect_db(self.db_path) as conn:
            conn.execute("INSERT OR REPLACE INTO cloud115_state (key, value) VALUES (?, ?)", (key, value))
            conn.commit()

    def has_life_baseline(self) -> bool:
        return bool(self._get_state("last_life_ts", ""))

    @staticmethod
    def _parse_cookie(cookie_str: str) -> Dict[str, str]:
        cookies: Dict[str, str] = {}
        for part in (cookie_str or "").split(";"):
            if "=" in part:
                k, v = part.split("=", 1)
                if k.strip():
                    cookies[k.strip()] = v.strip()
        return cookies

    def poll_life_events(self, cookie_str: str) -> List[Dict[str, Any]]:
        """Poll 115 Life Events API when cookie is configured. Returns raw event items."""
        self.last_cookie_error = ""
        if not cookie_str or not cookie_str.strip():
            return []
        cookies = self._parse_cookie(cookie_str)
        if not cookies:
            return []
        last_ts = int(self._get_state("last_life_ts", "0") or "0")
        if last_ts == 0:
            # First run: set baseline to 10 minutes ago to avoid scanning ancient history
            last_ts = int(time.time()) - 600
        try:
            r = _LIFE_SESSION.get(
                LIFE_HISTORY_URL,
                params={"limit": 50},
                cookies=cookies,
                headers={"User-Agent": "Mozilla/5.0", "Referer": "https://115.com/"},
                timeout=12,
            )
            if r.status_code in (401, 403):
                self.last_cookie_error = f"115 生活事件接口返回 HTTP {r.status_code}"
                return []
            if r.status_code != 200:
                return []
            data = r.json()
            if not isinstance(data, dict) or not data.get("state"):
                ec = data.get("errno") or data.get("errNo") or data.get("errcode") if isinstance(data, dict) else None
                emsg = str((data.get("error") or data.get("error_msg") or "") if isinstance(data, dict) else "")
                if ec in (99, 990001) or "登录" in emsg:
                    self.last_cookie_error = f"115 Cookie 已失效或登录超时 (err={ec} {emsg})".strip()
                return []
            items = (data.get("data") or {}).get("list") or []
            new_events: List[Dict[str, Any]] = []
            max_ts = last_ts
            for it in items:
                if not isinstance(it, dict):
                    continue
                ev_time = int(it.get("update_time") or it.get("create_time") or 0)
                if ev_time <= last_ts:
                    continue
                max_ts = max(max_ts, ev_time)
                new_events.append(it)
            if max_ts > last_ts:
                self._set_state("last_life_ts", str(max_ts))
            return new_events
        except Exception:
            return []

    @staticmethod
    def ensure_u115_folder(storagechain: Any, folder_path: str, storage_name: str = "u115") -> Optional[Any]:
        """Recursively resolve or create a directory on 115 via StorageChain (starting from deepest cached parent)."""
        from app.schemas import FileItem  # type: ignore

        clean = "/" + folder_path.strip().strip("/")
        if clean == "/":
            return FileItem(storage=storage_name, path="/", fileid="0", type="dir")
        cached_target = _cache_get_folder(storage_name, clean)
        if cached_target:
            return cached_target

        parts = [p for p in clean.split("/") if p]
        cur_path = "/"
        cur_item = FileItem(storage=storage_name, path="/", fileid="0", type="dir")
        start_idx = 0
        for i in range(len(parts) - 1, 0, -1):
            anc_path = "/" + "/".join(parts[:i])
            anc_item = _cache_get_folder(storage_name, anc_path)
            if anc_item:
                cur_item = anc_item
                cur_path = anc_path
                start_idx = i
                break

        for part in parts[start_idx:]:
            next_path = f"{cur_path.rstrip('/')}/{part}"
            found = _cache_get_folder(storage_name, next_path)
            if not found:
                found = storagechain.get_item(FileItem(storage=storage_name, path=next_path + "/")) or storagechain.get_item(
                    FileItem(storage=storage_name, path=next_path)
                )
                if found:
                    _cache_set_folder(storage_name, next_path, found)
            if found:
                cur_item = found
                cur_path = next_path
            else:
                if not cur_item:
                    return None
                created = storagechain.create_folder(cur_item, part)
                if not created:
                    # Re-fetch parent in case cached FileItem was stale, or check if folder already exists
                    with _FOLDER_CACHE_LOCK:
                        _FOLDER_ITEM_CACHE.pop((storage_name, cur_path), None)
                    fresh_parent = (
                        FileItem(storage=storage_name, path="/", fileid="0", type="dir")
                        if cur_path == "/"
                        else (
                            storagechain.get_item(FileItem(storage=storage_name, path=cur_path.rstrip("/") + "/"))
                            or storagechain.get_item(FileItem(storage=storage_name, path=cur_path))
                        )
                    )
                    if fresh_parent:
                        cur_item = fresh_parent
                        created = storagechain.create_folder(cur_item, part)
                    if not created:
                        created = storagechain.get_item(FileItem(storage=storage_name, path=next_path + "/")) or storagechain.get_item(
                            FileItem(storage=storage_name, path=next_path)
                        )
                    if not created:
                        try:
                            for ch in (storagechain.list_files(cur_item, recursion=False) or []):
                                if getattr(ch, "type", "") == "dir" and getattr(ch, "name", "") == part:
                                    created = ch
                                    break
                        except Exception:
                            pass
                if not created:
                    logger.warning(
                        f"[JavOrganizer] 115 创建目录失败: parent={cur_path} (fileid={getattr(cur_item, 'fileid', '')}), part={part}, storage={storage_name}"
                    )
                    return None
                _cache_set_folder(storage_name, next_path, created)
                cur_item = created
                cur_path = next_path
        return cur_item

    @staticmethod
    def get_u115_oper(storagechain: Any, storage_name: str = "u115") -> Optional[Any]:
        """Resolve only the requested storage. A write may never change providers on error."""
        if not storage_name or storage_name == "local":
            return None
        try:
            from app.application.storage import StorageModuleCallPolicy
            from app.sdk.events import eventmanager
            from app.schemas.event import StorageOperSelectionEventData
            from app.schemas.types import ChainEventType
        except ImportError:
            # Older MoviePilot versions exposed the operator as a chain module.
            try:
                op = storagechain.run_module("storage_oper", storage=storage_name)
                if op:
                    return op
            except Exception:
                pass
            if storage_name == PLUS:
                return None
            return _StorageChainOperAdapter(storagechain) if storagechain else None
        try:
            policy = StorageModuleCallPolicy(storage_name)
            if not policy.is_valid:
                return None
            if policy.storage_type == NATIVE:
                from app.modules.filemanager.storages.u115 import U115Pan
                return U115Pan() if policy.storage_id == NATIVE else U115Pan(policy.storage_id)
            data = StorageOperSelectionEventData(
                storage=policy.storage_type if policy.is_primary else policy.storage_id,
                storage_id=policy.storage_id, storage_type=policy.storage_type)
            with policy.reference_scope():
                event = eventmanager.send_event(ChainEventType.StorageOperSelection, data)
            selected = getattr(getattr(event, "event_data", None), "storage_oper", None)
            return policy.bind_operator(selected)
        except Exception as exc:
            logger.warning(f"[JavOrganizer] 所选存储未就绪，暂停操作 ({type(exc).__name__})")
            return None

    def file_key(self, storage, item):
        """Reuse an existing numeric 115 id only for explicitly linked accounts."""
        ident = str(item.fileid or item.path)
        key = f"{storage}:{ident}"
        if not getattr(self, "same_account", False) or storage not in PROVIDERS or not ident.isdecimal():
            return key
        other = f"{PLUS if storage == NATIVE else NATIVE}:{ident}"
        with connect_db(self.db_path) as db:
            for name in (key, other):
                if db.execute("SELECT 1 FROM issues WHERE file_key=? UNION ALL "
                              "SELECT 1 FROM cloud115_processed WHERE file_key=? LIMIT 1",
                              (name, name)).fetchone():
                    return name
        return key

    def scan_watch_dirs(
        self,
        storagechain: Any,
        watch_dirs: List[str],
        exclude_dirs: List[str],
        min_video_size_mb: int = 50,
        storage_name: str = "u115",
    ) -> List[Tuple[Any, List[Any], Optional[Any]]]:
        """
        Scan custom 115 watch directories (top-level + 1 sub-level) for unprocessed JAV videos.
        Returns list of (video_fileitem, sibling_sub_items, parent_dir_item_if_sub).
        """
        from app.schemas import FileItem  # type: ignore

        exclude_set = {e.strip().lower() for e in exclude_dirs if e.strip()}
        min_bytes = max(0, int(min_video_size_mb or 0)) * 1024 * 1024
        candidates: List[Tuple[Any, List[Any], Optional[Any]]] = []
        self.last_cleanable_dirs = []

        def _should_skip_video(item: Any) -> bool:
            sz = getattr(item, "size", None)
            sz_int = int(sz) if isinstance(sz, (int, float)) and sz is not None else None
            if is_junk_ad_file(getattr(item, "name", ""), sz_int):
                return True
            if min_bytes > 0 and sz_int is not None and 0 < sz_int < min_bytes:
                return True
            return False

        for raw_dir in watch_dirs:
            wdir = "/" + raw_dir.strip().strip("/")
            if wdir == "/":
                continue
            root_item = storagechain.get_item(FileItem(storage=storage_name, path=wdir + "/")) or storagechain.get_item(
                FileItem(storage=storage_name, path=wdir)
            )
            if not root_item:
                continue
            entries = storagechain.list_files(root_item, recursion=False) or []

            top_subs = [e for e in entries if e.type == "file" and Path(e.name).suffix.lower() in SUB_EXTS]

            top_map = assign_subs([e for e in entries if e.type == "file" and is_video_file(e.name)], top_subs)
            for entry in entries:
                if entry.type == "file":
                    if not is_video_file(entry.name) or _should_skip_video(entry):
                        continue
                    fkey = self.file_key(storage_name, entry)
                    if self.is_processed(fkey):
                        continue
                    if parse_file(entry.path) or self.correction(fkey):
                        candidates.append((entry, top_map[entry.name], None))
                    else:
                        self.report(fkey, entry.path, "number")
                elif entry.type == "dir":
                    dname = (entry.name or "").strip().lower()
                    if dname in exclude_set or dname.startswith("."):
                        continue
                    # Only inspect subfolder if folder name looks like a JAV ID or has no obvious non-AV marker
                    time.sleep(0.5)
                    sub_entries = storagechain.list_files(entry, recursion=False)
                    if sub_entries is None:
                        continue
                    sub_subs = [s for s in sub_entries if s.type == "file" and Path(s.name).suffix.lower() in SUB_EXTS]
                    sub_map = assign_subs([e for e in sub_entries if e.type == "file" and is_video_file(e.name)], sub_subs)
                    found_in_sub = False
                    for sf in sub_entries:
                        if sf.type != "file" or not is_video_file(sf.name) or _should_skip_video(sf):
                            continue
                        fkey = self.file_key(storage_name, sf)
                        if self.is_processed(fkey):
                            continue
                        if parse_file(sf.path, extra_context=entry.name) or self.correction(fkey):
                            candidates.append((sf, sub_map[sf.name], entry))
                            found_in_sub = True
                        else:
                            self.report(fkey, sf.path, "number")
                    if not found_in_sub and is_cleanable_watch_subfolder(entry.name, sub_entries, clean_junk=True):
                        self.last_cleanable_dirs.append((entry, sub_entries))
        return candidates
