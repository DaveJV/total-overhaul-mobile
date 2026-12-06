"""Synthetic adb client for transport tests.  Never talks to a real device.

A JSON state file (``FAKE_ADB_STATE``) models device rows, identity properties,
a filesystem, free space and fault injection.  Every invocation is appended to
``FAKE_ADB_LOG`` as one JSON line so tests can assert routing, argv budgets,
stdin use and the absence of ``ANDROID_SERIAL``.

Supported surface (deliberately small, matching the transport backend):

* ``devices -l``, ``version``, ``getprop``, ``push``, ``pull``
* ``shell`` with ``test``, ``ls``, ``mkdir``, ``mv``, ``rm``, ``cat``,
  ``find -print0``, ``xargs -0 -n``, ``stat``, ``sha256sum``, ``df``, ``echo``

No pairing, no network and no real filesystem outside the state file.
"""

from __future__ import annotations

import hashlib
import json
import os
import shlex
import sys
import time
from pathlib import Path


def load_state() -> dict:
    path = os.environ.get("FAKE_ADB_STATE")
    if not path:
        print("fake adb: FAKE_ADB_STATE is not set", file=sys.stderr)
        raise SystemExit(2)
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def save_state(state: dict) -> None:
    path = os.environ["FAKE_ADB_STATE"]
    temp = path + ".tmp"
    Path(temp).write_text(json.dumps(state), encoding="utf-8")
    os.replace(temp, path)


def log(entry: dict) -> None:
    path = os.environ.get("FAKE_ADB_LOG")
    if not path:
        return
    with open(path, "a", encoding="utf-8", newline="\n") as stream:
        stream.write(json.dumps(entry) + "\n")


def rows(state: dict) -> list[dict]:
    return list(state.get("rows") or [])


def find_row(state: dict, *, transport_id: str | None, serial: str | None) -> dict | None:
    for row in rows(state):
        if transport_id is not None and str(row.get("transport_id")) == transport_id:
            return row
        if serial is not None and row.get("serial") == serial:
            return row
    return None


# -- filesystem -------------------------------------------------------------


def file_hex(state: dict, path: str) -> str:
    return state["files"][path]["data"]


def file_bytes(state: dict, path: str) -> bytes:
    return bytes.fromhex(file_hex(state, path))


def set_file(state: dict, path: str, data: bytes) -> None:
    state.setdefault("files", {})[path] = {"data": data.hex(), "size": len(data)}
    parent = path.rsplit("/", 1)[0]
    while parent and parent != "/":
        add_dir(state, parent)
        parent = parent.rsplit("/", 1)[0]


def add_dir(state: dict, path: str) -> None:
    dirs = state.setdefault("dirs", [])
    if path not in dirs:
        dirs.append(path)


def is_file(state: dict, path: str) -> bool:
    return path in state.get("files", {})


def is_dir(state: dict, path: str) -> bool:
    return path.rstrip("/") in state.get("dirs", [])


def dir_entries(state: dict, path: str) -> list[str]:
    base = path.rstrip("/")
    names: set[str] = set()
    for file_path in state.get("files", {}):
        if file_path.startswith(base + "/"):
            names.add(file_path[len(base) + 1 :].split("/", 1)[0])
    for dir_path in state.get("dirs", []):
        if dir_path.startswith(base + "/"):
            names.add(dir_path[len(base) + 1 :].split("/", 1)[0])
    return sorted(names)


def list_files(state: dict, path: str) -> list[str]:
    base = path.rstrip("/")
    return sorted(
        file_path
        for file_path in state.get("files", {})
        if file_path.startswith(base + "/")
    )


