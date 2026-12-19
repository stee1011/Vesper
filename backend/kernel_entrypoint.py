import json
import os
import subprocess
import sys
from pathlib import Path


connection_info = json.loads(os.environ.pop("VESPER_KERNEL_CONNECTION"))
connection_file = Path("/tmp/vesper-kernel.json")
connection_file.write_text(json.dumps(connection_info), encoding="utf-8")
connection_file.chmod(0o600)
r_connection = os.environ.pop("VESPER_R_KERNEL_CONNECTION", None)
if r_connection:
    r_connection_file = Path("/tmp/vesper-r-kernel.json")
    r_connection_file.write_text(r_connection, encoding="utf-8")
    r_connection_file.chmod(0o600)
    subprocess.Popen(
        [
            "R",
            "--slave",
            "-e",
            "IRkernel::main()",
            "--args",
            str(r_connection_file),
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        start_new_session=True,
    )
os.execvp(
    sys.executable,
    [sys.executable, "-m", "ipykernel_launcher", "-f", str(connection_file)],
)
