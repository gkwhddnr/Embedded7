import argparse
from contextlib import contextmanager
from pathlib import Path
import subprocess
import time

BASE = Path(__file__).resolve().parent
MODEL = BASE / "best_ncnn_model"
LED_PROGRAM = BASE / "helmet_led"
WARNING_WAV = BASE / "helmet_warning.wav"
ALARM_SECONDS = 3.0
MAX_FRAME_GAP = 2.0


@contextmanager
def led_controller(speaker_device=None):
    if not LED_PROGRAM.is_file():
        raise FileNotFoundError(f"Compile {LED_PROGRAM} from helmet_led.c first")

    command = [str(LED_PROGRAM)]
    if speaker_device is not None:
        command.extend((speaker_device, str(WARNING_WAV)))
    with subprocess.Popen(command, stdin=subprocess.PIPE, text=True, bufsize=1) as led:
        last_sent = None

        def send(state, *, warn=False):
            nonlocal last_sent
            if led.poll() is not None:
                raise RuntimeError(f"LED program exited: {led.returncode}")
            commands = []
            if state != last_sent:
                commands.append(state)
                last_sent = state
            if warn and speaker_device is not None:
                commands.append("A")
            if commands:
                led.stdin.write("\n".join(commands) + "\n")
                led.stdin.flush()

        try:
            send("O")
            yield send
        finally:
            try:
                led.stdin.close()
            except BrokenPipeError:
                pass
            try:
                led.wait(timeout=3)
            except subprocess.TimeoutExpired:
                led.terminate()
                try:
                    led.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    led.kill()
                    led.wait()


def run(on_frame=None, stop=None, *, preview=False, led_policy=None, speaker_device=None):
    """Own the camera and publish annotated frames and class counts."""
    import cv2
    from picamera2 import Picamera2
    from ultralytics import YOLO

    model_path = MODEL if MODEL.is_dir() else BASE.parent / MODEL.name
    if not model_path.is_dir():
        raise FileNotFoundError(f"Model not found: {MODEL} or {model_path}")
    model = YOLO(str(model_path), task="detect")
    names = {index: name.replace("-", "_") for index, name in model.names.items()}
    if not {"helmet", "no_helmet"} <= set(names.values()):
        raise ValueError(f"Expected helmet and no_helmet classes: {model.names}")

    with led_controller(speaker_device) as send:
        camera = Picamera2()
        try:
            camera.preview_configuration.main.size = (640, 480)
            camera.preview_configuration.main.format = "RGB888"
            camera.preview_configuration.align()
            camera.configure("preview")
            camera.start()
            candidate = start = previous_frame = None
            previous_state = "O"
            confirmed_missing = 0
            count_candidate = count_since = None

            while stop is None or not stop.is_set():
                frame = camera.capture_array()
                result = model.predict(source=frame, conf=0.5, verbose=False)[0]
                now = time.monotonic()
                gap = None if previous_frame is None else now - previous_frame
                if gap is not None and gap > MAX_FRAME_GAP:
                    candidate = start = None
                    count_candidate = count_since = None
                previous_frame = now

                detected = [names[int(box.cls[0])] for box in result.boxes]
                worn = detected.count("helmet")
                missing = detected.count("no_helmet")
                if led_policy is not None:
                    state = led_policy(worn, missing, now)
                else:
                    current = "R" if missing else "G" if worn else None
                    if current != candidate:
                        candidate, start = current, now
                    state = current if current and now - start >= ALARM_SECONDS else "O"
                if missing != count_candidate:
                    count_candidate, count_since = missing, now

                warn = False
                if state == "R":
                    if previous_state != "R":
                        confirmed_missing = missing
                        warn = True
                    elif now - count_since >= ALARM_SECONDS:
                        warn = missing > confirmed_missing
                        confirmed_missing = missing
                send(state, warn=warn)
                previous_state = state

                annotated = result.plot()
                if on_frame is not None:
                    ok, jpeg = cv2.imencode(".jpg", annotated)
                    if not ok:
                        raise RuntimeError("Could not encode camera frame")
                    on_frame(jpeg.tobytes(), worn, missing, 1 / gap if gap else None)
                if preview:
                    cv2.imshow("Helmet detection", annotated)
                    if cv2.waitKey(1) & 0xFF == ord("q"):
                        break
        finally:
            try:
                camera.close()
            finally:
                if preview:
                    cv2.destroyAllWindows()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--speaker-device", metavar="PCM", help="Play helmet warnings through this ALSA device")
    args = parser.parse_args()
    run(preview=True, speaker_device=args.speaker_device)


if __name__ == "__main__":
    main()
