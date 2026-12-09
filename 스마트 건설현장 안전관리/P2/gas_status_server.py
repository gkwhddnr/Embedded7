"""Serve the latest local gas sensor reading on the gas sensor Raspberry Pi."""

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import threading
import time
import traceback

import gas_monitor
import light_lamp
from stop_button import StopButton


class GasStatus:
    def __init__(self):
        self._lock = threading.Lock()
        self._sample = None

    def update(self, alarm):
        with self._lock:
            self._sample = (alarm, time.monotonic())

    def current(self):
        with self._lock:
            if self._sample is None:
                return None
            alarm, sampled_at = self._sample
            return alarm if time.monotonic() - sampled_at <= 2.0 else None


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        self.request.settimeout(2.0)
        super().setup()

    def do_GET(self):
        if self.path != "/gas":
            self.send_error(404)
            return

        gas = self.server.gas_status.current()
        if gas is None:
            status, payload = 503, b'{"gas":null}'
        else:
            status = 200
            payload = b'{"gas":true}' if gas else b'{"gas":false}'
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, format, *args):
        pass


def read_sensor(status, stop):
    try:
        gas_monitor.run(status.update, stop)
    except Exception:
        if not stop.is_set():
            traceback.print_exc()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8002)
    parser.add_argument("--light-channel", type=int, choices=range(4), default=0)
    parser.add_argument("--dark-direction", choices=("high", "low"), default="high")
    parser.add_argument("--lamp-on", type=int, default=180,
                        help="Raw ADC threshold to turn lamp ON")
    parser.add_argument("--lamp-off", type=int, default=140,
                        help="Raw ADC threshold to turn lamp OFF")
    parser.add_argument("--usb-hubs", default="2,4",
                        help="Pi 5 onboard USB3 root hub locations; confirm with sudo uhubctl")
    parser.add_argument("--no-lamp", action="store_true", help="Run original gas-only behavior")
    parser.add_argument("--stop-pin", type=int, default=22,
                        help="Stop button BCM GPIO, connected to GND (default: 22)")
    args = parser.parse_args()
    if not 0 <= args.stop_pin <= 27 or args.stop_pin in (2, 3, 17, 18):
        parser.error("stop-pin conflicts with I2C or gas/buzzer GPIO")
    if not args.no_lamp:
        if not (0 <= args.lamp_on <= 255 and 0 <= args.lamp_off <= 255):
            parser.error("ADC thresholds must be 0..255")
        if ((args.dark_direction == "high" and args.lamp_on <= args.lamp_off) or
                (args.dark_direction == "low" and args.lamp_on >= args.lamp_off)):
            parser.error("high: lamp-on > lamp-off; low: lamp-on < lamp-off")
    hubs = args.usb_hubs.split(",")
    if not args.no_lamp and (len(hubs) != 2 or len(set(hubs)) != 2 or
                             not all(h.isdigit() and int(h) > 0 for h in hubs)):
        parser.error("usb-hubs must contain two distinct root hub numbers, e.g. 2,4")

    stop = threading.Event()
    with ThreadingHTTPServer((args.host, args.port), Handler) as server:
        # Verify button access before USB power control starts.
        button = StopButton(args.stop_pin, stop, server)
        server.gas_status = GasStatus()
        worker = threading.Thread(
            target=read_sensor, args=(server.gas_status, stop), daemon=True
        )
        worker.start()
        lamp_worker = None
        if not args.no_lamp:
            lamp_worker = threading.Thread(
                target=light_lamp.run,
                args=(stop, args.light_channel, args.dark_direction,
                      args.lamp_on, args.lamp_off, hubs), daemon=True
            )
            lamp_worker.start()
        print(f"Gas status listening on {args.host}:{server.server_port}/gas", flush=True)
        try:
            button.start()
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            stop.set()
            worker.join()
            if lamp_worker is not None:
                lamp_worker.join()
            button.close()
            print("Stopped. USB restore attempted; terminal ready.", flush=True)


if __name__ == "__main__":
    main()
