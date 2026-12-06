"""Dashboard panels: one HTML fragment per tab, rendered server-side with inline SVG charts.

web/app.js fetches /panel/<tab> every 15-20 s and swaps the fragment in, so the page stays
live without reloading. Styling lives in web/app.css.
"""
import calendar
import html
import os
import re
import threading
import time

from incidents import is_error_line
from datetime import date, datetime, timedelta

OKC, WARNC, BADC, MUTED = "var(--ok)", "var(--warn)", "var(--bad)", "var(--ink3)"
LEVEL_COLOUR = {"ok": OKC, "warn": WARNC, "bad": BADC, None: MUTED}
MDI = "https://cdn.jsdelivr.net/npm/@mdi/svg@7.4.47/svg/{}.svg"
esc = html.escape


# ------------------------------------------------------------------ small formatters
def level(v, warn, bad, higher_is_worse=True):
    if v is None:
        return None
    if higher_is_worse:
        return "bad" if v >= bad else "warn" if v >= warn else "ok"
    return "bad" if v <= bad else "warn" if v <= warn else "ok"


def gb(b, digits=None):
    if b is None:
        return "—"
    g = b / 1e9
    if g >= 1000:
        return f"{g / 1000:.1f} TB"
    if g >= 1:
        return f"{g:.{digits if digits is not None else (1 if g < 10 else 0)}f} GB"
    return f"{b / 1e6:.0f} MB"


def num(v, d=0):
    return "—" if v is None else f"{v:,.{d}f}"


def ago(ts_iso):
    if not ts_iso:
        return None
    try:
        t = datetime.fromisoformat(str(ts_iso).replace("Z", "+00:00")).timestamp()
    except Exception:
        return None
    s = max(0, time.time() - t)
    if s < 10:
        return "just now"
    if s < 90:
        return f"{int(s)} s ago"
    if s < 5400:
        return f"{int(s // 60)} min ago"
    if s < 172800:
        return f"{int(s // 3600)} h ago"
    return f"{int(s // 86400)} days ago"


