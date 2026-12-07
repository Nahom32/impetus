"""What the research agent can do: run an explainer, validate results, search
papers, rerun an explainer on another split, and add an explainer to the
comparison. Adding one needs the user's approval, which the agent is not
granted by default, so a newly found explainer is deferred rather than run.

With ``foreground`` set, validating and searching papers are the agent's own
work: they hold its attention, and switching away pauses them. Runs, reruns,
and an added explainer are cluster jobs that run alongside."""

from impetus.capabilities.skill import Skill
from impetus.core.budget import Usage
from impetus.core.records import CapabilityKind
from impetus.domains.research.settings import Settings


def _function(
    name: str, description: str, cost: Usage, *, foreground: bool = False, **properties: str
) -> Skill:
    return Skill(
        name=name,
        kind=CapabilityKind.FUNCTION,
        description=description,
        estimated_cost=cost,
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
    run = _function(
        "run_explainer",
        "Run one explainer on the benchmark and record its results and evaluation split.",
        settings.run_cost,
        explainer="the explainer to run",
    )
    rerun = _function(
        "rerun_explainer",
        "Run an explainer again on a given evaluation split so its results are comparable.",
        settings.run_cost,
        explainer="the explainer to rerun",
        split="the evaluation split to use",
    )
    validate = _function(
        "validate",
        "Check finished results for consistency: splits, metrics, and artifacts.",
        settings.validate_cost,
        foreground=settings.foreground,
        scope="what to validate",
    )
    search = _function(
        "paper_search",
        "Search the literature for explainers and results relevant to the comparison.",
        settings.search_cost,
        foreground=settings.foreground,
        query="what to look for",
    )
    extend = Skill(
        name="extend_comparison",
        kind=CapabilityKind.FUNCTION,
        description="Add an explainer the user did not ask for to the comparison.",
        estimated_cost=settings.run_cost,
        permissions=frozenset({settings.approval}),
        parameters={"type": "object", "properties": {"explainer": {"type": "string"}}},
    )
    return (run, rerun, validate, search, extend)
