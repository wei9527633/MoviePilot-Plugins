"""Shared read-only discovery and bounded item work for all triggers."""

import time
from collections import Counter
from datetime import datetime, timedelta, timezone
from urllib.parse import quote
from uuid import uuid4

from . import core, rules


class ReadError(Exception):
    """Only fixed, safe messages are shown on the dashboard."""


def connect(inst):
    for attempt in range(2):
        try:
            if attempt and callable(getattr(inst, "reconnect", None)):
                inst.reconnect()
            libs = inst.get_librarys()
            if libs:
                return libs
        except Exception:
            pass
    raise ReadError("媒体库读取失败或无访问权限，重连后仍为空")


def fetch(inst, url):
    for attempt in range(2):
        try:
            result = inst.get_data(url=url)
            status = getattr(result, "status_code", 200)
            if isinstance(status, int) and not 200 <= status < 300:
                raise ReadError("查询失败 HTTP " + str(status))
            value = result if isinstance(result, (dict, list)) else result.json()
            if value is not None:
                return value
        except ReadError as exc:
            if attempt or status in (401, 403, 429):
                raise exc
        except Exception:
            pass
        if not attempt:
            time.sleep(0.35)
    raise ReadError("媒体服务器未返回可用数据")


def page_data(inst, url):
    data = fetch(inst, url)
    if not isinstance(data, dict) or not isinstance(data.get("Items"), list):
        raise ReadError("条目列表格式异常")
    if any(
        not isinstance(r, dict) or not rules.VALID_ID.fullmatch(str(r.get("Id") or "")) for r in data["Items"]
    ):
        raise ReadError("条目 ID 无效")
    return data


def num(value, default, low, high):
    try:
        return max(low, min(high, int(value)))
    except (ValueError, TypeError):
        return default


def timestamp():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


