#!/usr/bin/env python3
"""Export Raspberry Pi firmware throttling flags and go2rtc stream metrics."""

from __future__ import annotations

import fcntl
import json
import os
import signal
import struct
import sys
import time
import urllib.request

METRICS_FILE = os.environ.get("METRICS_FILE", "/metrics/pihome.prom")
INTERVAL_SECONDS = int(os.environ.get("INTERVAL_SECONDS", "30"))
GO2RTC_URL = os.environ.get("GO2RTC_URL", "http://127.0.0.1:1984/api/streams")
ONCE = os.environ.get("ONCE", "0") == "1"

IOCTL_MBOX_PROPERTY = 0xC0086400
TAG_GET_THROTTLED = 0x00030046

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
