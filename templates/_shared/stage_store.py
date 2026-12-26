"""Local, serial storage. The state rename is the sole accounting commit.

The root marker witnesses both sides of an in-flight rename. Only an exactly
identified state may be reopened. Inspection and replay never publish anything.
"""

from __future__ import annotations

import os
import re
import stat
import sys
import time
from collections.abc import Callable
from contextlib import ExitStack
from hashlib import sha256
from pathlib import Path
from typing import Any, Protocol

JSON = dict[str, Any]
MARKER = ".looptimum-stage.json"
STATE = "bo_state.json"
VIEW = "stage_view.json"
LIMIT = 32 * 1024 * 1024


class _Protocol(Protocol):
    def encode(self, obj: Any, /) -> bytes: ...
    def decode(self, raw: bytes, /) -> JSON: ...
    def transition(self, ledger: JSON | None, request: JSON, /) -> tuple[JSON | None, JSON]: ...


def _identity(info: os.stat_result) -> str:
    return f"{info.st_dev}:{info.st_ino}"


def _regular(info: os.stat_result) -> str:
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > LIMIT:
        raise ValueError("Expected a bounded regular stage file without aliases")
    return _identity(info)


def _read(directory: int, name: str) -> tuple[str, bytes]:
    identity = _regular(os.stat(name, dir_fd=directory, follow_symlinks=False))
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(name, flags, dir_fd=directory), "rb") as stream:
        raw = stream.read(LIMIT + 1)
        if len(raw) > LIMIT or _regular(os.fstat(stream.fileno())) != identity:
            raise ValueError("Replaced or oversized stage file")
    return identity, raw


