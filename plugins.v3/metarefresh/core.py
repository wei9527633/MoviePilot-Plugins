"""媒体库元数据刷新核心纯函数与数据工具。"""

from __future__ import annotations

import re
from collections import OrderedDict
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

VALID_ITEM_TYPES = ("Movie", "Series", "Episode")
_EPISODE_TOKEN_RE = re.compile(r"^S\d+E\d+$")
_TIME_TOKEN_RE = re.compile(r"^\d{1,2}:\d{2}$")


def parse_name_set(raw: Any) -> set[str]:
    """解析列表或逗号分隔字符串为去重小写集合。"""
    if isinstance(raw, (list, tuple, set)):
        items = [str(x).strip() for x in raw]
    else:
        normalized = str(raw or "").replace("，", ",")
        items = [x.strip() for x in normalized.split(",")]
    return {x.casefold() for x in items if x}


def parse_item_types(raw: Any) -> List[str]:
    """解析条目类型白名单，非法或空输入回退默认全选。"""
    if isinstance(raw, (list, tuple, set)):
        candidates = [str(x).strip() for x in raw]
    else:
        candidates = [x.strip() for x in str(raw or "").replace("，", ",").split(",")]
    valid_map = {item.casefold(): item for item in VALID_ITEM_TYPES}
    result: List[str] = []
    for candidate in candidates:
        canonical = valid_map.get(candidate.casefold())
        if canonical and canonical not in result:
            result.append(canonical)
    return result or list(VALID_ITEM_TYPES)


def build_library_records(
    server_name: str,
    libraries: List[Any],
    virtual_libraries: Optional[List[Any]] = None,
) -> List[Dict[str, Any]]:
    """整理媒体服务器返回的媒体库名称与 ID，按 (server, name) 去重。"""
    records: List[Dict[str, Any]] = []
    seen_keys: set[Tuple[str, str]] = set()
    for lib in list(libraries or []) + list(virtual_libraries or []):
        lib_id = getattr(lib, "id", None) or (lib.get("id") if isinstance(lib, dict) else None)
        if not lib_id and isinstance(lib, dict):
            lib_id = lib.get("ItemId")
        lib_name = getattr(lib, "name", None) or (lib.get("name") if isinstance(lib, dict) else None)
        if not lib_name and isinstance(lib, dict):
            lib_name = lib.get("Name")
        name_text = str(lib_name or "").strip()
        if not name_text:
            continue
        dedup_key = (str(server_name or "").strip().casefold(), name_text.casefold())
        if dedup_key in seen_keys:
            continue
        seen_keys.add(dedup_key)
        records.append({
            "server": server_name,
            "id": str(lib_id or ""),
            "name": name_text,
        })
    return records


def filter_libraries(
    libs: List[Any],
    include_libs: Any = None,
    exclude_libs: Any = None,
) -> List[Tuple[str, str]]:
    """按白名单与黑名单筛选媒体库，返回 [(lib_id, lib_name), ...]。"""
    include_set = parse_name_set(include_libs)
    exclude_set = parse_name_set(exclude_libs)
    matched: List[Tuple[str, str]] = []
    for lib in libs or []:
        lib_id = getattr(lib, "id", None) or (lib.get("id") if isinstance(lib, dict) else None)
        if not lib_id and isinstance(lib, dict):
            lib_id = lib.get("ItemId")
        lib_name = getattr(lib, "name", None) or (lib.get("name") if isinstance(lib, dict) else None)
        if not lib_name and isinstance(lib, dict):
            lib_name = lib.get("Name")
        name_text = str(lib_name or "").strip()
        if not lib_id:
            continue
        norm_name = name_text.casefold()
        if include_set and norm_name not in include_set:
            continue
        if exclude_set and norm_name in exclude_set:
            continue
        matched.append((str(lib_id), name_text))
    return matched


