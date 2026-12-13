"""Optional offline translation dictionary pack (JavHub translations branch compatible)."""
from __future__ import annotations

import gzip
import hashlib
import json
import os
import threading
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

import requests

from .models import JavMetadata
from .translator import Translator, to_simplified

DEFAULT_DICT_PACK_BASE_URL = "https://raw.githubusercontent.com/Kongmei-ovo/JavHub-Release/translations"
PACK_SECTIONS = ("actresses", "categories", "makers", "labels", "titles")
_DICT_SECTIONS = ("actresses", "categories", "makers", "labels")
_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36"


def sha256_key(text: str) -> str:
    """Return SHA-256 hex digest of stripped UTF-8 text (matching JavHub pack keys)."""
    return hashlib.sha256((text or "").strip().encode("utf-8")).hexdigest()


def _normalize_base_url(url: str) -> str:
    cleaned = (url or "").strip().rstrip("/")
    return cleaned or DEFAULT_DICT_PACK_BASE_URL


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def _atomic_write_text(path: Path, text: str) -> None:
    _atomic_write_bytes(path, text.encode("utf-8"))


class TranslationDictPack:
    """Downloads, verifies, caches, and queries offline JAV translation packs."""

    def __init__(
        self,
        cache_dir: Path,
        enabled: bool = False,
        base_url: str = "",
        proxy: Optional[str] = None,
        use_mp_proxy: bool = True,
    ):
        self.cache_dir = Path(cache_dir)
        self.enabled = bool(enabled)
        self.base_url = _normalize_base_url(base_url)
        self.proxy = Translator._resolve_proxy(proxy, use_mp_proxy)
        self._lock = threading.RLock()
        self._tables: Dict[str, Dict[str, str]] = {}
        self._overrides: Dict[str, Dict[str, str]] = {}
        self._loaded = False

    def _proxies(self) -> Optional[Dict[str, str]]:
        return {"http": self.proxy, "https": self.proxy} if self.proxy else None

    @staticmethod
    def _parse_manifest_entries(manifest: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
        entries: Dict[str, Dict[str, Any]] = {}
        if not isinstance(manifest, dict):
            return entries
        for sec in _DICT_SECTIONS:
            item = manifest.get(sec)
            if isinstance(item, dict) and item.get("file"):
                entries[sec] = {
                    "file": Path(str(item["file"])).name,
                    "sha256": str(item.get("sha256") or "").strip().lower(),
                    "count": int(item.get("count") or 0),
                }
        titles_item = manifest.get("titles")
        if isinstance(titles_item, dict) and titles_item.get("file"):
            entries["titles"] = {
                "file": Path(str(titles_item["file"])).name,
                "sha256": str(titles_item.get("sha256") or "").strip().lower(),
                "count": int(titles_item.get("count") or 0),
            }
        elif manifest.get("file"):
            entries["titles"] = {
                "file": Path(str(manifest["file"])).name,
                "sha256": str(manifest.get("sha256") or "").strip().lower(),
                "count": int(manifest.get("count") or 0),
            }
        return entries

    @staticmethod
    def _validate_gz_payload(section: str, filename: str, raw_bytes: bytes) -> int:
        raw_text = gzip.decompress(raw_bytes).decode("utf-8")
        if section == "titles" or filename.endswith(".jsonl.gz"):
            count = 0
            for line in raw_text.splitlines():
                s = line.strip()
                if not s:
                    continue
                row = json.loads(s)
                if not isinstance(row, list) or len(row) < 2:
                    raise ValueError(f"Invalid JSONL row in {filename}")
                count += 1
            return count
        obj = json.loads(raw_text)
        if not isinstance(obj, dict):
            raise ValueError(f"Expected JSON object in {filename}")
        return len(obj)

    def _read_manifest_file(self) -> Dict[str, Any]:
        mf = self.cache_dir / "manifest.json"
        if not mf.exists():
            return {}
        try:
            data = json.loads(mf.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _read_status_file(self) -> Dict[str, Any]:
        sf = self.cache_dir / "status.json"
        if not sf.exists():
            return {}
        try:
            data = json.loads(sf.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _read_version_file(self) -> str:
        vf = self.cache_dir / "version.txt"
        if not vf.exists():
            return ""
        try:
            return vf.read_text(encoding="utf-8").strip()
        except Exception:
            return ""

    def is_ready(self) -> bool:
        if not (self.cache_dir / "manifest.json").exists():
            return False
        manifest = self._read_manifest_file()
        entries = self._parse_manifest_entries(manifest)
        if not entries:
            return any((self.cache_dir / f"{sec}.json.gz").exists() for sec in _DICT_SECTIONS)
        return any((self.cache_dir / info["file"]).exists() for info in entries.values())

    def _local_matches_entries(self, entries: Dict[str, Dict[str, Any]]) -> bool:
        if not entries:
            return False
        for info in entries.values():
            fp = self.cache_dir / info["file"]
            if not fp.exists():
                return False
            exp_sha = info.get("sha256") or ""
            if exp_sha:
                actual = hashlib.sha256(fp.read_bytes()).hexdigest().lower()
                if actual != exp_sha:
                    return False
        return True

    def _http_get_bytes(self, url: str, timeout: int = 30) -> bytes:
        r = requests.get(
            url,
            headers={"User-Agent": _UA},
            proxies=self._proxies(),
            timeout=timeout,
        )
        if r.status_code != 200:
            raise RuntimeError(f"HTTP {r.status_code} fetching {url}")
        return r.content

    def sync(self, force: bool = False, timeout: int = 30) -> Dict[str, Any]:
        """Fetch latest dictionary pack from remote branch, verifying SHA-256 before committing."""
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with self._lock:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            prev_status = self._read_status_file()
            try:
                remote_ver = self._http_get_bytes(f"{self.base_url}/version.txt", timeout=min(timeout, 20)).decode("utf-8").strip()
                local_ver = self._read_version_file()
                local_manifest = self._read_manifest_file()
                local_entries = self._parse_manifest_entries(local_manifest)

                if not force and remote_ver and local_ver == remote_ver and self._local_matches_entries(local_entries):
                    counts = {sec: int(info.get("count") or 0) for sec, info in local_entries.items()}
                    st = {
                        **prev_status,
                        "version": local_ver,
                        "checked_at": now_str,
                        "synced_at": prev_status.get("synced_at") or now_str,
                        "base_url": self.base_url,
                        "model": str(local_manifest.get("model") or prev_status.get("model") or ""),
                        "language": str(local_manifest.get("language") or prev_status.get("language") or "zh-CN"),
                        "counts": counts,
                        "last_error": "",
                    }
                    _atomic_write_text(self.cache_dir / "status.json", json.dumps(st, ensure_ascii=False, indent=2))
                    return {
                        "ok": True,
                        "updated": False,
                        "version": local_ver,
                        "counts": counts,
                        "downloaded": [],
                        "status": self.get_status(),
                    }

                manifest_bytes = self._http_get_bytes(f"{self.base_url}/manifest.json", timeout=min(timeout, 20))
                manifest = json.loads(manifest_bytes.decode("utf-8"))
                entries = self._parse_manifest_entries(manifest)
                if not entries:
                    raise RuntimeError("Remote manifest.json contains no dictionary entries")

                downloaded: List[str] = []
                counts: Dict[str, int] = {}
                for sec, info in entries.items():
                    fname = info["file"]
                    target_path = self.cache_dir / fname
                    exp_sha = info.get("sha256") or ""

                    if not force and exp_sha and target_path.exists():
                        local_sha = hashlib.sha256(target_path.read_bytes()).hexdigest().lower()
                        if local_sha == exp_sha:
                            counts[sec] = int(info.get("count") or 0)
                            continue

                    payload = self._http_get_bytes(f"{self.base_url}/{fname}", timeout=max(timeout, 60))
                    actual_sha = hashlib.sha256(payload).hexdigest().lower()
                    if exp_sha and actual_sha != exp_sha:
                        raise RuntimeError(f"SHA-256 mismatch for {fname}: expected {exp_sha}, got {actual_sha}")
                    parsed_count = self._validate_gz_payload(sec, fname, payload)
                    _atomic_write_bytes(target_path, payload)
                    downloaded.append(fname)
                    counts[sec] = int(info.get("count") or parsed_count)

                _atomic_write_bytes(self.cache_dir / "manifest.json", manifest_bytes)
                _atomic_write_text(self.cache_dir / "version.txt", (remote_ver or now_str) + "\n")

                st = {
                    "version": remote_ver or local_ver,
                    "synced_at": now_str,
                    "checked_at": now_str,
                    "base_url": self.base_url,
                    "model": str(manifest.get("model") or ""),
                    "language": str(manifest.get("language") or "zh-CN"),
                    "counts": counts,
                    "last_error": "",
                }
                _atomic_write_text(self.cache_dir / "status.json", json.dumps(st, ensure_ascii=False, indent=2))

                self._loaded = False
                if self.enabled:
                    self._ensure_loaded()

                return {
                    "ok": True,
                    "updated": True,
                    "version": st["version"],
                    "counts": counts,
                    "downloaded": downloaded,
                    "status": self.get_status(),
                }
            except Exception as exc:
                err_st = {
                    **prev_status,
                    "checked_at": now_str,
                    "base_url": self.base_url,
                    "last_error": str(exc),
                }
                try:
                    _atomic_write_text(self.cache_dir / "status.json", json.dumps(err_st, ensure_ascii=False, indent=2))
                except Exception:
                    pass
                return {
                    "ok": False,
                    "updated": False,
                    "error": str(exc),
                    "status": self.get_status(),
                }

    @staticmethod
    def _load_gz_table(section: str, path: Path) -> Dict[str, str]:
        raw_text = gzip.decompress(path.read_bytes()).decode("utf-8")
        if section == "titles" or path.name.endswith(".jsonl.gz"):
            out: Dict[str, str] = {}
            for line in raw_text.splitlines():
                s = line.strip()
                if not s:
                    continue
                row = json.loads(s)
                if isinstance(row, list) and len(row) >= 2 and isinstance(row[0], str) and isinstance(row[1], str):
                    out[row[0]] = row[1]
            return out
        obj = json.loads(raw_text)
        return {str(k): str(v) for k, v in obj.items()} if isinstance(obj, dict) else {}

    def _load_overrides(self) -> Dict[str, Dict[str, str]]:
        ov_path = self.cache_dir / "overrides.json"
        if not ov_path.exists():
            return {}
        try:
            raw = json.loads(ov_path.read_text(encoding="utf-8"))
        except Exception:
            return {}
        if not isinstance(raw, dict):
            return {}
        out: Dict[str, Dict[str, str]] = {}
        for sec in PACK_SECTIONS:
            sub = raw.get(sec)
            if isinstance(sub, dict):
                out[sec] = {str(k).strip(): str(v).strip() for k, v in sub.items() if str(k).strip()}
        return out

    def _ensure_loaded(self) -> None:
        if self._loaded or not self.enabled:
            return
        with self._lock:
            if self._loaded or not self.enabled:
                return
            manifest = self._read_manifest_file()
            entries = self._parse_manifest_entries(manifest)
            tables: Dict[str, Dict[str, str]] = {sec: {} for sec in PACK_SECTIONS}

            default_files = {
                "actresses": "actresses.json.gz",
                "categories": "categories.json.gz",
                "makers": "makers.json.gz",
                "labels": "labels.json.gz",
                "titles": "titles.jsonl.gz",
            }
            for sec in PACK_SECTIONS:
                fname = (entries.get(sec) or {}).get("file") or default_files[sec]
                fp = self.cache_dir / fname
                if not fp.exists():
                    continue
                try:
                    tables[sec] = self._load_gz_table(sec, fp)
                except Exception:
                    tables[sec] = {}

            self._tables = tables
            self._overrides = self._load_overrides()
            self._loaded = True

    def _lookup(self, section: str, text: str) -> Optional[str]:
        if not self.enabled:
            return None
        key_text = (text or "").strip()
        if not key_text:
            return None
        self._ensure_loaded()

        ov_map = self._overrides.get(section)
        if ov_map and key_text in ov_map:
            ov_val = ov_map[key_text]
            return to_simplified(ov_val) if ov_val else None

        table = self._tables.get(section)
        if not table:
            return None
        val = table.get(sha256_key(key_text))
        if not val:
            return None
        return to_simplified(val).strip() or None

    def lookup_actress(self, name: str) -> Optional[str]:
        return self._lookup("actresses", name)

    def lookup_category(self, name: str) -> Optional[str]:
        return self._lookup("categories", name)

    def lookup_maker(self, name: str) -> Optional[str]:
        return self._lookup("makers", name)

    def lookup_label(self, name: str) -> Optional[str]:
        return self._lookup("labels", name)

    def lookup_title(self, title: str) -> Optional[str]:
        return self._lookup("titles", title)

    @staticmethod
    def _translate_unique_list(items: List[str], lookup_fn) -> tuple[List[str], bool]:
        out: List[str] = []
        seen: set[str] = set()
        changed = False
        for raw in items:
            orig = (raw or "").strip()
            if not orig:
                continue
            mapped = lookup_fn(orig)
            val = mapped or orig
            if mapped and mapped != orig:
                changed = True
            if val not in seen:
                seen.add(val)
                out.append(val)
        return out, (changed or len(out) != len(items))

    def apply_to_metadata(self, meta: JavMetadata) -> bool:
        """Translate Japanese actresses, genres, tags, studio, maker, and label in-place."""
        if not self.enabled or not meta or meta.category == "domestic":
            return False

        changed = False
        for actor in meta.actors or []:
            orig_name = (getattr(actor, "name", "") or "").strip()
            if not orig_name:
                continue
            zh_name = self.lookup_actress(orig_name)
            if zh_name and zh_name != orig_name:
                actor.name = zh_name
                changed = True

        if meta.genres:
            new_genres, g_changed = self._translate_unique_list(meta.genres, self.lookup_category)
            if g_changed:
                meta.genres = new_genres
                changed = True

        if meta.tags:
            new_tags, t_changed = self._translate_unique_list(meta.tags, self.lookup_category)
            if t_changed:
                meta.tags = new_tags
                changed = True

        if meta.studio:
            zh_studio = self.lookup_maker(meta.studio) or self.lookup_label(meta.studio)
            if zh_studio and zh_studio != meta.studio:
                meta.studio = zh_studio
                changed = True

        if meta.maker:
            zh_maker = self.lookup_maker(meta.maker)
            if zh_maker and zh_maker != meta.maker:
                meta.maker = zh_maker
                changed = True

        if meta.label:
            zh_label = self.lookup_label(meta.label) or self.lookup_maker(meta.label)
            if zh_label and zh_label != meta.label:
                meta.label = zh_label
                changed = True

        return changed

    def get_status(self) -> Dict[str, Any]:
        st = self._read_status_file()
        manifest = self._read_manifest_file()
        entries = self._parse_manifest_entries(manifest)
        counts = dict(st.get("counts") or {})
        if not counts and entries:
            counts = {sec: int(info.get("count") or 0) for sec, info in entries.items()}
        version = str(st.get("version") or self._read_version_file() or "")
        return {
            "enabled": self.enabled,
            "ready": self.is_ready(),
            "loaded": self._loaded,
            "version": version,
            "synced_at": str(st.get("synced_at") or ""),
            "checked_at": str(st.get("checked_at") or ""),
            "base_url": self.base_url,
            "model": str(st.get("model") or manifest.get("model") or ""),
            "language": str(st.get("language") or manifest.get("language") or "zh-CN"),
            "counts": counts,
            "last_error": str(st.get("last_error") or ""),
        }
