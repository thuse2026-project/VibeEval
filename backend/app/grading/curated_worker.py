"""Frozen v1 guest RPC. No assertion, scoring logic or expected result."""

import contextlib
import dataclasses
import datetime
import json
import signal
import subprocess
import sys
import time


def freeze(value):
    if isinstance(value, (tuple, list)):
        return [
            "tuple" if isinstance(value, tuple) else "list",
            [freeze(x) for x in value],
        ]
    if isinstance(value, dict):
        return ["dict", [[freeze(k), freeze(value[k])] for k in sorted(value)]]
    if isinstance(value, frozenset):
        return ["frozenset", [freeze(x) for x in sorted(value)]]
    if isinstance(value, datetime.datetime):
        return ["datetime", value.isoformat()]
    if dataclasses.is_dataclass(value):
        return [
            "record",
            type(value).__name__,
            id(type(value)),
            [
                [f.name, freeze(getattr(value, f.name))]
                for f in dataclasses.fields(value)
                if f.compare
            ],
        ]
    if value is None or type(value) in (str, bool, float, int):
        return value
    raise TypeError("unsupported observation")


def observe(namespace, setup, expression):
    try:
        exec(setup, namespace)
    except BaseException:
        return {"failed": True}
    try:
        value = eval(expression, namespace)
    except BaseException as error:
        return {
            "raised": [
                t.__name__ for t in (ValueError, KeyError) if isinstance(error, t)
            ]
        }
    try:
        return {"value": freeze(value)}
    except BaseException:
        return {"failed": True}


def child():
    sys.path.insert(0, "/workspace/src")
    state = {}
    for line in sys.stdin:
        request = json.loads(line)
        with contextlib.redirect_stdout(sys.stderr):
            result = observe(state, request["setup"], request["expression"])
        print(json.dumps(result, allow_nan=False), flush=True)


def stop(process):
    process.kill()
    process.wait()
    process.stdin.close()
    process.stdout.close()


def expired(*_):
    raise TimeoutError("method deadline")


def relay():
    # Never import the submission in the relay. A child exiting during one
    # method must not prevent the next method from being measured.
    process = None
    # Production workers are Linux/runsc. Keep the per-method deadline
    # below the outer 12s RPC timeout and the 90s budget for all 12 methods.
    timed = hasattr(signal, "setitimer")
    if timed:
        signal.signal(signal.SIGALRM, expired)
    try:
        for line in sys.stdin:
            request = json.loads(line)
            if request["op"] == "health":
                result = {"protocol": 1, "python": list(sys.version_info[:2])}
            elif request["op"] == "observe":
                if request["reset"]:
                    deadline = time.monotonic() + 5
                    if process is not None:
                        stop(process)
                    process = subprocess.Popen(
                        [sys.executable, *sys.orig_argv[1:], "child"],
                        stdin=subprocess.PIPE,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.DEVNULL,
                        bufsize=0,
                    )
                try:
                    if timed:
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            raise TimeoutError
                        signal.setitimer(signal.ITIMER_REAL, remaining)
                    if process.poll() is not None:
                        raise ValueError("child stopped")
                    pending = memoryview(line.encode())
                    while pending:
                        written = process.stdin.write(pending)
                        if not written:
                            raise BrokenPipeError
                        pending = pending[written:]
                    answer = process.stdout.readline(1024 * 1024)
                    if not answer.endswith(b"\n"):
                        raise ValueError("incomplete response")
                    result = json.loads(answer)
                except (OSError, ValueError):
                    if timed:
                        signal.setitimer(signal.ITIMER_REAL, 0)
                    process.kill()
                    process.wait()
                    result = {"failed": True}
                finally:
                    if timed:
                        signal.setitimer(signal.ITIMER_REAL, 0)
            else:
                raise ValueError("unknown operation")
            print(
                json.dumps({"id": request["id"], "value": result}, allow_nan=False),
                flush=True,
            )
    finally:
        if process is not None:
            stop(process)


if __name__ == "__main__":
    if sys.argv[1:] == ["child"]:
        child()
    else:
        relay()