def duration(secs):
    if not secs:
        return "—"
    d, h = int(secs // 86400), int(secs % 86400 // 3600)
    return f"{d} day{'s' if d != 1 else ''}, {h} h" if d else f"{h} h {int(secs % 3600 // 60)} min"


def when(ts_iso):
    try:
        t = datetime.fromisoformat(ts_iso)
        return f"{t.day} {t:%b}, {t.hour % 12 or 12}:{t:%M} {'am' if t.hour < 12 else 'pm'}"
    except Exception:
        return "—"


# ------------------------------------------------------------------ building blocks
VIEW = threading.local()  # VIEW.small: this request comes from a phone-sized window (charts are drawn narrower)


def small():
    return getattr(VIEW, "small", False)


def icon(name, colour="currentColor", size=20):
    return (f'<span class="ic" style="width:{size}px;height:{size}px;background:{colour};'
            f'-webkit-mask-image:url({MDI.format(name)});mask-image:url({MDI.format(name)})"></span>')


def tag(text, lv=None):
    """Status label: quiet for normal things, coloured only when something needs you."""
    return f'<span class="tag {lv or ""}">{esc(str(text))}</span>'


CORES = os.cpu_count() or 1


def cpu_share(per_core, cores=None, short=False):
    """Process/container CPU is measured per core (100 % = one core, so 4 cores go up to 400 %). Show it as a
    share of the whole processor instead: 261 on 4 cores -> '65% of CPU (2.6 of 4 cores)'. Stored values stay raw."""
    cores = cores or CORES
    v = (per_core or 0) / cores
    pct = "<1%" if 0 < v < 1 else f"{v:.0f}%"
    return f"{pct} of CPU" if short else f"{pct} of CPU ({(per_core or 0) / 100:.1f} of {cores} cores)"


def box(title, body, note="", link=None):
    """A card. title and note are trusted HTML written here; escape data before passing it in."""
    a = f'<a href="{link[1]}">{link[0]}</a>' if link else ""
    h = f'<div class="hh"><h2>{title}</h2>{a}</div>' if title else ""
    n = f'<p class="note">{note}</p>' if note else ""
    return f'<section class="box">{h}{body}{n}</section>'


def half(*boxes):
    return f'<div class="half">{"".join(boxes)}</div>'


def item(title, sub="", end="", href="", ic=""):
    el, at = ("a", f' href="{esc(href)}"') if href else ("div", "")
    s = f"<span>{sub}</span>" if sub else ""
    return f'<{el} class="item"{at}>{icon(ic) if ic else ""}<div class="g"><b>{title}</b>{s}</div>{end}</{el}>'


def val(title, sub, v):
    return item(title, sub, f'<b class="num">{v}</b>')


def figs(*cells):
    """Big numbers side by side: (label, value, unit, note, level)."""
    out = []
    for c in cells:
        label, v, unit, note, lv = (tuple(c) + ("", "", None))[:5] if len(c) < 5 else c
        cls = f" {lv}" if lv in ("warn", "bad") else ""
        out.append(f'<div><p>{label}</p><div class="fig{cls}">{esc(str(v))}<small>{unit}</small></div>'
                   + (f"<p>{note}</p>" if note else "") + "</div>")
    return f'<section class="box"><div class="figs">{"".join(out)}</div></section>'


def meter(pct, lv=None):
    return f'<div class="meter {lv if lv in ("warn", "bad") else ""}"><i style="width:{max(0, min(100, pct or 0)):.1f}%"></i></div>'


def split(parts):
    """One whole split into parts: (name, value, colour, text)."""
    tot = sum(p[1] or 0 for p in parts) or 1
    bars = "".join(f'<i style="flex:{(v or 0) / tot:.4f};background:{c}" data-tip="{esc(n)}: {esc(t)}"></i>' for n, v, c, t in parts if v)
    leg = "".join(f'<span><i style="background:{c}"></i>{esc(n)} <b class="num">{esc(t)}</b></span>' for n, v, c, t in parts)
    return f'<div class="split">{bars}</div><div class="legend">{leg}</div>'


def trend(cur, prev, label):
    if cur is None or not prev:
        return ""
    ch = (cur - prev) / prev * 100
    if abs(ch) < 3:
        return f"About the same as {esc(label)}"
    return f"{abs(ch):.0f}% {'more' if ch > 0 else 'less'} than {esc(label)}"


def first_low(t):
    return t[:1].lower() + t[1:]


def smooth(values, buckets=48):
    """Average long series into ~48 buckets so charts show the trend, not jitter."""
    if len(values) <= buckets:
        return values
    out, size = [], len(values) / buckets
    for k in range(buckets):
        chunk = [v for v in values[int(k * size):int((k + 1) * size)] if v is not None]
        out.append(sum(chunk) / len(chunk) if chunk else None)
    return out


def nice_max(v):
    if v <= 0:
        return 1
    import math
    e = 10 ** math.floor(math.log10(v))
    for m in (1, 2, 4, 6, 8, 10):  # these divide into four clean steps
        if m * e >= v:
            return m * e
    return 10 * e


COLLECTING = "Collecting data, the first full day appears tomorrow"
NO_LIVE = "No live reading yet"


def bar_chart(labels, series, fmt, value_labels=None, avg=None, height=200, legend=None, what="Per day"):
    """series: list of (name, colour, values), stacked. One label per bar only for short ranges; hover shows the rest."""
    n = len(labels)
    if n == 0:
        return f'<p class="empty">{COLLECTING}.</p>'
    W, H, L, B, T = (340 if small() else 900), height, 52, 24, 18
    totals = [sum((s[2][i] or 0) for s in series) for i in range(n)]
    vmax = nice_max(max(totals) * 1.05)
    pw, ph = W - L - 4, H - B - T
    slot = pw / n
    bw = min(24, slot * 0.64)
    out = [f'<svg class="chart" viewBox="0 0 {W} {H}" role="img" aria-label="{esc(what)}">']
    for k in range(0, 5, 2):
        y = T + ph - ph * k / 4
        out.append(f'<line x1="{L}" x2="{W}" y1="{y:.1f}" y2="{y:.1f}" class="gl"/>'
                   f'<text x="{L - 8}" y="{y + 4:.1f}" text-anchor="end">{esc(fmt(vmax * k / 4))}</text>')
    step = 1 if n <= 10 else (10 if small() else 5)
    for i, lab in enumerate(labels):
        x, base, tip = L + i * slot + (slot - bw) / 2, T + ph, [lab]
        for k, (name, colour, vals) in enumerate(series):
            v = vals[i] or 0
            h = ph * v / vmax
            gap = 2 if k and h > 3 else 0  # a thin gap separates stacked parts
            top, hh = base - h, max(h - gap, 0.8)
            r = min(4, hh) if k == len(series) - 1 else 0
            out.append(f'<path d="M{x:.1f} {top + hh:.1f}V{top + r:.1f}q0 {-r:.1f} {r:.1f} {-r:.1f}H{x + bw - r:.1f}'
                       f'q{r:.1f} 0 {r:.1f} {r:.1f}V{top + hh:.1f}z" fill="{colour}"/>')
            tip.append(f"{name}: {fmt(v)}")
            base -= h
        if value_labels and n <= 10:
            tip.append(value_labels[i])
            if i == n - 1:
                out.append(f'<text x="{x + bw / 2:.1f}" y="{base - 6:.1f}" text-anchor="middle" class="vl">{esc(value_labels[i])}</text>')
        if i % step == 0:
            out.append(f'<text x="{x + bw / 2:.1f}" y="{H - 6}" text-anchor="middle">{esc(lab.split()[0] if n <= 10 else lab)}</text>')
        out.append(f'<rect x="{L + i * slot:.1f}" y="{T}" width="{slot:.1f}" height="{ph}" fill="transparent" data-tip="{esc(chr(10).join(tip))}"/>')
    if avg:
        y = T + ph - ph * avg / vmax
        out.append(f'<line x1="{L}" x2="{W}" y1="{y:.1f}" y2="{y:.1f}" class="avg"/>')
    out.append("</svg>")
    leg = ('<div class="legend">' + "".join(f'<span><i style="background:{c}"></i>{esc(nm)}</span>' for nm, c in legend) + "</div>") if legend else ""
    return leg + "".join(out)


def line_chart(times, series, height=150, ymax=None, unit="", W=440):
    """series: list of (name, colour, values). times: unix timestamps. W ~ rendered width in px."""
    W = 340 if small() else W
    times = smooth(list(times), 96)
    series = [(n, c, smooth(list(v), 96)) for n, c, v in series]
    if len(times) < 2:
        return '<p class="empty">Collecting history. The chart appears after a few minutes.</p>'
    H, L, B, T = height, 40, 22, 10
    allv = [v for _, _, vs in series for v in vs if v is not None]
    vmax = ymax or nice_max(max(allv) * 1.1 if allv else 1)
    pw, ph = W - L - 6, H - B - T
    t0 = times[0]
    span = (times[-1] - t0) or 1
    label = clock_txt if span < 2 * 86400 else lambda t: datetime.fromtimestamp(t).strftime("%a %d")
    X = lambda t: L + (t - t0) / span * pw
    Y = lambda v: T + ph - ph * min(v, vmax) / vmax
    out = [f'<svg class="chart" viewBox="0 0 {W} {H}" role="img" aria-label="{esc(", ".join(n for n, _, _ in series))} over time">']
    for k in (0, 0.5, 1):
        out.append(f'<line x1="{L}" x2="{W}" y1="{Y(vmax * k):.1f}" y2="{Y(vmax * k):.1f}" class="gl"/>'
                   f'<text x="{L - 8}" y="{Y(vmax * k) + 4:.1f}" text-anchor="end">{vmax * k:.0f}</text>')
    for name, colour, vals in series:
        p = [(X(t), Y(v)) for t, v in zip(times, vals) if v is not None]
        if not p:
            continue
        pts = " ".join(f"{x:.1f},{y:.1f}" for x, y in p)
        if len(series) == 1:
            out.append(f'<polygon points="{p[0][0]:.1f},{T + ph} {pts} {p[-1][0]:.1f},{T + ph}" fill="{colour}" opacity=".1"/>')
        out.append(f'<polyline points="{pts}" fill="none" stroke="{colour}" stroke-width="2" stroke-linejoin="round"/>'
                   f'<circle cx="{p[-1][0]:.1f}" cy="{p[-1][1]:.1f}" r="4" fill="{colour}" class="end"/>')
    for k in (0, 0.5, 1):
        out.append(f'<text x="{L + pw * k:.1f}" y="{H - 4}" text-anchor="{"start" if k == 0 else "end" if k == 1 else "middle"}">'
                   f'{label(t0 + span * k)}</text>')
    w = pw / len(times)
    for i, t in enumerate(times):
        tip = [inc_when(t)] + [f"{n}: {vs[i]:.0f}{unit}" for n, _, vs in series if vs[i] is not None]
        out.append(f'<rect x="{X(t) - w / 2:.1f}" y="0" width="{w:.1f}" height="{H - B}" fill="transparent" data-tip="{esc(chr(10).join(tip))}"/>')
    out.append("</svg>")
    leg = ""
    if len(series) > 1:
        leg = '<div class="legend">' + "".join(f'<span><i style="background:{c}"></i>{esc(nm)}</span>' for nm, c, _ in series) + "</div>"
    return leg + "".join(out)


def page(section, body):
    """Panels are HTML fragments; the frontend (web/app.js) swaps them into the page."""
    return f'<div class="panel" data-page="{section}">{body}</div>'


def row(k, v, lv=None):
    dot = f'<span class="dot" style="--c:{LEVEL_COLOUR[lv]}"></span>' if lv else ""
    return f'<div class="row"><span class="k">{k}</span><span class="v">{dot}{v}</span></div>'


def ok_dict(d):
    return isinstance(d, dict) and "error" not in d


def whole(v):
    return "—" if v is None else f"{v:.0f}"


def rate_txt(b):
    if b is None:
        return "—", ""
    return (f"{b / 1e6:.1f}", "MB/s") if b >= 1e5 else (f"{b / 1e3:.0f}", "KB/s")


def battery_text(b):
    st = (b.get("status") or "").lower()
    return {"full": "Plugged in, full", "charging": "Plugged in, charging", "discharging": "Running on battery",
            "not charging": "Plugged in"}.get(st, "No battery found" if b.get("charge_percent") is None else "Unknown")


# ------------------------------------------------------------------ Server
def panel_server(sysd, bat, ssd, upd, mach, tr, history, wk=None):
    s, b, u, m = (x if ok_dict(x) else {} for x in (sysd, bat, upd, mach))
    t2 = ssd.get("nvme_temp_c") if ok_dict(ssd) else None
    cpu, rp, dp, t = s.get("cpu_percent"), s.get("ram_percent"), s.get("disk_percent"), s.get("cpu_temp_c")
    free = (s.get("disk_total_bytes") or 0) - (s.get("disk_used_bytes") or 0)
    top = figs(("Processor", whole(cpu), "%", f"{CORES} cores", level(cpu, 70, 90)),
               ("Memory", whole(rp), "%", f"{gb(s.get('ram_used_bytes'))} of {gb(s.get('ram_total_bytes'))}", level(rp, 80, 92)),
               ("Disk", whole(dp), "%", f"{gb(free)} free" if dp is not None else "", level(dp, 80, 90)),
               ("Temperature", whole(t), "°C", "Fine up to about 80", level(t, 75, 90)))
    word = lambda lv: tag({"ok": "Good", "warn": "Check", "bad": "Problem"}.get(lv, "Unknown"), lv)
    on_batt = (b.get("status") or "").lower() == "discharging"
    n, sec, rr = u.get("updates"), u.get("security_updates"), u.get("reboot_required")
    checks = (item("Temperature", f"Processor {whole(t)} °C, SSD {whole(t2)} °C",
                   word(max((level(t, 75, 90), level(t2, 60, 70)), key=lambda x: {"bad": 3, "warn": 2, "ok": 1}.get(x, 0))), "#performance")
              + item("Disk space", f"{gb(free)} free" if dp is not None else "Not readable", word(level(dp, 80, 90)), "#storage")
              + item("Battery", battery_text(b), word("bad" if on_batt else level(b.get("health_percent"), 60, 40, False)), "#power")
              + item("Updates", "Not readable" if n is None else f"{n} waiting, {sec or 0} for security" if n else "Up to date",
                     tag("Restart needed", "warn") if rr == "yes" else tag("Unknown") if n is None else tag("To do", "warn") if n else tag("Good", "ok"), "#updates"))
    svc = "".join(item(esc(x["name"]), esc(x["what"]), tag({"running": "Running", "stopped": "Stopped", "on demand": "Starts on demand"}[x["state"]],
                                                           {"running": "ok", "stopped": "bad"}.get(x["state"])))
                  for x in m.get("services") or [])
    st = tr.get("status") if ok_dict(tr) else None
    if st == "running" or st == "stale":
        svc += item("Energy tracker", f"Last reading {ago(tr.get('last_update')) or 'unknown'}", tag("Running", "ok") if st == "running" else tag("Stuck", "warn"))
    about = (val("System", "", esc(m.get("os") or "—")) + val("Processor", "", esc(m.get("cpu") or "—")) + val("Cores", "", CORES)
             + val("Running for", f"Since {when(s.get('last_reboot'))}", duration(s.get("uptime_seconds")))
             + val("Time up", "Since the dashboard started keeping count, 30 days at most", f"{wk['up']:.1f}%" if wk and wk.get("up") is not None else "Counting"))
    return page("server", top + half(box("Health check", checks), box("System services", svc or '<p class="empty">Not readable.</p>'))
                + half(box("Processor load, last 24 hours", line_chart([h[0] for h in history], [("Processor", "var(--c1)", [h[1] for h in history])], ymax=100, unit="%")),
                       box("This machine", about)))


def panel_performance(sysd, perf, hist, rng):
    s, p = (x if ok_dict(x) else {} for x in (sysd, perf))
    ts = [h[0] for h in hist]
    chips = '<div class="chips" role="group" aria-label="Time range">' + "".join(
        f'<a class="chip{" on" if rng == k else ""}" href="#performance?range={k}">{t}</a>' for k, t in (("1h", "1 hour"), ("24h", "24 hours"), ("7d", "7 days"))) + "</div>"

    def chart(title, v, unit, k, name, u2, note):
        return box(title, f'<div class="fig">{whole(v)}<small>{unit}</small></div>'
                   + line_chart(ts, [(name, "var(--c1)", [h[k] for h in hist])], ymax=100, unit=u2), note)
    cores = "".join(f'<div class="core"><span>Core {i + 1}</span>{meter(c, level(c, 80, 95))}<b class="num">{c:.0f}%</b></div>'
                    for i, c in enumerate(p.get("cores") or []))
    if p.get("swap_total"):
        sw = 100 * p["swap_used"] / p["swap_total"]
        cores += f'<div class="core"><span>Swap</span>{meter(sw, level(sw, 60, 90))}<b class="num">{sw:.0f}%</b></div>'
    load = p.get("load")
    top = "".join(val(esc(x["name"]), "", cpu_share(x["cpu"], short=True)) for x in s.get("top_processes") or [])
    return page("performance", chips + half(
        chart("Processor", s.get("cpu_percent"), "% busy", 1, "Processor", "%", "Short spikes are normal. Above 70% for long means something is busy."),
        chart("Temperature", s.get("cpu_temp_c"), "°C", 3, "Temperature", " °C", "Laptop processors are fine up to about 80 °C."))
        + half(chart("Memory", s.get("ram_percent"), "% used", 2, "Memory", "%", "Above 90% the server slows down and may stop apps."),
               box("Each core", cores or '<p class="empty">Not readable.</p>',
                   f"Load average {load[0]:.2f}, {load[1]:.2f}, {load[2]:.2f}. Above {CORES} means programs are waiting." if load else ""))
        + box("Busiest programs", top or '<p class="empty">Nothing to show yet.</p>', f"Share of the whole processor ({CORES} cores)."))


def growth_text(per_week, free):
    if per_week is None:
        return "The growth forecast appears after 3 days."
    if per_week < 1e8:
        return "It isn't growing."
    weeks = free / per_week
    return (f"Growing {gb(per_week)} a week, so it would be full in "
            + ("over 2 years." if weeks > 104 else f"about {weeks / 4.35:.0f} months." if weeks > 9 else f"about {weeks:.0f} weeks."))


def panel_storage(sysd, ssd, d, imm, wk=None):
    s, dk, im = (x if ok_dict(x) else {} for x in (sysd, d, imm))
    used, total, dp = s.get("disk_used_bytes"), s.get("disk_total_bytes"), s.get("disk_percent")
    if dp is None:
        main = box("Main drive", '<p class="empty">Not readable.</p>')
    else:
        main = box(f"Main drive, {gb(total)}", f'<div class="fig">{gb(total - used)}<small>free</small></div>{meter(dp, level(dp, 80, 90))}',
                   f"{gb(used)} used, {dp:.0f}%. Keep it under 85%. " + growth_text((wk or {}).get("growth_week"), total - used))
    t2 = ssd.get("nvme_temp_c") if ok_dict(ssd) else None
    docker_ = split([("Images", dk.get("disk_images"), "var(--c1)", gb(dk.get("disk_images"))), ("Volumes", dk.get("disk_volumes"), "var(--c2)", gb(dk.get("disk_volumes"))),
                     ("Build cache", dk.get("disk_build_cache"), "var(--c3)", gb(dk.get("disk_build_cache")))]) if dk else '<p class="empty">Docker is not reachable.</p>'
    return page("storage", main + half(
        box("Docker", f'<div class="fig">{gb(dk.get("disk_total"))}</div>{docker_}',
            f"About {gb(dk.get('disk_reclaimable'))} is unused. <code>docker builder prune</code> clears only the build cache. "
            "Avoid <code>docker system prune</code>: it also deletes stopped containers, such as Minecraft worlds.") ,
        box("Photos and hardware", val("Immich library", "Photos, videos and thumbnails", gb(im.get("usage_bytes")))
            + val("Photo drive", f"{esc(im.get('disk_free') or '—')} free", f"{whole(im.get('disk_used_percent'))}%")
            + val("SSD temperature", "Healthy under 60 °C", f"{whole(t2)} °C"))))


def panel_updates(sysd, upd):
    s, u = (x if ok_dict(x) else {} for x in (sysd, upd))
    n, sec, esm, rr = u.get("updates"), u.get("security_updates"), u.get("esm_updates"), u.get("reboot_required")
    body = (item("Packages waiting", "Not readable" if n is None else "Everything is up to date" if not n else f"{n} in total",
                 tag("Unknown") if n is None else tag(f"{n} to do", "warn") if n else tag("Up to date", "ok"))
            + item("For security", "Install these first", tag("—") if sec is None else tag(sec, "warn") if sec else tag("None", "ok"))
            + item("Restart", esc(u.get("reboot_pkgs") or ""), tag("Needed", "warn") if rr == "yes" else tag("Not needed", "ok") if rr == "no" else tag("Unknown"))
            + val("Last restart", ago(s.get("last_reboot")) or "", when(s.get("last_reboot"))))
    if esm:
        body += item("Ubuntu Pro", "Extra security fixes, optional", tag(esm))
    return page("updates", half(box("System", body), box("How to install", "<p>Run this on the server:</p><p><code>sudo apt update &amp;&amp; sudo apt upgrade</code></p>",
                                                        "If it wants to remove packages, stop and check first.")))


# ------------------------------------------------------------------ Power and cost
def _day_label(d):
    return datetime.fromisoformat(d).strftime("%a %d") if d else ""


def month_split(rows, today):
    m0 = today.replace(day=1)
    pm_end = m0 - timedelta(days=1)
    pm0 = pm_end.replace(day=1)
    this = [r for r in rows if r["date"] >= m0.isoformat() and r["date"] < today.isoformat()]
    prev = [r for r in rows if pm0.isoformat() <= r["date"] <= pm_end.isoformat()]
    return this, prev, pm_end


def panel_power(e, rows, live, rate, base_watts=9, bat=None, wk=None):
    e, b = (x if ok_dict(x) else {} for x in (e, bat))
    rows = rows or []
    today = date.today()
    this_m, prev_m, pm_end = month_split(rows, today)
    ydays = [r for r in rows if r["date"] < today.isoformat()]
    hours = (live or {}).get("hours") or 0
    tk, yk = e.get("today_kwh"), e.get("yesterday_kwh")
    pace = tk / hours * 24 if tk is not None and hours > 1 else None
    proj, pk = e.get("projected_bill_inr"), e.get("projected_kwh")
    prev_kwh = sum(r["total_kwh"] or 0 for r in prev_m) or None
    prev_full = len(prev_m) >= calendar.monthrange(pm_end.year, pm_end.month)[1] - 2  # compare with a whole month only
    avg_kwh = (sum(r["total_kwh"] or 0 for r in this_m) / len(this_m)) if this_m else (yk or None)
    watts = avg_kwh * 1000 / 24 if avg_kwh else None
    if not watts and tk and hours > 0.5:  # no full day yet: use today's rate so far
        watts, avg_kwh = tk * 1000 / hours, tk / hours * 24
    money = lambda v: "" if v is None else f"₹{v:.2f}"
    top = figs(("Today so far", f"{tk:.2f}" if tk is not None else "—", "kWh", money(e.get("today_cost_inr")) or NO_LIVE),
               ("Yesterday", f"{yk:.2f}" if yk is not None else "—", "kWh", money(e.get("yesterday_cost_inr"))),
               ("Expected this month", f"₹{proj:.0f}" if proj is not None else "—", "", f"About {pk:.1f} kWh" if pk else ""),
               ("Average draw", whole(watts), "W", f"{watts / 9:.1f} times a 9 W bulb" if watts else ""))
    cmp_ = [x for x in (f"Today: {first_low(trend(pace, yk, 'yesterday'))}." if pace and yk else "",
                        f"This month: {first_low(trend(pk, prev_kwh, pm_end.strftime('%B')))}." if pk and prev_full and prev_kwh else "") if x]
    last7, last30 = ydays[-7:], ydays[-30:]
    a30 = sum(r["total_kwh"] or 0 for r in last30) / len(last30) if last30 else None
    kwh = lambda v: f"{v:.2f}"
    ch7 = box("Last 7 days, kWh", bar_chart([_day_label(r["date"]) for r in last7], [("kWh", "var(--c1)", [r["total_kwh"] for r in last7])], kwh,
                                            value_labels=[f"₹{(r['cost_inr'] or 0):.2f}" for r in last7], what="Electricity per day"), " ".join(cmp_))
    ch30 = box("Last 30 days, kWh", bar_chart([datetime.fromisoformat(r["date"]).strftime("%d %b") for r in last30],
                                              [("kWh", "var(--c1)", [r["total_kwh"] for r in last30])], kwh, avg=a30, what="Electricity per day"),
               (f"₹{sum(r['cost_inr'] or 0 for r in last30):.0f} over {len(last30)} day{'s' if len(last30) != 1 else ''}. The line is the average, {a30:.2f} kWh."
                if last30 else "One bar appears per day."))
    ch, hl = b.get("charge_percent"), b.get("health_percent")
    battery = (item("Charge", battery_text(b), f'<b class="num">{whole(ch)}%</b>')
               + val("Health", "Compared with new", f"{whole(hl)}%") + val("Charge cycles", "", b.get("cycle_count") if b.get("cycle_count") is not None else "—")
               + val("Power cuts, 30 days", "Times it ran on battery", (wk or {}).get("power_cuts", "—")))
    cost = (val("Price", "From your settings", f"₹{rate:g} per kWh") + val("Spent this month", f"Day {today.day} of {calendar.monthrange(today.year, today.month)[1]}",
                                                                           money(e.get("month_cost_inr")) or "—")
            + val("In a year", "At this rate", f"₹{avg_kwh * rate * 365:.0f}" if avg_kwh else "—"))
    seen = ago(live.get("updated_at")) if live and live.get("updated_at") else None
    return page("power", top + ch7 + ch30 + half(box("Cost", cost, f"Includes a fixed {base_watts} W for the rest of the laptop. "
                                                    + (f"Last reading {seen}." if seen else "Set up the energy tracker (see the README) for live numbers.")),
                                                 box("Battery", battery, "Keeps the server on during power cuts. Below 60% health, that time gets short.")))


# ------------------------------------------------------------------ Network
def day_total(r):
    return (r["rx_bytes"] or 0) + (r["tx_bytes"] or 0)


def panel_network(t, rows, live, perf, wk=None):
    t, p = (x if ok_dict(x) else {} for x in (t, perf))
    rows = rows or []
    today = date.today()
    ydays = [r for r in rows if r["date"] < today.isoformat()]
    this_m, prev_m, pm_end = month_split(rows, today)
    hours = (live or {}).get("hours") or 0
    tot, ytot, m_tot = t.get("today_total"), t.get("yesterday_total"), t.get("month_total")
    pace = tot / hours * 24 if tot and hours > 1 else None
    dim = calendar.monthrange(today.year, today.month)[1]
    mpace = (sum(day_total(r) for r in this_m) / len(this_m) * dim) if this_m else None
    prev_dim = calendar.monthrange(pm_end.year, pm_end.month)[1]
    prev_tot = sum(day_total(r) for r in prev_m) if len(prev_m) >= prev_dim - 2 else None  # only a (nearly) complete month
    D, U = "var(--c1)", "var(--c2)"
    ud = lambda k: f"{gb(t.get(k + '_rx'))} down, {gb(t.get(k + '_tx'))} up" if t.get(k + "_rx") is not None else ""
    top = figs(("Download now", *rate_txt(p.get("rx_rate"))), ("Upload now", *rate_txt(p.get("tx_rate"))),
               ("Internet today", gb(tot), "", ud("today") or NO_LIVE), ("This month", gb(m_tot), "", f"On pace for {gb(mpace)}" if mpace else ""))
    legend = [("Downloaded", D), ("Uploaded", U)]
    last7, last30 = ydays[-7:], ydays[-30:]
    g = lambda v: f"{v:.1f} GB" if v < 10 else f"{v:.0f} GB"
    ser = lambda rs: [("Downloaded", D, [(r["rx_bytes"] or 0) / 1e9 for r in rs]), ("Uploaded", U, [(r["tx_bytes"] or 0) / 1e9 for r in rs])]
    tots = [day_total(r) for r in last30]
    used = (val("Today", ud("today"), gb(tot)) + val("Yesterday", ud("yesterday"), gb(ytot)) + val(f"{today:%B}", ud("month"), gb(m_tot)))
    wk = wk or {}
    if wk.get("outages") is None:
        conn = '<p class="empty">No check yet, or it is switched off.</p>'
    else:
        out_, long_ = wk["outages"], wk["longest"]
        conn = (val("Delay", "Time to reach the internet", "No answer" if wk["delay"] is None else f"{wk['delay']:.0f} ms")
                + item("Outages, 7 days", f"Longest about {long_} min" if out_ else "", tag(out_, "warn") if out_ else tag("None", "ok")))
    notes = [x for x in (f"Today: {first_low(trend(pace, ytot, 'yesterday'))}." if pace and ytot else "",
                         f"This month: {first_low(trend(mpace, prev_tot, pm_end.strftime('%B')))}." if mpace and prev_tot else "") if x]
    return page("network", top
                + box("Internet per day, last 7 days", bar_chart([_day_label(r["date"]) for r in last7], ser(last7), g, value_labels=[gb(day_total(r)) for r in last7],
                                                                 legend=legend, what="Internet data per day"))
                + box("Internet per day, last 30 days", bar_chart([datetime.fromisoformat(r["date"]).strftime("%d %b") for r in last30], ser(last30), g,
                                                                  legend=legend, what="Internet data per day"),
                      f"{gb(sum(tots))} over {len(tots)} day{'s' if len(tots) != 1 else ''}, about {gb(sum(tots) / len(tots))} a day." if tots else "One bar appears per day.")
                + half(box("Data used", used, " ".join(notes)), box("Connection", conn, "Checked every 5 minutes, so shorter drops can be missed."))
                + half(
                       box("What counts", item("Counted", "Bots, Minecraft through playit, updates, Docker downloads, deploys")
                           + item("Not counted", "Anything inside your home, Docker-internal and Tailscale traffic"),
                           "Only traffic your internet provider counts. The live speed above is all traffic, including at home.")))


# ------------------------------------------------------------------ Immich
def panel_immich(i):
    i = i if isinstance(i, dict) else {}
    qa, qw = i.get("queue_active"), i.get("queue_waiting")
    du = i.get("disk_used_percent")
    top = figs(("Photos", num(i.get("photos"))), ("Videos", num(i.get("videos"))), ("Library", gb(i.get("usage_bytes"))),
               ("Photo drive", whole(du), "%", f"{esc(i.get('disk_free') or '—')} free", level(du, 80, 90)))
    if qa is None:
        work = '<p class="empty">Not connected.</p>'
    else:
        work = item("Background work", "Nothing to process" if qa + qw == 0 else f"{qa} running, {qw} waiting", tag("Idle", "ok") if qa + qw == 0 else tag("Working"))
    out = top + box("Right now", work, "After uploads Immich makes thumbnails and reads photo details. A queue for a while is normal.")
    if i.get("error"):
        out = box("Immich isn't connected", f"<p>{esc(i['error'])}</p>", "Set IMMICH_URL and IMMICH_API_KEY. The README shows how.") + out
    return page("immich", out)


# ------------------------------------------------------------------ Bots and automation
def container_state(c):
    """-> (text, level) for one container, the same words everywhere."""
    if c.get("oneoff"):
        return "One-off run, finished", None
    if c.get("ignored"):
        return (c["state"] or "?").capitalize() + (", muted" if c["ignored"] == "mute" else ", ignored"), None
    if c["state"] == "running":
        return "Running", "ok"
    if c.get("world"):
        return "Stopped, managed by MC Panel", None
    if c.get("manual_stop"):
        return "Stopped by you", None
    if c.get("off_ok"):
        return "Stopped on purpose", None
    return c["state"].capitalize() if c["state"] == "restarting" else "Stopped", "bad"


def container_item(c, href=True):
    st, lv = container_state(c)
    r = c.get("restarts") or 0
    sub = [f"Up {esc(c.get('uptime') or '?')}" if c["state"] == "running" else esc(c.get("status") or "")]
    if c["state"] == "running":
        sub += [gb(c.get("mem_bytes")), f"{r} restart{'s' if r != 1 else ''}" if r else "no restarts"]
    return item(esc(c["name"]), ", ".join(x for x in sub if x), tag(st, lv), f"#logs-{c['name']}" if href else "")


def panel_bots(d, tr, g):
    cs = (d.get("containers") or []) if ok_dict(d) else []
    bots = "".join(container_item(c) for c in cs if "bot" in re.split(r"[-_]", c["name"].lower()))
    st = tr.get("status") if ok_dict(tr) else None
    g = g if isinstance(g, dict) else {}
    rs, res = g.get("runner_status"), g.get("last_run_status")
    failed = res in ("failure", "cancelled", "timed_out")
    auto = (item("GitHub runner", esc(g.get("runner_note") or g.get("runner") or ""),
                 tag({"idle": "Ready", "busy": "Deploying", "offline": "Offline"}.get(rs, "Not set"), {"idle": "ok", "busy": "ok", "offline": "bad"}.get(rs)))
            + item("Last deploy", f"{esc(g.get('last_run_repo') or 'None yet')}, {ago(g.get('last_run_at')) or 'never'}",
                   tag("Worked", "ok") if res == "success" else tag("Failed", "bad") if failed else tag(res or "—"))
            + item("Energy tracker", f"Last reading {ago(tr.get('last_update')) or 'unknown'}" if ok_dict(tr) else "",
                   tag({"running": "Running", "stale": "Stuck", "stopped": "Stopped"}.get(st, "Not set"), {"running": "ok", "stale": "warn", "stopped": "bad"}.get(st))))
    return page("bots", half(box("Bots", bots or '<p class="empty">No bot containers found. Any container with "bot" in its name shows here.</p>', "Press one to see its logs."),
                             box("Automation", auto, esc(g["error"]) if g.get("error") else "Pushing to main on GitHub rebuilds that app on this server.")))


def panel_minecraft(d, sec):
    worlds = [c for c in (d.get("containers") or []) if c.get("world")] if ok_dict(d) else []
    pl = sec.get("playit") if ok_dict(sec) else None
    return page("minecraft", box("Worlds", "".join(container_item(c) for c in worlds) or '<p class="empty">No MC Panel worlds found.</p>',
                                 "Start and stop worlds in MC Panel. A stopped world is normal and never raises an alert.")
                + box("Friends outside your home", item("playit tunnel", "If it is down, they can't connect",
                                                        tag({"running": "Running", "stopped": "Not running"}.get(pl, "Unknown"), {"running": "ok", "stopped": "bad"}.get(pl)))))


# ------------------------------------------------------------------ Containers
def panel_docker(d):
    if not ok_dict(d):
        return page("docker", box("Docker isn't reachable", f'<p>{esc(str((d or {}).get("error", "")))}</p>'))
    cs = d["containers"]
    down = d.get("down") or []
    total_mem = sum(c.get("mem_bytes") or 0 for c in cs)
    trs = []
    for c in cs:
        st, lv = container_state(c)
        mem = c.get("mem_bytes")
        trs.append(f'<tr><td><a href="#logs-{esc(c["name"])}"><span class="dot" style="--c:{LEVEL_COLOUR[lv]}"></span>{esc(c["name"])}</a>'
                   f'<small class="st">{esc(st)}</small></td><td class="wide mut">{esc(c.get("uptime") or "—")}</td>'
                   f'<td class="r">{gb(mem) if mem else "—"}</td><td class="r">{c.get("restarts") or 0}</td></tr>')
    table = ('<table class="num"><thead><tr><th>Container</th><th class="wide">Up for</th><th class="r">Memory</th><th class="r">Restarts</th></tr></thead>'
             f'<tbody>{"".join(trs)}</tbody></table>')
    return page("docker", figs(("Running", d["running"], f"of {d['expected']}", "Down: " + ", ".join(esc(n) for n in down) if down else "Everything that should run is running",
                                "bad" if down else None),
                               ("Memory", gb(total_mem), "", "All containers together"), ("Disk", gb(d.get("disk_total"))), ("Unused", gb(d.get("disk_reclaimable"))))
                + box("All containers", table, "Press a container to see its logs. Stopped worlds and apps you switched off are not counted."))


# ------------------------------------------------------------------ Limits
MIB = 1 << 20
LIMIT_STEPS = (64, 128, 192, 256, 384, 512, 768, 1024, 1536, 2048, 3072, 4096, 6144, 8192)  # MB, Docker's "m" (MiB)


def mib_parts(b):
    """Bytes -> ('3', 'GB') / ('256', 'MB'), counted the way Docker limits are (1 GB = 1024 MB)."""
    v = (b or 0) / MIB
    if v >= 1024:
        g = v / 1024
        return (f"{g:.0f}" if abs(g - round(g)) < .05 else f"{g:.1f}"), "GB"
    return ("<1" if 0 < v < 1 else f"{v:.0f}"), "MB"


def mib(b):
    return " ".join(mib_parts(b))


def suggest_limit(used_bytes):
    """A memory limit in MB: about 3x normal use, so peaks fit but a leak is stopped. At least 64 MB."""
    need = max(used_bytes or 0, 0) * 3 / MIB
    return next((s for s in LIMIT_STEPS if s >= need), int(-(-need // 1024) * 1024))


PIN_FORM = ('<form class="pinform" data-pin><label>PIN required</label>'
            '<input type="password" inputmode="numeric" autocomplete="current-password" name="pin" placeholder="Admin PIN" required>'
            '<button type="submit" class="mbtn">Unlock</button><span class="pinmsg" aria-live="polite"></span></form>')


def limit_menu(c, mb, admin="on", label="Set limit"):
    """Menu to set an app's memory limit now, plus the compose line that makes it permanent."""
    svc = (c.get("labels") or {}).get("com.docker.compose.service") or c["name"]
    name, key = esc(c["name"]), esc(f"lim-{c['name']}")
    if admin == "locked":
        inner = PIN_FORM
    else:
        inner = (f'<form class="pinform limform" data-limit="{name}"><label for="in-{key}">Memory limit for {name}, in MB</label>'
                 f'<input id="in-{key}" type="number" name="mb" min="32" step="32" value="{mb}" required>'
                 f'<button type="submit" class="mbtn">Apply now</button><span class="pinmsg" aria-live="polite"></span></form>'
                 f'<p class="lhelp">Applies right away, without a restart. It lasts until the app is recreated '
                 f'(<code>docker compose up</code>). To keep it, also add this under <b>{esc(svc)}</b> in its compose file:</p>'
                 f'<pre class="logs" id="{key}">    mem_limit: {mb}m</pre>'
                 f'<button type="button" class="copy" data-copy="{key}">Copy</button>')
    return f'<details class="imenu" id="menu-{key}"><summary>{label}</summary><div class="mpop">{inner}</div></details>'


def cpu_menu(c, cpus, admin="on", label="Set"):
    """Menu to set how many cores an app may use, plus the compose line that makes it permanent."""
    svc = (c.get("labels") or {}).get("com.docker.compose.service") or c["name"]
    name, key = esc(c["name"]), esc(f"cpu-{c['name']}")
    if admin == "locked":
        inner = PIN_FORM
    else:
        inner = (f'<form class="pinform limform" data-limit="{name}"><label for="in-{key}">CPU limit for {name}, in cores</label>'
                 f'<input id="in-{key}" type="number" name="cpus" min="0.1" max="{CORES}" step="0.1" value="{cpus:g}" required>'
                 f'<button type="submit" class="mbtn">Apply now</button><span class="pinmsg" aria-live="polite"></span></form>'
                 f'<p class="lhelp">The most of your {CORES} cores this app can use. {CORES} means no limit. Applies right away, '
                 f'without a restart, until the app is recreated. To keep it, also add this under <b>{esc(svc)}</b> in its compose file:</p>'
                 f'<pre class="logs" id="{key}">    cpus: {cpus:g}</pre>'
                 f'<button type="button" class="copy" data-copy="{key}">Copy</button>')
    return f'<details class="imenu" id="menu-{key}"><summary>{label}</summary><div class="mpop">{inner}</div></details>'


def panel_limits(d, ram_total=None, ooms=None, admin="on", set_here=None, cpu_here=None):
    if not ok_dict(d):
        return page("limits", box("Docker isn't reachable", f'<p>{esc(str((d or {}).get("error", "")))}</p>'))
    allc = d.get("containers") or []
    cs = sorted((c for c in allc if c["state"] == "running" and not c.get("world") and not c.get("oneoff")),
                key=lambda c: -(c.get("mem_bytes") or 0))
    worlds = [c for c in allc if c.get("world")]
    limited = [c for c in cs if c.get("mem_limit")]
    free = [c for c in cs if not c.get("mem_limit")]
    using = sum(c.get("mem_bytes") or 0 for c in cs)
    caps = sum(c["mem_limit"] for c in limited)
    ram = ram_total or 0

    out = ""
    if free:
        n = len(free)
        out += (f'<div class="alert warn"><div class="g"><b>{n} app{"s have" if n != 1 else " has"} no memory limit</b>'
                f'<p>If one of them leaks memory, it can use all {mib(ram) + " of" if ram else "the"} RAM and slow down or crash everything else, '
                f'including Minecraft. Each one has a suggested limit below.</p></div></div>')
    cv, cu = mib_parts(caps)
    out += figs(("Apps with a memory limit", len(limited), f"of {len(cs)}", "", "warn" if free else None),
                ("Using right now", *mib_parts(using)),
                ("If every limited app hit its limit", cv, cu + (f" of {mib(ram)}" if ram else ""), "",
                 "bad" if ram and caps > ram else None),
                ("Killed for memory, last 30 days", "—" if ooms is None else ooms, "", "", "bad" if ooms else None))

    if ram:
        big = sorted(limited, key=lambda c: -c["mem_limit"])
        colours = ("var(--c1)", "var(--c3)")
        parts = [(c["name"], c["mem_limit"], colours[i], mib(c["mem_limit"])) for i, c in enumerate(big[:2])]
        rest = sum(c["mem_limit"] for c in big[2:])
        if rest:
            parts.append(("Small apps", rest, "var(--c2)", mib(rest)))
        parts.append(("Not limited", max(ram - caps, 0), "var(--sunk)", mib(max(ram - caps, 0))))
        out += box("How memory is shared out", '<p class="mut">Each block is a limit. The grey part is RAM that any app without a limit can take.</p>'
                   + split(parts))

    trs = []
    for c in cs:
        used, cap = c.get("mem_bytes") or 0, c.get("mem_limit") or 0
        name = (f'<a href="#logs-{esc(c["name"])}">{esc(c["name"])}</a>')
        if cap:
            pct = used / cap * 100
            lv = "bad" if pct >= 90 else "warn" if pct >= 75 else None
            use = (f'<span class="num">{mib(used)}</span> <span class="mut">· {pct:.0f}% of limit</span>{meter(pct, lv)}')
            here = (set_here or {}).get(c["name"]) == cap >> 20
            lim = f'<b class="num">{mib(cap)}</b>' + ('<small class="st lsug">Set here, not in compose yet</small>' if here else "")
            st = ((tag("Ran out of memory", "bad") if c.get("oom") else tag("Near its limit", lv) if lv else tag("OK", "ok"))
                  + limit_menu(c, cap >> 20, admin, "Change"))
        else:
            mb = suggest_limit(used)
            use = f'<span class="num">{mib(used)}</span>'
            lim = f'{tag("No limit", "warn")}<small class="st lsug">Suggested {mib(mb * MIB)}</small>'
            st = limit_menu(c, mb, admin)
        cpu = c.get("cpu_limit") or 0
        cpu_txt = (f"{cpu:g} core{'s' if cpu != 1 else ''}" if cpu else "None") + (", low priority" if 0 < (c.get("cpu_shares") or 0) < 1024 else "")
        cpu_note = '<small class="st lsug">Set here, not in compose yet</small>' if cpu and (cpu_here or {}).get(c["name"]) == cpu else ""
        cpu_cell = (f'<span class="mut">{esc(cpu_txt)}</span>'
                    + cpu_menu(c, cpu or 1, admin, "Change" if cpu else "Set") + cpu_note)
        trs.append(f'<tr><td>{name}</td><td class="luse">{use}</td><td>{lim}</td>'
                   f'<td class="lcpu">{cpu_cell}</td><td class="r">{st}</td></tr>')
    table = ('<table class="lim"><thead><tr><th>App</th><th>Memory now</th><th>Limit</th><th>CPU limit</th>'
             f'<th class="r">Status</th></tr></thead><tbody>{"".join(trs)}</tbody></table>')
    out += (box("Every app", table or '<p class="empty">No running apps.</p>',
            "Suggested limits are about 3 times what each app uses now, so normal peaks fit but a leak gets stopped. "
            "Set limit (memory) and Set (CPU) apply right away, without a restart. To keep them after the app is recreated, "
            "add the line each one shows to the app's compose file."))
    if worlds:
        out += box("Not counted", item(", ".join(esc(c["name"]) for c in worlds),
                                       "Minecraft worlds. MC Panel sets their memory when it starts them."))
    return page("limits", out)


# ------------------------------------------------------------------ Security
def panel_security(s, has_password=False, has_pin=False):
    s = s if ok_dict(s) else {}
    f, ufw, pl = s.get("failed_ssh_24h"), s.get("ufw"), s.get("playit")
    server = (item("Failed SSH logins", "Last 24 hours" if f is not None else "auth.log is not readable",
                   tag("—") if f is None else tag(f, level(f, 1, 20) if f else "ok"))
              + item("Firewall", "ufw", tag({"enabled": "On", "disabled": "Off"}.get(ufw, "Unknown"), {"enabled": "ok", "disabled": "warn"}.get(ufw)))
              + item("playit tunnel", "For Minecraft friends", tag({"running": "Running", "stopped": "Not running"}.get(pl, "Unknown"), {"running": "ok", "stopped": "bad"}.get(pl))))
    login = (item("Password", "Needed to see anything" if has_password else "Anyone on your network can open this dashboard", tag("On", "ok") if has_password else tag("Not set", "warn"))
             + item("Admin PIN", "Needed to ignore or mute" if has_pin else "Anyone who can open this can ignore and mute", tag("On", "ok") if has_pin else tag("Not set", "warn")))
    if has_password:
        login += '<div class="acts"><button type="button" class="btn" data-signout-all>Sign out every device</button></div>'
    return page("security", half(box("Server", server, "To turn the firewall on, run <code>sudo ufw allow OpenSSH</code>, then <code>sudo ufw enable</code>. "
                                     "Ports published by Docker skip ufw." if ufw == "disabled" else "Ports published by Docker skip ufw."),
                                 box("This dashboard", login, "" if has_password else "Set DASHBOARD_PASSWORD to add a login.")))


# ------------------------------------------------------------------ Home
def panel_home(sysd, bat, hist, e, rows, live, t, d, imm, g, attention, ld=None, recent=None):
    s = sysd if ok_dict(sysd) else {}
    red = [a for a in attention if a[0] == "🔴"]
    todo = [a for a in attention if a[0] not in ("🔴", "⚪")]
    quiet = [a for a in attention if a[0] == "⚪"]  # ignored / muted: shown grey, not counted
    apps = f"{d['running']} of {d.get('expected') or d['total']} apps are up." if ok_dict(d) else "Docker is not reachable."
    jobs = f" {len(todo)} small job{'s' if len(todo) != 1 else ''} when you have time." if todo else ""
    if red:
        title = esc(red[0][1]) if len(red) == 1 else f"{len(red)} problems need you"
    else:
        title = "Everything is running" if ok_dict(d) else "Can't see your apps"
    head = f'<div class="ph"><h1>{title}</h1><p>{apps}{jobs}</p></div>'
    alerts = "".join(f'<div class="alert">{icon("alert-outline", "var(--bad)", 24)}<div class="g"><b>{esc(w)}</b><div>{esc(x)}</div></div>'
                     f'<a class="btn" href="#{"incidents" if tab == "docker" else tab}">See what happened</a></div>' for _, w, x, tab in red)
    tc, cpu, rp, dp = s.get("cpu_temp_c"), s.get("cpu_percent"), s.get("ram_percent"), s.get("disk_percent")
    b = bat if ok_dict(bat) else {}
    ch = b.get("charge_percent")
    on_batt = (b.get("status") or "").lower() == "discharging"

    def vit(href, name, v, unit, lv, pct, sub):
        cls = f' class="{lv}"' if lv in ("warn", "bad") else ""
        return f'<a href="#{href}"><span>{name}</span><strong{cls}>{v}<small>{unit}</small></strong>{meter(pct, lv)}<span>{sub}</span></a>'
    vitals = ('<div class="vit num">' + vit("performance", "Processor", whole(cpu), "%", level(cpu, 70, 90), cpu, "Busy" if (cpu or 0) >= 70 else "Fine")
              + vit("performance", "Temperature", whole(tc), "°C", level(tc, 75, 90), tc, "Fine up to 80")
              + vit("performance", "Memory", whole(rp), "%", level(rp, 80, 92), rp, f"{gb((s.get('ram_total_bytes') or 0) - (s.get('ram_used_bytes') or 0))} free")
              + vit("storage", "Disk", whole(dp), "%", level(dp, 80, 90), dp, f"{gb((s.get('disk_total_bytes') or 0) - (s.get('disk_used_bytes') or 0))} free")
              + vit("power", "Battery", whole(ch), "%", "bad" if on_batt else None, ch, battery_text(b)) + "</div>")
    quick = [l for l in (ld or {}).get("links", []) if l["group"] != "External"]
    launch = ('<div class="launch">' + "".join(
        f'<a {link_attrs(l)}>{icon(l["icon"], "var(--acc)", 26)}{esc(l["name"])}'
        + ("" if l["state"] == "running" else '<span class="dot" role="img" aria-label="Stopped" style="--c:var(--bad)"></span>') + "</a>" for l in quick) + "</div>"
        if quick else '<p class="empty">No apps with a web page found yet. Any container that publishes a port shows up here.</p>')
    jobs_ = "".join(item(esc(w), esc(x), tag("To do", "warn"), f"#{tab}") for _, w, x, tab in todo)
    jobs_ += "".join(item(esc(w), esc(x), tag("Ignored"), f"#{tab}") for _, w, x, tab in quiet)
    e, tt, i = (x if isinstance(x, dict) else {} for x in (e, t, imm))
    g = g if isinstance(g, dict) else {}
    tk, tot, res = e.get("today_kwh"), tt.get("today_total"), g.get("last_run_status")
    qa = i.get("queue_active")
    today_ = (item(f"{tk:.2f} kWh" if tk is not None else "Power", (f"₹{e.get('today_cost_inr') or 0:.2f} today" + (f", about ₹{e['projected_bill_inr']:.0f} this month" if e.get("projected_bill_inr") else ""))
                   if tk is not None else NO_LIVE, "", "#power", "flash-outline")
              + item(f"{gb(tot)} internet" if tot is not None else "Internet", f"{gb(tt.get('today_rx'))} down, {gb(tt.get('today_tx'))} up" if tot is not None else NO_LIVE, "", "#network", "earth")
              + item(f"{num(i.get('photos'))} photos", esc(i.get("error") or "Not connected") if qa is None else "Immich has nothing to process" if qa + i.get("queue_waiting", 0) == 0
                     else f"Immich is processing, {i.get('queue_waiting')} waiting", "", "#immich", "image-multiple-outline")
              + item("Last deploy worked" if res == "success" else "Last deploy failed" if res in ("failure", "cancelled", "timed_out") else "Deploys",
                     f"{esc(g.get('last_run_repo') or 'None yet')}, {ago(g.get('last_run_at')) or 'never'}", "", "#bots", "source-branch"))
    return page("home", head + alerts + vitals + '<div class="two"><div>' + box("Open an app", launch, "", ("All apps", "#apps")) + recent_incidents_card(recent)
                + "</div><div>" + (box("When you have time", jobs_) if jobs_ else "") + box("Today", today_) + "</div></div>")


# ------------------------------------------------------------------ Apps (auto-discovered)
GROUP_INFO = {"Minecraft": "Worlds have no web page. Start and stop them in MC Panel."}


def link_attrs(l):
    """A discovered app. The browser fills in href from its own hostname + port (web/app.js)."""
    return (f'href="#apps" target="_blank" rel="noopener" data-port="{int(l["port"])}" data-path="{esc(l["path"])}" '
            f'data-scheme="{esc(l["scheme"])}"')


def app_card(attrs, ic, name, desc, state=None, new=False):
    dot = "" if state is None else f'<span class="dot" role="img" aria-label="{"Running" if state == "running" else "Stopped"}" style="--c:var(--{"ok" if state == "running" else "bad"})"></span>'
    return (f'<a class="app" {attrs}>{icon(ic, "var(--acc)", 24)}<span class="g"><b>{esc(name)}{" " + tag("New") if new else ""}</b>'
            f'<span>{esc(desc)}</span></span>{dot}</a>')


def panel_links(ld):
    from links import EXTERNAL, GROUP_ORDER
    ld = ld if isinstance(ld, dict) else {}
    groups = {}
    for l in ld.get("links", []):
        groups.setdefault(l["group"], []).append(app_card(link_attrs(l), l["icon"], l["name"], l["description"], l["state"], l.get("new")))
    for w in ld.get("worlds", []):
        up = w["state"] == "running"
        groups.setdefault("Minecraft", []).append(app_card('href="#minecraft"', "minecraft", w["name"], "Running" if up else "Stopped",
                                                           "running" if up else None if w["managed"] else "stopped"))
    groups["External"] = [app_card(f'href="{esc(url)}" target="_blank" rel="noopener"', ic, name, desc) for name, desc, url, ic, _ in EXTERNAL]
    names = [g for g in GROUP_ORDER if g in groups] + sorted(g for g in groups if g not in GROUP_ORDER)
    out = []
    if "error" in ld:
        out.append(f'<p class="empty">Couldn\'t read Docker to find apps ({esc(str(ld["error"]))}).</p>')
    for g in names:
        note = f'<p class="mut">{GROUP_INFO[g]}</p>' if g in GROUP_INFO else ""
        out.append(f'<section class="grp"><h2>{esc("Outside the server" if g == "External" else "Your projects" if g == "Projects" else g)}</h2>{note}<div class="apps">{"".join(groups[g])}</div></section>')
    out.append('<p class="note">Every container that publishes a port appears here by itself, except databases and this dashboard. Change a name, icon or group '
               'with Docker labels such as <code>homelab.name</code>, or hide one with <code>homelab.hide=true</code>.</p>')
    return page("apps", "".join(out))


# ------------------------------------------------------------------ Incidents
INC_ICON = {"crash_loop": "restart-alert", "container_down": "stop-circle-outline", "oom": "memory", "unhealthy": "heart-broken",
            "cpu_hot": "thermometer-alert", "ram_high": "memory", "disk_high": "harddisk", "ssd_hot": "expansion-card",
            "on_battery": "battery-alert", "updates": "package-up", "reboot": "restart", "ssh_failed": "shield-key",
            "firewall_off": "wall-fire", "playit_down": "tunnel", "tracker": "lightning-bolt-circle",
            "runner_offline": "rocket-launch-outline", "deploy_failed": "rocket-launch-outline",
            "docker_unreachable": "docker"}
def ignored_tag(c):
    why = {"label": "by Docker label", "mute": "muted", "rule": "ignored"}.get(c.get("ignored"), "ignored")
    return f'<span class="igtag" title="No incidents or alerts for this container">{"muted" if why == "muted" else "ignored"}</span>'


MUTES = [(1, "1 h"), (8, "8 h"), (24, "24 h"), (168, "7 d")]


def inc_menu(inc, admin):
    """'Ignore…' menu. locked: ask for the PIN (only when one is set), on: the actions."""
    iid = inc["id"]
    if inc.get("ignored"):
        rid = inc["ignored"]
        if rid < 0:
            return '<span class="igtag">ignored by Docker label</span>'
        btn = (f'<button type="button" class="mbtn" data-unrule="{rid}">Un-ignore</button>' if admin == "on"
               else '<span class="igtag">ignored</span>')
        return f'<span class="imenu-inline"><span class="igtag">ignored</span>{btn}</span>'
    if admin == "locked":
        inner = ('<form class="pinform" data-pin><label>PIN required</label>'
                 '<input type="password" inputmode="numeric" autocomplete="current-password" name="pin" placeholder="Admin PIN" required>'
                 '<button type="submit" class="mbtn">Unlock</button><span class="pinmsg" aria-live="polite"></span></form>')
    else:
        opts = []
        if inc["kind"] == "container":
            opts.append(f'<button type="button" data-rule="container" data-incident="{iid}"><b>Ignore this container</b>'
                        f'<small>No incidents, alerts or Home items for {esc(inc["target"])}</small></button>')
        if inc.get("headline"):
            opts.append(f'<button type="button" data-rule="error" data-incident="{iid}"><b>Ignore this error everywhere</b>'
                        f'<small>Any incident with this error line</small></button>')
        opts.append('<div class="mutes"><span>Mute for</span>' + "".join(
            f'<button type="button" data-rule="mute" data-hours="{h}" data-incident="{iid}">{t}</button>' for h, t in MUTES) + "</div>")
        inner = "".join(opts)
    return (f'<details class="imenu" id="menu-{iid}"><summary>Ignore…</summary><div class="mpop">{inner}</div></details>')


def rules_section(rules, label_ignored, admin):
    n = len(rules) + len(label_ignored)
    rows_ = []
    for r in rules:
        until = ""
        if r.get("until"):
            left = max(0, int(r["until"] - time.time()))
            until = f', ends in {left // 3600} h {left % 3600 // 60} min' if left >= 3600 else f', ends in {left // 60} min'
        btn = (f'<button type="button" class="mbtn" data-unrule="{r["id"]}">Un-ignore</button>' if admin == "on"
               else '<span class="igtag">PIN required</span>')
        rows_.append(f'<div class="rrow"><span><b>{esc(r["label"] or r["value"])}</b>'
                     f'<small>{ {"container": "container", "error": "error line", "mute": "mute"}.get(r["kind"], r["kind"])}'
                     f', since {inc_when(r["created"])}{until}</small></span>{btn}</div>')
    for name in label_ignored:
        rows_.append(f'<div class="rrow"><span><b>Ignore container {esc(name)}</b><small>set by the Docker label '
                     f'<code>homelab.ignore: "true"</code>; remove the label to undo</small></span></div>')
    body = "".join(rows_) or '<p class="empty">Nothing is ignored or muted.</p>'
    return (f'<details class="manage" id="manage-ignored" data-keep><summary>Manage ignored ({n})</summary>'
            f'<div class="rlist">{body}</div></details>')


LOG_WINDOW = (8, 4)  # lines shown before/after the error line until "Show all"


def clock_txt(ts):
    t = datetime.fromtimestamp(ts)
    return f"{t.hour % 12 or 12}:{t:%M} {'am' if t.hour < 12 else 'pm'}"


def inc_when(ts):
    t = datetime.fromtimestamp(ts)
    today = date.today()
    day = "Today" if t.date() == today else "Yesterday" if t.date() == today - timedelta(days=1) else f"{t.day} {t:%b}"
    return f"{day}, {clock_txt(ts)}"


def inc_duration(inc, now=None):
    secs = int((inc.get("ended") or (now or time.time())) - inc["started"])
    if secs < 90:
        return f"{secs} s"
    if secs < 5400:
        return f"{secs // 60} min"
    if secs < 172800:
        return f"{secs // 3600} h {secs % 3600 // 60} min"
    return f"{secs // 86400} d {secs % 86400 // 3600} h"


def inc_minor(inc):
    return inc["priority"] == "low" or (inc.get("evidence") or {}).get("minor")


def inc_badge(inc):
    if inc["status"] == "open":
        c, word = (BADC if inc["priority"] != "low" else WARNC), "Open"
    else:
        c, word = (WARNC if inc_minor(inc) else OKC), "Resolved"
    return f'<span class="ibadge" style="--c:{c}">{word}, {inc_duration(inc)}</span>'


def inc_title(inc):
    return inc["title"].replace(" is crash-looping", " crash-looping")


def inc_oneline(inc):
    ev = inc.get("evidence") or {}
    if inc.get("kind") == "system":
        return ev.get("value") or inc.get("summary") or ""
    tc = ev.get("top_container_cpu")
    if tc:
        return f"Top at the time: {tc['name']} {cpu_share(tc['cpu'])}" + (f", mostly {tc['process']}" if tc.get("process") else "")
    if ev.get("note"):
        return ev["note"]
    if inc.get("headline"):
        return inc["headline"]
    if ev.get("top_processes"):
        p = ev["top_processes"][0]
        return f"Top at the time: {p['name']} {cpu_share(p['cpu'])}"
    return inc.get("summary") or ""


def exit_short(code):
    from incidents import exit_meaning
    return "—" if code is None else f"{code}"


def fact(label, value, lv=None, sub=None):
    colour = f' style="color:{LEVEL_COLOUR[lv]}"' if lv else ""
    s = f'<small>{esc(sub)}</small>' if sub else ""
    return f'<div class="fact"><span>{esc(label)}</span><b{colour}>{esc(str(value))}</b>{s}</div>'


def inc_facts(inc, alerts_on):
    ev = inc.get("evidence") or {}
    if inc.get("last_notified"):
        alert = fact("Phone alert", f"Sent {clock_txt(inc['last_notified'])}", None,
                     inc_when(inc["last_notified"]).split(",")[0])
    elif not alerts_on:
        alert = fact("Phone alert", "Not configured", None, "set NTFY_URL and NTFY_TOKEN")
    else:
        alert = fact("Phone alert", "Not sent", None, "ignored" if inc.get("ignored") else None)
    if inc["kind"] == "container":
        from incidents import exit_meaning
        code = ev.get("exit_code")
        rr = ev.get("restarts_recent")
        code_note = None
        if ev.get("exit_code") is not None:
            code_note = exit_meaning(ev["exit_code"])
            if inc["type"] == "crash_loop" and ev["exit_code"] == 0:
                code_note = "exits by itself, then Docker restarts it"
            if ev.get("state_exit_code") is not None:
                code_note = f"last stop, Docker's state says {ev['state_exit_code']}"
        restarts = f"{rr} in 15 min" if rr else (ev.get("restarts") if ev.get("restarts") is not None else "—")
        return ('<div class="facts">'
                + fact("Exit code", exit_short(code), None if code in (None, 0) else "bad", code_note)
                + fact("Restarts", restarts, "bad" if rr else None)
                + fact("Out of memory", "Yes" if ev.get("oom") else "No", "bad" if ev.get("oom") else None)
                + alert + "</div>")
    if inc["kind"] == "system":  # updates, firewall, runner...: no metric facts
        return ('<div class="facts">'
                + fact("What", ev.get("value") or inc.get("summary") or "—")
                + fact("Priority", {"urgent": "Urgent", "high": "High", "low": "Low"}.get(inc["priority"], "—"))
                + fact("Started", clock_txt(inc["started"]), None, inc_when(inc["started"]).split(",")[0])
                + alert + "</div>")
    top = inc_oneline(inc) if (ev.get("top_container_cpu") or ev.get("top_processes")) else "—"
    return ('<div class="facts">'
            + fact("Peak", ev.get("peak") or ev.get("value") or "—", "bad")
            + fact("Alert at", ev.get("limit") or "—")
            + fact("Top at the time", top.replace("Top at the time: ", ""))
            + alert + "</div>")


NOISE = ("exited", "docker restarted", "container stopped", "container started")


def inc_timeline(inc):
    tl = sorted((inc.get("evidence") or {}).get("timeline") or [], key=lambda x: x["ts"])
    # crash loops repeat "exited → restarted" many times: keep the first and last pair of each run
    # and summarise the middle, so "detected" / "alert sent" steps always stay visible
    out, run = [], []

    def flush():
        if len(run) > 4:
            middle = run[2:-2]
            exits = sum(1 for t in middle if "exited" in t["text"].lower() or "stopped" in t["text"].lower())
            out.extend(run[:2] + [{"ts": None, "text": f"… exited and restarted {exits} more time{'s' if exits != 1 else ''} …"}]
                       + run[-2:])
        else:
            out.extend(run)
        run.clear()

    for t in tl:
        if any(n in t["text"].lower() for n in NOISE):
            run.append(t)
        else:
            flush()
            out.append(t)
    flush()
    tl = out
    items = []
    for t in tl:
        when = clock_txt(t["ts"]) if t["ts"] else ""
        cls = "bad" if any(w in t["text"].lower() for w in ("exited", "stopped", "killed", "detected")) else \
              "ok" if ("back to normal" in t["text"].lower() or "resolved" in t["text"].lower()) else ""
        items.append(f'<li class="{cls}"><span class="tt">{when}</span><span>{esc(t["text"])}</span></li>')
    if inc["status"] == "open":
        items.append(f'<li class="bad now"><span class="tt">now</span><span>Still failing</span></li>')
    return f'<ol class="timeline">{"".join(items)}</ol>' if items else ""


def inc_logs(inc, title=None, note=None):
    logs = inc.get("logs") or ""
    if not logs:
        return ""
    lines = logs.splitlines()
    err = (inc.get("evidence") or {}).get("error_line")
    if err is None or err >= len(lines):
        lo, hi = max(0, len(lines) - 12), len(lines) - 1
    else:
        lo, hi = max(0, err - LOG_WINDOW[0]), min(len(lines) - 1, err + LOG_WINDOW[1])
    spans = []
    for i, l in enumerate(lines):
        cls = []
        if i == err:
            cls.append("errl")
        elif is_error_line(l):
            cls.append("warnl")
        if i < lo or i > hi:
            cls.append("far")
        spans.append(f'<span class="{" ".join(cls)}">{esc(l)}</span>' if cls else f"<span>{esc(l)}</span>")
    key = f"log-{inc['id']}"
    more = (f'<button type="button" class="linkbtn" data-showall="{key}" data-n="{len(lines)}">Show all {len(lines)} lines</button>'
            if len(lines) > hi - lo + 1 else "")
    title = title or ("Logs at the moment it crashed" if inc["kind"] == "container" and inc["type"] != "container_down"
                      else "Logs at that moment")
    note = note or f'<a href="#logs-{esc(inc["target"])}">Open the current logs</a>'
    return (f'<div class="logsec"><div class="logbar"><b>{esc(title)}</b><span class="lbtns">{more}'
            f'<button type="button" class="copy" data-copy="{key}">Copy</button></span></div>'
            f'<pre class="logs clip" id="{key}">{"".join(spans)}</pre>'
            f'<div class="lognote">Secrets are hidden. {note}</div></div>')


def inc_metric_extra(inc):
    ev = inc.get("evidence") or {}
    series = ev.get("series") or []
    out = ""
    if len(series) >= 2:
        out += line_chart([t for t, _ in series], [(inc["target"], "var(--c1)", [v for _, v in series])], height=190, W=900)
    if ev.get("top_processes"):
        out += ('<div class="topgrid">' + "".join(
            f'<div class="row"><span class="k">{esc(p["name"])}</span><span class="v">{cpu_share(p["cpu"])}</span></div>'
            for p in ev["top_processes"][:5]) + "</div>")
    if ev.get("docker_disk"):
        dd = ev["docker_disk"]
        out += ('<div class="topgrid">' + row("Docker images", gb(dd.get("images"))) + row("Volumes", gb(dd.get("volumes")))
                + row("Build cache", gb(dd.get("build_cache"))) + row("Could be freed", gb(dd.get("reclaimable"))) + "</div>")
    return out


def inc_card_full(inc, alerts_on, admin="locked"):
    open_ = inc["status"] == "open"
    c = (BADC if inc["priority"] != "low" else WARNC) if open_ else (WARNC if inc_minor(inc) else OKC)
    if inc.get("ignored"):
        c = MUTED
    code = (inc.get("evidence") or {}).get("exit_code")
    if inc.get("headline"):
        head = f'<div class="errbox"><code>{esc(inc["headline"])}</code></div>'
    elif inc["kind"] == "container" and inc.get("logs"):
        head = ('<div class="errbox none"><code>No error found in the logs'
                + (f"; it exited with code {code}" if code is not None else "") + "</code></div>")
    else:
        head = ""
    collapse = "" if open_ else '<a class="collapse" href="#incidents">Collapse</a>'
    body = (head + f'<p class="iexplain">{esc(inc.get("summary") or "")}</p>' + inc_facts(inc, alerts_on)
            + (inc_metric_extra(inc) if inc["kind"] == "metric" else "")
            + '<div class="isplit"><div><h4>Timeline</h4>' + inc_timeline(inc) + "</div></div>" + inc_logs(inc))
    return (f'<article class="icard full{" open" if open_ else ""}" id="inc-{inc["id"]}" style="--c:{c}">'
            f'<header><div class="ihl">{inc_badge(inc)}<h3>{icon(INC_ICON.get(inc["type"], "alert-circle-outline"), c, 20)}'
            f'{esc(inc_title(inc))}</h3></div><div class="ihr"><span>{inc_when(inc["started"])}</span>{collapse}'
            f'{inc_menu(inc, admin)}</div></header>'
            f'{body}</article>')


def inc_card_compact(inc, admin="locked"):
    c = WARNC if inc_minor(inc) else OKC
    if inc["status"] == "open":
        c = BADC if inc["priority"] != "low" else WARNC
    if inc.get("ignored"):
        c = MUTED
    menu = inc_menu(inc, admin)
    return (f'<div class="icard compact" id="inc-{inc["id"]}" style="--c:{c}">'
            f'<a class="icl" href="#incidents/{inc["id"]}">'
            f'<span class="ici">{icon(INC_ICON.get(inc["type"], "alert-circle-outline"), c, 20)}</span>'
            f'<span class="icm"><span class="ict">{inc_badge(inc)}<b>{esc(inc_title(inc))}</b></span>'
            f'<span class="icd">{esc(inc_oneline(inc))}</span></span>'
            f'<span class="icw">{inc_when(inc["started"])}</span></a>'
            + (f'<span class="icmenu">{menu}</span>' if menu else "") + "</div>")


def panel_incidents(items, f, stats, full, open_id, alerts_on, persistent, admin="locked", rules=(), label_ignored=()):
    top = stats.get("top")
    up = stats.get("uptime", 100)
    down_min = int(stats.get("down_secs", 0) // 60)
    tiles = figs(("Open now", stats["open"], "", "Needs you" if stats["open"] else "All clear", "bad" if stats["open"] else None),
                 ("Last 7 days", stats["week"], "", "Incidents"),
                 ("Most often", top[1] if top else 0, "time" if top and top[1] == 1 else "times", esc(top[0]) if top else "Nothing yet"),
                 ("Uptime, 7 days", f"{up:.2f}" if up < 99.995 else "100", "%", f"Apps down for {down_min} min" if down_min else "No downtime",
                  "bad" if up < 98 else "warn" if up < 99.5 else None))

    def pill_(key, value, label):
        q = dict(f, **{key: value})
        on = " on" if f.get(key) == value else ""
        return f'<a class="chip{on}" data-incf href="#incidents?show={q["show"]}&range={q["range"]}">{label}</a>'

    filters = ('<div class="filters"><span class="fgroup">' + pill_("show", "all", "All") + pill_("show", "open", "Open")
               + pill_("show", "resolved", "Resolved") + pill_("show", "apps", "Apps") + pill_("show", "system", "System")
               + pill_("show", "ignored", "Ignored")
               + '</span><span class="fgroup">' + pill_("range", "24h", "24 h") + pill_("range", "7d", "7 d") + pill_("range", "30d", "30 d")
               + "</span></div>")
    filters += rules_section(list(rules), list(label_ignored), admin)
    rank = {"urgent": 0, "high": 1, "low": 2}
    opened = sorted([i for i in items if i["status"] == "open"], key=lambda i: (rank.get(i["priority"], 3), -i["started"]))
    rest = sorted([i for i in items if i["status"] != "open"], key=lambda i: -i["started"])
    cards = []
    for i in opened + rest:
        if i["id"] == open_id or (i["status"] == "open" and not i.get("ignored")):
            cards.append(inc_card_full(full.get(i["id"]) or i, alerts_on, admin))
        else:
            cards.append(inc_card_compact(i, admin))
    empty = ('<div class="ienpty">Nothing ignored.</div>' if f.get("show") == "ignored"
             else '<div class="ienpty">No incidents here.</div>')
    foot = ('<p class="ex" style="margin-top:14px">An incident starts when a problem lasts over a minute (crashes and '
            'out-of-memory kills at once) and ends after a minute back to normal. Kept for 30 days.'
            + ("" if persistent else " <b>Kept in memory only</b> (no /data volume).") + "</p>")
    return page("incidents", tiles + filters + f'<div class="ilist" data-open="{open_id or ""}">{"".join(cards) or empty}</div>' + foot)


def panel_logs(name, logs, err_idx, headline):
    inc = {"id": f"cur-{name}", "logs": logs, "evidence": {"error_line": err_idx}, "kind": "container", "type": "current",
           "target": name}
    head = f'<div class="errbox"><code>{esc(headline)}</code></div>' if headline else ""
    sec = inc_logs(inc, title=f"Current logs: {name}", note="The last 200 lines, refreshed every 20 s.")
    return page("incidents", f'<a class="back" href="#incidents">← Incidents</a>{head}'
                             f'<article class="icard full" style="--c:var(--ink3)">{sec}</article>')


def recent_incidents_card(recent):
    if not recent:
        return ""
    items, n_open = recent.get("items") or [], recent.get("open") or 0
    rank = {"urgent": 0, "high": 1, "low": 2}
    items = sorted(items, key=lambda i: (i["status"] != "open", rank.get(i["priority"], 3), -i["started"]))
    rows = "".join(item(esc(inc_title(i)), f'{inc_when(i["started"])}, {"open for" if i["status"] == "open" else "lasted"} {inc_duration(i)}',
                        tag("Open", "bad") if i["status"] == "open" else tag("Resolved"), f'#incidents/{i["id"]}') for i in items[:3])
    return box("Recent incidents" + (f" ({n_open} open)" if n_open else ""), rows or '<p class="empty">No incidents in the last 7 days.</p>',
               "", ("All incidents", "#incidents"))
