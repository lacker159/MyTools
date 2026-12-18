import argparse
import datetime
import re
import shutil
import subprocess
import sys
from pathlib import Path

# ==========================================
# 可选轻量过滤配置（留空表示记录全部 logcat）
# ==========================================
DEFAULT_CLEAR_FIRST = False          # True: 开始前先清空设备旧缓冲区 (logcat -c)
DEFAULT_LEVEL = "V"                  # 最低级别: V / D / I / W / E / F
DEFAULT_TAGS: list[str] = []         # 例如 ["MyTag", "MyService"]，留空表示不过滤 Tag
DEFAULT_PACKAGE = ""                 # 例如 "com.example.app"，留空表示不过滤包名


def check_adb() -> str:
    adb_path = shutil.which("adb")
    if not adb_path:
        print("[错误] 未在系统 PATH 中找到 adb，请先配置 Android SDK platform-tools 环境变量。")
        sys.exit(1)
    return adb_path


def run_adb_sync(adb_path: str, serial: str | None, args: list[str], timeout: int = 15) -> subprocess.CompletedProcess:
    cmd = [adb_path]
    if serial:
        cmd.extend(["-s", serial])
    cmd.extend(args)
    return subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


def resolve_device(adb_path: str, serial: str | None) -> str:
    res = run_adb_sync(adb_path, None, ["devices"], timeout=15)
    if res.returncode != 0:
        print(f"[错误] 执行 adb devices 失败：{res.stderr.strip()}")
        sys.exit(1)

    online: list[str] = []
    for line in res.stdout.splitlines()[1:]:
        line = line.strip()
        if not line:
            continue
        parts = line.split()
        if len(parts) >= 2 and parts[1] == "device":
            online.append(parts[0])

    if not online:
        print("[错误] 未检测到处于在线（device）状态的 Android 设备，请检查连接或授权。")
        sys.exit(1)

    if serial:
        if serial not in online:
            print(f"[错误] 指定的设备 {serial} 未在线。当前在线：{', '.join(online)}")
            sys.exit(1)
        return serial

    if len(online) > 1:
        print(f"[提示] 检测到多台设备，默认使用第一台：{online[0]}（可通过 -s 指定：{', '.join(online)}）")
    return online[0]


def get_device_tag(adb_path: str, serial: str) -> str:
    model_res = run_adb_sync(adb_path, serial, ["shell", "getprop", "ro.product.model"], timeout=10)
    model = (model_res.stdout or "").strip()
    safe_model = re.sub(r"[^A-Za-z0-9._-]+", "_", model).strip("_") or "device"
    safe_serial = re.sub(r"[^A-Za-z0-9._-]+", "_", serial).strip("_")
    return f"{safe_model}_{safe_serial}"


def get_pids_for_package(adb_path: str, serial: str, package_name: str) -> set[str]:
    if not package_name:
        return set()
    res = run_adb_sync(adb_path, serial, ["shell", "pidof", package_name], timeout=8)
    pids: set[str] = set()
    if res.returncode == 0 and res.stdout:
        for tok in res.stdout.strip().split():
            if tok.isdigit():
                pids.add(tok)
    return pids


def build_logcat_cmd(adb_path: str, serial: str, level: str, tags: list[str]) -> list[str]:
    cmd = [adb_path]
    if serial:
        cmd.extend(["-s", serial])
    cmd.extend(["logcat", "-v", "threadtime"])
    lvl = (level or "V").strip().upper()
    if lvl not in {"V", "D", "I", "W", "E", "F", "S"}:
        lvl = "V"
    if tags:
        for t in tags:
            t = t.strip()
            if t:
                cmd.append(f"{t}:{lvl}")
        cmd.append(f"*:{lvl if lvl in {'E', 'F', 'S'} else 'S'}")
    elif lvl != "V":
        cmd.append(f"*:{lvl}")
    return cmd


def main() -> None:
    parser = argparse.ArgumentParser(description="持续记录保存 Android logcat 日志")
    parser.add_argument("-s", "--serial", help="指定设备序列号")
    parser.add_argument("-o", "--output", default="./logcat_streams", help="日志保存目录（默认：./logcat_streams）")
    parser.add_argument("-c", "--clear", action="store_true", help="开始前先清空设备旧 logcat 缓冲区")
    parser.add_argument("-l", "--level", default=DEFAULT_LEVEL, help="最低日志级别 (V/D/I/W/E/F)，默认 V")
    parser.add_argument("-t", "--tag", nargs="*", default=DEFAULT_TAGS, help="按 Tag 过滤（可多个）")
    parser.add_argument("-p", "--package", default=DEFAULT_PACKAGE, help="按包名过滤 PID（如 com.example.app）")
    parser.add_argument("-q", "--quiet", action="store_true", help="不在控制台打印逐行日志，仅显示状态与行数统计")
    args = parser.parse_args()

    adb_path = check_adb()
    serial = resolve_device(adb_path, args.serial)

    if args.clear or DEFAULT_CLEAR_FIRST:
        run_adb_sync(adb_path, serial, ["logcat", "-c"], timeout=10)

    out_dir = Path(args.output).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    device_tag = get_device_tag(adb_path, serial)
    log_file = out_dir / f"logcat_{device_tag}_{timestamp}.log"

    cmd = build_logcat_cmd(adb_path, serial, args.level, args.tag or [])
    pkg_filter = (args.package or "").strip()
    target_pids = get_pids_for_package(adb_path, serial, pkg_filter)
    last_pid_refresh = datetime.datetime.now()

    print(f"设备: {serial} | 文件: {log_file}")
    if pkg_filter:
        print(f"包名过滤: {pkg_filter} (初始 PID: {', '.join(sorted(target_pids)) or '未启动，自动等待'})")
    print("正在持续记录中... 直接关闭窗口或按 Ctrl+C 停止。\n")

    line_count = 0
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
    )

    try:
        with log_file.open("w", encoding="utf-8", errors="replace", buffering=1) as fp:
            assert proc.stdout is not None
            for raw_line in proc.stdout:
                if pkg_filter:
                    now = datetime.datetime.now()
                    if (now - last_pid_refresh).total_seconds() >= 2.0:
                        target_pids = get_pids_for_package(adb_path, serial, pkg_filter)
                        last_pid_refresh = now
                    if target_pids:
                        # threadtime 格式常见列: date time pid tid level tag: msg
                        m = re.match(r"^\S+\s+\S+\s+(\d+)\s+\d+\s+[VDIWEFS]\s+", raw_line)
                        if m and m.group(1) not in target_pids:
                            continue

                fp.write(raw_line)
                line_count += 1
                if not args.quiet:
                    sys.stdout.write(raw_line)
                elif line_count % 200 == 0:
                    print(f"\r已记录 {line_count} 行 -> {log_file.name}", end="", flush=True)
    except KeyboardInterrupt:
        print("\n收到中断信号，正在停止记录...")
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
        print(f"\n记录结束，共写入 {line_count} 行。文件位置：{log_file}")


if __name__ == "__main__":
    main()