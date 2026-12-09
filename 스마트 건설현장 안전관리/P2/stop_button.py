"""GPIO stop button; independent of USB keyboard power."""
import logging
from pathlib import Path
import selectors
import subprocess
import threading

PROGRAM = Path(__file__).resolve().with_name("stop_button")

class StopButton:
    def __init__(self, pin, stop, server):
        self.stop = stop
        self.server = server
        self.process = subprocess.Popen(
            [str(PROGRAM), str(pin)], stdout=subprocess.PIPE, bufsize=0
        )
        self.selector = selectors.DefaultSelector()
        self.selector.register(self.process.stdout, selectors.EVENT_READ)
        self.thread = None
        try:
            if not self.selector.select(timeout=5):
                raise RuntimeError("Stop button startup timed out")
            if self.process.stdout.readline() != b"READY\n":
                raise RuntimeError("Stop button initialization failed")
        except BaseException:
            self.close()
            raise

    def start(self):
        self.thread = threading.Thread(target=self.watch, daemon=True)
        self.thread.start()

    def watch(self):
        try:
            while not self.stop.is_set():
                if not self.selector.select(timeout=0.2):
                    continue
                line = self.process.stdout.readline()
                if line == b"PRESSED\n":
                    print("Stop button pressed: stopping server and restoring USB power", flush=True)
                    break
                if not line:
                    raise RuntimeError("Stop button reader exited")
            else:
                return
        except Exception:
            logging.exception("Stop button failed: stopping server to restore USB")
        self.stop.set()
        # Called from the watcher thread, never the serve_forever thread.
        self.server.shutdown()

    def close(self):
        if self.thread is not None:
            self.thread.join()
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        else:
            self.process.wait()
        self.selector.close()
        self.process.stdout.close()
