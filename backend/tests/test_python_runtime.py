import base64
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import docker

from app.core.config import settings
from app.core.python_runtime import (
    KernelSession,
    MAX_SESSION_UPLOAD_SIZE,
    MAX_WORKSPACE_DOWNLOAD_SIZE,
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
    def test_browser_and_kernel_file_caps_are_128_mib(self):
        from app.api.python_routes import MAX_UPLOAD_SIZE

        self.assertEqual(MAX_UPLOAD_SIZE, 128 * 1024 * 1024)
        self.assertEqual(MAX_SESSION_UPLOAD_SIZE, 128 * 1024 * 1024)
        self.assertEqual(MAX_WORKSPACE_DOWNLOAD_SIZE, 128 * 1024 * 1024)

    def test_workspace_file_reader_accepts_a_smaller_preview_limit(self):
        manager = PythonKernelManager()
        container = SimpleNamespace(
            exec_run=Mock(return_value=SimpleNamespace(
                exit_code=0,
                output=(b"<html></html>", b""),
            ))
        )
        session = KernelSession(
            key="preview",
            user_id=1,
            conversation_id=2,
            container=container,
            upload_volume=None,
            client=None,
            connection_info={},
            lock=threading.Lock(),
        )

        with (
            patch.object(manager, "get_session", return_value=session),
            patch.object(manager, "_touch_session"),
        ):
            filename, content = manager.read_workspace_file(
                1, 2, "/workspace/preview.html", max_size=8 * 1024 * 1024
            )

        self.assertEqual(filename, "preview.html")
        self.assertEqual(content, b"<html></html>")
        self.assertEqual(
            container.exec_run.call_args.args[0][-1],
            str(8 * 1024 * 1024),
        )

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

    def test_internet_access_toggle_attaches_and_removes_session_network(self):
        manager = PythonKernelManager()
        key = manager._session_key(1, 2)

        class FakeContainer:
            id = "kernel-container"

            def __init__(self):
                self.attrs = {"NetworkSettings": {"Networks": {}}}

            def reload(self):
                pass

        class FakeNetwork:
            def __init__(self, name):
                self.name = name
                self.attrs = {"Containers": {}}
                self.removed = False

            def reload(self):
                pass

            def connect(self, container):
                self.attrs["Containers"][container.id] = {}
                container.attrs["NetworkSettings"]["Networks"][self.name] = {}

            def disconnect(self, container, force):
                del self.attrs["Containers"][container.id]
                del container.attrs["NetworkSettings"]["Networks"][self.name]

            def remove(self):
                self.removed = True

        class FakeNetworks:
            def __init__(self):
                self.network = None
                self.create_options = None

            def list(self, names):
                return [self.network] if self.network and not self.network.removed and self.network.name in names else []

            def create(self, name, **options):
                self.create_options = options
                self.network = FakeNetwork(name)
                return self.network

        container = FakeContainer()
        session = KernelSession(key, 1, 2, container, object(), object(), {})
        networks = FakeNetworks()
        manager._docker = SimpleNamespace(networks=networks)
        manager._sessions[key] = session

        with (
            patch.object(manager, "get_session", return_value=session),
            patch.object(manager, "_touch_session"),
        ):
            self.assertFalse(manager.internet_access_enabled(1, 2))
            self.assertTrue(manager.set_internet_access(1, 2, True))
            self.assertTrue(manager.internet_access_enabled(1, 2))
            self.assertFalse(manager.set_internet_access(1, 2, False))
            self.assertFalse(manager.internet_access_enabled(1, 2))

        self.assertEqual(networks.create_options["driver"], "bridge")
        self.assertFalse(networks.create_options["internal"])
        self.assertTrue(networks.network.removed)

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

    def test_execute_runs_r_code_in_its_persistent_kernel_and_tags_events(self):
        client = FakeKernelClient([
            kernel_message("stream", {"name": "stdout", "text": "[1] 42\n"}),
            kernel_message("status", {"execution_state": "idle"}),
        ])
        manager = PythonKernelManager()
        key = manager._session_key(7, 44)
        manager._sessions[key] = KernelSession(
            key, 7, 44, object(), object(), object(), {},
            r_client=client,
            r_connection_info={},
        )
        events = []

        with (
            patch.object(manager, "_touch_session"),
            patch.object(manager, "publish", side_effect=lambda *args: events.append(args[-1])),
        ):
            result = manager.execute(7, 44, "answer <- 42; print(answer)", "r-execution", language="r")

        self.assertEqual(client.code, "answer <- 42; print(answer)")
        self.assertEqual(result["language"], "r")
        self.assertEqual(result["status"], "complete")
        self.assertTrue(all(event.get("language") == "r" for event in events))

    def test_interrupt_targets_the_active_r_kernel(self):
        client = SimpleNamespace(
            session=SimpleNamespace(msg=lambda message_type: {"msg_type": message_type}),
            control_channel=SimpleNamespace(send=Mock()),
        )
        manager = PythonKernelManager()
        key = manager._session_key(7, 45)
        manager._sessions[key] = KernelSession(
            key, 7, 45, object(), object(), object(), {},
            r_client=client,
            active_language="r",
        )

        manager.interrupt(7, 45)

        client.control_channel.send.assert_called_once_with({"msg_type": "interrupt_request"})

    def test_restart_reconnects_both_kernels(self):
        python_client = SimpleNamespace(stop_channels=Mock())
        r_client = SimpleNamespace(stop_channels=Mock())
        new_python_client, new_r_client = object(), object()
        container = SimpleNamespace(restart=Mock())
        manager = PythonKernelManager()
        key = manager._session_key(7, 46)
        session = KernelSession(
            key, 7, 46, container, object(), python_client, {"python": 1},
            r_client=r_client,
            r_connection_info={"r": 1},
        )

        with (
            patch.object(manager, "_container_ip", return_value="172.18.0.2"),
            patch.object(
                manager,
                "_connect_kernel",
                side_effect=[new_python_client, new_r_client],
            ) as connect_kernel,
            patch.object(manager, "_touch_session"),
        ):
            manager._restart_kernel_locked(session)

        container.restart.assert_called_once_with(timeout=10)
        self.assertEqual(session.client, new_python_client)
        self.assertEqual(session.r_client, new_r_client)
        self.assertEqual(connect_kernel.call_count, 2)

    def test_cleanup_stops_both_kernel_clients(self):
        python_client = SimpleNamespace(stop_channels=Mock())
        r_client = SimpleNamespace(stop_channels=Mock())
        container = SimpleNamespace(remove=Mock())
        manager = PythonKernelManager()
        key = manager._session_key(7, 47)
        manager._sessions[key] = KernelSession(
            key, 7, 47, container, object(), python_client, {},
            r_client=r_client,
        )

        manager.remove_conversation_by_key(key)

        python_client.stop_channels.assert_called_once_with()
        r_client.stop_channels.assert_called_once_with()
        container.remove.assert_called_once_with(force=True)


if __name__ == "__main__":
    unittest.main()
