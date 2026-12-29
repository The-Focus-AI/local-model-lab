#!/usr/bin/env python3
"""Local Model Lab Chat server, workspace/file tool backend, and streaming proxy.

Serves scripts/chat-harness.html over http://127.0.0.1:<port>/, auto-discovers
running local LLM servers (llama.cpp, MLX, vLLM, Ollama, SGLang, LM Studio),
proxies requests same-origin with unbuffered SSE streaming, and provides a
confined workspace filesystem and thread-persistence API for coding-agent loops.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import difflib
import fnmatch
import hashlib
import http.client
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
import os
from pathlib import Path
import random
import re
import secrets
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any
import unicodedata
import urllib.parse
import webbrowser

SCRIPT_DIR = Path(__file__).resolve().parent
LAB_ROOT = SCRIPT_DIR.parent
HARNESS_PATH = SCRIPT_DIR / "chat-harness.html"
HTML_PATHS = {"/", "/ui", "/chat-harness.html"}
PROXY_RE = re.compile(r"^/proxy/([0-9]{1,5})(/.*)?$")
THREAD_ID_RE = re.compile(r"^[A-Za-z0-9_-]{4,64}$")
WS_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")

HOP_BY_HOP = frozenset(
    {
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "te",
        "trailers",
        "transfer-encoding",
        "upgrade",
    }
)

APP_PRIVATE_TOP = frozenset({".chat", ".git", ".mcp.json"})
RECURSIVE_SKIP_DIRS = frozenset({".git", "node_modules", ".venv", "__pycache__"})
MAX_LIST_ENTRIES = 400
MAX_LIST_DEPTH = 4
MAX_READ_CHARS = 100_000
MAX_SEARCH_RESULTS = 500
MAX_SEARCH_CHARS = 40_000

ADJECTIVES = (
    "amber", "brisk", "calm", "cedar", "clear", "cobalt", "crisp", "dusk",
    "fern", "flint", "frost", "hazel", "jade", "lively", "misty", "moss",
    "north", "ochre", "olive", "pine", "quiet", "river", "slate", "solar",
    "still", "stone", "swift", "tidal", "timber", "vivid",
)
NOUNS = (
    "anvil", "brook", "canyon", "cove", "creek", "delta", "dune", "fjord",
    "forge", "glade", "grove", "harbor", "heath", "hollow", "island", "mesa",
    "meadow", "orchard", "pass", "peak", "pier", "prairie", "ridge", "shoal",
    "spruce", "summit", "terrace", "trail", "vale", "workshop",
)

KNOWN_ENDPOINTS = (
    {"label": "Lab / vLLM :8000", "url": "http://127.0.0.1:8000", "kind": "openai"},
    {"label": "vLLM :8001", "url": "http://127.0.0.1:8001", "kind": "openai"},
    {"label": "llama.cpp / MLX :8080", "url": "http://127.0.0.1:8080", "kind": "openai"},
    {"label": "Lab MLX :8090", "url": "http://127.0.0.1:8090", "kind": "openai"},
    {"label": "Ollama :11434", "url": "http://127.0.0.1:11434", "kind": "ollama"},
    {"label": "Ollama Lab :11435", "url": "http://127.0.0.1:11435", "kind": "ollama"},
    {"label": "SGLang :30000", "url": "http://127.0.0.1:30000", "kind": "openai"},
    {"label": "LM Studio :1234", "url": "http://127.0.0.1:1234", "kind": "openai"},
)


class ConfinementError(ValueError):
    """Raised when a requested path escapes the workspace or hits private metadata."""


def default_tmp_root() -> Path:
    """Return /tmp when writable, otherwise the system tempdir."""
    tmp = Path("/tmp")
    if tmp.is_dir() and os.access(tmp, os.W_OK):
        return tmp
    return Path(tempfile.gettempdir())


def default_workspace_path() -> Path:
    """Resolve the default workspace folder without touching the repo tree."""
    env_ws = os.environ.get("CHAT_WORKSPACE", "").strip()
    if env_ws:
        return Path(env_ws).expanduser()
    return default_tmp_root() / "local-model-lab-workspace"


def resolve_workspace_path(root: Path, rel: str) -> Path:
    """Resolve `rel` safely inside `root`, rejecting escapes and app-private paths.

    Handles macOS `/tmp` -> `/private/tmp` symlinks, rebases unprefixed absolute
    paths inside `root` (e.g. `/etc/passwd` -> `<root>/etc/passwd`), rejects
    `..` escapes, blocks top-level `.chat`, `.git`, `.mcp.json`, and blocks
    intermediate or leaf symlink escapes outside `root`.
    """
    root_abs = Path(os.path.abspath(str(root)))
    root_real = root.resolve()

    raw = str(rel if rel is not None else ".").strip() or "."
    root_abs_str = str(root_abs).rstrip("/")
    root_real_str = str(root_real).rstrip("/")

    if raw == root_abs_str or raw.startswith(root_abs_str + "/"):
        raw = raw[len(root_abs_str):]
    elif raw == root_real_str or raw.startswith(root_real_str + "/"):
        raw = raw[len(root_real_str):]

    rel_clean = raw.lstrip("/")
    parts = list(root_abs.parts)
    for seg in rel_clean.split("/"):
        if not seg or seg == ".":
            continue
        if seg == "..":
            if len(parts) > 1:
                parts.pop()
            continue
        parts.append(seg)

    root_parts = list(root_abs.parts)
    if parts[: len(root_parts)] != root_parts:
        raise ConfinementError("path is outside the workspace")

    rel_parts = parts[len(root_parts) :]
    if rel_parts and rel_parts[0] in APP_PRIVATE_TOP:
        raise ConfinementError(f"app-private path '{rel_parts[0]}' is not accessible")

    candidate = root_real.joinpath(*rel_parts) if rel_parts else root_real

    cur = root_real
    for part in rel_parts:
        cur = cur / part
        if os.path.lexists(cur):
            resolved = cur.resolve()
            if resolved != root_real and root_real not in resolved.parents:
                raise ConfinementError("path leads outside the workspace")
        else:
            break

    return candidate


def _atomic_write_text(path: Path, text: str, mode: int | None = None) -> None:
    """Write UTF-8 text atomically via a same-directory temporary file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".tmp-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            fh.write(text)
            if mode is not None:
                os.fchmod(fh.fileno(), mode & 0o777)
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _read_utf8_text(path: Path) -> str:
    """Read a file as UTF-8, rejecting binary files with a clean ValueError."""
    raw = path.read_bytes()
    if b"\x00" in raw[:8192]:
        raise ValueError("file appears to be binary")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError(f"file is not valid UTF-8 text: {exc}") from exc


_HUNK = re.compile(r"@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(?: .*)?")
_NO_NEWLINE = r"\ No newline at end of file"


@dataclass
class _PatchEdit:
    path: str
    before: str | None
    after: str | None
    mode: int | None
    diff: str


