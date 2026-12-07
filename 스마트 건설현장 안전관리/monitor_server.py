import argparse
from collections import deque
from datetime import datetime
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import signal
import threading
import time
import traceback
from urllib.parse import urlsplit

import access_monitor
import gas_monitor

BASE = Path(__file__).resolve().parent
if (BASE / "helmet_camera.py").is_file():
    import helmet_camera
else:
    from proj import helmet_camera
GAS_TIMEOUT = 2.0
CAMERA_TIMEOUT = 5.0
COUNT_CONFIRM_SECONDS = 1.0


class Monitoring:
    def __init__(self, captures, *, access_enabled=False, gas_enabled=True):
        self.captures = captures
        self.access = access_monitor.AccessFlow() if access_enabled else None
        self.gas_enabled = gas_enabled
        self.changed = threading.Condition()
        self.events = deque(maxlen=12)
        self.gas = self.gas_time = self.camera_time = None
        self.frame = None
        self.sequence = 0
        self.worn = self.missing = 0
        self.fps = None
        self.confirmed_missing = 0
        self.candidate_missing = None
        self.candidate_since = None
        self.pending_capture = False

    def event(self, message, tone="", filename=None):
        self.events.appendleft(dict(
            time=datetime.now().strftime("%H:%M:%S"),
            message=message, tone=tone, filename=filename,
        ))

    def sample(self, alarm):
        with self.changed:
            now = time.monotonic()
            if self.gas is not alarm or now - self.gas_time > GAS_TIMEOUT:
                self.event("가스 감지!" if alarm else "가스 상태 정상",
                           "danger" if alarm else "good")
            self.gas, self.gas_time = alarm, now

    def access_event(self, event):
        with self.changed:
            self.access.receive(event, self.event)

    def access_led(self, worn, missing, now):
        with self.changed:
            return self.access.observe(worn, missing, now, self.event)

    def publish(self, jpeg, worn, missing, fps):
        with self.changed:
            now = time.monotonic()
            previous = (bool(self.worn), bool(self.missing))
            if self.camera_time is None or now - self.camera_time > CAMERA_TIMEOUT:
                previous = (False, False)
                self.confirmed_missing = 0
                self.candidate_missing = None
                self.pending_capture = False

            if missing != self.candidate_missing:
                self.candidate_missing = missing
                self.candidate_since = now

            if (
                missing != self.confirmed_missing
                and now - self.candidate_since >= COUNT_CONFIRM_SECONDS
            ):
                self.pending_capture = missing > self.confirmed_missing
                self.confirmed_missing = missing

            if missing and not previous[1]:
                self.event(f"안전모 미착용자 감지 ({missing}명)", "danger")
            elif not missing:
                if worn and previous != (True, False):
                    self.event("안전모 착용 감지", "good")
                elif not worn and any(previous):
                    self.event("안전모 감지 대상 없음")

            if self.pending_capture and missing == self.confirmed_missing:
                self.save_capture(jpeg)

            self.camera_time = now
            self.worn, self.missing, self.fps = worn, missing, fps
            self.frame = jpeg
            self.sequence += 1
            self.changed.notify_all()

    def save_capture(self, jpeg):
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        path = self.captures / f"no_helmet_{stamp}.jpg"
        temporary = path.with_suffix(".tmp")
        try:
            self.captures.mkdir(parents=True, exist_ok=True)
            temporary.write_bytes(jpeg)
            temporary.replace(path)
        except OSError as error:
            if not self.events or self.events[0]["message"] != "미착용 사진 저장 실패":
                self.event("미착용 사진 저장 실패", "danger")
            print(f"Snapshot write failed: {error}", flush=True)
        else:
            self.pending_capture = False
            self.event("미착용 사진 저장", filename=path.name)

    def failed(self, kind, error):
        print(f"{kind}: {error}", flush=True)
        with self.changed:
            if kind == "camera":
                self.camera_time = None
                name = "카메라"
            elif kind == "access":
                self.access = access_monitor.AccessFlow()
                name = "출입 제어"
            else:
                self.gas_time = None
                self.gas = None
                name = "가스 센서"
            self.event(f"{name} 연결 오류 · 터미널 확인", "danger")

    def status(self):
        with self.changed:
            now = time.monotonic()
            gas_live = self.gas_time is not None and now - self.gas_time <= GAS_TIMEOUT
            camera_live = (
                self.camera_time is not None and now - self.camera_time <= CAMERA_TIMEOUT
            )
            return dict(
                gas=self.gas if gas_live else None, gas_enabled=self.gas_enabled,
                camera=camera_live,
                worn=self.worn if camera_live else None,
                missing=self.missing if camera_live else None,
                fps=self.fps if camera_live else None, events=list(self.events),
                access=self.access.status() if self.access is not None else None,
            )


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        self.request.settimeout(5)
        super().setup()

    def do_GET(self):
        state = self.server.monitoring
        path = urlsplit(self.path).path
        if path == "/":
            self.reply("text/html; charset=utf-8", self.server.page)
        elif path == "/api/status":
            payload = json.dumps(state.status(), ensure_ascii=False).encode()
            self.reply("application/json; charset=utf-8", payload)
        elif path == "/camera.mjpg":
            self.stream(state)
        else:
            self.send_error(404)

    def reply(self, content_type, payload):
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def stream(self, state):
        self.send_response(200)
        self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        sequence = 0
        try:
            while not self.server.stop.is_set():
                with state.changed:
                    new_frame = state.changed.wait_for(
                        lambda: state.sequence != sequence, timeout=CAMERA_TIMEOUT
                    )
                    if not new_frame:
                        return
                    sequence, frame = state.sequence, state.frame

                self.wfile.write(
                    f"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: {len(frame)}\r\n\r\n"
                    .encode("ascii") + frame + b"\r\n"
                )
        except OSError:
            return

    def log_message(self, format, *args):
        pass


