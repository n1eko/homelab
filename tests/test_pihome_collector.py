import importlib.util
import pathlib
import socket
import socketserver
import threading
import unittest
from unittest import mock

COLLECTOR_PATH = (
    pathlib.Path(__file__).resolve().parent.parent
    / "stacks"
    / "pihome"
    / "monitoring"
    / "collector.py"
)


def load_collector():
    spec = importlib.util.spec_from_file_location("pihome_collector", COLLECTOR_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


class _MockNutServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True

    def __init__(self, handler_lines):
        self.handler_lines = handler_lines
        self.received_commands = []
        super().__init__(("127.0.0.1", 0), _MockNutHandler)


class _MockNutHandler(socketserver.StreamRequestHandler):
    def handle(self):
        while True:
            raw = self.rfile.readline()
            if not raw:
                return
            cmd = raw.decode("utf-8", errors="replace").strip()
            self.server.received_commands.append(cmd)
            if cmd == "LOGOUT":
                self.wfile.write(b"OK Goodbye\n")
                self.wfile.flush()
                return
            for line in self.server.handler_lines:
                self.wfile.write((line + "\n").encode("utf-8"))
            self.wfile.flush()


class TestPihomeCollector(unittest.TestCase):
    def setUp(self):
        self.collector = load_collector()
        self._servers = []

    def tearDown(self):
        for srv in self._servers:
            srv.shutdown()
            srv.server_close()

    def start_nut_server(self, lines):
        srv = _MockNutServer(lines)
        thread = threading.Thread(target=srv.serve_forever, daemon=True)
        thread.start()
        self._servers.append(srv)
        return srv, srv.server_address[1]

    def test_online_ups_metrics_and_existing_collectors(self):
        lines = [
            "BEGIN LIST VAR pihome",
            'VAR pihome battery.charge "100"',
            'VAR pihome battery.runtime "2400"',
            'VAR pihome battery.voltage "13.7"',
            'VAR pihome battery.voltage.nominal "12"',
            'VAR pihome input.voltage "232.0"',
            'VAR pihome input.voltage.nominal "230"',
            'VAR pihome input.frequency "50.0"',
            'VAR pihome output.voltage "232.0"',
            'VAR pihome ups.beeper.status "enabled"',
            'VAR pihome ups.load "12"',
            'VAR pihome ups.mfr "EATON"',
            'VAR pihome ups.model "Eaton 5E"',
            'VAR pihome ups.power.nominal "700"',
            'VAR pihome ups.realpower "43"',
            'VAR pihome ups.realpower.nominal "360"',
            'VAR pihome ups.status "OL CHRG"',
            "END LIST VAR pihome",
        ]
        srv, port = self.start_nut_server(lines)
        self.collector.NUT_HOST = "127.0.0.1"
        self.collector.NUT_PORT = port
        self.collector.NUT_UPS_NAME = "pihome"

        with (
            mock.patch.object(self.collector, "read_throttled_flags", return_value=0),
            mock.patch.object(
                self.collector,
                "fetch_go2rtc_streams",
                return_value={
                    "Tapo2": {
                        "producers": [{"id": 1, "bytes_recv": 1000}],
                        "consumers": [{"bytes_send": 500}],
                    }
                },
            ),
        ):
            output = self.collector.collect()

        self.assertIn("rpi_throttled_bitmask 0", output)
        self.assertIn("rpi_undervoltage_now 0", output)
        self.assertIn("go2rtc_up 1", output)
        self.assertIn('go2rtc_stream_active_producers{stream="Tapo2"} 1', output)

        self.assertIn("pihome_ups_up 1", output)
        self.assertIn("pihome_ups_online 1", output)
        self.assertIn("pihome_ups_on_battery 0", output)
        self.assertIn("pihome_ups_charging 1", output)
        self.assertIn("pihome_ups_battery_low 0", output)
        self.assertIn("pihome_ups_avr_active 0", output)
        self.assertIn("pihome_ups_replace_battery 0", output)
        self.assertIn("pihome_ups_overload 0", output)
        self.assertIn("pihome_ups_battery_charge_ratio 1.0", output)
        self.assertIn("pihome_ups_load_ratio 0.12", output)
        self.assertIn("pihome_ups_input_voltage_volts 232.0", output)
        self.assertIn("pihome_ups_input_voltage_nominal_volts 230.0", output)
        self.assertIn("pihome_ups_input_frequency_hertz 50.0", output)
        self.assertIn("pihome_ups_output_voltage_volts 232.0", output)
        self.assertIn("pihome_ups_battery_voltage_volts 13.7", output)
        self.assertIn("pihome_ups_battery_voltage_nominal_volts 12.0", output)
        self.assertIn("pihome_ups_battery_runtime_seconds 2400.0", output)
        self.assertIn("pihome_ups_realpower_watts 43.0", output)
        self.assertIn("pihome_ups_realpower_nominal_watts 360.0", output)
        self.assertIn("pihome_ups_power_nominal_va 700.0", output)
        self.assertIn("pihome_ups_beeper_enabled 1", output)
        self.assertIn('pihome_ups_info{manufacturer="EATON",model="Eaton 5E"} 1', output)
        self.assertNotIn('pihome_ups_info{manufacturer="EATON",model="Eaton 5E",status=', output)
        self.assertEqual(srv.received_commands[0], "LIST VAR pihome")
        self.assertIn("LOGOUT", srv.received_commands)

    def test_on_battery_low_avr_and_escaped_quotes(self):
        lines = [
            "BEGIN LIST VAR pihome",
            'VAR pihome battery.charge "25"',
            'VAR pihome ups.beeper.status "disabled"',
            r'VAR pihome ups.mfr "Eaton \"Corp\""',
            r'VAR pihome ups.model "5E\\700"',
            'VAR pihome ups.status "OB DISCHRG LB BOOST"',
            "END LIST VAR pihome",
        ]
        _, port = self.start_nut_server(lines)
        nut_vars = self.collector.fetch_nut_vars(
            host="127.0.0.1", port=port, ups_name="pihome"
        )
        self.assertIsNotNone(nut_vars)
        self.assertEqual(nut_vars["ups.mfr"], 'Eaton "Corp"')
        self.assertEqual(nut_vars["ups.model"], r"5E\700")

        output = "\n".join(self.collector.render_nut_metrics(nut_vars))
        self.assertIn("pihome_ups_up 1", output)
        self.assertIn("pihome_ups_on_battery 1", output)
        self.assertIn("pihome_ups_online 0", output)
        self.assertIn("pihome_ups_battery_low 1", output)
        self.assertIn("pihome_ups_avr_active 1", output)
        self.assertIn("pihome_ups_battery_charge_ratio 0.25", output)
        self.assertIn("pihome_ups_beeper_enabled 0", output)
        self.assertIn(
            r'pihome_ups_info{manufacturer="Eaton \"Corp\"",model="5E\\700"} 1',
            output,
        )

    def test_nut_err_responses_return_down(self):
        for err in ("ERR DATA-STALE", "ERR UNKNOWN-UPS"):
            with self.subTest(err=err):
                _, port = self.start_nut_server([err])
                nut_vars = self.collector.fetch_nut_vars(
                    host="127.0.0.1", port=port, ups_name="pihome"
                )
                self.assertIsNone(nut_vars)
                output = "\n".join(self.collector.render_nut_metrics(nut_vars))
                self.assertIn("pihome_ups_up 0", output)
                self.assertNotIn("pihome_ups_on_battery", output)

    def test_nut_unreachable_keeps_go2rtc_metrics(self):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(("127.0.0.1", 0))
            closed_port = sock.getsockname()[1]

        self.collector.NUT_HOST = "127.0.0.1"
        self.collector.NUT_PORT = closed_port
        self.collector.NUT_UPS_NAME = "pihome"

        with (
            mock.patch.object(self.collector, "read_throttled_flags", return_value=None),
            mock.patch.object(self.collector, "fetch_go2rtc_streams", return_value={}),
        ):
            output = self.collector.collect()

        self.assertIn("pihome_ups_up 0", output)
        self.assertNotIn("pihome_ups_on_battery", output)
        self.assertIn("go2rtc_up 1", output)

    def test_tracker_initial_state_no_outages(self):
        tracker = self.collector.UpsTracker()
        output = "\n".join(self.collector.render_nut_metrics({"ups.status": "OL"}, tracker=tracker))
        self.assertIn("pihome_ups_utility_fail_events_total 0", output)
        self.assertIn("pihome_ups_on_battery_seconds_total 0.0", output)
        self.assertIn("pihome_ups_avr_events_total 0", output)
        self.assertIn("pihome_ups_last_utility_fail_timestamp_seconds 0", output)

    def test_tracker_detects_micro_cuts_and_duration(self):
        tracker = self.collector.UpsTracker()
        self.assertTrue(
            tracker.observe({"ups.status": "OL"}, now_mono=100.0, now_wall=1700000100.0)
        )
        self.assertTrue(
            tracker.observe({"ups.status": "OB"}, now_mono=101.0, now_wall=1700000101.0)
        )
        self.assertFalse(
            tracker.observe({"ups.status": "OB"}, now_mono=102.0, now_wall=1700000102.0)
        )
        self.assertTrue(
            tracker.observe({"ups.status": "OL"}, now_mono=103.0, now_wall=1700000103.0)
        )

        output = "\n".join(self.collector.render_nut_metrics({"ups.status": "OL"}, tracker=tracker))
        self.assertIn("pihome_ups_utility_fail_events_total 1", output)
        self.assertIn("pihome_ups_on_battery_seconds_total 2.0", output)
        self.assertIn("pihome_ups_last_utility_fail_timestamp_seconds 1700000102", output)
        self.assertIn("pihome_ups_on_battery 0", output)

        self.assertTrue(
            tracker.observe({"ups.status": "OB"}, now_mono=110.0, now_wall=1700000110.0)
        )
        self.assertTrue(
            tracker.observe({"ups.status": "OL"}, now_mono=111.0, now_wall=1700000111.0)
        )
        output = "\n".join(self.collector.render_nut_metrics({"ups.status": "OL"}, tracker=tracker))
        self.assertIn("pihome_ups_utility_fail_events_total 2", output)

    def test_tracker_counts_avr_events(self):
        tracker = self.collector.UpsTracker()
        tracker.observe({"ups.status": "OL"}, now_mono=100.0, now_wall=1700000100.0)
        tracker.observe({"ups.status": "OL BOOST"}, now_mono=101.0, now_wall=1700000101.0)
        tracker.observe({"ups.status": "OL BOOST"}, now_mono=102.0, now_wall=1700000102.0)
        tracker.observe({"ups.status": "OL"}, now_mono=103.0, now_wall=1700000103.0)
        tracker.observe({"ups.status": "OL TRIM"}, now_mono=104.0, now_wall=1700000104.0)
        tracker.observe({"ups.status": "OL"}, now_mono=105.0, now_wall=1700000105.0)
        output = "\n".join(self.collector.render_nut_metrics({"ups.status": "OL"}, tracker=tracker))
        self.assertIn("pihome_ups_avr_events_total 2", output)

    def test_tracker_rolling_voltage_window(self):
        tracker = self.collector.UpsTracker(voltage_window_seconds=20.0)
        tracker.observe({"ups.status": "OL", "input.voltage": "215.0"}, now_mono=100.0, now_wall=1700000100.0)
        tracker.observe({"ups.status": "OL", "input.voltage": "182.0"}, now_mono=101.0, now_wall=1700000101.0)
        tracker.observe({"ups.status": "OL", "input.voltage": "216.0"}, now_mono=105.0, now_wall=1700000105.0)
        output = "\n".join(self.collector.render_nut_metrics({"ups.status": "OL"}, tracker=tracker))
        self.assertIn("pihome_ups_input_voltage_min_volts 182.0", output)
        self.assertIn("pihome_ups_input_voltage_max_volts 216.0", output)

        tracker.observe({"ups.status": "OL", "input.voltage": "215.0"}, now_mono=125.0, now_wall=1700000125.0)
        output = "\n".join(self.collector.render_nut_metrics({"ups.status": "OL"}, tracker=tracker))
        self.assertIn("pihome_ups_input_voltage_min_volts 215.0", output)

    def test_tracker_disconnect_preserves_counters(self):
        tracker = self.collector.UpsTracker()
        tracker.observe({"ups.status": "OL"}, now_mono=100.0, now_wall=1700000100.0)
        tracker.observe({"ups.status": "OB"}, now_mono=101.0, now_wall=1700000101.0)
        tracker.observe({"ups.status": "OL"}, now_mono=102.0, now_wall=1700000102.0)

        self.assertTrue(tracker.observe(None, now_mono=103.0, now_wall=1700000103.0))
        down_output = "\n".join(self.collector.render_nut_metrics(None, tracker=tracker))
        self.assertIn("pihome_ups_up 0", down_output)
        self.assertIn("pihome_ups_utility_fail_events_total 1", down_output)

        self.assertTrue(tracker.observe({"ups.status": "OL"}, now_mono=104.0, now_wall=1700000104.0))
        up_output = "\n".join(self.collector.render_nut_metrics({"ups.status": "OL"}, tracker=tracker))
        self.assertIn("pihome_ups_up 1", up_output)
        self.assertIn("pihome_ups_utility_fail_events_total 1", up_output)


if __name__ == "__main__":
    unittest.main()
