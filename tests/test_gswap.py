import base64
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import gswap


class GSwapTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        gacct_dir = self.home / ".config" / "google-accounts"
        self.env_patch = patch.dict(
            os.environ,
            {
                "GSWAP_DIR": str(self.home / ".local" / "share" / "gswap"),
                "AGY_SWAP_DIR": "",
                "GACCT_DIR": str(gacct_dir),
                "GACCT_SETTINGS": str(gacct_dir / "settings.json"),
                "GACCT_REGISTRY": str(gacct_dir / "accounts.json"),
                "AGYSWAP_CLIENT_ID": gswap.DEFAULT_CLIENT_ID,
                "AGYSWAP_CLIENT_SECRET": "GOCSPX-TestDummySecret1234567890123",
                "AGYSWAP_SKIP_KEYRING": "1",
                "GSWAP_SIMPLE_MENU": "1",
                "GSWAP_LANG": "",
                "LC_ALL": "C",
                "LC_MESSAGES": "C",
                "LANGUAGE": "",
                "LANG": "C",
            },
        )
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)
        gswap.set_lang(None)
        gswap._RAW_KEY_PENDING.clear()
        self.addCleanup(lambda: gswap.set_lang(None))

    def sample_token(self, refresh: str, access: str = "ya29.test", email: str | None = None):
        doc = {
            "token": access,
            "refresh_token": refresh,
            "token_uri": gswap.TOKEN_URI,
            "client_id": gswap.DEFAULT_CLIENT_ID,
            "client_secret": "GOCSPX-TestDummySecret1234567890123",
            "scopes": list(gswap.DEFAULT_SCOPES),
            "expiry": "2099-01-01T00:00:00Z",
        }
        if email:
            doc["email"] = email
        return doc

    AGY_QUOTA = (
        "Gemini Models\tWeekly Limit Remaining\t60%\t2026-11-04T18:50:12Z\n"
        "Gemini Models\tFive Hour Limit Remaining\t100%\t2026-11-01T12:11:23Z\n"
        "Claude and GPT models\tWeekly Limit Remaining\t92%\t2026-11-04T22:45:46Z\n"
        "Claude and GPT models\tFive Hour Limit Remaining\tdisabled\t\n"
    )

    def test_agy_cli_quota_parsed_and_read_in_isolated_home(self):
        groups = gswap.parse_agy_cli_quota(self.AGY_QUOTA)
        self.assertEqual([g["name"] for g in groups], ["Gemini Models", "Claude and GPT models"])
        self.assertEqual(groups[0]["windows"]["weekly"]["used_percent"], 40.0)
        self.assertTrue(groups[1]["windows"]["5h"]["disabled"])
        self.assertEqual(gswap.gemini_headroom({"groups": groups}), 60.0)
        live = gswap.cli_token_path(self.home)
        live.parent.mkdir(parents=True)
        live.write_text("LIVE")
        agy = self.home / "bin" / "agy"
        agy.parent.mkdir()
        agy.write_text("#!/bin/sh\n")
        seen = {}

        def run(argv, **kw):
            fake = Path(kw["env"]["HOME"])
            seen["home"] = fake
            seen["token"] = json.loads(gswap.cli_token_path(fake).read_text())["token"]["refresh_token"]
            self.assertTrue(gswap.cli_marker_path(fake).exists(), "keyring must be bypassed")
            self.assertNotIn("DBUS_SESSION_BUS_ADDRESS", kw["env"])
            self.assertEqual(argv[1:], ["-p", "/quota"])
            return gswap.subprocess.CompletedProcess(argv, 0, self.AGY_QUOTA, "")

        with patch.dict(os.environ, {"AGY_BIN": str(agy), "DBUS_SESSION_BUS_ADDRESS": "unix:x"}), \
             patch.object(gswap.subprocess, "run", side_effect=run):
            got = gswap.agy_cli_quota_groups(self.sample_token("1//slot-b"), home=self.home)
        self.assertEqual(got, groups)
        self.assertEqual(seen["token"], "1//slot-b")
        self.assertNotEqual(seen["home"], self.home)
        self.assertFalse(seen["home"].exists(), "temporary HOME removed")
        self.assertEqual(live.read_text(), "LIVE", "live agy login untouched")

    def test_quota_falls_back_to_summary_without_flash_gemini(self):
        def urlopen(req, timeout=0):
            url = req.full_url
            body = ({"paidTier": {"name": "Google AI Ultra"}, "cloudaicompanionProject": "p"} if "loadCodeAssist" in url else
                    {"groups": [{"displayName": "Claude and GPT models", "buckets": [
                        {"window": "weekly", "remainingFraction": 0.92, "resetTime": "2026-11-04T22:45:46Z"}]}]}
                    if "retrieveUserQuotaSummary" in url else self.fail("fetchAvailableModels must not be used: " + url))
            class R:
                def __enter__(s): return s
                def __exit__(s, *a): return False
                def read(s): return json.dumps(body).encode()
            return R()
        with patch.object(gswap, "agy_cli_quota_groups", side_effect=gswap.AgySwapError("agy missing")), \
             patch.object(gswap.urllib.request, "urlopen", side_effect=urlopen):
            _, info = gswap.fetch_quota_summary(self.sample_token("1//x"), home=self.home)
        self.assertEqual([g["name"] for g in info["groups"]], ["Claude and GPT models"])
        self.assertEqual(info["source"], "code-assist-summary")
        self.assertIn("agy missing", info["gemini_error"])
        self.assertIsNone(gswap.gemini_headroom(info), "unknown Gemini is neither 0 nor full")

    def test_best_switches_only_when_another_slot_has_more_gemini(self):
        def status(active):
            rows = [{"slot": 1, "email": "a@x", "active": active == 1,   # 20%：已进最后一段
                     "quota": {"groups": gswap.parse_agy_cli_quota(self.AGY_QUOTA.replace("60%", "20%"))}},
                    {"slot": 2, "email": "b@x", "active": active == 2,
                     "quota": {"groups": gswap.parse_agy_cli_quota(self.AGY_QUOTA.replace("60%", "95%"))}},
                    {"slot": 3, "email": "c@x", "active": False, "quota_error": "boom"}]
            for r in rows:
                r["gemini_headroom"] = gswap.gemini_headroom(r.get("quota"))
            return {"accounts": rows}
        with patch.object(gswap, "collect_status", return_value=status(2)), \
             patch.object(gswap, "switch_to", side_effect=AssertionError("already best")):
            self.assertEqual(gswap.switch_best(home=self.home), 0)
        with patch.object(gswap, "collect_status", return_value=status(1)), \
             patch.object(gswap, "switch_to", return_value={"slot": 2, "email": "b@x", "alias": "b"}) as sw:
            self.assertEqual(gswap.switch_best(home=self.home), 0)
        sw.assert_called_once_with("2", home=self.home)
        with patch.object(gswap, "collect_status", return_value={"accounts": [{"slot": 1, "active": True, "quota_error": "x"}]}):
            self.assertEqual(gswap.switch_best(home=self.home), 1)

    def test_best_two_phase_expiring_high_sticky_low_pace_and_blocked(self):
        # 11-01 两段式（与 Codex 规则一致）。
        now = gswap.dt.datetime(2026, 11, 1, 9, 0, tzinfo=gswap.dt.timezone.utc)
        def q(week, week_reset, five=100, five_reset="2026-11-01T12:00:00Z"):
            return {"groups": [{"name": "Gemini Models", "windows": {
                "weekly": gswap._quota_window(week, week_reset), "5h": gswap._quota_window(five, five_reset)}}]}
        def row(slot, active, quota):
            return {"slot": slot, "email": f"{slot}@x", "active": active, "quota": quota}
        cur = row(2, True, q(95, "2026-11-07T09:00:00Z"))
        sooner = row(1, False, q(59, "2026-11-04T18:00:00Z"))
        self.assertEqual(gswap.best_slot([sooner, row(2, False, cur["quota"])], now)["slot"], 1, "高余额段：先重置的先用")
        self.assertEqual(gswap.best_slot([sooner, cur], now)["slot"], 1, "当前号更晚重置：先用临期的高余额号")
        self.assertEqual(sooner["score"]["stage"], "high")
        lead = row(1, True, q(31, "2026-11-04T18:00:00Z"))
        full = row(2, False, q(100, "2026-11-07T09:00:00Z"))
        self.assertEqual(gswap.best_slot([lead, full], now)["slot"], 1, "临期号还在 30% 以上：不因对方更满而换")
        lead["quota"] = q(29, "2026-11-04T18:00:00Z")
        self.assertEqual(gswap.best_slot([lead, full], now)["slot"], 2, "跌破 30%：换到高余额号")
        expiring = row(1, False, q(12, "2026-11-01T20:00:00Z"))
        self.assertEqual(gswap.best_slot([expiring, row(2, True, q(95, "2026-11-07T09:00:00Z"))], now)["slot"], 1,
                         "24h 内重置且有余额：先用")
        blocked = row(1, False, q(80, "2026-11-02T20:00:00Z", five=3, five_reset="2026-11-01T12:00:00Z"))
        self.assertEqual(gswap.best_slot([blocked, row(2, True, q(40, "2026-11-07T09:00:00Z"))], now)["slot"], 2,
                         "5h 用完且 3 小时后才恢复：暂不可用")
        a_low = row(1, True, q(20, "2026-11-06T09:00:00Z"))      # 4/天
        b_low = row(2, False, q(25, "2026-11-07T09:00:00Z"))     # 4.2/天，更晚重置、只高 4%
        self.assertEqual(gswap.best_slot([a_low, b_low], now)["slot"], 1, "最后一段：更晚重置差距不足 10% 不换")
        b_low["quota"] = q(22, "2026-11-05T09:00:00Z")           # 5.5/天，更早重置
        self.assertEqual(gswap.best_slot([a_low, b_low], now)["slot"], 2, "最后一段：更早重置且节奏不低就换")
        self.assertIn("last stretch", gswap.score_reason(b_low))

    def test_auto_switch_skips_while_background_agy_runs_and_logs(self):
        ps = ("  10 /home/x/.local/bin/agy --output-format stream-json --input-format stream-json --model m\n"
              "  11 /home/x/.local/bin/agy -p /quota\n  12 /home/x/.local/bin/agy --model m --effort medium\n")
        with patch.object(gswap.subprocess, "run", return_value=gswap.subprocess.CompletedProcess([], 0, ps, "")):
            self.assertEqual(gswap.busy_agy_tasks(self.home), ["agy pid 10"], "交互终端与额度查询不算占用")
        def pair(a_pct):
            return {"accounts": [
                {"slot": 1, "email": "a@x", "active": True, "quota": {"groups": gswap.parse_agy_cli_quota(self.AGY_QUOTA.replace("60%", f"{a_pct}%"))}},
                {"slot": 2, "email": "b@x", "active": False, "quota": {"groups": gswap.parse_agy_cli_quota(self.AGY_QUOTA.replace("60%", "95%"))}}]}
        with patch.object(gswap, "busy_agy_tasks", return_value=["agy pid 10"]), \
             patch.object(gswap, "collect_status", return_value=pair(25)), \
             patch.object(gswap, "switch_to", side_effect=AssertionError("busy, 25%>=20%: no switch")):
            self.assertEqual(gswap.auto_switch(home=self.home), 0)
        with patch.object(gswap, "busy_agy_tasks", return_value=["agy pid 10"]), \
             patch.object(gswap, "collect_status", return_value=pair(15)), \
             patch.object(gswap, "switch_to", return_value={"slot": 2, "email": "b@x", "alias": "b"}) as fsw:
            self.assertEqual(gswap.auto_switch(home=self.home), 0)
        fsw.assert_called_once_with("2", home=self.home)
        rows = {"accounts": [
            {"slot": 1, "email": "a@x", "active": True, "quota": {"groups": gswap.parse_agy_cli_quota(self.AGY_QUOTA.replace("60%", "20%"))}},
            {"slot": 2, "email": "b@x", "active": False, "quota": {"groups": gswap.parse_agy_cli_quota(self.AGY_QUOTA.replace("60%", "95%"))}}]}
        with patch.object(gswap, "busy_agy_tasks", return_value=[]), \
             patch.object(gswap, "collect_status", return_value=rows), \
             patch.object(gswap, "switch_to", return_value={"slot": 2, "email": "b@x", "alias": "b"}) as sw:
            self.assertEqual(gswap.auto_switch(home=self.home), 0)
        sw.assert_called_once_with("2", home=self.home)
        log = [json.loads(l) for l in (gswap.swap_dir(self.home) / "auto.jsonl").read_text().splitlines()]
        self.assertEqual([r["action"] for r in log], ["skip_busy", "switched", "switched"])
        self.assertIn("forced_busy", log[1])
        self.assertEqual(log[2]["to"], "b@x")

    def test_parse_json_and_base64_and_antigravity_tools_nested(self):
        raw = self.sample_token("1//refresh-a", email="alice@example.com")
        parsed1 = gswap.parse_token_blob(json.dumps(raw))
        self.assertEqual(parsed1["refresh_token"], "1//refresh-a")
        self.assertEqual(parsed1["email"], "alice@example.com")

        b64 = base64.b64encode(json.dumps(raw).encode("utf-8")).decode("ascii")
        parsed2 = gswap.parse_token_blob(b64)
        self.assertEqual(parsed2["refresh_token"], "1//refresh-a")

        nested = {
            "email": "bob@example.com",
            "token": {
                "access_token": "ya29.nested",
                "refresh_token": "1//refresh-b",
            },
        }
        parsed3 = gswap.parse_token_blob(nested)
        self.assertEqual(parsed3["email"], "bob@example.com")
        self.assertEqual(parsed3["token"], "ya29.nested")
        self.assertEqual(parsed3["refresh_token"], "1//refresh-b")

    def test_upsert_and_switch_rotates_and_updates_markers(self):
        t1 = self.sample_token("1//r1", "ya29.a1", "alice@example.com")
        t2 = self.sample_token("1//r2", "ya29.a2", "bob@example.com")

        n1, e1, new1 = gswap.upsert_account(t1, home=self.home, make_active=True)
        n2, e2, new2 = gswap.upsert_account(t2, home=self.home, make_active=False)
        self.assertEqual((n1, e1, new1), (1, "alice@example.com", True))
        self.assertEqual((n2, e2, new2), (2, "bob@example.com", True))

        gswap.sync_live_stores(t1, home=self.home)
        self.assertTrue(gswap.cli_token_path(self.home).is_file())
        self.assertEqual(gswap.cli_token_path(self.home).stat().st_mode & 0o777, 0o400)
        self.assertTrue(gswap.standalone_token_path(self.home).is_file())
        self.assertEqual(gswap.standalone_token_path(self.home).stat().st_mode & 0o777, 0o400)
        self.assertTrue(gswap.cli_marker_path(self.home).is_file())
        self.assertTrue(gswap.standalone_marker_path(self.home).is_file())

        # Rotate with no target -> switches from 1 to 2
        res = gswap.switch_to(None, home=self.home)
        self.assertEqual(res["slot"], 2)
        self.assertEqual(res["email"], "bob@example.com")
        live = json.loads(gswap.cli_token_path(self.home).read_text(encoding="utf-8"))
        self.assertEqual(live["token"]["refresh_token"], "1//r2")
        self.assertEqual(live["token"]["token_type"], "Bearer")
        self.assertEqual(live["auth_method"], "consumer")
        self.assertEqual(live["id_token_email"], "bob@example.com")

        # Rotate again -> back to 1
        res2 = gswap.switch_to(None, home=self.home)
        self.assertEqual(res2["slot"], 1)
        self.assertEqual(res2["email"], "alice@example.com")

        # Switch by alias / email prefix
        res3 = gswap.switch_to("bob", home=self.home)
        self.assertEqual(res3["slot"], 2)

    def test_live_refreshed_token_saved_back_before_switch(self):
        t1 = self.sample_token("1//r1", "ya29.old", "alice@example.com")
        t2 = self.sample_token("1//r2", "ya29.two", "bob@example.com")
        gswap.upsert_account(t1, home=self.home, make_active=True)
        gswap.upsert_account(t2, home=self.home, make_active=False)
        gswap.sync_live_stores(t1, home=self.home)

        # Simulate agy CLI refreshing the live token file in-place
        refreshed = dict(t1)
        refreshed["token"] = "ya29.new-from-cli"
        gswap.atomic_write_json(gswap.cli_token_path(self.home), gswap.clean_cli_token_payload(refreshed, self.home))

        gswap.switch_to("2", home=self.home)
        saved_slot_1 = gswap.load_slot_token(1, "alice@example.com", home=self.home)
        self.assertEqual(saved_slot_1["token"], "ya29.new-from-cli")

    def test_remove_slot_updates_sequence(self):
        t1 = self.sample_token("1//r1", "ya29.a1", "alice@example.com")
        t2 = self.sample_token("1//r2", "ya29.a2", "bob@example.com")
        gswap.upsert_account(t1, home=self.home, make_active=True)
        gswap.upsert_account(t2, home=self.home, make_active=False)

        removed = gswap.remove_slot("alice", home=self.home)
        self.assertEqual(removed["removed_slot"], 1)
        seq = gswap.load_sequence(self.home)
        self.assertEqual(seq["sequence"], [2])
        self.assertEqual(seq["activeAccountNumber"], 2)

    def test_unified_gacct_registry_and_gcloud_switch(self):
        reg_path = gswap.gacct_registry_path(self.home)
        gcloud_dir = self.home / ".config" / "gcloud-test"
        train_pool_file = self.home / ".config" / "train-pool" / "colab_accounts.json"
        gswap.atomic_write_json(
            gswap.gacct_settings_path(self.home),
            {"train_pool_registry": str(train_pool_file)},
        )
        gswap.atomic_write_json(
            reg_path,
            [
                {
                    "id": "default",
                    "email": "primary@example.com",
                    "colab": {
                        "adc": str(self.home / "adc-default.json"),
                        "sessions": str(self.home / "sessions-default.json"),
                        "max_per_gpu": 3,
                        "train_pool": True,
                    },
                    "drive": {"rclone_config": str(self.home / "rclone.conf"), "remote": "gd-main"},
                    "gcloud": {
                        "config_dir": str(gcloud_dir),
                        "configuration": "main-cfg",
                        "project": "demo-project-1",
                    },
                },
                {
                    "id": "second",
                    "email": "alice@example.com",
                    "colab": {
                        "adc": str(self.home / "adc-second.json"),
                        "sessions": str(self.home / "sessions-second.json"),
                        "max_per_gpu": 2,
                        "train_pool": True,
                    },
                    "drive": {"rclone_config": str(self.home / "rclone.conf"), "remote": "gd-second"},
                    "gcloud": {
                        "config_dir": str(gcloud_dir),
                        "configuration": "second-cfg",
                        "project": None,
                    },
                },
            ],
        )

        t1 = self.sample_token("1//r1", "ya29.a1", "alice@example.com")
        t2 = self.sample_token("1//r2", "ya29.a2", "bob@example.com")
        gswap.upsert_account(t1, home=self.home, make_active=False)
        gswap.upsert_account(t2, home=self.home, make_active=True)

        merged = gswap.load_gacct_registry(home=self.home, sync_back=True)
        self.assertEqual(len(merged), 3)
        self.assertIsNone(merged[0].get("agy"))
        self.assertEqual(merged[1]["agy"]["slot"], 1)
        self.assertEqual(merged[2]["id"], "bob")
        self.assertEqual(merged[2]["agy"]["slot"], 2)

        # Switch both agy and gcloud to "second" (alice@example.com)
        rc = gswap.use_unified_account("second", "all", home=self.home)
        self.assertEqual(rc, 0)
        self.assertEqual(gswap.detect_active_gcloud_config(merged, home=self.home), "second-cfg")
        self.assertEqual(gswap.detect_active_slot(gswap.load_sequence(self.home), home=self.home), "1")

        # Sync train pool
        gswap.sync_trainpool(home=self.home)
        pool_rows = json.loads(train_pool_file.read_text(encoding="utf-8"))
        self.assertEqual([r["id"] for r in pool_rows], ["default", "second"])
        self.assertEqual(pool_rows[1]["max_per_gpu"], 2)

    def test_interactive_menu_rotates_and_exits(self):
        t1 = self.sample_token("1//r1", "ya29.a1", "alice@example.com")
        t2 = self.sample_token("1//r2", "ya29.a2", "bob@example.com")
        gswap.upsert_account(t1, home=self.home, make_active=True)
        gswap.upsert_account(t2, home=self.home, make_active=False)
        gswap.sync_live_stores(t1, home=self.home)

        # Choose "2" (switch to bob), then "q" (quit)
        with patch("builtins.input", side_effect=["2", "q"]):
            rc = gswap.interactive_menu(home=self.home)
        self.assertEqual(rc, 0)
        self.assertEqual(gswap.detect_active_slot(gswap.load_sequence(self.home), home=self.home), "2")

    @unittest.skipUnless(hasattr(os, "openpty"), "POSIX pty required")
    def test_pty_arrow_keys_do_not_trigger_esc(self):
        import pty

        master_fd, slave_fd = pty.openpty()
        try:
            # 1. Standard CSI Down arrow in one packet
            os.write(master_fd, b"\x1b[B")
            self.assertEqual(gswap._read_raw_key(slave_fd), "DOWN")

            # 2. Standard CSI Up arrow split across two packets
            os.write(master_fd, b"\x1b")
            os.write(master_fd, b"[A")
            self.assertEqual(gswap._read_raw_key(slave_fd), "UP")

            # 3. Application-cursor-mode Down arrow (SS3)
            os.write(master_fd, b"\x1bOB")
            self.assertEqual(gswap._read_raw_key(slave_fd), "DOWN")

            # 4. Enter key
            os.write(master_fd, b"\r")
            self.assertEqual(gswap._read_raw_key(slave_fd), "ENTER")

            # 5. Esc followed immediately by 'q' preserves 'q' for the next read
            os.write(master_fd, b"\x1bq")
            self.assertEqual(gswap._read_raw_key(slave_fd), "ESC")
            self.assertEqual(gswap._read_raw_key(slave_fd), "q")

            # 6. Full select_from_menu with Down arrow + Down arrow + Enter -> selects 3rd option ("3")
            with patch.dict(os.environ, {"GSWAP_SIMPLE_MENU": "0"}), patch(
                "sys.stdin.isatty", return_value=True
            ), patch("sys.stdout.isatty", return_value=True), patch(
                "sys.stdin.fileno", return_value=slave_fd
            ):
                os.write(master_fd, b"\x1b[B\x1b[B\r")
                chosen = gswap.select_from_menu(
                    "Test Menu",
                    [("1", "First"), ("2", "Second"), ("3", "Third"), ("q", "Quit")],
                    home=self.home,
                )
                self.assertEqual(chosen, "3")
        finally:
            os.close(master_fd)
            os.close(slave_fd)

    def test_i18n_zh_and_en_and_menu_lang_switch(self):
        import io
        from contextlib import redirect_stdout

        t1 = self.sample_token("1//r1", "ya29.a1", "alice@example.com")
        gswap.upsert_account(t1, home=self.home, make_active=True)

        # Save language as 'zh' and verify Chinese output
        gswap.save_lang_setting("zh", home=self.home)
        self.assertEqual(gswap.get_lang(self.home), "zh")
        buf_zh = io.StringIO()
        with redirect_stdout(buf_zh):
            gswap.print_unified_status(include_quota=False, home=self.home)
        self.assertIn("[AGY激活]", buf_zh.getvalue())

        # Switch language to 'en' via interactive menu (More -> 'l' -> 'q')
        gswap.set_lang(None)
        with patch("builtins.input", side_effect=["m", "l", "q"]):
            rc = gswap.interactive_menu(home=self.home)
        self.assertEqual(rc, 0)
        self.assertEqual(gswap.get_lang(self.home), "en")

        buf_en = io.StringIO()
        with redirect_stdout(buf_en):
            gswap.print_unified_status(include_quota=False, home=self.home)
        self.assertIn("[AGY Active]", buf_en.getvalue())

    def test_codex_review_edge_cases(self):
        # 1. _strip_lang_flags preserves downstream -L for rclone/drive and rejects invalid --lang
        rest = gswap._strip_lang_flags(["-L", "en", "second", "drive", "copy", "-L", ":src", ":dst"])
        self.assertEqual(gswap.get_lang(self.home), "en")
        self.assertEqual(rest, ["second", "drive", "copy", "-L", ":src", ":dst"])
        with self.assertRaises(gswap.AgySwapError):
            gswap._strip_lang_flags(["--lang", "fr"])

        # 2. save_lang_setting refuses to overwrite malformed settings.json
        spath = gswap.gacct_settings_path(self.home)
        spath.parent.mkdir(parents=True, exist_ok=True)
        spath.write_text("{corrupt-json", encoding="utf-8")
        with self.assertRaises(gswap.AgySwapError):
            gswap.save_lang_setting("zh", home=self.home)
        self.assertEqual(spath.read_text(encoding="utf-8"), "{corrupt-json")
        spath.unlink()

        # 3. remove_slot syncs new active account to live store; unmanaged live token returns None
        t1 = self.sample_token("1//r1", "ya29.a1", "alice@example.com")
        t2 = self.sample_token("1//r2", "ya29.a2", "bob@example.com")
        gswap.upsert_account(t1, home=self.home, make_active=True)
        gswap.upsert_account(t2, home=self.home, make_active=False)
        gswap.sync_live_stores(t1, home=self.home)
        gswap.remove_slot("1", home=self.home)
        live = gswap.read_live_cli_token(self.home)
        self.assertEqual(live["email"], "bob@example.com")

        # Write an unmanaged live token on disk -> detect_active_slot returns None
        t_other = self.sample_token("1//r3", "ya29.a3", "stranger@example.com")
        gswap.sync_live_stores(t_other, home=self.home)
        self.assertIsNone(gswap.detect_active_slot(gswap.load_sequence(self.home), home=self.home))

        # 4. use_unified_account rejects invalid service or gcloud switch for AGY-only account
        with self.assertRaises(gswap.AgySwapError):
            gswap.use_unified_account("bob", "invalid-svc", home=self.home)
        with self.assertRaises(gswap.AgySwapError):
            gswap.use_unified_account(None, "gcloud", home=self.home)

    def test_cli_subprocess_status_use_and_trainpool(self):
        import subprocess

        gswap_py = Path(gswap.__file__).resolve()
        env = {**os.environ, "HOME": str(self.home)}
        gcloud_dir = self.home / ".config" / "gcloud"
        train_pool = self.home / ".config" / "train-pool" / "colab_accounts.json"
        gswap.atomic_write_json(gswap.gacct_settings_path(self.home), {"train_pool_registry": str(train_pool)})
        gswap.atomic_write_json(
            gswap.gacct_registry_path(self.home),
            [
                {
                    "id": "primary",
                    "email": "alice@example.com",
                    "colab": {
                        "adc": str(self.home / "adc-a.json"),
                        "sessions": str(self.home / "sess-a.json"),
                        "max_per_gpu": 3,
                        "train_pool": True,
                    },
                    "gcloud": {"config_dir": str(gcloud_dir), "configuration": "alice-cfg", "project": "p1"},
                },
                {
                    "id": "second",
                    "email": "bob@example.com",
                    "gcloud": {"config_dir": str(gcloud_dir), "configuration": "bob-cfg", "project": None},
                },
            ],
        )
        gswap.upsert_account(self.sample_token("1//r1", "ya29.a1", "alice@example.com"), home=self.home, make_active=True)
        gswap.upsert_account(self.sample_token("1//r2", "ya29.a2", "bob@example.com"), home=self.home, make_active=False)

        def run(*args: str):
            return subprocess.run(
                [sys.executable, str(gswap_py), *args],
                env=env,
                capture_output=True,
                text=True,
                timeout=15,
            )

        res_help = run("--help")
        self.assertEqual(res_help.returncode, 0)
        self.assertIn("gswap status|quota", res_help.stdout)

        res_status = run("status", "--json")
        self.assertEqual(res_status.returncode, 0)
        payload = json.loads(res_status.stdout)
        self.assertEqual([a["id"] for a in payload["accounts"]], ["primary", "second"])
        self.assertTrue(payload["accounts"][0]["active_agy"])

        res_use = run("use", "second", "all")
        self.assertEqual(res_use.returncode, 0)
        self.assertIn("agy(slot#2)", res_use.stdout)
        self.assertIn("gcloud(bob-cfg)", res_use.stdout)
        self.assertEqual((gcloud_dir / "active_config").read_text(encoding="utf-8").strip(), "bob-cfg")

        res_short = run("primary")
        self.assertEqual(res_short.returncode, 0)
        self.assertIn("gcloud(alice-cfg)", res_short.stdout)

        res_pool = run("sync-trainpool")
        self.assertEqual(res_pool.returncode, 0)
        self.assertEqual([r["id"] for r in json.loads(train_pool.read_text(encoding="utf-8"))], ["primary"])

        self.assertNotEqual(run("nonexistent-acct").returncode, 0)
        self.assertNotEqual(run("primary", "nonexistent-svc").returncode, 0)
        self.assertEqual(run("--lang", "fr", "status").returncode, 1)

    def test_unified_status_with_quota_persists_refreshed_token_and_recommends(self):
        import io
        from contextlib import redirect_stdout

        gswap.atomic_write_json(
            gswap.gacct_registry_path(self.home),
            [
                {
                    "id": "alice",
                    "email": "alice@example.com",
                    "colab": {
                        "adc": str(self.home / "adc-a.json"),
                        "sessions": str(self.home / "sess-a.json"),
                        "train_pool": False,
                    },
                },
                {"id": "bob", "email": "bob@example.com"},
            ],
        )
        t1 = self.sample_token("1//r1", "ya29.old-a1", "alice@example.com")
        t2 = self.sample_token("1//r2", "ya29.a2", "bob@example.com")
        gswap.upsert_account(t1, home=self.home, make_active=True)
        gswap.upsert_account(t2, home=self.home, make_active=False)
        gswap.sync_live_stores(t1, home=self.home)

        def fake_fetch(doc, home=None, timeout=12):
            if doc["email"] == "alice@example.com":
                refreshed = dict(doc, token="ya29.refreshed-a1")
                groups = gswap.parse_agy_cli_quota(self.AGY_QUOTA.replace("60%", "20%"))
                return refreshed, {"tier": "Pro", "project": "p1", "groups": groups, "source": "agy-cli"}
            groups = gswap.parse_agy_cli_quota(self.AGY_QUOTA.replace("60%", "95%"))
            return dict(doc), {"tier": "Ultra", "project": "p2", "groups": groups, "source": "agy-cli"}

        fake_colab = {"balance_cu": 42.5, "rate": "0/hr", "active_assignments": 1}

        buf_txt = io.StringIO()
        buf_json = io.StringIO()
        with patch.object(gswap, "fetch_quota_summary", side_effect=fake_fetch), patch.object(
            gswap, "fetch_colab_usage_summary", return_value=fake_colab
        ):
            with redirect_stdout(buf_txt):
                rc_txt = gswap.print_unified_status(include_quota=True, as_json=False, home=self.home)
            with redirect_stdout(buf_json):
                rc_json = gswap.print_unified_status(include_quota=True, as_json=True, home=self.home)

        self.assertEqual((rc_txt, rc_json), (0, 0))
        self.assertIn("42.50 CU", buf_txt.getvalue())
        self.assertIn("Recommended AGY account: bob@example.com", buf_txt.getvalue())
        data = json.loads(buf_json.getvalue())
        self.assertEqual(data["recommended_agy_email"], "bob@example.com")
        self.assertEqual(data["accounts"][0]["gemini_headroom"], 20.0)
        self.assertEqual(data["accounts"][1]["gemini_headroom"], 95.0)
        self.assertEqual(gswap.load_slot_token(1, "alice@example.com", home=self.home)["token"], "ya29.refreshed-a1")
        self.assertEqual(gswap.read_live_cli_token(self.home)["token"], "ya29.refreshed-a1")

    def test_discover_oauth_client_prefers_near_id_and_caches(self):
        fake_agy = self.home / ".local" / "bin" / "agy"
        fake_agy.parent.mkdir(parents=True, exist_ok=True)
        far_secret = b"GOCSPX-" + b"A" * 28
        near_secret = b"GOCSPX-" + b"B" * 28
        blob = far_secret + (b"\x00" * 10000) + gswap.DEFAULT_CLIENT_ID.encode("ascii") + b"..." + near_secret
        fake_agy.write_bytes(blob)

        with patch.dict(os.environ, {"AGYSWAP_CLIENT_ID": "", "AGYSWAP_CLIENT_SECRET": ""}), patch.object(
            gswap.shutil, "which", return_value=str(fake_agy)
        ):
            cid, sec = gswap.discover_oauth_client(self.home)
        self.assertEqual(cid, gswap.DEFAULT_CLIENT_ID)
        self.assertEqual(sec, near_secret.decode("ascii"))

        # Subsequent call reads from cache even after binary disappears
        fake_agy.unlink()
        with patch.dict(os.environ, {"AGYSWAP_CLIENT_ID": "", "AGYSWAP_CLIENT_SECRET": ""}), patch.object(
            gswap.shutil, "which", return_value=None
        ):
            cid2, sec2 = gswap.discover_oauth_client(self.home)
        self.assertEqual((cid2, sec2), (gswap.DEFAULT_CLIENT_ID, near_secret.decode("ascii")))

    def test_login_service_gcloud_drive_and_agy_rollback(self):
        gswap.atomic_write_json(
            gswap.gacct_registry_path(self.home),
            [{"id": "alice", "email": "alice@example.com"}],
        )
        calls = []

        def fake_run(cmd, **kw):
            calls.append(cmd)
            if "listremotes" in cmd:
                return gswap.subprocess.CompletedProcess(cmd, 0, "", "")
            return gswap.subprocess.CompletedProcess(cmd, 0, "", "")

        with patch.object(gswap.subprocess, "run", side_effect=fake_run):
            self.assertEqual(gswap.login_service("alice", "gcloud", home=self.home), 0)
            self.assertEqual(gswap.login_service("alice", "drive", home=self.home), 0)

        reg = gswap.load_gacct_registry(self.home)
        self.assertEqual(reg[0]["gcloud"]["configuration"], "alice")
        self.assertEqual(reg[0]["drive"]["remote"], "gd-alice")

        # AGY login with wrong email rolls back to previous live token
        prev = self.sample_token("1//prev", "ya29.prev", "prev@example.com")
        wrong = self.sample_token("1//wrong", "ya29.wrong", "other@example.com")
        gswap.sync_live_stores(prev, home=self.home)

        def fake_agy_login(cmd, **kw):
            if cmd == ["agy", "login"]:
                gswap.atomic_write_json(
                    gswap.cli_token_path(self.home),
                    gswap.clean_cli_token_payload(wrong, self.home),
                    mode=0o600,
                )
            return gswap.subprocess.CompletedProcess(cmd, 0, "", "")

        with patch.object(gswap.subprocess, "run", side_effect=fake_agy_login), patch.object(
            gswap, "resolve_token_and_email", return_value=(wrong, "other@example.com")
        ):
            rc = gswap.login_service("alice", "agy", home=self.home)
        self.assertEqual(rc, 1)
        self.assertEqual(gswap.read_live_cli_token(self.home)["refresh_token"], "1//prev")

    def test_interactive_menu_more_and_discover_subflows(self):
        gcloud_dir = self.home / ".config" / "gcloud"
        train_pool = self.home / ".config" / "train-pool" / "colab_accounts.json"
        gswap.atomic_write_json(gswap.gacct_settings_path(self.home), {"train_pool_registry": str(train_pool)})
        gswap.atomic_write_json(
            gswap.gacct_registry_path(self.home),
            [
                {
                    "id": "alice",
                    "email": "alice@example.com",
                    "colab": {"adc": str(self.home / "adc-a.json"), "sessions": str(self.home / "s-a.json"), "train_pool": True},
                    "gcloud": {"config_dir": str(gcloud_dir), "configuration": "alice-cfg", "project": None},
                },
                {
                    "id": "bob",
                    "email": "bob@example.com",
                    "gcloud": {"config_dir": str(gcloud_dir), "configuration": "bob-cfg", "project": None},
                },
            ],
        )
        t1 = self.sample_token("1//r1", "ya29.a1", "alice@example.com")
        gswap.sync_live_stores(t1, home=self.home)

        # Discover local live AGY token (n -> d), switch gcloud (m -> 2 -> 2), sync trainpool (m -> 5),
        # cancel remove (m -> 4 -> 1 -> b), then confirm remove (m -> 4 -> 1 -> y), quit (q)
        with patch.dict(os.environ, {"HOME": str(self.home)}), patch.object(
            gswap, "read_keyring_token", return_value=None
        ), patch("builtins.input", side_effect=["n", "d", "m", "2", "2", "m", "5", "m", "4", "1", "b", "m", "4", "1", "y", "q"]):
            rc = gswap.interactive_menu(home=self.home)

        self.assertEqual(rc, 0)
        self.assertEqual((gcloud_dir / "active_config").read_text(encoding="utf-8").strip(), "bob-cfg")
        self.assertEqual([r["id"] for r in json.loads(train_pool.read_text(encoding="utf-8"))], ["alice"])
        self.assertEqual(gswap.load_sequence(self.home)["sequence"], [])


if __name__ == "__main__":
    unittest.main()
