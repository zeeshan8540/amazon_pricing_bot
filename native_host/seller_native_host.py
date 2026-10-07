"""Native Messaging host for the Seller Central GoLogin extension."""

import json
import os
import struct
import sys
import threading
import time
from pathlib import Path


SEND_LOCK = threading.Lock()
STOP = threading.Event()


def base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def load_config():
    candidates = [
        base_dir() / "seller_native_host_config.json",
        base_dir().parent / "seller_native_host_config.json",
    ]
    for path in candidates:
        if path.is_file():
            return json.loads(path.read_text(encoding="utf-8"))
    raise FileNotFoundError("seller_native_host_config.json was not found")


def atomic_json(path: Path, value):
    temp = path.with_suffix(path.suffix + f".{os.getpid()}.tmp")
    temp.write_text(json.dumps(value), encoding="utf-8")
    os.replace(temp, path)


def read_json(path: Path):
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else None
    except (FileNotFoundError, OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None


def send_message(value):
    payload = json.dumps(value, separators=(",", ":")).encode("utf-8")
    with SEND_LOCK:
        sys.stdout.buffer.write(struct.pack("<I", len(payload)))
        sys.stdout.buffer.write(payload)
        sys.stdout.buffer.flush()


def read_message():
    header = sys.stdin.buffer.read(4)
    if len(header) != 4:
        return None
    length = struct.unpack("<I", header)[0]
    if length <= 0 or length > 1_000_000:
        return None
    payload = sys.stdin.buffer.read(length)
    if len(payload) != length:
        return None
    value = json.loads(payload.decode("utf-8"))
    return value if isinstance(value, dict) else None


def receive_results(result_path: Path, job_path: Path):
    while not STOP.is_set():
        try:
            message = read_message()
        except Exception:
            message = None
        if message is None:
            STOP.set()
            return
        if message.get("type") == "result":
            envelope = {
                "id": message.get("id"),
                "result": message.get("result"),
                "received_at": time.time(),
            }
            atomic_json(result_path, envelope)
            try:
                current_job = read_json(job_path)
                if current_job and current_job.get("id") == message.get("id"):
                    job_path.unlink()
            except OSError:
                pass


def main():
    config = load_config()
    state_dir = Path(config["state_dir"]).resolve()
    state_dir.mkdir(parents=True, exist_ok=True)
    job_path = state_dir / "job.json"
    result_path = state_dir / "result.json"
    heartbeat_path = state_dir / "heartbeat.json"

    receiver = threading.Thread(
        target=receive_results, args=(result_path, job_path), daemon=True
    )
    receiver.start()

    last_job_id = None
    while not STOP.is_set():
        try:
            atomic_json(heartbeat_path, {"pid": os.getpid(), "at": time.time()})
            job = read_json(job_path)
            if job and job.get("id") != last_job_id:
                send_message({"type": "job", "job": job})
                last_job_id = job.get("id")
            elif not job:
                last_job_id = None
            time.sleep(0.5)
        except Exception:
            time.sleep(1.0)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
