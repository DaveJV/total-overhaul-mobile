from __future__ import annotations

import threading
import unittest

from total_overhaul_mobile.gui.runner import ConfirmRequest, Job, supported_kwargs


class SupportedKwargsTests(unittest.TestCase):
    def test_keeps_only_accepted_keywords(self) -> None:
        def legacy_run_build(config, *, through=None, resume=True):
            return None

        kept = supported_kwargs(
            legacy_run_build, {"progress": 1, "cancel": 2, "confirm": 3}
        )
        self.assertEqual(kept, {})

    def test_picks_up_progress_and_cancel_once_offered(self) -> None:
        def future_run_build(config, *, progress=None, cancel=None):
            return None

        kept = supported_kwargs(
            future_run_build, {"progress": 1, "cancel": 2, "confirm": 3}
        )
        self.assertEqual(kept, {"progress": 1, "cancel": 2})

    def test_var_keyword_target_gets_everything(self) -> None:
        def anything(*args, **kwargs):
            return None

        kept = supported_kwargs(anything, {"progress": 1, "cancel": 2})
        self.assertEqual(kept, {"progress": 1, "cancel": 2})


class JobTests(unittest.TestCase):
    def test_runs_target_and_returns_result_without_progress_support(self) -> None:
        def legacy_run_build(config):
            return {"out_root": config}

        job = Job(legacy_run_build, args=("workspace",))
        job.start()
        self.assertEqual(job.result(), {"out_root": "workspace"})

    def test_forwards_progress_events_when_target_accepts_them(self) -> None:
        def future_run_build(config, *, progress=None, cancel=None):
            progress({"event": "stage_started", "stage": "inventory", "index": 0, "stage_count": 7, "resumed": False})
            progress({"event": "stage_finished", "stage": "inventory", "index": 0, "stage_count": 7, "resumed": False})
            return "done"

        job = Job(future_run_build, args=("workspace",))
        job.start()
        result = job.result()
        self.assertEqual(result, "done")
        events = job.drain_events()
        self.assertEqual([event["event"] for event in events], ["stage_started", "stage_finished"])

    def test_cancel_event_is_observed_by_the_target(self) -> None:
        def cancellable(*, cancel=None):
            cancel.set()
            return cancel.is_set()

        job = Job(cancellable)
        job.request_cancel()
        job.start()
        self.assertTrue(job.result())

    def test_error_is_reraised_from_result(self) -> None:
        def failing():
            raise ValueError("boom")

        job = Job(failing)
        job.start()
        with self.assertRaises(ValueError):
            job.result()

    def test_confirm_blocks_worker_until_main_thread_answers(self) -> None:
        received: list[str] = []

        def on_confirm(request: ConfirmRequest) -> None:
            received.append(request.message)
            threading.Timer(0.01, lambda: request.answer(True)).start()

        def needs_confirm(*, confirm=None):
            return confirm("replace existing installation?")

        job = Job(needs_confirm, on_confirm=on_confirm)
        job.start()
        self.assertTrue(job.result())
        self.assertEqual(received, ["replace existing installation?"])

    def test_confirm_defaults_to_false_with_no_handler(self) -> None:
        def needs_confirm(*, confirm=None):
            return confirm("replace?")

        job = Job(needs_confirm)
        job.start()
        self.assertFalse(job.result())


if __name__ == "__main__":
    unittest.main()
