"""Android telemetry with opt-in foreground Monkey testing and screenshots."""

import hashlib
import struct

import secrets
import csv
import datetime as dt
import json
import re
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

PROFILE_SECONDS = 60

SAMPLE = """cat /proc/uptime; head -1 /proc/stat; grep -E '^(MemTotal|MemAvailable|SwapTotal|SwapFree):' /proc/meminfo; cat /proc/net/dev; echo __PS__; ps -A -o PID,USER,RSS,TIME+,S,NAME"""


def parse_sample(raw):
    head, sep, body = raw.partition("__PS__")
    if not sep:
        raise ValueError("缺少进程列表")
    ticks = list(map(int, re.search(r"^cpu\s+(.+)", head, re.M)[1].split()[:8]))
    ram = {k: int(v) for k, v in re.findall(r"(\w+):\s+(\d+) kB", head)}
    net = {}
    for line in head.splitlines():
        if ":" in line:
            name, values = line.strip().split(":", 1)
            fields = values.split()
            if len(fields) >= 16 and name != "lo":
                net[name] = (int(fields[0]), int(fields[8]))
    processes = {}
    for line in body.splitlines():
        cols = line.split(None, 5)
        if len(cols) < 5 or not cols[0].isdigit():
            continue
        pid, user, rss, elapsed, state = cols[:5]
        name = cols[5].strip() if len(cols) > 5 else "?"
        try:
            seconds = sum(
                float(part) * 60**i
                for i, part in enumerate(reversed(elapsed.split(":")))
            )
            processes[int(pid)] = (name, user, int(rss), seconds, state)
        except ValueError:
            continue
    if not processes:
        raise ValueError("ps 不支持 TIME+ 或未返回进程")
    return dict(
        time=float(head.split()[0]), cpu=ticks, mem=ram, net=net, proc=processes
    )


def summarize(samples, app, interface):
    last = samples[-1]
    duration = last["time"] - samples[0]["time"]
    points = []

    def selected(p):
        return app and (p[0] == app or p[0].startswith(app + ":"))

    for prev, now in zip(samples, samples[1:]):
        seconds = now["time"] - prev["time"]
        ticks = [b - a for a, b in zip(prev["cpu"], now["cpu"])]
        total = sum(ticks)
        mem = now["mem"]

        def rate(i):
            if interface in prev["net"] and interface in now["net"]:
                delta = now["net"][interface][i] - prev["net"][interface][i]
                if delta >= 0:
                    return round(delta / seconds / 1024, 2)

        tasks = [(pid, p) for pid, p in now["proc"].items() if selected(p)]
        deltas = [
            p[3] - prev["proc"][pid][3]
            for pid, p in tasks
            if pid in prev["proc"] and prev["proc"][pid][:2] == p[:2]
        ]
        points.append(
            dict(
                t=round(now["time"] - samples[0]["time"], 2),
                cpu=round(100 * (total - ticks[3] - ticks[4]) / total, 2),
                wait=round(100 * ticks[4] / total, 2),
                available=round(mem["MemAvailable"] / 1024, 1)
                if "MemAvailable" in mem
                else None,
                swap=round((mem["SwapTotal"] - mem["SwapFree"]) / 1024, 1)
                if "SwapTotal" in mem
                else None,
                rx=rate(0),
                tx=rate(1),
                count=len(now["proc"]),
                appCpu=round(sum(deltas) * 100 / seconds, 2)
                if deltas and min(deltas) >= 0 and len(deltas) == len(tasks)
                else None,
                appRss=round(sum(p[2] for _, p in tasks) / 1024, 1) if tasks else None,
            )
        )
    rows = []
    for pid, (name, user, rss, cpu, state) in last["proc"].items():
        first = last
        for s in reversed(samples[:-1]):
            if (
                pid not in s["proc"]
                or s["proc"][pid][:2] != (name, user)
                or s["proc"][pid][3] > first["proc"][pid][3]
            ):
                break
            first = s
        span = round(last["time"] - first["time"], 2)
        base = first["proc"][pid]
        rows.append(
            dict(
                pid=pid,
                name=name,
                user=user,
                state=state,
                rss=round(rss / 1024, 2),
                change=round((rss - base[2]) / 1024, 2) if span else None,
                cpu=round((cpu - base[3]) * 100 / span, 2) if span else None,
                span=span,
            )
        )
    return dict(
        duration=round(duration, 2),
        points=points,
        processes=rows,
        app=app,
        interface=interface,
    )


