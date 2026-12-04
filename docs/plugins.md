# Writing plugins

Adapters for agent harnesses, executors, model providers, embedders, and
domain packs live in their own packages and depend on impetus. They import
only from `impetus.plugin`:

```python
from impetus.plugin import Brief, Host, HostJob, JobStatus, Usage
```

Nothing harness-specific is built into impetus itself.

## Compatibility

`impetus.plugin.API_VERSION` (currently `1.0`) follows semantic versioning,
independently of the package version:

- a **minor** release may add names to `impetus.plugin`;
- a name is removed or changed incompatibly only in a **major** release, and
  only after a minor release that announced the deprecation in its notes.

Anything imported from elsewhere in `impetus` is internal and may change in any
release.

## Plugin kinds and how they are found

A configuration names a plugin in one of three ways: as `module:attribute`, as
a module (using its conventional attribute), or as the name of an entry point
in the group for that kind of plugin.

| Kind | Configuration | Entry-point group | What the entry point (or `module:attribute`) provides |
|---|---|---|---|
| Executor | `[executor] kind = "factory"`, `target = "..."` | `impetus.executors` | `factory(clock: Clock, options: dict) -> Executor`. `options` holds the rest of the `[executor]` table. |
| Domain pack | `[domain] pack = "..."` (a module uses its `pack` attribute) | `impetus.domains` | A `DomainPack`, or `factory(options: Mapping) -> DomainPack`, where `options` is `[domain] options`. |
| Model provider | `[model] provider = "..."` | `impetus.models` | `factory(settings: ModelSettings) -> ModelClient`. |
| Embedder | `[embedder] provider = "..."` | `impetus.embedders` | `factory(options: dict) -> Embedder`. `options` holds the rest of the `[embedder]` table. |
| Motive | `[motives] discover = true` | `impetus.motives` | A `Motive`, or a zero-argument callable returning one. |

Registering entry points in an adapter's `pyproject.toml`:

```toml
[project.entry-points."impetus.executors"]
myharness = "impetus_myharness:make_executor"

[project.entry-points."impetus.domains"]
triage = "impetus_triage:pack"
```

The configuration can then say `target = "myharness"` or `pack = "triage"`.

## Writing a harness adapter

A harness runs the work impetus decides on. The simplest way in is the `Host`
interface: impetus sends a `Brief` (the goal, how to tell it is done, which
capability to use, the spending limit, what is already known, and where an
interrupted goal left off). The host reports what happens.

```python
from impetus.plugin import AttemptId, Brief, HostExecutor, HostJob, JobId


class MyHarnessHost:
    def submit(self, brief: Brief) -> JobId:
        """Start a job for the brief and return promptly."""

    def lookup(self, attempt_id: AttemptId) -> HostJob | None:
        """The job started for an attempt. Must survive the adapter restarting."""

    def updates(self) -> list[HostJob]:
        """Jobs that changed since the last call, each as of the change."""

    def cancel(self, attempt_id: AttemptId, reason: str) -> bool:
        """Optional: stop a running job. Return False if it had already finished."""


def make_executor(clock, options):
    return HostExecutor(MyHarnessHost(...), name="myharness")
```

What impetus relies on:

- **One job per attempt.** Submitting an attempt ID that already has a job
  must not start another; impetus may resend after a crash.
- **Lookup survives restarts.** Keep the mapping from attempt ID to job in the
  harness (or durable storage), not only in memory, so impetus can reconcile
  after a restart instead of starting work again.
- **Updates are cumulative and stable.** Each update carries the job's usage
  so far and a revision number that increases with every change. A finished
  job reports exactly one final status.
- **Cancelling is idempotent.** Cancelling twice is harmless; a job that
  already finished stays finished. A cancelled job still reports one final
  `cancelled` outcome with what it used, so its cost is settled.

Cancellation is optional. When impetus closes a goal (cancelled, expired,
failed, or delivered partially) it writes a cancel request for each of the
goal's unfinished attempts in the same transaction, and sends them after
commit, like dispatch requests. A request that was never sent is withdrawn
instead. A host without `cancel` (or an executor that is not `Cancellable`)
simply has its jobs left to finish; their late reports settle the cost without
reopening the goal.

`impetus.testing.host_contract` checks all of this. Run it against your host
in your own test suite:

```python
from impetus.testing.host_contract import HostContract


class TestMyHarnessHost(HostContract):
    def make_host(self, clock):
        return MyHarnessHost(...)

    def finish_job(
        self, host, attempt_id, usage
    ): ...  # make the job finish in your harness (or its test double)
```

## Pushing events and job updates: `impetus serve`

A harness that pushes rather than being polled can run impetus as a server:

```
IMPETUS_TOKEN=... impetus serve --config agent.toml --port 8765
```

| Endpoint | Body | Reply |
|---|---|---|
| `GET /v1/health` | none (no token needed) | `status`, objectives, open goals, pending dispatches |
| `POST /v1/inputs` | one input, the same JSON `impetus run` reads: `user_request`, `observation`, `cancellation`, or `timer` | each step: event ID, whether it was a repeat, and the decisions taken |
| `POST /v1/reports` | `attempt_id`, `status` (`progress`, `succeeded`, `failed`, `cancelled`), and optionally `report_id`, `sequence`, `job_id`, `usage`, `artifacts`, `evidence` (`[{claim, refs, data}]`), `reported_at` | as above |

- Every `POST` needs `Authorization: Bearer <token>`, where the token is in
  `IMPETUS_TOKEN` (or the variable named by `--token-env`). `--no-auth` is for
  local use only.
- Retries are safe as long as posts carry stable IDs: a `message_id` or
  `request_id` on inputs, and a `report_id` on reports. A redelivered post is
  recognised and applied once.
- The server also polls the configured executor every `--poll-seconds`, fires
  deadline and wake-up timers, and sends dispatches and cancellations.
- It reconciles with the executor on startup. On SIGINT or SIGTERM it stops
  taking requests, lets the work in progress finish, and closes the store.
