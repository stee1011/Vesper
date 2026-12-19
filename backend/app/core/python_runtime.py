import base64
import hashlib
import json
import posixpath
import secrets
import shlex
import socket
import tarfile
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from io import BytesIO
from queue import Empty
from typing import Any

from jupyter_client import BlockingKernelClient

from .config import settings

MAX_OUTPUT_SIZE = 1_000_000
MAX_EXECUTION_OUTPUT_SIZE = 2_000_000
MAX_SESSION_UPLOAD_SIZE = 128 * 1024 * 1024
MAX_WORKSPACE_DOWNLOAD_SIZE = 128 * 1024 * 1024
MAX_TERMINAL_COMMAND_LENGTH = 4_000
KERNEL_PORTS = {
    "shell_port": 20000,
    "iopub_port": 20001,
    "stdin_port": 20002,
    "control_port": 20003,
    "hb_port": 20004,
}
R_KERNEL_PORTS = {
    "shell_port": 21000,
    "iopub_port": 21001,
    "stdin_port": 21002,
    "control_port": 21003,
    "hb_port": 21004,
}
OUTPUT_MIMES = {
    "text/plain",
    "text/html",
    "text/markdown",
    "application/json",
    "application/vnd.plotly.v1+json",
    "image/png",
}


def _limited_text(value: str, limit: int) -> str:
    encoded = value.encode("utf-8")
    if len(encoded) <= limit:
        return value
    return encoded[:limit].decode("utf-8", errors="ignore") + "\n[Output truncated.]"


class PythonRuntimeUnavailable(RuntimeError):
    pass


class WorkspaceFileTooLarge(ValueError):
    pass


@dataclass
class KernelSession:
    key: str
    user_id: int
    conversation_id: int
    container: Any
    upload_volume: Any
    client: BlockingKernelClient
    connection_info: dict[str, Any]
    r_client: BlockingKernelClient | None = None
    r_connection_info: dict[str, Any] | None = None
    lock: threading.Lock = field(default_factory=threading.Lock)
    last_used: float = field(default_factory=time.time)
    terminal_cwd: str = "/workspace"
    active_language: str = "python"