def foreground(run):
    focus = run("dumpsys window | grep mCurrentFocus")
    activity = run(
        "dumpsys activity activities | grep -E 'topResumedActivity|mResumedActivity' | head -n 4"
    )
    current = re.search(r"mCurrentFocus=.*?\bu\d+ ([A-Za-z0-9_.]+)/", focus)
    resumed = re.findall(r"\bu\d+ ([A-Za-z0-9_.]+)/", activity)
    if not current or current[1] not in resumed:
        raise ValueError("焦点窗口与前台 Activity 不一致，停止 Monkey 和截屏")
    return current[1]


def monkey_command(package, seed, count=64):
    if not re.fullmatch(r"[A-Za-z0-9_.]+", package):
        raise ValueError("前台包名无效")
    return (
        f"monkey -p {package} -s {int(seed)} --throttle 235 "
        "--pct-touch 70 --pct-motion 30 --pct-appswitch 0 --pct-syskeys 0 "
        f"--pct-permission 0 -v -v {int(count)}"
    )


def collect(serial, folder, app=None, screens=False):
    folder = Path(folder) / "06_performance"
    folder.mkdir(exist_ok=True)
    adb = ["adb", "-s", serial]

    def run(cmd):
        return subprocess.check_output(
            adb + ["shell", cmd],
            timeout=15,
            stderr=subprocess.PIPE,
            encoding="utf8",
            errors="replace",
        )

    route = run("ip route show default; ip -o -4 addr show")
    dev = re.search(r"default .*?dev (\S+)", route) or re.search(
        r"\d+: ((?:wlan|eth|rmnet)\w*)\s+inet", route
    )
    interface = dev[1] if dev else None
    frames = []
    origin = time.monotonic()
    started = dt.datetime.now().astimezone().isoformat(timespec="milliseconds")

    def wait(offset):
        time.sleep(max(0, origin + offset - time.monotonic()))

    monkey = {}

    def shots():
        package = foreground(run)
        if app and app != package:
            raise ValueError("采集期间前台应用已切换，未执行 Monkey")
        seed = secrets.randbelow(2147483646) + 1
        cmd = monkey_command(package, seed)
        monkey.update(
            package=package,
            seed=seed,
            command=cmd,
            requested=64,
            events=0,
            status="尚未启动",
        )

        def capture(i, label):
            if foreground(run) != package:
                raise ValueError("前台包名变更，停止截屏")
            when = round(time.monotonic() - origin, 2)
            png = subprocess.check_output(
                adb + ["exec-out", "screencap", "-p"], timeout=12
            )
            if not png.startswith(b"\x89PNG") or b"IEND" not in png[-16:]:
                raise ValueError("截图不可用")
            if foreground(run) != package:
                raise ValueError("截屏时焦点发生变化，已丢弃此帧")
            filename = f"frame_{i + 1:02}.png"
            (folder / filename).write_bytes(png)
            frames.append(dict(t=when, label=label, file=filename))

        capture(0, "操作前")
        if foreground(run) != package:
            raise ValueError("前台应用已切换，未执行 Monkey")
        monkey.update(start=round(time.monotonic() - origin, 2), status="执行中")

        def inject():
            proc = subprocess.run(
                adb + ["shell", cmd],
                capture_output=True,
                encoding="utf8",
                errors="replace",
                timeout=28,
                check=False,
            )
            output = proc.stdout + "\n" + proc.stderr
            (folder / "monkey.txt").write_text(cmd + "\n" + output, encoding="utf8")
            result = re.search(r"Events injected:\s*(\d+)", output)
            events = int(result[1]) if result else None
            ok = (
                proc.returncode == 0
                and events == monkey["requested"]
                and "Monkey finished" in output
            )
            monkey.update(
                end=round(time.monotonic() - origin, 2),
                events=events,
                code=proc.returncode,
                status="已完成" if ok else "未完整执行",
            )
            if not ok:
                errors.append("Monkey 未完整执行，详见 06_performance/monkey.txt")

        with ThreadPoolExecutor(max_workers=1) as runner:
            job = runner.submit(inject)
            for i, sec in enumerate((2.1, 3.8, 5.5, 7.2, 9.1), 1):
                wait(sec)
                capture(i, ("操作后" if job.done() else "随机操作") + f" · {i:02}")
            job.result()

    samples = []
    errors = []
    with ThreadPoolExecutor(max_workers=1) as pool:
        job = pool.submit(shots) if screens else None
        # One baseline plus a read at every second, including the end point.
        for i in range(PROFILE_SECONDS + 1):
            wait(i)
            raw = run(SAMPLE)
            (folder / f"sample_{i:02}.txt").write_text(raw, encoding="utf8")
            samples.append(parse_sample(raw))
            if i % 10 == 0:
                print(f"资源趋势采样 {i}/{PROFILE_SECONDS} 秒", flush=True)
        if job:
            try:
                job.result()
            except Exception as exc:
                if monkey.get("status") == "执行中":
                    monkey["status"] = "执行中断"
                errors.append(str(exc))
    data = summarize(samples, monkey.get("package") or app, interface)
    data.update(
        start=started, frames=frames, errors=errors, planned_seconds=PROFILE_SECONDS
    )
    if monkey:
        data["monkey"] = monkey
    commands = {
        "top": "top -b -d 1 -n 2 -m 20",
        "cpuinfo": "dumpsys cpuinfo",
        "meminfo": "dumpsys meminfo",
        "thermal": "dumpsys thermalservice",
        "pressure": "cat /proc/pressure/cpu /proc/pressure/memory /proc/pressure/io",
        "vmstat": "vmstat 1 3",
    }
    if app and re.fullmatch(r"[\w.]+", app):
        commands.update(
            app_memory="dumpsys meminfo " + app, frames="dumpsys gfxinfo " + app
        )
    data["checks"] = []
    for key, cmd in commands.items():
        try:
            raw = run(cmd)
            (folder / (key + ".txt")).write_text(raw, encoding="utf8")
            lines = raw.strip().splitlines()
            if key == "frames":
                lines = [
                    l
                    for l in lines
                    if re.search(
                        "frames rendered|Janky frames|percentile|Stats since", l
                    )
                ]
            if key == "meminfo":
                lines = lines[:16] + lines[-12:]
            if key == "app_memory":
                lines = [
                    l
                    for l in lines
                    if re.search("Heap|Graphics|TOTAL|Pss |Private Dirty", l)
                ]
                m = re.search(r"TOTAL PSS:\s*(\d+)", raw)
                if m:
                    data["pss"] = round(int(m[1]) / 1024, 1)
            if key == "thermal":
                lines = [
                    l for l in lines if "Thermal Status" in l or "Temperature{" in l
                ]
            data["checks"].append(
                [
                    cmd,
                    "\n".join(lines[-28:] if key == "top" else lines[:36])
                    or "没有可解析的记录",
                ]
            )
        except subprocess.SubprocessError as exc:
            errors.append(
                cmd + " · " + (getattr(exc, "stderr", None) or str(exc)).strip()[:240]
            )
    persist(data, folder)
    return data


