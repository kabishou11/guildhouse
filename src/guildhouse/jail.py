"""Read-only filesystem tools confined to a workspace.

Every file read walks the path one component at a time with ``O_NOFOLLOW`` so a
symlink anywhere below the workspace root is refused rather than followed.
Directory listings and content search never descend into symlinked directories,
never read symlinks, and search skips sensitive files entirely (reading those
requires an explicit approval).
"""

from __future__ import annotations

import errno
import os
import re
import stat
import time
from collections.abc import Iterator
from dataclasses import dataclass

import regex as _regex

from .policy import (
    IGNORED_DIRS,
    PolicyError,
    is_sensitive_path,
    is_within_prefix,
    normalize_rel_path,
    scope_allows,
)

MAX_READ_BYTES = 256 * 1024
MAX_READ_LINES = 400
MAX_LINE_CHARS = 600
MAX_SEARCH_FILE_BYTES = 512 * 1024
MAX_SEARCH_FILES = 4000
MAX_LIST_FILES = 3000
MAX_WALK_DIRS = 20000
MAX_HITS = 50
MAX_SEARCH_SECONDS = 2.0
MAX_SEARCH_TOTAL_BYTES = 32 * 1024 * 1024
REGEX_LINE_TIMEOUT_S = 0.05


class JailError(Exception):
    pass


@dataclass
class ReadResult:
    path: str
    text: str
    raw: str
    start_line: int
    end_line: int
    total_lines: int


def _open_beneath(root: str, parts: list[str]) -> int:
    directory_flag = getattr(os, "O_DIRECTORY", 0)
    nofollow = getattr(os, "O_NOFOLLOW", 0)
    root_fd = os.open(root, os.O_RDONLY | directory_flag)
    cur = root_fd
    try:
        for idx, part in enumerate(parts):
            try:
                st = os.lstat(part, dir_fd=cur)
            except FileNotFoundError as exc:
                raise JailError("file or directory does not exist") from exc
            except OSError as exc:
                raise JailError(f"cannot inspect path: {exc.strerror}") from exc
            if stat.S_ISLNK(st.st_mode):
                raise JailError(f"refusing to follow symlink at '{part}'")
            flags = os.O_RDONLY | nofollow
            if idx < len(parts) - 1:
                flags |= directory_flag
            try:
                nxt = os.open(part, flags, dir_fd=cur)
            except OSError as exc:
                if exc.errno in (errno.ELOOP, errno.EMLINK):
                    raise JailError(f"refusing to follow symlink at '{part}'") from exc
                if exc.errno == errno.ENOENT:
                    raise JailError("file or directory does not exist") from exc
                if exc.errno in (errno.ENOTDIR, errno.EISDIR):
                    raise JailError("path has an unexpected file type") from exc
                if exc.errno == errno.EACCES:
                    raise JailError("permission denied") from exc
                raise JailError(f"cannot open path: {exc.strerror}") from exc
            if idx == 0:
                os.close(root_fd)
                root_fd = -1
            else:
                os.close(cur)
            cur = nxt
        return cur
    except BaseException:
        if cur > 0 and cur != root_fd:
            os.close(cur)
        if root_fd >= 0:
            os.close(root_fd)
        raise


def _read_rel_bytes(root: str, rel: str, max_bytes: int) -> bytes:
    parts = rel.split("/")
    fd = _open_beneath(root, parts)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise JailError("not a regular file")
        if st.st_size > max_bytes:
            raise JailError(f"file is too large ({st.st_size} bytes > {max_bytes} limit)")
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise JailError(f"file exceeds the {max_bytes} byte limit")
            chunks.append(chunk)
        return b"".join(chunks)
    finally:
        os.close(fd)


def _looks_binary(data: bytes) -> bool:
    return b"\x00" in data[:8192]


