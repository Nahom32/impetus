"""A long-running agent that takes events and job updates over HTTP.

``impetus serve`` runs the main loop for harnesses that push rather than being
polled: they post inputs (a user request, an observation, a cancellation, a
timer) and job updates as they happen, and the server applies each one, ticks
timers, collects reports from the configured executor, and sends dispatches.

Endpoints (JSON in and out):

- ``GET  /v1/health``: liveness and a little state; no token needed.
- ``POST /v1/inputs``: one input, in the same shape ``impetus run`` reads
  (see ``runtime.inputs``). Returns the event ID and what was decided.
- ``POST /v1/reports``: a job update for an attempt: ``attempt_id``,
  ``status`` (progress, succeeded, failed, cancelled), and optionally
  ``report_id``, ``sequence``, ``job_id``, ``usage``, ``artifacts``,
  ``evidence`` (a list of ``{claim, refs, data}``), and ``reported_at``.

Every request needs ``Authorization: Bearer <token>`` unless the server was
started without authentication. Retries are safe: inputs and reports carry
stable IDs (a message or request ID, a report ID), so a redelivered post is
recognised and applied once.

One worker thread owns the agent and its store, so requests and ticks are
applied one at a time, each in its own transaction. Shutting down stops new
requests, lets the worker finish what it is doing, and closes the store, so
nothing is left half-applied.
"""

import hmac
import json
import logging
import threading
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from impetus.core.ids import AttemptId, GoalId, JobId
from impetus.core.records import Evidence, OutcomeStatus
from impetus.events.adapter import RawInput
from impetus.events.sources.callback import Callback
from impetus.runtime.build import Runtime
from impetus.runtime.config import ConfigError, Table
from impetus.runtime.inputs import parse_input
from impetus.runtime.loop import Agent, Step

log = logging.getLogger("impetus.serve")

MAX_BODY = 1 << 20


class BadRequestError(ValueError):
    """The request is malformed; the message says why."""


def parse_report(raw: Mapping[str, Any], *, now: datetime) -> Callback:
    """A job update posted by a harness, as an executor callback."""
    t = Table(raw, "report")
    attempt = AttemptId(t.text("attempt_id"))
    goal, sep, _ = attempt.rpartition("/attempt-")
    if not sep or not goal:
        raise BadRequestError(f"attempt_id {attempt!r} is not an impetus attempt ID")
    try:
        status = OutcomeStatus(t.text("status"))
    except ValueError:
        raise BadRequestError("status must be progress, succeeded, failed, or cancelled") from None
    evidence = tuple(
        Evidence(
            source=e.text("source", "harness"),
            claim=e.text("claim"),
            observed_at=e.time("observed_at") or now,
            refs=tuple(e.texts("refs")),
            data=e.table("data").raw,
        )
        for e in t.tables("evidence")
    )
    sequence = t.raw.get("sequence")
    if sequence is not None and (isinstance(sequence, bool) or not isinstance(sequence, int)):
        raise BadRequestError("sequence must be a whole number")
    callback = Callback(
        goal_id=GoalId(goal),
        attempt_id=attempt,
        status=status,
        reported_at=t.time("reported_at") or now,
        job_id=JobId(job) if (job := t.text("job_id", "")) else None,
        evidence=evidence,
        artifacts=tuple(t.texts("artifacts")),
        usage=t.usage("usage", required=False),
        sequence=sequence,
        external_ref=t.text("report_id", "") or None,
        channel=t.text("channel", "harness"),
    )
    t.done(allow={"sequence"})
    return callback


def describe_steps(steps: list[Step]) -> list[dict[str, Any]]:
    return [
        {
            "event_id": step.event.id,
            "kind": step.event.kind.value,
            "duplicate": step.duplicate,
            "reason": step.reason,
            "decisions": [
                {
                    "id": d.id,
                    "action": d.action.value,
                    "goal_id": d.goal_id,
                    "objective_id": d.objective_id,
                    "rationale": d.rationale,
                }
                for d in step.decisions
            ],
        }
        for step in steps
    ]


