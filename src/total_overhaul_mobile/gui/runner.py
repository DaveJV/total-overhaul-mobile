"""One job at a time on a worker thread (docs/release-beta.md section 5, 7.1).

No tkinter import here. The caller (``app.py``) drains ``Job.events`` through
``after()``; this module only needs a plain queue so it is testable without a
display.

``Job`` is one generic wrapper used for several backend callables
(``run_build``, ``deploy_bundle``, ``generate_clearance``, ``devices.discover``,
``devices.connect``) whose real signatures legitimately differ: ``confirm`` is
accepted only by the deploy functions, ``progress``/``cancel`` by
``run_build``/``generate_clearance``, and none of the three by
``devices.discover``/``devices.connect``. ``_run`` calls
``inspect.signature(target)`` on the real target it was given (W1a's
``run_build``/``devices.connect`` and ``pipeline.preflight.preflight``, W1b's
``generate_clearance``, both merged) and passes only the keyword arguments
that exact signature accepts, so a contract mismatch raises ``TypeError`` from
the real call rather than being silently absorbed. ``tests/gui/test_live_wiring.py``
exercises this against the real, merged backend callables, not fakes.
"""

from __future__ import annotations

import inspect
import queue
import threading
from dataclasses import dataclass, field
from typing import Any, Callable


def supported_kwargs(target: Callable[..., Any], candidates: dict[str, Any]) -> dict[str, Any]:
    """Keep only the keys ``target`` actually accepts, keyword or **kwargs."""

    try:
        signature = inspect.signature(target)
    except (TypeError, ValueError):
        return {}
    parameters = signature.parameters
    if any(p.kind is inspect.Parameter.VAR_KEYWORD for p in parameters.values()):
        return dict(candidates)
    return {key: value for key, value in candidates.items() if key in parameters}


@dataclass
class ConfirmRequest:
    """A worker-thread question the main thread must answer (section 5.3)."""

    message: str
    _answer_event: threading.Event = field(default_factory=threading.Event)
    _answer: bool = False

    def answer(self, value: bool) -> None:
        self._answer = value
        self._answer_event.set()

    def wait(self, timeout: float | None = None) -> bool:
        self._answer_event.wait(timeout)
        return self._answer


class Job:
    """Runs one callable on a worker thread; forwards progress dict events.

    ``target`` is any backend-shaped callable (``run_build``, ``deploy_bundle``,
    ``generate_clearance``, ``devices.discover``, ...). ``progress`` and
    ``cancel`` are passed only if ``target`` accepts them.
    """

    def __init__(
        self,
        target: Callable[..., Any],
        *,
        args: tuple[Any, ...] = (),
        kwargs: dict[str, Any] | None = None,
        on_confirm: Callable[[ConfirmRequest], None] | None = None,
    ) -> None:
        self._target = target
        self._args = args
        self._base_kwargs = dict(kwargs or {})
        self._on_confirm = on_confirm
        self.events: queue.Queue[dict[str, Any]] = queue.Queue()
        self.cancel_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._result: Any = None
        self._error: BaseException | None = None
        self._done = threading.Event()

    def _progress(self, event: dict[str, Any]) -> None:
        try:
            self.events.put_nowait(event)
        except Exception:
            pass

    def _confirm(self, message: str) -> bool:
        request = ConfirmRequest(message=message)
        if self._on_confirm is not None:
            try:
                self._on_confirm(request)
            except Exception:
                return False
        else:
            request.answer(False)
        return request.wait()

    def _run(self) -> None:
        extra = supported_kwargs(
            self._target,
            {
                "progress": self._progress,
                "cancel": self.cancel_event,
                "confirm": self._confirm,
            },
        )
        call_kwargs = dict(self._base_kwargs)
        call_kwargs.update(extra)
        try:
            self._result = self._target(*self._args, **call_kwargs)
        except BaseException as exc:  # surfaced to the caller via .result()
            self._error = exc
        finally:
            self._done.set()

    def start(self) -> None:
        if self._thread is not None:
            raise RuntimeError("Job already started")
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def request_cancel(self) -> None:
        self.cancel_event.set()

    def is_done(self) -> bool:
        return self._done.is_set()

    def drain_events(self) -> list[dict[str, Any]]:
        """Non-blocking drain, meant to be called from an ``after()`` tick."""

        drained: list[dict[str, Any]] = []
        while True:
            try:
                drained.append(self.events.get_nowait())
            except queue.Empty:
                break
        return drained

    def join(self, timeout: float | None = None) -> None:
        if self._thread is not None:
            self._thread.join(timeout)

    def result(self) -> Any:
        """Blocks until done; re-raises the worker's exception if any."""

        self._done.wait()
        if self._error is not None:
            raise self._error
        return self._result
