"""Interpret saved evidence identically for live and archived captures."""

import datetime as dt
import re
from pathlib import Path


def match(pattern, text, group=1):
    found = re.search(pattern, text or "", re.MULTILINE)
    return found.group(group).strip() if found else None


def vpn_status(text, complete):
    complete = complete and "Network Requests:" in text
    if "Current Networks:" in text:
        text = text.split("Current Networks:", 1)[1].split("Network Requests:", 1)[0]
    else:
        complete = False
    agents = [
        line
        for line in text.splitlines()
        if "NetworkAgentInfo{" in line
        and re.search(r"\bCONNECTED\b", line)
        and "Transports:" in line
    ]
    if any(
        re.search(r"Transports:[^]]*?\bVPN\b(?=[ &\]])", line.split("Capabilities:")[0])
        for line in agents
    ):
        return True
    if complete and agents and all("NOT_VPN" in a for a in agents):
        return False
    return None


def display_info(display):
    ids = sorted(
        set(
            re.findall(
                r"^\s*(?:Display Id=|Display |mDisplayId=)(\d+)(?:\b|:)",
                display,
                re.MULTILINE,
            )
        )
    )
    devices = [l for l in display.splitlines() if "DisplayDeviceInfo{" in l]
    primary = next(
        (l for l in devices if "FLAG_DEFAULT_DISPLAY" in l),
        devices[0] if len(devices) == 1 else "",
    )
    mode = match(r"\bmodeId[= ]+(\d+)", primary)
    return dict(
        display_ids=ids,
        display_count=len(ids) or None,
        display_devices=list(dict.fromkeys(devices)),
        current_hz=match(r"\bid=" + mode + r",[^{}]*?\bfps=([\d.]+)", primary)
        if mode
        else None,
        physical_count=sum(
            bool(re.search(r"\btype (?:INTERNAL|EXTERNAL)\b", l)) for l in set(devices)
        )
        if devices and all("type " in l for l in devices)
        else None,
        virtual_count=sum("type VIRTUAL" in l for l in set(devices))
        if devices and all("type " in l for l in devices)
        else None,
        detected_fps=sorted(set(re.findall(r"fps=([\d.]+)", primary)), key=float),
    )


