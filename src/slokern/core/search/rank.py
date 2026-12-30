"""
Purpose: Deterministic ranking of feasible candidates by the declared objective.
Owner: Rajdeep (Historical design: Rohan)
"""

import math
from dataclasses import dataclass
from typing import List, Optional

from slokern.contracts.enums import FeasibilityVerdict, RankingObjective
from slokern.contracts.metrics import MetricSet


@dataclass
class EvaluatedCandidate:
    candidate_id: str
    verdict: FeasibilityVerdict
    ranking_metric: Optional[float]
    metric_set: MetricSet


def rank_candidates(
    evaluated_candidates: List[EvaluatedCandidate],
    objective: RankingObjective,
    *,
    leading_tie_threshold: float = 0.0,
) -> List[EvaluatedCandidate]:
    """
    Filters feasible candidates and ranks them according to the given objective.
    Ties use candidate ID. TTFT can group the leading candidates within a
    declared threshold in milliseconds.
    """
    feasible_candidates = []
    for candidate in evaluated_candidates:
        if candidate.verdict != FeasibilityVerdict.FEASIBLE:
            continue
        value = candidate.ranking_metric
        if (
            value is None
            or isinstance(value, bool)
            or not isinstance(value, (int, float))
        ):
            continue
        try:
            if not math.isfinite(value) or value < 0:
                continue
        except OverflowError:
            continue
        feasible_candidates.append(candidate)

    # Determine sorting direction.
    # Cost and time should be minimized (ascending).
    # Throughput should be maximized (descending).
    minimize = objective in [
        RankingObjective.MONETARY_COST_PER_TOKEN,
        RankingObjective.MONETARY_COST_PER_1K_REQUESTS,
        RankingObjective.GPU_SECONDS_PER_REQUEST,
        RankingObjective.MIN_P95_TTFT,
    ]

    feasible_candidates.sort(
        key=lambda c: (
            c.ranking_metric if minimize else -c.ranking_metric,
            c.candidate_id
        )
    )

    if leading_tie_threshold:
        if (
            objective != RankingObjective.MIN_P95_TTFT
            or not math.isfinite(leading_tie_threshold)
            or leading_tie_threshold < 0
        ):
            raise ValueError("A leading tie threshold requires MIN_P95_TTFT and a finite nonnegative value")
        if feasible_candidates:
            lowest = feasible_candidates[0].ranking_metric
            assert lowest is not None
            cutoff = lowest + leading_tie_threshold
            tied = [candidate for candidate in feasible_candidates
                    if candidate.ranking_metric is not None and candidate.ranking_metric <= cutoff]
            feasible_candidates[:len(tied)] = sorted(tied, key=lambda candidate: candidate.candidate_id)
    return feasible_candidates