def parse_iso_datetime(value: Any) -> Optional[datetime]:
    """解析 ISO 时间字符串并统一转换为 UTC aware datetime。"""
    text = str(value or "").strip()
    if not text:
        return None
    try:
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        dt = datetime.fromisoformat(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        try:
            return datetime.strptime(text[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
        except Exception:
            return None


def _is_valid_5field_cron(expr: str) -> bool:
    parts = expr.split()
    if len(parts) != 5:
        return False
    allowed_re = re.compile(r"^[\d*,/-]+$")
    return all(allowed_re.fullmatch(part) is not None for part in parts)


def parse_schedule_spec(raw_cron: str, interval_hours: int) -> Optional[Tuple[str, Any]]:
    """解析调度表达式，返回 ('times', [(h, m), ...]) / ('cron', expr) / ('interval', hours) 或 None。"""
    text = str(raw_cron or "").strip()
    if text:
        normalized = text.replace("：", ":").replace("，", ",")
        parts = [p.strip() for p in normalized.split(",") if p.strip()]
        if parts and all(_TIME_TOKEN_RE.fullmatch(p) for p in parts):
            times: List[Tuple[int, int]] = []
            valid = True
            for p in parts:
                h_s, m_s = p.split(":", 1)
                h, m = int(h_s), int(m_s)
                if not (0 <= h <= 23 and 0 <= m <= 59):
                    valid = False
                    break
                if (h, m) not in times:
                    times.append((h, m))
            if valid and times:
                return ("times", times)
        elif _is_valid_5field_cron(text):
            return ("cron", text)

    hours = int(interval_hours or 0)
    if hours > 0:
        return ("interval", max(1, hours))
    return None


def check_item_missing_metadata(item: Dict[str, Any]) -> List[str]:
    """检查条目缺失的关键元数据维度，返回缺失项列表（空列表表示已完整）。"""
    missing: List[str] = []
    image_tags = item.get("ImageTags")
    if not isinstance(image_tags, dict) or not image_tags.get("Primary"):
        missing.append("封面图")

    overview = str(item.get("Overview") or "").strip()
    if not overview:
        missing.append("简介")

    item_type = str(item.get("Type") or "").strip()
    if item_type in ("Movie", "Series"):
        provider_ids = item.get("ProviderIds")
        if not isinstance(provider_ids, dict) or not any(str(v or "").strip() for v in provider_ids.values()):
            missing.append("外部ID")

    return missing


def format_item_label(item: Dict[str, Any]) -> str:
    """将 Emby/Jellyfin 条目格式化为可读标题。"""
    name = str(item.get("Name") or "").strip()
    series = str(item.get("SeriesName") or "").strip()
    s_num = item.get("ParentIndexNumber")
    e_num = item.get("IndexNumber")
    if series:
        if s_num is not None and e_num is not None:
            try:
                return f"{series} S{int(s_num):02d}E{int(e_num):02d}"
            except (TypeError, ValueError):
                pass
        return f"{series} {name}".strip()
    return name or str(item.get("Id") or "")


def deduplicate_recent_items(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """对拉取到的条目按 ID 去重并消除 Series 与旗下 Episode 的父子重复刷新。"""
    unique_items: List[Dict[str, Any]] = []
    seen_ids: set[str] = set()
    series_ids: set[str] = set()

    for item in items or []:
        if not isinstance(item, dict):
            continue
        item_id = str(item.get("Id") or "").strip()
        if not item_id or item_id in seen_ids:
            continue
        seen_ids.add(item_id)
        if str(item.get("Type") or "").strip() == "Series":
            series_ids.add(item_id)
        unique_items.append(item)

    deduped: List[Dict[str, Any]] = []
    for item in unique_items:
        item_type = str(item.get("Type") or "").strip()
        series_id = str(item.get("SeriesId") or "").strip()
        if item_type == "Episode" and series_id and series_id in series_ids:
            continue
        enriched = dict(item)
        enriched["recursive"] = item_type == "Series"
        enriched["_label"] = format_item_label(item)
        deduped.append(enriched)
    return deduped


def group_item_summary(labels: List[str], limit: int = 10) -> List[str]:
    """将同部剧集的多集聚合展示，避免刷屏，超出 limit 时折叠。"""
    grouped: "OrderedDict[str, List[str]]" = OrderedDict()
    for raw_label in labels or []:
        lbl = str(raw_label or "").strip()
        if not lbl:
            continue
        parts = lbl.rsplit(" ", 1)
        if len(parts) == 2 and _EPISODE_TOKEN_RE.fullmatch(parts[1]):
            title, ep = parts[0], parts[1]
            grouped.setdefault(title, []).append(ep)
        else:
            grouped.setdefault(lbl, [])

    lines: List[str] = []
    for idx, (title, eps) in enumerate(grouped.items()):
        if idx >= limit:
            remain = len(grouped) - limit
            lines.append(f"  └ 等其余 {remain} 部作品")
            break
        if not eps:
            lines.append(f"  • {title}")
        elif len(eps) == 1:
            lines.append(f"  • {title}（{eps[0]}）")
        else:
            lines.append(f"  • {title}（{eps[0]} 等 {len(eps)} 集）")
    return lines


def normalize_proxy_url(raw_proxy: Any) -> Optional[Dict[str, str]]:
    """标准化代理配置为 requests 可用的 proxies 字典。"""
    if not raw_proxy:
        return None
    if isinstance(raw_proxy, dict):
        http_p = str(raw_proxy.get("http") or "").strip()
        https_p = str(raw_proxy.get("https") or "").strip()
        if http_p or https_p:
            return {
                "http": http_p or https_p,
                "https": https_p or http_p,
            }
        return None
    text = str(raw_proxy).strip()
    if not text:
        return None
    if "://" not in text:
        text = f"http://{text}"
    return {"http": text, "https": text}


def truncate_telegram_text(text: str, max_len: int = 4000) -> str:
    """超过 Telegram 长度限制时优雅截断并附省略提示。"""
    content = str(text or "")
    if len(content) <= max_len:
        return content
    suffix = "\n\n…（内容过长已截断，完整明细请查看 MoviePilot 插件页面）"
    keep = max(0, max_len - len(suffix))
    return content[:keep].rstrip() + suffix