def walk_files(
    root: str,
    allowed_paths: list[str],
    prefix: str = ".",
    *,
    limit: int = MAX_LIST_FILES,
    deadline_s: float | None = None,
) -> Iterator[tuple[str, int]]:
    """Yield (relative posix path, size) for regular, non-symlink files in scope.

    The traversal is bounded by a directory cap and an optional deadline so a worker
    thread can never stay busy long after its caller times out (empty-directory trees
    yield no files, so entry limits alone do not bound the walk).
    """
    root = os.path.abspath(root)
    visited = 0
    deadline = (time.monotonic() + deadline_s) if deadline_s is not None else None
    walked_dirs = 0
    for dirpath, dirnames, filenames in os.walk(root, topdown=True, followlinks=False):
        walked_dirs += 1
        if walked_dirs > MAX_WALK_DIRS or (deadline is not None and time.monotonic() > deadline):
            raise JailError(f"filesystem traversal exceeded its budget ({MAX_WALK_DIRS} directories / {deadline_s}s); narrow the path")
        rel_dir = os.path.relpath(dirpath, root).replace(os.sep, "/")
        rel_dir = "." if rel_dir == "." else rel_dir
        kept_dirs: list[str] = []
        for d in sorted(dirnames):
            if d in IGNORED_DIRS:
                continue
            full = os.path.join(dirpath, d)
            if os.path.islink(full):
                continue
            child_rel = d if rel_dir == "." else f"{rel_dir}/{d}"
            # Descend only if some allowed scope or the requested prefix could live below it.
            if not (scope_allows(allowed_paths, child_rel) or _prefix_may_contain(child_rel, prefix)):
                continue
            kept_dirs.append(d)
        dirnames[:] = kept_dirs
        for name in sorted(filenames):
            full = os.path.join(dirpath, name)
            if os.path.islink(full) or not os.path.isfile(full):
                continue
            rel = name if rel_dir == "." else f"{rel_dir}/{name}"
            if not scope_allows(allowed_paths, rel):
                continue
            if not is_within_prefix(rel, prefix):
                continue
            visited += 1
            if visited > limit:
                return
            try:
                st = os.lstat(full)
            except OSError:
                continue
            if stat.S_ISREG(st.st_mode):
                yield rel, st.st_size


def _prefix_may_contain(dir_rel: str, prefix: str) -> bool:
    if prefix == ".":
        return True
    return prefix.startswith(dir_rel + "/") or dir_rel.startswith(prefix + "/")


def list_files(root: str, allowed_paths: list[str], prefix: str = ".", limit: int = 100, deadline_s: float | None = None) -> tuple[list[dict], bool]:
    """Return (entries, truncated) for files in scope under ``prefix``."""
    prefix = normalize_rel_path(prefix)
    if not scope_allows(allowed_paths, prefix):
        raise PolicyError(f"path '{prefix}' is outside this run's scope")
    limit = max(1, min(int(limit), 200))
    entries = list(walk_files(root, allowed_paths, prefix=prefix, limit=MAX_LIST_FILES, deadline_s=deadline_s))
    entries.sort(key=lambda item: item[0])
    truncated = len(entries) > limit
    entries = entries[:limit]
    return [{"path": p, "size": s} for p, s in entries], truncated


def read_file(root: str, allowed_paths: list[str], path: str, start_line: int | None = None, end_line: int | None = None) -> ReadResult:
    rel = normalize_rel_path(path, allow_dot=False)
    if not scope_allows(allowed_paths, rel):
        raise PolicyError(f"path '{rel}' is outside this run's scope")
    try:
        data = _read_rel_bytes(root, rel, MAX_READ_BYTES)
    except JailError:
        raise
    if _looks_binary(data):
        raise JailError("binary files cannot be read as text")
    text = data.decode("utf-8", errors="replace")
    lines = text.splitlines()
    total = len(lines)
    if total == 0:
        lines = [""]
        total = 1
    start = max(1, int(start_line or 1))
    if start > total:
        raise JailError(f"start_line {start} is beyond the end of the file ({total} lines)")
    requested_end = int(end_line) if end_line is not None else min(total, start + 199)
    if requested_end < start:
        raise JailError("end_line must be greater than or equal to start_line")
    end = min(total, requested_end, start + MAX_READ_LINES - 1)
    selected = lines[start - 1 : end]
    formatted_lines = []
    for offset, line in enumerate(selected):
        shown = line if len(line) <= MAX_LINE_CHARS else line[:MAX_LINE_CHARS] + " …[line truncated]"
        formatted_lines.append(f"{start + offset:4d} | {shown}")
    raw = "\n".join(selected)
    body = f"{rel} (lines {start}-{end} of {total})\n" + "\n".join(formatted_lines)
    return ReadResult(path=rel, text=body, raw=raw, start_line=start, end_line=end, total_lines=total)


