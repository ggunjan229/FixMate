"""Fair, explainable batch assignment using a rectangular Hungarian solver."""
from __future__ import annotations

import math
from collections.abc import Mapping, Sequence

UNMATCHED_COST = 0.0
INELIGIBLE_COST = 1_000_000.0
D_MAX_KM = 15.0


def wage_equity_score(worker_income: float, cohort_mean: float) -> float:
    """Return a bounded priority for workers with lower recent recorded value.

    The prototype only records quoted service value, not verified take-home pay.
    Callers must label this proxy accordingly in reports and the user interface.
    """
    if float(cohort_mean) <= 0:
        return 0.5
    mean = float(cohort_mean)
    relative_gap = (float(worker_income) - mean) / mean
    z = max(-60.0, min(60.0, 2.5 * relative_gap))
    return 1.0 / (1.0 + math.exp(z))


def pair_utility(
    completion_probability: float,
    worker_income: float,
    cohort_mean_income: float,
    distance_km: float,
    *,
    alpha: float = 0.45,
    beta: float = 0.35,
    gamma: float = 0.20,
    max_distance_km: float = D_MAX_KM,
) -> dict[str, float]:
    """Compute the chapter's three-part utility and return its components."""
    if not math.isclose(alpha + beta + gamma, 1.0, abs_tol=1e-9):
        raise ValueError("Allocation weights must sum to 1.0")
    if not 0 <= completion_probability <= 1:
        raise ValueError("Completion probability must be between 0 and 1")
    if distance_km < 0 or max_distance_km <= 0:
        raise ValueError("Distances must be non-negative and the maximum must be positive")

    completion = float(completion_probability)
    equity = wage_equity_score(worker_income, cohort_mean_income)
    proximity = max(0.0, 1.0 - float(distance_km) / max_distance_km)
    utility = alpha * completion + beta * equity + gamma * proximity
    return {
        "completion_probability": completion,
        "equity_score": equity,
        "proximity_score": proximity,
        "utility": utility,
    }


def resolve_smart_allocations(
    booking_requests: Sequence[Mapping],
    ranked_candidates: Sequence[Sequence[Mapping]],
    worker_rolling_income: Mapping[int | str, float],
    *,
    model_available: bool = True,
) -> list[dict]:
    """Assign at most one booking to each worker within this dispatch batch.

    ``ranked_candidates[i]`` contains only eligible, in-radius candidates for
    ``booking_requests[i]``. A dummy column per booking lets the optimizer leave
    requests unassigned when worker supply is insufficient.
    """
    if len(booking_requests) != len(ranked_candidates):
        raise ValueError("Each booking must have one candidate list")
    if not booking_requests:
        return []

    worker_ids = list(dict.fromkeys(
        candidate["worker_id"]
        for candidates in ranked_candidates
        for candidate in candidates
    ))
    if not worker_ids:
        return []

    incomes = {worker_id: float(worker_rolling_income.get(worker_id, 0.0)) for worker_id in worker_ids}
    cohort_mean = sum(incomes.values()) / len(incomes)
    worker_column = {worker_id: index for index, worker_id in enumerate(worker_ids)}
    booking_count = len(booking_requests)
    # scipy is imported only for the new batch path; instant booking does not
    # acquire a new runtime dependency on the optimization module.
    from scipy.optimize import linear_sum_assignment
    import numpy as np

    costs = np.full((booking_count, len(worker_ids) + booking_count), INELIGIBLE_COST)
    utilities: dict[tuple[int, int], dict[str, float]] = {}
    candidate_records: dict[tuple[int, int], Mapping] = {}
    for booking_index, candidates in enumerate(ranked_candidates):
        # A zero-cost dummy assignment is preferable to any invalid edge and
        # keeps requests queued when no eligible worker remains.
        costs[booking_index, len(worker_ids) + booking_index] = UNMATCHED_COST
        for candidate in candidates:
            worker_id = candidate["worker_id"]
            col = worker_column[worker_id]
            features = candidate.get("candidate_features") or {}
            probability = features.get("trained_model_probability")
            if probability is None:
                # The transparent fallback keeps dispatch available if an
                # optional model artifact is absent; metadata marks the path.
                probability = candidate.get("score", 0.0)
            distance = float(candidate["distance_km"])
            if distance > D_MAX_KM:
                continue
            components = pair_utility(
                float(probability), incomes[worker_id], cohort_mean, distance
            )
            costs[booking_index, col] = -components["utility"]
            utilities[(booking_index, col)] = components
            candidate_records[(booking_index, col)] = candidate

    rows, cols = linear_sum_assignment(costs)
    allocations = []
    for row, col in zip(rows.tolist(), cols.tolist()):
        if col >= len(worker_ids) or costs[row, col] >= 0:
            continue
        candidate = candidate_records[(row, col)]
        components = utilities[(row, col)]
        allocations.append({
            "booking_id": booking_requests[row]["booking_id"],
            "worker_id": worker_ids[col],
            "utility": round(components["utility"], 4),
            "distance_km": round(float(candidate["distance_km"]), 2),
            "model_available": bool(
                model_available
                and (candidate.get("candidate_features") or {}).get("trained_model_probability") is not None
            ),
            "components": {key: round(value, 4) for key, value in components.items()},
            "candidate": dict(candidate),
        })
    return sorted(allocations, key=lambda item: str(item["booking_id"]))
