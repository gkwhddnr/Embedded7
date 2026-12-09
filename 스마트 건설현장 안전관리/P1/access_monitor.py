"""Receive door events and match them to subsequent camera confirmations."""

from pathlib import Path
import selectors
import subprocess

from helmet_camera import ALARM_SECONDS


PROGRAM = Path(__file__).resolve().with_name("allaccess")
REARM_SECONDS = 1.0
MAX_FRAME_GAP = 2.0
EVENTS = {
    "READY", "OPEN NFC", "OPEN KEYPAD", "CLOSED", "DENIED NFC",
    "DENIED KEYPAD", "NFC_READY", "NFC_UNAVAILABLE",
}


def run(on_event, stop):
    if not PROGRAM.is_file():
        raise FileNotFoundError(f"Compile {PROGRAM} from allaccess.c first")

    with subprocess.Popen(
        [str(PROGRAM)], stdout=subprocess.PIPE, stdin=subprocess.DEVNULL,
        bufsize=0, start_new_session=True,
    ) as process, selectors.DefaultSelector() as selector:
        selector.register(process.stdout, selectors.EVENT_READ)
        partial = b""
        try:
            while not stop.is_set():
                if not selector.select(timeout=0.5):
                    continue
                chunk = process.stdout.read(4096)
                if not chunk:
                    raise RuntimeError("allaccess stopped reporting")
                *lines, partial = (partial + chunk).split(b"\n")
                if len(partial) > 4096:
                    raise RuntimeError("allaccess output line is too long")
                for line in lines:
                    if line.startswith(b"ACCESS "):
                        event = line[7:].decode("ascii", errors="replace")
                        if event in EVENTS:
                            on_event(event)
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()


class AccessFlow:
    """The monitor calls this under its state lock, using monotonic time."""

    def __init__(self):
        self.door_open = None
        self.nfc = None
        self.pending = 0
        self.worn_since = None
        self.check_since = None
        self.missing_since = None
        self.last_frame_at = None
        self.needs_clear = False
        self.clear_since = None
        self.red_reported = False

    def receive(self, event, log):
        if event == "READY":
            self.door_open = False
            log("출입 제어 준비")
        elif event in ("OPEN NFC", "OPEN KEYPAD") and self.door_open is False:
            self.pending += 1
            self.door_open = True
            method = "NFC" if event.endswith("NFC") else "키패드"
            log(f"{method} 인증 성공 · 문 열림 지시 · 확인 대기 {self.pending}건", "good")
        elif event == "CLOSED" and self.door_open is True:
            self.door_open = False
            log("문 닫힘 지시")
        elif event in ("DENIED NFC", "DENIED KEYPAD"):
            method = "NFC" if event.endswith("NFC") else "키패드"
            log(f"{method} 인증 실패", "danger")
        elif event == "NFC_READY":
            self.nfc = True
        elif event == "NFC_UNAVAILABLE":
            self.nfc = False
            log("NFC 연결 오류 · 키패드 인증은 사용 가능", "danger")

    def observe(self, worn, missing, now, log):
        if self.last_frame_at is None or now - self.last_frame_at > MAX_FRAME_GAP:
            self.worn_since = self.missing_since = self.clear_since = None
            self.check_since = None
            self.red_reported = False
        self.last_frame_at = now

        if self.needs_clear:
            if worn or missing:
                self.clear_since = None
            elif self.clear_since is None:
                self.clear_since = now
            elif now - self.clear_since >= REARM_SECONDS:
                self.needs_clear = False

        if missing:
            self.worn_since = None
            self.check_since = None
            if self.missing_since is None:
                self.missing_since = now
            if now - self.missing_since < ALARM_SECONDS:
                return "O"
            if not self.red_reported:
                log("안전모 미착용 경고", "danger")
                self.red_reported = True
            return "R"

        self.missing_since = None
        self.red_reported = False
        if not worn:
            self.worn_since = None
            self.check_since = None
            return "O"

        if self.worn_since is None:
            self.worn_since = now

        if self.door_open is not None and self.pending and not self.needs_clear:
            if self.check_since is None:
                self.check_since = now
            if now - self.check_since >= ALARM_SECONDS:
                self.pending -= 1
                self.needs_clear = True
                self.clear_since = None
                self.check_since = None
                log(f"안전모 확인 완료 · 확인 대기 {self.pending}건", "good")

        return "G" if now - self.worn_since >= ALARM_SECONDS else "O"

    def status(self):
        return dict(door_open=self.door_open, pending=self.pending, nfc=self.nfc)