def remove_path(state: dict, path: str) -> bool:
    cleaned = path.rstrip("/")
    removed = False
    if cleaned in state.get("files", {}):
        del state["files"][cleaned]
        removed = True
    for file_path in list(state.get("files", {})):
        if file_path.startswith(cleaned + "/"):
            del state["files"][file_path]
            removed = True
    for dir_path in list(state.get("dirs", [])):
        if dir_path == cleaned or dir_path.startswith(cleaned + "/"):
            state["dirs"].remove(dir_path)
            removed = True
    return removed


def add_bytes(state: dict, size: int) -> None:
    state["free_bytes"] = max(int(state.get("free_bytes", 0)) - size, 0)


# -- commands ---------------------------------------------------------------


def do_devices(state: dict) -> int:
    print("List of devices attached")
    for row in rows(state):
        parts = [
            row["serial"],
            row.get("state", "device"),
            f"product:{row.get('product', 'synthetic')}",
            f"model:{row.get('model', 'Synthetic')}",
            f"device:{row.get('device', 'synthetic')}",
            f"transport_id:{row.get('transport_id', '0')}",
        ]
        if row.get("usb"):
            parts.append("usb:1-1")
        print("\t".join(parts))
    return 0


def do_getprop(state: dict, argv: list[str]) -> int:
    props = state.get("props") or {}
    if not argv:
        for key, value in sorted(props.items()):
            print(f"[{key}]: [{value}]")
        return 0
    print(props.get(argv[0], ""))
    return 0


def do_push(state: dict, argv: list[str]) -> int:
    if len(argv) < 2:
        print("fake adb: push requires locals and a destination", file=sys.stderr)
        return 1
    locals_, remote = argv[:-1], argv[-1]
    budget = state.get("file_write_budget")
    for local in locals_:
        source = Path(local)
        if not source.is_file():
            print(f"fake adb: cannot stat {local}", file=sys.stderr)
            return 1
        if budget is not None:
            if budget <= 0:
                print(state.get("fail_message", "device offline"), file=sys.stderr)
                return 1
            budget -= 1
            state["file_write_budget"] = budget
        data = source.read_bytes()
        if remote.endswith("/") or is_dir(state, remote):
            destination = remote.rstrip("/") + "/" + source.name
        else:
            destination = remote
        set_file(state, destination, data)
        add_bytes(state, len(data))
    state["pushes"] = int(state.get("pushes", 0)) + 1
    return 0


def do_pull(state: dict, argv: list[str]) -> int:
    if len(argv) != 2:
        print("fake adb: pull requires source and destination", file=sys.stderr)
        return 1
    remote, local = argv
    if not is_file(state, remote):
        print(f"fake adb: remote object '{remote}' does not exist", file=sys.stderr)
        return 1
    destination = Path(local)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(file_bytes(state, remote))
    return 0


def _needs_n(state: dict, value: str) -> int:
    if not value.isdigit() or int(value) < 1:
        raise ValueError(f"invalid xargs -n value {value!r}")
    return int(value)


def run_xargs(state: dict, tokens: list[str], stdin: bytes) -> int:
    if len(tokens) < 4 or tokens[0] != "-0" or tokens[1] != "-n":
        print("fake adb: unsupported xargs form", file=sys.stderr)
        return 2
    count = _needs_n(state, tokens[2])
    command = tokens[3:]
    records = [item.decode("utf-8") for item in stdin.split(b"\0") if item]
    output: list[str] = []
    status = 0
    for start in range(0, len(records), count):
        group = records[start : start + count]
        if command[0] == "rm" and command[1:] == ["-f"]:
            for path in group:
                remove_path(state, path)
        elif command[0] == "stat" and command[1:2] == ["-c"] and len(command) == 3:
            fmt = command[2]
            for path in group:
                if not is_file(state, path):
                    print(f"stat: cannot stat '{path}'", file=sys.stderr)
                    status = 1
                    continue
                size = state["files"][path].get("size", len(file_bytes(state, path)))
                output.append(_stat_line(fmt, size, path))
        elif command[0] == "sha256sum":
            for path in group:
                if not is_file(state, path):
                    print(f"sha256sum: {path}: No such file", file=sys.stderr)
                    status = 1
                    continue
                digest = hashlib.sha256(file_bytes(state, path)).hexdigest()
                output.append(f"{digest}  {path}")
        elif command[0] == "echo":
            output.extend(group)
        else:
            print(f"fake adb: unsupported xargs command {command!r}", file=sys.stderr)
            return 2
    if output:
        sys.stdout.write("\n".join(output) + "\n")
    return status


