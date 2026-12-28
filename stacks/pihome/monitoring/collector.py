#!/usr/bin/env python3
"""Export Raspberry Pi firmware throttling flags, go2rtc stream metrics, and NUT UPS metrics."""

from __future__ import annotations

import fcntl
import json
import math
import os
import re
import signal
import socket
import struct
import sys
import time
import urllib.request

METRICS_FILE = os.environ.get("METRICS_FILE", "/metrics/pihome.prom")
INTERVAL_SECONDS = int(os.environ.get("INTERVAL_SECONDS", "15"))
GO2RTC_URL = os.environ.get("GO2RTC_URL", "http://127.0.0.1:1984/api/streams")
NUT_HOST = os.environ.get("NUT_HOST", "127.0.0.1")
NUT_PORT = int(os.environ.get("NUT_PORT", "3493"))
NUT_UPS_NAME = os.environ.get("NUT_UPS_NAME", "pihome")
ONCE = os.environ.get("ONCE", "0") == "1"

IOCTL_MBOX_PROPERTY = 0xC0086400
TAG_GET_THROTTLED = 0x00030046
NUT_VAR_RE = re.compile(r'^VAR\s+\S+\s+(\S+)\s+"((?:\\.|[^"\\])*)"$')
NUT_UNESCAPE_RE = re.compile(r'\\(["\\])')

_NUT_NUMERIC_METRICS = (
    ("battery.charge", "pihome_ups_battery_charge_ratio", 0.01, "Battery charge ratio (0-1)."),
    ("battery.runtime", "pihome_ups_battery_runtime_seconds", 1.0, "Estimated remaining battery runtime in seconds."),
    ("battery.voltage", "pihome_ups_battery_voltage_volts", 1.0, "Current battery voltage in volts."),
    ("battery.voltage.nominal", "pihome_ups_battery_voltage_nominal_volts", 1.0, "Nominal battery voltage in volts."),
    ("input.voltage", "pihome_ups_input_voltage_volts", 1.0, "Current input mains voltage in volts."),
    ("input.voltage.nominal", "pihome_ups_input_voltage_nominal_volts", 1.0, "Nominal input mains voltage in volts."),
    ("input.frequency", "pihome_ups_input_frequency_hertz", 1.0, "Current input mains frequency in hertz."),
    ("output.voltage", "pihome_ups_output_voltage_volts", 1.0, "Current output voltage in volts."),
    ("ups.load", "pihome_ups_load_ratio", 0.01, "UPS output load ratio (0-1)."),
    ("ups.realpower", "pihome_ups_realpower_watts", 1.0, "Current real output power in watts."),
    ("ups.realpower.nominal", "pihome_ups_realpower_nominal_watts", 1.0, "Nominal real output power rating in watts."),
    ("ups.power.nominal", "pihome_ups_power_nominal_va", 1.0, "Nominal apparent output power rating in VA."),
)

_running = True


def _stop(signum: int, frame: object) -> None:
    global _running
    _running = False