class PythonKernelManager:
    def __init__(self) -> None:
        self._docker: Any | None = None
        self._sessions: dict[str, KernelSession] = {}
        self._listeners: dict[tuple[int, int], set[tuple[Any, Any]]] = {}
        self._lock = threading.RLock()
        self._networks: dict[str, Any] = {}
        self._internet_networks: dict[str, Any] = {}

    def _docker_client(self) -> Any:
        if self._docker is None:
            try:
                import docker

                self._docker = docker.from_env()
                self._docker.ping()
            except Exception as error:
                raise PythonRuntimeUnavailable(
                    "Python execution requires a running Docker Engine. Start Docker and try again."
                ) from error
        return self._docker

    @staticmethod
    def _session_key(user_id: int, conversation_id: int) -> str:
        value = f"{user_id}:{conversation_id}".encode()
        return hashlib.sha256(value).hexdigest()[:32]

    @staticmethod
    def _volume_name(key: str) -> str:
        return f"vesper-python-data-{key}"

    @staticmethod
    def _connection_info(ports: dict[str, int] = KERNEL_PORTS) -> dict[str, Any]:
        info: dict[str, Any] = {
            "transport": "tcp",
            "ip": "0.0.0.0",
            "key": secrets.token_hex(32),
            "signature_scheme": "hmac-sha256",
        }
        info.update(ports)
        return info

    def _get_network(self, client: Any, key: str) -> Any:
        network = self._networks.get(key)
        if network is None:
            name = f"vesper-python-{key}"
            networks = client.networks.list(names=[name])
            network = networks[0] if networks else client.networks.create(
                name, driver="bridge", internal=True
            )
        backend_name = settings.python_kernel_backend_container
        if backend_name:
            backend = client.containers.get(backend_name)
            network.reload()
            if backend.id not in network.attrs.get("Containers", {}):
                network.connect(backend)
        self._networks[key] = network
        return network

    @staticmethod
    def _internet_network_name(key: str) -> str:
        return f"vesper-python-internet-{key}"

    def _get_internet_network(self, client: Any, key: str) -> Any:
        network = self._internet_networks.get(key)
        if network is None:
            name = self._internet_network_name(key)
            networks = client.networks.list(names=[name])
            network = networks[0] if networks else client.networks.create(
                name,
                driver="bridge",
                internal=False,
                labels={
                    "vesper.managed": "python-kernel-internet",
                    "vesper.session": key,
                },
            )
        self._internet_networks[key] = network
        return network

    @classmethod
    def _has_internet_network(cls, container: Any, key: str) -> bool:
        container.reload()
        networks = container.attrs.get("NetworkSettings", {}).get("Networks", {})
        return cls._internet_network_name(key) in networks

    def internet_access_enabled(self, user_id: int, conversation_id: int) -> bool:
        key = self._session_key(user_id, conversation_id)
        with self._lock:
            session = self._sessions.get(key)
        try:
            if session is not None:
                with session.lock:
                    return self._has_internet_network(session.container, key)
            docker = self._docker_client()
            containers = docker.containers.list(
                all=True,
                filters={"label": [f"vesper.session={key}", "vesper.managed=python-kernel"]},
            )
            return bool(containers and self._has_internet_network(containers[0], key))
        except PythonRuntimeUnavailable:
            raise
        except Exception as error:
            raise PythonRuntimeUnavailable(
                f"Could not read Python internet access: {error}"
            ) from error

    def set_internet_access(
        self, user_id: int, conversation_id: int, enabled: bool
    ) -> bool:
        if not isinstance(enabled, bool):
            raise ValueError("Internet access must be enabled or disabled.")

        session = self.get_session(user_id, conversation_id)
        with session.lock:
            try:
                if enabled:
                    network = self._get_internet_network(self._docker_client(), session.key)
                    network.reload()
                    if session.container.id not in network.attrs.get("Containers", {}):
                        network.connect(session.container)
                else:
                    networks = self._docker_client().networks.list(
                        names=[self._internet_network_name(session.key)]
                    )
                    if networks:
                        network = networks[0]
                        network.reload()
                        if session.container.id in network.attrs.get("Containers", {}):
                            network.disconnect(session.container, force=True)
                        network.remove()
                    self._internet_networks.pop(session.key, None)
                self._touch_session(session)
                return self._has_internet_network(session.container, session.key)
            except PythonRuntimeUnavailable:
                raise
            except Exception as error:
                raise PythonRuntimeUnavailable(
                    f"Could not update Python internet access: {error}"
                ) from error

    def _get_volume(self, client: Any, key: str, create: bool = False) -> Any | None:
        matches = client.volumes.list(
            filters={"label": [f"vesper.session={key}", "vesper.managed=python-kernel"]}
        )
        if matches:
            return matches[0]
        if not create:
            return None
        return client.volumes.create(
            name=self._volume_name(key),
            labels={"vesper.managed": "python-kernel", "vesper.session": key},
        )

    @staticmethod
    def _kernel_info_from_container(container: Any) -> dict[str, Any]:
        container.reload()
        environment = container.attrs.get("Config", {}).get("Env", [])
        for item in environment:
            if item.startswith("VESPER_KERNEL_CONNECTION="):
                return json.loads(item.split("=", 1)[1])
        raise PythonRuntimeUnavailable("Could not read the isolated kernel connection settings.")

    @staticmethod
    def _r_kernel_info_from_container(container: Any) -> dict[str, Any]:
        container.reload()
        environment = container.attrs.get("Config", {}).get("Env", [])
        for item in environment:
            if item.startswith("VESPER_R_KERNEL_CONNECTION="):
                return json.loads(item.split("=", 1)[1])
        raise PythonRuntimeUnavailable("Could not read the isolated R kernel connection settings.")

    def _container_ip(self, container: Any, key: str) -> str:
        container.reload()
        networks = container.attrs.get("NetworkSettings", {}).get("Networks", {})
        network = networks.get(f"vesper-python-{key}", {})
        address = network.get("IPAddress")
        if not address:
            raise PythonRuntimeUnavailable("Could not find the isolated kernel's internal network address.")
        return address

    def _connect_kernel(self, info: dict[str, Any], container_ip: str) -> BlockingKernelClient:
        deadline = time.monotonic() + 45
        while time.monotonic() < deadline:
            ports = [
                info[key]
                for key in ("shell_port", "iopub_port", "stdin_port", "control_port", "hb_port")
            ]
            for port in ports:
                try:
                    with socket.create_connection((container_ip, port), timeout=0.25):
                        pass
                except OSError:
                    time.sleep(0.25)
                    break
            else:
                break
        else:
            raise PythonRuntimeUnavailable("The isolated Jupyter kernel did not open its network ports.")
        connection = dict(info)
        connection["ip"] = container_ip
        client = BlockingKernelClient()
        client.load_connection_info(connection)
        client.start_channels()
        try:
            client.wait_for_ready(timeout=45)
        except Exception:
            client.stop_channels()
            raise
        return client

    @staticmethod
    def _container_options(
        key: str,
        user_id: int,
        conversation_id: int,
        connection_info: dict[str, Any],
        r_connection_info: dict[str, Any],
    ) -> dict[str, Any]:
        return {
            "user": "10001:10001",
            "read_only": True,
            "tmpfs": {
                "/tmp": "rw,noexec,nosuid,size=128m,uid=10001,gid=10001",
                "/workspace": "rw,nosuid,size=128m,uid=10001,gid=10001",
            },
            "mem_limit": "768m",
            "memswap_limit": "768m",
            "nano_cpus": 1_000_000_000,
            "pids_limit": 128,
            "cap_drop": ["ALL"],
            "security_opt": ["no-new-privileges:true"],
            "restart_policy": {"Name": "unless-stopped"},
            "environment": {
                "HOME": "/tmp",
                "MPLCONFIGDIR": "/tmp/matplotlib",
                "VESPER_KERNEL_CONNECTION": json.dumps(connection_info),
                "VESPER_R_KERNEL_CONNECTION": json.dumps(r_connection_info),
            },
            "labels": {
                "vesper.managed": "python-kernel",
                "vesper.session": key,
                "vesper.user": str(user_id),
                "vesper.conversation": str(conversation_id),
            },
        }

    def _new_container(self, key: str, user_id: int, conversation_id: int) -> KernelSession:
        docker = self._docker_client()
        active = docker.containers.list(filters={"label": "vesper.managed=python-kernel"})
        if len(active) >= settings.python_max_sessions:
            raise PythonRuntimeUnavailable(
                f"All {settings.python_max_sessions} Python kernel slots are in use. Try again later."
            )
        volume = self._get_volume(docker, key)
        created_volume = volume is None
        if created_volume:
            volume = self._get_volume(docker, key, create=True)
        if volume is None:
            raise PythonRuntimeUnavailable("Could not create persistent storage for Python uploads.")
        info = self._connection_info()
        r_info = self._connection_info(R_KERNEL_PORTS)
        try:
            network = self._get_network(docker, key)
            container = docker.containers.run(
                settings.python_kernel_image,
                detach=True,
                name=f"vesper-python-{key}",
                command=["python", "/usr/local/bin/vesper-kernel-entrypoint.py"],
                network=network.name,
                volumes={volume.name: {"bind": "/uploads", "mode": "ro"}},
                **self._container_options(key, user_id, conversation_id, info, r_info),
            )
            container_ip = self._container_ip(container, key)
            client = self._connect_kernel(info, container_ip)
            r_client = self._connect_kernel(r_info, container_ip)
            session = KernelSession(
                key, user_id, conversation_id, container, volume, client, info, r_client, r_info
            )
            self._touch_session(session)
            return session
        except Exception as error:
            if "container" in locals():
                container.remove(force=True)
            if created_volume:
                self._remove_volume(key)
            self._remove_network(key)
            self._remove_internet_network(key)
            if isinstance(error, PythonRuntimeUnavailable):
                raise
            raise PythonRuntimeUnavailable(
                f"Could not start the isolated Python kernel: {error}"
            ) from error

    def _existing_container(self, key: str, user_id: int, conversation_id: int) -> KernelSession | None:
        docker = self._docker_client()
        matches = docker.containers.list(
            all=True,
            filters={"label": [f"vesper.session={key}", "vesper.managed=python-kernel"]}
        )
        if not matches:
            return None
        container = matches[0]
        if container.status != "running":
            container.start()
            container.reload()
        client = None
        r_client = None
        try:
            info = self._kernel_info_from_container(container)
            r_info = self._r_kernel_info_from_container(container)
            volume = self._get_volume(docker, key)
            if volume is None:
                raise PythonRuntimeUnavailable("Persistent Python upload storage is missing.")
            self._get_network(docker, key)
            container_ip = self._container_ip(container, key)
            client = self._connect_kernel(info, container_ip)
            r_client = self._connect_kernel(r_info, container_ip)
        except (OSError, ValueError, KeyError, PythonRuntimeUnavailable):
            if client is not None:
                client.stop_channels()
            if r_client is not None:
                r_client.stop_channels()
            container.remove(force=True)
            self._remove_network(key)
            self._remove_internet_network(key)
            return None
        session = KernelSession(
            key, user_id, conversation_id, container, volume, client, info, r_client, r_info
        )
        self._touch_session(session)
        return session

    def get_session(self, user_id: int, conversation_id: int) -> KernelSession:
        key = self._session_key(user_id, conversation_id)
        with self._lock:
            session = self._sessions.get(key)
            if session:
                session.last_used = time.time()
                return session
            session = self._existing_container(key, user_id, conversation_id)
            if session is None:
                session = self._new_container(key, user_id, conversation_id)
            self._sessions[key] = session
            return session

    def subscribe(self, user_id: int, conversation_id: int, queue: Any, loop: Any) -> None:
        with self._lock:
            self._listeners.setdefault((user_id, conversation_id), set()).add((loop, queue))

    def unsubscribe(self, user_id: int, conversation_id: int, queue: Any, loop: Any) -> None:
        with self._lock:
            listeners = self._listeners.get((user_id, conversation_id), set())
            listeners.discard((loop, queue))
            if not listeners:
                self._listeners.pop((user_id, conversation_id), None)

    def publish(self, user_id: int, conversation_id: int, event: dict[str, Any]) -> None:
        with self._lock:
            listeners = tuple(self._listeners.get((user_id, conversation_id), set()))
        for loop, queue in listeners:
            loop.call_soon_threadsafe(queue.put_nowait, event)

    @staticmethod
    def _bounded_data(data: dict[str, Any]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        total_size = 0
        for mime, value in data.items():
            if mime not in OUTPUT_MIMES:
                continue
            if mime == "image/png" and isinstance(value, str):
                if len(value) > (MAX_OUTPUT_SIZE * 4 // 3) + 8:
                    return {"text/plain": "[Output omitted because it exceeded the 1 MB display limit.]"}
                try:
                    total_size += len(base64.b64decode(value, validate=True))
                except ValueError:
                    continue
            elif isinstance(value, str):
                total_size += len(value.encode("utf-8"))
            else:
                total_size += len(json.dumps(value, ensure_ascii=False).encode("utf-8"))
            if total_size > MAX_OUTPUT_SIZE:
                return {"text/plain": "[Output omitted because it exceeded the 1 MB display limit.]"}
            result[mime] = value
        return result

    def execute(
        self,
        user_id: int,
        conversation_id: int,
        code: str,
        execution_id: str,
        source: str = "assistant",
        language: str = "python",
    ) -> dict[str, Any]:
        if language not in {"python", "r"}:
            raise ValueError("Execution language must be Python or R.")
        session = self.get_session(user_id, conversation_id)
        client = session.r_client if language == "r" else session.client
        if client is None:
            raise PythonRuntimeUnavailable("The persistent R kernel is not available.")
        outputs: list[dict[str, Any]] = []
        self.publish(user_id, conversation_id, {
            "type": "started", "execution_id": execution_id, "code": code,
            "source": source, "language": language,
        })
        status = "complete"
        error = ""
        captured_output_size = 0
        output_limit_reported = False
        with session.lock:
            session.last_used = time.time()
            session.active_language = language
            message_id = client.execute(code, allow_stdin=False, stop_on_error=False)
            deadline = time.monotonic() + 120
            while time.monotonic() < deadline:
                try:
                    message = client.get_iopub_msg(timeout=1)
                except Empty:
                    continue
                if message.get("parent_header", {}).get("msg_id") != message_id:
                    continue
                message_type = message.get("msg_type")
                content = message.get("content", {})
                output: dict[str, Any] | None = None
                if message_type == "stream":
                    stream_text = _limited_text(content.get("text", ""), MAX_OUTPUT_SIZE)
                    output = {
                        "output_type": "stream",
                        "name": content.get("name", "stdout"),
                        "text": stream_text,
                    }
                elif message_type in {"display_data", "execute_result"}:
                    output = {
                        "output_type": message_type,
                        "data": self._bounded_data(content.get("data", {})),
                        "metadata": content.get("metadata", {}),
                    }
                    if message_type == "execute_result":
                        output["execution_count"] = content.get("execution_count")
                elif message_type == "error":
                    status = "error"
                    traceback = [
                        _limited_text(str(line), 10_000)
                        for line in content.get("traceback", [])[:100]
                    ]
                    error = _limited_text("\n".join(traceback), MAX_OUTPUT_SIZE) or (
                        f"{content.get('ename', 'Error')}: "
                        f"{_limited_text(str(content.get('evalue', '')), 10_000)}"
                    )
                    output = {
                        "output_type": "error",
                        "ename": _limited_text(str(content.get("ename", "Error")), 10_000),
                        "evalue": _limited_text(str(content.get("evalue", "")), 10_000),
                        "traceback": traceback,
                    }
                if output:
                    output_size = len(json.dumps(output, ensure_ascii=False).encode("utf-8"))
                    if captured_output_size + output_size <= MAX_EXECUTION_OUTPUT_SIZE:
                        captured_output_size += output_size
                        outputs.append(output)
                        self.publish(user_id, conversation_id, {
                            "type": "output", "execution_id": execution_id, "output": output,
                            "language": language,
                        })
                    elif not output_limit_reported:
                        output_limit_reported = True
                        limited_output = {
                            "output_type": "stream",
                            "name": "stderr",
                            "text": "[Further output omitted after reaching the 2 MB execution output limit.]",
                        }
                        outputs.append(limited_output)
                        self.publish(user_id, conversation_id, {
                            "type": "output", "execution_id": execution_id, "output": limited_output,
                            "language": language,
                        })
                if message_type == "status" and content.get("execution_state") == "idle":
                    break
            else:
                status = "error"
                error = "Execution exceeded the 120 second time limit."
                try:
                    self._send_interrupt(client)
                except Exception as interrupt_error:
                    error += f" Interrupt request failed: {interrupt_error}"
                interrupt_deadline = time.monotonic() + 5
                interrupted = False
                while time.monotonic() < interrupt_deadline:
                    try:
                        message = client.get_iopub_msg(timeout=1)
                    except Empty:
                        continue
                    if (
                        message.get("parent_header", {}).get("msg_id") == message_id
                        and message.get("msg_type") == "status"
                        and message.get("content", {}).get("execution_state") == "idle"
                    ):
                        interrupted = True
                        break
                if not interrupted:
                    try:
                        self._restart_kernel_locked(session)
                        error += " The kernel did not stop after interruption and was restarted."
                    except PythonRuntimeUnavailable as restart_error:
                        error += f" Kernel restart failed: {restart_error}"
            self._touch_session(session)
        result = {
            "execution_id": execution_id,
            "code": code,
            "source": source,
            "language": language,
            "status": status,
            "outputs": outputs,
            "error": error,
        }
        self.publish(user_id, conversation_id, {"type": "complete", **result})
        return result

    @staticmethod
    def _terminal_path_allowed(path: str) -> bool:
        return any(
            path == root or path.startswith(f"{root}/")
            for root in ("/workspace", "/uploads", "/tmp")
        )

    def execute_terminal_command(
        self, user_id: int, conversation_id: int, command: str
    ) -> dict[str, Any]:
        if not isinstance(command, str) or not command.strip():
            raise ValueError("Enter a Linux command to run.")
        if len(command) > MAX_TERMINAL_COMMAND_LENGTH:
            raise ValueError("Terminal commands are limited to 4,000 characters.")
        if any(character in command for character in ("\x00", "\r", "\n")):
            raise ValueError("Enter one terminal command per line.")
        try:
            arguments = shlex.split(command)
        except ValueError as error:
            raise ValueError(f"Could not parse terminal command: {error}") from error
        if not arguments:
            raise ValueError("Enter a Linux command to run.")

        session = self.get_session(user_id, conversation_id)
        with session.lock:
            if arguments[0] == "cd":
                if len(arguments) > 2:
                    raise ValueError("Use cd with zero or one directory argument.")
                target = arguments[1] if len(arguments) == 2 else "/workspace"
                path = posixpath.normpath(
                    target if target.startswith("/") else posixpath.join(session.terminal_cwd, target)
                )
                if not self._terminal_path_allowed(path):
                    raise ValueError("The terminal can change directories only within /workspace, /uploads, or /tmp.")
                check = session.container.exec_run(
                    ["test", "-d", path],
                    user="10001:10001",
                    workdir=session.terminal_cwd,
                )
                if check.exit_code != 0:
                    raise ValueError(f"No such directory: {target}")
                session.terminal_cwd = path
                self._touch_session(session)
                return {
                    "stdout": f"{path}\n",
                    "stderr": "",
                    "exit_code": 0,
                    "timed_out": False,
                    "truncated": False,
                    "cwd": path,
                }

            encoded_command = base64.urlsafe_b64encode(command.encode("utf-8")).decode("ascii")
            result = session.container.exec_run(
                ["python", "/usr/local/bin/vesper-terminal-runner.py", encoded_command],
                user="10001:10001",
                workdir=session.terminal_cwd,
                demux=True,
            )
            stdout = result.output[0] if isinstance(result.output, tuple) else result.output
            if result.exit_code != 0 or not stdout:
                raise PythonRuntimeUnavailable("The Linux terminal command could not start.")
            try:
                output = json.loads(stdout.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as error:
                raise PythonRuntimeUnavailable("The Linux terminal returned an invalid response.") from error
            if not isinstance(output, dict):
                raise PythonRuntimeUnavailable("The Linux terminal returned an invalid response.")
            output["cwd"] = session.terminal_cwd
            self._touch_session(session)
            return output

    def read_workspace_file(
        self,
        user_id: int,
        conversation_id: int,
        requested_path: str,
        max_size: int = MAX_WORKSPACE_DOWNLOAD_SIZE,
    ) -> tuple[str, bytes]:
        if (
            not isinstance(requested_path, str)
            or not requested_path
            or len(requested_path) > 4_096
            or "\x00" in requested_path
        ):
            raise ValueError("Enter a valid workspace file path.")
        if (
            isinstance(max_size, bool)
            or not isinstance(max_size, int)
            or max_size < 1
            or max_size > MAX_WORKSPACE_DOWNLOAD_SIZE
        ):
            raise ValueError("Workspace file size limit is invalid.")

        session = self.get_session(user_id, conversation_id)
        with session.lock:
            path = posixpath.normpath(
                requested_path
                if requested_path.startswith("/")
                else posixpath.join(session.terminal_cwd, requested_path)
            )
            allowed_roots = ("/workspace", "/uploads", "/tmp")
            if not any(path.startswith(f"{root}/") for root in allowed_roots):
                raise ValueError("Downloads are limited to files under /workspace, /uploads, or /tmp.")

            read_script = """
import os
import stat
import sys

requested_path = sys.argv[1]
max_size = int(sys.argv[2])
max_size_mb = max(1, (max_size + 1024 * 1024 - 1) // (1024 * 1024))
roots = ("/workspace", "/uploads", "/tmp")
resolved_path = os.path.realpath(requested_path)
if not any(os.path.commonpath((root, resolved_path)) == root for root in roots):
    print("WORKSPACE_FILE_ERROR:File path resolves outside /workspace or /tmp.", file=sys.stderr)
    sys.exit(2)
try:
    descriptor = os.open(requested_path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
except OSError as error:
    print(f"WORKSPACE_FILE_ERROR:Could not open file: {error.strerror}.", file=sys.stderr)
    sys.exit(2)
try:
    info = os.fstat(descriptor)
    if not stat.S_ISREG(info.st_mode):
        print("WORKSPACE_FILE_ERROR:Choose a regular file, not a directory or special file.", file=sys.stderr)
        sys.exit(2)
    if info.st_size > max_size:
        print(f"WORKSPACE_FILE_TOO_LARGE:Files larger than {max_size_mb} MB cannot be read.", file=sys.stderr)
        sys.exit(2)
    with os.fdopen(descriptor, "rb", closefd=False) as file:
        content = file.read(max_size + 1)
    if len(content) > max_size:
        print(f"WORKSPACE_FILE_TOO_LARGE:File grew beyond the {max_size_mb} MB read limit.", file=sys.stderr)
        sys.exit(2)
    sys.stdout.buffer.write(content)
finally:
    os.close(descriptor)
"""
            result = session.container.exec_run(
                [
                    "python",
                    "-c",
                    read_script,
                    path,
                    str(max_size),
                ],
                user="10001:10001",
                workdir="/workspace",
                demux=True,
            )
            stdout = result.output[0] if isinstance(result.output, tuple) else result.output
            stderr = result.output[1] if isinstance(result.output, tuple) else b""
            if result.exit_code != 0:
                message = (stderr or b"").decode("utf-8", errors="replace").strip()
                if message.startswith("WORKSPACE_FILE_TOO_LARGE:"):
                    raise WorkspaceFileTooLarge(message.split(":", 1)[1])
                if message.startswith("WORKSPACE_FILE_ERROR:"):
                    raise ValueError(message.split(":", 1)[1])
                raise PythonRuntimeUnavailable("The workspace file could not be read.")
            content = stdout or b""
            if len(content) > max_size:
                raise PythonRuntimeUnavailable("The workspace file exceeded the download size limit.")
            self._touch_session(session)
            return posixpath.basename(path), content

    def interrupt(self, user_id: int, conversation_id: int) -> None:
        key = self._session_key(user_id, conversation_id)
        with self._lock:
            session = self._sessions.get(key)
            if session is None:
                self._docker_client()
                session = self._existing_container(key, user_id, conversation_id)
                if session is not None:
                    self._sessions[key] = session
        if session is None:
            raise PythonRuntimeUnavailable("There is no active Python kernel to interrupt.")
        client = session.r_client if session.active_language == "r" else session.client
        if client is None:
            raise PythonRuntimeUnavailable("The persistent R kernel is not available.")
        message = client.session.msg("interrupt_request")
        client.control_channel.send(message)

    def restart(self, user_id: int, conversation_id: int) -> None:
        session = self.get_session(user_id, conversation_id)
        with session.lock:
            self._restart_kernel_locked(session)

    @staticmethod
    def _send_interrupt(client: BlockingKernelClient) -> None:
        message = client.session.msg("interrupt_request")
        client.control_channel.send(message)

    def _restart_kernel_locked(self, session: KernelSession) -> None:
        session.client.stop_channels()
        if session.r_client is not None:
            session.r_client.stop_channels()
        try:
            session.container.restart(timeout=10)
            container_ip = self._container_ip(session.container, session.key)
            session.client = self._connect_kernel(session.connection_info, container_ip)
            if session.r_connection_info is not None:
                session.r_client = self._connect_kernel(session.r_connection_info, container_ip)
            session.last_used = time.time()
            self._touch_session(session)
        except Exception as error:
            raise PythonRuntimeUnavailable(f"Could not restart the Python kernel: {error}") from error

    def remove_conversation(self, user_id: int, conversation_id: int) -> None:
        if self._docker is None:
            try:
                self._docker_client()
            except PythonRuntimeUnavailable:
                return
        self.remove_conversation_by_key(self._session_key(user_id, conversation_id))

    def cleanup_idle(self) -> None:
        cutoff = time.time() - settings.python_session_idle_minutes * 60
        docker = self._docker
        if docker is None:
            try:
                docker = self._docker_client()
            except PythonRuntimeUnavailable:
                return
        containers = docker.containers.list(
            all=True, filters={"label": "vesper.managed=python-kernel"}
        )
        for container in containers:
            key = container.labels.get("vesper.session")
            if not key:
                continue
            with self._lock:
                session = self._sessions.get(key)
            last_used = session.last_used if session else self._last_used(container)
            if last_used < cutoff:
                self.remove_conversation_by_key(key)

    @staticmethod
    def _last_used(container: Any) -> float:
        if container.status == "running":
            result = container.exec_run(["cat", "/tmp/.vesper-last-used"], user="10001:10001")
            if result.exit_code == 0:
                try:
                    return float(result.output.decode("ascii"))
                except ValueError:
                    pass
        created = container.attrs.get("Created", "")
        try:
            return datetime.fromisoformat(created.replace("Z", "+00:00")).timestamp()
        except ValueError:
            return time.time()

    @staticmethod
    def _touch_session(session: KernelSession) -> None:
        session.last_used = time.time()
        result = session.container.exec_run(
            ["python", "-c", "import pathlib,sys; pathlib.Path('/tmp/.vesper-last-used').write_text(sys.argv[1])", str(session.last_used)],
            user="10001:10001",
        )
        if result.exit_code != 0:
            raise PythonRuntimeUnavailable("Could not update Python session activity.")

    def remove_conversation_by_key(self, key: str) -> None:
        with self._lock:
            session = self._sessions.pop(key, None)
            if session:
                session.client.stop_channels()
                if session.r_client is not None:
                    session.r_client.stop_channels()
                session.container.remove(force=True)
            elif self._docker is not None:
                containers = self._docker_client().containers.list(
                    all=True, filters={"label": f"vesper.session={key}"}
                )
                for container in containers:
                    container.remove(force=True)
        self._remove_volume(key)
        self._remove_network(key)
        self._remove_internet_network(key)

    def remove_conversation_for_user_action(self, user_id: int, conversation_id: int) -> None:
        if self._docker is None:
            self._docker_client()
        self.remove_conversation(user_id, conversation_id)

    def _remove_volume(self, key: str) -> None:
        if self._docker is None:
            return
        for volume in self._docker.volumes.list(
            filters={"label": [f"vesper.session={key}", "vesper.managed=python-kernel"]}
        ):
            volume.remove(force=True)

    def _remove_network(self, key: str) -> None:
        network = self._networks.pop(key, None)
        if network is None and self._docker is not None:
            networks = self._docker.networks.list(names=[f"vesper-python-{key}"])
            network = networks[0] if networks else None
        if network is not None:
            backend_name = settings.python_kernel_backend_container
            if backend_name:
                backend = self._docker.containers.get(backend_name)
                network.reload()
                if backend.id in network.attrs.get("Containers", {}):
                    network.disconnect(backend, force=True)
            network.remove()

    def _remove_internet_network(self, key: str) -> None:
        network = self._internet_networks.pop(key, None)
        if network is None and self._docker is not None:
            networks = self._docker.networks.list(
                names=[self._internet_network_name(key)]
            )
            network = networks[0] if networks else None
        if network is not None:
            network.remove()

    def _create_upload_helper(self, volume: Any) -> Any:
        helper = self._docker_client().containers.create(
            settings.python_kernel_image,
            command=["python", "-c", "import time; time.sleep(120)"],
            volumes={volume.name: {"bind": "/uploads", "mode": "rw"}},
            user="10001:10001",
            network_disabled=True,
            read_only=True,
            tmpfs={"/tmp": "rw,noexec,nosuid,size=16m"},
            cap_drop=["ALL"],
            security_opt=["no-new-privileges:true"],
            mem_limit="128m",
            pids_limit=16,
        )
        try:
            helper.start()
        except Exception:
            helper.remove(force=True)
            raise
        return helper

    def upload_file(
        self, user_id: int, conversation_id: int, filename: str, data: bytes
    ) -> str:
        session = self.get_session(user_id, conversation_id)
        safe_name = filename.replace("\\", "/").rsplit("/", 1)[-1]
        safe_name = "".join(character for character in safe_name if character.isprintable()).strip(" .")
        if not safe_name or safe_name in {".", ".."} or len(safe_name) > 200:
            raise ValueError("Filename must be between 1 and 200 characters")
        helper = self._create_upload_helper(session.upload_volume)
        try:
            listing = helper.exec_run(
                ["python", "-c", "import pathlib; print(sum(p.stat().st_size for p in pathlib.Path('/uploads').iterdir() if p.is_file()))"],
                user="10001:10001",
            )
            if listing.exit_code != 0:
                raise PythonRuntimeUnavailable("Could not determine current Python upload storage usage.")
            try:
                current_size = int(listing.output.decode("ascii").strip())
            except ValueError as error:
                raise PythonRuntimeUnavailable("Could not determine current Python upload storage usage.") from error
            if current_size + len(data) > MAX_SESSION_UPLOAD_SIZE:
                raise ValueError("Python session uploads are limited to 128 MB total")
            stored_name = f"{secrets.token_hex(8)}-{safe_name}"
            archive = BytesIO()
            with tarfile.open(fileobj=archive, mode="w") as tar:
                entry = tarfile.TarInfo(stored_name)
                entry.size = len(data)
                entry.mode = 0o644
                tar.addfile(entry, BytesIO(data))
            if not helper.put_archive("/uploads", archive.getvalue()):
                raise PythonRuntimeUnavailable("Docker could not transfer the uploaded file into the kernel.")
        finally:
            helper.remove(force=True)
        self._touch_session(session)
        return f"/uploads/{stored_name}"


python_kernel_manager = PythonKernelManager()
