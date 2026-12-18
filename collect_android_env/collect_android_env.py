#!/usr/bin/env python3

from __future__ import annotations

import argparse
import csv
import datetime

import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any


import performance
from capture_extra import collect_extra
from diagnostics import enrich, match, vpn_status
from report_view import render

LOG = []


def now():
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def run_adb(args: list[str], serial: str | None = None, timeout: int = 30) -> str:
    started = now()
    cmd = ["adb"]
    if serial:
        cmd.extend(["-s", serial])
    cmd.extend(args)
    try:
        proc = subprocess.run(
            cmd,
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        result = proc.stdout.strip()
        error = proc.stderr.strip()
        status = "成功"
        if re.search(
            "permission denied|permission denial|SecurityException",
            error + " " + result[:200],
            re.IGNORECASE,
        ):
            status = "权限不足"
        elif proc.returncode or re.match(
            "Error:|Unknown command|Can't find service", result
        ):
            status = "非零返回" if proc.returncode else "执行失败"
        elif result in ("", "null"):
            status = "无值"
        LOG.append(
            dict(
                command=" ".join(args),
                at=started,
                end=now(),
                code=proc.returncode,
                state=status,
                error=error[:300],
            )
        )
        return result if status in ("成功", "无值") else ""
    except FileNotFoundError:
        print(
            "错误：未找到 adb 命令，请确认 Android SDK platform-tools 已加入环境变量。",
            file=sys.stderr,
        )
        sys.exit(1)
    except subprocess.TimeoutExpired:
        LOG.append(
            dict(
                command=" ".join(args),
                at=started,
                end=now(),
                code=None,
                state="超时",
                error=str(timeout) + "s",
            )
        )
        return ""


def shell(command: str, serial: str | None = None, timeout: int = 30) -> str:
    return run_adb(["shell", command], serial=serial, timeout=timeout)


def list_devices() -> list[dict[str, str]]:
    out = run_adb(["devices", "-l"])
    devices = []
    for line in out.splitlines()[1:]:
        line = line.strip()
        if not line:
            continue
        parts = line.split()
        serial = parts[0]
        state = parts[1] if len(parts) > 1 else "unknown"
        props = {}
        for token in parts[2:]:
            if ":" in token:
                k, v = token.split(":", 1)
                props[k] = v
        devices.append({"serial": serial, "state": state, "details": props})
    return devices


def parse_getprop(raw: str) -> dict[str, str]:
    result: dict[str, str] = {}
    for line in raw.splitlines():
        m = re.match(r"^\[([^\]]+)\]:\s*\[(.*)\]$", line.strip())
        if m:
            result[m.group(1)] = m.group(2)
    return result


def get_screen_and_ui_info(serial: str | None) -> dict[str, Any]:
    size_out = shell("wm size", serial=serial)
    density_out = shell("wm density", serial=serial)
    display_out = shell("dumpsys display", serial=serial)
    window_out = shell("dumpsys window displays", serial=serial)
    font_scale = shell("settings get system font_scale", serial=serial)
    night_mode = shell("cmd uimode night", serial=serial)

    physical_size = None
    override_size = None
    for line in size_out.splitlines():
        if "Physical size:" in line:
            physical_size = line.split(":", 1)[1].strip()
        elif "Override size:" in line:
            override_size = line.split(":", 1)[1].strip()

    physical_density = None
    override_density = None
    for line in density_out.splitlines():
        if "Physical density:" in line:
            physical_density = line.split(":", 1)[1].strip()
        elif "Override density:" in line:
            override_density = line.split(":", 1)[1].strip()

    raw_snippet = (
        f"=== wm size ===\n{size_out}\n\n"
        f"=== wm density ===\n{density_out}\n\n"
        f"=== uimode & font_scale ===\nfont_scale={font_scale}\n{night_mode}\n\n"
        f"=== window displays ===\n" + window_out
    )
    return {
        "parsed": {
            "physical_size": physical_size,
            "override_size": override_size,
            "physical_density_dpi": physical_density,
            "override_density_dpi": override_density,
            "font_scale": font_scale if font_scale != "null" else None,
            "night_mode": night_mode,
        },
        "raw": raw_snippet,
        "display": display_out,
    }


def get_hardware_gpu_storage(
    serial: str | None, props: dict[str, str]
) -> dict[str, Any]:
    meminfo = shell("cat /proc/meminfo", serial=serial)
    total_mem_kb = None
    avail_mem_kb = None
    for line in meminfo.splitlines():
        if line.startswith("MemTotal:"):
            m = re.search(r"(\d+)", line)
            if m:
                total_mem_kb = int(m.group(1))
        elif line.startswith("MemAvailable:"):
            m = re.search(r"(\d+)", line)
            if m:
                avail_mem_kb = int(m.group(1))

    cpuinfo = shell("cat /proc/cpuinfo", serial=serial)
    processors = len(re.findall(r"^processor\s*:", cpuinfo, flags=re.MULTILINE))
    hardware = ""
    for line in cpuinfo.splitlines():
        if line.lower().startswith(("hardware", "model name")):
            hardware = line.split(":", 1)[1].strip()
            break

    sf_gles = shell("dumpsys SurfaceFlinger | grep -i -E 'GLES:|Vulkan'", serial=serial)
    gles_ver_int = props.get("ro.opengles.version", "")
    gles_ver_str = ""
    if gles_ver_int.isdigit():
        v = int(gles_ver_int)
        gles_ver_str = f"{(v >> 16) & 0xFFFF}.{v & 0xFFFF}"

    df_out = shell("df -h /data /storage/emulated 2>/dev/null || df -h", serial=serial)
    storage_entries = []
    for line in df_out.splitlines()[1:]:
        parts = line.split()
        if len(parts) >= 6:
            storage_entries.append(
                {
                    "filesystem": parts[0],
                    "size": parts[1],
                    "used": parts[2],
                    "avail": parts[3],
                    "use_percent": parts[4],
                    "mounted_on": parts[5],
                }
            )

    features_raw = shell("pm list features", serial=serial)
    features = sorted(
        line.replace("feature:", "").strip()
        for line in features_raw.splitlines()
        if line.startswith("feature:")
    )

    sensor_raw = shell("dumpsys sensorservice", serial=serial)
    sensors = []
    for line in sensor_raw.splitlines():
        m = re.match(r"^\s*0x[0-9a-fA-F]+\)\s+([^|]+)\s*\|\s*([^|]+)", line)
        if m:
            sensors.append({"name": m.group(1).strip(), "vendor": m.group(2).strip()})

    return {
        "parsed": {
            "abi_list": props.get("ro.product.cpu.abilist", ""),
            "cpu_cores": processors if processors > 0 else None,
            "cpu_hardware": hardware or props.get("ro.hardware", ""),
            "soc_manufacturer": props.get("ro.soc.manufacturer", ""),
            "soc_model": props.get("ro.soc.model", ""),
            "mem_total_mb": round(total_mem_kb / 1024, 1) if total_mem_kb else None,
            "mem_available_mb": round(avail_mem_kb / 1024, 1) if avail_mem_kb else None,
            "opengles_version": gles_ver_str,
            "gpu_renderer": sf_gles.splitlines()[0].strip()
            if sf_gles
            else props.get("ro.hardware.egl", ""),
            "storage": storage_entries,
            "key_capabilities": {
                "nfc": "android.hardware.nfc" in features,
                "bluetooth_le": "android.hardware.bluetooth_le" in features,
                "fingerprint": "android.hardware.fingerprint" in features,
                "face": "android.hardware.biometrics.face" in features,
                "vulkan": any(
                    f.startswith("android.hardware.vulkan") for f in features
                ),
                "telephony": "android.hardware.telephony" in features,
                "gps": "android.hardware.location.gps" in features,
            },
            "sensor_count": len(sensors),
            "sensors": sensors,
        },
        "cpuinfo_raw": cpuinfo,
        "meminfo_raw": meminfo,
        "df_raw": df_out,
        "features_raw": features_raw,
        "sensor_raw": sensor_raw,
    }


def get_security_and_dev_settings(
    serial: str | None, props: dict[str, str]
) -> dict[str, Any]:
    selinux = shell("getenforce", serial=serial)
    su_path = shell("which su 2>/dev/null", serial=serial)
    adb_enabled = shell("settings get global adb_enabled", serial=serial)
    dev_settings = shell(
        "settings get global development_settings_enabled", serial=serial
    )
    anim_window = shell("settings get global window_animation_scale", serial=serial)
    anim_trans = shell("settings get global transition_animation_scale", serial=serial)
    anim_dur = shell("settings get global animator_duration_scale", serial=serial)
    mock_location = shell("settings get secure mock_location", serial=serial)
    auto_time = shell("settings get global auto_time", serial=serial)

    return {
        "selinux_status": selinux,
        "verified_boot_state": props.get("ro.boot.verifiedbootstate", ""),
        "bootloader_flash_locked": props.get("ro.boot.flash.locked", ""),
        "build_type": props.get("ro.build.type", ""),
        "build_tags": props.get("ro.build.tags", ""),
        "su_binary_found": bool(su_path),
        "su_path": su_path,
        "adb_enabled": adb_enabled,
        "developer_options_enabled": dev_settings,
        "animation_scales": {
            "window": anim_window,
            "transition": anim_trans,
            "animator": anim_dur,
        },
        "mock_location": mock_location,
        "auto_time_sync": auto_time,
    }


def get_network_battery_runtime(
    serial: str | None, props: dict[str, str]
) -> dict[str, Any]:
    ip_out = shell("ip -o -4 addr show", serial=serial)
    ipv4_list = []
    for line in ip_out.splitlines():
        m = re.search(r"^\d+:\s+(\S+)\s+inet\s+([0-9./]+)", line.strip())
        if m and m.group(1) != "lo":
            ipv4_list.append({"interface": m.group(1), "cidr": m.group(2)})

    http_proxy = shell("settings get global http_proxy", serial=serial)
    vpn_check = shell("dumpsys connectivity", serial=serial)
    wifi_dump = shell(
        "dumpsys wifi | grep -E 'mWifiInfo|SSID:|curState=' | head -n 20", serial=serial
    )

    battery_dump = shell("dumpsys battery", serial=serial)
    battery_info: dict[str, Any] = {}
    for key in [
        "level",
        "status",
        "health",
        "temperature",
        "voltage",
        "AC powered",
        "USB powered",
    ]:
        m = re.search(
            rf"^\s*{re.escape(key)}:\s*(.+)$", battery_dump, flags=re.MULTILINE
        )
        if m:
            val = m.group(1).strip()
            if key == "temperature" and val.isdigit():
                battery_info["temperature_c"] = round(int(val) / 10.0, 1)
            elif key in ("level", "status", "health", "voltage") and val.isdigit():
                battery_info[key] = int(val)
            else:
                battery_info[key.lower().replace(" ", "_")] = val

    uptime_out = shell("uptime", serial=serial)
    top_activity = shell(
        "dumpsys activity activities | grep -E 'mResumedActivity|topResumedActivity' | head -n 5",
        serial=serial,
    )

    webview_dump = shell("dumpsys webviewupdate", serial=serial)
    webview_pkg = ""
    m_wv = re.search(r"Current WebView package.*?:\s*([^\r\n]+)", webview_dump)
    if m_wv:
        webview_pkg = m_wv.group(1).strip()

    gms_dump = shell(
        "dumpsys package com.google.android.gms | grep -E 'versionName=|versionCode=' | head -n 4",
        serial=serial,
    )
    gms_ver = ""
    m_gms = re.search(r"versionName=([^\s\r\n]+)", gms_dump)
    if m_gms:
        gms_ver = m_gms.group(1)

    raw_text = (
        f"=== uptime ===\n{uptime_out}\n\n"
        f"=== top activity ===\n{top_activity}\n\n"
        f"=== ip -o -4 addr show ===\n{ip_out}\n\n"
        f"=== http_proxy ===\n{http_proxy}\n\n"
        f"=== vpn check ===\nsee connectivity_raw.txt\n\n"
        f"=== wifi summary ===\n{wifi_dump}\n\n"
        f"=== battery ===\n{battery_dump}\n\n"
        f"=== webview ===\n{webview_dump}\n"
    )
    return {
        "parsed": {
            "timezone": props.get("persist.sys.timezone", ""),
            "locale": props.get("persist.sys.locale")
            or props.get("ro.product.locale", ""),
            "sim_operator": props.get("gsm.sim.operator.alpha", ""),
            "network_operator": props.get("gsm.operator.alpha", ""),
            "ipv4_interfaces": ipv4_list,
            "http_proxy": "" if http_proxy in ("", "null", ":0") else http_proxy,
            "vpn_active": vpn_status(vpn_check, True),
            "battery": battery_info,
            "uptime": uptime_out,
            "top_activity": top_activity,
            "webview_package": webview_pkg,
            "gms_version": gms_ver,
        },
        "raw": raw_text,
        "connectivity": vpn_check,
    }


def get_installed_packages(
    serial: str | None, include_dumpsys_details: bool = True
) -> list[dict[str, Any]]:
    third_party_raw = shell("pm list packages -3 --show-versioncode", serial=serial)
    classification_ok = LOG[-1]["state"] in ("成功", "无值")
    third_party_map: dict[str, str | None] = {}
    for line in third_party_raw.splitlines():
        m = re.match(r"^package:(\S+?)(?:\s+versionCode:(\d+))?$", line.strip())
        if m:
            third_party_map[m.group(1)] = m.group(2)

    all_raw = shell("pm list packages --show-versioncode", serial=serial)
    packages: list[dict[str, Any]] = []

    for line in all_raw.splitlines():
        m = re.match(r"^package:(\S+?)(?:\s+versionCode:(\d+))?$", line.strip())
        if not m:
            continue
        pkg_name = m.group(1)
        if not re.fullmatch(r"[\w.]+", pkg_name):
            continue
        vc_from_pm = m.group(2)
        is_third_party = pkg_name in third_party_map

        item: dict[str, Any] = {
            "package_name": pkg_name,
            "is_system": not is_third_party if classification_ok else None,
            "version_code": int(vc_from_pm) if vc_from_pm else None,
            "version_name": None,
            "target_sdk": None,
            "installer": None,
            "apk_path": None,
            "first_install_time": None,
            "last_update_time": None,
        }

        if include_dumpsys_details:
            dump = shell(f"dumpsys package {pkg_name}", serial=serial, timeout=15)
            item.update(
                min_sdk=match(r"minSdk=(\d+)", dump),
                uid=match(r"\buserId=(\d+)", dump),
                app_id=match(r"\bappId=(\d+)", dump),
                abi=match(r"primaryCpuAbi=(\S+)", dump),
                enabled=match(r"User \d+:.*?enabled=(\d+)", dump),
                debuggable=("DEBUGGABLE" in dump) if dump else None,
            )
            vn_match = re.search(r"versionName=([^\s\r\n]+)", dump)
            vc_match = re.search(r"versionCode=(\d+)", dump)
            tsdk_match = re.search(r"targetSdk=(\d+)", dump)
            inst_match = re.search(r"installerPackageName=([^\s\r\n]+)", dump)
            path_match = re.search(r"codePath=([^\s\r\n]+)", dump)
            first_match = re.search(r"firstInstallTime=([^\r\n]+)", dump)
            last_match = re.search(r"lastUpdateTime=([^\r\n]+)", dump)

            if vn_match:
                item["version_name"] = vn_match.group(1)
            if item["version_code"] is None and vc_match:
                item["version_code"] = int(vc_match.group(1))
            if tsdk_match:
                item["target_sdk"] = int(tsdk_match.group(1))
            if inst_match:
                item["installer"] = inst_match.group(1)
            if path_match:
                item["apk_path"] = path_match.group(1)
            if first_match:
                item["first_install_time"] = first_match.group(1).strip()
            if last_match:
                item["last_update_time"] = last_match.group(1).strip()

        if item.get("installer") == "null":
            item["installer"] = None
        packages.append(item)

    packages.sort(key=lambda x: (bool(x["is_system"]), x["package_name"]))
    return packages


def build_health_warnings(summary: dict[str, Any]) -> list[str]:
    warnings = []
    net = summary["network_and_runtime"]
    sec = summary["security_and_dev"]
    hw = summary["hardware_and_runtime"]
    scr = summary["screen"]

    if net.get("http_proxy"):
        warnings.append("已配置全局 HTTP 代理，请核对测试网络要求")
    if net.get("vpn_active"):
        warnings.append("检测到 VPN 通道处于活动状态，可能影响内网/环境路由")
    bat = net.get("battery", {})
    if isinstance(bat.get("level"), int) and bat["level"] < 20:
        warnings.append(f"设备电量较低（{bat['level']}%），可能触发系统省电降频")
    if (
        isinstance(bat.get("temperature_c"), (int, float))
        and bat["temperature_c"] >= 40.0
    ):
        warnings.append(f"电池温度偏高（{bat['temperature_c']}°C），可能存在热降频")
    for st in hw.get("storage", []):
        pct = st.get("use_percent", "").replace("%", "")
        if pct.isdigit() and int(pct) >= 90:
            warnings.append(
                f"分区 {st['mounted_on']} 空间使用率达 {st['use_percent']}（剩余 {st['avail']}）"
            )
    if sec.get("su_binary_found") or sec.get("verified_boot_state") == "orange":
        warnings.append(
            "设备疑似已解锁 Bootloader 或存在 Root 痕迹，风控类应用可能受限"
        )
    if scr.get("font_scale") and str(scr["font_scale"]) not in ("1.0", "1"):
        warnings.append(
            f"系统字体缩放比例非标准值（font_scale = {scr['font_scale']}），注意排查 UI 截断"
        )
    return warnings


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def write_packages_csv(path: Path, packages: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = [
        "package_name",
        "type",
        "version_name",
        "version_code",
        "target_sdk",
        "installer",
        "first_install_time",
        "last_update_time",
        "apk_path",
        "min_sdk",
        "app_id",
        "uid",
        "abi",
        "enabled",
        "debuggable",
        "suspect_install",
        "suspect_update",
        "reversed_time",
    ]
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for p in packages:
            row = {k: p.get(k) for k in fieldnames}
            row["type"] = {True: "系统应用", False: "第三方应用"}.get(
                p["is_system"], "未知"
            )
            for k, v in row.items():
                if isinstance(v, str) and re.match(r"\s*[=+@-]", v):
                    row[k] = "'" + v
            writer.writerow(row)


def publish(summary, out_dir):
    enrich(summary, out_dir)
    timeline = out_dir / "06_performance" / "performance.json"
    if timeline.exists():
        summary["performance"] = json.loads(timeline.read_text(encoding="utf8"))
    if summary.get("profile_error"):
        summary["findings"].append(["quality", "采样失败", summary["profile_error"]])
    summary["health_warnings"] = build_health_warnings(summary)
    summary["findings"].extend(
        ["system", "提示", w] for w in summary["health_warnings"]
    )
    packages = summary["packages"]
    dir_pkg = out_dir / "05_installed_packages"
    write_json(
        out_dir / "01_device_and_system" / "device_system.json",
        {
            "device_basic": summary["device_basic"],
            "identifiers": summary["identifiers"],
        },
    )
    write_json(
        out_dir / "02_hardware_and_display" / "hardware_display.json",
        {"screen": summary["screen"], "hardware": summary["hardware_and_runtime"]},
    )
    write_json(
        out_dir / "03_network_and_runtime" / "network_runtime.json",
        summary["network_and_runtime"],
    )
    write_json(dir_pkg / "packages_all.json", packages)
    write_json(
        dir_pkg / "packages_third_party.json",
        [p for p in packages if p["is_system"] is False],
    )
    write_packages_csv(dir_pkg / "packages_list.csv", packages)
    write_json(out_dir / "summary.json", summary)
    for filename, shared in [("report.html", False), ("report_share.html", True)]:
        write_text(out_dir / filename, render(summary, shared, out_dir))


def collect_and_save(
    serial: str | None,
    out_dir: Path,
    fast_packages: bool = False,
    deep=False,
    target=None,
    profile=False,
    screens=False,
) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=False)
    LOG.clear()
    started = now()
    adb_version = run_adb(["version"])
    raw_getprop = shell("getprop", serial=serial)
    props = parse_getprop(raw_getprop)
    adb_serial = run_adb(["get-serialno"], serial=serial)
    android_id = shell("settings get secure android_id", serial=serial)
    kernel_version = shell("uname -a", serial=serial)

    screen_bundle = get_screen_and_ui_info(serial=serial)
    hw_bundle = get_hardware_gpu_storage(serial=serial, props=props)
    net_bundle = get_network_battery_runtime(serial=serial, props=props)
    sec_info = get_security_and_dev_settings(serial=serial, props=props)
    profile_error = None
    if profile or screens:
        app = target or match(r"\bu\d+ ([\w.]+)/", net_bundle["parsed"]["top_activity"])
        try:
            performance.collect(serial, out_dir, app, screens)
        except (
            ValueError,
            OSError,
            subprocess.SubprocessError,
            ArithmeticError,
            IndexError,
            KeyError,
            TypeError,
        ) as exc:
            profile_error = str(exc)
            print("性能采样未完成:", profile_error)
    extra = collect_extra(shell, serial, net_bundle["parsed"], deep, target)
    packages = get_installed_packages(
        serial=serial, include_dumpsys_details=not fast_packages
    )

    device_name = (
        props.get("ro.product.marketname")
        or props.get("ro.product.model")
        or props.get("ro.product.device")
        or "unknown"
    )

    device_basic = {
        "device_name": device_name,
        "manufacturer": props.get("ro.product.manufacturer", ""),
        "brand": props.get("ro.product.brand", ""),
        "model": props.get("ro.product.model", ""),
        "device_codename": props.get("ro.product.device", ""),
        "android_version": props.get("ro.build.version.release", ""),
        "sdk_int": props.get("ro.build.version.sdk", ""),
        "security_patch": props.get("ro.build.version.security_patch", ""),
        "build_id": props.get("ro.build.display.id", ""),
        "fingerprint": props.get("ro.build.fingerprint", ""),
        "kernel_version": kernel_version,
    }

    identifiers = {
        "adb_serial": adb_serial or serial or "",
        "ro_serialno": props.get("ro.serialno", ""),
        "android_id": android_id,
    }

    third_party_packages = [p for p in packages if p["is_system"] is False]
    packages_summary = {
        "total_count": len(packages),
        "third_party_count": len(third_party_packages),
        "system_count": sum(p["is_system"] is True for p in packages),
        "unknown_count": sum(p["is_system"] is None for p in packages),
    }

    summary: dict[str, Any] = {
        "collected_at": datetime.datetime.now().astimezone().isoformat(),
        "device_basic": device_basic,
        "identifiers": identifiers,
        "screen": screen_bundle["parsed"],
        "hardware_and_runtime": hw_bundle["parsed"],
        "network_and_runtime": net_bundle["parsed"],
        "security_and_dev": sec_info,
        "packages_summary": packages_summary,
        "packages": packages,
    }
    summary["extra"] = extra
    if profile_error:
        summary["profile_error"] = profile_error
    summary["capture"] = dict(
        start=started,
        mode="快速" if fast_packages else "深度" if deep else "标准",
        log=LOG.copy(),
        adb=adb_version,
        version="3.1",
    )

    dir_sys = out_dir / "01_device_and_system"

    write_text(dir_sys / "getprop_raw.txt", raw_getprop)
    write_text(dir_sys / "kernel_version.txt", kernel_version)

    dir_hw = out_dir / "02_hardware_and_display"
    write_text(dir_hw / "display_raw.txt", screen_bundle["display"])
    write_text(dir_hw / "wm_and_display_raw.txt", screen_bundle["raw"])
    write_text(dir_hw / "cpuinfo_raw.txt", hw_bundle["cpuinfo_raw"])
    write_text(dir_hw / "meminfo_raw.txt", hw_bundle["meminfo_raw"])
    write_text(dir_hw / "storage_df_raw.txt", hw_bundle["df_raw"])
    write_text(dir_hw / "features_raw.txt", hw_bundle["features_raw"])
    write_text(dir_hw / "sensors_raw.txt", hw_bundle["sensor_raw"])

    dir_net = out_dir / "03_network_and_runtime"
    write_text(dir_net / "connectivity_raw.txt", net_bundle["connectivity"])
    write_text(dir_net / "network_and_runtime_raw.txt", net_bundle["raw"])

    dir_sec = out_dir / "04_security_and_dev"
    write_json(dir_sec / "security_dev.json", sec_info)

    publish(summary, out_dir)
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(
        description="抓取全面 Android 设备环境信息并生成分类目录与 HTML 报告"
    )
    parser.add_argument("-s", "--serial", help="指定设备序列号（多设备连接时必填）")
    parser.add_argument(
        "-p",
        "--prefix",
        default="android_env",
        help="输出目录前缀（默认: android_env，最终生成 <prefix>_<YYYYMMDD_HHMMSS>）",
    )
    parser.add_argument(
        "--fast-packages",
        action="store_true",
        help="仅通过 pm 获取包名与 versionCode，跳过逐个 dumpsys package 以大幅加快速度",
    )
    parser.add_argument("--rebuild", type=Path, help="从已有目录重建报告，无需连接设备")
    parser.add_argument(
        "--deep", action="store_true", help="补充性能、退出记录及 APK 校验值"
    )
    parser.add_argument("--target", help="额外分析指定包，默认分析前台应用")
    parser.add_argument("--all", action="store_true", help="依次采集所有在线设备")
    parser.add_argument(
        "--screens",
        action="store_true",
        help="自动识别前台应用，执行 Monkey 随机触摸并保存截图，可能含敏感信息",
    )
    parser.add_argument("--no-profile", action="store_true", help="跳过性能采样")
    args = parser.parse_args()
    if args.screens and args.target:
        parser.error("--screens 自动选择前台应用，请移除 --target")
    if args.screens and args.no_profile:
        parser.error("截图需要启用性能采样")
    if args.target and not re.fullmatch(r"[A-Za-z0-9_.]+", args.target):
        parser.error("包名格式无效")
    if args.deep and args.fast_packages:
        parser.error("快速模式与深度模式互斥")
    if args.rebuild:
        if not (args.rebuild / "summary.json").is_file():
            parser.error("目录缺少 summary.json")
        publish(
            json.loads((args.rebuild / "summary.json").read_text(encoding="utf-8-sig")),
            args.rebuild,
        )
        return

    if args.screens:
        print("将向当前前台应用注入随机触摸事件，并保存本地截图。", flush=True)
    devices = list_devices()
    online_devices = [d for d in devices if d["state"] == "device"]

    if args.all and online_devices:
        for i, device in enumerate(online_devices, 1):
            folder = Path(f"{args.prefix}_{datetime.datetime.now():%Y%m%d_%H%M%S}_{i}")
            collect_and_save(
                device["serial"],
                folder,
                args.fast_packages,
                args.deep,
                args.target,
                not args.no_profile,
                args.screens,
            )
            print(folder.resolve())
        return
    target_serial = args.serial
    if target_serial and target_serial not in [d["serial"] for d in online_devices]:
        parser.error("指定设备不在线")
    if not target_serial:
        if len(online_devices) == 0:
            print(
                "未检测到处于 device 状态的在线设备，请检查 USB 调试授权或 adb 连接。",
                file=sys.stderr,
            )
            sys.exit(1)
        if len(online_devices) > 1:
            print(
                "检测到多台在线设备，请使用 -s <serial> 指定目标设备：", file=sys.stderr
            )
            for d in online_devices:
                print(f"  - {d['serial']}", file=sys.stderr)
            sys.exit(1)
        target_serial = online_devices[0]["serial"]

    date_suffix = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    out_dir = Path(f"{args.prefix}_{date_suffix}")

    print(f"正在抓取设备 [{target_serial}] 的全量环境信息...")
    summary = collect_and_save(
        serial=target_serial,
        out_dir=out_dir,
        fast_packages=args.fast_packages,
        deep=args.deep,
        target=args.target,
        profile=not args.no_profile,
        screens=args.screens,
    )

    print(f"完成！结果已分类保存至目录: {out_dir.resolve()}")
    print(f"HTML 报告路径: {(out_dir / 'report.html').resolve()}")
    print(
        f"应用统计: 共 {summary['packages_summary']['total_count']} 个"
        f"（第三方 {summary['packages_summary']['third_party_count']} 个，"
        f"系统 {summary['packages_summary']['system_count']} 个）"
    )
    session = summary.get("performance", {}).get("monkey")
    if session:
        print(
            "Monkey",
            session["package"],
            session["status"],
            "事件",
            session.get("events"),
            "截图",
            len(summary["performance"]["frames"]),
        )
    print("脱敏摘要:", (out_dir / "report_share.html").resolve())
    for _, category, message in summary["findings"]:
        print(f"  [{category}] {message}")


if __name__ == "__main__":
    main()
