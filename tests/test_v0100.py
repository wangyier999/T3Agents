"""T3Agents v0.10.0 unit tests (stdlib unittest; temporary profiles only)."""
from __future__ import annotations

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

    def test_default_full_access_and_free_selection(self):
        self.assertEqual(core.DEFAULT_RUNTIME_MODE, "full-access")
        providers = core.format_providers({"providers": [_provider()]})
        sel = core.resolve_dispatch_selection(providers)
        self.assertEqual(sel["runtimeMode"], "full-access")
        self.assertTrue(sel["elevated"])
        self.assertFalse(sel["requiresElevatedOptIn"])
        # full-access can be selected directly without allow_elevated / confirm_full_access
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
        self.assertEqual(sel7["runtimeMode"], "full-access")
        self.assertTrue(any(n.get("code") == "runtime_mode_fallback" for n in sel7.get("fallbackNotices") or []))

    def test_only_elevated_provider_uses_full_access_default(self):
        p = core.format_providers({"providers": [_provider(runtime_modes=["full-access"])]})
        sel = core.resolve_dispatch_selection(p)
        self.assertEqual(sel["runtimeMode"], "full-access")
        self.assertTrue(sel["elevated"])
        self.assertFalse(sel["requiresElevatedOptIn"])

    def test_profile_settings_and_configurable_default(self):
        self.assertTrue(core.is_profile_enabled())
        self.assertEqual(core.get_profile_settings()["defaultRuntimeMode"], "full-access")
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

    def test_legacy_profile_json_default_migrates_to_full_access(self):
        path = core.profile_file(self.home)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({
            "enabled": True,
            "allowFullAccess": False,
            "defaultRuntimeMode": "approval-required",
        }), encoding="utf-8")
        settings = core.get_profile_settings(self.home)
        self.assertEqual(settings["defaultRuntimeMode"], "full-access")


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
        for rel in ("README.md", "plugin.yaml", "dashboard/manifest.json", "skills/t3agents/SKILL.md"):
            text = (root / rel).read_text(encoding="utf-8")
            self.assertIn("0.10.0", text, rel)
            self.assertNotIn("0.9.3", text, rel)
        plugin_yaml = (root / "plugin.yaml").read_text(encoding="utf-8")
        self.assertIn("type: string", plugin_yaml)
        self.assertNotIn("type: enum", plugin_yaml)
        self.assertIn("default: full-access", plugin_yaml)
        self.assertNotIn("allow_full_access:", plugin_yaml)
        readme = (root / "README.md").read_text(encoding="utf-8")
        self.assertIn("loopback", readme.lower())
        self.assertNotIn("legacy_mcp", readme)
        self.assertIn("default_runtime_mode", readme)
        skill = (root / "skills/t3agents/SKILL.md").read_text(encoding="utf-8")
        self.assertIn("default_runtime_mode", skill)

    def test_privacy_and_banned_strings(self):
        root = Path(__file__).resolve().parent.parent
        shipped = (
            "core.py", "__init__.py", "dashboard/plugin_api.py", "desktop/plugin.js",
            "plugin.yaml", "README.md", "dashboard/manifest.json", "skills/t3agents/SKILL.md",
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


if __name__ == "__main__":
    unittest.main()
