"""Run with python3 -B -m unittest scripts/test_chat_patch.py from the lab root."""

import os
from pathlib import Path
from runpy import run_path
from tempfile import TemporaryDirectory
import unittest
from unittest import mock


WorkspaceManager = run_path(str(Path(__file__).with_name("chat-client.py")))["WorkspaceManager"]

EDIT = """--- settings.py
+++ settings.py
@@ -2 +2 @@
-limit = 3
+limit = 6
"""


class PatchTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "workspace"
        self.workspace = WorkspaceManager(self.root)
        self.settings = self.root / "settings.py"
        self.original = "# defaults\nlimit = 3\n"
        self.settings.write_text(self.original)

    def test_preview_and_apply_multiple_files_and_shifted_hunks(self):
        self.settings.write_text(self.original + "\n# timeouts\nwait = 2\n")
        obsolete = self.root / "old.txt"
        obsolete.write_text("remove me\n")
        patch = """diff --git a/settings.py b/settings.py
--- a/settings.py
+++ b/settings.py
@@ -1,2 +1,3 @@
 # defaults
-limit = 3
+limit = 6
+verbose = False
@@ -5 +6 @@
-wait = 2
+wait = 5
--- /dev/null
+++ b/docs/start.txt
@@ -0,0 +1,2 @@
+café
+second line
--- a/old.txt
+++ /dev/null
@@ -1 +0,0 @@
-remove me
"""
        preview = self.workspace.apply_patch(patch, preview=True)
        self.assertCountEqual(preview["paths"], ["settings.py", "docs/start.txt", "old.txt"])
        self.assertTrue(preview["revision"])
        self.assertTrue(preview["summary"])
        for change in ("+verbose = False", "+wait = 5", "+café", "-remove me"):
            self.assertIn(change, preview["diff"])
        self.assertEqual(self.settings.read_text(), self.original + "\n# timeouts\nwait = 2\n")
        self.assertFalse((self.root / "docs").exists())
        self.assertEqual(obsolete.read_text(), "remove me\n")

        result = self.workspace.apply_patch(patch, revision=preview["revision"])
        self.assertEqual(result["diff"], preview["diff"])
        self.assertCountEqual(result["paths"], preview["paths"])
        self.assertEqual(result["deleted"], ["old.txt"])
        self.assertEqual(result["revision"], preview["revision"])
        self.assertEqual(self.settings.read_text(), "# defaults\nlimit = 6\nverbose = False\n\n# timeouts\nwait = 5\n")
        self.assertEqual((self.root / "docs/start.txt").read_text(), "café\nsecond line\n")
        self.assertFalse(obsolete.exists())

    def test_plain_headers_and_no_approval_required(self):
        self.workspace.apply_patch(EDIT)
        self.assertEqual(self.settings.read_text(), "# defaults\nlimit = 6\n")

    def test_preserves_line_endings_missing_final_newline_and_mode(self):
        self.settings.write_bytes(b"# defaults\r\nlimit = 3")
        self.settings.chmod(0o755)
        marker = "\\ No newline at end of file\n"
        patch = EDIT.replace("+limit = 6\n", marker + "+limit = 6\n" + marker)
        self.workspace.apply_patch(patch)
        self.assertEqual(self.settings.read_bytes(), b"# defaults\r\nlimit = 6")
        self.assertEqual(self.settings.stat().st_mode & 0o777, 0o755)

    def test_failed_later_file_leaves_all_files_unchanged(self):
        other = self.root / "other.py"
        other.write_text("original\n")
        bad = EDIT + "--- a/other.py\n+++ b/other.py\n@@ -1 +1 @@\n-wrong\n+updated\n"
        with self.assertRaises((ValueError, OSError)):
            self.workspace.apply_patch(bad)
        self.assertEqual(self.settings.read_text(), self.original)
        self.assertEqual(other.read_text(), "original\n")

    def test_failed_write_restores_earlier_changes_and_cleans_new_directories(self):
        patch = EDIT + (
            "--- /dev/null\n+++ b/nested/new.txt\n@@ -0,0 +1 @@\n+created\n"
            "--- /dev/null\n+++ b/fail.txt\n@@ -0,0 +1 @@\n+fail\n"
        )
        replace = os.replace

        def fail_last_write(src, dst):
            if Path(dst).name == "fail.txt":
                raise OSError("simulated write failure")
            return replace(src, dst)

        with mock.patch("os.replace", side_effect=fail_last_write), self.assertRaises(OSError):
            self.workspace.apply_patch(patch)
        self.assertEqual(self.settings.read_text(), self.original)
        self.assertEqual(list(self.root.iterdir()), [self.settings])

    def test_approval_rejects_unrelated_change_in_same_file(self):
        revision = self.workspace.apply_patch(EDIT, preview=True)["revision"]
        # The hunk still matches, but the preview covered a different file.
        changed = "# local change\nlimit = 3\n"
        self.settings.write_text(changed)
        with self.assertRaises(ValueError):
            self.workspace.apply_patch(EDIT, revision=revision)
        self.assertEqual(self.settings.read_text(), changed)

    def test_approval_is_bound_to_patch_and_workspace(self):
        revision = self.workspace.apply_patch(EDIT, preview=True)["revision"]
        with self.assertRaises(ValueError):
            self.workspace.apply_patch(EDIT.replace("= 6", "= 8"), revision=revision)
        other = self.root.parent / "other"
        self.workspace.set_workspace(str(other))
        (other / "settings.py").write_text(self.original)
        with self.assertRaises(ValueError):
            self.workspace.apply_patch(EDIT, revision=revision)
        self.assertEqual(self.settings.read_text(), self.original)
        self.assertEqual((other / "settings.py").read_text(), self.original)

    def test_rejects_invalid_hunks_renames_and_binary_files(self):
        binary = self.root / "data.bin"
        binary.write_bytes(b"\x00\xff\nlimit = 3\n")
        for patch in (
            "",
            EDIT.replace("-2 +2", "-2,2 +2"),
            EDIT.replace("-2 +2", "-1 +1"),
            EDIT + EDIT,
            EDIT.replace("+++ settings.py", "+++ renamed.py"),
            EDIT.replace("settings.py", "data.bin"),
            "--- /dev/null\n+++ b/settings.py\n@@ -0,0 +1 @@\n+overwrite\n",
            "--- a/settings.py\n+++ /dev/null\n@@ -2 +1,0 @@\n-limit = 3\n",
        ):
            with self.subTest(patch=patch), self.assertRaises((ValueError, OSError)):
                self.workspace.apply_patch(patch)
        self.assertEqual(self.settings.read_text(), self.original)
        self.assertEqual(binary.read_bytes(), b"\x00\xff\nlimit = 3\n")
        self.assertFalse((self.root / "renamed.py").exists())

    def test_rejects_private_paths_and_workspace_escapes(self):
        (self.root / "escape").symlink_to(self.root.parent, target_is_directory=True)
        for path in (".git/config", ".chat/threads/x", ".mcp.json", "../outside", "escape/outside"):
            patch = f"--- /dev/null\n+++ b/{path}\n@@ -0,0 +1 @@\n+unexpected\n"
            for preview in (True, False):
                with self.subTest(path=path, preview=preview), self.assertRaises(ValueError):
                    self.workspace.apply_patch(patch, preview=preview)
            self.assertFalse((self.root / path).exists())

    def test_cli_auto_allow_flag(self):
        parse_args = run_path(str(Path(__file__).with_name("chat-client.py")))["parse_args"]
        self.assertFalse(parse_args([]).auto_allow)
        self.assertTrue(parse_args(["--auto-allow"]).auto_allow)


if __name__ == "__main__":
    unittest.main()