def _patch_target(root: Path, name: str) -> Path:
    # Patch names must be unambiguous. Never rebase an absolute path, follow a
    # link or treat two spellings of the same macOS file as independent edits.
    parts = name.split("/")
    if (not name or name != name.strip() or "\\" in name or re.match(r"^[a-zA-Z]:", name)
            or any(ord(c) < 32 for c in name)
            or any(p in ("", ".", "..") or p.casefold() in APP_PRIVATE_TOP for p in parts)):
        raise ConfinementError(f"Invalid workspace patch path: {name!r}")
    cur = root
    for part in parts:
        cur = cur / part
        if cur.is_symlink():
            raise ConfinementError(f"Patch path contains a symlink: {name}")
        if cur != root / name and cur.exists() and not cur.is_dir():
            raise ValueError(f"Expected a folder in patch path: {name}")
    return resolve_workspace_path(root, name)


def _patch_hunks(lines: list[str], pos: int, name: str, text: str) -> tuple[str, int]:
    """Apply ordered unified hunks in memory at exact offsets, without fuzzy matching."""
    newline = "\r\n" if "\r\n" in text else "\n"
    if newline == "\r\n" and "\n" in text.replace("\r\n", ""):
        raise ValueError(f"Mixed line endings in {name}")
    source = text.split(newline)
    source = [line + "\n" for line in source[:-1]] + ([source[-1]] if source[-1] else [])
    result: list[str] = []
    cursor = 0
    if pos >= len(lines) or not lines[pos].startswith("@@ "):
        raise ValueError(f"Missing unified diff hunk for {name}")
    while pos < len(lines) and lines[pos].startswith("@@ "):
        header = _HUNK.fullmatch(lines[pos])
        if not header:
            raise ValueError(f"Malformed hunk header at patch line {pos + 1}")
        old, n_old, new, n_new = (int(n) if n is not None else 1 for n in header.groups())
        # A zero-count range indicates a position *after* the named line.
        start, dest = old - int(n_old > 0), new - int(n_new > 0)
        if not cursor <= start <= len(source) or start + n_old > len(source):
            raise ValueError(f"Overlapping or out-of-range hunk in {name} at line {old}")
        result.extend(source[cursor:start])
        if dest != len(result):
            raise ValueError(f"Inconsistent new line number in {name} at line {new}")
        pos += 1
        cursor = start
        while cursor < start + n_old or len(result) < dest + n_new:
            if pos >= len(lines) or not lines[pos] or lines[pos][0] not in " +-":
                raise ValueError(f"Incomplete hunk in {name} at patch line {pos + 1}")
            sign, content = lines[pos][0], lines[pos][1:]
            pos += 1
            if pos < len(lines) and lines[pos] == _NO_NEWLINE:
                pos += 1
            else:
                content += "\n"
            if sign != "+":
                if cursor >= start + n_old or source[cursor] != content:
                    raise ValueError(f"Patch does not match {name} at line {cursor + 1}")
                cursor += 1
            if sign != "-":
                if len(result) >= dest + n_new:
                    raise ValueError(f"Incorrect hunk counts in {name}")
                result.append(content)
    result.extend(source[cursor:])
    if any(not line.endswith("\n") for line in result[:-1]):
        raise ValueError(f"Missing newline before the end of {name}")
    return "".join(result).replace("\n", newline), pos


def _plan_patch(root: Path, patch: str) -> list[_PatchEdit]:
    if not isinstance(patch, str) or not patch.strip() or "\x00" in patch:
        raise ValueError("Expected a non-empty UTF-8 unified diff")
    lines = patch.replace("\r\n", "\n").rstrip("\n").split("\n")
    changes: list[_PatchEdit] = []
    seen: set[Path] = set()
    pos = 0
    while pos < len(lines):
        # Accept the informational headers of a normal git diff. The only
        # filesystem paths used below come from the validated ---/+++ pair.
        if lines[pos].startswith("diff --git "):
            pos += 1
            while pos < len(lines) and re.fullmatch(
                r"index [0-9a-f]+\.\.[0-9a-f]+(?: 100(?:644|755))?|(?:new|deleted) file mode 100644",
                lines[pos],
            ):
                pos += 1
        if pos + 1 >= len(lines) or not lines[pos].startswith("--- ") or not lines[pos + 1].startswith("+++ "):
            raise ValueError(f"Expected --- and +++ file headers at patch line {pos + 1}")
        old, new = (line[4:].split("\t", 1)[0] for line in lines[pos:pos + 2])
        pos += 2
        create, delete = old == "/dev/null", new == "/dev/null"
        if (create or old.startswith("a/")) and (delete or new.startswith("b/")):
            old, new = old if create else old[2:], new if delete else new[2:]
        if (create and delete) or (not create and not delete and old != new):
            raise ValueError("A patch must create, edit or delete a file. Renames are unsupported")
        name = old if delete else new
        target = _patch_target(root, name)
        key = Path(unicodedata.normalize("NFC", name).casefold())
        if key in seen or any(key in p.parents or p in key.parents for p in seen):
            raise ValueError(f"Repeated or conflicting patch path: {name}")
        seen.add(key)
        before, mode = None, None
        if create:
            if target.exists():
                raise ValueError(f"File already exists: {name}")
        else:
            if not target.is_file():
                raise ValueError(f"Expected an existing regular file: {name}")
            before = _read_utf8_text(target)
            if "\x00" in before:
                raise ValueError(f"Binary file: {name}")
            mode = stat.S_IMODE(target.stat().st_mode)
        first = pos
        updated, pos = _patch_hunks(lines, pos, name, before or "")
        if delete and updated:
            raise ValueError(f"Deletion must remove all of {name}")
        after = None if delete else updated
        if before == after:
            raise ValueError(f"Patch leaves {name} unchanged")
        headers = ["--- " + ("/dev/null" if create else "a/" + name),
                   "+++ " + ("/dev/null" if delete else "b/" + name)]
        diff = "\n".join(headers + lines[first:pos]) + "\n"
        changes.append(_PatchEdit(name, before, after, mode, diff))
    return changes


def _commit_patch(root: Path, changes: list[_PatchEdit]) -> None:
    """Validate the full plan before writing. Restore prior contents on an I/O failure."""
    completed: list[_PatchEdit] = []
    new_dirs: list[Path] = []
    try:
        for change in changes:
            target = _patch_target(root, change.path)
            if change.before is None:
                if target.exists():
                    raise ValueError(f"File appeared while patching: {change.path}")
                missing = []
                for parent in target.parents:
                    if parent.exists():
                        break
                    missing.append(parent)
                for parent in reversed(missing):
                    parent.mkdir()
                    new_dirs.append(parent)
            elif not target.is_file() or _read_utf8_text(target) != change.before:
                raise ValueError(f"File changed while patching: {change.path}")
            if change.after is None:
                target.unlink()
            else:
                _atomic_write_text(target, change.after, change.mode)
            completed.append(change)
    except BaseException as exc:
        failed = []
        for change in reversed(completed):
            try:
                target = _patch_target(root, change.path)
                if change.before is None:
                    target.unlink()
                else:
                    _atomic_write_text(target, change.before, change.mode)
            except (OSError, ValueError):
                failed.append(change.path)
        for folder in reversed(new_dirs):
            try:
                folder.rmdir()
            except OSError:
                pass
        if failed:
            raise OSError("Rollback failed for " + ", ".join(failed)) from exc
        raise


