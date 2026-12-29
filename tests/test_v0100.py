"""T3Agents v0.10.0 unit tests (stdlib unittest; temporary profiles only)."""
from __future__ import annotations

import asyncio
import json
import os
import re
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

_PLUGIN_DIR = Path(__file__).resolve().parent.parent
_PLUGINS_DIR = _PLUGIN_DIR.parent
if str(_PLUGINS_DIR) not in sys.path:
    sys.path.insert(0, str(_PLUGINS_DIR))
if str(_PLUGIN_DIR) not in sys.path:
    sys.path.insert(0, str(_PLUGIN_DIR))

import t3agents  # noqa: E402
import t3agents.core as core  # noqa: E402
import t3agents.watch as watch_module  # noqa: E402


def _provider(pid="pi", models=None, runtime_modes=None, ready=True):
    return {
        "providerInstanceId": pid,
        "instanceId": pid,
        "driverKind": pid,
        "displayName": pid.upper(),
        "ready": ready,
        "constraints": [] if ready else ["needs sign in"],
        "models": models if models is not None else [
            {"id": "magpie/group/deepseek-v4.1-flash", "label": "Flash", "options": [
                {"id": "thinking", "values": ["off", "low", "medium", "high"], "default": "medium"}
            ]}
        ],
        "runtimeModes": runtime_modes if runtime_modes is not None else ["approval-required", "auto-accept-edits", "full-access"],
    }


class ProfileIsolationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.home_a = self.root / "profiles" / "agentA"
        self.home_b = self.root / "profiles" / "agentB"
        self.home_default = self.root / "default"
        for h in (self.home_a, self.home_b, self.home_default):
            h.mkdir(parents=True, exist_ok=True)
        self.tokens = []

    def tearDown(self):
        for tok in reversed(self.tokens):
            core.reset_profile_home(tok)
        self.tmp.cleanup()

    def _bind(self, home):
        return self.tokens.append(core.set_profile_home(home))

    def test_profile_paths_and_registry_buckets(self):
        self.assertNotEqual(core.registry_file(self.home_a), core.registry_file(self.home_b))
        self.assertNotEqual(core.auto_token_file(self.home_a), core.auto_token_file(self.home_b))
        reg_a = core.get_registry(self.home_a)
        reg_b = core.get_registry(self.home_b)
        reg_a.upsert_thread("thread-a", alias="fix-a", title="Fix A")
        reg_b.upsert_thread("thread-b", alias="fix-b", title="Fix B")
        self.assertIsNotNone(reg_a.resolve("fix-a"))
        self.assertIsNone(reg_a.resolve("fix-b"))
        self.assertIsNotNone(reg_b.resolve("fix-b"))
        self.assertIsNone(reg_b.resolve("fix-a"))

    def test_dynamic_home_uses_context(self):
        tok = core.set_profile_home(self.home_a)
        try:
            self.assertEqual(core.hermes_home().resolve(), self.home_a.resolve())
            self.assertEqual(core.registry_dir().resolve(), (self.home_a / "plugin-data" / "t3agents").resolve())
        finally:
            core.reset_profile_home(tok)

    def test_registry_v1_migration(self):
        path = core.registry_file(self.home_a)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"version": 1, "settings": {"ttlDays": 7}, "threads": {
            "t1": {"alias": "old", "threadId": "t1", "title": "Old", "hermesSessions": []}
        }}), encoding="utf-8")
        reg = core.get_registry(self.home_a)
        entry = reg.resolve("old")
        self.assertIsNotNone(entry)
        self.assertEqual(entry["alias"], "old")
        reg.touch("t1", "session-1")
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(data["version"], 3)
        self.assertEqual(data["threads"]["t1"]["hermesSessions"], ["session-1"])

    def test_auto_token_labels_isolated_and_revocation_only_current(self):
        tok = core.set_profile_home(self.home_a)
        self.tokens.append(tok)
        label_a = core._auto_token_label(self.home_a)
        label_b = core._auto_token_label(self.home_b)
        self.assertNotEqual(label_a, label_b)
        sessions = [
            {"method": "bearer-access-token", "sessionId": "sa", "client": {"label": label_a}},
            {"method": "bearer-access-token", "sessionId": "sb", "client": {"label": label_b}},
        ]
        calls = []

        def fake_run(args, timeout=10.0):
            calls.append(list(args))
            class P:
                returncode = 0
                stdout = json.dumps(sessions)
                stderr = ""
            return P()

        with mock.patch.object(core, "_run_t3_cli", side_effect=fake_run):
            revoked = core._revoke_stale_auto_tokens()
        self.assertEqual(revoked, 1)
        self.assertTrue(any("sa" in c for c in calls))
        self.assertFalse(any("sb" in c for c in calls))

    def test_secret_token_priority_and_no_legacy_mcp_file_read(self):
        tok = core.set_profile_home(self.home_a)
        self.tokens.append(tok)
        legacy_dir = self.home_a / ("mcp-" + "tokens")
        legacy_dir.mkdir(parents=True, exist_ok=True)
        (legacy_dir / ("T3-code-" + "cli.json")).write_text("not-json-at-all", encoding="utf-8")
        with mock.patch.object(core, "find_t3_cli", return_value=None), \
             mock.patch.object(core, "_read_secret_token", return_value=None):
            with self.assertRaises(core.T3LocalError) as ctx:
                core.ensure_token()
            self.assertEqual(ctx.exception.status_code, 401)
            status = core.token_status()
            self.assertFalse(status["ok"])
            self.assertIsNone(status["source"])
        fake_secret = "unit-test-bearer"
        with mock.patch.object(core, "_read_secret_token", return_value=fake_secret), \
             mock.patch.object(core, "find_t3_cli", return_value=None):
            result = core.ensure_token()
            self.assertEqual(result["source"], "secret")
            self.assertEqual(result["access_token"], fake_secret)

    def test_auto_issue_writes_profile_token_file(self):
        tok = core.set_profile_home(self.home_a)
        self.tokens.append(tok)
        issued_capture = {}

        def fake_run(args, timeout=10.0):
            issued_capture["args"] = list(args)
            class P:
                returncode = 0 if "list" not in args else 0
                stderr = ""
                stdout = json.dumps({"token": "auto-token-123", "expiresAt": "2099-01-01T00:00:00Z"})
                if args[:3] == ["auth", "session", "list"]:
                    stdout = "[]"
            return P()

        with mock.patch.object(core, "find_t3_cli", return_value="t3"), \
             mock.patch.object(core, "_read_secret_token", return_value=None), \
             mock.patch.object(core, "_run_t3_cli", side_effect=fake_run):
            result = core.ensure_token()
        self.assertEqual(result["source"], "auto")
        self.assertTrue(any("--label" in str(a) for a in issued_capture["args"]))
        self.assertTrue(core.auto_token_file(self.home_a).exists())
        self.assertIn(label_a := core._auto_token_label(self.home_a), issued_capture["args"])


class LoopbackAndEndpointTests(unittest.TestCase):
    def test_validate_loopback_url(self):
        allowed = [
            "http://127.0.0.1:3773/mcp",
            "http://localhost:8080",
            "http://[::1]:4000/mcp",
            "http://127.0.0.2:3773",
        ]
        for url in allowed:
            with self.subTest(url=url):
                self.assertTrue(core.validate_loopback_url(url, name="TEST"))
        rejected = [
            "http://0.0.0.0:3773",
            "http://10.0.0.5:3773",
            "https://example.com",
            "http://localhost.evil.com",
            "http://127.0.0.1@evil.com",
            "file:///C:/x",
            "javascript:alert(1)",
            "http://127.0.0.1:99999",
            "http://127.0.0.1:3773/mcp?x=1",
        ]
        for url in rejected:
            with self.subTest(url=url):
                with self.assertRaises(core.T3LocalError) as ctx:
                    core.validate_loopback_url(url, name="TEST")
                self.assertEqual(ctx.exception.code, "invalid_endpoint")

    def test_invalid_env_surfaces_configuration_error(self):
        with mock.patch.dict(os.environ, {"T3AGENTS_MCP_URL": "http://10.0.0.5:3773/mcp"}, clear=False):
            cfg = core.endpoint_config()
            self.assertIn("mcp", cfg["errors"])
            self.assertTrue(cfg["configurationError"])
            with self.assertRaises(core.T3LocalError) as ctx:
                core.mcp_url()
            self.assertEqual(ctx.exception.code, "invalid_endpoint")

    def test_browser_open_rejects_non_loopback_target(self):
        with mock.patch.object(core, "get_browser_pairing_status", return_value={"t3CliFound": True, "status": "active"}):
            with self.assertRaises(core.T3LocalError) as ctx:
                core.prepare_browser_open("http://evil.example/phish", False)
            self.assertEqual(ctx.exception.code, "invalid_endpoint")


class RuntimeModeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name) / "profiles" / "agentC"
        self.home.mkdir(parents=True)
        self.tokens = [core.set_profile_home(self.home)]

    def tearDown(self):
        for tok in reversed(self.tokens):
            core.reset_profile_home(tok)
        self.tmp.cleanup()

    def test_default_approval_required_and_free_selection(self):
        self.assertEqual(core.DEFAULT_RUNTIME_MODE, "approval-required")
        providers = core.format_providers({"providers": [_provider()]})
        sel = core.resolve_dispatch_selection(providers)
        self.assertEqual(sel["runtimeMode"], "approval-required")
        self.assertFalse(sel["elevated"])
        self.assertFalse(sel["requiresElevatedOptIn"])
        # full-access can be selected explicitly (gated by the host pre_tool_call hook)
        sel2 = core.resolve_dispatch_selection(providers, runtime_mode="full-access")
        self.assertEqual(sel2["runtimeMode"], "full-access")
        self.assertTrue(sel2["runtimeModeExplicit"])
        self.assertTrue(sel2["elevated"])
        sel3 = core.resolve_dispatch_selection(providers, runtime_mode="approval-required")
        self.assertEqual(sel3["runtimeMode"], "approval-required")
        self.assertFalse(sel3["elevated"])
        # compatibility signature: passing False for old gates no longer blocks
        sel4 = core.resolve_dispatch_selection(
            providers,
            runtime_mode="full-access",
            allow_elevated=False,
            confirm_full_access=False,
        )
        self.assertEqual(sel4["runtimeMode"], "full-access")
        # profile default controls implicit selection
        sel5 = core.resolve_dispatch_selection(providers, default_runtime_mode="approval-required")
        self.assertEqual(sel5["runtimeMode"], "approval-required")
        sel6 = core.resolve_dispatch_selection(providers, default_runtime_mode="auto-accept-edits")
        self.assertEqual(sel6["runtimeMode"], "auto-accept-edits")
        # unsupported explicit mode falls back with a notice instead of 403
        sel7 = core.resolve_dispatch_selection(providers, runtime_mode="bogus-mode")
        self.assertEqual(sel7["runtimeMode"], "approval-required")
        self.assertTrue(any(n.get("code") == "runtime_mode_fallback" for n in sel7.get("fallbackNotices") or []))

    def test_only_elevated_provider_uses_full_access_default(self):
        p = core.format_providers({"providers": [_provider(runtime_modes=["full-access"])]})
        sel = core.resolve_dispatch_selection(p)
        self.assertEqual(sel["runtimeMode"], "full-access")
        self.assertTrue(sel["elevated"])
        self.assertFalse(sel["requiresElevatedOptIn"])

    def test_profile_settings_and_configurable_default(self):
        self.assertTrue(core.is_profile_enabled())
        self.assertEqual(core.get_profile_settings()["defaultRuntimeMode"], "approval-required")
        core.update_profile_settings(enabled=False)
        self.assertFalse(core.is_profile_enabled())
        core.update_profile_settings(enabled=True, defaultRuntimeMode="approval-required")
        self.assertEqual(core.get_profile_settings()["defaultRuntimeMode"], "approval-required")
        core.update_profile_settings(defaultRuntimeMode="auto-accept-edits")
        self.assertEqual(core.get_profile_settings()["defaultRuntimeMode"], "auto-accept-edits")
        core.update_profile_settings(defaultRuntimeMode="full-access")
        self.assertEqual(core.get_profile_settings()["defaultRuntimeMode"], "full-access")
        # legacy allowFullAccess compatibility field no longer gates full-access
        core.update_profile_settings(allowFullAccess=False)
        providers = core.format_providers({"providers": [_provider()]})
        sel = core.resolve_dispatch_selection(providers, runtime_mode="full-access")
        self.assertEqual(sel["runtimeMode"], "full-access")
        with self.assertRaises(core.T3LocalError):
            core.update_profile_settings(defaultRuntimeMode="bogus-mode")

    def test_profile_settings_merge_plugin_config(self):
        path = core.profile_file(self.home)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({
            "schemaVersion": 2,
            "enabled": True,
            "defaultRuntimeMode": "approval-required",
        }), encoding="utf-8")

        class FakeCtx:
            def __init__(self, values):
                self.values = values

            def get_config(self, key, default=None):
                return self.values.get(key, default)

        prev = core._active_plugin_ctx()
        core.set_plugin_context(FakeCtx({"enabled": False, "default_runtime_mode": "auto-accept-edits"}))
        try:
            settings = core.get_profile_settings(self.home)
            self.assertFalse(settings["enabled"])
            self.assertEqual(settings["defaultRuntimeMode"], "auto-accept-edits")
        finally:
            core.set_plugin_context(prev)
        settings = core.get_profile_settings(self.home)
        self.assertTrue(settings["enabled"])
        self.assertEqual(settings["defaultRuntimeMode"], "approval-required")

    def test_legacy_profile_json_value_is_preserved(self):
        path = core.profile_file(self.home)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({
            "enabled": True,
            "allowFullAccess": False,
            "defaultRuntimeMode": "approval-required",
        }), encoding="utf-8")
        settings = core.get_profile_settings(self.home)
        self.assertEqual(settings["defaultRuntimeMode"], "approval-required")


class SettingsWriteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name) / "profiles" / "agentD"
        self.home.mkdir(parents=True)
        self.tokens = [core.set_profile_home(self.home)]
        self.settings_path = Path(self.tmp.name) / "settings.json"
        self.settings_path.write_text(json.dumps({
            "providerInstances": {"codex": {"driver": "codex", "enabled": False}}
        }, indent=2), encoding="utf-8")
        self.orig_settings = self.settings_path.read_bytes()

    def tearDown(self):
        for tok in reversed(self.tokens):
            core.reset_profile_home(tok)
        self.tmp.cleanup()

    def test_scan_never_writes_settings(self):
        detected = {
            "pi": {"driver": "pi", "installed": True, "binaryPath": "/x/pi"},
            "codex": {"driver": "codex", "installed": True, "binaryPath": "/x/codex"},
        }
        with mock.patch.object(core, "scan_installed_clis", return_value=detected), \
             mock.patch.object(core, "t3_settings_file", return_value=self.settings_path):
            scan = core.discover_and_sync_local_clis(auto_enable=False, force=True)
            self.assertEqual(self.settings_path.read_bytes(), self.orig_settings)
            self.assertEqual(sorted(scan["pendingEnable"]), ["pi"])
            self.assertTrue(scan["wouldUpdateSettings"])
            scan2 = core.discover_and_sync_local_clis(auto_enable=True, force=True)
            self.assertEqual(self.settings_path.read_bytes(), self.orig_settings)
            self.assertEqual(sorted(scan2["pendingEnable"]), ["pi"])
            with self.assertRaises(core.T3LocalError) as ctx:
                core.apply_detected_clis(self.settings_path, ["pi"], confirm=False, detected=detected)
            self.assertEqual(ctx.exception.code, "confirm_required")
            applied = core.apply_detected_clis(self.settings_path, ["pi"], confirm=True, detected=detected)
            self.assertEqual(applied["newlyEnabled"], ["pi"])
            data = json.loads(self.settings_path.read_text(encoding="utf-8"))
            self.assertEqual(data["providerInstances"]["pi"]["enabled"], True)
            self.assertEqual(data["providerInstances"]["codex"]["enabled"], False)

            applied_all = core.apply_detected_clis(
                self.settings_path, ["pi", "codex"], confirm=True, detected=detected, enable_disabled=True
            )
            self.assertEqual(applied_all["newlyEnabled"], ["codex"])
            data2 = json.loads(self.settings_path.read_text(encoding="utf-8"))
            self.assertEqual(data2["providerInstances"]["codex"]["enabled"], True)

    def test_wait_for_t3_mcp_ready_retries_starting_503(self):
        calls = {"n": 0}
        def fake_call(tool, args, timeout=8.0):
            calls["n"] += 1
            if calls["n"] < 3:
                raise core.T3LocalError(502, 'Local T3 HTTP 503: {"status":"starting","migration":null}', code="t3_http_error")
            return {"providers": []}
        with mock.patch.object(core, "call_tool_sync", side_effect=fake_call), \
             mock.patch.object(core.time, "sleep", return_value=None):
            res = core._wait_for_t3_mcp_ready(timeout_s=5.0)
            self.assertEqual(res, {"providers": []})
            self.assertEqual(calls["n"], 3)


class AliasAndResolutionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name) / "profiles" / "agentE"
        self.home.mkdir(parents=True)
        self.tokens = [core.set_profile_home(self.home)]

    def tearDown(self):
        for tok in reversed(self.tokens):
            core.reset_profile_home(tok)
        self.tmp.cleanup()

    def test_suggest_task_alias_cases(self):
        a = core.suggest_task_alias("帮我排查登录测试报错")
        self.assertNotEqual(a, "")
        self.assertNotEqual(a, "pi-1")
        self.assertLessEqual(len(a), 16)
        self.assertTrue(any(tok in a for tok in ("login", "fix", "test", "debug")))
        b = core.suggest_task_alias("Refactor plugin config sync")
        self.assertTrue(b.startswith("refactor") or b.startswith("plugin") or b.startswith("config"))
        self.assertLessEqual(len(b), 16)
        c = core.suggest_task_alias("做一下这个")
        self.assertEqual(c, "")
        d = core.suggest_task_alias("@t3-cc 用 sonnet 模型修复登录")
        self.assertNotIn("cc", d.split("-"))
        self.assertNotIn("sonnet", d)
        self.assertIn("login", d)

    def test_normalize_target(self):
        cases = {
            "`@t3:fix-login`": "fix-login",
            "@t3:@t3:fix-login": "fix-login",
            "@t3-fix-login": "fix-login",
            "@t3:Fix-Login.,": "Fix-Login",
            "：fix-login": "fix-login",
            "@t3:fix-login，": "fix-login",
            "alternate": "alternate",
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(core.normalize_target(raw), expected)
        self.assertEqual(core.normalize_target("@t3:fix-login。"), "fix-login")

    def test_race_sync_fallback_then_upsert_upgrades_alias(self):
        reg = core.get_registry()
        reg.sync_from_t3([], [{"threadId": "tid-1", "title": "Local Subagent", "status": "running"}])
        entry = reg.resolve("tid-1")
        self.assertEqual(entry["aliasSource"], "fallback")
        old_alias = entry["alias"]
        updated = reg.upsert_thread("tid-1", message="修复登录测试", title="修复登录测试")
        self.assertNotEqual(updated["alias"], old_alias)
        self.assertNotIn("pi-1", updated["alias"])
        self.assertTrue(any(h["alias"] == old_alias for h in updated["aliasHistory"]))
        self.assertIsNotNone(reg.resolve(old_alias))

    def test_resolve_history_prefix_title_archived_and_candidates(self):
        reg = core.get_registry()
        reg.upsert_thread("t-a", alias="fix-login", title="Login fix")
        reg.bind_session("t-a", "sid", new_alias="auth-login")
        self.assertEqual(reg.resolve("fix-login")["threadId"], "t-a")
        self.assertEqual(reg.resolve("fix-login")["matchedBy"], "alias_history")
        self.assertEqual(reg.resolve("auth")["threadId"], "t-a")
        reg.upsert_thread("t-b", alias="fix-signup", title="Signup fix")
        reg.upsert_thread("t-c", alias="other", title="Other")
        reg.upsert_thread("t-d", alias="fix-token", title="Token fix")
        reg.mark_archived(["t-c"], True)
        self.assertEqual(reg.resolve("other")["threadId"], "t-c")
        details = reg.resolve_detailed("fix-")
        self.assertEqual(details["reason"], "ambiguous_alias")
        self.assertTrue(len(details["candidates"]) >= 2)

    def test_sync_archived_bidirectional(self):
        reg = core.get_registry()
        reg.sync_from_t3([], [{"threadId": "t-x", "title": "Task X", "archived": True}])
        self.assertTrue(reg.resolve("t-x")["archived"])
        reg.sync_from_t3([], [{"threadId": "t-x", "title": "Task X"}])
        self.assertTrue(reg.resolve("t-x")["archived"])
        reg.sync_from_t3([], [{"threadId": "t-x", "title": "Task X", "archived": False}])
        self.assertFalse(reg.resolve("t-x")["archived"])


class SessionAndClassificationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name) / "profiles" / "agentF"
        self.home.mkdir(parents=True)
        self.tokens = [core.set_profile_home(self.home)]
        db = self.home / "state.db"
        con = sqlite3.connect(db)
        con.execute("CREATE TABLE sessions (id TEXT, session_key TEXT, chat_id TEXT, project_id TEXT, cwd TEXT)")
        con.execute("INSERT INTO sessions VALUES ('stored-1','key-1','chat-1','proj-1','C:/proj')")
        con.commit()
        con.close()

    def tearDown(self):
        for tok in reversed(self.tokens):
            core.reset_profile_home(tok)
        self.tmp.cleanup()

    def test_current_session_ids_and_aliases(self):
        import types
        fake_mod = types.ModuleType("gateway.session_context")
        env = {
            "HERMES_SESSION_PLATFORM": "",
            "HERMES_SESSION_ID": "sid-tool",
            "HERMES_SESSION_KEY": "key-1",
            "HERMES_SESSION_CHAT_ID": "chat-1",
            "HERMES_UI_SESSION_ID": "ui-1",
        }
        fake_mod.get_session_env = lambda key, default="": env.get(key, default)
        fake_pkg = types.ModuleType("gateway")
        fake_pkg.session_context = fake_mod
        with mock.patch.dict(sys.modules, {"gateway": fake_pkg, "gateway.session_context": fake_mod}):
            info = core.current_hermes_session_ids()
            self.assertEqual(info["primary"], "sid-tool")
            self.assertIn("key-1", info["ids"])
            self.assertIn("chat-1", info["ids"])
            ids = core.resolve_session_aliases(self.home, info["ids"])
            self.assertIn("stored-1", ids)

    def test_classification_counts_and_bind_alias_intersection(self):
        reg = core.get_registry()
        now = core._now_iso()
        old = "2020-01-01T00:00:00+00:00"
        data = {"version": 2, "settings": {"ttlDays": 7}, "threads": {
            "cur": {"alias": "cur", "threadId": "cur", "workspaceRoot": "C:/proj/sub", "hermesSessions": ["stored-1"], "lastActiveAt": now},
            "proj": {"alias": "proj", "threadId": "proj", "workspaceRoot": "C:/proj", "hermesSessions": [], "createdByHermes": True, "lastActiveAt": now},
            "other": {"alias": "other", "threadId": "other", "workspaceRoot": "D:/elsewhere", "hermesSessions": [], "createdByHermes": True, "lastActiveAt": now},
            "exp-bound": {"alias": "exp-bound", "threadId": "exp-bound", "workspaceRoot": "C:/proj", "hermesSessions": ["stored-1"], "lastActiveAt": old},
            "exp-proj": {"alias": "exp-proj", "threadId": "exp-proj", "workspaceRoot": "C:/proj", "hermesSessions": [], "createdByHermes": True, "lastActiveAt": old},
            "arch": {"alias": "arch", "threadId": "arch", "workspaceRoot": "C:/proj", "archived": True, "hermesSessions": [], "createdByHermes": True, "lastActiveAt": now},
            "child": {"alias": "child", "threadId": "thread:delegated-task:1", "parentThreadId": "cur", "lastActiveAt": now},
            "scratch": {"alias": "scratch", "threadId": "scratch", "workspaceRoot": "C:/proj/.t3/scratch", "hermesSessions": [], "createdByHermes": True, "lastActiveAt": now},
        }}
        reg._path.parent.mkdir(parents=True, exist_ok=True)
        reg._path.write_text(json.dumps(data), encoding="utf-8")
        res = reg.list_entries(hermes_session_ids=["stored-1"], cwd="C:/proj", ttl_days=7, include_archived=False)
        counts = res["counts"]
        self.assertEqual(counts["current"], 1)
        self.assertEqual(counts["project"], 1)
        self.assertEqual(counts["other"], 2)  # other + scratch
        self.assertEqual(counts["all"], counts["current"] + counts["project"] + counts["other"])
        self.assertEqual(counts["expired"], 2)
        self.assertEqual(counts["archived"], 1)
        self.assertEqual(counts["children"], 1)
        cats = {x["threadId"]: x["category"] for x in res["items"]}
        self.assertEqual(cats["cur"], "current")
        self.assertEqual(cats["proj"], "project")
        self.assertEqual(cats["other"], "other")
        self.assertEqual(cats["exp-bound"], "expired")
        self.assertEqual(cats["exp-proj"], "expired")
        self.assertNotIn("arch", cats)
        self.assertNotIn("child", cats)
        # binding multiple IDs uses intersection
        reg.bind_session("proj", ["stored-1", "key-1"], bind=True)
        self.assertTrue(reg.resolve("proj")["hermesSessions"][0] == "stored-1")


class ReaderAndPaginationTests(unittest.TestCase):
    def test_before_position_and_pagination(self):
        calls = []

        def fake_call(name, args=None, timeout=60.0):
            calls.append((name, dict(args or {})))
            return {
                "activity": [{"id": f"a{i}", "kind": "assistant_message", "role": "assistant", "text": f"t{i}", "position": i} for i in range(100)],
                "pagination": {"hasMoreOlder": True, "nextBeforePosition": 42},
            }

        with mock.patch.object(core, "call_tool_sync", side_effect=fake_call):
            result = core.read_thread_activity("tid", before_position=100, limit=100)
        self.assertEqual(calls[0][1]["beforePosition"], 100)
        self.assertEqual(result["pagination"]["hasMoreOlder"], True)
        self.assertEqual(result["pagination"]["nextBeforePosition"], 42)
        self.assertEqual(len(result["entries"]), 100)

    def test_truncated_item_chunk_assembly(self):
        full = "x" * 50000
        calls = []

        def fake_call(name, args=None, timeout=60.0):
            args = dict(args or {})
            calls.append(args)
            if args.get("item_id"):
                offset = int(args.get("text_offset") or 0)
                piece = full[offset:offset + 20000]
                return {"items": [{"id": "big", "kind": "assistant_message", "role": "assistant", "text": piece, "truncated": len(piece) >= 20000}]}
            return {"items": [{"id": "big", "kind": "assistant_message", "role": "assistant", "text": full[:20000], "truncated": True}]}

        with mock.patch.object(core, "call_tool_sync", side_effect=fake_call):
            result = core.read_thread_activity("tid", limit=100, max_chars_per_item=20000)
        entries = result["entries"]
        self.assertTrue(entries)
        self.assertEqual(len(entries[0]["text"]), 50000)
        self.assertEqual(len(calls), 3)
        self.assertEqual([c.get("text_offset") for c in calls[1:]], [20000, 40000])
        self.assertEqual(result["pagination"]["truncatedItemIds"], ["big"])

    def test_limit_clamp_and_merge(self):
        def fake_call(name, args=None, timeout=60.0):
            return {"items": [{"id": "a", "kind": "assistant_message", "role": "assistant", "text": "x"}]}
        with mock.patch.object(core, "call_tool_sync", side_effect=fake_call):
            result = core.read_thread_activity("tid", limit=101)
        self.assertEqual(result["limitApplied"], 100)
        self.assertTrue(result["warnings"])
        merged = core.merge_activity_entries(
            [{"id": "a", "position": 2, "text": "old"}, {"id": "b", "position": 1, "text": "b"}],
            [{"id": "a", "position": 2, "text": "new"}, {"id": "c", "position": 3, "text": "c"}],
        )
        self.assertEqual([x["id"] for x in merged], ["b", "a", "c"])
        self.assertEqual(merged[1]["text"], "new")


