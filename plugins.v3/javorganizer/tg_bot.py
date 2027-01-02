"""Standalone Telegram Bot long-polling runner for 115 batch offline submission."""
from __future__ import annotations

import logging
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Set, Tuple

import requests

try:
    from app.log import logger  # type: ignore
except ImportError:
    logger = logging.getLogger("JavOrganizer")


class TgOfflineBot:
    """Long-polling Telegram bot that accepts offline commands/files and drives BatchOfflineManager."""

    def __init__(
        self,
        token: str,
        command: str = "/lx",
        allowed_chat_ids: str = "",
        proxies: Optional[Dict[str, str]] = None,
        get_batch_manager: Optional[Callable[[], Any]] = None,
        get_batch_options: Optional[Callable[[], Dict[str, Any]]] = None,
        get_watch_dir: Optional[Callable[[], str]] = None,
        get_logs: Optional[Callable[[int], str]] = None,
        get_scrape_progress: Optional[Callable[[], str]] = None,
        get_manual_progress: Optional[Callable[[], str]] = None,
        trigger_manual_scrape: Optional[Callable[[], str]] = None,
        stop_manual_scrape: Optional[Callable[[], str]] = None,
        resume_manual_scrape: Optional[Callable[[], str]] = None,
        get_version_info: Optional[Callable[[], str]] = None,
        trigger_update: Optional[Callable[[], str]] = None,
    ):
        self.token = str(token or "").strip()
        cmd = str(command or "/lx").strip()
        if cmd and not cmd.startswith("/"):
            cmd = "/" + cmd
        self.command = (cmd or "/lx").lower()
        self.allowed_chat_ids: Set[str] = {
            x.strip() for x in str(allowed_chat_ids or "").replace("，", ",").split(",") if x.strip()
        }
        self.proxies = proxies
        self._get_batch_manager = get_batch_manager
        self._get_batch_options = get_batch_options
        self._get_watch_dir = get_watch_dir
        self._get_logs = get_logs
        self._get_scrape_progress = get_scrape_progress
        self._get_manual_progress = get_manual_progress
        self._trigger_manual_scrape = trigger_manual_scrape
        self._stop_manual_scrape = stop_manual_scrape
        self._resume_manual_scrape = resume_manual_scrape
        self._get_version_info = get_version_info
        self._trigger_update = trigger_update

        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._offset: int = 0
        self._session = requests.Session()

    @property
    def _base_url(self) -> str:
        return f"https://api.telegram.org/bot{self.token}"

    def _register_bot_commands(self) -> None:
        """Register Telegram slash command menu via setMyCommands."""
        cmd_name = self.command.lstrip("/") or "lx"
        commands = [
            {"command": cmd_name, "description": "提交磁力/ed2k离线（后跟链接或回复消息）"},
            {"command": "status", "description": "查看 115 批量离线进度"},
            {"command": "manual", "description": "查看手动整理入库进度"},
            {"command": "scrape", "description": "查看刮削整理进度"},
            {"command": "rescrape", "description": "立即触发一次手动刮削整理"},
            {"command": "resumemanual", "description": "继续上次被风控中断的手动任务"},
            {"command": "stopmanual", "description": "立即停止当前手动刮削任务"},
            {"command": "logs", "description": "查看插件最近运行日志"},
            {"command": "version", "description": "查看当前版本号与最新版本"},
            {"command": "update", "description": "检查并一键更新插件"},
            {"command": "pause", "description": "暂停当前批量离线任务"},
            {"command": "resume", "description": "继续当前批量离线任务"},
            {"command": "menu", "description": "刷新左下角命令菜单"},
        ]
        try:
            self._session.post(
                f"{self._base_url}/setMyCommands",
                json={"commands": commands},
                proxies=self.proxies,
                timeout=15,
            )
            self._session.post(
                f"{self._base_url}/setMyCommands",
                json={"commands": commands, "scope": {"type": "all_private_chats"}},
                proxies=self.proxies,
                timeout=15,
            )
        except Exception as e:
            logger.debug(f"[JavOrganizer] 注册 TG 菜单命令失败: {e}")

    def start(self) -> None:
        if not self.token:
            return
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._register_bot_commands()
        self._thread = threading.Thread(target=self._poll_loop, name="JavOrganizerTgBot", daemon=True)
        self._thread.start()
        logger.info(f"[JavOrganizer] 独立 TG 离线机器人已启动 (command={self.command})")

    def stop(self) -> None:
        self._stop_event.set()
        try:
            self._session.close()
        except Exception:
            pass
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=3.0)
        self._thread = None

    def send_test_message(self) -> Tuple[bool, str]:
        """Verify Bot Token via getMe and send a test message to configured Chat IDs."""
        if not self.token:
            return False, "未填写 Telegram Bot Token"
        try:
            r = self._session.get(f"{self._base_url}/getMe", proxies=self.proxies, timeout=15)
            data = r.json() if r.ok else {}
            if not data.get("ok"):
                return False, f"Bot Token 校验失败: {data.get('description', r.status_code)}"
            username = (data.get("result") or {}).get("username") or "unknown"
            watch_dir = self._get_watch_dir() if self._get_watch_dir else "/云下载"
            if self.allowed_chat_ids:
                ok_ids = []
                for cid in self.allowed_chat_ids:
                    if self._send_message(
                        cid,
                        f"✅ TG 离线机器人连接测试成功！\n"
                        f"🤖 机器人: @{username}\n"
                        f"📁 默认离线路径: {watch_dir}\n"
                        f"💡 直接发送磁力/ed2k链接或点击 /menu 即可使用",
                        with_menu=True,
                    ):
                        ok_ids.append(cid)
                if not ok_ids:
                    logger.warning(f"[JavOrganizer] TG 机器人测试消息发送失败 (@{username}): {list(self.allowed_chat_ids)}")
                    return False, f"Bot Token 有效 (@{username})，但向 Chat ID 发送测试消息失败，请确认已在 TG 先向机器人发送 /start"
                logger.info(f"[JavOrganizer] TG 机器人测试成功 (@{username})，已发送测试消息至 {ok_ids}")
                return True, f"已向 {len(ok_ids)}/{len(self.allowed_chat_ids)} 个 Chat ID 发送测试消息 (@{username})"
            logger.info(f"[JavOrganizer] TG 机器人 Token 校验成功 (@{username})，未填写 Chat ID 无法主动发测试消息")
            return True, f"Token 有效 (@{username})；请填写 Chat ID 或直接在 TG 给机器人发 /menu 测试"
        except Exception as e:
            logger.warning(f"[JavOrganizer] TG 机器人测试异常: {e}")
            return False, f"连接异常: {e}"

    def send_broadcast(self, text: str) -> int:
        """Send a notification message to all configured allowed_chat_ids."""
        if not self.token or not self.allowed_chat_ids or not str(text or "").strip():
            return 0
        sent = 0
        for cid in list(self.allowed_chat_ids):
            try:
                if self._send_message(cid, text):
                    sent += 1
            except Exception as e:
                logger.debug(f"[JavOrganizer] TG 定时播报发送失败 ({cid}): {e}")
        return sent

    def _watch_and_notify_completion(
        self,
        chat_id: Any,
        mgr: Any,
        watch_dir: str,
        baseline_submitted: int,
        baseline_failed: int,
    ) -> None:
        """Wait for active BatchOfflineManager run to finish and send completion summary to TG."""
        deadline = time.time() + 1800
        # Give worker thread a moment to enter running=True
        time.sleep(1.5)
        while not self._stop_event.is_set() and time.time() < deadline:
            st = mgr.get_status()
            if not st.get("running"):
                sub_delta = max(0, int(st.get("submitted", 0) or 0) - baseline_submitted)
                fail_delta = max(0, int(st.get("failed_count", 0) or 0) - baseline_failed)
                if st.get("status") == "paused" and st.get("paused_reason"):
                    self._send_message(
                        chat_id,
                        f"⏸ 转存/离线任务已暂停\n"
                        f"📝 本次离线: 成功 {sub_delta}，失败 {fail_delta}\n"
                        f"📁 离线路径: {watch_dir}\n"
                        f"⚠️ 原因: {st.get('paused_reason')}",
                    )
                else:
                    self._send_message(
                        chat_id,
                        f"✅ 转存/离线任务完成\n"
                        f"📝 成功离线 {sub_delta} 个，失败 {fail_delta} 个\n"
                        f"📁 离线路径: {watch_dir}",
                    )
                return
            time.sleep(2.5)

    def _send_message(self, chat_id: Any, text: str, with_menu: bool = False) -> bool:
        if not self.token or not chat_id or not text:
            return False
        chunks: list[str] = []
        if len(text) <= 3800:
            chunks = [text]
        else:
            cur = ""
            for ln in text.splitlines():
                add = (ln + "\n") if cur else ln
                if len(cur) + len(add) > 3800:
                    if cur:
                        chunks.append(cur.rstrip("\n"))
                    cur = ln[:3800]
                else:
                    cur = (cur + "\n" + ln) if cur else ln
            if cur:
                chunks.append(cur.rstrip("\n"))
        all_ok = True
        for idx, chunk in enumerate(chunks[:5]):
            payload: Dict[str, Any] = {"chat_id": chat_id, "text": chunk[:4000]}
            if with_menu and idx == len(chunks[:5]) - 1:
                payload["reply_markup"] = {"remove_keyboard": True}
            try:
                resp = self._session.post(
                    f"{self._base_url}/sendMessage",
                    json=payload,
                    proxies=self.proxies,
                    timeout=15,
                )
                data = resp.json() if resp.ok else {}
                if not resp.ok or not data.get("ok"):
                    all_ok = False
                    logger.debug(f"[JavOrganizer] TG 回复消息返回失败: status={resp.status_code} desc={data.get('description', '')}")
            except Exception as e:
                all_ok = False
                logger.debug(f"[JavOrganizer] TG 回复消息失败: {e}")
        return all_ok

    def _download_document(self, file_id: str, filename: str, dest_dir: Path) -> Optional[Path]:
        try:
            r = self._session.get(
                f"{self._base_url}/getFile",
                params={"file_id": file_id},
                proxies=self.proxies,
                timeout=15,
            )
            data = r.json() if r.ok else {}
            file_path = str((data.get("result") or {}).get("file_path") or "").strip()
            if not file_path:
                return None
            dl_url = f"https://api.telegram.org/file/bot{self.token}/{file_path}"
            fr = self._session.get(dl_url, proxies=self.proxies, timeout=60)
            if not fr.ok:
                return None
            safe_name = Path(filename or "links.txt").name
            out = dest_dir / safe_name
            out.write_bytes(fr.content)
            return out
        except Exception as e:
            logger.warning(f"[JavOrganizer] TG 下载附件失败: {e}")
            return None

    def _match_command(self, text: str) -> Optional[str]:
        """If text starts with configured command (supporting /cmd@botname), return remainder."""
        s = str(text or "").strip()
        if not s:
            return None
        first_line, *rest_lines = s.splitlines()
        parts = first_line.strip().split(None, 1)
        head = parts[0].split("@", 1)[0].lower()
        if head != self.command:
            return None
        tail_first = parts[1] if len(parts) > 1 else ""
        combined = "\n".join([x for x in [tail_first, *rest_lines] if x is not None]).strip()
        return combined

    def _handle_message(self, msg: Dict[str, Any]) -> None:
        chat = msg.get("chat") or {}
        chat_id = chat.get("id")
        from_id = (msg.get("from") or {}).get("id")
        if not chat_id:
            return

        if self.allowed_chat_ids:
            if str(chat_id) not in self.allowed_chat_ids and str(from_id or "") not in self.allowed_chat_ids:
                logger.warning(f"[JavOrganizer] TG 机器人拦截未授权消息: chat_id={chat_id}, from_id={from_id}")
                return

        text = str(msg.get("text") or msg.get("caption") or "").strip()
        doc = msg.get("document") or {}
        doc_name = str(doc.get("file_name") or "").lower()
        is_supported_doc = bool(doc.get("file_id")) and (doc_name.endswith(".txt") or doc_name.endswith(".zip"))

        quick_map = {
            "/start": "menu",
            "/menu": "menu",
            "菜单": "menu",
            "/status": "status",
            "离线进度": "status",
            "📊 离线进度": "status",
            "/manual": "manual",
            "手动进度": "manual",
            "📋 手动进度": "manual",
            "/scrape": "scrape",
            "/progress": "scrape",
            "刮削进度": "scrape",
            "🎬 刮削进度": "scrape",
            "/rescrape": "rescrape",
            "/scan": "rescrape",
            "手动刮削": "rescrape",
            "/stopmanual": "stopmanual",
            "停止手动": "stopmanual",
            "取消手动": "stopmanual",
            "/resumemanual": "resumemanual",
            "恢复手动": "resumemanual",
            "继续手动": "resumemanual",
            "🔄 手动刮削": "rescrape",
            "/logs": "logs",
            "/log": "logs",
            "日志": "logs",
            "查看日志": "logs",
            "📜 查看日志": "logs",
            "/version": "version",
            "/ver": "version",
            "版本": "version",
            "版本号": "version",
            "版本信息": "version",
            "🏷 版本信息": "version",
            "/update": "update",
            "更新": "update",
            "检查更新": "update",
            "更新插件": "update",
            "⬆️ 检查更新": "update",
            "/pause": "pause",
            "暂停": "pause",
            "⏸ 暂停离线": "pause",
            "/resume": "resume",
            "继续": "resume",
            "▶️ 继续离线": "resume",
            "/help": "help",
            "❓ 使用帮助": "help",
        }
        first_token = text.split(None, 1)[0].split("@", 1)[0].lower() if text else ""
        mapped_quick = quick_map.get(text) or quick_map.get(first_token)

        arg = self._match_command(text)
        if mapped_quick is not None:
            arg = mapped_quick
        elif arg is None:
            # 支持直接私聊发送磁力/ed2k链接或 .txt/.zip 文件，无需手动敲 /lx
            if is_supported_doc or ("ed2k://" in text.lower() or "magnet:?" in text.lower()):
                arg = text
            else:
                return

        arg_str = (arg or "").strip()
        low_arg = arg_str.lower()

        if low_arg in ("menu", "菜单", "start"):
            self._register_bot_commands()
            self._send_message(
                chat_id,
                f"🤖 115 离线与刮削机器人已就绪！\n"
                f"直接发送磁力/ed2k链接、.txt/.zip 文件，或点击左下角「菜单」选择命令：",
                with_menu=True,
            )
            return

        if low_arg in ("logs", "log", "日志", "查看日志"):
            txt = self._get_logs(100) if self._get_logs else "⚠️ 日志读取接口未就绪。"
            self._send_message(chat_id, txt)
            return

        if low_arg in ("version", "ver", "版本", "版本号", "版本信息"):
            txt = self._get_version_info() if self._get_version_info else "⚠️ 版本查询接口未就绪。"
            self._send_message(chat_id, txt)
            return

        if low_arg in ("update", "更新", "检查更新", "更新插件"):
            if not self._trigger_update:
                self._send_message(chat_id, "⚠️ 更新接口未就绪。")
                return
            self._send_message(chat_id, "🔍 正在检查并更新插件，请稍候…")
            def _run_update_and_reply():
                try:
                    res_txt = self._trigger_update()
                except Exception as exc:
                    res_txt = f"❌ 更新执行异常: {exc}"
                self._send_message(chat_id, res_txt)
            threading.Thread(target=_run_update_and_reply, daemon=True).start()
            return

        if low_arg in ("manual", "手动进度"):
            txt = (
                self._get_manual_progress()
                if self._get_manual_progress
                else (self._get_scrape_progress() if self._get_scrape_progress else "⚠️ 手动整理进度接口未就绪。")
            )
            self._send_message(chat_id, txt)
            return

        if low_arg in ("scrape", "progress", "刮削进度"):
            txt = self._get_scrape_progress() if self._get_scrape_progress else "⚠️ 刮削进度接口未就绪。"
            self._send_message(chat_id, txt)
            return

        if low_arg in ("resumemanual", "恢复手动", "继续手动"):
            txt = self._resume_manual_scrape() if self._resume_manual_scrape else "⚠️ 恢复接口未就绪。"
            self._send_message(chat_id, txt)
            return

        if low_arg in ("stopmanual", "停止手动", "取消手动"):
            txt = self._stop_manual_scrape() if self._stop_manual_scrape else "⚠️ 停止接口未就绪。"
            self._send_message(chat_id, txt)
            return

        if low_arg in ("rescrape", "scan", "手动刮削"):
            if not self._trigger_manual_scrape:
                self._send_message(chat_id, "⚠️ 手动刮削接口未就绪。")
                return
            self._send_message(chat_id, "🔄 已开始执行手动刮削整理，完成后将自动回传结果…")
            def _run_scrape_and_reply():
                try:
                    res_txt = self._trigger_manual_scrape()
                except Exception as exc:
                    res_txt = f"❌ 手动刮削执行异常: {exc}"
                self._send_message(chat_id, res_txt)
            threading.Thread(target=_run_scrape_and_reply, daemon=True).start()
            return

        mgr = self._get_batch_manager() if self._get_batch_manager else None
        if not mgr:
            self._send_message(chat_id, "⚠️ 115 批量离线引擎未就绪，请先在插件中启用并保存。")
            return

        if low_arg in ("help", "帮助", "?"):
            self._send_message(
                chat_id,
                f"📌 直接发送磁力/ed2k链接或 .txt/.zip 文件即可离线；常用功能请使用左下角「菜单」或下方快捷按钮。",
                with_menu=True,
            )
            return

        if low_arg in ("status", "进度", "离线进度"):
            st = mgr.get_status()
            total = int(st.get("total_items", 0) or 0)
            nxt = int(st.get("next_index", 0) or 0)
            status_val = str(st.get("status") or "idle")
            is_active = bool(st.get("running")) or (status_val in ("paused", "paused_reload") and total > 0)
            if not is_active:
                self._send_message(chat_id, "📭 暂无运行中的 115 批量离线任务。")
                return
            pct = round((nxt / total) * 100, 1) if total > 0 else 0.0
            self._send_message(
                chat_id,
                f"📊 115 批量离线进度\n"
                f"状态: {status_val} | 运行中: {'是' if st.get('running') else '否'}\n"
                f"队列进度: {nxt}/{total}（{pct}%，第 {st.get('batches_done', 0)}/{st.get('total_batches', 0)} 批）\n"
                f"已提交: {st.get('submitted', 0)} | 115已有: {st.get('already_in_115', 0)} | 失败: {st.get('failed_count', 0)}"
                + (f"\n暂停原因: {st.get('paused_reason')}" if st.get("paused_reason") else ""),
            )
            return

        if low_arg in ("pause", "暂停"):
            mgr.pause("用户通过 TG 机器人手动暂停")
            self._send_message(chat_id, "⏸ 已暂停当前 115 批量离线任务。")
            return

        if low_arg in ("resume", "继续"):
            opts = self._get_batch_options() if self._get_batch_options else {}
            res = mgr.start(
                batch_size=int(opts.get("batch_size", 85) or 85),
                cooldown=int(opts.get("cooldown_sec", 60) or 60),
                notify=bool(opts.get("notify", True)),
                download_only=bool(opts.get("download_only", False)),
                suffix=str(opts.get("suffix", "") or "").strip(),
                clean_junk=bool(opts.get("clean_junk", True)),
            )
            self._send_message(chat_id, f"▶️ {res.get('message', '已触发继续运行')}")
            return

        # 若未在文本里附带链接但回复了带链接的消息，取被回复消息文本
        reply_text = str((msg.get("reply_to_message") or {}).get("text") or "").strip()
        links_input = arg_str if ("ed2k://" in arg_str.lower() or "magnet:?" in arg_str.lower()) else ""
        if not links_input and reply_text and ("ed2k://" in reply_text.lower() or "magnet:?" in reply_text.lower()):
            links_input = reply_text

        opts = self._get_batch_options() if self._get_batch_options else {}
        ed2k_only = bool(opts.get("ed2k_only", True))
        dedup = bool(opts.get("dedup", True))
        keywords = str(opts.get("keywords", "") or "")
        zip_pwd = arg_str if (is_supported_doc and arg_str and not links_input) else str(opts.get("zip_pwd", "") or "")

        try:
            if is_supported_doc:
                with tempfile.TemporaryDirectory(prefix="javtg_") as tmpdir:
                    saved = self._download_document(doc["file_id"], doc.get("file_name") or "links.txt", Path(tmpdir))
                    if not saved:
                        self._send_message(chat_id, "❌ 下载 TG 附件失败，请检查网络或代理设置。")
                        return
                    imp = mgr.import_and_save_queue(
                        links_text=links_input,
                        file_path=str(saved),
                        zip_password=zip_pwd,
                        ed2k_only=ed2k_only,
                        dedup=dedup,
                        keywords=keywords,
                    )
            elif links_input:
                imp = mgr.import_and_save_queue(
                    links_text=links_input,
                    file_path="",
                    zip_password="",
                    ed2k_only=ed2k_only,
                    dedup=dedup,
                    keywords=keywords,
                )
            else:
                self._send_message(
                    chat_id,
                    f"未检测到有效的 ed2k:// 或 magnet:? 链接。\n"
                    f"用法：{self.command} <链接> 或发送 {self.command} 帮助",
                )
                return
        except Exception as exc:
            self._send_message(chat_id, f"❌ 导入失败: {exc}")
            return

        added_cnt = int(imp.get("net_new", 0) or 0)
        raw_cnt = int(imp.get("raw_count", added_cnt) or added_cnt)
        if added_cnt <= 0:
            self._send_message(
                chat_id,
                f"ℹ️ 共检测到 {raw_cnt} 个链接，包内及已有库去重后新增 0 个，无需重复离线。",
            )
            return

        before_st = mgr.get_status()
        base_sub = int(before_st.get("submitted", 0) or 0)
        base_fail = int(before_st.get("failed_count", 0) or 0)
        watch_dir = self._get_watch_dir() if self._get_watch_dir else "/云下载"
        task_id = uuid.uuid4().hex[:6]

        start_res = mgr.start(
            batch_size=int(opts.get("batch_size", 85) or 85),
            cooldown=int(opts.get("cooldown_sec", 60) or 60),
            notify=bool(opts.get("notify", True)),
            download_only=bool(opts.get("download_only", False)),
            suffix=str(opts.get("suffix", "") or "").strip(),
            clean_junk=bool(opts.get("clean_junk", True)),
        )
        queue_pos = max(1, int(before_st.get("total_items", 0) or 0) - int(before_st.get("next_index", 0) or 0))
        self._send_message(
            chat_id,
            f"⏳ 转存/离线任务已加入队列\n"
            f"🆔 任务ID: {task_id}\n"
            f"📥 离线链接: {raw_cnt} 个（去重后 {added_cnt} 个）\n"
            f"📁 离线路径: {watch_dir}\n"
            f"⏳ 队列位置: {queue_pos}\n"
            f"处理完成后会自动通知你",
        )
        if start_res.get("success") or mgr.get_status().get("running"):
            threading.Thread(
                target=self._watch_and_notify_completion,
                args=(chat_id, mgr, watch_dir, base_sub, base_fail),
                daemon=True,
            ).start()

    def _poll_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                resp = self._session.get(
                    f"{self._base_url}/getUpdates",
                    params={"offset": self._offset, "timeout": 25, "allowed_updates": '["message"]'},
                    proxies=self.proxies,
                    timeout=35,
                )
                if not resp.ok:
                    time.sleep(5)
                    continue
                data = resp.json()
                if not data.get("ok"):
                    time.sleep(5)
                    continue
                for upd in (data.get("result") or []):
                    uid = int(upd.get("update_id", 0) or 0)
                    if uid >= self._offset:
                        self._offset = uid + 1
                    msg = upd.get("message")
                    if isinstance(msg, dict):
                        try:
                            self._handle_message(msg)
                        except Exception as he:
                            logger.warning(f"[JavOrganizer] TG 消息处理异常: {he}")
            except Exception as e:
                if not self._stop_event.is_set():
                    logger.debug(f"[JavOrganizer] TG 轮询异常: {e}")
                    time.sleep(5)