def _lock(directory: int) -> None:
    import fcntl

    deadline = time.monotonic() + 5
    while True:
        try:
            fcntl.flock(directory, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except BlockingIOError:
            if time.monotonic() >= deadline:
                raise TimeoutError("Stage root is busy") from None
            time.sleep(0.01)


def _directory(stack: ExitStack, path: Path | str, parent: int | None = None) -> int:
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
    stack.callback(os.close, fd)
    return fd


def _canonical(path: Path) -> Path:
    path = path.absolute()
    if sys.platform == "darwin" and path.parts[1:2] in {("tmp",), ("var",)}:
        path = Path("/private", *path.parts[1:])
    if path.resolve(strict=True) != path:
        raise ValueError("Stage project root must not be an alias")
    for parent in path.parents:
        for name in (MARKER, ".looptimum-allocation.json", "bo_config.json", "state/bo_state.json"):
            if os.path.lexists(parent / name):
                raise ValueError("Stage project must not be nested in another controller")
    return path


def _hash(data: bytes) -> str:
    return sha256(data).hexdigest()


class _Store:
    def __init__(self, path: Path, protocol: _Protocol, stack: ExitStack) -> None:
        self.path = _canonical(path)
        self.protocol = protocol
        self.stack = stack
        self.root = _directory(stack, self.path)
        _lock(self.root)
        self.root_id = _identity(os.fstat(self.root))
        self.directory: int
        self.marker: tuple[str, bytes]
        self.state: tuple[str, bytes] | None = None
        self.view: tuple[str, bytes] | None = None
        self.orphan: tuple[int, str, str, str] | None = None
        self.pending = False
        self.view_status = "missing"

    def _open_state(self) -> None:
        self.directory = _directory(self.stack, "state", self.root)
        if os.fstat(self.directory).st_dev != os.fstat(self.root).st_dev:
            raise ValueError("Stage directories must share a filesystem")

    def _guard(self) -> None:
        if (
            _identity(self.path.lstat()) != self.root_id
            or _identity((self.path / "state").lstat()) != _identity(os.fstat(self.directory))
            or self.marker != _read(self.root, MARKER)
            or (self.state is not None and self.state != _read(self.directory, STATE))
            or (self.state is None and STATE in os.listdir(self.directory))
            or (self.view is not None and self.view != _read(self.directory, VIEW))
            or (self.view is None and VIEW in os.listdir(self.directory))
        ):
            raise ValueError("Stage files changed during transaction")

    def _temporary(self, name: str) -> str:
        # Bind unpublished components to one durable marker and one destination.
        return ".stage-tmp-" + _hash(self.marker[1] + name.encode())[:32]

    def _publish(
        self,
        directory: int,
        name: str,
        payload: bytes | Callable[[str], bytes],
        prepare: Callable[[str, str], None] | None = None,
    ) -> tuple[str, bytes]:
        temp = self._temporary(name)
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
        with os.fdopen(os.open(temp, flags, 0o600, dir_fd=directory), "wb") as stream:
            identity = _regular(os.fstat(stream.fileno()))
            data = payload(identity) if callable(payload) else payload
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        if prepare is not None:
            prepare(temp, identity)
        self._guard()
        if _read(directory, temp) != (identity, data):
            raise ValueError("Stage temporary changed during publication")
        os.replace(temp, name, src_dir_fd=directory, dst_dir_fd=directory)
        os.fsync(directory)
        return identity, data

    def _stamp(self, identity: str, head: JSON) -> bytes:
        stamp = {
            "version": 1,
            "root": self.root_id,
            "directory": _identity(os.fstat(self.directory)),
            "marker": identity,
            "head": head,
        }
        return self.protocol.encode({**stamp, "sha256": _hash(self.protocol.encode(stamp))})

    def _witness(self, head: JSON) -> None:
        self.marker = self._publish(self.root, MARKER, lambda identity: self._stamp(identity, head))

    def _project(self, ledger: JSON) -> bytes:
        _, report = self.protocol.transition(ledger, {"version": 1, "operation": "status"})
        return self.protocol.encode(report)

    def load(self) -> JSON | None:
        entries = set(os.listdir(self.root))
        if not entries:
            return None
        root_extras = entries - {MARKER, "state"}
        if not {MARKER, "state"} <= entries:
            raise ValueError("Expected a fresh empty directory or an intact stage root")
        self._open_state()
        self.marker = _read(self.root, MARKER)
        head = self.protocol.decode(self.marker[1]).get("head")
        if not isinstance(head, dict) or self.marker[1] != self._stamp(self.marker[0], head):
            raise ValueError("Unrecognized stage marker or redirected root")
        self.state = _read(self.directory, STATE)
        identity, raw = self.state
        stored = self.protocol.decode(raw)
        if self.protocol.encode(stored) != raw or stored.pop("schema_version", None) != "0.7.0":
            raise ValueError("Unsupported or noncanonical stage state")
        view = self._project(stored)
        actual = {"id": identity, "sha256": _hash(raw), "view": _hash(view)}
        current, prepared = head.get("current"), head.get("prepared")
        if not isinstance(current, dict) or actual not in (current, prepared):
            raise ValueError("Stage state does not match its last durable witness")
        self.pending = prepared is not None
        entries = set(os.listdir(self.directory))
        extras = entries - {STATE, VIEW}
        if VIEW in entries:
            self.view = _read(self.directory, VIEW)
            if self.view[1] == view:
                self.view_status = "current"
            elif _hash(self.view[1]) in (current["view"], head.get("prior_view")):
                self.view_status = "stale"
            else:
                raise ValueError("Unrecognized stage projection")
        if root_extras or extras:
            self._check_interruption(root_extras, extras, head, actual, view)
        self._guard()
        return stored

    def _check_interruption(
        self,
        root_extras: set[str],
        extras: set[str],
        head: JSON,
        actual: JSON,
        view: bytes,
    ) -> None:
        # Never treat an arbitrary leftover as a source of truth. A prepared
        # state must match the durable witness. A derived file is accepted only
        # when it is exactly reproducible from the witnessed ledger.
        if len(extras) + len(root_extras) != 1:
            raise ValueError("Unrecognized stage artifacts")
        directory = self.root if root_extras else self.directory
        name = next(iter(extras or root_extras))
        if not re.fullmatch(r"\.stage-tmp-[0-9a-f]{32}", name):
            raise ValueError("Unrecognized stage artifact")
        inode, data = _read(directory, name)
        current, prepared = head["current"], head.get("prepared")
        if root_extras:
            candidates = [self._stamp(inode, {"current": actual})]
            if actual == prepared:
                candidates.append(
                    self._stamp(inode, {"current": actual, "prior_view": current["view"]})
                )
            if (
                name != self._temporary(MARKER)
                or self.view_status != "current"
                or data not in candidates
            ):
                raise ValueError("Unrecognized stage marker temporary")
        elif name == self._temporary(VIEW):
            if data != view or self.view_status == "current":
                raise ValueError("Unrecognized stage view temporary")
        elif (
            actual != current
            or not isinstance(prepared, dict)
            or name != head.get("temporary")
            or inode != prepared.get("id")
            or _hash(data) != prepared.get("sha256")
        ):
            raise ValueError("Unrecognized staged state")
        self.orphan = (directory, name, inode, _hash(data))
        self.pending = True

    def _begin(self) -> None:
        # Even an interruption in init must block an ordinary initializer.
        if _identity(self.path.lstat()) != self.root_id or os.listdir(self.root):
            raise ValueError("Stage initialization requires a fresh root")
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
        with os.fdopen(os.open(MARKER, flags, 0o600, dir_fd=self.root), "wb") as stream:
            stream.write(b'{"initializing":true}')
            stream.flush()
            os.fsync(stream.fileno())
        os.fsync(self.root)
        self.marker = _read(self.root, MARKER)
        os.mkdir("state", 0o700, dir_fd=self.root)
        os.fsync(self.root)
        self._open_state()

    def commit(self, ledger: JSON) -> None:
        raw = self.protocol.encode({"schema_version": "0.7.0", **ledger})
        view = self._project(ledger)
        if max(len(view), len(raw)) > LIMIT:
            raise ValueError("Stage size limit exceeded")
        if self.state is None:
            self._begin()
        old, previous = self.state, self.view
        current: JSON = {}
        if old is not None and previous is not None:
            current = {"id": old[0], "sha256": _hash(old[1]), "view": _hash(previous[1])}

        def prepare(name: str, identity: str) -> None:
            if current:
                self._witness(
                    {
                        "current": current,
                        "temporary": name,
                        "prepared": {"id": identity, "sha256": _hash(raw), "view": _hash(view)},
                    }
                )

        self.state = self._publish(self.directory, STATE, raw, prepare)
        head = {"current": {"id": self.state[0], "sha256": _hash(raw), "view": _hash(view)}}
        if not current:
            self._witness(head)
        self.view = self._publish(self.directory, VIEW, view)
        if current:
            self._witness({**head, "prior_view": current["view"]})
        self.view_status = "current"

    def repair(self, ledger: JSON) -> None:
        self._guard()
        if self.state is None:
            raise ValueError("No state to repair")
        view = self._project(ledger)
        if self.orphan is not None:
            directory, name, expected_id, expected_hash = self.orphan
            identity, raw = _read(directory, name)
            if identity != expected_id or _hash(raw) != expected_hash:
                raise ValueError("Prepared stage file changed before repair")
            os.unlink(name, dir_fd=directory)
            os.fsync(directory)
        os.fsync(self.directory)
        if self.view_status != "current":
            self.view = self._publish(self.directory, VIEW, view)
        self._witness(
            {"current": {"id": self.state[0], "sha256": _hash(self.state[1]), "view": _hash(view)}}
        )
        self.pending = False
        self.view_status = "current"


def execute(root: Path, request: JSON, protocol: _Protocol) -> JSON:
    if os.name != "posix":
        raise OSError("Stage storage requires POSIX directory locking and sync")
    with ExitStack() as stack:
        store = _Store(root, protocol, stack)
        previous = store.load()
        ledger, result = protocol.transition(previous, request)
        if ledger is None:
            raise ValueError("Expected a stage ledger operation")
        incomplete = store.pending or store.view_status != "current"
        if request["operation"] == "repair" and incomplete:
            store.repair(ledger)
        elif previous is None or protocol.encode(previous) != protocol.encode(ledger):
            if previous is not None and incomplete:
                raise ValueError("Repair the stage before making another transition")
            store.commit(ledger)
        repair_required = store.pending or store.view_status != "current"
        if repair_required:
            result = {**result, "counts": {**result["counts"], "allocatable": 0}}
        return {
            **result,
            "view_status": store.view_status,
            "repair_required": repair_required,
        }
