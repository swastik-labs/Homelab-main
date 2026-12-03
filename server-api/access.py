"""Access page: which devices on the home network may open this server's apps.

The dashboard can't touch the firewall. tools/homelab-access-sync.py runs on the server as root, writes what it
sees to STATE (read here through the read-only /hostfs mount) and carries out the requests written to DATA_DIR.
"""
import json
import os
import re
import secrets
import threading
import time

MAC = re.compile(r"([0-9a-f]{2}:){5}[0-9a-f]{2}")
NAME = re.compile(r"[\w .,'()&+-]{1,40}")
NEW_FOR = 3 * 86400   # a device that appeared this recently gets the "New" label until you decide
STALE = 600           # no news from the helper for this long: say so
REQUEST_MAX_AGE = 600
MAX_DEVICES = 500


class Access:
    def __init__(self, state_path, data_dir, mock=False):
        self.state_path, self.mock = state_path, mock
        self.req_path = os.path.join(data_dir, "access-requests.json")
        self.lock = threading.Lock()
        self._mock = mock_state() if mock else None

    def _state(self):
        if self.mock:
            return self._mock
        try:
            with open(self.state_path, encoding="utf-8") as f:
                s = json.loads(f.read(1_000_000))
            return s if isinstance(s, dict) else None
        except (OSError, ValueError):
            return None

    def _requests(self):
        try:
            with open(self.req_path, encoding="utf-8") as f:
                r = json.load(f)
            return [x for x in r if time.time() - x["ts"] < REQUEST_MAX_AGE]
        except (OSError, ValueError, KeyError, TypeError):
            return []

    def view(self, client_ip=None):
        """-> None when the helper isn't installed, else {on, boot, stale, devices: [...], errors: {mac: text}}."""
        s = self._state()
        if s is None:
            return None
        now = time.time()
        done = {d["id"]: d.get("error") or "" for d in s.get("done") or []}
        waiting, errors = {}, {}
        for r in self._requests():
            if r["id"] not in done:
                waiting[r["mac"]] = r["do"]
                errors.pop(r["mac"], None)
            elif done[r["id"]]:
                errors[r["mac"]] = done[r["id"]]
            else:
                errors.pop(r["mac"], None)
        allowed, seen, routers = s.get("allowed") or {}, s.get("devices") or {}, s.get("routers") or []
        out = []
        for mac in list(dict.fromkeys([*allowed, *seen]))[:MAX_DEVICES]:
            d = seen.get(mac) or {}
            first = d.get("first") or 0
            out.append({"mac": mac, "ip": d.get("ip"), "online": bool(d.get("online")), "last": d.get("last"), "first": first,
                        "allowed": mac in allowed, "router": mac in routers, "waiting": waiting.get(mac), "error": errors.get(mac),
                        "name": allowed.get(mac) or d.get("host") or "", "private": int(mac[1], 16) & 2 == 2,
                        "new": mac not in allowed and mac not in routers and now - first < NEW_FOR,
                        "you": bool(client_ip) and d.get("ip") == client_ip and bool(d.get("online"))})
        out.sort(key=lambda d: (not d["new"], d["router"], not d["you"], not d["online"], not d["allowed"], -(d["last"] or 0), d["mac"]))
        return {"on": bool(s.get("on")), "boot": bool(s.get("boot")), "stale": now - s.get("updated", 0) > STALE, "devices": out}

    def request(self, do, mac, name=""):
        """Checks an Allow/Block from the page and hands it to the helper. Raises ValueError with a readable reason."""
        name = " ".join(str(name or "").split())
        if do not in ("allow", "block") or not isinstance(mac, str) or not MAC.fullmatch(mac):
            raise ValueError("Not a valid device")
        v = self.view()
        if v is None:
            raise ValueError("The helper isn't installed on the server")
        if v["stale"]:
            raise ValueError("The helper on the server isn't answering")
        dev = next((d for d in v["devices"] if d["mac"] == mac), None)
        if dev is None:
            raise ValueError("That device is not on the list")
        if dev["router"]:
            raise ValueError("That is your router")
        if do == "allow" and not NAME.fullmatch(name):
            raise ValueError("Use a name of up to 40 letters and numbers")
        if do == "block" and v["on"] and sum(d["allowed"] for d in v["devices"]) < 2:
            raise ValueError("That is the last allowed device. Allow another one first")
        if self.mock:
            if do == "allow":
                self._mock["allowed"][mac] = name
            else:
                self._mock["allowed"].pop(mac, None)
            return dev
        with self.lock:
            reqs = self._requests()[-49:]
            reqs.append({"id": secrets.token_hex(8), "ts": time.time(), "do": do, "mac": mac, "name": name})
            tmp = self.req_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(reqs, f)
            os.replace(tmp, self.req_path)
        return dev

    def new_devices(self):
        v = self.view()
        return [d for d in v["devices"] if d["new"]] if v and v["on"] else []


def mock_state():
    now = int(time.time())

    def d(ip, host="", online=True, last=0, first=0):
        return {"ip": f"192.168.1.{ip}", "host": host, "online": online, "last": now - last, "first": first}
    return {"on": True, "boot": True, "updated": now + 10 ** 9, "routers": ["aa:bb:cc:00:00:fe"], "done": [],
            "allowed": {"aa:bb:cc:00:00:01": "My PC", "aa:bb:cc:00:00:02": "My phone", "aa:bb:cc:00:00:03": "Family tablet"},
            "devices": {"aa:bb:cc:00:00:fe": d(1), "aa:bb:cc:00:00:01": d(20), "aa:bb:cc:00:00:02": d(21),
                        "aa:bb:cc:00:00:03": d(22, online=False, last=90000), "aa:bb:cc:00:00:05": d(30, "living-room-tv"),
                        "a8:bb:cc:00:00:07": d(35, "friends-laptop", False, 270000), "a6:bb:cc:00:00:09": d(40, first=now - 240)}}
