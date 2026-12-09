from http.client import HTTPException
import json
from pathlib import Path
import selectors
import subprocess
from urllib.error import HTTPError
from urllib.request import ProxyHandler, build_opener

PROGRAM = Path(__file__).resolve().with_name("gas_buzzer")


def run(on_sample, stop):
    """Receive periodic gas states while the C process owns the GPIO."""
    if not PROGRAM.is_file():
        raise FileNotFoundError(f"Compile {PROGRAM} from gas_buzzer.c first")

    with subprocess.Popen(
        [str(PROGRAM), "--monitor"], stdout=subprocess.PIPE, bufsize=0
    ) as process, selectors.DefaultSelector() as selector:
        selector.register(process.stdout, selectors.EVENT_READ)
        pending = b""
        try:
            while not stop.is_set():
                if not selector.select(timeout=0.5):
                    continue
                chunk = process.stdout.read(4096)
                if not chunk:
                    raise RuntimeError("Gas buzzer stopped reporting")
                *lines, pending = (pending + chunk).split(b"\n")
                for line in lines:
                    if line in (b"ALARM", b"NORMAL"):
                        on_sample(line == b"ALARM")
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()

def run_remote(url, on_sample, stop):
    """Poll the sensor Pi and let the dashboard expire unavailable readings."""
    opener = build_opener(ProxyHandler({}))
    while not stop.is_set():
        try:
            with opener.open(url, timeout=1.0) as response:
                data = json.loads(response.read(1024))
        except HTTPError as error:
            error.close()
        except (HTTPException, OSError, ValueError):
            pass
        else:
            if isinstance(data, dict) and type(data.get("gas")) is bool:
                on_sample(data["gas"])
        stop.wait(0.5)