def monitor(kind, run, callback, state, stop):
    try:
        run(callback, stop)
    except Exception as error:
        if not stop.is_set():
            state.failed(kind, error)
            traceback.print_exc()


def interrupt(signum, frame):
    raise KeyboardInterrupt


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    gas_options = parser.add_mutually_exclusive_group()
    gas_options.add_argument("--gas-url", help="Gas sensor Pi URL, e.g. http://192.168.0.30:8002/gas")
    gas_options.add_argument("--no-gas", action="store_true", help="Test the monitor without a gas sensor")
    parser.add_argument("--access", action="store_true", help="Run the allaccess controller and link access checks to the camera LED")
    parser.add_argument("--speaker-device", metavar="PCM", help="Play helmet warnings through this ALSA device")
    args = parser.parse_args()
    if args.gas_url:
        gas_url = urlsplit(args.gas_url)
        if gas_url.scheme not in ("http", "https") or not gas_url.hostname:
            parser.error("--gas-url must be an HTTP or HTTPS URL with a host")
    read_gas = partial(gas_monitor.run_remote, args.gas_url) if args.gas_url else gas_monitor.run

    if args.access and not access_monitor.PROGRAM.is_file():
        parser.error("Build allaccess from allaccess.c before using --access; see START.md")
    state = Monitoring(BASE / "captures", access_enabled=args.access, gas_enabled=not args.no_gas)
    camera_run = partial(
        helmet_camera.run,
        led_policy=state.access_led if args.access else None,
        speaker_device=args.speaker_device,
    )
    jobs = [("camera", camera_run, state.publish)]
    if not args.no_gas:
        jobs.append(("gas", read_gas, state.sample))
    if args.access:
        jobs.append(("access", access_monitor.run, state.access_event))
    stop = threading.Event()
    with ThreadingHTTPServer((args.host, args.port), Handler) as server:
        server.monitoring = state
        server.stop = stop
        server.page = (BASE / "dashboard.html").read_bytes()
        workers = [
            threading.Thread(
                target=monitor, args=(kind, run, callback, state, stop), daemon=True
            )
            for kind, run, callback in jobs
        ]
        signal.signal(signal.SIGTERM, interrupt)
        for worker in workers:
            worker.start()
        print(f"Dashboard: http://{args.host}:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            stop.set()
            for worker in workers:
                worker.join(timeout=6)


if __name__ == "__main__":
    main()
