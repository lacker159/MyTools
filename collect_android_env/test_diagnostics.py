import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import collect_android_env as collector
from diagnostics import display_info, vpn_status
from report_view import render


class RegressionTests(unittest.TestCase):
    def test_monkey_foreground(self):
        from performance import foreground, monkey_command

        for app in ("example.app", "example.other_2"):

            def run(cmd):
                if "window" in cmd:
                    return f"mCurrentFocus=Window{{0 u0 {app}/.Activity}}"
                return f"topResumedActivity=ActivityRecord{{b22 u0 {app}/.Activity t1}}"

            self.assertEqual(foreground(run), app)
            self.assertIn(" -p " + app + " ", monkey_command(foreground(run), 2))
        with self.assertRaises(ValueError):
            foreground(
                lambda cmd: (
                    "mCurrentFocus=Window{0 u0 other.app/.Activity}"
                    if "window" in cmd
                    else "topResumedActivity=ActivityRecord{b22 u0 example.app/.Activity t1}"
                )
            )
        with self.assertRaises(ValueError):
            monkey_command("invalid;name", 1)

    def test_default_profile_one_minute(self):
        import performance

        seconds = iter(range(61))

        def fake_adb(cmd, **kwargs):
            if cmd[-1] != performance.SAMPLE:
                return ""
            t = next(seconds)
            return (
                f"{t} 0\ncpu  {t} 0 0 {3 * t} 0 0 0 0\n"
                "MemAvailable: 4096 kB\n__PS__\n"
                f"34 system 2048 0:{t // 2}.00 S example.app\n"
            )

        with (
            TemporaryDirectory() as tmp,
            patch("performance.subprocess.check_output", side_effect=fake_adb),
            patch("performance.time.sleep"),
            patch("builtins.print"),
        ):
            result = performance.collect("serial", tmp, "example.app")
            self.assertEqual(result["duration"], 60)
            self.assertEqual([p["t"] for p in result["points"]], list(range(1, 61)))
            self.assertEqual(result["processes"][0]["span"], 60)
            self.assertEqual(result["processes"][0]["cpu"], 50)
            self.assertEqual(
                len(list((Path(tmp) / "06_performance").glob("sample_*.txt"))), 61
            )

    def test_profile_intervals(self):
        from performance import parse_sample, summarize

        def row(t, cpu, time):
            return parse_sample(f"""{t} 0
cpu  {cpu} 0 0 {cpu} 0 0 0 0
MemAvailable: 4096 kB
__PS__
34 system 2048 {time} S example.app""")

        samples = [
            row(1, 100, "0:58.00"),
            row(2, 150, "0:59.50"),
            row(3, 200, "1:01.00"),
        ]
        samples[-1]["proc"][35] = ("new", "user", 120, 0, "S")
        result = summarize(samples, "example.app", None)
        self.assertEqual(result["points"][0]["cpu"], 50)
        self.assertEqual(result["points"][0]["appCpu"], 150)
        self.assertEqual(result["processes"][0]["rss"], 2)
        self.assertIsNone(result["processes"][1]["cpu"])

    def test_network_evidence(self):
        wifi = "NetworkAgentInfo{ WIFI CONNECTED Transports: WIFI Capabilities: NOT_VPN&VALIDATED ]"
        vpn = "NetworkAgentInfo{ VPN CONNECTED Transports: VPN Capabilities: INTERNET ]"
        self.assertIsNone(vpn_status("VpnNetworkProvider:0\n" + wifi, False))
        self.assertIsNone(vpn_status("", True))
        self.assertFalse(
            vpn_status(
                "Current Networks:\n" + wifi + "\nNetwork Requests:\n" + vpn, True
            )
        )
        self.assertTrue(vpn_status("Current Networks:\n" + wifi + "\n" + vpn, True))

    def test_duplicate_display(self):
        self.assertIsNone(display_info("")["display_count"])
        self.assertEqual(
            display_info("Display Id=0\nmDisplayId=0\nDisplay 0:\nDisplay 2:")[
                "display_count"
            ],
            2,
        )

    def test_fast_and_deep_output(self):
        def fake(cmd, **kwargs):
            from subprocess import CompletedProcess

            values = {
                "getprop": "[ro.product.model]: [</script><script>bad]</script>\n[ro.build.id]: [BUILD]",
                "pm list packages -3 --show-versioncode": "package:org.demo versionCode:1",
                "pm list packages --show-versioncode": "package:org.demo versionCode:1",
                "dumpsys package org.demo": "appId=10002\nversionCode=1 minSdk=21 targetSdk=34\nversionName=</script><script>bad",
                "get-serialno": "private_serial",
            }
            return CompletedProcess(cmd, 0, values.get(cmd[-1], ""), "")

        for fast in (True, False):
            with (
                TemporaryDirectory() as tmp,
                patch("collect_android_env.subprocess.run", fake),
            ):
                folder = Path(tmp) / "capture"
                data = collector.collect_and_save(
                    "serial", folder, fast, not fast, "org.demo"
                )
                self.assertEqual(data["packages_summary"]["third_party_count"], 1)
                self.assertEqual(
                    data["packages"][0].get("app_id"), None if fast else "10002"
                )
                self.assertNotIn("</script><script>bad", render(data))
                self.assertNotIn("private_serial", render(data, True))
                self.assertNotIn("org.demo", render(data, True))
                self.assertEqual(
                    json.loads((folder / "summary.json").read_text(encoding="utf8")),
                    data,
                )


if __name__ == "__main__":
    unittest.main()
