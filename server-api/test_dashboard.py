"""Smoke tests, run in mock mode before every deploy:  MOCK=1 DATA_DIR=<tmp> python -m unittest -v"""
import json
import os
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request

os.environ.setdefault("MOCK", "1")
os.environ.setdefault("DATA_DIR", tempfile.mkdtemp())
os.environ["DASHBOARD_ADMIN_PIN"] = "4821"

import app  # noqa: E402
import incidents  # noqa: E402


class Pure(unittest.TestCase):
    def test_error_line_skips_info(self):
        lines = ["✅ [SYSTEM] Sentry Error Tracking: ENABLED", "INFO ready"]
        self.assertEqual(incidents.find_error(lines), (None, None))

    def test_traceback_final_exception(self):
        _, head = incidents.find_error(app.MOCK_TRACEBACK)
        self.assertEqual(head, "TypeError: Unknown option 'send_default_pii'")

    def test_redact(self):
        out = incidents.redact("token=abcdef123456 Bearer abc.def.ghi1234 https://u:pw@host/x")
        self.assertNotIn("abcdef123456", out)
        self.assertNotIn("abc.def.ghi1234", out)
        self.assertNotIn(":pw@", out)

    def test_normalize(self):
        self.assertEqual(incidents.normalize_error("Error 42 at 0xdeadbeef"), incidents.normalize_error("Error 7 at 0x1f"))

    def test_oneoff_and_manual_stop(self):
        c = {"name": "nice_mcnulty", "state": "exited", "ran_secs": 3, "labels": {}}
        self.assertTrue(app.is_oneoff(c))
        self.assertFalse(app.is_oneoff(dict(c, name="crashtest")))
        self.assertTrue(app.stopped_by_user({"name": "x", "state": "exited", "restart_policy": "unless-stopped"}, []))
        ev = [{"ts": 10, "action": "kill", "name": "x"}, {"ts": 11, "action": "die", "name": "x"}]
        self.assertTrue(app.stopped_by_user({"name": "x", "state": "exited"}, ev))
        self.assertFalse(app.stopped_by_user({"name": "x", "state": "exited"}, ev[1:]))  # crashed by itself
        self.assertFalse(app.stopped_by_user({"name": "x", "state": "exited", "restart_policy": "always",
                                              "state_error": "port is already allocated"}, []))  # failed to start

    def test_events_deduplicated(self):
        e = {"ts": 123.5, "action": "die", "name": "dup-test", "exit": "1"}
        app.remember_events([e, dict(e)])
        app.remember_events([dict(e)])
        self.assertEqual(sum(1 for x in app.RECENT_EVENTS if x["name"] == "dup-test"), 1)

    def test_corrupt_db_recovers(self):
        d = tempfile.mkdtemp()
        with open(os.path.join(d, "incidents.db"), "wb") as f:
            f.write(b"this is not a database" * 100)
        s = incidents.Store(d)
        self.assertEqual(s.count(), 0)
        self.assertTrue(any(n.startswith("incidents.db.corrupt-") for n in os.listdir(d)))
        s.close()

    def test_no_false_resolve_while_blind(self):
        class N:
            enabled = True
            sent = []

            def send(self, *a):
                self.sent.append(a)
                return True
        m = incidents.Monitor(incidents.Store(None), N(), lambda p: {"summary": "s", "evidence": {}, "logs": ""})
        p = {"key": "oom:y", "kind": "container", "type": "oom", "target": "y", "level": "🔴", "priority": "urgent",
             "title": "y ran out of memory", "detail": "killed", "immediate": True, "fingerprint": "f"}
        m.tick([p], 1000)
        for t in (1100, 1200, 1300):  # Docker unreachable: the problem "disappears", but we can't see
            m.tick([], t, hold_kinds={"container"})
        self.assertEqual(len(m.store.open_incidents()), 1)
        for t in (1400, 1500):  # visible again and really gone: resolves
            m.tick([], t)
        self.assertEqual(len(m.store.open_incidents()), 0)

    def test_monitor_survives_capture_failure(self):
        sent = []

        class N:
            enabled = True

            def send(self, *a):
                sent.append(a)
                return True

        def boom(p):
            raise RuntimeError("docker gone")
        m = incidents.Monitor(incidents.Store(None), N(), boom)
        p = {"key": "oom:x", "kind": "container", "type": "oom", "target": "x", "level": "🔴", "priority": "urgent",
             "title": "x ran out of memory", "detail": "killed", "immediate": True, "fingerprint": "f"}
        m.tick([p], 1000)
        self.assertEqual(len(m.store.open_incidents()), 1)
        self.assertEqual(len(sent), 1)


