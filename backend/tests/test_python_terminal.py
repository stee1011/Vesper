import base64
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app.core.python_runtime import (
    KernelSession,
    PythonKernelManager,
    WorkspaceFileTooLarge,
)


class FakeTerminalContainer:
    def __init__(self):
        self.calls = []

    def exec_run(self, command, **options):
        self.calls.append((command, options))
        if command[0] == "test":
            return SimpleNamespace(exit_code=0, output=b"")
        return SimpleNamespace(
            exit_code=0,
            output=(
                json.dumps({
                    "stdout": "hello\n",
                    "stderr": "",
                    "exit_code": 0,
                    "timed_out": False,
                    "truncated": False,
                }).encode(),
                None,
            ),
        )


class FakeWorkspaceFileContainer:
    def __init__(self, exit_code=0, stdout=b"file contents", stderr=None):
        self.exit_code = exit_code
        self.stdout = stdout
        self.stderr = stderr
        self.calls = []

    def exec_run(self, command, **options):
        self.calls.append((command, options))
        return SimpleNamespace(
            exit_code=self.exit_code,
            output=(self.stdout, self.stderr),
        )


class PythonTerminalTests(unittest.TestCase):
    def setUp(self):
        self.manager = PythonKernelManager()
        self.container = FakeTerminalContainer()
        self.session = KernelSession(
            "session-key", 1, 2, self.container, object(), object(), {}
        )

    def test_runs_command_as_unprivileged_user_in_workspace(self):
        with (
            patch.object(self.manager, "get_session", return_value=self.session),
            patch.object(self.manager, "_touch_session"),
        ):
            result = self.manager.execute_terminal_command(1, 2, "printf hello")

        command, options = self.container.calls[0]
        self.assertEqual(command[:2], ["python", "/usr/local/bin/vesper-terminal-runner.py"])
        self.assertEqual(
            base64.urlsafe_b64decode(command[2]).decode("utf-8"), "printf hello"
        )
        self.assertEqual(options["user"], "10001:10001")
        self.assertEqual(options["workdir"], "/workspace")
        self.assertEqual(result["stdout"], "hello\n")

    def test_rejects_multiline_or_oversized_commands(self):
        with patch.object(self.manager, "get_session") as get_session:
            with self.assertRaisesRegex(ValueError, "one terminal command per line"):
                self.manager.execute_terminal_command(1, 2, "pwd\nwhoami")
            with self.assertRaisesRegex(ValueError, "4,000 characters"):
                self.manager.execute_terminal_command(1, 2, "x" * 4001)

        get_session.assert_not_called()

    def test_restricts_directory_changes_to_workspace_mounts(self):
        with (
            patch.object(self.manager, "get_session", return_value=self.session),
            patch.object(self.manager, "_touch_session"),
        ):
            with self.assertRaisesRegex(ValueError, "only within /workspace"):
                self.manager.execute_terminal_command(1, 2, "cd /etc")

            result = self.manager.execute_terminal_command(1, 2, "cd /uploads")

        self.assertEqual(result["cwd"], "/uploads")
        self.assertEqual(self.session.terminal_cwd, "/uploads")

    def test_reads_workspace_files_as_unprivileged_user(self):
        container = FakeWorkspaceFileContainer()
        self.session.container = container
        with (
            patch.object(self.manager, "get_session", return_value=self.session),
            patch.object(self.manager, "_touch_session"),
        ):
            filename, content = self.manager.read_workspace_file(
                1, 2, "results/report.csv"
            )

        command, options = container.calls[0]
        self.assertEqual(filename, "report.csv")
        self.assertEqual(content, b"file contents")
        self.assertEqual(command[0:2], ["python", "-c"])
        self.assertEqual(command[-2], "/workspace/results/report.csv")
        self.assertEqual(options["user"], "10001:10001")
        self.assertTrue(options["demux"])

    def test_rejects_download_paths_outside_scratch_mounts(self):
        container = FakeWorkspaceFileContainer()
        self.session.container = container
        with (
            patch.object(self.manager, "get_session", return_value=self.session),
            self.assertRaisesRegex(ValueError, "limited to files under /workspace, /uploads, or /tmp"),
        ):
            self.manager.read_workspace_file(1, 2, "../../../etc/passwd")

        self.assertEqual(container.calls, [])

    def test_reads_persisted_browser_downloads_from_upload_storage(self):
        container = FakeWorkspaceFileContainer()
        self.session.container = container
        with (
            patch.object(self.manager, "get_session", return_value=self.session),
            patch.object(self.manager, "_touch_session"),
        ):
            filename, content = self.manager.read_workspace_file(
                1, 2, "/uploads/ab12-dataset.csv"
            )

        self.assertEqual(filename, "ab12-dataset.csv")
        self.assertEqual(content, b"file contents")
        self.assertEqual(container.calls[0][0][-2], "/uploads/ab12-dataset.csv")

    def test_reports_oversized_workspace_files(self):
        container = FakeWorkspaceFileContainer(
            exit_code=2,
            stdout=b"",
            stderr=b"WORKSPACE_FILE_TOO_LARGE:Files larger than 128 MB cannot be downloaded.",
        )
        self.session.container = container
        with (
            patch.object(self.manager, "get_session", return_value=self.session),
            self.assertRaisesRegex(WorkspaceFileTooLarge, "128 MB"),
        ):
            self.manager.read_workspace_file(1, 2, "/workspace/large.bin")


if __name__ == "__main__":
    unittest.main()