class VersionAndMetadataTests(unittest.TestCase):
    def test_version_and_disclosure_consistency(self):
        self.assertEqual(t3agents.version, "0.10.0")
        root = Path(__file__).resolve().parent.parent
        for rel in ("README.md", "plugin.yaml", "dashboard/manifest.json", "skills/guide/SKILL.md"):
            text = (root / rel).read_text(encoding="utf-8")
            self.assertIn("0.10.0", text, rel)
            self.assertNotIn("0.9.3", text, rel)
        plugin_yaml = (root / "plugin.yaml").read_text(encoding="utf-8")
        self.assertIn("type: string", plugin_yaml)
        self.assertNotIn("type: enum", plugin_yaml)
        self.assertIn("default: approval-required", plugin_yaml)
        self.assertNotIn("allow_full_access:", plugin_yaml)
        readme = (root / "README.md").read_text(encoding="utf-8")
        self.assertIn("loopback", readme.lower())
        self.assertNotIn("legacy_mcp", readme)
        self.assertIn("default_runtime_mode", readme)
        skill = (root / "skills/guide/SKILL.md").read_text(encoding="utf-8")
        self.assertIn("default_runtime_mode", skill)

    def test_privacy_and_banned_strings(self):
        root = Path(__file__).resolve().parent.parent
        shipped = (
            "core.py", "__init__.py", "dashboard/plugin_api.py", "desktop/plugin.js",
            "plugin.yaml", "README.md", "dashboard/manifest.json", "skills/guide/SKILL.md",
        )
        banned = re.compile(
            r"mcp-tokens|T3-code-cli\.json|legacy_mcp|dangerouslySetInnerHTML|react-dom|window\.hermesDesktop"
        )
        for rel in shipped:
            text = (root / rel).read_text(encoding="utf-8")
            self.assertNotIn("C:\\Users\\", text, rel)
            self.assertNotIn("{{PERSON_", text, rel)
            self.assertNotIn("t3local", text, rel)
            self.assertIsNone(banned.search(text), rel)
        js = (root / "desktop/plugin.js").read_text(encoding="utf-8")
        zh_start = js.index("const ZH_MESSAGES = {")
        zh_end = js.index("const STATUS_COLORS = {")
        outside = js[:zh_start] + js[zh_end:]
        self.assertIsNone(re.search(r"[\u4e00-\u9fff]", outside), "CJK outside ZH_MESSAGES")

    def test_hermes_project_or_session_grouping(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "profiles" / "agentG"
            home.mkdir(parents=True)
            pdb = home / "projects.db"
            con = sqlite3.connect(pdb)
            con.execute("CREATE TABLE projects (id TEXT, name TEXT, primary_path TEXT, archived INTEGER)")
            con.execute("CREATE TABLE project_folders (project_id TEXT, path TEXT, is_primary INTEGER, added_at REAL)")
            con.execute("INSERT INTO projects VALUES ('p-alpha', 'Alpha App', 'D:/work/alpha', 0)")
            con.execute("INSERT INTO project_folders VALUES ('p-alpha', 'D:/work/alpha', 1, 1.0)")
            con.commit()
            con.close()

            sdb = home / "state.db"
            con = sqlite3.connect(sdb)
            con.execute("CREATE TABLE sessions (id TEXT, session_key TEXT, chat_id TEXT, title TEXT, project_id TEXT, cwd TEXT, last_activity_at REAL, started_at REAL)")
            con.execute("INSERT INTO sessions VALUES ('s-proj', 'k-proj', 'c-proj', 'Alpha Chat', 'p-alpha', 'D:/work/alpha', 100.0, 90.0)")
            con.execute("INSERT INTO sessions VALUES ('s-solo', 'k-solo', 'c-solo', 'Solo Debug Chat', NULL, 'D:/random/dir', 200.0, 190.0)")
            con.commit()
            con.close()

            ctx = core.resolve_hermes_grouping_context(session_ids={"s-proj", "s-solo"}, home=home)
            g_proj_by_sid = core.assign_thread_group({"hermesSessions": ["s-proj"], "workspaceRoot": "D:/other"}, ctx)
            self.assertEqual(g_proj_by_sid["agentGroupLabel"], "agentG")
            self.assertEqual(g_proj_by_sid["projectGroupLabel"], "Alpha App")
            self.assertEqual(g_proj_by_sid["hermesProjectPath"], "D:/work/alpha")
            self.assertEqual(g_proj_by_sid["sessionGroupLabel"], "Alpha Chat")
            self.assertEqual(g_proj_by_sid["groupKind"], "project")

            g_proj_by_ws = core.assign_thread_group({"hermesSessions": [], "workspaceRoot": "D:/work/alpha/sub"}, ctx)
            self.assertEqual(g_proj_by_ws["projectGroupLabel"], "Alpha App")
            self.assertEqual(g_proj_by_ws["groupKind"], "project")

            g_sess = core.assign_thread_group({"hermesSessions": ["s-solo"], "workspaceRoot": "D:/random/dir"}, ctx)
            self.assertEqual(g_sess["projectGroupLabel"], "")
            self.assertEqual(g_sess["sessionGroupLabel"], "Solo Debug Chat")
            self.assertEqual(g_sess["groupKind"], "session")

            g_unassigned = core.assign_thread_group({"hermesSessions": [], "workspaceRoot": "D:/random/dir"}, ctx)
            self.assertEqual(g_unassigned["projectGroupLabel"], "")
            self.assertEqual(g_unassigned["groupKind"], "unassigned")

            cur_pid, cur_pname = core.resolve_current_hermes_project(ctx, ["s-proj"], cwd="D:/other")
            self.assertEqual((cur_pid, cur_pname), ("p-alpha", "Alpha App"))
            solo_pid, solo_pname = core.resolve_current_hermes_project(ctx, ["s-solo"], cwd="D:/random/dir")
            self.assertEqual((solo_pid, solo_pname), (None, None))

    def test_unified_14_day_ttl(self):
        self.assertEqual(core.DEFAULT_TTL_DAYS, 14)

    def test_ws_base_url_loopback(self):
        url = core.ws_base_url()
        self.assertTrue(url.startswith("ws://127.0.0.1:") or url.startswith("wss://127.0.0.1:") or url.startswith("ws://localhost"))
        self.assertIn("orchestrationProtocol=2", url)


class PreToolCallApprovalHookTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name) / "profiles" / "agentH"
        self.home.mkdir(parents=True)
        self.tokens = [core.set_profile_home(self.home)]
        core.invalidate_capabilities_cache()
        core.invalidate_pending_approvals_cache()

    def tearDown(self):
        core.invalidate_capabilities_cache()
        core.invalidate_pending_approvals_cache()
        for tok in reversed(self.tokens):
            core.reset_profile_home(tok)
        self.tmp.cleanup()

    def _fake_caps(self, runtime_modes=("approval-required", "auto-accept-edits", "full-access")):
        return {
            "providers": [
                {
                    "providerInstanceId": "pi",
                    "driverKind": "pi",
                    "displayName": "Pi",
                    "ready": True,
                    "models": [{"id": "m1", "label": "M1"}],
                    "runtimeModes": list(runtime_modes),
                }
            ]
        }

    def test_dispatch_non_elevated_returns_none_and_full_access_asks_approval(self):
        hook = t3agents._pre_tool_call_hook
        with mock.patch.object(core, "call_tool_sync", return_value=self._fake_caps()):
            self.assertIsNone(hook(tool_name="local_t3_read", args={"target": "x"}))
            self.assertIsNone(hook(tool_name="local_t3_dispatch", args={"message": "hello"}))
            self.assertIsNone(hook(tool_name="local_t3_dispatch", args={"message": "hello", "runtime_mode": "approval-required"}))
            self.assertIsNone(hook(tool_name="local_t3_dispatch", args={"message": "hello", "runtime_mode": "auto-accept-edits"}))
            res = hook(tool_name="local_t3_dispatch", args={"message": "hello", "runtime_mode": "full-access"})
            self.assertEqual(res, {
                "action": "approve",
                "message": "Allow T3Agents to launch a sub-agent in full-access mode?",
                "rule_key": "t3agents:full_access",
            })
            core.update_profile_settings(defaultRuntimeMode="full-access")
            res_default = hook(tool_name="local_t3_dispatch", args={"message": "hello"})
            self.assertEqual(res_default["action"], "approve")
            self.assertEqual(res_default["rule_key"], "t3agents:full_access")
            core.update_profile_settings(defaultRuntimeMode="approval-required")
            self.assertIsNone(hook(tool_name="local_t3_dispatch", args={"message": "hello"}))

    def test_dispatch_new_alias_without_title_still_checks_effective_mode(self):
        hook = t3agents._pre_tool_call_hook
        core.update_profile_settings(defaultRuntimeMode="full-access")
        with mock.patch.object(t3agents, "_sync_registry_sync", return_value=([], [])), \
             mock.patch.object(core, "call_tool_sync", return_value=self._fake_caps()):
            res = hook(tool_name="local_t3_dispatch", args={"message": "hello", "alias": "brand-new"})
            self.assertEqual(res["action"], "approve")
            self.assertEqual(res["rule_key"], "t3agents:full_access")
            core.update_profile_settings(defaultRuntimeMode="approval-required")
            res_explicit = hook(
                tool_name="local_t3_dispatch",
                args={"message": "hello", "alias": "brand-new", "runtime_mode": "full-access"},
            )
            self.assertEqual(res_explicit["action"], "approve")
            self.assertIsNone(hook(tool_name="local_t3_dispatch", args={"message": "hello", "alias": "brand-new"}))

    def test_dispatch_fallback_to_full_access_asks_approval(self):
        hook = t3agents._pre_tool_call_hook
        core.update_profile_settings(defaultRuntimeMode="approval-required")
        only_full = self._fake_caps(runtime_modes=("full-access",))
        with mock.patch.object(core, "call_tool_sync", return_value=only_full):
            res_default = hook(tool_name="local_t3_dispatch", args={"message": "hello"})
            self.assertEqual(res_default["action"], "approve")
            self.assertEqual(res_default["rule_key"], "t3agents:full_access")
            res_fallback = hook(
                tool_name="local_t3_dispatch",
                args={"message": "hello", "runtime_mode": "auto-accept-edits"},
            )
            self.assertEqual(res_fallback["action"], "approve")
            self.assertEqual(res_fallback["rule_key"], "t3agents:full_access")

        providers = core.format_providers(only_full)
        sel = core.resolve_dispatch_selection(providers, runtime_mode="auto-accept-edits", allow_elevated=True)
        self.assertEqual(sel["runtimeMode"], "full-access")
        self.assertTrue(sel["elevated"])

    def test_dispatch_and_send_ignore_stale_saved_mode_and_check_live_t3(self):
        reg = core.get_registry()
        # Registry has stale 'approval-required', but live T3 thread is actually 'full-access'
        reg.upsert_thread("th-stale", alias="stale", title="Stale", runtime_mode="approval-required")
        reg.upsert_thread("th-safe", alias="safe", title="Safe", runtime_mode="approval-required")
        hook = t3agents._pre_tool_call_hook

        def fake_call(tool, args=None, timeout=5.0):
            if tool == "t3_thread_configure":
                tid = (args or {}).get("threadId")
                if tid == "th-stale":
                    return {"runtimeMode": "full-access"}
                if tid == "th-safe":
                    return {"runtimeMode": "approval-required"}
            return self._fake_caps()

        with mock.patch.object(t3agents, "call_tool_sync", side_effect=fake_call), \
             mock.patch.object(core, "call_tool_sync", side_effect=fake_call):
            res_reuse = hook(tool_name="local_t3_dispatch", args={"message": "x", "alias": "@t3:stale", "reuse": True})
            self.assertEqual(res_reuse["action"], "approve")
            self.assertIn("@t3:stale", res_reuse["message"])
            self.assertEqual(res_reuse["rule_key"], "t3agents:full_access")

            res_send = hook(tool_name="local_t3_send", args={"target": "@t3:stale", "message": "go"})
            self.assertEqual(res_send["action"], "approve")
            self.assertIn("@t3:stale", res_send["message"])

            self.assertIsNone(hook(tool_name="local_t3_dispatch", args={"message": "x", "alias": "@t3:safe", "reuse": True}))
            self.assertIsNone(hook(tool_name="local_t3_send", args={"target": "safe", "message": "go"}))

    def test_pre_tool_call_fails_closed_when_check_fails(self):
        reg = core.get_registry()
        reg.upsert_thread("th-err", alias="errt", title="Err", runtime_mode="approval-required")
        hook = t3agents._pre_tool_call_hook

        with mock.patch.object(t3agents, "call_tool_sync", side_effect=RuntimeError("t3 offline")), \
             mock.patch.object(core, "call_tool_sync", side_effect=RuntimeError("t3 offline")):
            res_dispatch = hook(tool_name="local_t3_dispatch", args={"message": "hello"})
            self.assertEqual(res_dispatch["action"], "block")
            self.assertIn("unable to verify", res_dispatch["message"].lower())

            res_send = hook(tool_name="local_t3_send", args={"target": "errt", "message": "go"})
            self.assertEqual(res_send["action"], "block")

        with mock.patch.object(t3agents, "call_tool_sync", return_value={"runtimeMode": ""}):
            res_empty = hook(tool_name="local_t3_send", args={"target": "errt", "message": "go"})
            self.assertEqual(res_empty["action"], "block")

        with mock.patch.object(t3agents, "_sync_registry_sync", side_effect=RuntimeError("sync failed")):
            res_sync = hook(tool_name="local_t3_dispatch", args={"message": "x", "alias": "unknown-alias"})
            self.assertEqual(res_sync["action"], "block")

        with mock.patch.object(t3agents, "_sync_registry_sync", return_value=([], [])), \
             mock.patch.object(t3agents, "_resolve_target_sync", side_effect=core.T3LocalError(404, "not found")):
            res_missing = hook(tool_name="local_t3_send", args={"target": "missing", "message": "go"})
            self.assertEqual(res_missing["action"], "block")

    def test_configure_switching_to_full_access_asks_approval(self):
        hook = t3agents._pre_tool_call_hook
        res = hook(tool_name="local_t3_configure", args={"target": "@t3:safe2", "runtime_mode": "full-access"})
        self.assertEqual(res, {
            "action": "approve",
            "message": "Allow T3Agents to switch sub-agent '@t3:safe2' to full-access mode?",
            "rule_key": "t3agents:full_access",
        })
        self.assertIsNone(hook(tool_name="local_t3_configure", args={"target": "@t3:safe2", "runtimeMode": "auto-accept-edits"}))
        self.assertIsNone(hook(tool_name="local_t3_configure", args={"target": "@t3:safe2"}))

    def test_register_registers_pre_tool_call_hook(self):
        hooks = []

        class FakeCtx:
            def register_hook(self, name, callback, **kw):
                hooks.append((name, callback))

            def register_tool(self, **kw):
                pass

            def register_skill(self, *a, **kw):
                pass

            def register_command(self, *a, **kw):
                pass

        with mock.patch.object(t3agents, "discover_and_sync_local_clis", return_value={}), \
             mock.patch.object(t3agents, "is_t3_service_reachable", return_value=False):
            t3agents.register(FakeCtx())
        self.assertTrue(any(name == "pre_tool_call" and cb is t3agents._pre_tool_call_hook for name, cb in hooks))
        self.assertNotIn("confirm_full_access", t3agents._TOOLS["local_t3_dispatch"][2])


class CleanupScopeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name) / "profiles" / "agentI"
        self.home.mkdir(parents=True)
        self.tokens = [core.set_profile_home(self.home)]
        old = "2020-01-01T00:00:00+00:00"
        cur_key = core.profile_key(self.home)
        reg = core.get_registry()
        reg._path.parent.mkdir(parents=True, exist_ok=True)
        reg._path.write_text(json.dumps({"version": 2, "settings": {"ttlDays": 14}, "threads": {
            "owned": {"alias": "owned", "threadId": "owned", "lastActiveAt": old, "createdByHermes": True, "createdByProfile": cur_key, "hermesSessions": []},
            "external": {"alias": "external", "threadId": "external", "lastActiveAt": old, "createdByHermes": False, "hermesSessions": []},
            "legacy-bound": {"alias": "legacy-bound", "threadId": "legacy-bound", "lastActiveAt": old, "hermesSessions": ["s1"]},
            "legacy-unbound": {"alias": "legacy-unbound", "threadId": "legacy-unbound", "lastActiveAt": old, "hermesSessions": []},
            "other-profile": {"alias": "other-profile", "threadId": "other-profile", "lastActiveAt": old, "createdByHermes": True, "createdByProfile": "deadbeef", "hermesSessions": []},
        }}), encoding="utf-8")

    def tearDown(self):
        for tok in reversed(self.tokens):
            core.reset_profile_home(tok)
        self.tmp.cleanup()

    def test_cleanup_without_targets_only_archives_profile_owned_expired_threads(self):
        archived_calls = []

        def fake_call(name, args=None, timeout=60.0):
            if name == "t3_thread_organize":
                archived_calls.append(dict(args or {}))
                return {}
            return {}

        with mock.patch.object(t3agents, "_sync_registry_sync", return_value=([], [])), \
             mock.patch.object(t3agents, "call_tool_sync", side_effect=fake_call):
            out = json.loads(t3agents._handle_cleanup({"older_than_days": 7}))
        self.assertTrue(out["ok"])
        self.assertEqual(sorted(out["archivedIds"]), ["legacy-bound", "owned"])
        self.assertEqual(sorted(c["threadId"] for c in archived_calls), ["legacy-bound", "owned"])
        self.assertNotIn("external", out["archivedIds"])
        self.assertNotIn("legacy-unbound", out["archivedIds"])
        self.assertNotIn("other-profile", out["archivedIds"])

    def test_cleanup_schema_default_is_14_days(self):
        desc = t3agents._TOOLS["local_t3_cleanup"][2]["older_than_days"]["description"]
        self.assertIn("default 14", desc)
        self.assertNotIn("default 7", desc)