class Fixes101(unittest.TestCase):
    """1.0.1: nightly heat spikes, GitHub's runner status, per-core CPU numbers."""

    def setUp(self):
        app._heat.clear()

    def test_heat_spike_is_home_only_sustained_heat_alerts(self):
        top = {"name": "immich", "cpu": 260.0}
        t0 = 1_800_000_000
        self.assertEqual(app.cpu_heat(92, t0, 10, "", top)[0], "low")
        p2 = app.cpu_heat(95, t0 + 120, 10, "", top)  # a 2-min spike: Home only
        self.assertEqual(p2[0], "low")
        self.assertIn("likely Immich", p2[1])
        self.assertIsNone(app.cpu_heat(60, t0 + 180, 10, "", top))  # cooled down
        app.cpu_heat(92, t0 + 1000, 10, "", top)
        self.assertEqual(app.cpu_heat(92, t0 + 1000 + 12 * 60, 10, "", top)[0], "high")  # 12 min: alert

    def test_heat_spike_opens_no_incident_sustained_does(self):
        def run(minutes):
            app._heat.clear()
            m = app.incidents.Monitor(app.incidents.Store(None), app.incidents.Notifier(None, None, "t", ""),
                                      lambda p: {"summary": "", "evidence": {}, "logs": ""})
            t0 = 1_800_000_000
            for i in range(0, minutes * 60 + 1, 30):
                pr, detail = app.cpu_heat(95, t0 + i, 10, "")
                m.tick(app.important([{"key": "cpu_hot", "kind": "metric", "type": "cpu_hot", "target": "CPU", "level": "🔴",
                                       "priority": pr, "title": "Processor is hot", "detail": detail}]), t0 + i)
            return m.store.count()
        self.assertEqual(run(2), 0)
        self.assertEqual(run(12), 1)

    def test_heat_inside_expected_window_never_alerts(self):
        from datetime import datetime
        at3 = datetime(2026, 11, 30, 3, 1).timestamp()
        app.cpu_heat(95, at3 - 20 * 60, 10, "02:55-03:15")
        self.assertEqual(app.cpu_heat(95, at3, 10, "02:55-03:15")[0], "low")
        self.assertTrue(app.in_window("23:30-00:30", datetime(2026, 1, 1, 0, 10)))  # wraps midnight
        self.assertFalse(app.in_window("23:30-00:30", datetime(2026, 1, 1, 12, 0)))

    def test_runner_offline_cross_checked(self):
        self.assertEqual(app.runner_verdict("idle", "running", 0), ("idle", None, False))
        st, note, alert = app.runner_verdict("offline", "running", 30 * 60)  # GitHub glitch, runner alive
        self.assertEqual((st, alert), ("idle", False))
        self.assertIn("runner service is running", note)
        self.assertTrue(app.runner_verdict("offline", "running", 70 * 60)[2])  # an hour: believe GitHub
        self.assertTrue(app.runner_verdict("offline", "stopped", 60)[2])  # host agrees it's dead
        self.assertTrue(app.runner_verdict("offline", None, 60)[2])  # runner on another machine: trust GitHub

    def test_cpu_shown_as_share_of_whole_processor(self):
        import panels
        self.assertEqual(panels.cpu_share(261, 4), "65% of CPU (2.6 of 4 cores)")
        self.assertEqual(panels.cpu_share(0.4, 4, short=True), "<1% of CPU")
        old, panels.CORES = panels.CORES, 4
        try:  # an incident stored with raw per-core numbers is converted when shown, data unchanged
            inc = {"evidence": {"top_container_cpu": {"name": "immich_server", "cpu": 332, "process": "ffmpeg"}}}
            self.assertEqual(panels.inc_oneline(inc), "Top at the time: immich_server 83% of CPU (3.3 of 4 cores), mostly ffmpeg")
            self.assertEqual(inc["evidence"]["top_container_cpu"]["cpu"], 332)
        finally:
            panels.CORES = old