def enrich(data, folder):
    def read(name):
        path = next(Path(folder).glob("0*/" + name + ".txt"), None)
        return path.read_text(encoding="utf-8-sig") if path else ""

    props = dict(
        re.findall(r"^\[(.*?)\]: \[(.*)\]$", read("getprop_raw"), re.MULTILINE)
    )
    dev, s, hw, n = [
        data[k]
        for k in (
            "device_basic",
            "screen",
            "hardware_and_runtime",
            "network_and_runtime",
        )
    ]
    dev.update(
        build_id=props.get("ro.build.id"),
        display_build=props.get("ro.build.display.id"),
        incremental=props.get("ro.build.version.incremental"),
        build_date=props.get("ro.build.date"),
    )
    w = read("wm_and_display_raw")
    config = next(
        (
            l
            for l in w.splitlines()
            if "overrideConfig=" in l and "mDisplayRotation=ROTATION_" in l
        ),
        "",
    )
    s.update(display_info(read("display_raw")))
    s.update(
        current_size=match(r"\bcur=(\d+x\d+)", w),
        app_size=match(r"\bapp=(\d+x\d+)", w),
        rotation=match(r"mDisplayRotation=ROTATION_(\d+)", config),
        window_mode=match(r"mWindowingMode=(\w+)", config),
        smallest_dp=match(r"\bsw(\d+)dp", config),
        width_dp=match(r"\bw(\d+)dp", config),
        height_dp=match(r"\bh(\d+)dp", config),
        orientation=match(r"\b(land|port)\b", config),
        font_setting=match(r"^font_scale=(.*)$", w),
        font_scale=match(r"overrideConfig=\{([\d.]+)", config),
        cutout_insets=match(r"DisplayCutout\{insets=Rect\(([^)]+)", w),
        insets=list(
            dict.fromkeys(
                l.strip()
                for l in w.splitlines()
                if "InsetsSource " in l
                and re.search("type=(statusBars|navigationBars|captionBar|ime) ", l)
            )
        )[:12],
    )
    if not s["font_scale"] and re.fullmatch(r"[\d.]+", s["font_setting"] or ""):
        s["font_scale"] = s["font_setting"]
    s.pop("has_display_cutout", None)
    s["system_bars"] = {}
    for line in s["insets"]:
        bar = re.search(
            r"type=(statusBars|navigationBars) frame=\[(\d+),(\d+)\]\[(\d+),(\d+)\] visible=(\w+)",
            line,
        )
        if bar:
            name, x, y, right, bottom, visible = bar.groups()
            s["system_bars"][name] = (
                f"{int(right) - int(x)} × {int(bottom) - int(y)} px · "
                + ("可见" if visible == "true" else "隐藏")
            )
    hw["hardware_sensor_count"] = match(r"Total (\d+) h/w sensors", read("sensors_raw"))
    hw["features"] = [
        l[8:] for l in read("features_raw").splitlines() if l.startswith("feature:")
    ]
    hw["memory_kib"] = {
        k: int(v)
        for k, v in re.findall(r"^(\w+):\s+(\d+) kB", read("meminfo_raw"), re.MULTILINE)
    }
    raw = read("network_and_runtime_raw")
    conn = read("connectivity_raw")
    evidence = conn or raw
    n["vpn_active"] = vpn_status(evidence, bool(conn))
    wifi = next(
        (
            l
            for l in evidence.splitlines()
            if "NetworkAgentInfo{" in l and "WIFI CONNECTED" in l
        ),
        "",
    )
    n["wifi"] = {
        key: match(pattern, wifi)
        for key, pattern in {
            "frequency": r"Frequency: (\d+)",
            "rssi": r"RSSI: (-?\d+)",
            "standard": r"Wi-Fi standard: (\d+)",
            "tx": r"Tx Link speed: (\d+)",
            "rx": r"Rx Link speed: (\d+)",
            "dns": r"DnsAddresses: \[([^]]+)",
            "gateway": r"0\.0\.0\.0/0 -> ([\d.]+)",
            "ipv6": r"LinkAddresses: \[[^]]*?([\da-f:]*:[\da-f:]+/\d+)",
            "interface": r"InterfaceName: (\S+)",
        }.items()
    }
    n["wifi"]["validated"] = bool(re.search(r"\bVALIDATED\b", wifi)) if wifi else None
    n["default_network"] = match(r"Active default network:\s*(\d+)", conn)
    n["transport"] = next(
        (
            match(r"Transports: ([A-Z_|]+)", line)
            for line in conn.splitlines()
            if "NetworkAgentInfo{network{" + str(n["default_network"]) + "}" in line
        ),
        None,
    )
    n["load"] = match(r"load average:\s*([\d., ]+)", n["uptime"])
    n["running_time"] = match(r" up\s+(.+?),\s+\d+ users?", n["uptime"])
    n["foreground"] = match(r"\bu\d+ ([\w.$]+/[\w.$]+)", n["top_activity"])
    n["task"] = match(r"\bt(\d+)\b", n["top_activity"])
    n["proxy_setting"] = match(r"^=== http_proxy ===\n([^\n]*)", raw)
    data.setdefault("capture", {"mode": "历史重建", "log": []})
    data.setdefault("extra", {})
    data["schema_version"] = 2
    for p in data["packages"]:
        if p.get("installer") == "null":
            p["installer"] = None
        first, last = p.get("first_install_time") or "", p.get("last_update_time") or ""
        p["suspect_update"] = last.startswith(("1970-01-01", "2009-01-01"))
        p["suspect_install"] = first.startswith(("1970-01-01", "2009-01-01"))
        p["reversed_time"] = bool(last and first and last < first)
    notes = []

    def note(section, label, detail):
        notes.append([section, label, detail])

    for key, title in [("size", "分辨率"), ("density_dpi", "显示密度")]:
        if s["override_" + key]:
            note(
                "screen",
                "已覆写",
                f"{title}由 {s['physical_' + key] or '未知'} 调整为 {s['override_' + key]}",
            )
    try:
        days = (
            dt.date.fromisoformat(data["collected_at"][:10])
            - dt.date.fromisoformat(dev["security_patch"])
        ).days
        if days > 365:
            note("system", "需关注", f"安全补丁距采集日 {days} 天，建议核对系统版本")
    except (ValueError, TypeError):
        pass
    if (
        n["load"]
        and hw.get("cpu_cores")
        and re.fullmatch(r"\d+(?:\.\d+)?", n["load"].split(",")[0])
        and float(n["load"].split(",")[0]) > hw["cpu_cores"]
    ):
        note("resources", "需关注", "1 分钟平均负载超过核心数，结合 CPU 和 I/O 复查")
    count = sum(p["suspect_update"] for p in data["packages"])
    if count:
        note("apps", "待核实", f"{count} 个包的更新时间落在 1970 或 2009 年的可疑日期")
    if n["vpn_active"] is None:
        note(
            "network",
            "证据不足",
            "无法确认 VPN 状态，网络请求中的 NOT_VPN 不能证明 VPN 已连接",
        )
    if not s["display_ids"]:
        note("screen", "证据不足", "缺少可核实的显示器 ID，未推断屏幕数量")
    data["findings"] = notes
