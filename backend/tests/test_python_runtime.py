import base64
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import docker

from app.core.config import settings
from app.core.python_runtime import (
    KernelSession,
    PythonKernelManager,
    PythonRuntimeUnavailable,
)


class FakeKernelClient:
    def __init__(self, messages):
        self.messages = iter(messages)

    def execute(self, code, **_kwargs):
        self.code = code
        return "request-id"

    def get_iopub_msg(self, timeout):
        return next(self.messages)


def kernel_message(message_type, content):
    return {
        "parent_header": {"msg_id": "request-id"},
        "msg_type": message_type,
        "content": content,
    }


class PythonRuntimeTests(unittest.TestCase):
    def test_containerized_backend_joins_each_private_kernel_network(self):
        class FakeNetwork:
            id = "kernel-network"

            def __init__(self):
                self.attrs = {"Containers": {}}
                self.connect_count = 0

            def reload(self):
                pass

            def connect(self, container):
                self.connect_count += 1
                self.attrs["Containers"][container.id] = {}

        class FakeNetworks:
            def __init__(self):
                self.network = FakeNetwork()

            def list(self, names):
                return []

            def create(self, name, driver, internal):
                return self.network

        backend = SimpleNamespace(id="backend-container")
        client = SimpleNamespace(
            networks=FakeNetworks(),
            containers=SimpleNamespace(get=lambda name: backend),
        )
        manager = PythonKernelManager()
        key = manager._session_key(1, 2)

        with patch.object(settings, "python_kernel_backend_container", "vesper-backend"):
            network = manager._get_network(client, key)
            manager._get_network(client, key)

        self.assertIn(backend.id, network.attrs["Containers"])
        self.assertEqual(network.connect_count, 1)

    def test_session_keys_are_scoped_to_user_and_conversation(self):
        key = PythonKernelManager._session_key(1, 2)

        self.assertEqual(key, PythonKernelManager._session_key(1, 2))
        self.assertNotEqual(key, PythonKernelManager._session_key(2, 2))
        self.assertNotEqual(key, PythonKernelManager._session_key(1, 3))

    def test_execution_fails_closed_when_docker_is_unavailable(self):
        manager = PythonKernelManager()
        with patch.object(docker, "from_env", side_effect=OSError("Docker is stopped")):
            with self.assertRaisesRegex(PythonRuntimeUnavailable, "requires a running Docker Engine"):
                manager.get_session(3, 5)

    def test_removing_persisted_session_reconnects_to_docker(self):
        manager = PythonKernelManager()
        client = object()

        def reconnect():
            manager._docker = client
            return client

        key = manager._session_key(3, 5)
        with (
            patch.object(manager, "_docker_client", side_effect=reconnect) as docker_client,
            patch.object(manager, "remove_conversation_by_key") as remove_by_key,
        ):
            manager.remove_conversation(3, 5)

        docker_client.assert_called_once_with()
        remove_by_key.assert_called_once_with(key)

    def test_output_mimes_are_filtered_and_bounded(self):
        png = base64.b64encode(b"png-data").decode("ascii")
        rendered = PythonKernelManager._bounded_data({
            "image/png": png,
            "application/vnd.plotly.v1+json": {"data": []},
            "text/javascript": "alert(1)",
        })

        self.assertEqual(rendered["image/png"], png)
        self.assertIn("application/vnd.plotly.v1+json", rendered)
        self.assertNotIn("text/javascript", rendered)

        oversized = PythonKernelManager._bounded_data({"text/html": "x" * 1_000_001})
        self.assertIn("1 MB display limit", oversized["text/plain"])

    def test_execute_collects_stream_and_rich_outputs(self):
        messages = [
            kernel_message("stream", {"name": "stdout", "text": "hello\n"}),
            kernel_message("display_data", {"data": {
                "image/png": base64.b64encode(b"png").decode("ascii"),
                "text/plain": "plot",
            }, "metadata": {}}),
            kernel_message("status", {"execution_state": "idle"}),
        ]
        client = FakeKernelClient(messages)
        manager = PythonKernelManager()
        key = manager._session_key(7, 42)
        manager._sessions[key] = KernelSession(
            key, 7, 42, object(), object(), client, {}
        )

        with patch.object(manager, "_touch_session"):
            result = manager.execute(7, 42, "print('hello')", "execution-id")

        self.assertEqual(result["status"], "complete")
        self.assertEqual(result["outputs"][0]["text"], "hello\n")
        self.assertEqual(result["outputs"][1]["data"]["image/png"], base64.b64encode(b"png").decode("ascii"))

    def test_execute_preserves_tracebacks_and_marks_errors(self):
        messages = [
            kernel_message("error", {
                "ename": "ZeroDivisionError",
                "evalue": "division by zero",
                "traceback": ["ZeroDivisionError: division by zero"],
            }),
            kernel_message("status", {"execution_state": "idle"}),
        ]
        client = FakeKernelClient(messages)
        manager = PythonKernelManager()
        key = manager._session_key(7, 43)
        manager._sessions[key] = KernelSession(
            key, 7, 43, object(), object(), client, {}
        )

        with patch.object(manager, "_touch_session"):
            result = manager.execute(7, 43, "1 / 0", "execution-error")

        self.assertEqual(result["status"], "error")
        self.assertIn("ZeroDivisionError", result["error"])
        self.assertEqual(result["outputs"][0]["traceback"], ["ZeroDivisionError: division by zero"])


if __name__ == "__main__":
    unittest.main()
