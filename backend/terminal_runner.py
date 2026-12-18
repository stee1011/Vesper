import json
import os
import selectors
import signal
import subprocess
import sys
import time


MAX_OUTPUT_BYTES = 64 * 1024
TIMEOUT_SECONDS = 30


def _stop_process(process: subprocess.Popen[bytes]) -> None:
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    try:
        process.wait(timeout=1)
    except subprocess.TimeoutExpired:
        pass
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


def run_command(command: str) -> dict[str, object]:
    process = subprocess.Popen(
        ["/bin/sh", "-c", command],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
    )
    selector = selectors.DefaultSelector()
    streams = {
        process.stdout: bytearray(),
        process.stderr: bytearray(),
    }
    for stream in streams:
        selector.register(stream, selectors.EVENT_READ)

    started = time.monotonic()
    captured_size = 0
    truncated = False
    timed_out = False
    try:
        while selector.get_map():
            remaining_time = TIMEOUT_SECONDS - (time.monotonic() - started)
            if remaining_time <= 0:
                timed_out = True
                _stop_process(process)
                break
            for key, _ in selector.select(min(0.1, remaining_time)):
                chunk = os.read(key.fd, 4096)
                if not chunk:
                    selector.unregister(key.fileobj)
                    key.fileobj.close()
                    continue
                remaining_size = MAX_OUTPUT_BYTES - captured_size
                streams[key.fileobj].extend(chunk[:remaining_size])
                captured_size += min(len(chunk), remaining_size)
                if len(chunk) > remaining_size:
                    truncated = True
                    _stop_process(process)
                    break
    finally:
        for stream in streams:
            if not stream.closed:
                stream.close()
        selector.close()
        _stop_process(process)
        process.wait()
    return {
        "stdout": streams[process.stdout].decode("utf-8", errors="replace"),
        "stderr": streams[process.stderr].decode("utf-8", errors="replace"),
        "exit_code": process.returncode,
        "timed_out": timed_out,
        "truncated": truncated,
    }


if __name__ == "__main__":
    import base64

    encoded_command = sys.argv[1] if len(sys.argv) == 2 else ""
    try:
        command = base64.urlsafe_b64decode(encoded_command.encode("ascii")).decode("utf-8")
        result = run_command(command)
    except (UnicodeDecodeError, ValueError) as error:
        result = {
            "stdout": "",
            "stderr": f"Invalid terminal command: {error}",
            "exit_code": 2,
            "timed_out": False,
            "truncated": False,
        }
    sys.stdout.write(json.dumps(result, ensure_ascii=False))
    sys.stdout.flush()