def search_text(
    root: str,
    allowed_paths: list[str],
    query: str,
    prefix: str = ".",
    regex: bool = False,
    max_hits: int = 20,
    deadline_s: float | None = None,
) -> dict:
    prefix = normalize_rel_path(prefix)
    if not scope_allows(allowed_paths, prefix):
        raise PolicyError(f"path '{prefix}' is outside this run's scope")
    query = (query or "").strip()
    if not query:
        raise PolicyError("query must not be empty")
    if len(query) > 200:
        raise PolicyError("query is too long (max 200 characters)")
    max_hits = max(1, min(int(max_hits), MAX_HITS))
    if regex:
        try:
            # The third-party `regex` engine supports per-call timeouts, which rules out
            # runaway backtracking from model-supplied patterns (ReDoS).
            pattern = _regex.compile(query)
        except _regex.error as exc:
            raise PolicyError(f"invalid regular expression: {exc}") from exc

        def matcher(line: str) -> _regex.Match | None:
            try:
                return pattern.search(line, timeout=REGEX_LINE_TIMEOUT_S)
            except TimeoutError as exc:
                raise PolicyError("regular expression timed out on a line — simplify the pattern") from exc

    else:

        def matcher(line: str):
            return re.search(re.escape(query), line, flags=re.IGNORECASE)

    hits: list[dict] = []
    files_scanned = 0
    skipped_sensitive = 0
    truncated = False
    time_limited = False
    bytes_scanned = 0
    started = time.monotonic()
    for rel, size in walk_files(root, allowed_paths, prefix=prefix, limit=MAX_SEARCH_FILES, deadline_s=deadline_s):
        if time.monotonic() - started > MAX_SEARCH_SECONDS or bytes_scanned > MAX_SEARCH_TOTAL_BYTES:
            truncated = True
            time_limited = True
            break
        if is_sensitive_path(rel):
            skipped_sensitive += 1
            continue
        if size > MAX_SEARCH_FILE_BYTES:
            continue
        try:
            data = _read_rel_bytes(root, rel, MAX_SEARCH_FILE_BYTES)
        except JailError:
            continue
        if _looks_binary(data):
            continue
        files_scanned += 1
        bytes_scanned += len(data)
        for lineno, line in enumerate(data.decode("utf-8", errors="replace").splitlines(), start=1):
            if (lineno & 127) == 0 and time.monotonic() - started > MAX_SEARCH_SECONDS:
                truncated = True
                time_limited = True
                break
            m = matcher(line)
            if m is None:
                continue
            text = line.strip()
            if len(text) > 240:
                lo = max(0, m.start() - 100)
                hi = min(len(line), m.end() + 100)
                text = ("…" if lo > 0 else "") + line[lo:hi].strip() + ("…" if hi < len(line) else "")
            hits.append({"path": rel, "line": lineno, "text": text})
            if len(hits) >= max_hits:
                truncated = True
                break
        if truncated:
            break
    return {
        "query": query,
        "hits": hits,
        "files_scanned": files_scanned,
        "skipped_sensitive_files": skipped_sensitive,
        "truncated": truncated,
        "time_limited": time_limited,
        "bytes_scanned": bytes_scanned,
    }
