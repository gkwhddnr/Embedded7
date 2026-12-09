"""Independent light sensor reader and Pi 5 USB power controller."""
import logging
from pathlib import Path
import selectors
import subprocess
import time

PROGRAM = Path(__file__).resolve().with_name("light_sensor")

class Lamp:
    def __init__(self, hubs):
        self.hubs = hubs
        self.state = None

    def set(self, enabled):
        if self.state == enabled:
            return
        for hub in self.hubs:
            result = subprocess.run(
                ["uhubctl", "-l", hub, "-a", "1" if enabled else "0"],
                capture_output=True, text=True, timeout=5, check=False,
            )
            if result.returncode:
                raise RuntimeError(result.stderr.strip() or result.stdout.strip())
        self.state = enabled
        print("USB lamp ON (dark)" if enabled else "USB lamp OFF (bright)", flush=True)


class Brightness:
    def __init__(self, direction, on_threshold, off_threshold):
        self.direction = direction
        self.on_threshold = on_threshold
        self.off_threshold = off_threshold
        self.dark = None

    def update(self, value):
        if self.direction == "high":
            if value >= self.on_threshold:
                self.dark = True
            elif value <= self.off_threshold:
                self.dark = False
        else:
            if value <= self.on_threshold:
                self.dark = True
            elif value >= self.off_threshold:
                self.dark = False
        return self.dark


def run(stop, channel, direction, on_threshold, off_threshold, hubs):
    """Debounce for 1 second; retry power commands; restore USB on exit/error."""
    lamp = Lamp(hubs)
    brightness = Brightness(direction, on_threshold, off_threshold)
    process = None
    try:
        process = subprocess.Popen([str(PROGRAM), str(channel)], stdout=subprocess.PIPE, bufsize=0)
        with selectors.DefaultSelector() as selector:
            selector.register(process.stdout, selectors.EVENT_READ)
            pending = b""
            candidate = None
            since = 0.0
            last_sample = time.monotonic()
            retry_at = 0.0
            while not stop.is_set():
                if not selector.select(timeout=0.2):
                    if time.monotonic() - last_sample > 3:
                        raise RuntimeError("Light sensor stopped reporting")
                    continue
                chunk = process.stdout.read(4096)
                if not chunk:
                    raise RuntimeError("Light sensor exited")
                *lines, pending = (pending + chunk).split(b"\n")
                for line in lines:
                    try:
                        value = int(line)
                    except ValueError:
                        continue
                    if not 0 <= value <= 255:
                        continue
                    now = time.monotonic()
                    last_sample = now
                    dark = brightness.update(value)
                    if dark is None:
                        continue
                    if candidate != dark:
                        candidate, since = dark, now
                    if now - since >= 1 and now >= retry_at:
                        try:
                            lamp.set(dark)
                        except (OSError, RuntimeError, subprocess.TimeoutExpired):
                            logging.exception("USB lamp control failed; gas monitoring continues")
                            retry_at = now + 5
    except Exception:
        logging.exception("Light control stopped; gas monitoring continues")
    finally:
        if process is not None:
            process.terminate()
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
            process.stdout.close()
        # Always issue ON, even after a partially successful multi-hub operation.
        for hub in hubs:
            try:
                subprocess.run(["uhubctl", "-l", hub, "-a", "1"],
                               capture_output=True, timeout=5, check=True)
            except Exception:
                logging.exception("Could not restore USB power on hub %s", hub)