def _stat_line(fmt: str, size: int, path: str) -> str:
    if fmt == "%s %n":
        return f"{size} {path}"
    if fmt == "%s":
        return str(size)
    raise ValueError(f"unsupported stat format {fmt!r}")


def run_script(state: dict, script: str, stdin: bytes) -> int:
    if "|" in script:
        left, _, right = script.partition("|")
        left_tokens = shlex.split(left)
        right_tokens = shlex.split(right)
        if left_tokens[:1] != ["find"]:
            print("fake adb: unsupported pipeline", file=sys.stderr)
            return 2
        find_output = run_find(state, left_tokens[1:], capture=True)
        return run_xargs(state, right_tokens, find_output)

    tokens = shlex.split(script)
    if not tokens:
        return 0
    command = tokens[0]
    if command == "getprop":
        return do_getprop(state, tokens[1:])
    if command == "uname":
        if tokens[1:] == ["-r"]:
            print(state.get("uname", "synthetic-kernel"))
            return 0
        print("fake adb: only uname -r is supported", file=sys.stderr)
        return 2
    if command == "settings":
        if tokens[1:] == ["get", "secure", "android_id"]:
            print(state.get("android_id", ""))
            return 0
        print("fake adb: only 'settings get secure android_id' is supported", file=sys.stderr)
        return 2
    if command in {"test", "["}:
        values = tokens[1:]
        if values and values[-1] == "]":
            values = values[:-1]
        if len(values) != 2:
            print("fake adb: unsupported test form", file=sys.stderr)
            return 2
        flag, path = values
        if flag == "-e":
            return 0 if is_file(state, path) or is_dir(state, path) else 1
        if flag == "-d":
            return 0 if is_dir(state, path) else 1
        if flag == "-f":
            return 0 if is_file(state, path) else 1
        print(f"fake adb: unsupported test flag {flag!r}", file=sys.stderr)
        return 2
    if command == "ls":
        if len(tokens) < 2 or tokens[1] != "-A":
            print("fake adb: unsupported ls form", file=sys.stderr)
            return 2
        path = tokens[2] if len(tokens) > 2 else "."
        if not is_dir(state, path):
            print(f"ls: {path}: No such file or directory", file=sys.stderr)
            return 1
        for name in dir_entries(state, path):
            print(name)
        return 0
    if command == "mkdir":
        if len(tokens) != 3 or tokens[1] != "-p":
            print("fake adb: unsupported mkdir form", file=sys.stderr)
            return 2
        path = tokens[2]
        current = ""
        for part in path.strip("/").split("/"):
            current += "/" + part
            add_dir(state, current)
        return 0
    if command == "mv":
        if len(tokens) != 3:
            print("fake adb: unsupported mv form", file=sys.stderr)
            return 2
        source, destination = tokens[1], tokens[2]
        if not is_file(state, source):
            print(f"mv: cannot stat '{source}'", file=sys.stderr)
            return 1
        data = file_bytes(state, source)
        remove_path(state, source)
        set_file(state, destination, data)
        return 0
    if command == "rm":
        values = tokens[1:]
        recursive = "-rf" in values or "-fr" in values
        force = any("f" in value for value in values)
        paths = [value for value in values if not value.startswith("-")]
        status = 0
        for path in paths:
            existed = remove_path(state, path) if recursive else (
                remove_path(state, path) if is_file(state, path) else False
            )
            if not existed and not force:
                print(f"rm: cannot remove '{path}'", file=sys.stderr)
                status = 1
        return status
    if command == "cat":
        if len(tokens) == 3 and tokens[1] == ">":
            set_file(state, tokens[2], stdin)
            return 0
        if len(tokens) != 2:
            print("fake adb: unsupported cat form", file=sys.stderr)
            return 2
        if not is_file(state, tokens[1]):
            print(f"cat: {tokens[1]}: No such file", file=sys.stderr)
            return 1
        sys.stdout.buffer.write(file_bytes(state, tokens[1]))
        return 0
    if command == "find":
        found = run_find(state, tokens[1:], capture=True)
        sys.stdout.buffer.write(found)
        return 0
    if command == "xargs":
        return run_xargs(state, tokens[1:], stdin)
    if command == "sha256sum":
        paths = [value for value in tokens[1:] if not value.startswith("-")]
        if paths:
            for path in paths:
                if not is_file(state, path):
                    print(f"sha256sum: {path}: No such file", file=sys.stderr)
                    return 1
                print(f"{hashlib.sha256(file_bytes(state, path)).hexdigest()}  {path}")
            return 0
        digest = hashlib.sha256(stdin).hexdigest()
        print(f"{digest}  -")
        return 0
    if command == "stat":
        return run_stat(state, tokens[1:])
    if command == "df":
        values = tokens[1:]
        path = values[-1] if values else "/"
        block_size = int(state.get("block_size", 4096))
        available_kb = int(state.get("free_bytes", 0)) // 1024
        print("Filesystem 1024-blocks Used Available Capacity Mounted on")
        print(f"/dev/fuse {available_kb} 0 {available_kb} 0% {path}")
        return 0
    if command == "echo":
        print(" ".join(tokens[1:]))
        return 0
    print(f"fake adb: unsupported shell command {command!r}", file=sys.stderr)
    return 127


