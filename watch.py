"""Background watcher for T3Agents completion, batch, and approval notifications.

A daemon thread polls ``t3_thread_list`` and pending approvals only while watched
threads need attention. A profile-scoped file lock makes sure at most one process
notifies for a profile. All injected notices are visible English instructions
(never hidden); approval cards use ``ctx.post_card`` and never fall back to
``ctx.inject_message`` when the result is uncertain.
"""
from __future__ import annotations

import asyncio
import os
import threading
import time
from pathlib import Path
from typing import Any

from . import core

BATCH_JOIN_DEBOUNCE_SECONDS = 2.0
IDLE_POLL_SECONDS = 15.0


class _ProfileFileLock:
    """Cross-platform non-blocking exclusive lock (msvcrt on Windows, fcntl elsewhere)."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._fh = None
        self._locked = False

    def acquire(self) -> bool:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fh = open(self.path, "a+b")
        except Exception:
            return False
        try:
            if os.name == "nt":
                import msvcrt

                fh.seek(0, os.SEEK_END)
                if fh.tell() == 0:
                    fh.write(b"\0")
                    fh.flush()
                fh.seek(0)
                try:
                    msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                except OSError:
                    fh.close()
                    return False
            else:
                import fcntl

                try:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                except OSError:
                    fh.close()
                    return False
        except Exception:
            try:
                fh.close()
            except Exception:
                pass
            return False
        self._fh = fh
        self._locked = True
        return True

    def release(self) -> None:
        fh = self._fh
        self._fh = None
        self._locked = False
        if fh is None:
            return
        try:
            if os.name == "nt":
                import msvcrt

                fh.seek(0)
                try:
                    msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
                except OSError:
                    pass
            else:
                import fcntl

                try:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
                except OSError:
                    pass
        finally:
            try:
                fh.close()
            except Exception:
                pass


class T3Watcher:
    """Poll watched T3 threads for completions and pending approvals."""

    def __init__(
        self,
        ctx: Any = None,
        *,
        poll_seconds: float | None = None,
        idle_poll_seconds: float = IDLE_POLL_SECONDS,
        home: str | Path | None = None,
        registry: Any = None,
    ) -> None:
        self._ctx = ctx
        self._home = Path(home) if home else core.hermes_home()
        self._registry = registry
        self._poll_override = float(poll_seconds) if poll_seconds is not None else None
        self._idle_poll = max(1.0, float(idle_poll_seconds))
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._start_lock = threading.Lock()
        self._file_lock = _ProfileFileLock(core.registry_dir(self._home) / "watcher.lock")

    @property
    def is_alive(self) -> bool:
        t = self._thread
        return t is not None and t.is_alive()

    def start(self) -> "T3Watcher":
        with self._start_lock:
            if self.is_alive:
                return self
            self._stop.clear()
            thread = threading.Thread(target=self._run, name="t3agents-watcher", daemon=True)
            self._thread = thread
            thread.start()
        return self

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout)
        self._thread = None
        self._file_lock.release()

    def _poll_seconds(self) -> float:
        if self._poll_override is not None:
            return max(0.1, self._poll_override)
        try:
            settings = core.get_profile_settings(self._home)
            raw = settings.get("watcherPollSeconds", settings.get("watcher_poll_seconds", 4))
            return float(max(1, int(raw)))
        except Exception:
            return 4.0

    def _run(self) -> None:
        if not self._file_lock.acquire():
            return
        token = core.set_profile_home(self._home)
        try:
            while not self._stop.is_set():
                stats: dict[str, Any] = {}
                try:
                    stats = self.poll_once()
                except Exception:
                    stats = {}
                interval = self._poll_seconds()
                if not stats.get("active"):
                    interval = max(interval, self._idle_poll)
                self._stop.wait(interval)
        finally:
            core.reset_profile_home(token)
            self._file_lock.release()

    # ------------------------------------------------------------------
    # Notification helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _route_key(watch: dict[str, Any]) -> str:
        key = str(watch.get("sessionKey") or "").strip()
        if key:
            return key
        sid = str(watch.get("sessionId") or "").strip()
        if not sid:
            return ""
        try:
            return str(core.resolve_route_session_key(sid) or "")
        except Exception:
            return ""

    def _inject(self, text: str, session_key: str) -> bool:
        ctx = self._ctx
        fn = getattr(ctx, "inject_message", None) if ctx is not None else None
        if not callable(fn):
            return False
        try:
            if session_key:
                return bool(fn(text, role="user", session_key=session_key))
            return bool(fn(text, role="user"))
        except Exception:
            return False

    def _post_card(self, card: dict[str, Any], session_key: str) -> dict[str, Any]:
        ctx = self._ctx
        fn = getattr(ctx, "post_card", None) if ctx is not None else None
        if not callable(fn):
            return {"ok": False, "error": "unavailable"}
        try:
            if session_key:
                res = fn(card, session_key=session_key)
            else:
                res = fn(card)
            if isinstance(res, dict):
                return res
            return {"ok": bool(res)}
        except TypeError:
            try:
                res = fn(card)
                return res if isinstance(res, dict) else {"ok": bool(res)}
            except Exception as exc:
                return {"ok": False, "error": str(exc)[:200]}
        except Exception as exc:
            return {"ok": False, "error": str(exc)[:200]}

    def _pending_approvals(self) -> dict[str, list[dict[str, Any]]]:
        try:
            asyncio.get_running_loop()
            on_loop = True
        except RuntimeError:
            on_loop = False
        if not on_loop:
            try:
                return asyncio.run(core.list_pending_approvals_async())
            except Exception:
                return {}
        try:
            return core._run_coro_sync(lambda: core.list_pending_approvals_async(), timeout=15.0) or {}
        except Exception:
            return {}

    # ------------------------------------------------------------------
    # Polling
    # ------------------------------------------------------------------

    def poll_once(self) -> dict[str, Any]:
        """Run one watcher cycle synchronously; returns counters useful for tests."""
        reg = self._registry if self._registry is not None else core.get_registry(self._home)
        try:
            settings = core.get_profile_settings(self._home)
        except Exception:
            settings = {}
        if not settings.get("enabled", True):
            return {"watched": 0, "active": False, "notified": 0, "approvalCards": 0, "progressCards": 0, "notices": 0}
        notify = bool(settings.get("notifyCompletions", settings.get("notify_completions", True)))
        approval_cards = bool(settings.get("approvalChatCards", settings.get("approval_chat_cards", True)))

        watched = reg.list_watched_entries() if hasattr(reg, "list_watched_entries") else {}
        if not watched:
            return {"watched": 0, "active": False, "notified": 0, "approvalCards": 0, "progressCards": 0, "notices": 0}

        # Refresh thread statuses (best effort; no writes to T3).
        try:
            res = core.call_tool_sync(
                "t3_thread_list",
                {"allProjects": True, "includeSubagents": True, "limit": 100},
                timeout=15.0,
            )
            threads = res.get("threads") if isinstance(res, dict) else None
            if isinstance(threads, list):
                reg.sync_from_t3([], [t for t in threads if isinstance(t, dict)])
        except Exception:
            pass
        watched = reg.list_watched_entries() if hasattr(reg, "list_watched_entries") else {}

        try:
            pending_map = self._pending_approvals()
        except Exception:
            pending_map = {}
        if not isinstance(pending_map, dict):
            pending_map = {}

        stats: dict[str, Any] = {
            "watched": len(watched),
            "active": False,
            "notified": 0,
            "approvalCards": 0,
            "progressCards": 0,
            "notices": 0,
        }

        status_by_tid: dict[str, dict[str, Any]] = {}
        for tid, entry in watched.items():
            watch = entry.get("watch") if isinstance(entry.get("watch"), dict) else {}
            status = str(entry.get("status") or "idle").strip()
            try:
                run_count = int(entry.get("runCount") or 0)
            except (TypeError, ValueError):
                run_count = 0
            status_by_tid[tid] = {
                "status": status,
                "runCount": run_count,
                "entry": entry,
                "watch": dict(watch),
            }
            if not core.is_terminal_thread_status(status):
                stats["active"] = True

        # 1) Approval cards for newly seen pending requests (dedupe by requestId).
        for tid, info in list(status_by_tid.items()):
            entry = info["entry"]
            watch = info["watch"]
            approvals = pending_map.get(tid) or []
            if not isinstance(approvals, list) or not approvals:
                continue
            seen = [str(x) for x in (watch.get("approvalSeen") or []) if str(x).strip()]
            changed = False
            alias = str(entry.get("alias") or tid)
            title = str(entry.get("title") or "")
            for approval in approvals:
                if not isinstance(approval, dict):
                    continue
                rid = str(approval.get("requestId") or approval.get("id") or "").strip()
                if not rid or rid in seen:
                    continue
                seen.append(rid)
                changed = True
                kind = str(approval.get("kind") or approval.get("requestKind") or "approval")
                summary = str(
                    approval.get("summary")
                    or approval.get("prompt")
                    or approval.get("command")
                    or approval.get("reason")
                    or ""
                ).strip()
                card = core.build_approval_card_payload(
                    tid, alias, rid, kind=kind, summary=summary, title=title
                )
                delivered = False
                if approval_cards:
                    result = self._post_card(card, self._route_key(watch))
                    delivered = isinstance(result, dict) and bool(result.get("ok"))
                    # Uncertain (certain: False) results never trigger inject_message.
                if delivered:
                    stats["approvalCards"] += 1
                else:
                    reg.record_notice(
                        "approval",
                        tid,
                        alias=alias,
                        title=title,
                        summary=f"{kind}: {summary}"[:300],
                    )
                    stats["notices"] += 1
            if changed:
                reg.update_watch(tid, approvalSeen=seen)
                info["watch"]["approvalSeen"] = seen

        # 2) Group watched threads by batch id.
        batch_members: dict[str, list[str]] = {}
        for tid, info in status_by_tid.items():
            bid = str(info["watch"].get("batchId") or "").strip()
            if bid:
                batch_members.setdefault(bid, []).append(tid)

        # 3) Process newly terminal threads: single completion or batch progress.
        for tid, info in list(status_by_tid.items()):
            entry = info["entry"]
            watch = info["watch"]
            status = info["status"]
            run_count = info["runCount"]
            if not core.is_terminal_thread_status(status):
                continue
            observed = watch.get("lastObserved") if isinstance(watch.get("lastObserved"), dict) else {}
            prev_status = str(observed.get("status") or "")
            notified = int(watch.get("notifiedRunCount") or 0)
            prev_terminal = core.is_terminal_thread_status(prev_status)
            if prev_terminal and run_count <= notified:
                continue
            new_observed = {
                "status": status,
                "runCount": run_count,
                "updatedAt": core._now_iso(),
            }
            alias = str(entry.get("alias") or tid)
            title = str(entry.get("title") or "")
            bid = str(watch.get("batchId") or "").strip()

            if bid:
                members = batch_members.get(bid) or [tid]
                total = len(members)
                done = sum(
                    1 for m in members
                    if m in status_by_tid and core.is_terminal_thread_status(status_by_tid[m]["status"])
                )
                all_terminal = done >= total and total > 0
                if all_terminal:
                    reg.update_watch(
                        tid,
                        lastObserved=new_observed,
                        notifiedRunCount=max(notified, run_count),
                    )
                    batch = reg.get_batch(bid) or {}
                    if batch.get("state") not in ("joining", "notified"):
                        reg.update_batch(
                            bid,
                            state="joining",
                            notifyAfter=time.time() + BATCH_JOIN_DEBOUNCE_SECONDS,
                            done=done,
                            total=total,
                            members=list(members),
                        )
                    for m in members:
                        if m == tid:
                            continue
                        mi = status_by_tid.get(m)
                        if not mi:
                            continue
                        m_obs = mi["watch"].get("lastObserved") if isinstance(mi["watch"].get("lastObserved"), dict) else {}
                        m_notified = int(mi["watch"].get("notifiedRunCount") or 0)
                        if core.is_terminal_thread_status(mi["status"]) and (
                            not core.is_terminal_thread_status(m_obs.get("status") or "")
                            or mi["runCount"] > m_notified
                        ):
                            reg.update_watch(
                                m,
                                lastObserved={
                                    "status": mi["status"],
                                    "runCount": mi["runCount"],
                                    "updatedAt": core._now_iso(),
                                },
                                notifiedRunCount=max(m_notified, mi["runCount"]),
                            )
                            mi["watch"]["lastObserved"] = {
                                "status": mi["status"],
                                "runCount": mi["runCount"],
                                "updatedAt": core._now_iso(),
                            }
                            mi["watch"]["notifiedRunCount"] = max(m_notified, mi["runCount"])
                    continue

                if not notify:
                    reg.update_watch(tid, lastObserved=new_observed, notifiedRunCount=max(notified, run_count))
                    continue
                batch = reg.get_batch(bid) or {}
                progress = batch.get("progress") if isinstance(batch.get("progress"), dict) else {}
                progress_key = f"{status}:{run_count}"
                if progress.get(tid) != progress_key:
                    card = core.build_batch_progress_card_payload(tid, alias, status, bid, done, total)
                    result = self._post_card(card, self._route_key(watch))
                    delivered = isinstance(result, dict) and bool(result.get("ok"))
                    if delivered:
                        stats["progressCards"] += 1
                    elif result.get("certain") is not False:
                        reg.record_notice(
                            "batch_progress",
                            tid,
                            alias=alias,
                            batch_id=bid,
                            title=title,
                            summary=f"{alias} {status} ({done}/{total})",
                        )
                        stats["notices"] += 1
                    progress = dict(progress)
                    progress[tid] = progress_key
                    reg.update_batch(bid, progress=progress, done=done, total=total)
                reg.update_watch(tid, lastObserved=new_observed, notifiedRunCount=max(notified, run_count))
                continue

            # Single sub-agent completion.
            if not notify:
                reg.update_watch(tid, lastObserved=new_observed, notifiedRunCount=max(notified, run_count))
                continue
            text = core.build_completion_notice(alias, tid, status)
            injected = self._inject(text, self._route_key(watch))
            notice = reg.record_notice(
                "completion",
                tid,
                alias=alias,
                title=title,
                summary=f"Sub-agent @t3:{alias} finished with status {status}.",
            )
            if injected:
                reg.ack_notices([notice.get("id")])
                stats["notified"] += 1
            else:
                stats["notices"] += 1
            reg.update_watch(tid, lastObserved=new_observed, notifiedRunCount=max(notified, run_count))

        # 4) Batch completion after all members are terminal (2s debounce).
        now_ts = time.time()
        for bid, members in batch_members.items():
            if not members:
                continue
            batch = reg.get_batch(bid) or {}
            if batch.get("state") == "notified":
                continue
            statuses = [
                str((status_by_tid.get(m) or {}).get("status") or "")
                for m in members
            ]
            if not all(core.is_terminal_thread_status(s) for s in statuses):
                continue
            deadline = batch.get("notifyAfter")
            if not deadline:
                deadline = now_ts + BATCH_JOIN_DEBOUNCE_SECONDS
                reg.update_batch(
                    bid,
                    state="joining",
                    notifyAfter=deadline,
                    done=len(members),
                    total=len(members),
                    members=list(members),
                )
                stats["active"] = True
                continue
            try:
                if now_ts < float(deadline):
                    stats["active"] = True
                    continue
            except (TypeError, ValueError):
                pass
            member_payloads: list[dict[str, Any]] = []
            route_key = ""
            for m in members:
                mi = status_by_tid.get(m) or {}
                entry = mi.get("entry") or {}
                watch = mi.get("watch") or {}
                member_payloads.append({
                    "alias": entry.get("alias") or m,
                    "threadId": m,
                    "status": mi.get("status") or "completed",
                })
                if not route_key:
                    route_key = self._route_key(watch)
            if not notify:
                reg.update_batch(bid, state="notified", notifiedAt=core._now_iso())
                for m in members:
                    mi = status_by_tid.get(m) or {}
                    watch = mi.get("watch") or {}
                    reg.update_watch(
                        m,
                        notifiedRunCount=max(
                            int(watch.get("notifiedRunCount") or 0),
                            int(mi.get("runCount") or 0),
                        ),
                    )
                continue
            text = core.build_completion_notice(
                "", "", "completed", batch_id=bid, batch=True, members=member_payloads
            )
            injected = self._inject(text, route_key)
            notice = reg.record_notice(
                "batch_completion",
                members[0],
                alias=str(member_payloads[0].get("alias") or ""),
                batch_id=bid,
                title=f"Batch {bid}",
                summary=f"{len(members)} sub-agents finished in batch '{bid}'.",
            )
            if injected:
                reg.ack_notices([notice.get("id")])
                stats["notified"] += 1
            else:
                stats["notices"] += 1
            reg.update_batch(
                bid,
                state="notified",
                notifiedAt=core._now_iso(),
                done=len(members),
                total=len(members),
                members=list(members),
            )
            for m in members:
                mi = status_by_tid.get(m) or {}
                watch = mi.get("watch") or {}
                reg.update_watch(
                    m,
                    notifiedRunCount=max(
                        int(watch.get("notifiedRunCount") or 0),
                        int(mi.get("runCount") or 0),
                    ),
                )

        return stats


_WATCHERS: dict[str, T3Watcher] = {}
_WATCHERS_LOCK = threading.Lock()


def _watcher_key(home: str | Path | None = None) -> str:
    target = Path(home) if home else core.hermes_home()
    try:
        return str(target.resolve())
    except Exception:
        return str(target)


def ensure_watcher(ctx: Any = None, *, home: str | Path | None = None) -> T3Watcher | None:
    """Start (or reuse) the profile's watcher daemon thread."""
    key = _watcher_key(home)
    with _WATCHERS_LOCK:
        existing = _WATCHERS.get(key)
        if existing is not None and existing.is_alive:
            return existing
        effective_ctx = ctx if ctx is not None else core._active_plugin_ctx()
        watcher = T3Watcher(effective_ctx, home=home or core.hermes_home())
        _WATCHERS[key] = watcher
        watcher.start()
        return watcher


def stop_watcher(home: str | Path | None = None) -> None:
    """Stop the profile watcher (or all watchers when no home is given)."""
    with _WATCHERS_LOCK:
        if home is not None:
            keys = [_watcher_key(home)]
        else:
            keys = list(_WATCHERS.keys())
        watchers = [_WATCHERS.pop(k) for k in keys if k in _WATCHERS]
    for watcher in watchers:
        try:
            watcher.stop()
        except Exception:
            pass


def watcher_running(home: str | Path | None = None) -> bool:
    key = _watcher_key(home)
    watcher = _WATCHERS.get(key)
    return bool(watcher is not None and watcher.is_alive)
