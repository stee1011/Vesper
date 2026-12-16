import json
import os
import sys
from pathlib import Path


connection_info = json.loads(os.environ.pop("VESPER_KERNEL_CONNECTION"))
connection_file = Path("/tmp/vesper-kernel.json")
connection_file.write_text(json.dumps(connection_info), encoding="utf-8")
connection_file.chmod(0o600)
os.execvp(
    sys.executable,
    [sys.executable, "-m", "ipykernel_launcher", "-f", str(connection_file)],
)
