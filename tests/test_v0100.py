"""T3Agents v0.10.0 unit tests (stdlib unittest; temporary profiles only)."""
from __future__ import annotations

import asyncio
import json
import os
import re
import sqlite3
import sys
import tempfile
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
        self.assertEqual(data["version"], 2)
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
            "proj": {"alias": "proj", "threadId": "proj", "workspaceRoot": "C:/proj", "hermesSessions": [], "lastActiveAt": now},
            "other": {"alias": "other", "threadId": "other", "workspaceRoot": "D:/elsewhere", "hermesSessions": [], "lastActiveAt": now},
            "exp-bound": {"alias": "exp-bound", "threadId": "exp-bound", "workspaceRoot": "C:/proj", "hermesSessions": ["stored-1"], "lastActiveAt": old},
            "exp-proj": {"alias": "exp-proj", "threadId": "exp-proj", "workspaceRoot": "C:/proj", "hermesSessions": [], "lastActiveAt": old},
            "arch": {"alias": "arch", "threadId": "arch", "workspaceRoot": "C:/proj", "archived": True, "hermesSessions": [], "lastActiveAt": now},
            "child": {"alias": "child", "threadId": "thread:delegated-task:1", "parentThreadId": "cur", "lastActiveAt": now},
            "scratch": {"alias": "scratch", "threadId": "scratch", "workspaceRoot": "C:/proj/.t3/scratch", "hermesSessions": [], "lastActiveAt": now},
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

    def tearDown(self):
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
        with mock.patch.object(t3agents, "call_tool_sync", return_value=self._fake_caps()):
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
             mock.patch.object(t3agents, "call_tool_sync", return_value=self._fake_caps()):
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
        with mock.patch.object(t3agents, "call_tool_sync", return_value=only_full):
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

        with mock.patch.object(t3agents, "call_tool_sync", side_effect=fake_call):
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

        with mock.patch.object(t3agents, "call_tool_sync", side_effect=RuntimeError("t3 offline")):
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


if __name__ == "__main__":
    unittest.main()
