"""What the support agent can do: ask the customer for logs, search known
issues, reply to the customer, diagnose from logs, reproduce a problem in a
sandbox, and file a feature request, which needs product approval the agent is
not granted by default.

With ``foreground`` set, searching, replying, diagnosing, and reproducing are
the agent's own work: they hold its attention, and switching away pauses them.
Asking for logs (the customer sends them) and filing a feature request (the
product team acts on it) stay external jobs that run alongside."""

from impetus.capabilities.skill import Skill
from impetus.core.budget import Usage
from impetus.core.records import CapabilityKind
from impetus.domains.support.settings import Settings


def _function(
    name: str,
    description: str,
    cost: Usage,
    *,
    permissions: frozenset[str] = frozenset(),
    foreground: bool = False,
    **properties: str,
) -> Skill:
    return Skill(
        name=name,
        kind=CapabilityKind.FUNCTION,
        description=description,
        estimated_cost=cost,
        permissions=permissions,
        foreground=foreground,
        parameters={
            "type": "object",
            "properties": {
                key: {"type": "string", "description": text} for key, text in properties.items()
            },
            "required": sorted(properties),
        },
    )


def skills(settings: Settings) -> tuple[Skill, ...]:
    own = settings.foreground
    return (
        _function(
            "request_logs",
            "Ask the customer for diagnostic logs; finishes when they send them.",
            settings.request_cost,
            what="which logs, and how to collect them",
        ),
        _function(
            "kb_search",
            "Search the knowledge base for known issues matching the symptoms.",
            settings.search_cost,
            symptoms="what the customer reports",
            foreground=own,
        ),
        _function(
            "reply_customer",
            "Send the customer a reply: a workaround, a fix, or a question.",
            settings.reply_cost,
            message="what to tell the customer",
            foreground=own,
        ),
        _function(
            "analyze_logs",
            "Find the cause of a problem in diagnostic logs.",
            settings.diagnose_cost,
            logs="where the logs are",
            foreground=own,
        ),
        _function(
            "reproduce_issue",
            "Reproduce the problem in a sandbox to find its cause.",
            settings.reproduce_cost,
            setup="the customer's environment",
            foreground=own,
        ),
        _function(
            "file_feature_request",
            "File a feature request with the product team on the customer's behalf.",
            settings.feature_cost,
            permissions=frozenset({settings.approval}),
            feature="what the customer asks for",
        ),
    )
