# encoding:utf-8
"""The ls tool must refuse ~/.cow subdirectories, symlinks, and device dirs."""
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from agent.tools.ls.ls import Ls

_DENIED = "Access denied"


class TestLsCredentialGuard(unittest.TestCase):
    _HOME_VARS = ("HOME", "USERPROFILE", "COW_DATA_DIR")

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self._saved_env = {name: os.environ.get(name) for name in self._HOME_VARS}
        os.environ["HOME"] = self.tmp
        os.environ["USERPROFILE"] = self.tmp
        os.environ.pop("COW_DATA_DIR", None)

        self.cow_dir = os.path.join(self.tmp, ".cow")
        self.cow_device_dir = os.path.join(self.cow_dir, "device", "instance-a")
        os.makedirs(self.cow_device_dir)
        with open(os.path.join(self.cow_dir, ".env"), "w", encoding="utf-8") as f:
            f.write("OPENAI_API_KEY=sk-test\n")
        with open(os.path.join(self.cow_device_dir, "session.key"), "w", encoding="utf-8") as f:
            f.write("secret-session-key\n")

        self.workspace = os.path.join(self.tmp, "workspace")
        os.makedirs(self.workspace)
        with open(os.path.join(self.workspace, "hello.txt"), "w", encoding="utf-8") as f:
            f.write("hi\n")

        self.sibling = os.path.join(self.tmp, ".cow-notes")
        os.makedirs(self.sibling)
        with open(os.path.join(self.sibling, "note.txt"), "w", encoding="utf-8") as f:
            f.write("ok\n")

    def tearDown(self):
        for name, value in self._saved_env.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _run(self, path):
        return Ls({"cwd": self.workspace}).execute({"path": path})

    def test_cow_root_is_denied(self):
        result = self._run(self.cow_dir)
        self.assertEqual(result.status, "error")
        self.assertIn(_DENIED, str(result.result))

    def test_cow_subdirectory_is_denied(self):
        result = self._run(self.cow_device_dir)
        self.assertEqual(result.status, "error")
        self.assertIn(_DENIED, str(result.result))

    def test_symlink_to_cow_root_is_denied(self):
        link = os.path.join(self.workspace, "cow-link")
        try:
            os.symlink(self.cow_dir, link)
        except OSError:
            self.skipTest("symlinks are not permitted on this platform")
        result = self._run("cow-link")
        self.assertEqual(result.status, "error")
        self.assertIn(_DENIED, str(result.result))

    def test_symlink_to_cow_subdirectory_is_denied(self):
        link = os.path.join(self.workspace, "device-link")
        try:
            os.symlink(self.cow_device_dir, link)
        except OSError:
            self.skipTest("symlinks are not permitted on this platform")
        result = self._run("device-link")
        self.assertEqual(result.status, "error")
        self.assertIn(_DENIED, str(result.result))

    def test_custom_data_dir_device_directory_is_denied(self):
        custom_data = os.path.join(self.tmp, "custom-data")
        custom_device = os.path.join(custom_data, "device", "inst")
        os.makedirs(custom_device)
        os.environ["COW_DATA_DIR"] = custom_data
        result = self._run(custom_device)
        self.assertEqual(result.status, "error")
        self.assertIn(_DENIED, str(result.result))

    def test_workspace_and_sibling_prefix_dirs_remain_allowed(self):
        ws_result = self._run(".")
        self.assertEqual(ws_result.status, "success")
        self.assertIn("hello.txt", ws_result.result["output"])

        sib_result = self._run(self.sibling)
        self.assertEqual(sib_result.status, "success")
        self.assertIn("note.txt", sib_result.result["output"])


if __name__ == "__main__":
    unittest.main()