class PairUrlFragmentValidationTests(unittest.TestCase):
    def test_pair_fragment_allowed_only_when_opted_in(self):
        url = "http://127.0.0.1:3773/pair#token=abc123"
        with self.assertRaises(core.T3LocalError) as ctx:
            core.validate_loopback_url(url, name="pairUrl")
        self.assertEqual(ctx.exception.code, "invalid_endpoint")
        self.assertEqual(core.validate_loopback_url(url, name="pairUrl", allow_fragment=True), url)
        for bad in (
            "http://127.0.0.1:3773/pair?x=1#token=abc",
            "http://127.0.0.1:3773/pair#token=",
            "http://127.0.0.1:3773/pair#foo=bar",
            "http://127.0.0.1:3773/pair#token=bad token",
            "http://127.0.0.1:3773/pair#token=a&b=1",
        ):
            with self.subTest(url=bad):
                with self.assertRaises(core.T3LocalError):
                    core.validate_loopback_url(bad, name="pairUrl", allow_fragment=True)

    def test_prepare_browser_open_accepts_hash_pair_url(self):
        class P:
            returncode = 0
            stdout = json.dumps({"credential": "cred-xyz", "expiresAt": "2099-01-01T00:00:00Z"})
            stderr = ""

        with mock.patch.object(core, "get_browser_pairing_status", return_value={"t3CliFound": True, "status": "unpaired"}), \
             mock.patch.object(core, "_revoke_stale_browser_pairings", return_value=0), \
             mock.patch.object(core, "_run_t3_cli", return_value=P()):
            res = core.prepare_browser_open(force_pair=True)
        self.assertTrue(res["ok"])
        self.assertEqual(res["pairUrl"], "http://127.0.0.1:3773/pair#token=cred-xyz")


class EnglishBackendMessageTests(unittest.TestCase):
    def test_no_cjk_backend_messages_except_alias_dictionary(self):
        root = Path(__file__).resolve().parent.parent
        cjk = re.compile(r"[\u4e00-\u9fff]")
        core_text = (root / "core.py").read_text(encoding="utf-8")
        start = core_text.index("_ZH_ALIAS_TERMS")
        end = core_text.index("def _sanitize_alias_prefix")
        core_wo_alias = core_text[:start] + core_text[end:]
        self.assertIsNone(cjk.search(core_wo_alias), "CJK outside _ZH_ALIAS_TERMS in core.py")
        for rel in ("__init__.py", "dashboard/plugin_api.py"):
            text = (root / rel).read_text(encoding="utf-8")
            self.assertIsNone(cjk.search(text), f"CJK backend message in {rel}")


class DisabledInstalledCliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name) / "profiles" / "agentJ"
        self.home.mkdir(parents=True)
        self.tokens = [core.set_profile_home(self.home)]
        self.settings_path = Path(self.tmp.name) / "settings.json"
        self.settings_path.write_text(json.dumps({
            "providerInstances": {"codex": {"driver": "codex", "enabled": False}}
        }, indent=2), encoding="utf-8")

    def tearDown(self):
        for tok in reversed(self.tokens):
            core.reset_profile_home(tok)
        self.tmp.cleanup()

    def test_scan_reports_disabled_installed(self):
        detected = {
            "pi": {"driver": "pi", "installed": True, "binaryPath": "/x/pi"},
            "codex": {"driver": "codex", "installed": True, "binaryPath": "/x/codex"},
        }
        with mock.patch.object(core, "scan_installed_clis", return_value=detected), \
             mock.patch.object(core, "t3_settings_file", return_value=self.settings_path):
            scan = core.discover_and_sync_local_clis(auto_enable=False, force=True)
        self.assertEqual(scan["pendingEnable"], ["pi"])
        self.assertEqual(scan["disabledInstalled"], ["codex"])
        self.assertTrue(scan["wouldUpdateSettings"])
        self.assertEqual(self.settings_path.read_text(encoding="utf-8").count('"enabled": false'), 1)


class PendingApprovalTests(unittest.TestCase):
    def test_parse_pending_approvals_from_projection(self):
        projection = {
            "thread": {"id": "t1", "title": "Fix bug"},
            "runtimeRequests": [
                {
                    "id": "rr-1",
                    "kind": "command",
                    "status": "pending",
                    "createdAt": "2026-12-23T08:24:37.156Z",
                },
                {
                    "id": "rr-user",
                    "kind": "user_input",
                    "status": "pending",
                    "createdAt": "2026-12-23T08:24:38.000Z",
                },
                {
                    "id": "rr-done",
                    "kind": "file-change",
                    "status": "resolved",
                    "createdAt": "2026-12-23T08:24:39.000Z",
                },
            ],
            "turnItems": [
                {
                    "type": "approval_request",
                    "requestId": "rr-1",
                    "requestKind": "command",
                    "prompt": "git status --porcelain",
                    "reason": "Inspect repository state",
                    "status": "waiting",
                    "startedAt": "2026-12-23T08:24:37.156Z",
                }
            ],
        }
        items = core._pending_approvals_from_projection("t1", projection)
        self.assertEqual(len(items), 1)
        item = items[0]
        self.assertEqual(item["requestId"], "rr-1")
        self.assertEqual(item["threadId"], "t1")
        self.assertEqual(item["kind"], "command")
        self.assertEqual(item["title"], "Fix bug")
        self.assertEqual(item["command"], "git status --porcelain")
        self.assertEqual(item["summary"], "git status --porcelain")
        self.assertEqual(item["detail"], "Inspect repository state")
        self.assertEqual(item["createdAt"], "2026-12-23T08:24:37.156Z")

    def test_parse_falls_back_to_pending_runtime_request(self):
        items = core._pending_approvals_from_projection(
            "t2",
            {"runtimeRequests": [], "turnItems": []},
            title="Second thread",
            pending_runtime_request={"id": "rr-9", "kind": "permission", "createdAt": "2026-12-23T09:00:00Z"},
        )
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["requestId"], "rr-9")
        self.assertEqual(items[0]["kind"], "permission")
        self.assertEqual(items[0]["command"], "permission")
        self.assertEqual(items[0]["title"], "Second thread")

    def test_respond_thread_approval_wire_payload_and_decision_normalization(self):
        async def _run(decision):
            with mock.patch.object(
                core,
                "call_ws_rpc_async",
                new=mock.AsyncMock(return_value={"sequence": 7}),
            ) as rpc_mock:
                res = await core.respond_thread_approval_async("t1", "rr-1", decision)
            return res, rpc_mock

        res, rpc_mock = asyncio.run(_run("approve"))
        self.assertEqual(res["threadId"], "t1")
        self.assertEqual(res["requestId"], "rr-1")
        self.assertEqual(res["decision"], "accept")
        self.assertEqual(res["result"], {"sequence": 7})
        tag, payload = rpc_mock.await_args.args
        self.assertEqual(tag, "orchestration.dispatchCommand")
        self.assertEqual(payload["type"], "runtime-request.respond")
        self.assertEqual(payload["threadId"], "t1")
        self.assertEqual(payload["requestId"], "rr-1")
        self.assertEqual(payload["decision"], "accept")
        self.assertTrue(payload["commandId"])

        res_decline, rpc_mock = asyncio.run(_run("deny"))
        self.assertEqual(res_decline["decision"], "decline")
        self.assertEqual(rpc_mock.await_args.args[1]["decision"], "decline")

        res_session, rpc_mock = asyncio.run(_run("acceptForSession"))
        self.assertEqual(res_session["decision"], "acceptForSession")
        self.assertEqual(rpc_mock.await_args.args[1]["decision"], "acceptForSession")

        with self.assertRaises(core.T3LocalError) as ctx:
            core._normalize_approval_decision("maybe")
        self.assertEqual(ctx.exception.status_code, 400)
        self.assertEqual(ctx.exception.code, "unsupported_approval_decision")

        with self.assertRaises(core.T3LocalError) as ctx:
            asyncio.run(core.respond_thread_approval_async("", "rr-1", "approve"))
        self.assertEqual(ctx.exception.code, "thread_id_required")
        with self.assertRaises(core.T3LocalError) as ctx:
            asyncio.run(core.respond_thread_approval_async("t1", "", "approve"))
        self.assertEqual(ctx.exception.code, "request_id_required")

    def test_list_pending_approvals_fails_soft_and_reads_snapshots(self):
        with mock.patch.object(
            core,
            "_ws_rpc_first_value_async",
            new=mock.AsyncMock(side_effect=RuntimeError("t3 unavailable")),
        ):
            self.assertEqual(asyncio.run(core.list_pending_approvals_async()), {})
            self.assertEqual(asyncio.run(core.list_pending_approvals_async("t1")), {})

        shell_value = {
            "kind": "snapshot",
            "snapshot": {
                "threads": [
                    {
                        "id": "t1",
                        "title": "Fix bug",
                        "pendingRuntimeRequest": {"id": "rr-1", "kind": "command", "createdAt": "2026-12-23T08:24:37Z"},
                    },
                    {
                        "id": "t2",
                        "title": "Input thread",
                        "pendingRuntimeRequest": {"id": "rr-2", "kind": "user_input", "createdAt": "2026-12-23T08:25:00Z"},
                    },
                ]
            },
        }
        thread_value = {
            "kind": "snapshot",
            "projection": {
                "thread": {"id": "t1", "title": "Fix bug"},
                "runtimeRequests": [
                    {"id": "rr-1", "kind": "command", "status": "pending", "createdAt": "2026-12-23T08:24:37Z"}
                ],
                "turnItems": [
                    {
                        "type": "approval_request",
                        "requestId": "rr-1",
                        "requestKind": "command",
                        "prompt": "ls -la",
                        "status": "waiting",
                    }
                ],
            },
        }

        async def fake_ws(tag, payload=None, *, timeout=8.0):
            if tag == "orchestration.subscribeShell":
                return shell_value
            if tag == "orchestration.subscribeThread":
                return thread_value
            raise AssertionError(tag)

        with mock.patch.object(core, "_ws_rpc_first_value_async", side_effect=fake_ws):
            core.invalidate_pending_approvals_cache()
            result = asyncio.run(core.list_pending_approvals_async())
        self.assertIn("t1", result)
        self.assertNotIn("t2", result)
        self.assertEqual(result["t1"][0]["requestId"], "rr-1")
        self.assertEqual(result["t1"][0]["command"], "ls -la")


class WebSocketRpcTokenTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name) / "profiles" / "agentK"
        self.home.mkdir(parents=True)
        self.tokens = [core.set_profile_home(self.home)]

    def tearDown(self):
        for tok in reversed(self.tokens):
            core.reset_profile_home(tok)
        self.tmp.cleanup()

    def test_rpc_token_issued_with_non_mcp_subject_and_used_for_ws(self):
        import types

        issued_calls = []

        def fake_run(args, timeout=10.0):
            issued_calls.append(list(args))
            class P:
                returncode = 0
                stderr = ""
                if args[:3] == ["auth", "session", "list"]:
                    stdout = "[]"
                else:
                    stdout = json.dumps({
                        "sessionId": "sid-rpc",
                        "token": "rpc-token-value",
                        "scopes": ["orchestration:read", "orchestration:operate"],
                        "subject": core.AUTO_RPC_TOKEN_SUBJECT,
                        "expiresAt": "2099-01-01T00:00:00Z",
                    })
            return P()

        with mock.patch.object(core, "find_t3_cli", return_value="t3"), \
             mock.patch.object(core, "_run_t3_cli", side_effect=fake_run):
            tok = core.ensure_rpc_token()
        self.assertEqual(tok["access_token"], "rpc-token-value")
        self.assertEqual(tok["subject"], core.AUTO_RPC_TOKEN_SUBJECT)
        issue_args = next(a for a in issued_calls if a[:3] == ["auth", "session", "issue"])
        self.assertIn(core.AUTO_RPC_TOKEN_SUBJECT, issue_args)
        self.assertIn("orchestration:operate", issue_args)
        self.assertNotIn("mcp-client", issue_args)
        self.assertTrue(core.rpc_token_file().exists())
        self.assertFalse(core.auto_token_file().exists())

        captured = {}

        class FakeWS:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return False

            async def send(self, frame):
                captured["frame"] = json.loads(frame)
                self._rid = captured["frame"]["id"]

            async def recv(self):
                return json.dumps({
                    "requestId": self._rid,
                    "_tag": "Exit",
                    "exit": {"_tag": "Success", "value": {"ok": True}},
                })

        class FakeConn:
            def __init__(self, url, **kwargs):
                captured["url"] = url
                captured["headers"] = kwargs.get("additional_headers") or {}

            async def __aenter__(self):
                return FakeWS()

            async def __aexit__(self, *a):
                return False

        fake_mod = types.ModuleType("websockets")
        fake_mod.connect = lambda url, **kwargs: FakeConn(url, **kwargs)
        with mock.patch.dict(sys.modules, {"websockets": fake_mod}), \
             mock.patch.object(core, "ensure_rpc_token", return_value={"access_token": "rpc-token-value"}) as rpc_mock, \
             mock.patch.object(core, "ensure_token", side_effect=AssertionError("MCP token must not be used for WS")):
            result = asyncio.run(core.call_ws_rpc_async("orchestration.dispatchCommand", {"type": "x"}))
        self.assertEqual(result, {"ok": True})
        self.assertEqual(rpc_mock.call_count, 1)
        self.assertEqual(captured["headers"].get("Authorization"), "Bearer rpc-token-value")
        self.assertIn("/ws?orchestrationProtocol=2", captured["url"])

    def test_runtime_escalation_error_is_clean_english_and_structured(self):
        exc = core.T3LocalError(
            502,
            "Local T3 tool execution returned an error: runtime_mode_escalation_denied: "
            "Child runtime mode full-access is broader than parent mode approval-required.",
            code="t3_tool_error",
        )
        translated = core.runtime_escalation_error(exc, "full-access")
        self.assertIsNotNone(translated)
        self.assertEqual(translated.status_code, 403)
        self.assertEqual(translated.code, "runtime_mode_escalation_denied")
        self.assertIn("full-access", translated.detail)
        self.assertIn("approval-required", translated.detail)
        self.assertEqual(translated.extra.get("code"), "runtime_mode_escalation_denied")
        self.assertIsNone(core.runtime_escalation_error(core.T3LocalError(502, "other error"), "full-access"))

    def test_delete_thread_async_and_registry_remove(self):
        captured = {}

        async def fake_ws_rpc(tag, payload=None, *, timeout=10.0):
            captured["tag"] = tag
            captured["payload"] = payload
            return {"sequence": 99}

        with mock.patch.object(core, "call_ws_rpc_async", side_effect=fake_ws_rpc):
            res = asyncio.run(core.delete_thread_async("mcp:del-test-1"))
        self.assertTrue(res["deleted"])
        self.assertEqual(res["threadId"], "mcp:del-test-1")
        self.assertEqual(captured["tag"], "orchestration.dispatchCommand")
        self.assertEqual(captured["payload"]["type"], "thread.delete")
        self.assertEqual(captured["payload"]["threadId"], "mcp:del-test-1")
        self.assertTrue(captured["payload"].get("commandId"))

        with tempfile.TemporaryDirectory() as tmp:
            reg = core.RegistryStore(Path(tmp) / "registry.json")
            reg.upsert_thread("mcp:del-test-1", alias="del-test")
            self.assertIsNotNone(reg.resolve("mcp:del-test-1"))
            self.assertTrue(reg.remove_thread("mcp:del-test-1"))
            self.assertIsNone(reg.resolve("mcp:del-test-1"))
            self.assertFalse(reg.remove_thread("mcp:del-test-1"))

    def test_ws_rpc_send_fallback_on_runtime_mode_ceiling(self):
        ws_calls = []

        async def fake_tool(name, args=None, timeout=60.0):
            raise core.T3LocalError(
                502,
                f"Local T3 tool execution returned an error: runtime_mode_escalation_denied: "
                f"Thread 't1' runs in full-access/default, above this caller's approval-required/default limit.",
                code="t3_tool_error",
            )

        async def fake_ws(tag, payload=None, *, timeout=20.0):
            ws_calls.append((tag, payload))
            return {"sequence": 7}

        with mock.patch.object(core, "call_tool_async", side_effect=fake_tool), \
             mock.patch.object(core, "call_ws_rpc_async", side_effect=fake_ws):
            res = asyncio.run(core.send_thread_message_async("t1", "hello", "auto"))
        self.assertEqual(res["via"], "ws-rpc")
        self.assertEqual(ws_calls[0][0], "orchestration.dispatchCommand")
        payload = ws_calls[0][1]
        self.assertEqual(payload["type"], "message.dispatch")
        self.assertEqual(payload["threadId"], "t1")
        self.assertEqual(payload["text"], "hello")
        self.assertEqual(payload["createdBy"], "user")
        self.assertEqual(payload["dispatchMode"], {"type": "start_immediately"})
        self.assertEqual(payload["deliveryIntent"], "auto")
        self.assertEqual(payload["attachments"], [])
        self.assertTrue(payload.get("messageId"))
        self.assertTrue(payload.get("commandId"))

        ws_calls.clear()
        with mock.patch.object(core, "call_tool_async", side_effect=fake_tool), \
             mock.patch.object(core, "call_ws_rpc_async", side_effect=fake_ws):
            asyncio.run(core.send_thread_message_async("t1", "queued", "queue"))
        self.assertEqual(ws_calls[0][1]["dispatchMode"], {"type": "queue_after_active"})
        self.assertNotIn("deliveryIntent", ws_calls[0][1])

    def test_ws_rpc_launch_fallback_on_runtime_mode_ceiling(self):
        ws_calls = []

        async def fake_tool(name, args=None, timeout=60.0):
            if name == "t3_thread_launch":
                raise core.T3LocalError(
                    502,
                    "runtime_mode_escalation_denied: Child runtime mode full-access is broader than parent mode approval-required.",
                    code="t3_tool_error",
                )
            if name == "t3_project_list":
                return {"projects": [
                    {"projectId": "proj-no", "title": "No project", "workspaceRoot": "C:/Users/x/.t3/scratch"},
                ]}
            raise AssertionError(name)

        async def fake_ws(tag, payload=None, *, timeout=30.0):
            ws_calls.append((tag, payload))
            return {
                "threadId": "thread:project:proj-no:abc",
                "projection": {"thread": {"id": "thread:project:proj-no:abc", "projectId": "proj-no", "runtimeMode": "full-access", "interactionMode": "default"}},
            }

        launch_args = {
            "title": "Probe",
            "modelSelection": {"instanceId": "pi", "model": "gpt-x"},
            "message": "do the task",
            "runtimeMode": "full-access",
            "scratch": True,
        }
        with mock.patch.object(core, "call_tool_async", side_effect=fake_tool), \
             mock.patch.object(core, "call_ws_rpc_async", side_effect=fake_ws):
            res = asyncio.run(core.launch_thread_compat_async(launch_args))
        self.assertEqual(res["threadId"], "thread:project:proj-no:abc")
        self.assertEqual(res["via"], "ws-rpc")
        self.assertEqual(res["projectId"], "proj-no")
        self.assertEqual(res["thread"]["interactionMode"], "default")
        self.assertEqual(ws_calls[0][0], "orchestration.launchThread")
        payload = ws_calls[0][1]
        self.assertEqual(payload["projectId"], "proj-no")
        self.assertEqual(payload["runtimeMode"], "full-access")
        self.assertEqual(payload["workspaceStrategy"], {"type": "root"})
        self.assertEqual(payload["initialMessage"]["text"], "do the task")
        self.assertEqual(payload["initialMessage"]["attachments"], [])
        self.assertTrue(payload.get("commandId"))

    def test_launch_and_send_do_not_fall_back_on_unrelated_errors(self):
        async def fake_tool(name, args=None, timeout=60.0):
            raise core.T3LocalError(502, "thread_not_found", code="t3_tool_error")

        async def fake_ws(*a, **k):
            raise AssertionError("WS RPC must not be called for unrelated errors")

        with mock.patch.object(core, "call_tool_async", side_effect=fake_tool), \
             mock.patch.object(core, "call_ws_rpc_async", side_effect=fake_ws):
            with self.assertRaises(core.T3LocalError):
                asyncio.run(core.send_thread_message_async("t1", "hello"))
            with self.assertRaises(core.T3LocalError):
                asyncio.run(core.launch_thread_compat_async({"title": "x", "modelSelection": {}, "message": "y"}))


class CapabilitiesCacheTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home_a = Path(self.tmp.name) / "profiles" / "agentCapA"
        self.home_b = Path(self.tmp.name) / "profiles" / "agentCapB"
        self.home_a.mkdir(parents=True)
        self.home_b.mkdir(parents=True)
        self.tokens = [core.set_profile_home(self.home_a)]
        core.invalidate_capabilities_cache()
        core.invalidate_pending_approvals_cache()

    def tearDown(self):
        core.invalidate_capabilities_cache()
        core.invalidate_pending_approvals_cache()
        for tok in reversed(self.tokens):
            core.reset_profile_home(tok)
        self.tmp.cleanup()

    def test_capabilities_cache_ttl_force_profile_and_refresh_invalidation(self):
        caps1 = {"providers": [_provider()], "marker": 1}
        caps2 = {"providers": [_provider()], "marker": 2}
        calls = []

        def fake_call(name, args=None, timeout=15.0):
            calls.append((name, timeout))
            return caps1 if len(calls) == 1 else caps2

        with mock.patch.object(core, "call_tool_sync", side_effect=fake_call):
            first = core.get_cached_capabilities_sync()
            second = core.get_cached_capabilities_sync()
            self.assertEqual(first["marker"], 1)
            self.assertEqual(second["marker"], 1)
            self.assertEqual(len(calls), 1)
            self.assertEqual(calls[0][0], "orchestrator_capabilities")
            # Returned copies do not mutate the cache.
            first["marker"] = 999
            self.assertEqual(core.get_cached_capabilities_sync()["marker"], 1)
            forced = core.get_cached_capabilities_sync(force=True)
            self.assertEqual(forced["marker"], 2)
            self.assertEqual(len(calls), 2)
            # Different profile gets a distinct cache bucket.
            core.set_profile_home(self.home_b)
            other = core.get_cached_capabilities_sync()
            self.assertEqual(len(calls), 3)
            core.set_profile_home(self.home_a)
            self.assertEqual(other["marker"], 2)
            # refresh_t3_provider_catalog actively invalidates the cache.
            with mock.patch.object(core, "discover_and_sync_local_clis", return_value={"detected": {}, "installedDrivers": []}), \
                 mock.patch.object(core, "_refresh_t3_provider_rpc", return_value={"supported": False, "refreshed": False, "error": None}), \
                 mock.patch.object(core, "_wait_for_t3_mcp_ready", return_value=caps2):
                core.refresh_t3_provider_catalog(refresh_models=False)
            after_refresh = core.get_cached_capabilities_sync()
            self.assertEqual(len(calls), 4)
            self.assertEqual(after_refresh["marker"], 2)

    def test_capabilities_cache_async_variant_shares_cache(self):
        caps = {"providers": [_provider()], "marker": 7}
        async_calls = []

        async def fake_async(name, args=None, timeout=15.0):
            async_calls.append((name, timeout))
            return caps

        core.invalidate_capabilities_cache()
        with mock.patch.object(core, "call_tool_async", side_effect=fake_async):
            a = asyncio.run(core.get_cached_capabilities_async())
            b = asyncio.run(core.get_cached_capabilities_async())
            self.assertEqual(a["marker"], 7)
            self.assertEqual(b["marker"], 7)
            self.assertEqual(len(async_calls), 1)
            forced = asyncio.run(core.get_cached_capabilities_async(force=True))
            self.assertEqual(forced["marker"], 7)
            self.assertEqual(len(async_calls), 2)

    def test_normalize_runtime_mode_spaces_and_underscores(self):
        self.assertEqual(core._normalize_runtime_mode("full access"), "full-access")
        self.assertEqual(core._normalize_runtime_mode("FULL_ACCESS"), "full-access")
        self.assertEqual(core._normalize_runtime_mode(" full   access "), "full-access")
        self.assertEqual(core._normalize_runtime_mode("auto accept edits"), "auto-accept-edits")
        self.assertEqual(core._normalize_runtime_mode("approval_required"), "approval-required")


class ProfileSettingsYamlFallbackTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name) / "profiles" / "agentYaml"
        self.home.mkdir(parents=True)
        self.tokens = [core.set_profile_home(self.home)]

    def tearDown(self):
        for tok in reversed(self.tokens):
            core.reset_profile_home(tok)
        self.tmp.cleanup()

    def test_yaml_fallback_beats_stale_profile_json_without_plugin_ctx(self):
        (self.home / "config.yaml").write_text(
            "plugins:\n"
            "  entries:\n"
            "    t3agents:\n"
            "      settings:\n"
            "        default_runtime_mode: full access\n"
            "        enabled: true\n"
            "        notify_completions: false\n"
            "        batch_join_window_seconds: 7\n"
            "        watcher_poll_seconds: 2\n"
            "        approval_chat_cards: false\n",
            encoding="utf-8",
        )
        profile = core.profile_file(self.home)
        profile.parent.mkdir(parents=True, exist_ok=True)
        profile.write_text(json.dumps({
            "schemaVersion": 2,
            "enabled": True,
            "defaultRuntimeMode": "approval-required",
        }), encoding="utf-8")

        prev_global = core._PLUGIN_CTX
        ctx_token = core._PLUGIN_CTX_VAR.set(None)
        core._PLUGIN_CTX = None
        try:
            settings = core.get_profile_settings(self.home)
        finally:
            core._PLUGIN_CTX_VAR.reset(ctx_token)
            core._PLUGIN_CTX = prev_global
        self.assertEqual(settings["defaultRuntimeMode"], "full-access")
        self.assertTrue(settings["enabled"])
        self.assertFalse(settings["notifyCompletions"])
        self.assertFalse(settings["notify_completions"])
        self.assertEqual(settings["batchJoinWindowSeconds"], 7)
        self.assertEqual(settings["batch_join_window_seconds"], 7)
        self.assertEqual(settings["watcherPollSeconds"], 2)
        self.assertEqual(settings["watcher_poll_seconds"], 2)
        self.assertFalse(settings["approvalChatCards"])
        self.assertFalse(settings["approval_chat_cards"])

    def test_plugin_ctx_values_take_precedence_over_yaml(self):
        (self.home / "config.yaml").write_text(
            "plugins:\n  entries:\n    t3agents:\n      settings:\n        default_runtime_mode: full-access\n",
            encoding="utf-8",
        )

        class FakeCtx:
            def get_config(self, key, default=None):
                if key == "default_runtime_mode":
                    return "auto-accept-edits"
                return default

        prev_global = core._PLUGIN_CTX
        ctx_token = core._PLUGIN_CTX_VAR.set(None)
        core._PLUGIN_CTX = None
        try:
            core.set_plugin_context(FakeCtx())
            settings = core.get_profile_settings(self.home)
        finally:
            core._PLUGIN_CTX_VAR.reset(ctx_token)
            core._PLUGIN_CTX = prev_global
        self.assertEqual(settings["defaultRuntimeMode"], "auto-accept-edits")


class LaunchProjectScratchTests(unittest.TestCase):
    def test_scratch_launch_creates_project_when_none_exist(self):
        calls = []

        async def fake_tool(name, args=None, timeout=60.0):
            calls.append((name, dict(args or {})))
            if name == "t3_project_list":
                return {"projects": []}
            if name == "t3_project_create":
                return {"project": {"projectId": "p-scratch"}}
            raise AssertionError(name)

        with mock.patch.object(core, "call_tool_async", side_effect=fake_tool):
            pid = asyncio.run(core._resolve_launch_project_id_async({"scratch": True}))
        self.assertEqual(pid, "p-scratch")
        self.assertEqual(calls[1][0], "t3_project_create")
        create_args = calls[1][1]
        self.assertTrue(str(create_args["workspaceRoot"]).replace("\\", "/").endswith("/.t3/scratch"))
        self.assertTrue(create_args.get("createWorkspaceRootIfMissing"))

    def test_no_scratch_and_no_projects_raises_project_required(self):
        async def fake_tool(name, args=None, timeout=60.0):
            if name == "t3_project_list":
                return {"projects": []}
            raise AssertionError(name)

        with mock.patch.object(core, "call_tool_async", side_effect=fake_tool):
            with self.assertRaises(core.T3LocalError) as ctx:
                asyncio.run(core._resolve_launch_project_id_async({}))
        self.assertEqual(ctx.exception.code, "project_required")


class McpClientCacheAndLockTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name) / "profiles" / "agentMcp"
        self.home.mkdir(parents=True)
        self.tokens = [core.set_profile_home(self.home)]

    def tearDown(self):
        for tok in reversed(self.tokens):
            core.reset_profile_home(tok)
        self.tmp.cleanup()

    def test_async_client_caches_token_for_five_seconds(self):
        token_calls = []

        def fake_ensure(force=False):
            token_calls.append(bool(force))
            return {"access_token": "tok-1"}

        class FakeResp:
            status_code = 200
            text = '{"jsonrpc":"2.0","id":1,"result":{"content":[{"type":"text","text":"{}"}]}}'

        class FakeAsyncClient:
            is_closed = False

            async def post(self, url, headers=None, json=None, timeout=None):
                return FakeResp()

        client = core._AsyncMcpClient()
        client._init_done = True
        client._session_id = "sid-1"
        client._token_cache = None
        with mock.patch.object(core, "ensure_token", side_effect=fake_ensure), \
             mock.patch.object(client, "_get_client", return_value=FakeAsyncClient()):
            asyncio.run(client.call_tool("tool_a", {}))
            asyncio.run(client.call_tool("tool_b", {}))
        self.assertEqual(len(token_calls), 1)

    def test_sync_client_does_not_hold_lock_during_long_wait(self):
        started = threading.Event()
        release = threading.Event()

        class FakeResp:
            status_code = 200
            text = '{"jsonrpc":"2.0","id":1,"result":{"content":[{"type":"text","text":"{}"}]}}'

        class BlockingClient:
            def post(self, url, headers=None, json=None, timeout=None):
                name = (json or {}).get("params", {}).get("name")
                if name == "t3_thread_wait":
                    started.set()
                    release.wait(5.0)
                return FakeResp()

        client = core._SyncMcpClient()
        client._init_done = True
        client._session_id = "sid-1"
        client._get_client = lambda: BlockingClient()
        client._cached_token = lambda force=False: "tok"
        wait_result = {}

        def run_wait():
            wait_result["value"] = client.call_tool("t3_thread_wait", {"threadId": "t1"}, timeout=10.0)

        t = threading.Thread(target=run_wait)
        t.start()
        self.assertTrue(started.wait(2.0))
        begin = time.monotonic()
        fast = client.call_tool("fast_tool", {})
        elapsed = time.monotonic() - begin
        release.set()
        t.join(5.0)
        self.assertLess(elapsed, 2.0)
        self.assertIsInstance(fast, dict)
        self.assertIn("value", wait_result)

    def test_runtime_escalation_error_mentions_ws_rpc_fallback(self):
        exc = core.T3LocalError(
            502,
            "runtime_mode_escalation_denied: Child runtime mode full-access is broader than parent mode approval-required.",
        )
        err = core.runtime_escalation_error(exc, "full-access")
        self.assertIn("WebSocket RPC", err.detail)
        self.assertIn("approval-required", err.detail)