def escape_label(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def read_throttled_flags() -> int | None:
    try:
        buf = bytearray(struct.pack("<8I", 32, 0, TAG_GET_THROTTLED, 4, 4, 0, 0, 0))
        with open("/dev/vcio", "rb+", buffering=0) as dev:
            fcntl.ioctl(dev, IOCTL_MBOX_PROPERTY, buf)
        vals = struct.unpack("<8I", buf)
        if vals[1] != 0x80000000:
            print(f"warning: unexpected mailbox status {hex(vals[1])}", file=sys.stderr)
            return None
        return vals[5]
    except OSError as exc:
        print(f"warning: failed to read /dev/vcio: {exc}", file=sys.stderr)
        return None


def fetch_go2rtc_streams() -> dict | None:
    try:
        with urllib.request.urlopen(GO2RTC_URL, timeout=5) as resp:
            data = json.load(resp)
        return data if isinstance(data, dict) else None
    except Exception as exc:
        print(f"warning: failed to query go2rtc ({GO2RTC_URL}): {exc}", file=sys.stderr)
        return None


def fetch_nut_vars(
    host: str | None = None,
    port: int | None = None,
    ups_name: str | None = None,
    timeout: float = 5.0,
) -> dict[str, str] | None:
    target_host = NUT_HOST if host is None else host
    target_port = NUT_PORT if port is None else port
    target_ups = NUT_UPS_NAME if ups_name is None else ups_name
    try:
        with socket.create_connection((target_host, target_port), timeout=timeout) as sock:
            sock.settimeout(timeout)
            sock.sendall(f"LIST VAR {target_ups}\n".encode("ascii"))
            values: dict[str, str] = {}
            saw_end = False
            with sock.makefile("r", encoding="utf-8", errors="replace") as reader:
                for raw_line in reader:
                    line = raw_line.strip()
                    if not line:
                        continue
                    if line.startswith("ERR "):
                        print(
                            f"warning: NUT error for {target_ups} ({target_host}:{target_port}): {line}",
                            file=sys.stderr,
                        )
                        return None
                    if line.startswith("END LIST VAR"):
                        saw_end = True
                        break
                    match = NUT_VAR_RE.match(line)
                    if match:
                        key = match.group(1)
                        value = NUT_UNESCAPE_RE.sub(r"\1", match.group(2))
                        values[key] = value
                try:
                    sock.sendall(b"LOGOUT\n")
                    reader.readline()
                except OSError:
                    pass
            if not saw_end or not values.get("ups.status", "").strip():
                return None
            return values
    except (OSError, TimeoutError) as exc:
        print(
            f"warning: failed to query NUT ({target_host}:{target_port}/{target_ups}): {exc}",
            file=sys.stderr,
        )
        return None


def render_nut_metrics(nut_vars: dict[str, str] | None) -> list[str]:
    lines = [
        "# HELP pihome_ups_up Whether the NUT UPS daemon returned valid status (1=up, 0=down).",
        "# TYPE pihome_ups_up gauge",
        f"pihome_ups_up {1 if nut_vars is not None else 0}",
    ]
    if nut_vars is None:
        return lines

    tokens = set(nut_vars.get("ups.status", "").split())
    lines.extend(
        [
            "# HELP pihome_ups_online Whether the UPS is running on mains power (1=yes, 0=no).",
            "# TYPE pihome_ups_online gauge",
            f"pihome_ups_online {1 if 'OL' in tokens else 0}",
            "# HELP pihome_ups_on_battery Whether the UPS is running on battery (1=yes, 0=no).",
            "# TYPE pihome_ups_on_battery gauge",
            f"pihome_ups_on_battery {1 if 'OB' in tokens else 0}",
            "# HELP pihome_ups_battery_low Whether the UPS reports low battery (1=yes, 0=no).",
            "# TYPE pihome_ups_battery_low gauge",
            f"pihome_ups_battery_low {1 if 'LB' in tokens else 0}",
            "# HELP pihome_ups_charging Whether the UPS battery is charging (1=yes, 0=no).",
            "# TYPE pihome_ups_charging gauge",
            f"pihome_ups_charging {1 if 'CHRG' in tokens else 0}",
            "# HELP pihome_ups_avr_active Whether the UPS AVR boost or trim is active (1=yes, 0=no).",
            "# TYPE pihome_ups_avr_active gauge",
            f"pihome_ups_avr_active {1 if ('BOOST' in tokens or 'TRIM' in tokens) else 0}",
            "# HELP pihome_ups_replace_battery Whether the UPS requests battery replacement (1=yes, 0=no).",
            "# TYPE pihome_ups_replace_battery gauge",
            f"pihome_ups_replace_battery {1 if 'RB' in tokens else 0}",
            "# HELP pihome_ups_overload Whether the UPS reports overload (1=yes, 0=no).",
            "# TYPE pihome_ups_overload gauge",
            f"pihome_ups_overload {1 if 'OVER' in tokens else 0}",
        ]
    )

    for key, metric_name, scale, help_text in _NUT_NUMERIC_METRICS:
        raw = nut_vars.get(key)
        if raw is None:
            continue
        try:
            value = float(raw) * scale
        except ValueError:
            continue
        if not math.isfinite(value):
            continue
        lines.extend(
            [
                f"# HELP {metric_name} {help_text}",
                f"# TYPE {metric_name} gauge",
                f"{metric_name} {value}",
            ]
        )

    beeper_status = nut_vars.get("ups.beeper.status")
    if beeper_status is not None:
        lines.extend(
            [
                "# HELP pihome_ups_beeper_enabled Whether the UPS audible beeper is enabled (1=yes, 0=no).",
                "# TYPE pihome_ups_beeper_enabled gauge",
                f"pihome_ups_beeper_enabled {1 if beeper_status.strip().lower() == 'enabled' else 0}",
            ]
        )

    if "ups.mfr" in nut_vars or "ups.model" in nut_vars:
        mfr = escape_label(nut_vars.get("ups.mfr", ""))
        model = escape_label(nut_vars.get("ups.model", ""))
        lines.extend(
            [
                "# HELP pihome_ups_info Static UPS manufacturer and model information.",
                "# TYPE pihome_ups_info gauge",
                f'pihome_ups_info{{manufacturer="{mfr}",model="{model}"}} 1',
            ]
        )

    return lines


def collect() -> str:
    lines: list[str] = []

    flags = read_throttled_flags()
    if flags is not None:
        lines.extend(
            [
                "# HELP rpi_throttled_bitmask Raw bitmask returned by Raspberry Pi firmware GET_THROTTLED.",
                "# TYPE rpi_throttled_bitmask gauge",
                f"rpi_throttled_bitmask {flags}",
                "# HELP rpi_undervoltage_now Whether under-voltage is currently detected (1=yes, 0=no).",
                "# TYPE rpi_undervoltage_now gauge",
                f"rpi_undervoltage_now {1 if (flags & 0x1) else 0}",
                "# HELP rpi_arm_freq_capped_now Whether ARM frequency is currently capped (1=yes, 0=no).",
                "# TYPE rpi_arm_freq_capped_now gauge",
                f"rpi_arm_freq_capped_now {1 if (flags & 0x2) else 0}",
                "# HELP rpi_throttled_now Whether CPU throttling is currently active (1=yes, 0=no).",
                "# TYPE rpi_throttled_now gauge",
                f"rpi_throttled_now {1 if (flags & 0x4) else 0}",
                "# HELP rpi_soft_temp_limit_now Whether soft temperature limit is currently active (1=yes, 0=no).",
                "# TYPE rpi_soft_temp_limit_now gauge",
                f"rpi_soft_temp_limit_now {1 if (flags & 0x8) else 0}",
                "# HELP rpi_undervoltage_occurred Whether under-voltage has occurred since boot (1=yes, 0=no).",
                "# TYPE rpi_undervoltage_occurred gauge",
                f"rpi_undervoltage_occurred {1 if (flags & 0x10000) else 0}",
                "# HELP rpi_arm_freq_capped_occurred Whether ARM frequency capping has occurred since boot (1=yes, 0=no).",
                "# TYPE rpi_arm_freq_capped_occurred gauge",
                f"rpi_arm_freq_capped_occurred {1 if (flags & 0x20000) else 0}",
                "# HELP rpi_throttled_occurred Whether CPU throttling has occurred since boot (1=yes, 0=no).",
                "# TYPE rpi_throttled_occurred gauge",
                f"rpi_throttled_occurred {1 if (flags & 0x40000) else 0}",
                "# HELP rpi_soft_temp_limit_occurred Whether soft temperature limit has occurred since boot (1=yes, 0=no).",
                "# TYPE rpi_soft_temp_limit_occurred gauge",
                f"rpi_soft_temp_limit_occurred {1 if (flags & 0x80000) else 0}",
            ]
        )

    streams = fetch_go2rtc_streams()
    lines.extend(
        [
            "# HELP go2rtc_up Whether the go2rtc streams API responded with valid JSON (1=up, 0=down).",
            "# TYPE go2rtc_up gauge",
            f"go2rtc_up {1 if streams is not None else 0}",
        ]
    )
    if streams is not None:
        prod_lines: list[str] = []
        cons_lines: list[str] = []
        rx_lines: list[str] = []
        tx_lines: list[str] = []
        for name in sorted(streams):
            info = streams[name] or {}
            lbl = escape_label(str(name))
            producers = info.get("producers") or []
            consumers = info.get("consumers") or []
            active_producers = sum(
                1 for p in producers if isinstance(p, dict) and ("id" in p or "receivers" in p)
            )
            bytes_recv = sum(
                int(p.get("bytes_recv", 0) or 0) for p in producers if isinstance(p, dict)
            )
            bytes_send = sum(
                int(c.get("bytes_send", 0) or 0) for c in consumers if isinstance(c, dict)
            )
            prod_lines.append(f'go2rtc_stream_active_producers{{stream="{lbl}"}} {active_producers}')
            cons_lines.append(f'go2rtc_stream_consumers{{stream="{lbl}"}} {len(consumers)}')
            rx_lines.append(f'go2rtc_stream_bytes_received{{stream="{lbl}"}} {bytes_recv}')
            tx_lines.append(f'go2rtc_stream_bytes_sent{{stream="{lbl}"}} {bytes_send}')

        if prod_lines:
            lines.extend(
                [
                    "# HELP go2rtc_stream_active_producers Number of active producers connected to each go2rtc stream.",
                    "# TYPE go2rtc_stream_active_producers gauge",
                    *prod_lines,
                    "# HELP go2rtc_stream_consumers Number of active consumers connected to each go2rtc stream.",
                    "# TYPE go2rtc_stream_consumers gauge",
                    *cons_lines,
                    "# HELP go2rtc_stream_bytes_received Total bytes received from producers per go2rtc stream.",
                    "# TYPE go2rtc_stream_bytes_received counter",
                    *rx_lines,
                    "# HELP go2rtc_stream_bytes_sent Total bytes sent to consumers per go2rtc stream.",
                    "# TYPE go2rtc_stream_bytes_sent counter",
                    *tx_lines,
                ]
            )

    lines.extend(render_nut_metrics(fetch_nut_vars()))

    return "\n".join(lines) + "\n"


def write_metrics(content: str) -> None:
    parent = os.path.dirname(METRICS_FILE)
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp = f"{METRICS_FILE}.tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(content)
    os.replace(tmp, METRICS_FILE)


def main() -> None:
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    while _running:
        write_metrics(collect())
        if ONCE:
            return
        for _ in range(max(INTERVAL_SECONDS, 1)):
            if not _running:
                return
            time.sleep(1)


if __name__ == "__main__":
    main()