def run_find(state: dict, tokens: list[str], *, capture: bool) -> bytes:
    if not tokens:
        raise SystemExit(2)
    path = tokens[0]
    mode = "files"
    maxdepth = None
    print0 = False
    index = 1
    while index < len(tokens):
        token = tokens[index]
        if token == "-type" and index + 1 < len(tokens):
            mode = "files" if tokens[index + 1] == "f" else "unknown"
            index += 2
        elif token == "-maxdepth" and index + 1 < len(tokens):
            maxdepth = int(tokens[index + 1])
            index += 2
        elif token == "-print0":
            print0 = True
            index += 1
        else:
            print(f"fake adb: unsupported find option {token!r}", file=sys.stderr)
            raise SystemExit(2)
    if not print0:
        print("fake adb: only -print0 listings are supported", file=sys.stderr)
        raise SystemExit(2)
    if mode == "unknown":
        print("fake adb: unsupported find type", file=sys.stderr)
        raise SystemExit(2)
    if not is_dir(state, path):
        print(f"find: {path}: No such file or directory", file=sys.stderr)
        raise SystemExit(1)
    if maxdepth == 0:
        records = [path.rstrip("/") or "/"]
    else:
        records = list_files(state, path)
    return b"".join(record.encode("utf-8") + b"\0" for record in records)


def run_stat(state: dict, tokens: list[str]) -> int:
    filesystem = False
    fmt = None
    path = None
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token == "-f":
            filesystem = True
            index += 1
        elif token == "-c" and index + 1 < len(tokens):
            fmt = tokens[index + 1]
            index += 2
        else:
            path = token
            index += 1
    if path is None:
        print("fake adb: stat requires a path", file=sys.stderr)
        return 2
    if filesystem:
        if fmt != "%a %S":
            print("fake adb: unsupported filesystem stat format", file=sys.stderr)
            return 2
        block_size = int(state.get("block_size", 4096))
        available_blocks = int(state.get("free_bytes", 0)) // block_size
        print(f"{available_blocks} {block_size}")
        return 0
    if not is_file(state, path):
        if is_dir(state, path):
            print(0)
            return 0
        print(f"stat: cannot stat '{path}'", file=sys.stderr)
        return 1
    size = state["files"][path].get("size", len(file_bytes(state, path)))
    try:
        print(_stat_line(fmt or "%s", size, path))
    except ValueError as exc:
        print(f"fake adb: {exc}", file=sys.stderr)
        return 2
    return 0