class Server(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = app.ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def get(self, path):
        with urllib.request.urlopen(self.base + path, timeout=30) as r:
            return r.status, r.read().decode(), r.headers

    def post(self, path, body, headers=None):
        h = {"Content-Type": "application/json", "X-Dashboard": "1", **(headers or {})}
        req = urllib.request.Request(self.base + path, data=json.dumps(body).encode(), headers=h, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read()), r.headers
        except urllib.error.HTTPError as e:
            with e:
                return e.code, json.loads(e.read() or b"{}"), e.headers

    def test_page_and_static(self):
        for path in ("/", "/app.js", "/app.css", "/favicon.svg"):
            status, body, h = self.get(path)
            self.assertEqual(status, 200, path)
            self.assertEqual(h["X-Frame-Options"], "DENY")
        self.assertIn(app.VERSION, self.get("/")[1])
        self.assertNotIn("{{", self.get("/")[1])

    def test_every_panel_renders(self):
        app.seed_mock_incidents()
        for tab in list(app.PANEL_RENDERERS) + ["incidents", "incident/1", "logs/pvt-discord-bot"]:
            status, body, _ = self.get(f"/panel/{tab}")
            self.assertEqual(status, 200, tab)
            self.assertGreater(len(body), 100, tab)
            self.assertNotIn("�", body, tab)  # no broken characters

    def test_json_api(self):
        for path in app.ROUTES:
            status, body, _ = self.get(path)
            self.assertEqual(status, 200, path)
            json.loads(body)
        status, body, _ = self.get("/healthz")
        self.assertEqual(json.loads(body)["version"], app.VERSION)

    def test_hostile_ids(self):
        for path in ("/panel/incidents?open=99999999999999999999999", "/panel/incidents?open=-5&show=%00&range=zz",
                     "/panel/incident/999999999999999"):
            self.assertEqual(self.get(path)[0], 200, path)
        status, _, h = self.post("/api/login", {"pin": "4821"})
        cookie = {"Cookie": h["Set-Cookie"].split(";")[0]}
        for body in ({"incident": 10 ** 30, "kind": "mute", "hours": 1}, {"incident": "abc", "kind": "mute", "hours": 1}):
            self.assertEqual(self.post("/api/rules", body, cookie)[0], 400, body)
        self.assertEqual(self.post("/api/rules/delete", {"rule": 10 ** 30}, cookie)[0], 400)

    def test_unknown_is_404(self):
        with self.assertRaises(urllib.error.HTTPError) as e:
            self.get("/../../etc/passwd")
        self.assertEqual(e.exception.code, 404)
        e.exception.close()

    def test_pin_flow(self):
        self.assertEqual(self.post("/api/rules", {"incident": 1, "kind": "mute", "hours": 1})[0], 401)
        self.assertEqual(self.post("/api/login", {"pin": "4821"}, {"X-Dashboard": "0"})[0], 400)
        self.assertEqual(self.post("/api/login", {"pin": "0000"})[0], 401)
        status, _, h = self.post("/api/login", {"pin": "4821"})
        self.assertEqual(status, 200)
        cookie = h["Set-Cookie"].split(";")[0]
        self.assertIn("HttpOnly", h["Set-Cookie"])
        self.assertEqual(self.post("/api/rules", {"incident": 1, "kind": "bogus"}, {"Cookie": cookie})[0], 400)
        self.assertEqual(self.post("/api/rules", ["not", "a", "dict"], {"Cookie": cookie})[0], 400)
        self.assertEqual(self.post("/api/rules", {"incident": 1}, {"Cookie": "dash_admin=1.forged"})[0], 401)

    def test_no_pin_means_open_but_header_still_required(self):
        pin, app.ADMIN_PIN = app.ADMIN_PIN, ""
        try:
            app.seed_mock_incidents()
            self.assertIn("data-rule=", self.get("/panel/incidents")[1])  # buttons shown, no PIN form
            self.assertNotIn("data-pin", self.get("/panel/incidents")[1])
            self.assertEqual(self.post("/api/rules", {"incident": 1, "kind": "mute", "hours": 1}, {"X-Dashboard": "0"})[0], 400)
            status, data, _ = self.post("/api/rules", {"incident": 1, "kind": "mute", "hours": 1})
            self.assertEqual(status, 200)
            self.assertEqual(self.post("/api/rules/delete", {"rule": data["rule"]})[0], 200)
        finally:
            app.ADMIN_PIN = pin

    def test_password_hides_everything(self):
        app.PASSWORD = "test-password"
        try:
            self.assertIn('id="login"', self.get("/")[1])
            for path in ("/login", "/login.js", "/theme.js", "/app.css", "/favicon.svg", "/healthz"):
                self.assertEqual(self.get(path)[0], 200, path)
            closed = ["/app.js", "/incidents", "/panel/incidents", "/panel/access", "/panel/logs/x", "/nope", *app.ROUTES,
                      *(f"/panel/{p}" for p in app.PANEL_RENDERERS)]
            for path in closed:
                with self.assertRaises(urllib.error.HTTPError, msg=path) as e:
                    self.get(path)
                self.assertEqual(e.exception.code, 401, path)
                e.exception.close()
            for path in ("/api/login", "/api/rules", "/api/access", "/api/signout-all"):
                self.assertEqual(self.post(path, {"pin": "4821"})[0], 401, path)
            self.assertEqual(self.post("/api/signin", {"password": "wrong"})[0], 401)
            status, _, h = self.post("/api/signin", {"password": "test-password"})
            self.assertEqual(status, 200)
            self.assertIn("HttpOnly", h["Set-Cookie"])
            ck = {"Cookie": h["Set-Cookie"].split(";")[0]}
            self.assertTrue(app.signed_in(ck))
            self.assertFalse(app.signed_in(ck, time.time() + 31 * 86400))                      # runs out
            self.assertFalse(app.signed_in({"Cookie": f"dash_view={app.issue_token()}"}))      # a PIN cookie is no login
            for bad in ("", "dash_view=", "dash_view=9999999999.x", "dash_view=" + chr(0x660) + "." + chr(0xe9)):
                self.assertFalse(app.signed_in({"Cookie": bad}), bad)
            app.PASSWORD = "changed"
            self.assertFalse(app.signed_in(ck))                                                # a new password signs out
            app.PASSWORD = "test-password"
            self.assertEqual(self.post("/api/signout-all", {}, ck)[0], 200)
            self.assertFalse(app.signed_in(ck))
        finally:
            app.PASSWORD = ""
            app._fails.clear()
            app._fails_all.clear()

    def test_access_page_and_actions(self):
        mac = "aa:bb:cc:00:00:05"
        self.assertIn("Set a password", self.get("/panel/access")[1])
        self.assertEqual(self.post("/api/access", {"do": "allow", "mac": mac, "name": "TV"})[0], 403)  # never without a password
        app.PASSWORD = "test-password"
        try:
            ck = {"Cookie": "dash_view=" + app.issue_view()}
            for bad in ({"do": "off"}, {"do": "allow", "mac": mac, "name": ""}, {"do": "allow", "mac": mac, "name": "x;$(y)"},
                        {"do": "allow", "mac": "aa:bb:cc:00:00:fe", "name": "Router"}, {"do": "allow", "mac": "11:22:33:44:55:66", "name": "a"},
                        {"do": ["allow"], "mac": {}, "name": "a"}):
                self.assertEqual(self.post("/api/access", bad, ck)[0], 400, bad)
            self.assertEqual(self.post("/api/access", {"do": "allow", "mac": mac, "name": "TV"}, ck)[0], 200)
            self.assertTrue(next(d for d in app.ACCESS.view()["devices"] if d["mac"] == mac)["allowed"])
            self.assertEqual(self.post("/api/access", {"do": "block", "mac": mac}, ck)[0], 200)
        finally:
            app.PASSWORD = ""

    def test_access_request_file(self):
        import access
        with tempfile.TemporaryDirectory() as d:
            state = os.path.join(d, "state.json")
            a = access.Access(state, d)
            self.assertIsNone(a.view())
            s = {"on": True, "boot": True, "updated": time.time(), "allowed": {"aa:bb:cc:00:00:01": "PC"}, "routers": [], "done": [],
                 "devices": {"aa:bb:cc:00:00:02": {"ip": "192.168.1.5", "first": time.time(), "last": time.time(), "online": True}}}

            def save():
                with open(state, "w") as f:
                    json.dump(s, f)
            save()
            self.assertEqual(len(a.new_devices()), 1)
            with self.assertRaises(ValueError):
                a.request("block", "aa:bb:cc:00:00:01")  # the last allowed device
            a.request("allow", "aa:bb:cc:00:00:02", "  My   phone ")
            with open(a.req_path) as f:
                req = json.load(f)[0]
            self.assertEqual((req["do"], req["name"]), ("allow", "My phone"))
            dev = lambda: next(x for x in a.view("192.168.1.5")["devices"] if x["you"])
            self.assertEqual(dev()["waiting"], "allow")
            s["done"] = [{"id": req["id"], "ts": time.time(), "error": "it failed"}]
            save()
            self.assertEqual((dev()["waiting"], dev()["error"]), (None, "it failed"))
            s["updated"] = 0
            save()
            self.assertTrue(a.view()["stale"])
            with self.assertRaises(ValueError):
                a.request("allow", "aa:bb:cc:00:00:02", "x")

    def test_performance_ranges_and_samples(self):
        for q in ("1h", "24h", "7d", "bogus", "%00"):
            self.assertEqual(self.get(f"/panel/performance?range={q}&vw=s")[0], 200, q)
        st = app.STORE
        now = int(time.time())
        for k in range(5):
            st.add_sample(now - k * 300, 1, 2, 3, None, 100)
        self.assertEqual(len(st.samples(now - 650)), 3)
        app._cache.pop("week", None)
        app.MOCK = False
        try:
            w = app.week()
        finally:
            app.MOCK = True
            app._cache.pop("week", None)
        self.assertEqual((w["outages"], w["longest"]), (1, 25))


if __name__ == "__main__":
    unittest.main()