def annotate_session(data, folder):
    monkey = data.get("monkey")
    if monkey and (folder / "monkey.txt").is_file():
        log = (folder / "monkey.txt").read_text("utf8")
        paths = []
        for action, x, y in re.findall(
            r"Sending Touch \(ACTION_(DOWN|MOVE|UP)\): 0:\(([-.\d]+),([-.\d]+)\)", log
        ):
            if action == "DOWN":
                paths.append({"points": [], "ended": False})
            if paths:
                paths[-1]["points"].append([round(float(x), 1), round(float(y), 1)])
                paths[-1]["ended"] = action == "UP"
        monkey["paths"] = paths
        dropped = re.search(r"Dropped:.*?pointers=(\d+)", log)
        monkey["dropped"] = int(dropped[1]) if dropped else None
    seen = {}
    for i, f in enumerate(data["frames"]):
        file = folder / f["file"]
        if not file.is_file() or not re.fullmatch(r"frame_\d+\.png", f["file"]):
            continue
        image = file.read_bytes()
        f["width"], f["height"] = struct.unpack(">II", image[16:24])
        f["original"] = seen.setdefault(hashlib.sha256(image).digest(), i)
        if monkey and "start" in monkey:
            f["label"] = (
                "操作前"
                if f["t"] < monkey["start"]
                else ("操作后" if f["t"] >= monkey.get("end", 1e9) else "随机操作")
            )


def persist(data, folder):
    annotate_session(data, folder)
    memfile = folder / "meminfo.txt"
    pss = {}
    if memfile.is_file():
        block = (
            memfile.read_text(encoding="utf8")
            .partition("Total PSS by process:")[2]
            .split("Total PSS by", 1)[0]
        )
        for amount, name, pid in re.findall(
            r"^\s*([\d,]+)K:\s+(.+?) \(pid (\d+)", block, re.M
        ):
            pss[int(pid)] = (name, round(int(amount.replace(",", "")) / 1024, 2))
    for row in data["processes"]:
        name, value = pss.get(row["pid"], (None, None))
        row["pss"] = (
            value
            if name == row["name"]
            or (name == "system" and row["name"] == "system_server")
            else None
        )
    for key in ["points", "processes"]:
        with (folder / (key + ".csv")).open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=data[key][0].keys())
            writer.writeheader()
            for row in data[key]:
                writer.writerow(
                    {
                        k: "'" + v
                        if isinstance(v, str) and re.match(r"\s*[=+@-]", v)
                        else v
                        for k, v in row.items()
                    }
                )
    (folder / "performance.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf8"
    )
    return data