def main(argv: list[str]) -> int:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8")
    state = load_state()
    transport_id: str | None = None
    serial: str | None = None
    index = 0
    while index < len(argv):
        token = argv[index]
        if token in {"-t", "-s"} and index + 1 < len(argv):
            if token == "-t":
                transport_id = argv[index + 1]
            else:
                serial = argv[index + 1]
            index += 2
            continue
        break
    command_argv = argv[index:]
    entry = {
        "argv": argv,
        "route": {"transport_id": transport_id, "serial": serial},
        "android_serial_env": os.environ.get("ANDROID_SERIAL"),
        "stdin_bytes": None,
    }
    if not command_argv:
        log(entry)
        return 2
    command = command_argv[0]
    rest = command_argv[1:]
    if command == "version":
        log(entry)
        print("Android Debug Bridge version 1.0.41")
        print(f"Version {state.get('adb_version', '37.0.3')}")
        return 0
    if command == "devices":
        log(entry)
        return do_devices(state)
    if command == "connect":
        log(entry)
        address = rest[0] if rest else ""
        if state.get("connect_fail"):
            print(state.get("fail_message", f"failed to connect to {address}"), file=sys.stderr)
            return 1
        print(f"connected to {address}")
        return 0
    failed = False
    if command == "shell" and rest:
        entry["script"] = rest[0]
    if command in {"getprop", "push", "pull", "shell", "exec-out"}:
        row = find_row(state, transport_id=transport_id, serial=serial)
        if row is None:
            log(entry)
            print(f"adb: device '{serial or transport_id}' not found", file=sys.stderr)
            return 1
        if row.get("state") != "device":
            log(entry)
            print(f"adb: device {row.get('state')}", file=sys.stderr)
            return 1
        if command == "getprop":
            log(entry)
            return do_getprop(state, rest)
        if command == "exec-out":
            log(entry)
            tokens = shlex.split(rest[0]) if len(rest) == 1 else rest
            if len(tokens) != 2 or tokens[0] != "cat":
                print("fake adb: only exec-out cat is supported", file=sys.stderr)
                return 2
            if not is_file(state, tokens[1]):
                print(f"cat: {tokens[1]}: No such file", file=sys.stderr)
                return 1
            sys.stdout.buffer.write(file_bytes(state, tokens[1]))
            return 0
        if command == "push":
            log(entry)
            code = do_push(state, rest)
            save_state(state)
            return code
        if command == "pull":
            log(entry)
            code = do_pull(state, rest)
            save_state(state)
            return code
        stdin = sys.stdin.buffer.read()
        entry["stdin_bytes"] = len(stdin)
        log(entry)
        if state.get("shell_sleep"):
            time.sleep(float(state["shell_sleep"]))
        if state.get("shell_fail_after") is not None:
            if int(state["shell_fail_after"]) <= 0:
                print(state.get("fail_message", "device offline"), file=sys.stderr)
                return 1
            state["shell_fail_after"] = int(state["shell_fail_after"]) - 1
        fail_on = state.get("shell_fail_on")
        if fail_on:
            patterns = [fail_on] if isinstance(fail_on, str) else list(fail_on)
            if any(str(pattern) in rest[0] for pattern in patterns):
                print(state.get("fail_message", "device offline"), file=sys.stderr)
                return 1
        code = run_script(state, rest[0], stdin)
        save_state(state)
        return code
    log(entry)
    print(f"fake adb: unsupported command {command!r}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
