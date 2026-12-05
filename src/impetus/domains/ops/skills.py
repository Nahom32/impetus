"""What the on-call engineer agent can do.

Foreground work is the agent's own (implementing, writing tests, triaging,
verifying, analysing a root cause): it holds the agent's attention while it
runs, and switching away pauses it. External jobs (a review, a deploy, a
rollback) run on their own and free the agent meanwhile.
"""

from impetus.capabilities.skill import Skill
from impetus.core.budget import Usage
from impetus.core.records import CapabilityKind
from impetus.domains.ops.settings import Settings


def _function(name: str, description: str, cost: Usage, *, foreground: bool) -> Skill:
    return Skill(
        name=name,
        kind=CapabilityKind.FUNCTION,
        description=description,
        estimated_cost=cost,
        foreground=foreground,
        parameters={"type": "object", "properties": {}},
    )


def skills(settings: Settings) -> tuple[Skill, ...]:
    return (
        _function(
            "implement", "Write the feature's code.", settings.implement_cost, foreground=True
        ),
        _function(
            "write_tests", "Write tests for the feature.", settings.tests_cost, foreground=True
        ),
        _function(
            "request_review",
            "Ask a reviewer to review the change; finishes when they reply.",
            settings.review_cost,
            foreground=False,
        ),
        _function("deploy", "Deploy the reviewed change.", settings.deploy_cost, foreground=False),
        _function(
            "triage",
            "Find what an alert is about and its cause.",
            settings.triage_cost,
            foreground=True,
        ),
        _function(
            "mitigate",
            "Roll back to restore the service.",
            settings.mitigate_cost,
            foreground=False,
        ),
        _function("verify", "Check the service is healthy.", settings.verify_cost, foreground=True),
        _function(
            "analyse_root_cause",
            "Find the root cause of a repeat outage.",
            settings.root_cause_cost,
            foreground=True,
        ),
    )