class Server:
    """Serves an agent built by ``make_runtime`` until ``stop`` is called."""

    def __init__(
        self,
        make_runtime: Callable[[], Runtime],
        *,
        token: str | None,
        host: str = "127.0.0.1",
        port: int = 8765,
        poll: timedelta = timedelta(seconds=5),
    ) -> None:
        self._make_runtime = make_runtime
        self._token = token
        self._poll = poll
        self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="impetus-agent")
        self._runtime: Runtime | None = None
        self._stopping = threading.Event()
        self._ticker: threading.Thread | None = None
        self._httpd = ThreadingHTTPServer((host, port), self._handler())
        self._httpd.daemon_threads = True
        self._serving: threading.Thread | None = None

    @property
    def address(self) -> tuple[str, int]:
        host, port = self._httpd.server_address[:2]
        return str(host), int(port)

    # ----------------------------------------------------------------- lifecycle

    def start(self) -> dict[str, Any]:
        """Build the agent, reconcile with the executor, and start serving."""
        summary = self._worker.submit(self._start_agent).result()
        self._serving = threading.Thread(
            target=self._httpd.serve_forever, kwargs={"poll_interval": 0.05}, name="impetus-http"
        )
        self._serving.start()
        if self._poll > timedelta(0):
            self._ticker = threading.Thread(target=self._tick_forever, name="impetus-ticker")
            self._ticker.start()
        return summary

    def stop(self) -> None:
        """Stop taking requests, let the worker finish, and close the store."""
        self._stopping.set()
        self._httpd.shutdown()
        self._httpd.server_close()
        if self._serving is not None:
            self._serving.join()
        if self._ticker is not None:
            self._ticker.join()
        self._worker.submit(self._close_agent).result()
        self._worker.shutdown(wait=True)

    def tick(self) -> list[Step]:
        """Collect reports, fire timers, and send dispatches now."""
        return self._worker.submit(self._tick).result()

    def _start_agent(self) -> dict[str, Any]:
        self._runtime = self._make_runtime()
        reconciliation, steps = self._runtime.agent.start()
        delivery = None if reconciliation is None else reconciliation.delivery
        return {
            "reconciled": reconciliation is not None,
            "sent": list(delivery.sent) if delivery else [],
            "replayed": len(reconciliation.replayed) if reconciliation else 0,
            "lost": len(reconciliation.lost) if reconciliation else 0,
            "steps": describe_steps(steps),
        }

    def _close_agent(self) -> None:
        if self._runtime is not None:
            self._runtime.close()
            self._runtime = None

    def _tick(self) -> list[Step]:
        agent = self._agent()
        agent.send()
        return agent.tick()

    def _tick_forever(self) -> None:
        while not self._stopping.wait(self._poll.total_seconds()):
            try:
                self.tick()
            except Exception:
                log.exception("tick failed")

    def _agent(self) -> Agent:
        assert self._runtime is not None, "the agent is not running"
        return self._runtime.agent

    # ------------------------------------------------------------------ requests

    def _apply(self, raw: RawInput) -> list[Step]:
        return self._worker.submit(lambda: self._agent().handle(raw)).result()

    def _now(self) -> datetime:
        assert self._runtime is not None
        return self._runtime.clock.now()

    def _health(self) -> dict[str, Any]:
        def read() -> dict[str, Any]:
            runtime = self._runtime
            if runtime is None:
                return {"status": "starting"}
            snapshot = runtime.store.snapshot()
            return {
                "status": "ok",
                "objectives": len(snapshot.objectives),
                "open_goals": len(snapshot.open_goals()),
                "pending_dispatches": len(runtime.store.pending_dispatches()),
            }

        return self._worker.submit(read).result()

    def authorised(self, header: str | None) -> bool:
        if self._token is None:
            return True
        expected = f"Bearer {self._token}"
        return header is not None and hmac.compare_digest(header.encode(), expected.encode())

    def _handler(self) -> type[BaseHTTPRequestHandler]:
        server = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args: Any) -> None:
                log.info("%s %s", self.address_string(), format % args)

            def _reply(self, status: HTTPStatus, body: Mapping[str, Any]) -> None:
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self) -> None:
                if self.path == "/v1/health":
                    self._reply(HTTPStatus.OK, server._health())
                else:
                    self._reply(HTTPStatus.NOT_FOUND, {"error": f"no such endpoint {self.path}"})

            def do_POST(self) -> None:
                if not server.authorised(self.headers.get("Authorization")):
                    self._reply(HTTPStatus.UNAUTHORIZED, {"error": "missing or wrong token"})
                    return
                if self.path not in ("/v1/inputs", "/v1/reports"):
                    self._reply(HTTPStatus.NOT_FOUND, {"error": f"no such endpoint {self.path}"})
                    return
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    if not 0 < length <= MAX_BODY:
                        raise BadRequestError("a JSON body of at most 1 MiB is required")
                    body = json.loads(self.rfile.read(length))
                    if not isinstance(body, dict):
                        raise BadRequestError("the body must be a JSON object")
                    now = server._now()
                    raw: RawInput = (
                        parse_input(body, now=now)
                        if self.path == "/v1/inputs"
                        else parse_report(body, now=now)
                    )
                except (BadRequestError, ConfigError, ValueError) as exc:
                    self._reply(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return
                try:
                    steps = server._apply(raw)
                except Exception as exc:
                    log.exception("applying %s failed", self.path)
                    self._reply(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": type(exc).__name__})
                    return
                self._reply(HTTPStatus.OK, {"steps": describe_steps(steps)})

        return Handler