class WorkspaceManager:
    """Confined file operations and thread persistence inside one active workspace."""

    def __init__(self, initial_path: Path, workspaces_parent: Path | None = None) -> None:
        self._lock = threading.Lock()
        self.workspaces_parent = workspaces_parent or (
            default_tmp_root() / "local-model-lab-workspaces"
        )
        self.default_path = Path(os.path.abspath(str(initial_path)))
        self.root = self._ensure_workspace_dir(self.default_path)

    def _ensure_workspace_dir(self, path: Path) -> Path:
        abs_path = Path(os.path.abspath(str(path)))
        abs_path.mkdir(parents=True, exist_ok=True)
        return abs_path

    def info(self) -> dict[str, Any]:
        with self._lock:
            root = self.root
            threads_dir = root / ".chat" / "threads"
            thread_count = (
                len(list(threads_dir.glob("*.json"))) if threads_dir.is_dir() else 0
            )
            return {
                "path": str(root),
                "real_path": str(root.resolve()),
                "name": root.name or str(root),
                "default_path": str(self.default_path),
                "workspaces_parent": str(self.workspaces_parent),
                "thread_count": thread_count,
                "supports_patch": True,
            }

    def set_workspace(self, path_str: str) -> dict[str, Any]:
        raw = str(path_str or "").strip()
        if not raw:
            raise ValueError("workspace path cannot be empty")
        target = Path(os.path.abspath(str(Path(raw).expanduser())))
        if target.exists() and not target.is_dir():
            raise ValueError(f"not a directory: {target}")
        target.mkdir(parents=True, exist_ok=True)
        with self._lock:
            self.root = target
        return self.info()

    def new_workspace(self, name: str | None = None) -> dict[str, Any]:
        self.workspaces_parent.mkdir(parents=True, exist_ok=True)
        clean = (name or "").strip()
        if clean:
            if not WS_NAME_RE.match(clean):
                raise ValueError(
                    "workspace name must be 1-64 chars starting with a letter/digit using [A-Za-z0-9._-]"
                )
            target = self.workspaces_parent / clean
            if target.exists():
                raise ValueError(f"workspace already exists: {target}")
        else:
            target = None
            for _ in range(40):
                slug = f"{random.choice(ADJECTIVES)}-{random.choice(NOUNS)}"
                cand = self.workspaces_parent / slug
                if not cand.exists():
                    target = cand
                    break
            if target is None:
                target = self.workspaces_parent / f"lab-{secrets.token_hex(3)}"
        target.mkdir(parents=True, exist_ok=False)
        with self._lock:
            self.root = Path(os.path.abspath(str(target)))
        return self.info()

    def _rel_display(self, root_real: Path, path: Path) -> str:
        if path == root_real:
            return "."
        return path.relative_to(root_real).as_posix()

    def list_files(self, path: str = ".", recursive: bool = False) -> dict[str, Any]:
        with self._lock:
            root = self.root
        root_real = root.resolve()
        target = resolve_workspace_path(root, path)
        if not target.exists():
            raise FileNotFoundError(f"path does not exist: {path}")
        if not target.is_dir():
            raise ValueError("path is a file; use read_file")

        entries: list[dict[str, Any]] = []
        lines: list[str] = []
        truncated = False

        def walk(current: Path, prefix: str, depth: int) -> None:
            nonlocal truncated
            try:
                children = sorted(current.iterdir(), key=lambda p: p.name.lower())
            except OSError:
                return
            for child in children:
                if len(entries) >= MAX_LIST_ENTRIES:
                    truncated = True
                    return
                if current == root_real and child.name in APP_PRIVATE_TOP:
                    continue
                if child.is_symlink():
                    try:
                        resolved = child.resolve()
                    except OSError:
                        continue
                    if resolved != root_real and root_real not in resolved.parents:
                        continue
                is_dir = child.is_dir()
                rel_p = self._rel_display(root_real, child)
                size = 0
                if not is_dir:
                    try:
                        size = child.stat().st_size
                    except OSError:
                        size = 0
                entries.append(
                    {"name": child.name, "path": rel_p, "is_dir": is_dir, "size": size}
                )
                lines.append(f"{prefix}{child.name}{'/' if is_dir else ''}")
                if (
                    recursive
                    and is_dir
                    and depth < MAX_LIST_DEPTH
                    and child.name not in RECURSIVE_SKIP_DIRS
                ):
                    walk(child, f"{prefix}{child.name}/", depth + 1)

        walk(target, "", 0)
        text = "\n".join(lines) if lines else "(empty folder)"
        if truncated:
            text += f"\n… (truncated at {MAX_LIST_ENTRIES} entries)"

        return {
            "path": self._rel_display(root_real, target),
            "entries": entries,
            "truncated": truncated,
            "text": text,
        }

    def read_file(
        self,
        path: str,
        start_line: int | None = None,
        end_line: int | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            root = self.root
        root_real = root.resolve()
        target = resolve_workspace_path(root, path)
        if not target.exists():
            raise FileNotFoundError(f"file does not exist: {path}")
        if target.is_dir():
            raise ValueError("path is a folder; use list_directory")

        total_bytes = target.stat().st_size
        full_text = _read_utf8_text(target)
        all_lines = full_text.splitlines(keepends=True)
        total_lines = len(all_lines)

        s_line = 1 if start_line is None else max(1, int(start_line))
        e_line = total_lines if end_line is None else min(total_lines, int(end_line))
        if start_line is not None or end_line is not None:
            selected = "".join(all_lines[s_line - 1 : max(s_line - 1, e_line)])
        else:
            selected = full_text

        truncated = len(selected) > MAX_READ_CHARS
        content = selected[:MAX_READ_CHARS] if truncated else selected
        rel_p = self._rel_display(root_real, target)

        text_out = content
        if truncated:
            text_out += (
                f"\n… (truncated at {MAX_READ_CHARS} chars; file is {total_bytes} bytes, "
                f"{total_lines} lines)"
            )

        return {
            "path": rel_p,
            "content": content,
            "text": text_out,
            "total_lines": total_lines,
            "total_bytes": total_bytes,
            "start_line": s_line,
            "end_line": e_line,
            "truncated": truncated,
        }

    def write_file(self, path: str, content: str) -> dict[str, Any]:
        if not isinstance(content, str):
            raise ValueError("content must be a string")
        with self._lock:
            root = self.root
        root_real = root.resolve()
        target = resolve_workspace_path(root, path)
        if target.exists() and target.is_dir():
            raise ValueError("target path is an existing directory")

        created = not target.exists()
        with self._lock:
            if self.root != root:
                raise ValueError("Workspace changed before writing")
            _atomic_write_text(resolve_workspace_path(root, path), content)
        size_bytes = target.stat().st_size
        rel_p = self._rel_display(root_real, target)
        verb = "Created" if created else "Replaced"
        return {
            "path": rel_p,
            "created": created,
            "size_bytes": size_bytes,
            "summary": f"{verb} {rel_p} ({size_bytes} bytes)",
        }

    def edit_file(self, path: str, old_text: str, new_text: str) -> dict[str, Any]:
        if not isinstance(old_text, str) or not isinstance(new_text, str):
            raise ValueError("old_text and new_text must be strings")
        if not old_text:
            raise ValueError("old_text must not be empty")
        with self._lock:
            root = self.root
        root_real = root.resolve()
        target = resolve_workspace_path(root, path)
        if not target.exists():
            raise FileNotFoundError(f"file does not exist: {path}")
        if target.is_dir():
            raise ValueError("path is a folder")

        current = _read_utf8_text(target)
        matches = current.count(old_text)
        if matches == 0:
            raise ValueError("old_text not found in file")
        if matches > 1:
            raise ValueError(
                f"old_text matched {matches} times; include more surrounding lines to make it unique"
            )

        updated = current.replace(old_text, new_text, 1)
        rel_p = self._rel_display(root_real, target)
        diff = _build_unified_diff(rel_p, current, updated)
        with self._lock:
            if self.root != root or _read_utf8_text(resolve_workspace_path(root, path)) != current:
                raise ValueError("File or workspace changed before editing")
            _atomic_write_text(target, updated)
        size_bytes = target.stat().st_size
        return {
            "path": rel_p,
            "diff": diff,
            "size_bytes": size_bytes,
            "summary": f"Edited {rel_p} ({size_bytes} bytes)",
        }

    def apply_patch(self, patch: str, *, preview: bool = False, revision: str | None = None) -> dict[str, Any]:
        """Preview or commit a multi-file unified diff against one workspace snapshot."""
        if not isinstance(preview, bool) or (revision is not None and not isinstance(revision, str)):
            raise ValueError("Expected a boolean preview and a string revision")
        with self._lock:
            root = self.root.resolve(strict=True)
            changes = _plan_patch(root, patch)
            # Bind approval to this workspace, the exact operation and every
            # affected file, including any lines outside the displayed hunks.
            digest = hashlib.sha256()
            digest.update(json.dumps([str(root), patch]).encode())
            for change in changes:
                digest.update(json.dumps([change.path, change.mode, change.before]).encode())
            current = digest.hexdigest()
            if revision is not None and revision != current:
                raise ValueError("Patch or workspace changed since preview. Preview it again.")
            if not preview:
                _commit_patch(root, changes)
            paths = [c.path for c in changes]
            verb = "Previewing" if preview else "Patched"
            return {
                "paths": paths,
                "deleted": [c.path for c in changes if c.after is None],
                "revision": current,
                "diff": "".join(c.diff for c in changes),
                "summary": f"{verb} {len(paths)} file{'s' if len(paths) != 1 else ''}: {', '.join(paths)}",
            }

    def preview_diff(
        self,
        path: str,
        content: str | None = None,
        old_text: str | None = None,
        new_text: str | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            root = self.root
        root_real = root.resolve()
        target = resolve_workspace_path(root, path)
        rel_p = self._rel_display(root_real, target)

        if old_text is not None and new_text is not None:
            if not target.exists():
                raise FileNotFoundError(f"file does not exist: {path}")
            if not old_text:
                raise ValueError("old_text must not be empty")
            current = _read_utf8_text(target)
            matches = current.count(old_text)
            if matches == 0:
                raise ValueError("old_text not found in file")
            if matches > 1:
                raise ValueError(
                    f"old_text matched {matches} times; include more surrounding lines"
                )
            updated = current.replace(old_text, new_text, 1)
            return {
                "path": rel_p,
                "created": False,
                "diff": _build_unified_diff(rel_p, current, updated),
            }

        if content is None:
            raise ValueError("provide either content or old_text/new_text")
        created = not target.exists()
        current = "" if created else _read_utf8_text(target)
        return {
            "path": rel_p,
            "created": created,
            "diff": _build_unified_diff(rel_p, current, content),
        }

    def reveal_in_file_manager(self) -> dict[str, Any]:
        """Open the active workspace directory in the OS file manager."""
        with self._lock:
            root = self.root
        if sys.platform == "darwin":
            subprocess.Popen(
                ["open", str(root)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        elif sys.platform.startswith("linux"):
            subprocess.Popen(
                ["xdg-open", str(root)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        elif os.name == "nt":
            os.startfile(str(root))  # type: ignore[attr-defined]
        else:
            raise ValueError(f"unsupported platform for reveal: {sys.platform}")
        return {"ok": True, "path": str(root)}

    def search_files(
        self,
        query: str,
        path: str = ".",
        glob: str | None = None,
        case_sensitive: bool = False,
        regex: bool = False,
        max_results: int = 200,
    ) -> dict[str, Any]:
        """Search workspace text files with ripgrep (`rg`), falling back to Python."""
        if not isinstance(query, str) or not query:
            raise ValueError("query must be a non-empty string")
        if glob is not None:
            glob = str(glob).strip()
            if glob:
                if glob.startswith("/") or ".." in glob.replace("\\", "/").split("/"):
                    raise ConfinementError("glob cannot be absolute or contain '..'")
            else:
                glob = None

        limit = max(1, min(MAX_SEARCH_RESULTS, int(max_results or 200)))
        with self._lock:
            root = self.root
        root_real = root.resolve()
        target = resolve_workspace_path(root, path)
        if not target.exists():
            raise FileNotFoundError(f"path does not exist: {path}")

        rel_target = self._rel_display(root_real, target)
        rg_bin = shutil.which("rg")
        if rg_bin:
            return self._search_files_rg(
                rg_bin=rg_bin,
                root_real=root_real,
                rel_target=rel_target,
                query=query,
                glob=glob,
                case_sensitive=case_sensitive,
                regex=regex,
                limit=limit,
            )
        return self._search_files_python(
            root_real=root_real,
            target=target,
            rel_target=rel_target,
            query=query,
            glob=glob,
            case_sensitive=case_sensitive,
            regex=regex,
            limit=limit,
        )

    def _search_files_rg(
        self,
        *,
        rg_bin: str,
        root_real: Path,
        rel_target: str,
        query: str,
        glob: str | None,
        case_sensitive: bool,
        regex: bool,
        limit: int,
    ) -> dict[str, Any]:
        cmd = [
            rg_bin,
            "--no-heading",
            "--with-filename",
            "--line-number",
            "--color=never",
            "--no-follow",
            "--hidden",
            "-g", "!.chat",
            "-g", "!.chat/**",
            "-g", "!.git",
            "-g", "!.git/**",
            "-g", "!.mcp.json",
            "-g", "!node_modules/**",
            "-g", "!.venv/**",
            "-g", "!__pycache__/**",
        ]
        if not case_sensitive:
            cmd.append("-i")
        if not regex:
            cmd.append("-F")
        if glob:
            cmd.extend(["-g", glob])
        cmd.extend(["--", query, rel_target])

        proc = subprocess.run(
            cmd,
            cwd=str(root_real),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
        )
        if proc.returncode not in (0, 1):
            raise ValueError((proc.stderr or "").strip() or f"rg exited with code {proc.returncode}")

        matches: list[dict[str, Any]] = []
        truncated = False
        for raw_line in proc.stdout.splitlines():
            parts = raw_line.split(":", 2)
            if len(parts) < 3:
                continue
            rel_file, line_str, text = parts[0], parts[1], parts[2]
            if rel_file.startswith("./"):
                rel_file = rel_file[2:]
            top_seg = rel_file.split("/", 1)[0]
            if top_seg in APP_PRIVATE_TOP:
                continue
            try:
                line_num = int(line_str)
            except ValueError:
                continue
            if len(matches) >= limit:
                truncated = True
                break
            matches.append({"path": rel_file, "line": line_num, "text": text})

        return self._format_search_result(
            engine="rg",
            query=query,
            rel_target=rel_target,
            matches=matches,
            truncated=truncated,
        )

    def _search_files_python(
        self,
        *,
        root_real: Path,
        target: Path,
        rel_target: str,
        query: str,
        glob: str | None,
        case_sensitive: bool,
        regex: bool,
        limit: int,
    ) -> dict[str, Any]:
        flags = 0 if case_sensitive else re.IGNORECASE
        pattern_src = query if regex else re.escape(query)
        try:
            pattern = re.compile(pattern_src, flags)
        except re.error as exc:
            raise ValueError(f"invalid regex: {exc}") from exc

        files_to_scan: list[Path] = []
        if target.is_file():
            files_to_scan.append(target)
        else:
            def collect(cur: Path) -> None:
                try:
                    children = sorted(cur.iterdir(), key=lambda p: p.name.lower())
                except OSError:
                    return
                for child in children:
                    if cur == root_real and child.name in APP_PRIVATE_TOP:
                        continue
                    if child.is_symlink():
                        try:
                            resolved = child.resolve()
                        except OSError:
                            continue
                        if resolved != root_real and root_real not in resolved.parents:
                            continue
                    if child.is_dir():
                        if child.name in RECURSIVE_SKIP_DIRS:
                            continue
                        collect(child)
                    elif child.is_file():
                        files_to_scan.append(child)

            collect(target)

        matches: list[dict[str, Any]] = []
        truncated = False
        for fp in files_to_scan:
            rel_file = self._rel_display(root_real, fp)
            if glob and not (fnmatch.fnmatch(rel_file, glob) or fnmatch.fnmatch(fp.name, glob)):
                continue
            try:
                text = _read_utf8_text(fp)
            except (OSError, ValueError):
                continue
            for idx, line in enumerate(text.splitlines(), 1):
                if pattern.search(line):
                    if len(matches) >= limit:
                        truncated = True
                        break
                    matches.append({"path": rel_file, "line": idx, "text": line})
            if truncated:
                break

        return self._format_search_result(
            engine="python",
            query=query,
            rel_target=rel_target,
            matches=matches,
            truncated=truncated,
        )

    def _format_search_result(
        self,
        *,
        engine: str,
        query: str,
        rel_target: str,
        matches: list[dict[str, Any]],
        truncated: bool,
    ) -> dict[str, Any]:
        if not matches:
            return {
                "engine": engine,
                "query": query,
                "path": rel_target,
                "matches": [],
                "count": 0,
                "truncated": False,
                "text": "(no matches)",
            }

        lines: list[str] = []
        total_chars = 0
        for m in matches:
            row = f"{m['path']}:{m['line']}:{m['text']}"
            if total_chars + len(row) + 1 > MAX_SEARCH_CHARS:
                truncated = True
                break
            lines.append(row)
            total_chars += len(row) + 1

        text = "\n".join(lines)
        if truncated:
            text += f"\n… (truncated after {len(lines)} matches)"

        return {
            "engine": engine,
            "query": query,
            "path": rel_target,
            "matches": matches[: len(lines)],
            "count": len(lines),
            "truncated": truncated,
            "text": text,
        }

    def raw_file_path(self, path: str) -> Path:
        with self._lock:
            root = self.root
        target = resolve_workspace_path(root, path)
        if not target.exists() or target.is_dir():
            raise FileNotFoundError(f"file does not exist: {path}")
        return target

    # ---- Threads ----

    def _threads_dir(self) -> Path:
        with self._lock:
            root = self.root
        return root / ".chat" / "threads"

    def _thread_path(self, thread_id: str) -> Path:
        if not THREAD_ID_RE.match(thread_id):
            raise ValueError("invalid thread id")
        return self._threads_dir() / f"{thread_id}.json"

    def list_threads(self) -> list[dict[str, Any]]:
        tdir = self._threads_dir()
        if not tdir.is_dir():
            return []
        items: list[dict[str, Any]] = []
        for fp in tdir.glob("*.json"):
            try:
                data = json.loads(fp.read_text(encoding="utf-8"))
                items.append(
                    {
                        "id": data.get("id") or fp.stem,
                        "title": data.get("title") or "New chat",
                        "model": data.get("model") or "",
                        "base_url": data.get("base_url") or "",
                        "created_at": float(data.get("created_at") or fp.stat().st_mtime),
                        "updated_at": float(data.get("updated_at") or fp.stat().st_mtime),
                        "message_count": len(data.get("messages") or []),
                    }
                )
            except Exception:
                continue
        items.sort(key=lambda x: x["updated_at"], reverse=True)
        return items

    def get_thread(self, thread_id: str) -> dict[str, Any]:
        fp = self._thread_path(thread_id)
        if not fp.is_file():
            raise FileNotFoundError(f"thread not found: {thread_id}")
        return json.loads(fp.read_text(encoding="utf-8"))

    def save_thread(self, payload: dict[str, Any]) -> dict[str, Any]:
        now = time.time()
        tid = str(payload.get("id") or "").strip()
        if not tid:
            tid = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(now)) + "-" + secrets.token_hex(2)
        fp = self._thread_path(tid)

        existing_created = now
        if fp.is_file():
            try:
                existing = json.loads(fp.read_text(encoding="utf-8"))
                existing_created = float(existing.get("created_at") or now)
            except Exception:
                pass

        messages = payload.get("messages")
        if not isinstance(messages, list):
            messages = []

        title = str(payload.get("title") or "").strip()
        if not title:
            title = _derive_thread_title(messages)

        record = {
            "id": tid,
            "title": title,
            "model": str(payload.get("model") or ""),
            "base_url": str(payload.get("base_url") or ""),
            "created_at": float(payload.get("created_at") or existing_created),
            "updated_at": now,
            "messages": messages,
        }
        _atomic_write_text(fp, json.dumps(record, indent=2))
        return {
            "id": tid,
            "title": title,
            "model": record["model"],
            "base_url": record["base_url"],
            "created_at": record["created_at"],
            "updated_at": record["updated_at"],
            "message_count": len(messages),
        }

    def delete_thread(self, thread_id: str) -> dict[str, Any]:
        fp = self._thread_path(thread_id)
        if not fp.is_file():
            raise FileNotFoundError(f"thread not found: {thread_id}")
        fp.unlink()
        return {"ok": True, "id": thread_id}


def _derive_thread_title(messages: list[dict[str, Any]]) -> str:
    for msg in messages:
        if msg.get("role") != "user":
            continue
        content = msg.get("content")
        text = ""
        if isinstance(content, str):
            text = content
        elif isinstance(content, list):
            text = " ".join(
                str(part.get("text") or "")
                for part in content
                if isinstance(part, dict) and part.get("type") == "text"
            )
        collapsed = " ".join(text.split())
        if collapsed:
            return collapsed[:60]
    return "New chat"


def _build_unified_diff(rel_path: str, old_text: str, new_text: str) -> str:
    old_lines = old_text.splitlines(keepends=True)
    new_lines = new_text.splitlines(keepends=True)
    diff = list(
        difflib.unified_diff(
            old_lines,
            new_lines,
            fromfile=f"a/{rel_path}",
            tofile=f"b/{rel_path}",
            n=3,
        )
    )
    if not diff:
        return "(no changes)"
    return "".join(diff)


# ---- Live server discovery ----


@dataclass
class EndpointCandidate:
    label: str
    url: str
    kind: str


def _normalize_base_url(raw: str) -> str:
    url = raw.strip().rstrip("/")
    if url.endswith("/v1"):
        url = url[:-3].rstrip("/")
    return url


def _http_get_json(url: str, timeout: float = 1.2) -> tuple[int | None, Any]:
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return None, None
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    host = parsed.hostname
    if not host:
        return None, None
    path = parsed.path or "/"
    if parsed.query:
        path = f"{path}?{parsed.query}"

    conn_cls = http.client.HTTPSConnection if parsed.scheme == "https" else http.client.HTTPConnection
    conn = conn_cls(host, port, timeout=timeout)
    try:
        conn.request("GET", path, headers={"Accept": "application/json"})
        resp = conn.getresponse()
        body = resp.read()
        if not (200 <= resp.status < 300):
            return resp.status, None
        return resp.status, json.loads(body.decode("utf-8"))
    except Exception:
        return None, None
    finally:
        conn.close()


def _detect_active_lab_model(lab_root: Path) -> str | None:
    models_dir = lab_root / "models"
    if not models_dir.is_dir():
        return None
    for pid_file in models_dir.glob("*/logs/server.pid"):
        try:
            pid = int(pid_file.read_text(encoding="utf-8").strip())
            os.kill(pid, 0)
            return pid_file.parent.parent.name
        except Exception:
            continue
    return None


def _extract_openai_model_info(entry: dict[str, Any]) -> dict[str, Any] | None:
    mid = entry.get("id")
    if not mid:
        return None
    meta = entry.get("meta") if isinstance(entry.get("meta"), dict) else {}
    arch = entry.get("architecture") if isinstance(entry.get("architecture"), dict) else {}
    caps = entry.get("capabilities") if isinstance(entry.get("capabilities"), list) else []

    n_ctx = meta.get("n_ctx") or entry.get("max_model_len") or entry.get("context_length")
    modalities = arch.get("input_modalities") or []
    vision = (
        "image" in modalities
        or "multimodal" in caps
        or any(tok in str(mid).lower() for tok in ("-vl", "vision", "pixtral", "llava"))
    )
    return {
        "id": str(mid),
        "n_ctx": int(n_ctx) if isinstance(n_ctx, (int, float)) and n_ctx > 0 else None,
        "vision": bool(vision),
        "loaded": True,
        "owned_by": entry.get("owned_by") or "",
    }


def _probe_single_endpoint(ep: EndpointCandidate) -> dict[str, Any]:
    if ep.kind == "ollama":
        _, ps_data = _http_get_json(f"{ep.url}/api/ps")
        loaded_names: set[str] = set()
        if isinstance(ps_data, dict) and isinstance(ps_data.get("models"), list):
            for m in ps_data["models"]:
                if isinstance(m, dict) and (m.get("name") or m.get("model")):
                    loaded_names.add(str(m.get("name") or m.get("model")))

        status_code, tags_data = _http_get_json(f"{ep.url}/api/tags")
        models: list[dict[str, Any]] = []
        if isinstance(tags_data, dict) and isinstance(tags_data.get("models"), list):
            for m in tags_data["models"]:
                if not isinstance(m, dict):
                    continue
                name = m.get("name") or m.get("model")
                if not name:
                    continue
                models.append(
                    {
                        "id": str(name),
                        "n_ctx": None,
                        "vision": any(tok in str(name).lower() for tok in ("-vl", "vision", "llava")),
                        "loaded": str(name) in loaded_names,
                        "owned_by": "ollama",
                    }
                )
        else:
            status_code, v1_data = _http_get_json(f"{ep.url}/v1/models")
            if isinstance(v1_data, dict) and isinstance(v1_data.get("data"), list):
                for m in v1_data["data"]:
                    if isinstance(m, dict) and m.get("id"):
                        mid = str(m["id"])
                        models.append(
                            {
                                "id": mid,
                                "n_ctx": None,
                                "vision": False,
                                "loaded": mid in loaded_names,
                                "owned_by": "ollama",
                            }
                        )

        state = "online" if models else ("empty" if status_code and 200 <= status_code < 300 else "offline")
        return {
            "label": ep.label,
            "url": ep.url,
            "kind": ep.kind,
            "status": state,
            "http_status": status_code,
            "models": models,
        }

    status_code, data = _http_get_json(f"{ep.url}/v1/models")
    models = []
    if isinstance(data, dict) and isinstance(data.get("data"), list):
        for entry in data["data"]:
            if isinstance(entry, dict):
                info = _extract_openai_model_info(entry)
                if info:
                    models.append(info)
    state = "online" if models else ("empty" if status_code and 200 <= status_code < 300 else "offline")
    return {
        "label": ep.label,
        "url": ep.url,
        "kind": ep.kind,
        "status": state,
        "http_status": status_code,
        "models": models,
    }


def discover_servers(
    extra_urls: list[str] | None = None,
    lab_root: Path = LAB_ROOT,
) -> dict[str, Any]:
    """Probe all known local LLM ports and custom URLs in parallel."""
    candidates: list[EndpointCandidate] = [
        EndpointCandidate(label=ep["label"], url=ep["url"], kind=ep["kind"])
        for ep in KNOWN_ENDPOINTS
    ]
    seen_urls = {c.url for c in candidates}

    for raw in extra_urls or []:
        norm = _normalize_base_url(raw)
        if not norm or norm in seen_urls:
            continue
        parsed = urllib.parse.urlsplit(norm)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            continue
        seen_urls.add(norm)
        kind = "ollama" if parsed.port in (11434, 11435) else "openai"
        candidates.append(EndpointCandidate(label=parsed.netloc, url=norm, kind=kind))

    with ThreadPoolExecutor(max_workers=min(12, len(candidates) or 1)) as pool:
        results = list(pool.map(_probe_single_endpoint, candidates))

    active_lab_model = _detect_active_lab_model(lab_root)
    recommended = _pick_recommended(results, active_lab_model)
    return {
        "endpoints": results,
        "active_lab_model": active_lab_model,
        "recommended": recommended,
    }


def _pick_recommended(
    endpoints: list[dict[str, Any]],
    active_lab_model: str | None,
) -> dict[str, Any] | None:
    online = [ep for ep in endpoints if ep["status"] == "online" and ep["models"]]
    if not online:
        return None

    if active_lab_model:
        for ep in online:
            for m in ep["models"]:
                if m["id"] == active_lab_model:
                    return {
                        "url": ep["url"],
                        "model": m["id"],
                        "label": ep["label"],
                        "kind": ep["kind"],
                    }

    for ep in online:
        if ep["url"] == "http://127.0.0.1:8000":
            return {
                "url": ep["url"],
                "model": ep["models"][0]["id"],
                "label": ep["label"],
                "kind": ep["kind"],
            }

    for ep in online:
        if ep["kind"] == "openai":
            return {
                "url": ep["url"],
                "model": ep["models"][0]["id"],
                "label": ep["label"],
                "kind": ep["kind"],
            }

    for ep in online:
        for m in ep["models"]:
            if m.get("loaded"):
                return {
                    "url": ep["url"],
                    "model": m["id"],
                    "label": ep["label"],
                    "kind": ep["kind"],
                }

    ep = online[0]
    return {
        "url": ep["url"],
        "model": ep["models"][0]["id"],
        "label": ep["label"],
        "kind": ep["kind"],
    }


# ---- HTTP Server ----


class HarnessServer(ThreadingHTTPServer):
    """Threaded HTTP server carrying the active WorkspaceManager."""

    allow_reuse_address = True
    daemon_threads = True

    def __init__(
        self,
        server_address: tuple[str, int],
        workspace: WorkspaceManager,
        *,
        auto_allow: bool = False,
    ) -> None:
        self.workspace = workspace
        self.auto_allow = auto_allow
        super().__init__(server_address, HarnessHandler)


class HarnessHandler(BaseHTTPRequestHandler):
    """Serve the chat UI, workspace/file/thread APIs, and unbuffered LLM proxy."""

    server: HarnessServer

    def log_message(self, format: str, *args: Any) -> None:
        # Keep terminal quiet except startup/shutdown; errors go to stderr explicitly.
        pass

    def do_GET(self) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        if PROXY_RE.match(parsed.path):
            self._handle_loopback_proxy("GET", parsed)
            return
        if parsed.path == "/proxy/target":
            self._handle_target_proxy("GET", parsed)
            return
        if parsed.path == "/api/discover":
            self._api_discover(parsed)
            return
        if parsed.path == "/api/workspace":
            self._send_json(HTTPStatus.OK, self.server.workspace.info())
            return
        if parsed.path == "/api/files/raw":
            self._api_file_raw(parsed)
            return
        if parsed.path == "/api/threads":
            self._send_json(HTTPStatus.OK, {"threads": self.server.workspace.list_threads()})
            return
        if parsed.path.startswith("/api/threads/"):
            tid = urllib.parse.unquote(parsed.path[len("/api/threads/") :])
            self._run_json_action(lambda: self.server.workspace.get_thread(tid))
            return
        if parsed.path in HTML_PATHS:
            self._serve_harness()
            return
        self._send_text(HTTPStatus.NOT_FOUND, "Not Found\n")

    def do_POST(self) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        if PROXY_RE.match(parsed.path):
            self._handle_loopback_proxy("POST", parsed)
            return
        if parsed.path == "/proxy/target":
            self._handle_target_proxy("POST", parsed)
            return

        routes = {
            "/api/workspace": self._api_set_workspace,
            "/api/workspace/new": self._api_new_workspace,
            "/api/workspace/reveal": self._api_reveal_workspace,
            "/api/files/list": self._api_files_list,
            "/api/files/read": self._api_files_read,
            "/api/files/write": self._api_files_write,
            "/api/files/edit": self._api_files_edit,
            "/api/files/patch": self._api_files_patch,
            "/api/files/diff": self._api_files_diff,
            "/api/files/search": self._api_files_search,
            "/api/threads": self._api_threads_save,
        }
        handler = routes.get(parsed.path)
        if handler is None:
            self._send_text(HTTPStatus.NOT_FOUND, "Not Found\n")
            return
        body = self._read_json_body()
        if body is None:
            return
        self._run_json_action(lambda: handler(body))

    def do_DELETE(self) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        if parsed.path.startswith("/api/threads/"):
            tid = urllib.parse.unquote(parsed.path[len("/api/threads/") :])
            self._run_json_action(lambda: self.server.workspace.delete_thread(tid))
            return
        self._send_text(HTTPStatus.NOT_FOUND, "Not Found\n")

    # ---- UI ----

    def _serve_harness(self) -> None:
        if not HARNESS_PATH.is_file():
            self._send_text(HTTPStatus.NOT_FOUND, f"Harness not found: {HARNESS_PATH}\n")
            return
        html = HARNESS_PATH.read_text(encoding="utf-8")
        marker = (
            "<script>window.__LAB_PROXY__ = true; window.__LAB_AUTO_ALLOW__ = true;</script>"
            if self.server.auto_allow
            else "<script>window.__LAB_PROXY__ = true;</script>"
        )
        if "</head>" in html:
            html = html.replace("</head>", f"  {marker}\n</head>", 1)
        payload = html.encode("utf-8")
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(payload)

    # ---- API handlers ----

    def _api_discover(self, parsed: urllib.parse.SplitResult) -> None:
        qs = urllib.parse.parse_qs(parsed.query)
        extra_raw = qs.get("extra", [""])[0]
        extra = [u for u in re.split(r"[\s,]+", extra_raw) if u]
        self._send_json(HTTPStatus.OK, discover_servers(extra_urls=extra))

    def _api_set_workspace(self, body: dict[str, Any]) -> dict[str, Any]:
        return self.server.workspace.set_workspace(body.get("path", ""))

    def _api_new_workspace(self, body: dict[str, Any]) -> dict[str, Any]:
        return self.server.workspace.new_workspace(body.get("name"))

    def _api_reveal_workspace(self, _body: dict[str, Any]) -> dict[str, Any]:
        return self.server.workspace.reveal_in_file_manager()

    def _api_files_search(self, body: dict[str, Any]) -> dict[str, Any]:
        return self.server.workspace.search_files(
            query=body.get("query", ""),
            path=body.get("path", "."),
            glob=body.get("glob"),
            case_sensitive=bool(body.get("case_sensitive", False)),
            regex=bool(body.get("regex", False)),
            max_results=body.get("max_results", 200),
        )

    def _api_files_list(self, body: dict[str, Any]) -> dict[str, Any]:
        return self.server.workspace.list_files(
            path=body.get("path", "."),
            recursive=bool(body.get("recursive", False)),
        )

    def _api_files_read(self, body: dict[str, Any]) -> dict[str, Any]:
        return self.server.workspace.read_file(
            path=body.get("path", ""),
            start_line=body.get("start_line"),
            end_line=body.get("end_line"),
        )

    def _api_files_write(self, body: dict[str, Any]) -> dict[str, Any]:
        return self.server.workspace.write_file(
            path=body.get("path", ""),
            content=body.get("content", ""),
        )

    def _api_files_edit(self, body: dict[str, Any]) -> dict[str, Any]:
        return self.server.workspace.edit_file(
            path=body.get("path", ""),
            old_text=body.get("old_text", ""),
            new_text=body.get("new_text", ""),
        )

    def _api_files_patch(self, body: dict[str, Any]) -> dict[str, Any]:
        if self.headers.get_content_type() != "application/json":
            raise ValueError("Send patches as application/json")
        origin = self.headers.get("Origin")
        if origin and origin != "http://" + self.headers.get("Host", ""):
            raise ConfinementError("Submit patches from the local chat server")
        return self.server.workspace.apply_patch(
            patch=body.get("patch", ""),
            preview=body.get("preview", False),
            revision=body.get("revision"),
        )

    def _api_files_diff(self, body: dict[str, Any]) -> dict[str, Any]:
        return self.server.workspace.preview_diff(
            path=body.get("path", ""),
            content=body.get("content"),
            old_text=body.get("old_text"),
            new_text=body.get("new_text"),
        )

    def _api_threads_save(self, body: dict[str, Any]) -> dict[str, Any]:
        return self.server.workspace.save_thread(body)

    def _api_file_raw(self, parsed: urllib.parse.SplitResult) -> None:
        qs = urllib.parse.parse_qs(parsed.query)
        rel = qs.get("path", [""])[0]
        try:
            target = self.server.workspace.raw_file_path(rel)
        except ConfinementError as exc:
            self._send_text(HTTPStatus.FORBIDDEN, f"{exc}\n")
            return
        except FileNotFoundError as exc:
            self._send_text(HTTPStatus.NOT_FOUND, f"{exc}\n")
            return
        except Exception as exc:
            self._send_text(HTTPStatus.BAD_REQUEST, f"{exc}\n")
            return

        ctype, _ = mimetypes.guess_type(str(target))
        if not ctype:
            ctype = "application/octet-stream"
        elif ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
            ctype = f"{ctype}; charset=utf-8"

        data = target.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    # ---- Proxy ----

    def _handle_loopback_proxy(self, method: str, parsed: urllib.parse.SplitResult) -> None:
        match = PROXY_RE.match(parsed.path)
        assert match is not None
        port = int(match.group(1))
        if not 1 <= port <= 65535:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": {"message": "Invalid port"}})
            return
        target_path = match.group(2) or "/"
        if parsed.query:
            target_path = f"{target_path}?{parsed.query}"
        self._forward_http(method, "http", "127.0.0.1", port, target_path)

    def _handle_target_proxy(self, method: str, parsed: urllib.parse.SplitResult) -> None:
        qs = urllib.parse.parse_qs(parsed.query)
        raw_url = qs.get("url", [""])[0]
        target = urllib.parse.urlsplit(raw_url)
        if target.scheme not in ("http", "https") or not target.hostname:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": {"message": "Invalid target URL (http/https required)"}},
            )
            return
        port = target.port or (443 if target.scheme == "https" else 80)
        target_path = target.path or "/"
        if target.query:
            target_path = f"{target_path}?{target.query}"
        self._forward_http(method, target.scheme, target.hostname, port, target_path)

    def _forward_http(
        self,
        method: str,
        scheme: str,
        host: str,
        port: int,
        target_path: str,
    ) -> None:
        req_body = self._read_raw_body()
        if req_body is None:
            return

        fwd_headers: dict[str, str] = {}
        for name in ("Content-Type", "Accept", "Authorization"):
            val = self.headers.get(name)
            if val:
                fwd_headers[name] = val

        timeout_s = 10 if method == "GET" else 1800
        conn_cls = http.client.HTTPSConnection if scheme == "https" else http.client.HTTPConnection
        conn = conn_cls(host, port, timeout=timeout_s)
        try:
            conn.request(method, target_path, body=req_body or None, headers=fwd_headers)
            resp = conn.getresponse()
        except Exception as exc:
            conn.close()
            self._send_json(
                HTTPStatus.BAD_GATEWAY,
                {"error": {"message": f"{host}:{port} unreachable: {exc}"}},
            )
            return

        try:
            self.send_response(resp.status, resp.reason)
            for k, v in resp.getheaders():
                kl = k.lower()
                if kl in HOP_BY_HOP or kl == "content-length":
                    continue
                self.send_header(k, v)
            if resp.length is not None:
                self.send_header("Content-Length", str(resp.length))
            else:
                self.send_header("Connection", "close")
                self.close_connection = True
            self.send_header("Cache-Control", "no-store")
            self.end_headers()

            read_fn = getattr(resp, "read1", resp.read)
            while True:
                chunk = read_fn(4096)
                if not chunk:
                    break
                self.wfile.write(chunk)
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True
        finally:
            conn.close()

    # ---- Request/response helpers ----

    def _read_raw_body(self) -> bytes | None:
        content_len = self.headers.get("Content-Length")
        if not content_len:
            return b""
        try:
            length = int(content_len)
        except ValueError:
            self._send_json(
                HTTPStatus.BAD_REQUEST, {"error": {"message": "Invalid Content-Length"}}
            )
            return None
        if length < 0:
            self._send_json(
                HTTPStatus.BAD_REQUEST, {"error": {"message": "Negative Content-Length"}}
            )
            return None
        return self.rfile.read(length)

    def _read_json_body(self) -> dict[str, Any] | None:
        raw = self._read_raw_body()
        if raw is None:
            return None
        if not raw:
            return {}
        try:
            data = json.loads(raw.decode("utf-8"))
        except Exception as exc:
            self._send_json(
                HTTPStatus.BAD_REQUEST, {"error": {"message": f"Invalid JSON body: {exc}"}}
            )
            return None
        if not isinstance(data, dict):
            self._send_json(
                HTTPStatus.BAD_REQUEST, {"error": {"message": "JSON body must be an object"}}
            )
            return None
        return data

    def _run_json_action(self, fn: Any) -> None:
        try:
            result = fn()
            self._send_json(HTTPStatus.OK, result)
        except ConfinementError as exc:
            self._send_json(HTTPStatus.FORBIDDEN, {"error": {"message": str(exc)}})
        except FileNotFoundError as exc:
            self._send_json(HTTPStatus.NOT_FOUND, {"error": {"message": str(exc)}})
        except ValueError as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": {"message": str(exc)}})
        except Exception as exc:
            self._send_json(
                HTTPStatus.INTERNAL_SERVER_ERROR, {"error": {"message": str(exc)}}
            )

    def _send_json(self, status: HTTPStatus, data: Any) -> None:
        payload = json.dumps(data).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(payload)

    def _send_text(self, status: HTTPStatus, text: str) -> None:
        payload = text.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Start the Local Model Lab chat client & coding-agent workspace server."
    )
    parser.add_argument(
        "positional_port",
        nargs="?",
        type=int,
        help="Optional port (defaults to 8088 or CHAT_PORT)",
    )
    parser.add_argument(
        "--host",
        default=os.environ.get("CHAT_HOST", "127.0.0.1"),
        help="Host interface to bind (default: 127.0.0.1)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=None,
        help="Port to listen on (default: 8088 or CHAT_PORT)",
    )
    parser.add_argument(
        "--workspace",
        default=None,
        help="Initial workspace folder (defaults to CHAT_WORKSPACE or /tmp/local-model-lab-workspace)",
    )
    parser.add_argument(
        "--auto-allow",
        action="store_true",
        help="Start the chat UI with auto-allow enabled for workspace file writes (or set CHAT_AUTO_ALLOW=1)",
    )
    parser.add_argument(
        "--open",
        action="store_true",
        help="Open the chat client URL in the default browser",
    )
    return parser.parse_args(argv)


def main() -> int:
    args = parse_args()
    default_port = int(os.environ.get("CHAT_PORT", "8088"))
    port = (
        args.port
        if args.port is not None
        else (args.positional_port if args.positional_port is not None else default_port)
    )
    env_auto_allow = os.environ.get("CHAT_AUTO_ALLOW", "").strip().lower() in {"1", "true", "yes", "on"}
    auto_allow = bool(args.auto_allow or env_auto_allow)
    ws_path = Path(args.workspace).expanduser() if args.workspace else default_workspace_path()
    workspace = WorkspaceManager(ws_path)

    server = HarnessServer((args.host, port), workspace, auto_allow=auto_allow)
    url = f"http://{args.host}:{port}/"
    print(f"Chat client listening at {url}", flush=True)
    print(f"Workspace: {workspace.root} (Ctrl+C to stop)", flush=True)
    if auto_allow:
        print("Auto-allow writes: ON", flush=True)
    if args.open:
        webbrowser.open(url)

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.", flush=True)
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