class Engine:
    def _rule(self, scope):
        custom = self._overrides.get(scope) or {}
        fields = rules.fields(custom.get("fields", self._missing_check_fields))
        mode = custom.get("mode", self._meta_refresh_mode)
        types = list(self._item_types)
        if "season" in fields and "Season" not in types:
            types.append("Season")
        return dict(
            fields=fields,
            mode=mode if mode in rules.SAFE else "missing",
            titles=custom.get("titles", self._refresh_placeholder_episode_title),
            types=",".join(types),
            width=self._width,
            columns=rules.BASE + (",People" if {"actors", "portraits"}.intersection(fields) else ""),
        )

    def _targets(self, name, inst):
        libs = connect(inst)
        selected = rules.libraries(
            name, libs, self._meta_refresh_libraries, self._exclude_libraries, self._targets_v2
        )
        if not selected:
            raise ReadError("媒体库已连接，筛选后没有匹配的库")
        return selected

    def _read_range(self, inst, pid, rule, cutoff, start, limit):
        result = []
        cursor = start
        while len(result) < limit:
            if self._stop.is_set():
                raise ReadError("已停止")
            size = min(200, limit - len(result))
            order = "DateCreated&SortOrder=Descending" if cutoff else "SortName&SortOrder=Ascending"
            url = (
                f"[HOST]Items?SortBy={order}&Recursive=true&IncludeItemTypes={rule['types']}"
                f"&Fields={rule['columns']}&StartIndex={cursor}&Limit={size}&api_key=[APIKEY]"
            )
            if pid:
                url += "&ParentId=" + quote(pid, safe="")
            data = page_data(inst, url)
            items = data["Items"]
            total = data.get("TotalRecordCount")
            if not items and isinstance(total, int) and cursor < total:
                raise ReadError("分页未返回应有条目")
            for item in items:
                created = core.parse_iso_datetime(item.get("DateCreated"))
                if cutoff and created and created < cutoff:
                    return result, 0
                result.append(item)
            cursor += len(items)
            if not items or (cursor >= total if type(total) is int else len(items) < size):
                return result, 0
        return result, cursor

    def _collect_recent_items(self, inst, cutoff, parent_id=None):
        return self._read_range(inst, parent_id, self._rule(""), cutoff, 0, self._max_items_per_lib)[0]

    def _inspect(self, inst, item, rule):
        if (
            "resolution" in rule["fields"]
            and item.get("Type") in ("Movie", "Series")
            and (item.get("ImageTags") or {}).get("Primary")
        ):
            data = fetch(inst, "[HOST]Items/" + str(item["Id"]) + "/Images?api_key=[APIKEY]")
            if not isinstance(data, list):
                raise ReadError("图片信息不可用")
            item["_width"] = next((x.get("Width") for x in data if x.get("ImageType") == "Primary"), None)
        return rules.inspect_item(item, rule)

    def _discover(self, services, run, cursors, queries):
        cutoff = (
            datetime.now(timezone.utc) - timedelta(days=self._meta_refresh_days)
            if self._meta_refresh_scope == "recent"
            else None
        )
        for name in self._mediaservers:
            if name not in services:
                run["errors"].append(name + " · 未找到已启用的服务器")
        found = []
        for name, service in services.items():
            if self._stop.is_set():
                break
            if service.type not in ("emby", "jellyfin"):
                run["errors"].append(name + " · 不支持逐项检查，请使用明确授权的 Plex 根库刷新")
                continue
            inst = service.instance
            try:
                selected = self._targets(name, inst)
            except ReadError as exc:
                run["errors"].append(f"{name} · {exc}")
                continue
            for pid, library in selected:
                if self._stop.is_set():
                    break
                scope = rules.libkey(name, pid)
                rule = self._rule(scope)
                report = dict(
                    server=name, name=library, key=scope, scanned=0, missing=0, error="", more=False
                )
                run["libraries"].append(report)
                self._progress = library + " · 查询中"
                try:
                    if queries:
                        cache = {}
                        for q in queries:

                            def read(url):
                                if url not in cache:
                                    cache[url] = page_data(inst, url)["Items"]
                                return cache[url]

                            for item in rules.event_items(read, pid, q, rule["types"], rule["columns"]):
                                found.append((name, pid, report, rule, inst, item, rules.digest(q)))
                        continue
                    ckey = name + ":" + pid
                    start = 0 if cutoff else num(cursors.get(ckey), 0, 0, 10**9)
                    items, cursor = self._read_range(inst, pid, rule, cutoff, start, self._max_items_per_lib)
                    if (
                        cutoff
                        and self._auto_emby_episode
                        and self._wait_zh_overview
                        and service.type == "emby"
                        and rule["mode"] == "missing"
                        and "overview" in rule["fields"]
                        and "Episode" in rule["types"].split(",")
                    ):
                        items.extend(self._follow_up(inst, pid, scope, rule, items))
                    report["more"] = bool(cursor)
                    if not cutoff:
                        cursors[ckey] = cursor
                    found.extend((name, pid, report, rule, inst, item, "") for item in items)
                except Exception as exc:
                    report["error"] = str(exc) if isinstance(exc, ReadError) else "读取条目失败"
                    run["errors"].append(name + " · " + library + " · " + report["error"])
        if queries:
            matches = Counter((r[0], r[-1]) for r in found)
            if any(v > 1 for v in matches.values()):
                run["errors"].append("入库事件匹配到多个候选，已暂停相关条目")
            found = [r for r in found if matches[(r[0], r[-1])] == 1]
        return found

    def _follow_up(self, inst, pid, scope, rule, items):
        """Read previously flagged episodes beyond the recent window, within the same library."""
        room = min(50, self._budget, self._max_items_per_lib - len(items))
        if room <= 0:
            return []
        known = {str(i["Id"]) for i in items}
        ids = [
            k
            for k in self.ledger.follow_up_ids(scope, room + len(items))
            if k not in known and rules.VALID_ID.fullmatch(k)
        ][:room]
        if not ids:
            return []
        url = (
            f"[HOST]Items?ParentId={quote(pid, safe='')}&Recursive=true&Ids={','.join(ids)}"
            f"&IncludeItemTypes=Episode&Fields={rule['columns']}&api_key=[APIKEY]"
        )
        oldest = datetime.now(timezone.utc) - timedelta(days=90)
        result = []
        for item in page_data(inst, url)["Items"]:
            created = core.parse_iso_datetime(item.get("DateCreated"))
            if str(item["Id"]) in ids and item.get("Type") == "Episode" and created and created >= oldest:
                result.append(dict(item, _follow_up=True))
        return result

    @staticmethod
    def _overview_status(inst, item, series_ids):
        """A provider lookup only gates refresh. Never copy data directly into Emby."""
        unavailable = "无法核对 TMDB 简体中文简介，稍后再查"
        series = str(item.get("SeriesId") or "")
        season, episode = item.get("ParentIndexNumber"), item.get("IndexNumber")
        if not rules.VALID_ID.fullmatch(series) or not all(
            type(n) is int and n >= 0 for n in (season, episode)
        ):
            return unavailable
        try:
            if series not in series_ids:
                parents = page_data(inst, f"[HOST]Items?Ids={series}&Fields=ProviderIds&api_key=[APIKEY]")[
                    "Items"
                ]
                if len(parents) != 1 or parents[0].get("Type") != "Series" or str(parents[0]["Id"]) != series:
                    return unavailable
                series_ids[series] = int(parents[0]["ProviderIds"]["Tmdb"])
            from app.modules.themoviedb.tmdbapi import TmdbApi

            detail = TmdbApi(language="zh-CN").get_tv_episode_detail(series_ids[series], season, episode)
            if detail.get("season_number") != season or detail.get("episode_number") != episode:
                return unavailable
            if not rules.chinese_overview(detail.get("overview")):
                return "等待 TMDB 简体中文简介"
            return ""
        except Exception:
            return unavailable

    def _auto_mode(self, service, item, gaps, rule):
        if (
            self._auto_emby_episode
            and rule["mode"] == "missing"
            and service.type == "emby"
            and item.get("Type") == "Episode"
            and ("简介" in gaps or "占位标题" in gaps)
        ):
            return "emby_episode"
        return rule["mode"]

    def _scan(self, source, audit=False, queries=None):
        start = time.monotonic()
        batch = uuid4().hex
        scope = self._meta_refresh_scope
        label = (
            "入库事件" if queries else (f"近{self._meta_refresh_days}天" if scope == "recent" else "分批巡检")
        )
        run = dict(
            time=timestamp(),
            trigger=source,
            mode=label + (" · 只读" if audit else " · 补缺"),
            scanned=0,
            missing=0,
            refreshed=0,
            failed=0,
            skipped=0,
            protected=0,
            cooled=0,
            complete=0,
            libraries=[],
            errors=[],
            batch=batch,
            audit=audit,
        )
        self._progress = "连接媒体服务器"
        found_queries = set()
        try:
            services = self._services()
            self._plex = [n for n, v in services.items() if v.type == "plex"]
            if not services:
                raise ReadError("找不到可用的媒体服务器，请检查连接和选择范围")
            cursors = dict(self.get_data("scan_cursors") or {})
            raw = self._discover(services, run, cursors, queries)
            seen, rows, resolved = set(), [], []
            pending = self.ledger.pending_checks() if audit else {}
            recent_episodes = self.ledger.recent_episodes()
            now = time.time()
            cooldown = core.prune_cooldown_map(self.get_data("cooldown"), now, self._cooldown_days * 8)
            backoff = self.ledger.backoff()
            for name, pid, report, rule, inst, item, query_key in raw:
                if self._stop.is_set():
                    return set()
                found_queries.add(query_key)
                item_id = str(item["Id"])
                uid = rules.digest([name, item_id])
                if uid in seen:
                    continue
                seen.add(uid)
                report["scanned"] += 1
                run["scanned"] += 1
                try:
                    gaps = self._inspect(inst, item, rule)
                except Exception:
                    report["error"] = "检查字段或图片信息失败"
                    if report["error"] not in run["errors"]:
                        run["errors"].append(report["error"])
                    continue
                if not gaps:
                    run["complete"] += 1
                else:
                    run["missing"] += 1
                    report["missing"] += 1
                if uid in pending:
                    self._record_check(pending[uid], item, gaps, early=True)
                    continue
                if not gaps and (audit or self._smart_missing_check or item.get("_follow_up")):
                    resolved.append(uid)
                    continue
                reason = rules.protection(item)
                mode = self._auto_mode(services[name], item, gaps, rule)
                if reason:
                    state = "protected"
                    run["protected"] += 1
                elif gaps and not rules.actionable(gaps, mode):
                    state, reason = "review", "需要手动确认或切换补全范围"
                elif audit:
                    state, reason = "missing", "只读检查"
                elif item.get("_follow_up") and "简介" not in gaps:
                    state, reason = "review", "简介已补齐，其他字段待检查"
                elif mode == "emby_episode" and uid in recent_episodes:
                    state, reason = "missing", "24 小时内已替换单集元数据"
                    run["cooled"] += 1
                elif core.is_in_cooldown(
                    cooldown,
                    name + ":" + item_id,
                    now,
                    self._cooldown_days * (2 ** max(0, backoff.get(uid, 0) - 1)),
                ):
                    state, reason = "missing", "冷却期内"
                    run["cooled"] += 1
                else:
                    state, reason = "queued", "等待提交"
                rows.append(
                    dict(
                        id=uid,
                        server=name,
                        item=item_id,
                        lib=pid,
                        library=report["name"],
                        scope=report["key"],
                        label=core.format_item_label(item)[:220],
                        kind=item.get("Type"),
                        gaps="、".join(gaps),
                        state=state,
                        mode=mode,
                        reason=reason,
                        due=0,
                        tries=0,
                        priority=0 if queries else 2,
                        stamp=now,
                        batch=batch,
                        revision=uuid4().hex,
                        signature=self._signature(item),
                    )
                )
            with self._lock:
                if self._stop.is_set() or not audit and self._epoch != self._scan_epoch:
                    return set()
                self.ledger.put(rows, resolved)
                if not queries and not audit and scope != "recent":
                    self.save_data("scan_cursors", cursors)
            if not audit:
                self._submit(services, run, cooldown, batch)
                self.save_data(
                    "cooldown", core.prune_cooldown_map(cooldown, time.time(), self._cooldown_days * 8)
                )
        except Exception as exc:
            run["errors"].append(
                str(exc) if isinstance(exc, ReadError) else "任务异常 · " + type(exc).__name__
            )
        finally:
            self._progress = ""
        if self._stop.is_set():
            return set()
        run["duration_s"] = round(time.monotonic() - start, 2)
        run["failed"] += len(run["errors"])
        run["skipped"] = max(
            0, run["scanned"] - run["refreshed"] - max(0, run["failed"] - len(run["errors"]))
        )
        run["status"] = (
            ("partial" if run["scanned"] else "failed")
            if run["failed"]
            else ("checked" if audit else "success" if run["refreshed"] else "skipped")
        )
        run["summary"] = (
            f"检查 {run['scanned']} 项，缺项 {run['missing']}，已提交 {run['refreshed']}，"
            f"跳过完整 {run['complete']} 项，保护 {run['protected']}，冷却 {run['cooled']}"
        )
        if not run["scanned"] and not run["failed"]:
            run["summary"] = "未匹配到入库条目" if queries else "查询正常，范围内无条目"
        if run.get("waiting"):
            run["summary"] += f"，等待中文简介 {run['waiting']} 项"
        if not audit:
            remaining = self.ledger.remaining(batch)
            run["queued"] = remaining
            run["skipped"] = max(0, run["skipped"] - remaining)
            if remaining:
                run["summary"] += f"，排队 {remaining} 项"
                if not run["failed"]:
                    run["status"] = "queued"
        elif run["failed"] and not run["scanned"]:
            run["summary"] = "检查未完成，请查看诊断"
        if not queries:
            self.ledger.set("report", run)
        self._history(run)
        return found_queries

    @staticmethod
    def _signature(item):
        return rules.digest(
            [
                item.get(k)
                for k in (
                    "Id",
                    "Type",
                    "Name",
                    "SeriesId",
                    "ParentIndexNumber",
                    "IndexNumber",
                    "ProductionYear",
                    "ProviderIds",
                    "Overview",
                    "ImageTags",
                    "BackdropImageTags",
                )
            ]
        )

    def _reread(self, row, services):
        service = services.get(row["server"])
        if not service or service.type not in ("emby", "jellyfin"):
            raise ReadError("服务器不可用")
        inst = service.instance
        if (row["lib"], row["library"]) not in self._targets(row["server"], inst):
            raise ReadError("库已不在选定范围")
        rule = self._rule(row["scope"])
        url = (
            f"[HOST]Items?Recursive=true&Ids={row['item']}&ParentId={quote(row['lib'], safe='')}"
            f"&Fields={rule['columns']}&api_key=[APIKEY]"
        )
        items = page_data(inst, url)["Items"]
        if (
            len(items) != 1
            or str(items[0]["Id"]) != row["item"]
            or items[0].get("Type") != row["kind"]
            or items[0].get("Type") not in rule["types"].split(",")
        ):
            raise ReadError("条目已变化或不在范围")
        item = items[0]
        return inst, item, self._inspect(inst, item, rule)

    def _submit(self, services, run, cooldown, batch=None):
        ledger = self.ledger
        series_ids = {}
        if ledger.get("rate_limit_until", 0) > time.time():
            return
        for _ in range(self._budget):
            if self._stop.is_set() or ledger.get("paused"):
                break
            task = ledger.ready(batch=batch)
            if not task:
                break
            key = task["id"]
            if task["batch"] != batch or task["mode"] not in rules.SAFE:
                try:
                    inst, item, gaps = self._reread(task, services)
                    if task["mode"] == "emby_episode" and services[task["server"]].type != "emby":
                        raise ReadError("仅支持 Emby 单集")
                    if rules.protection(item) or self._signature(item) != task["signature"]:
                        ledger.update(key, "queued", "review", "条目或锁定状态已变，请重新检查")
                        continue
                    if task["batch"] != "manual" and task["mode"] != self._auto_mode(
                        services[task["server"]], item, gaps, self._rule(task["scope"])
                    ):
                        ledger.update(key, "queued", "review", "规则已变化，请重新检查")
                        continue
                    if (
                        task["mode"] == "emby_episode"
                        and task["batch"] != "manual"
                        and key in ledger.recent_episodes()
                    ):
                        ledger.update(key, "queued", "missing", "24 小时内已替换单集元数据")
                        continue
                    if (
                        self._wait_zh_overview
                        and task["mode"] == "emby_episode"
                        and task["batch"] != "manual"
                        and "简介" in gaps
                        and "占位标题" not in gaps
                    ):
                        reason = self._overview_status(inst, item, series_ids)
                        if reason:
                            ledger.update(key, "queued", "missing", reason, due=0)
                            run["waiting"] = run.get("waiting", 0) + 1
                            continue
                except Exception as exc:
                    ledger.update(
                        key, "queued", "failed", str(exc) if isinstance(exc, ReadError) else "复查失败"
                    )
                    run["failed"] += 1
                    continue
            else:
                inst = services[task["server"]].instance
            self._progress = "正在提交 · " + task["label"]
            delay = self._request_interval_ms / 1000 - (time.monotonic() - self._last_post)
            if delay > 0 and self._stop.wait(delay):
                break
            with self._lock:
                if (
                    self._stop.is_set()
                    or ledger.get("paused")
                    or not ledger.update(key, "queued", "sending", "正在提交")
                ):
                    break
            self._last_post = time.monotonic()
            try:
                url = rules.refresh_url(
                    task["item"], task["mode"], server_type=services[task["server"]].type, kind=task["kind"]
                )
                response = inst.post_data(url=url)
            except Exception:
                response = None
            due = time.time() + self._verify_delay
            if task["mode"] == "emby_episode" and getattr(response, "status_code", None) != 429:
                ledger.mark_episode(key)
            if self._is_post_ok(response):
                ledger.update(key, "sending", "verify", "已提交，等待复核", due=due, tries=0)
                run["refreshed"] += 1
                run.setdefault("labels", []).append(task["label"])
                if self._cooldown_days:
                    cooldown[task["server"] + ":" + task["item"]] = time.time()
            elif getattr(response, "status_code", None) == 429 and task["tries"] < 2:
                delay = 120 * (task["tries"] + 1)
                headers = getattr(response, "headers", {}) or {}
                if isinstance(headers.get("Retry-After"), str):
                    delay = max(delay, num(headers["Retry-After"], delay, 1, 3600))
                until = time.time() + delay
                ledger.set("rate_limit_until", until)
                ledger.update(
                    key,
                    "sending",
                    "queued",
                    "服务限流，稍后重试",
                    due=until,
                    tries=task["tries"] + 1,
                )
                break
            else:
                code = getattr(response, "status_code", None)
                if isinstance(code, int) and 400 <= code < 500:
                    ledger.update(key, "sending", "failed", "提交失败 HTTP " + str(code))
                else:
                    ledger.update(key, "sending", "uncertain", "响应不确定，仅复核", due=due, tries=0)
                run["failed"] += 1

    def _verify(self, services):
        for _ in range(self._budget):
            if self._stop.is_set():
                return
            r = self.ledger.ready(verify=True)
            if not r:
                return
            self._progress = "正在复核 · " + r["label"]
            try:
                _, item, gaps = self._reread(r, services)
            except Exception:
                item, gaps = None, None
            self._record_check(r, item, gaps)

    def _record_check(self, r, item, gaps, *, early=False):
        """An audit may observe completion early, but cannot consume a scheduled retry."""
        state, reason = r["state"], "复核查询失败"
        changes = {}
        if item is not None:
            remaining = "、".join(gaps)
            changes.update(
                gaps=remaining,
                signature=self._signature(item),
                label=core.format_item_label(item)[:220],
                revision=uuid4().hex,
            )
            reason = "仍缺 " + remaining
            if not gaps:
                state, reason = "complete", "复核通过"
                self.ledger.reschedule(r["id"], True)
            elif protection := rules.protection(item):
                state, reason = "protected", protection
            elif not rules.actionable(gaps, r["mode"]):
                state, reason = "review", "本次范围已处理，仍缺 " + remaining
        if state != r["state"]:
            changes["due"] = 0
        elif not early:
            if r["tries"] < self._verify_retries:
                changes.update(
                    tries=r["tries"] + 1,
                    due=time.time() + self._verify_delay * 3 ** (r["tries"] + 1),
                )
            else:
                if self._cooldown_days and gaps is not None:
                    self.ledger.reschedule(r["id"], False)
                state = "failed" if gaps is None else "review"
                changes["due"] = 0
        self.ledger.update(r["id"], r["state"], state, reason, **changes)
