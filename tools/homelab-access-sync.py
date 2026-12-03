#!/usr/bin/python3 -I
"""Connects the dashboard's Access page to homelab-access. Runs on the server as root, from systemd.

It does two things, and nothing else:
  1. Looks for devices on the home network and writes them to STATE, which the dashboard can only read.
  2. Reads the dashboard's Allow/Block requests and runs `homelab-access add` or `remove` for them.

The dashboard container can't change the firewall itself. This script only accepts a correct MAC address and
a plain name from it. Turning blocking on or off stays a command you run on the server.

  sudo homelab-access-sync install     start it, also after a restart
  sudo homelab-access-sync uninstall   stop it (your device list is kept)
  sudo homelab-access-sync             run once
"""
import ipaddress
import json
import os
import re
import socket
import stat
import subprocess
import sys
import time

TOOL = os.environ.get("HOMELAB_TOOL", "/usr/local/sbin/homelab-access")
SELF = "/usr/local/sbin/homelab-access-sync"
LIST = os.environ.get("HOMELAB_LIST", "/etc/homelab-access.list")
STATE = os.environ.get("HOMELAB_STATE", "/var/lib/homelab-access/state.json")
REQUESTS = "access-requests.json"
UNITS = "/etc/systemd/system/homelab-access-sync"
MAC = re.compile(r"([0-9a-f]{2}:){5}[0-9a-f]{2}")
NAME = re.compile(r"[\w .,'()&+-]{1,40}")
SCAN_EVERY = 110      # seconds; a request is handled at once without a new scan
FORGET_AFTER = 60 * 86400
REQUEST_MAX_AGE = 600


def run(*cmd, timeout=30):
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
    return p.returncode, p.stdout, (p.stderr or p.stdout).strip()


def ip_json(*args):
    code, out, _ = run("ip", "-j", *args)
    return json.loads(out or "[]") if code == 0 else []


def load_state():
    try:
        with open(STATE, encoding="utf-8") as f:
            s = json.load(f)
        return s if isinstance(s, dict) else {}
    except (OSError, ValueError):
        return {}


def save_state(s):
    os.makedirs(os.path.dirname(STATE), exist_ok=True)
    tmp = STATE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(s, f)
    os.chmod(tmp, 0o600)  # the dashboard reads it with DAC_READ_SEARCH; other users on the server can't
    os.replace(tmp, STATE)


def allowed():
    out = {}
    try:
        with open(LIST, encoding="utf-8", errors="replace") as f:
            for line in f:
                mac, _, name = line.strip().partition(" ")
                mac = mac.lower().replace("-", ":")
                if MAC.fullmatch(mac):
                    out[mac] = name.strip()
    except FileNotFoundError:
        pass
    return out


def cards():
    """Physical network cards, the same ones the firewall rules use."""
    if os.environ.get("HOMELAB_IFACES"):
        return os.environ["HOMELAB_IFACES"].split()
    return sorted(c for c in os.listdir("/sys/class/net") if os.path.exists(f"/sys/class/net/{c}/device"))


def scan():
    """Every device that answers on the home network: {mac: (ip, online)}. A small packet to each address makes
    the kernel ask who has it, so phones that never opened the dashboard show up too."""
    mine = cards()
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setblocking(False)
    for card in ip_json("-4", "addr", "show"):
        if card.get("ifname") not in mine:
            continue
        for a in card.get("addr_info", []):
            net = ipaddress.ip_network(f"{a['local']}/{a['prefixlen']}", strict=False)
            if net.num_addresses > 1024:
                continue
            for n, host in enumerate(net.hosts()):
                if str(host) != a["local"]:
                    try:
                        sock.sendto(b"", (str(host), 9))
                    except OSError:
                        pass
                    if n % 32 == 31:
                        time.sleep(0.05)
    sock.close()
    time.sleep(9)  # the kernel needs up to 8 seconds to decide that a device is gone
    found = {}
    for n in ip_json("-4", "neigh", "show"):
        mac = (n.get("lladdr") or "").lower()
        if n.get("dev") in mine and MAC.fullmatch(mac) and mac != "00:00:00:00:00:00":
            online = bool({"REACHABLE", "DELAY", "PROBE"} & set(n.get("state") or []))
            if online or mac not in found:
                found[mac] = (n.get("dst"), online)
    return found


def gateways():
    """MAC addresses of the router."""
    ips = {r.get("gateway") for r in ip_json("-4", "route", "show", "default")}
    return {(n.get("lladdr") or "").lower() for n in ip_json("-4", "neigh", "show") if n.get("dst") in ips} - {""}


def hostname(ip):
    try:
        code, out, _ = run("getent", "hosts", ip, timeout=3)
        name = out.split()[1].split(".")[0] if code == 0 and len(out.split()) > 1 else ""
    except (subprocess.TimeoutExpired, OSError):
        name = ""
    return name if NAME.fullmatch(name) else ""


def data_dir():
    """Where the dashboard keeps its data on this server (its only writable folder)."""
    if os.environ.get("HOMELAB_DASHBOARD_DATA"):
        return os.environ["HOMELAB_DASHBOARD_DATA"]
    code, out, _ = run("docker", "inspect", "-f", '{{range .Mounts}}{{if eq .Destination "/data"}}{{.Source}}{{end}}{{end}}',
                       os.environ.get("HOMELAB_CONTAINER", "homelab-dashboard"))
    return out.strip() if code == 0 else ""