class RegistryV3AndPureFunctionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name) / "profiles" / "agentReg"
        self.home.mkdir(parents=True)
        self.tokens = [core.set_profile_home(self.home)]
        self.path = Path(self.tmp.name) / "registry.json"

    def tearDown(self):
        for tok in reversed(self.tokens):
            core.reset_profile_home(tok)
        self.tmp.cleanup()

    def test_registry_v2_migrates_to_v3_and_watch_methods(self):
        self.path.write_text(json.dumps({
            "version": 2,
            "settings": {"ttlDays": 14},
            "threads": {
                "t1": {"alias": "one", "threadId": "t1", "title": "One", "hermesSessions": []},
                "t2": {"alias": "two", "threadId": "t2", "title": "Two", "hermesSessions": []},
            },
        }), encoding="utf-8")
        reg = core.RegistryStore(self.path)
        self.assertIsNotNone(reg.resolve("one"))
        self.assertIsNone(reg.resolve("one").get("watch"))
        reg.arm_watch(
            "t1",
            session_key="sk-1",
            session_id="sid-1",
            batch_id="b1",
            last_observed={"status": "running", "runCount": 0},
        )
        reg.arm_watch("t2", session_key="sk-1", batch_id="b1", last_observed={"status": "running", "runCount": 0})
        entry = reg.resolve("t1")
        watch = entry["watch"]
        self.assertEqual(watch["sessionKey"], "sk-1")
        self.assertEqual(watch["sessionId"], "sid-1")
        self.assertEqual(watch["batchId"], "b1")
        for key in ("armedAt", "sessionKey", "sessionId", "batchId", "lastObserved",
                    "deliveredRunCount", "notifiedRunCount", "approvalSeen"):
            self.assertIn(key, watch)
        batch = reg.get_batch("b1")
        self.assertEqual(sorted(batch["members"]), ["t1", "t2"])
        reg.mark_delivered("t1", 2, status="completed")
        watch2 = reg.resolve("t1")["watch"]
        self.assertEqual(watch2["deliveredRunCount"], 2)
        self.assertEqual(watch2["notifiedRunCount"], 2)
        self.assertEqual(watch2["lastObserved"]["status"], "completed")
        data = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(data["version"], 3)
        self.assertIsInstance(data["batches"], dict)
        self.assertIsInstance(data["notices"], list)

    def test_notices_bounded_ack_since_and_unseen_completions(self):
        reg = core.RegistryStore(self.path)
        first = reg.record_notice("approval", "t1", alias="one", summary="needs approval")
        self.assertEqual(reg.list_unseen_completions(), [])
        comp = reg.record_notice("completion", "t1", alias="one", summary="done")
        batch = reg.record_notice("batch_completion", "t2", alias="two", batch_id="b1", summary="batch done")
        self.assertEqual(len(reg.list_unseen_completions()), 2)
        self.assertEqual(reg.ack_notices([comp["id"]]), 1)
        self.assertEqual(reg.ack_notices([comp["id"]]), 0)
        self.assertEqual([n["id"] for n in reg.list_unseen_completions()], [batch["id"]])
        all_notices = reg.list_notices()
        self.assertEqual(len(all_notices), 3)
        self.assertEqual(reg.list_notices(since="2999-01-01T00:00:00+00:00"), [])
        later = reg.list_notices(since="2000-01-01T00:00:00+00:00")
        self.assertEqual(len(later), 3)
        # 50-notice cap keeps the newest entries.
        for i in range(60):
            reg.record_notice("info", "t1", alias="one", summary=f"n{i}", notice_id=f"n{i}")
        notices = reg.list_notices()
        self.assertEqual(len(notices), 50)
        self.assertEqual(notices[-1]["id"], "n59")
        self.assertNotIn("n0", [n["id"] for n in notices])
        self.assertNotIn("n9", [n["id"] for n in notices])
        self.assertEqual(first["kind"], "approval")

    def test_status_helpers_and_completion_notice(self):
        self.assertTrue(core.is_terminal_thread_status("completed"))
        self.assertTrue(core.is_terminal_thread_status("failed"))
        self.assertTrue(core.is_terminal_thread_status("idle"))
        self.assertFalse(core.is_terminal_thread_status("running"))
        self.assertFalse(core.is_terminal_thread_status(""))
        self.assertTrue(core.is_active_thread_status("running"))
        self.assertTrue(core.is_active_thread_status("starting"))
        self.assertFalse(core.is_active_thread_status("completed"))
        notice = core.build_completion_notice("fix-login", "tid-1", "completed")
        self.assertEqual(
            notice,
            '[T3Agents notice] Sub-agent @t3:fix-login (thread tid-1) finished (status: completed). '
            'Read its result with local_t3_read(target="@t3:fix-login") and summarize it for me.',
        )
        batch_notice = core.build_completion_notice(
            "", "", "completed", batch_id="b1", batch=True,
            members=[{"alias": "a1", "threadId": "t1", "status": "completed"},
                     {"alias": "a2", "threadId": "t2", "status": "failed"}],
        )
        self.assertIn("All 2 sub-agents in batch 'b1'", batch_notice)
        self.assertIn("@t3:a1", batch_notice)
        self.assertIn("@t3:a2", batch_notice)
        self.assertIn("local_t3_read", batch_notice)

    def test_card_payloads_respect_host_limits(self):
        very_long = "x" * 5000
        payload = core.build_approval_card_payload(
            "thread/with space", "@t3:alias", "req-123", kind="command", summary=very_long, title="T" * 500
        )
        self.assertRegex(payload["id"], r"^[A-Za-z0-9_-]{1,64}$")
        self.assertTrue(1 <= len(payload["text"]) <= 2000)
        directive = payload["directive"]
        self.assertEqual(directive["name"], "t3agents")
        attrs = directive["attrs"]
        self.assertLessEqual(len(attrs), 16)
        self.assertLessEqual(len(json.dumps(attrs, ensure_ascii=False)), 2048)
        self.assertTrue(all(isinstance(k, str) and re.fullmatch(r"[a-z][A-Za-z0-9_-]{0,63}", k) for k in attrs))
        self.assertTrue(all(isinstance(v, str) for v in attrs.values()))
        self.assertEqual(attrs["id"], "thread/with space")
        self.assertEqual(attrs["alias"], "alias")
        self.assertEqual(attrs["mode"], "approval")
        self.assertEqual(attrs["approval"], "req-123")
        self.assertEqual(attrs["kind"], "command")
        progress = core.build_batch_progress_card_payload("t1", "a1", "completed", "b1", 1, 3)
        self.assertRegex(progress["id"], r"^[A-Za-z0-9_-]{1,64}$")
        self.assertEqual(progress["directive"]["name"], "t3agents")
        self.assertEqual(progress["directive"]["attrs"]["mode"], "batch")
        self.assertEqual(progress["directive"]["attrs"]["batch"], "b1")
        self.assertEqual(progress["directive"]["attrs"]["done"], "1")
        self.assertEqual(progress["directive"]["attrs"]["total"], "3")

    def test_resolve_route_session_key_prefers_live_then_state_db(self):
        with mock.patch.object(core, "current_hermes_session_ids", return_value={"sessionKey": "live-key"}):
            self.assertEqual(core.resolve_route_session_key("sid-x"), "live-key")
        sdb = self.home / "state.db"
        con = sqlite3.connect(sdb)
        con.execute("CREATE TABLE sessions (id TEXT, session_key TEXT, chat_id TEXT, last_activity_at REAL, started_at REAL)")
        con.execute("INSERT INTO sessions VALUES ('sid-x', 'db-key', 'chat-x', 10.0, 1.0)")
        con.commit()
        con.close()
        with mock.patch.object(core, "current_hermes_session_ids", return_value={"sessionKey": ""}):
            self.assertEqual(core.resolve_route_session_key("sid-x"), "db-key")
            self.assertIsNone(core.resolve_route_session_key("missing"))


class AsyncTTLCacheTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home_a = Path(self.tmp.name) / "profiles" / "agentCacheA"
        self.home_b = Path(self.tmp.name) / "profiles" / "agentCacheB"
        self.home_a.mkdir(parents=True)
        self.home_b.mkdir(parents=True)
        self.tokens = [core.set_profile_home(self.home_a)]

    def tearDown(self):
        core.invalidate_capabilities_cache()
        core.invalidate_pending_approvals_cache()
        for tok in reversed(self.tokens):
            core.reset_profile_home(tok)
        self.tmp.cleanup()

    def test_singleflight_ttl_force_profile_isolation_and_invalidate(self):
        cache = core.AsyncTTLCache()
        calls = []

        async def loader_a():
            calls.append("a")
            await asyncio.sleep(0.03)
            return {"who": "a"}

        async def scenario():
            results = await asyncio.gather(*[cache.get_or_load("k", 60.0, loader_a) for _ in range(5)])
            self.assertEqual(len(calls), 1)
            self.assertTrue(all(r == {"who": "a"} for r in results))
            # TTL expiry + force
            short_cache = core.AsyncTTLCache()
            short_calls = []

            async def short_loader():
                short_calls.append(1)
                return len(short_calls)

            v1 = await short_cache.get_or_load("s", 0.01, short_loader)
            v2 = await short_cache.get_or_load("s", 0.01, short_loader)
            self.assertEqual((v1, v2), (1, 1))
            await asyncio.sleep(0.02)
            v3 = await short_cache.get_or_load("s", 0.01, short_loader)
            self.assertEqual(v3, 2)
            forced = await short_cache.get_or_load("s", 0.01, short_loader, force=True)
            self.assertEqual(forced, 3)
            # Profile isolation: switch profile key and load a different value.
            token_b = core.set_profile_home(self.home_b)
            try:
                other = await cache.get_or_load("k", 60.0, loader_a)
                self.assertEqual(other["who"], "a")
                self.assertEqual(len(calls), 2)
            finally:
                core.reset_profile_home(token_b)
            # Invalidate A only; B stays cached.
            removed = cache.invalidate_prefix(core.profile_key(self.home_a))
            self.assertGreaterEqual(removed, 1)
            await cache.get_or_load("k", 60.0, loader_a)
            self.assertEqual(len(calls), 3)

        asyncio.run(scenario())

    def test_pending_approvals_async_uses_four_second_cache_and_invalidation(self):
        core.invalidate_pending_approvals_cache()
        calls = []

        async def fake_uncached(thread_id=None, *, timeout=8.0):
            calls.append(thread_id)
            return {"t1": [{"requestId": "rr-1"}]}

        with mock.patch.object(core, "_list_pending_approvals_uncached", side_effect=fake_uncached):
            first = asyncio.run(core.list_pending_approvals_async())
            second = asyncio.run(core.list_pending_approvals_async())
            self.assertEqual(first["t1"][0]["requestId"], "rr-1")
            self.assertEqual(second["t1"][0]["requestId"], "rr-1")
            self.assertEqual(len(calls), 1)
            core.invalidate_pending_approvals_cache()
            asyncio.run(core.list_pending_approvals_async())
            self.assertEqual(len(calls), 2)


class WatcherTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name) / "profiles" / "agentWatch"
        self.home.mkdir(parents=True)
        self.tokens = [core.set_profile_home(self.home)]
        core.invalidate_capabilities_cache()
        core.invalidate_pending_approvals_cache()
        self.reg = core.get_registry(self.home)

    def tearDown(self):
        core.invalidate_capabilities_cache()
        core.invalidate_pending_approvals_cache()
        for tok in reversed(self.tokens):
            core.reset_profile_home(tok)
        self.tmp.cleanup()

    class FakeCtx:
        def __init__(self, inject_ok=True, post_result=None):
            self.injected = []
            self.cards = []
            self.inject_ok = inject_ok
            self.post_result = post_result if post_result is not None else {"ok": True}

        def inject_message(self, content, role="user", session_key=None, origin=None):
            self.injected.append({"content": content, "role": role, "session_key": session_key})
            return self.inject_ok

        def post_card(self, card, session_key=None, origin=None):
            self.cards.append({"card": card, "session_key": session_key})
            return self.post_result

    def _threads(self, *threads):
        return {"threads": list(threads)}

    def test_single_completion_injects_visible_notice_and_dedupes(self):
        self.reg.upsert_thread("t1", alias="fix", title="Fix", runtime_mode="approval-required")
        self.reg.arm_watch("t1", session_key="route-1", session_id="sid-1",
                           last_observed={"status": "running", "runCount": 0})
        ctx = self.FakeCtx()
        watcher = watch_module.T3Watcher(ctx, home=self.home, registry=self.reg)
        with mock.patch.object(core, "call_tool_sync",
                               return_value=self._threads({"threadId": "t1", "status": "completed", "runCount": 1})), \
             mock.patch.object(core, "list_pending_approvals_async", new=mock.AsyncMock(return_value={})):
            stats = watcher.poll_once()
            self.assertEqual(stats["notified"], 1)
            second = watcher.poll_once()
        self.assertEqual(len(ctx.injected), 1)
        self.assertEqual(
            ctx.injected[0]["content"],
            core.build_completion_notice("fix", "t1", "completed"),
        )
        self.assertEqual(ctx.injected[0]["role"], "user")
        self.assertEqual(ctx.injected[0]["session_key"], "route-1")
        notices = self.reg.list_notices()
        self.assertEqual(len(notices), 1)
        self.assertEqual(notices[0]["kind"], "completion")
        self.assertIsNotNone(notices[0]["ackedAt"])
        self.assertEqual(self.reg.list_unseen_completions(), [])
        self.assertEqual(second["notified"], 0)
        self.assertEqual(self.reg.resolve("fix")["watch"]["lastObserved"]["status"], "completed")

    def test_single_completion_falls_back_to_unseen_notice(self):
        self.reg.upsert_thread("t1", alias="fix", title="Fix")
        self.reg.arm_watch("t1", session_key="route-1", last_observed={"status": "running", "runCount": 0})
        ctx = self.FakeCtx(inject_ok=False)
        watcher = watch_module.T3Watcher(ctx, home=self.home, registry=self.reg)
        with mock.patch.object(core, "call_tool_sync",
                               return_value=self._threads({"threadId": "t1", "status": "failed", "runCount": 2})), \
             mock.patch.object(core, "list_pending_approvals_async", new=mock.AsyncMock(return_value={})):
            watcher.poll_once()
        self.assertEqual(len(ctx.injected), 1)
        unseen = self.reg.list_unseen_completions()
        self.assertEqual(len(unseen), 1)
        self.assertEqual(unseen[0]["kind"], "completion")
        self.assertIsNone(unseen[0]["ackedAt"])

    def test_batch_progress_cards_then_single_combined_completion(self):
        self.reg.upsert_thread("t1", alias="a1", title="Task 1")
        self.reg.upsert_thread("t2", alias="a2", title="Task 2")
        self.reg.arm_watch("t1", session_key="route-b", batch_id="b1",
                           last_observed={"status": "running", "runCount": 0})
        self.reg.arm_watch("t2", session_key="route-b", batch_id="b1",
                           last_observed={"status": "running", "runCount": 0})
        ctx = self.FakeCtx()
        watcher = watch_module.T3Watcher(ctx, home=self.home, registry=self.reg)
        first_threads = self._threads(
            {"threadId": "t1", "status": "completed", "runCount": 1},
            {"threadId": "t2", "status": "running", "runCount": 0},
        )
        with mock.patch.object(core, "call_tool_sync", return_value=first_threads), \
             mock.patch.object(core, "list_pending_approvals_async", new=mock.AsyncMock(return_value={})):
            stats1 = watcher.poll_once()
        self.assertEqual(ctx.injected, [])
        self.assertEqual(stats1["progressCards"], 1)
        self.assertEqual(len(ctx.cards), 1)
        card = ctx.cards[0]["card"]
        self.assertEqual(card["directive"]["name"], "t3agents")
        attrs = card["directive"]["attrs"]
        self.assertEqual(attrs["mode"], "batch")
        self.assertEqual(attrs["batch"], "b1")
        self.assertEqual(attrs["done"], "1")
        self.assertEqual(attrs["total"], "2")
        self.assertEqual(attrs["alias"], "a1")

        both_threads = self._threads(
            {"threadId": "t1", "status": "completed", "runCount": 1},
            {"threadId": "t2", "status": "completed", "runCount": 1},
        )
        with mock.patch.object(core, "call_tool_sync", return_value=both_threads), \
             mock.patch.object(core, "list_pending_approvals_async", new=mock.AsyncMock(return_value={})):
            watcher.poll_once()  # enters 2s debounce window, no wake yet
            self.assertEqual(ctx.injected, [])
            batch = self.reg.get_batch("b1")
            self.assertTrue(batch.get("notifyAfter"))
            self.reg.update_batch("b1", notifyAfter=time.time() - 1.0)
            stats3 = watcher.poll_once()
        self.assertEqual(stats3["notified"], 1)
        self.assertEqual(len(ctx.injected), 1)
        combined = ctx.injected[0]["content"]
        self.assertIn("All 2 sub-agents in batch 'b1'", combined)
        self.assertIn("@t3:a1", combined)
        self.assertIn("@t3:a2", combined)
        self.assertTrue(ctx.injected[0]["session_key"] == "route-b")
        self.assertEqual(len(ctx.cards), 1)
        with mock.patch.object(core, "call_tool_sync", return_value=both_threads), \
             mock.patch.object(core, "list_pending_approvals_async", new=mock.AsyncMock(return_value={})):
            watcher.poll_once()
        self.assertEqual(len(ctx.injected), 1)
        self.assertEqual(self.reg.get_batch("b1")["state"], "notified")

    def test_batch_progress_card_failure_writes_notice(self):
        self.reg.upsert_thread("t1", alias="a1", title="Task 1")
        self.reg.upsert_thread("t2", alias="a2", title="Task 2")
        self.reg.arm_watch("t1", session_key="route-b", batch_id="b2",
                           last_observed={"status": "running", "runCount": 0})
        self.reg.arm_watch("t2", session_key="route-b", batch_id="b2",
                           last_observed={"status": "running", "runCount": 0})
        ctx = self.FakeCtx(post_result={"ok": False, "error": "rate_limited"})
        watcher = watch_module.T3Watcher(ctx, home=self.home, registry=self.reg)
        threads = self._threads(
            {"threadId": "t1", "status": "completed", "runCount": 1},
            {"threadId": "t2", "status": "running", "runCount": 0},
        )
        with mock.patch.object(core, "call_tool_sync", return_value=threads), \
             mock.patch.object(core, "list_pending_approvals_async", new=mock.AsyncMock(return_value={})):
            watcher.poll_once()
        kinds = [n["kind"] for n in self.reg.list_notices()]
        self.assertIn("batch_progress", kinds)

    def test_approval_card_dedupes_by_request_id_and_uncertain_never_injects(self):
        self.reg.upsert_thread("t1", alias="run", title="Run")
        self.reg.arm_watch("t1", session_key="route-a", last_observed={"status": "running", "runCount": 0})
        ctx = self.FakeCtx()
        watcher = watch_module.T3Watcher(ctx, home=self.home, registry=self.reg)
        threads = self._threads({"threadId": "t1", "status": "running", "runCount": 0})
        pending = {"t1": [{"requestId": "rr-1", "kind": "command", "summary": "ls -la"}]}
        with mock.patch.object(core, "call_tool_sync", return_value=threads), \
             mock.patch.object(core, "list_pending_approvals_async", new=mock.AsyncMock(return_value=pending)):
            watcher.poll_once()
            watcher.poll_once()
        self.assertEqual(ctx.injected, [])
        self.assertEqual(len(ctx.cards), 1)
        card = ctx.cards[0]["card"]
        self.assertRegex(card["id"], r"^[A-Za-z0-9_-]{1,64}$")
        self.assertEqual(card["directive"]["name"], "t3agents")
        attrs = card["directive"]["attrs"]
        self.assertEqual(attrs["mode"], "approval")
        self.assertEqual(attrs["approval"], "rr-1")
        self.assertEqual(attrs["kind"], "command")
        self.assertIn("ls -la", attrs["summary"])
        self.assertEqual(ctx.cards[0]["session_key"], "route-a")
        self.assertIn("rr-1", self.reg.resolve("run")["watch"]["approvalSeen"])

        # Uncertain card result: fallback notice is stored, inject_message is never called.
        ctx2 = self.FakeCtx(post_result={"ok": False, "error": "timeout", "certain": False})
        watcher2 = watch_module.T3Watcher(ctx2, home=self.home, registry=self.reg)
        pending2 = {"t1": [{"requestId": "rr-2", "kind": "command", "summary": "rm -rf"}]}
        with mock.patch.object(core, "call_tool_sync", return_value=threads), \
             mock.patch.object(core, "list_pending_approvals_async", new=mock.AsyncMock(return_value=pending2)):
            watcher2.poll_once()
        self.assertEqual(ctx2.injected, [])
        notices = self.reg.list_notices()
        self.assertTrue(any(n["kind"] == "approval" and "rr-2" in (n.get("summary") or "") for n in notices) or
                        any(n["kind"] == "approval" for n in notices))
        self.assertIn("rr-2", self.reg.resolve("run")["watch"]["approvalSeen"])

        # post_card unavailable (no method) degrades to a notice too.
        class NoCardCtx:
            def inject_message(self, *a, **k):
                raise AssertionError("approval must never inject")

        self.reg.upsert_thread("t9", alias="noc", title="NoCard")
        self.reg.arm_watch("t9", session_key="route-a", last_observed={"status": "running", "runCount": 0})
        watcher3 = watch_module.T3Watcher(NoCardCtx(), home=self.home, registry=self.reg)
        threads9 = self._threads({"threadId": "t9", "status": "running", "runCount": 0})
        pending9 = {"t9": [{"requestId": "rr-9", "kind": "command", "summary": "echo hi"}]}
        with mock.patch.object(core, "call_tool_sync", return_value=threads9), \
             mock.patch.object(core, "list_pending_approvals_async", new=mock.AsyncMock(return_value=pending9)):
            watcher3.poll_once()
        self.assertTrue(any(n["threadId"] == "t9" and n["kind"] == "approval" for n in self.reg.list_notices()))

    def test_file_lock_acquire_release(self):
        lock = watch_module._ProfileFileLock(Path(self.tmp.name) / "lockfile")
        self.assertTrue(lock.acquire())
        lock.release()
        self.assertTrue(lock.acquire())
        lock.release()


class HandlerWatchIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name) / "profiles" / "agentHandlers"
        self.home.mkdir(parents=True)
        self.tokens = [core.set_profile_home(self.home)]
        core.invalidate_capabilities_cache()
        core.invalidate_pending_approvals_cache()

    def tearDown(self):
        core.invalidate_capabilities_cache()
        core.invalidate_pending_approvals_cache()
        for tok in reversed(self.tokens):
            core.reset_profile_home(tok)
        self.tmp.cleanup()

    def test_should_reuse_alias_rule(self):
        reg = core.get_registry()
        reg.upsert_thread("t1", alias="dup", title="Dup", runtime_mode="approval-required")
        self.assertTrue(t3agents._should_reuse_alias({"reuse": True}, "dup", "Some Title"))
        self.assertFalse(t3agents._should_reuse_alias({"reuse": False}, "dup", "Some Title"))
        self.assertTrue(t3agents._should_reuse_alias({}, "dup", ""))
        self.assertFalse(t3agents._should_reuse_alias({"runtime_mode": "full-access"}, "dup", ""))
        self.assertTrue(t3agents._should_reuse_alias({"runtime_mode": "approval-required"}, "dup", ""))
        self.assertTrue(t3agents._should_reuse_alias({"runtime_mode": "approval required"}, "dup", ""))
        self.assertTrue(t3agents._should_reuse_alias({}, "brand-new", ""))

    def test_dispatch_wait_failure_keeps_thread_id_warning_and_arms_watch(self):
        watcher_started = []
        with mock.patch.object(t3agents, "_safe_discover", return_value={"detected": None}), \
             mock.patch.object(t3agents, "call_tool_sync", return_value={"providers": [_provider()]}), \
             mock.patch.object(t3agents, "find_or_create_project_sync",
                               return_value={"projectId": "p1", "title": "P", "workspaceRoot": str(self.home)}), \
             mock.patch.object(core, "launch_thread_compat_sync",
                               return_value={"threadId": "tid1", "projectId": "p1", "thread": {"interactionMode": "default"}}), \
             mock.patch.object(t3agents, "_wait_and_read_sync", side_effect=TimeoutError("wait timed out")), \
             mock.patch.object(t3agents, "_ensure_watcher_started", side_effect=lambda: watcher_started.append(True)):
            raw = t3agents._handle_dispatch({
                "message": "do the thing",
                "title": "Thing",
                "alias": "thing",
                "runtime_mode": "approval-required",
                "batch": "b-handler",
            })
        payload = json.loads(raw)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["threadId"], "tid1")
        self.assertEqual(payload["status"], "running")
        self.assertIn("warning", payload)
        self.assertEqual(payload["alias"], "thing")
        self.assertEqual(watcher_started, [True])
        entry = core.get_registry().resolve("thing")
        self.assertIsNotNone(entry["watch"])
        self.assertEqual(entry["watch"]["batchId"], "b-handler")

    def test_read_and_list_return_unseen_completions_and_read_marks_delivered(self):
        reg = core.get_registry()
        reg.upsert_thread("t1", alias="fix", title="Fix", runtime_mode="approval-required")
        reg.arm_watch("t1", session_key="rk", last_observed={"status": "running", "runCount": 0})
        reg.record_notice("completion", "t1", alias="fix", summary="done")
        parsed_result = {
            "parsed": {"status": "completed", "runCount": 1, "latestAssistantText": "all done",
                       "entries": [], "children": [], "pendingRequests": []},
            "entries": [], "messages": [], "children": [], "pendingRequests": [],
            "pagination": {},
        }
        with mock.patch.object(t3agents, "read_thread_activity", return_value=parsed_result), \
             mock.patch.object(t3agents, "call_tool_sync", return_value={"requests": []}):
            read_payload = json.loads(t3agents._handle_read({"target": "fix"}))
        self.assertTrue(read_payload["ok"])
        self.assertEqual(len(read_payload.get("unseenCompletions") or []), 1)
        watch = reg.resolve("fix")["watch"]
        self.assertEqual(watch["deliveredRunCount"], 1)
        self.assertEqual(watch["notifiedRunCount"], 1)
        self.assertEqual(watch["lastObserved"]["status"], "completed")
        with mock.patch.object(t3agents, "_sync_registry_sync", return_value=([], [])):
            list_payload = json.loads(t3agents._handle_list({}))
        self.assertTrue(list_payload["ok"])
        self.assertEqual(len(list_payload.get("unseenCompletions") or []), 1)

    def test_hook_fast_path_elevated_default_does_not_touch_network_and_uses_15s_timeout(self):
        core.update_profile_settings(defaultRuntimeMode="full-access")
        hook = t3agents._pre_tool_call_hook
        with mock.patch.object(core, "call_tool_sync", side_effect=AssertionError("network must not be called")), \
             mock.patch.object(t3agents, "call_tool_sync", side_effect=AssertionError("network must not be called")):
            res = hook(tool_name="local_t3_dispatch", args={"message": "hello"})
        self.assertEqual(res["action"], "approve")
        self.assertEqual(res["rule_key"], "t3agents:full_access")

        core.update_profile_settings(defaultRuntimeMode="approval-required")
        seen = {}

        def fake_core_call(name, args=None, timeout=15.0):
            seen["name"] = name
            seen["timeout"] = timeout
            return {"providers": [_provider()]}

        core.invalidate_capabilities_cache()
        with mock.patch.object(core, "call_tool_sync", side_effect=fake_core_call):
            res2 = hook(tool_name="local_t3_dispatch", args={"message": "hello"})
        self.assertIsNone(res2)
        self.assertEqual(seen["name"], "orchestrator_capabilities")
        self.assertEqual(seen["timeout"], 15.0)

        seen_live = {}

        def fake_live(name, args=None, timeout=15.0):
            seen_live["timeout"] = timeout
            return {"runtimeMode": "approval-required"}

        with mock.patch.object(t3agents, "call_tool_sync", side_effect=fake_live):
            self.assertEqual(t3agents._resolve_live_thread_runtime_mode({"threadId": "t1"}), "approval-required")
        self.assertEqual(seen_live["timeout"], 15.0)


class DocsAndSkillV0100Tests(unittest.TestCase):
    def test_manifest_docs_skill_and_orchestration_note_cover_full_access_and_cards(self):
        root = Path(__file__).resolve().parent.parent
        plugin_yaml = (root / "plugin.yaml").read_text(encoding="utf-8")
        self.assertIn("capabilities:", plugin_yaml)
        self.assertIn("- conversation.cards", plugin_yaml)
        for key in ("notify_completions:", "batch_join_window_seconds:", "watcher_poll_seconds:",
                    "approval_chat_cards:"):
            self.assertIn(key, plugin_yaml)
        readme = (root / "README.md").read_text(encoding="utf-8")
        self.assertIn("conversation.cards", readme)
        self.assertIn("allow_gateway_injection", readme)
        self.assertIn("post_card", readme)
        skill = (root / "skills/guide/SKILL.md").read_text(encoding="utf-8")
        self.assertIn('local_t3_dispatch(runtime_mode="full-access")', skill)
        self.assertIn("runtime_mode", skill)
        self.assertIn("full-access", skill)
        self.assertIn("派发子 Agent", skill)
        dispatch_desc = t3agents._TOOLS["local_t3_dispatch"][1]
        self.assertIn("full-access", dispatch_desc)
        self.assertIn("directly", dispatch_desc)
        self.assertIn("batch", t3agents._TOOLS["local_t3_dispatch"][2])

        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "profiles" / "agentNote"
            home.mkdir(parents=True)
            tok = core.set_profile_home(home)
            try:
                core.update_profile_settings(defaultRuntimeMode="full-access")
                note = core.build_orchestration_note("dispatch", None)
            finally:
                core.reset_profile_home(tok)
        self.assertIn("Current profile default runtime mode: full-access", note)
        self.assertIn('local_t3_dispatch(runtime_mode="full-access")', note)
        self.assertIn("directly", note)


def _load_plugin_api_module():
    """Import dashboard/plugin_api.py, stubbing fastapi only when it cannot load."""
    import importlib

    try:
        import fastapi  # noqa: F401
    except Exception:
        import types

        fake = types.ModuleType("fastapi")

        class _HTTPException(Exception):
            def __init__(self, status_code: int = 500, detail=None):
                super().__init__(str(detail))
                self.status_code = status_code
                self.detail = detail

        class _APIRouter:
            def __init__(self):
                self.routes = {}

            def _register(self, method, path):
                def deco(func):
                    self.routes[(method, path)] = func
                    return func
                return deco

            def get(self, path):
                return self._register("GET", path)

            def post(self, path):
                return self._register("POST", path)

            def put(self, path):
                return self._register("PUT", path)

            def delete(self, path):
                return self._register("DELETE", path)

        class _Request:
            pass

        fake.HTTPException = _HTTPException
        fake.APIRouter = _APIRouter
        fake.Request = _Request
        sys.modules["fastapi"] = fake
    return importlib.import_module("t3agents.dashboard.plugin_api")


