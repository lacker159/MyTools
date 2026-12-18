import re
import time

from diagnostics import match


def collect_extra(shell, serial, net, deep=False, target=None):
    def run(cmd):
        return shell(cmd, serial=serial)

    extra = {}
    for key, cmd in {
        "当前用户": "am get-current-user",
        "设备时间": 'date "+%Y-%m-%d %H:%M:%S %z"',
        "定位模式": "settings get secure location_mode",
        "定位服务": "cmd location is-location-enabled",
        "蓝牙": "settings get global bluetooth_on",
        "省电模式": "settings get global low_power",
        "自动时区": "settings get global auto_time_zone",
        "时间格式": "settings get system time_12_24",
        "屏幕亮度": "settings get system screen_brightness",
        "自动亮度": "settings get system screen_brightness_mode",
        "自动旋转": "settings get system accelerometer_rotation",
        "导航模式": "settings get secure navigation_mode",
        "息屏时间 (ms)": "settings get system screen_off_timeout",
        "输入法": "settings get secure default_input_method",
        "语音引擎": "settings get secure tts_default_synth",
        "私人 DNS": "settings get global private_dns_mode",
        "勿扰模式": "settings get global zen_mode",
        "流量节省": "cmd netpolicy get restrict-background",
        "设备空闲状态": "cmd deviceidle get deep",
        "在线 CPU": "cat /sys/devices/system/cpu/online",
        "上次启动原因": "getprop sys.boot.reason",
        "CPU 负载详情": "dumpsys cpuinfo | head -n 13",
        "温控状态": 'dumpsys thermalservice | grep -i "Thermal Status" | head -n 2',
        "媒体音量": "cmd media_session volume --stream 3 --get",
        "音频设备": 'dumpsys audio | grep -E "mCurAudioRoutes|mMusicActive|mMode=" | head -n 5',
        "定位提供方": 'dumpsys location | grep -E "^ +[a-z]+ provider:" | head -n 8',
    }.items():
        extra[key] = run(cmd)
    start = time.time()
    epoch = run("date +%s")
    if epoch.isdigit():
        extra["设备时差（约，秒）"] = round(int(epoch) - (start + time.time()) / 2)
    app = target or match(r"\bu\d+ ([\w.]+)/", net["top_activity"])
    if app and re.fullmatch(r"[A-Za-z0-9_.]+", app):
        extra["分析包名"] = app
        extra["进程 PID"] = run("pidof " + app)
        info = run("dumpsys package " + app)
        extra["权限记录"] = "\n".join(
            l.strip() for l in info.splitlines() if "granted=" in l
        )
        extra["应用内存"] = run(
            "dumpsys meminfo "
            + app
            + ' | grep -E "TOTAL|Heap|Graphics|SwapPss" | head -n 14'
        )
        extra["后台限制"] = run("cmd appops get " + app + " RUN_ANY_IN_BACKGROUND")
        if deep:
            extra["帧统计"] = run(
                "dumpsys gfxinfo "
                + app
                + ' | grep -E "frames rendered|Janky|percentile" | head -n 16'
            )
            extra["历史退出原因"] = run(
                "dumpsys activity exit-info " + app + ' | grep "reason=" | head -n 8'
            )
            extra["安装文件"] = run("pm path " + app)
            extra["APK SHA-256"] = run(
                "pm path "
                + app
                + ' | cut -d: -f2 | while read f; do sha256sum "$f"; done'
            )
    if deep:
        extra["CPU 频率 (kHz)"] = run(
            'for f in /sys/devices/system/cpu/cpu*/cpufreq/scaling_*_freq; do echo "$f $(cat "$f")"; done'
        )
        extra["内存压力"] = run("cat /proc/pressure/memory")
        extra["温度详情"] = run(
            'dumpsys thermalservice | grep "Temperature{" | head -n 24'
        )
        extra["高内存进程"] = run("ps -A -o RSS,NAME | sort -nr | head -n 10")
    return extra