def read_requests(folder):
    """The dashboard's request file. It is written by the container, so nothing in it is trusted."""
    if not folder:
        return []
    try:
        fd = os.open(os.path.join(folder, REQUESTS), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError:
        return []
    with os.fdopen(fd, "rb") as f:
        st = os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_size > 65536:
            return []
        try:
            data = json.loads(f.read(65536))
        except (ValueError, RecursionError):
            return []
    return data[:50] if isinstance(data, list) else []


def handle(r, routers):
    """-> error text, or '' when it worked."""
    do, mac, name = r.get("do"), r.get("mac"), r.get("name") or ""
    if do not in ("allow", "block") or not isinstance(mac, str) or not MAC.fullmatch(mac):
        return "Not a valid request"
    if do == "block":
        if mac not in allowed():
            return ""
        code, _, err = run(TOOL, "remove", mac)
    else:
        if not isinstance(name, str) or not NAME.fullmatch(name) or not name.strip():
            return "Not a valid name"
        if mac in routers:
            return "That is your router"
        code, _, err = run(TOOL, "add", mac, name.strip())
    return "" if code == 0 else (err.splitlines() or ["homelab-access failed"])[0].removeprefix("Error: ")[:160]


def handle_all(done, folder, routers):
    now = time.time()
    seen_ids = {d["id"] for d in done}
    for r in read_requests(folder):
        rid, ts = (r.get("id"), r.get("ts")) if isinstance(r, dict) else (None, None)
        if not isinstance(rid, str) or not re.fullmatch(r"[0-9a-f]{16}", rid) or rid in seen_ids:
            continue
        if not isinstance(ts, (int, float)) or not -60 < now - ts < REQUEST_MAX_AGE:
            continue  # an old request must never run again later
        done.append({"id": rid, "ts": now, "error": handle(r, routers)})
        seen_ids.add(rid)


def sync():
    now = time.time()
    s = load_state()
    done = [d for d in s.get("done") or [] if now - d.get("ts", 0) < 2 * REQUEST_MAX_AGE]
    folder, routers = data_dir(), gateways()
    handle_all(done, folder, routers)
    devices = s.get("devices") if isinstance(s.get("devices"), dict) else {}
    s["done"] = done
    if now - s.get("scanned", 0) >= SCAN_EVERY:
        status(s, devices, routers)
        save_state(s)  # show the result of a request before the slow scan
        first_run = not devices
        for mac, (ip, online) in scan().items():
            d = devices.get(mac)
            if d is None:
                if not online and not first_run:
                    continue
                d = devices[mac] = {"first": 0 if first_run else int(now), "last": int(now), "host": hostname(ip)}
            d["ip"], d["online"] = ip, online
            if online:
                d["last"] = int(now)
            d["scan"] = int(now)
        for mac in list(devices):
            d = devices[mac]
            if d.get("scan") != int(now):
                d["online"] = False
            if now - d.get("last", 0) > FORGET_AFTER:
                del devices[mac]
        s["scanned"] = now
        routers = gateways()  # the scan may only now have found the router
        handle_all(done, folder, routers)  # anything that came in during the scan
    status(s, devices, routers)
    save_state(s)


def status(s, devices, routers):
    _, out, _ = run(TOOL, "status")
    s.update(on=out.startswith("ON"), boot="After a restart: on" in out, updated=time.time(), devices=devices,
             allowed=allowed(), routers=sorted(routers))


def install():
    folder = data_dir()
    if not folder:
        sys.exit("Can't find the homelab-dashboard container. Start the dashboard first.")
    if not os.access(TOOL, os.X_OK) or not os.access(SELF, os.X_OK):
        sys.exit(f"Install both scripts first: {TOOL} and {SELF}")
    units = {
        ".service": "[Unit]\nDescription=Device list for the homelab dashboard\nAfter=docker.service\n"
                    f"StartLimitIntervalSec=0\n\n[Service]\nType=oneshot\nExecStart={SELF}\nTimeoutStartSec=120\n",
        ".timer": "[Unit]\nDescription=Look for devices every 2 minutes\n\n[Timer]\nOnBootSec=1min\nOnUnitInactiveSec=2min\n\n"
                  "[Install]\nWantedBy=timers.target\n",
        ".path": "[Unit]\nDescription=Handle Allow and Block from the dashboard at once\n\n[Path]\n"
                 f"PathChanged={os.path.join(folder, REQUESTS)}\n\n[Install]\nWantedBy=multi-user.target\n"}
    for ext, text in units.items():
        with open(UNITS + ext, "w", encoding="utf-8") as f:
            f.write(text)
    run("systemctl", "daemon-reload")
    code, _, err = run("systemctl", "enable", "--now", "homelab-access-sync.timer", "homelab-access-sync.path")
    if code:
        sys.exit(err)
    run("systemctl", "start", "--no-block", "homelab-access-sync.service")
    print("Started. The Access page fills in within a minute. Blocking itself is unchanged: see homelab-access status.")


def uninstall():
    run("systemctl", "disable", "--now", "homelab-access-sync.timer", "homelab-access-sync.path")
    for ext in (".service", ".timer", ".path"):
        if os.path.exists(UNITS + ext):
            os.remove(UNITS + ext)
    if os.path.exists(STATE):
        os.remove(STATE)
    run("systemctl", "daemon-reload")
    print("Stopped. Your device list and the blocking itself are unchanged.")


if __name__ == "__main__":
    if os.geteuid() != 0:
        sys.exit("Run it with sudo")
    os.environ["PATH"] = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
    cmd = sys.argv[1] if len(sys.argv) > 1 else "sync"
    {"sync": sync, "install": install, "uninstall": uninstall}.get(cmd, lambda: sys.exit(__doc__))()