class _FakeRequest:
    def __init__(self, body=None):
        if isinstance(body, bytes):
            self._body = body
        elif body is None:
            self._body = b""
        else:
            self._body = json.dumps(body).encode("utf-8")

    async def body(self):
        return self._body


class PluginApiCacheAndNoticesTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name) / "profiles" / "agentApi"
        self.home.mkdir(parents=True)
        self.tokens = [core.set_profile_home(self.home)]
        core.invalidate_capabilities_cache()
        core.invalidate_pending_approvals_cache()
        self.api = _load_plugin_api_module()
        self.api._API_CACHE.clear()
        self.api._LAST_HEALTHY_STATE.clear()

    def tearDown(self):
        self.api._API_CACHE.clear()
        self.api._LAST_HEALTHY_STATE.clear()
        core.invalidate_capabilities_cache()
        core.invalidate_pending_approvals_cache()
        for tok in reversed(self.tokens):
            core.reset_profile_home(tok)
        self.tmp.cleanup()

    def _token_ok(self):
        return {
            "exists": True,
            "ok": True,
            "error": None,
            "errorCode": None,
            "expiresAt": None,
            "source": "auto",
            "t3CliFound": True,
            "autoAuthSupported": True,
        }

    def _endpoint_cfg(self):
        return {
            "mcpUrl": "http://127.0.0.1:3773/mcp",
            "webBaseUrl": "http://127.0.0.1:3773",
            "configurationError": None,
            "errors": {},
        }

    def _patch_state_common(self, caps_side_effect):
        return [
            mock.patch.object(core, "endpoint_config", return_value=self._endpoint_cfg()),
            mock.patch.object(core, "token_status", return_value=self._token_ok()),
            mock.patch.object(core, "is_t3_service_reachable", return_value=True),
            mock.patch.object(core, "get_cached_capabilities_async", side_effect=caps_side_effect),
            mock.patch.object(core, "resolve_session_aliases", return_value=[]),
            mock.patch.object(core, "current_hermes_session_ids", return_value={"ids": []}),
            mock.patch.object(
                core, "get_browser_pairing_status",
                return_value={"paired": True, "status": "paired", "t3CliFound": True},
            ),
            mock.patch.object(core, "resolve_session_workspace", return_value={"workspace": "", "source": ""}),
            mock.patch.object(core, "any_session_active", return_value=False),
            mock.patch.object(self.api, "_safe_discover", return_value={
                "detected": None, "pendingEnable": [], "disabledInstalled": [],
                "wouldUpdateSettings": False, "installedDrivers": [], "settingsPath": "",
            }),
            mock.patch.object(self.api, "_sync_from_t3_async", new=mock.AsyncMock(return_value=([], []))),
        ]

    def test_state_healthy_ok_cached_and_force(self):
        from contextlib import ExitStack

        caps_calls = {"n": 0}

        async def fake_caps(timeout=15.0, force=False):
            caps_calls["n"] += 1
            return {"providers": [_provider()]}

        patches = self._patch_state_common(fake_caps)
        with ExitStack() as stack:
            for p in patches:
                stack.enter_context(p)
            first = asyncio.run(self.api.get_state())
            self.assertEqual(first["stateStatus"], "ok")
            self.assertTrue(first["healthy"])
            self.assertFalse(first["stale"])
            self.assertFalse(first["probeTimeout"])
            self.assertGreaterEqual(first["readyProviders"], 1)
            self.assertEqual(caps_calls["n"], 1)

            second = asyncio.run(self.api.get_state())
            self.assertEqual(second["stateStatus"], "ok")
            self.assertEqual(caps_calls["n"], 1)

            forced = asyncio.run(self.api.get_state(force=True))
            self.assertEqual(forced["stateStatus"], "ok")
            self.assertEqual(caps_calls["n"], 2)

    def test_state_transient_timeout_returns_stale_preserving_snapshot(self):
        from contextlib import ExitStack

        mode = {"fail": False}

        async def fake_caps(timeout=15.0, force=False):
            if mode["fail"]:
                raise asyncio.TimeoutError("probe timed out")
            return {"providers": [_provider()]}

        with ExitStack() as stack:
            for p in self._patch_state_common(fake_caps):
                stack.enter_context(p)
            healthy = asyncio.run(self.api.get_state())
            self.assertEqual(healthy["stateStatus"], "ok")
            self.assertTrue(healthy["healthy"])
            self.assertEqual(healthy["readyProviders"], 1)

            mode["fail"] = True
            try:
                stale = asyncio.run(self.api.get_state(force=True))
            except Exception as exc:  # pragma: no cover - assertion aid
                self.fail(f"transient timeout must not raise: {exc!r}")
            self.assertEqual(stale["stateStatus"], "stale")
            self.assertTrue(stale["stale"])
            self.assertTrue(stale["probeTimeout"])
            self.assertTrue(stale["healthy"])
            self.assertEqual(stale["readyProviders"], 1)

    def test_state_transient_without_snapshot_but_tcp_reachable_is_stale(self):
        from contextlib import ExitStack

        async def fake_caps(timeout=15.0, force=False):
            raise core.T3LocalError(503, "gateway not ready", code="gateway_not_ready")

        with ExitStack() as stack:
            for p in self._patch_state_common(fake_caps):
                stack.enter_context(p)
            stale = asyncio.run(self.api.get_state())
            self.assertEqual(stale["stateStatus"], "stale")
            self.assertTrue(stale["stale"])
            self.assertTrue(stale["probeTimeout"])
            self.assertTrue(stale["healthy"])
            self.assertTrue(stale["serviceRunning"])

    def test_state_confirmed_unhealthy_is_not_stale(self):
        from contextlib import ExitStack

        async def fake_caps(timeout=15.0, force=False):
            return {"providers": []}

        tok = dict(self._token_ok())
        tok.update({"ok": False, "exists": False, "error": "no token", "errorCode": "token_missing"})
        patches = [
            mock.patch.object(core, "endpoint_config", return_value=self._endpoint_cfg()),
            mock.patch.object(core, "token_status", return_value=tok),
            mock.patch.object(core, "is_t3_service_reachable", return_value=False),
            mock.patch.object(core, "get_cached_capabilities_async", side_effect=fake_caps),
            mock.patch.object(core, "resolve_session_aliases", return_value=[]),
            mock.patch.object(core, "current_hermes_session_ids", return_value={"ids": []}),
            mock.patch.object(core, "get_browser_pairing_status", return_value={}),
            mock.patch.object(core, "resolve_session_workspace", return_value={"workspace": "", "source": ""}),
            mock.patch.object(core, "any_session_active", return_value=False),
            mock.patch.object(self.api, "_safe_discover", return_value={}),
            mock.patch.object(self.api, "_sync_from_t3_async", new=mock.AsyncMock(return_value=([], []))),
        ]
        with ExitStack() as stack:
            for p in patches:
                stack.enter_context(p)
            res = asyncio.run(self.api.get_state())
            self.assertEqual(res["stateStatus"], "unhealthy")
            self.assertFalse(res["healthy"])
            self.assertFalse(res["stale"])
            self.assertFalse(res["probeTimeout"])
            self.assertFalse(res["serviceRunning"])

    def test_notices_list_ack_routes(self):
        reg = core.get_registry()
        n1 = reg.record_notice("completion", "t1", alias="fix", batch_id="batch-1", summary="done")
        reg.record_notice("approval", "t2", alias="gate", summary="needs approval")

        listed = asyncio.run(self.api.get_notices())
        self.assertTrue(listed["ok"])
        self.assertEqual(len(listed["notices"]), 2)
        self.assertEqual({n["batchId"] for n in listed["notices"]}, {"batch-1", ""})

        acked = asyncio.run(self.api.post_notices_ack(_FakeRequest({"ids": [n1["id"]]})))
        self.assertEqual(acked, {"ok": True, "acked": 1})
        after = asyncio.run(self.api.get_notices())
        by_id = {n["id"]: n for n in after["notices"]}
        self.assertIsNotNone(by_id[n1["id"]]["ackedAt"])
        self.assertIsNone(by_id[[n for n in after["notices"] if n["id"] != n1["id"]][0]["id"]]["ackedAt"])

        since_future = asyncio.run(self.api.get_notices(since="2999-01-01T00:00:00+00:00"))
        self.assertEqual(since_future["notices"], [])

    def test_threads_batch_id_and_cache_with_force(self):
        reg = core.get_registry()
        reg.upsert_thread("t-batch", alias="batchy", title="Batch")
        reg.arm_watch("t-batch", batch_id="batch-42", last_observed={"status": "running", "runCount": 0})
        sync_mock = mock.AsyncMock(return_value=([], []))
        pending_mock = mock.AsyncMock(return_value={})
        with mock.patch.object(self.api, "_sync_from_t3_async", new=sync_mock), \
             mock.patch.object(core, "list_pending_approvals_async", new=pending_mock):
            first = asyncio.run(self.api.post_threads(_FakeRequest({})))
            self.assertEqual(first["total"], 1)
            self.assertEqual(first["threads"][0]["batchId"], "batch-42")
            self.assertEqual(sync_mock.await_count, 1)

            second = asyncio.run(self.api.post_threads(_FakeRequest({})))
            self.assertEqual(second["threads"][0]["batchId"], "batch-42")
            self.assertEqual(sync_mock.await_count, 1)

            forced = asyncio.run(self.api.post_threads(_FakeRequest({"force": True})))
            self.assertEqual(forced["threads"][0]["batchId"], "batch-42")
            self.assertEqual(sync_mock.await_count, 2)

    def test_providers_cache_and_refresh_bypass(self):
        caps_calls = {"n": 0}
        refresh_calls = {"n": 0}

        async def fake_caps(timeout=15.0, force=False):
            caps_calls["n"] += 1
            return {"providers": [_provider()]}

        def fake_refresh(**kwargs):
            refresh_calls["n"] += 1
            return {
                "providers": [_provider()],
                "scan": {},
                "modelSignature": "sig",
                "refreshedAt": "2026-01-01T00:00:00+00:00",
                "rpcRefresh": {"supported": True},
                "refreshCapabilities": {"rpcRefreshSupported": True, "restartAvailable": False},
            }

        with mock.patch.object(self.api, "_safe_discover", return_value={}), \
             mock.patch.object(core, "get_cached_capabilities_async", side_effect=fake_caps), \
             mock.patch.object(core, "refresh_t3_provider_catalog", side_effect=fake_refresh):
            first = asyncio.run(self.api.get_providers())
            self.assertTrue(first["ok"])
            self.assertEqual(first["readyCount"], 1)
            self.assertEqual(caps_calls["n"], 1)

            second = asyncio.run(self.api.get_providers())
            self.assertTrue(second["ok"])
            self.assertEqual(caps_calls["n"], 1)

            refreshed = asyncio.run(self.api.get_providers(refresh=True))
            self.assertTrue(refreshed["ok"])
            self.assertEqual(refresh_calls["n"], 1)

    def test_write_invalidates_api_cache(self):
        from contextlib import ExitStack

        caps_calls = {"n": 0}

        async def fake_caps(timeout=15.0, force=False):
            caps_calls["n"] += 1
            return {"providers": [_provider()]}

        reg = core.get_registry()
        reg.record_notice("completion", "t1", alias="fix", summary="done")
        notice_id = reg.list_notices()[0]["id"]

        with ExitStack() as stack:
            for p in self._patch_state_common(fake_caps):
                stack.enter_context(p)
            asyncio.run(self.api.get_state())
            self.assertEqual(caps_calls["n"], 1)
            asyncio.run(self.api.post_notices_ack(_FakeRequest({"ids": [notice_id]})))
            asyncio.run(self.api.get_state())
            self.assertEqual(caps_calls["n"], 2)


class CrossProfileGroupingTests(unittest.TestCase):
    def test_sibling_profile_threads_grouped_under_owning_agent_project_and_session(self):
        import sqlite3

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "hermes"
            karman_home = root / "profiles" / "karman"
            runge_home = root / "profiles" / "runge"
            (karman_home / "plugin-data" / "t3agents").mkdir(parents=True)
            (runge_home / "plugin-data" / "t3agents").mkdir(parents=True)

            # Seed runge projects.db and state.db
            con1 = sqlite3.connect(runge_home / "projects.db")
            try:
                con1.execute("CREATE TABLE projects (id TEXT, name TEXT, primary_path TEXT, archived INT)")
                con1.execute("CREATE TABLE project_folders (project_id TEXT, path TEXT)")
                con1.execute("INSERT INTO projects VALUES ('proj-maglev', 'Maglev Ch6', '/work/maglev', 0)")
                con1.commit()
            finally:
                con1.close()
            con2 = sqlite3.connect(runge_home / "state.db")
            try:
                con2.execute("CREATE TABLE sessions (id TEXT, session_key TEXT, chat_id TEXT, title TEXT, project_id TEXT, cwd TEXT, profile_name TEXT, last_activity_at REAL, started_at REAL)")
                con2.execute("INSERT INTO sessions VALUES ('sess-r1', 'sess-r1', 'sess-r1', 'IMVJ Analysis', 'proj-maglev', '/work/maglev', 'runge', 100, 90)")
                con2.commit()
            finally:
                con2.close()

            # Seed runge registry owning tid-runge
            runge_reg = core.RegistryStore(runge_home / "plugin-data" / "t3agents" / "registry.json")
            rtok = core.set_profile_home(runge_home)
            try:
                runge_reg.upsert_thread(
                    "mcp:runge-1",
                    alias="analyze-threshold",
                    alias_source="explicit",
                    title="Threshold analysis",
                    workspace_root="/work/maglev",
                    hermes_session_id="sess-r1",
                )
            finally:
                core.reset_profile_home(rtok)

            # Seed karman registry containing its own thread + T3-synced copy of runge thread + pure external thread
            karman_reg = core.RegistryStore(karman_home / "plugin-data" / "t3agents" / "registry.json")
            tok = core.set_profile_home(karman_home)
            try:
                karman_reg.upsert_thread(
                    "mcp:karman-1",
                    alias="jvc-writer",
                    alias_source="explicit",
                    title="JVC Cover Letter",
                    hermes_session_id="sess-k1",
                )
                karman_reg.sync_from_t3(
                    [],
                    [
                        {"threadId": "mcp:runge-1", "title": "Threshold analysis", "status": "completed", "workspaceRoot": "/work/maglev"},
                        {"threadId": "mcp:ext-1", "title": "Manual T3 chat", "status": "idle", "workspaceRoot": "/tmp/other"},
                    ],
                )
                listed = karman_reg.list_entries()
            finally:
                core.reset_profile_home(tok)

            by_tid = {item["threadId"]: item for item in listed["items"]}
            self.assertEqual(by_tid["mcp:karman-1"]["agentGroupId"], "agent:karman")
            self.assertTrue(by_tid["mcp:karman-1"]["inCurrentAgent"])

            # Runge thread must be attributed to runge with original alias, project, and session
            r_item = by_tid["mcp:runge-1"]
            self.assertEqual(r_item["agentGroupId"], "agent:runge")
            self.assertEqual(r_item["agentGroupLabel"], "runge")
            self.assertEqual(r_item["alias"], "analyze-threshold")
            self.assertEqual(r_item["hermesProjectId"], "proj-maglev")
            self.assertEqual(r_item["hermesProjectName"], "Maglev Ch6")
            self.assertEqual(r_item["hermesSessionTitle"], "IMVJ Analysis")
            self.assertFalse(r_item["inCurrentAgent"])

            # Pure external thread must be filtered out (only Hermes Desktop agents shown)
            self.assertNotIn("mcp:ext-1", by_tid)


if __name__ == "__main__":
    unittest.main()
