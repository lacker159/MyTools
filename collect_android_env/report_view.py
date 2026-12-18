import base64
import re
import json
from pathlib import Path


def render(data, shared=False, folder=None):
    if not shared and folder and data.get("performance"):
        profile = dict(data["performance"])
        data = {**data, "performance": profile}
        profile["frames"] = [dict(frame) for frame in profile["frames"]]
        for frame in profile["frames"]:
            if re.fullmatch(r"frame_\d+\.png", frame["file"]):
                path = folder / "06_performance" / frame["file"]
                if path.is_file():
                    frame["image"] = base64.b64encode(path.read_bytes()).decode("ascii")

    if shared:
        # Construct an allowlist. Hidden DOM nodes are not a privacy boundary.
        def subset(obj, keys):
            return {k: obj[k] for k in keys.split() if k in obj}

        hw = data["hardware_and_runtime"]
        net = data["network_and_runtime"]
        data = dict(
            collected_at=data["collected_at"][:10],
            device_basic=subset(
                data["device_basic"],
                "brand model android_version sdk_int security_patch build_id",
            ),
            hardware_and_runtime=dict(
                subset(
                    hw,
                    "cpu_cores soc_model mem_total_mb mem_available_mb hardware_sensor_count sensor_count",
                ),
                storage=[
                    subset(x, "size used avail use_percent") for x in hw["storage"][:1]
                ],
            ),
            screen=subset(
                data["screen"],
                "current_size app_size physical_size physical_density_dpi override_size override_density_dpi rotation orientation width_dp height_dp smallest_dp font_scale window_mode",
            ),
            network_and_runtime=dict(
                battery=subset(net["battery"], "level temperature_c"),
                wifi=subset(net["wifi"], "frequency rssi validated"),
                load=net["load"],
            ),
            findings=[
                f
                for f in data["findings"]
                if f[0] in ("screen", "resources") or f[1] == "需关注"
            ],
            packages_summary=data["packages_summary"],
            shared=True,
        )
    encoded = (
        json.dumps(data, ensure_ascii=False, separators=(",", ":"))
        .replace("<", r"\u003c")
        .replace(">", r"\u003e")
        .replace("&", r"\u0026")
    )
    return (
        Path(__file__)
        .with_name("dashboard.html")
        .read_text(encoding="utf8")
        .replace(
            "/* PERFORMANCE_STYLE */",
            Path(__file__).with_name("performance.css").read_text(encoding="utf8"),
        )
        .replace(
            "/* PERFORMANCE_VIEW */",
            Path(__file__).with_name("performance.js").read_text(encoding="utf8"),
        )
        .replace("__REPORT_PAYLOAD__", encoded)
    )
