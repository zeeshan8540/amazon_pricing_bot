import json
import struct
import subprocess
import time
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / "state" / "seller_native"
EXE = Path(__file__).resolve().parent / "bin" / "seller_native_host.exe"


def atomic_json(path, value):
    temp = path.with_suffix(".smoke.tmp")
    temp.write_text(json.dumps(value), encoding="utf-8")
    temp.replace(path)


def write_native(stream, value):
    payload = json.dumps(value).encode("utf-8")
    stream.write(struct.pack("<I", len(payload)) + payload)
    stream.flush()


def read_native(stream):
    length = struct.unpack("<I", stream.read(4))[0]
    return json.loads(stream.read(length).decode("utf-8"))


def main():
    STATE.mkdir(parents=True, exist_ok=True)
    for name in ("job.json", "result.json", "heartbeat.json"):
        try:
            (STATE / name).unlink()
        except FileNotFoundError:
            pass

    process = subprocess.Popen(
        [str(EXE)], stdin=subprocess.PIPE, stdout=subprocess.PIPE
    )
    try:
        job = {
            "id": "native-smoke-test",
            "type": "UPDATE_SELLER_CENTRAL",
            "sku": "B012345678",
            "price": 21.5,
            "tiers": [],
            "url": "https://sellercentral.amazon.com/home",
        }
        atomic_json(STATE / "job.json", job)
        message = read_native(process.stdout)
        if message.get("job", {}).get("id") != job["id"]:
            raise RuntimeError("Native host did not deliver the smoke-test job")
        write_native(
            process.stdin,
            {
                "type": "result",
                "id": job["id"],
                "result": {"status": "SUCCESS", "price_after": 21.5},
            },
        )
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if (STATE / "result.json").is_file():
                result = json.loads(
                    (STATE / "result.json").read_text(encoding="utf-8")
                )
                if result.get("id") == job["id"]:
                    print("Native host smoke test passed.")
                    return 0
            time.sleep(0.1)
        raise RuntimeError("Native host did not persist the smoke-test result")
    finally:
        if process.stdin:
            process.stdin.close()
        process.wait(timeout=5)
        for name in ("job.json", "result.json", "heartbeat.json"):
            try:
                (STATE / name).unlink()
            except FileNotFoundError:
                pass


if __name__ == "__main__":
    raise SystemExit(main())
