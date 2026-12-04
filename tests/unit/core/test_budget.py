import math

import pytest

from impetus.core.budget import Allowance, Budget, BudgetExceededError, Usage
from impetus.core.ids import GoalId


class TestUsage:
    def test_missing_resource_is_zero(self) -> None:
        assert Usage(usd=1)["gpu_hours"] == 0.0

    def test_zero_entries_are_dropped(self) -> None:
        assert Usage(usd=0, gpu_hours=2) == Usage(gpu_hours=2)
        assert Usage(usd=0).is_zero

    def test_mapping_and_kwargs_merge(self) -> None:
        assert Usage({"usd": 1}, gpu_hours=2).as_dict() == {"usd": 1.0, "gpu_hours": 2.0}

    @pytest.mark.parametrize("value", [-1.0, math.inf, math.nan])
    def test_rejects_invalid_amounts(self, value: float) -> None:
        with pytest.raises(ValueError, match="finite and non-negative"):
            Usage(usd=value)

    def test_is_immutable(self) -> None:
        with pytest.raises(AttributeError):
            Usage(usd=1)._amounts = {}

    def test_add(self) -> None:
        assert Usage(usd=1, gpu_hours=2) + Usage(usd=0.5) == Usage(usd=1.5, gpu_hours=2)

    def test_sub(self) -> None:
        assert Usage(usd=1, gpu_hours=2) - Usage(usd=1) == Usage(gpu_hours=2)

    def test_sub_tolerates_float_error(self) -> None:
        assert (Usage(usd=0.3) - Usage(usd=0.1) - Usage(usd=0.2)).is_zero

    def test_sub_rejects_negative_result(self) -> None:
        with pytest.raises(ValueError, match="cannot subtract"):
            _ = Usage(usd=1) - Usage(usd=2)

    def test_saturating_sub_clamps(self) -> None:
        assert Usage(usd=1, gpu_hours=3).saturating_sub(Usage(usd=2, gpu_hours=1)) == Usage(
            gpu_hours=2
        )

    def test_fits_within(self) -> None:
        assert Usage(usd=0.1 + 0.2).fits_within(Usage(usd=0.3))
        assert not Usage(usd=1, tool_calls=1).fits_within(Usage(usd=5))

    def test_hashable_and_comparable(self) -> None:
        assert len({Usage(usd=1), Usage({"usd": 1.0}), Usage(usd=2)}) == 2

    def test_repr_is_sorted(self) -> None:
        assert repr(Usage(usd=1.5, gpu_hours=2)) == "Usage(gpu_hours=2, usd=1.5)"


class TestBudget:
    def test_remaining_only_counts_constrained_resources(self) -> None:
        budget = Budget(limit=Usage(usd=10), spent=Usage(usd=3, tool_calls=40))
        assert budget.remaining == Usage(usd=7)

    def test_unconstrained_resources_are_always_affordable(self) -> None:
        assert Budget(limit=Usage(usd=1)).can_afford(Usage(tool_calls=1_000))

    def test_reserve_and_release(self) -> None:
        budget = Budget(limit=Usage(usd=10)).reserve(Usage(usd=4))
        assert budget.reserved == Usage(usd=4)
        assert budget.remaining == Usage(usd=6)
        assert budget.release(Usage(usd=4)).remaining == Usage(usd=10)

    def test_reserve_beyond_remaining_raises(self) -> None:
        budget = Budget(limit=Usage(usd=10), spent=Usage(usd=8))
        with pytest.raises(BudgetExceededError):
            budget.reserve(Usage(usd=3))

    def test_reserve_exact_remaining(self) -> None:
        assert Budget(limit=Usage(usd=1)).reserve(Usage(usd=1)).is_exhausted

    def test_release_more_than_reserved_raises(self) -> None:
        with pytest.raises(ValueError, match="cannot subtract"):
            Budget(limit=Usage(usd=10)).release(Usage(usd=1))

    def test_settle_moves_reservation_to_spend(self) -> None:
        budget = Budget(limit=Usage(usd=10)).reserve(Usage(usd=4))
        settled = budget.settle(reserved=Usage(usd=4), actual=Usage(usd=2.5))
        assert settled.reserved.is_zero
        assert settled.spent == Usage(usd=2.5)
        assert settled.remaining == Usage(usd=7.5)

    def test_settle_records_overrun(self) -> None:
        budget = Budget(limit=Usage(usd=5)).reserve(Usage(usd=5))
        settled = budget.settle(reserved=Usage(usd=5), actual=Usage(usd=7))
        assert settled.spent == Usage(usd=7)
        assert settled.remaining.is_zero
        assert settled.overrun == Usage(usd=2)

    def test_settle_without_reservation_charges_late_usage(self) -> None:
        settled = Budget(limit=Usage(usd=5)).settle(reserved=Usage(), actual=Usage(usd=1))
        assert settled.spent == Usage(usd=1)

    def test_budgets_are_values(self) -> None:
        assert Budget(limit=Usage(usd=1)) == Budget(limit=Usage(usd=1))


def test_allowance_is_frozen() -> None:
    allowance = Allowance(goal_id=GoalId("goal_x"), amount=Usage(usd=1))
    with pytest.raises(AttributeError):
        allowance.amount = Usage()  # type: ignore[misc]
