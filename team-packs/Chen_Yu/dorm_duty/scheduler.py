"""Fair-duty scheduling algorithms for the Dorm Duty Scheduler.

The scheduler assigns exactly one roommate to every *open* day of a horizon
while

* never assigning a roommate who is absent on that day,
* keeping the workload as equal as the absences allow (``equal`` mode) or
  proportional to the number of days each roommate is actually present
  (``proportional`` mode),
* avoiding two consecutive duties for the same roommate whenever possible,
* rotating smoothly: at every day of the horizon the gap between the busiest
  and the least busy active roommate should stay small, so nobody waits for
  a long block of days before their next turn.

Objective (lexicographic, smaller is better; *active* means available on at
least one open day of the horizon):

* equal mode:        (load spread, consecutive duties, smoothness, variance)
* proportional mode: (scaled variance, load spread, consecutive duties, smoothness)

``smoothness`` is the sum, over all open days, of the running load spread
after that day's assignment.  It is what turns a merely balanced roster into
a steady rotation.

Two solvers:

``exact``
    Dynamic programming over states ``(per-member counts, last member)``.
    Provably optimal for the full objective; used by default for horizons up
    to 31 days with at most 5 roommates.

``heuristic``
    Greedy construction followed by local search (relocate / swap moves).
    Used for long horizons where the exact state space would be too large.
    The local search minimises the objective without the ``smoothness`` term
    (evaluating it in O(1) per candidate move is not possible); the greedy
    start already produces a smooth rotation.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from datetime import date
from typing import Callable, Mapping, Sequence, Union

from .errors import ValidationError

MODES = ("equal", "proportional")
EXACT_CHOICES = ("auto", "exact", "heuristic")
EXACT_DEFAULT_MAX_DAYS = 31
EXACT_MAX_MEMBERS = 5

# Larger than any achievable total smoothness, so that
# ``consecutive * _CONSEC_WEIGHT + smoothness`` orders pairs (consecutive, smoothness)
# lexicographically.
_CONSEC_WEIGHT = 10**9


@dataclass(frozen=True)
class Objective:
    """Fairness and comfort measures of a complete assignment."""

    spread: int          # max total load - min total load over active members
    consecutive: int     # number of back-to-back days assigned to the same member
    variance: int        # integer-scaled variance measure (see module docstring)
    smoothness: int = 0  # sum of the running load spread after every open day

    def key(self, mode: str) -> tuple[int, int, int, int]:
        """Full lexicographic sort key; smaller is better."""
        if mode == "proportional":
            return (self.variance, self.spread, self.consecutive, self.smoothness)
        return (self.spread, self.consecutive, self.smoothness, self.variance)

    def fast_key(self, mode: str) -> tuple[int, int, int]:
        """Three-term key used by the local search; smaller is better."""
        if mode == "proportional":
            return (self.variance, self.spread, self.consecutive)
        return (self.spread, self.consecutive, self.variance)


@dataclass(frozen=True)
class ScheduleResult:
    """Outcome of :func:`build_schedule`."""

    assignments: dict[date, str]       # open day -> member name
    method: str                        # "exact" | "heuristic" | "trivial"
    mode: str
    objective: Objective
    new_counts: dict[str, int]         # duties assigned inside the horizon
    loads: dict[str, int]              # base load + new duties
    active: tuple[str, ...]            # members available on at least one open day
    closed_days: tuple[date, ...]      # days on which nobody was available


@dataclass(frozen=True)
class _Problem:
    """Index-based, validated scheduling instance shared by both solvers."""

    members: tuple[str, ...]
    open_days: tuple[date, ...]
    available: tuple[tuple[int, ...], ...]   # per open day: indices of available members
    base_loads: tuple[int, ...]
    avail_count: tuple[int, ...]             # per member: open days on which present
    active: tuple[int, ...]
    mode: str
    total_active: int                        # sum of loads over active members (constant)
    sum_avail: int

    @property
    def n(self) -> int:
        return len(self.members)

    @property
    def day_count(self) -> int:
        return len(self.open_days)

    def adjacent(self, k: int) -> bool:
        """True if open day *k* immediately follows open day *k - 1* on the calendar."""
        return k > 0 and (self.open_days[k] - self.open_days[k - 1]).days == 1


# ---------------------------------------------------------------------------
# Validation helpers
# ---------------------------------------------------------------------------

def _normalise_base(
    members: tuple[str, ...],
    base_loads: Union[Mapping[str, int], Sequence[int]],
) -> tuple[int, ...]:
    if isinstance(base_loads, Mapping):
        missing = [m for m in members if m not in base_loads]
        extra = sorted(str(k) for k in base_loads if k not in members)
        if missing:
            raise ValidationError("base loads are missing for: " + ", ".join(missing))
        if extra:
            raise ValidationError("base loads contain unknown members: " + ", ".join(extra))
        values = [base_loads[m] for m in members]
    else:
        values = list(base_loads)
        if len(values) != len(members):
            raise ValidationError("base loads must contain one value per member")
    out: list[int] = []
    for value in values:
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValidationError("base loads must be non-negative integers")
        out.append(value)
    return tuple(out)


def _objective(
    problem: _Problem,
    counts: Sequence[int],
    consecutive: int,
    smoothness: int = 0,
) -> Objective:
    """Evaluate the objective from the new-assignment counts of each member."""
    loads = [problem.base_loads[i] + counts[i] for i in range(problem.n)]
    active = problem.active
    spread = max(loads[i] for i in active) - min(loads[i] for i in active)
    if problem.mode == "proportional":
        a_sum = problem.sum_avail
        total = problem.total_active
        variance = sum(
            (a_sum * loads[i] - total * problem.avail_count[i]) ** 2 for i in active
        )
    else:
        k = len(active)
        total = sum(loads[i] for i in active)
        variance = sum((k * loads[i] - total) ** 2 for i in active)
    return Objective(
        spread=spread,
        consecutive=consecutive,
        variance=variance,
        smoothness=smoothness,
    )


def _running_spread(problem: _Problem, counts: Sequence[int]) -> int:
    loads = [problem.base_loads[i] + counts[i] for i in problem.active]
    return max(loads) - min(loads)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def build_schedule(
    members: Sequence[str],
    days: Sequence[date],
    is_available: Callable[[str, date], bool],
    base_loads: Union[Mapping[str, int], Sequence[int]],
    mode: str = "equal",
    exact: str = "auto",
    exact_max_days: int = EXACT_DEFAULT_MAX_DAYS,
) -> ScheduleResult:
    """Build a fair duty roster.

    Parameters
    ----------
    members:
        Roommate names, in a fixed order (used for deterministic tie-breaking).
    days:
        Calendar days of the horizon, sorted strictly increasing.  This may
        include days on which nobody is available; such days are reported as
        closed and receive no assignment.
    is_available:
        ``is_available(member, day) -> bool``; ``False`` means the member is
        absent that day and must not be assigned.
    base_loads:
        Duties already credited to each member before the horizon (mapping by
        name, or a sequence in *members* order).
    mode:
        ``"equal"`` or ``"proportional"`` (see module docstring).
    exact:
        ``"auto"`` (exact DP when the instance is small enough, otherwise the
        heuristic), ``"exact"`` or ``"heuristic"``.
    exact_max_days:
        Horizon length threshold used by ``exact="auto"``.
    """
    member_list = tuple(members)
    if not member_list:
        raise ValidationError("at least one member is required")
    if any(not isinstance(m, str) or not m.strip() for m in member_list):
        raise ValidationError("member names must be non-empty strings")
    if len(set(member_list)) != len(member_list):
        raise ValidationError("member names must be unique")
    if mode not in MODES:
        raise ValidationError(f"unknown mode {mode!r}; expected one of: {', '.join(MODES)}")
    if exact not in EXACT_CHOICES:
        raise ValidationError(
            f"unknown solver option {exact!r}; expected one of: {', '.join(EXACT_CHOICES)}"
        )
    if isinstance(exact_max_days, bool) or not isinstance(exact_max_days, int) or exact_max_days < 0:
        raise ValidationError("exact_max_days must be a non-negative integer")

    day_list = list(days)
    for previous, current in zip(day_list, day_list[1:]):
        if current <= previous:
            raise ValidationError("days must be sorted strictly increasing without duplicates")

    base = _normalise_base(member_list, base_loads)

    open_days: list[date] = []
    available: list[tuple[int, ...]] = []
    closed_days: list[date] = []
    for day in day_list:
        present = tuple(i for i, name in enumerate(member_list) if is_available(name, day))
        if present:
            open_days.append(day)
            available.append(present)
        else:
            closed_days.append(day)

    n = len(member_list)
    avail_count = tuple(sum(1 for present in available if i in present) for i in range(n))
    active = tuple(i for i in range(n) if avail_count[i] > 0)

    if not open_days:
        return ScheduleResult(
            assignments={},
            method="trivial",
            mode=mode,
            objective=Objective(0, 0, 0),
            new_counts={name: 0 for name in member_list},
            loads={name: base[i] for i, name in enumerate(member_list)},
            active=(),
            closed_days=tuple(closed_days),
        )

    problem = _Problem(
        members=member_list,
        open_days=tuple(open_days),
        available=tuple(available),
        base_loads=base,
        avail_count=avail_count,
        active=active,
        mode=mode,
        total_active=sum(base[i] for i in active) + len(open_days),
        sum_avail=sum(avail_count[i] for i in active),
    )

    use_exact = exact == "exact" or (
        exact == "auto"
        and problem.day_count <= exact_max_days
        and problem.n <= EXACT_MAX_MEMBERS
    )
    if use_exact:
        assign, objective = _solve_exact(problem)
        method = "exact"
    else:
        assign, objective = _solve_heuristic(problem)
        method = "heuristic"

    counts = [0] * n
    for index in assign:
        counts[index] += 1
    return ScheduleResult(
        assignments={problem.open_days[k]: member_list[assign[k]] for k in range(problem.day_count)},
        method=method,
        mode=mode,
        objective=objective,
        new_counts={member_list[i]: counts[i] for i in range(n)},
        loads={member_list[i]: base[i] + counts[i] for i in range(n)},
        active=tuple(member_list[i] for i in active),
        closed_days=tuple(closed_days),
    )


# ---------------------------------------------------------------------------
# Exact solver: dynamic programming
# ---------------------------------------------------------------------------

def _solve_exact(problem: _Problem) -> tuple[list[int], Objective]:
    """Optimal assignment via layered DP over (counts, last member).

    State after day *k*: tuple of counts of new assignments per member plus
    the member working that day.  Every objective term except the final
    spread and variance can be accumulated day by day: consecutive duties add
    1, and smoothness adds the running load spread after the day.  The final
    spread and variance depend only on the counts, which are part of the
    state, so keeping the best accumulated value per state is exact.
    """
    n = problem.n
    zero = (0,) * n
    State = tuple[tuple[int, ...], int]
    # state = (counts tuple, last member index) -> consecutive * W + smoothness
    dp: dict[State, int] = {(zero, -1): 0}
    layers: list[dict[State, State]] = []

    for k in range(problem.day_count):
        available = problem.available[k]
        adjacent = problem.adjacent(k)
        next_dp: dict[State, int] = {}
        parent: dict[State, State] = {}
        for (counts, last), value in dp.items():
            without_consec, smoothness = divmod(value, _CONSEC_WEIGHT)
            for i in available:
                new_counts = counts[:i] + (counts[i] + 1,) + counts[i + 1:]
                new_consec = without_consec + (1 if (adjacent and last == i) else 0)
                new_value = (
                    new_consec * _CONSEC_WEIGHT
                    + smoothness
                    + _running_spread(problem, new_counts)
                )
                state = (new_counts, i)
                previous_best = next_dp.get(state)
                if previous_best is None or new_value < previous_best:
                    next_dp[state] = new_value
                    parent[state] = (counts, last)
        dp = next_dp
        layers.append(parent)

    best_key: tuple[int, ...] | None = None
    best_state: State | None = None
    best_objective: Objective | None = None
    for (counts, _last), value in dp.items():
        consec, smoothness = divmod(value, _CONSEC_WEIGHT)
        objective = _objective(problem, counts, consec, smoothness)
        if problem.mode == "proportional":
            key: tuple[int, ...] = (objective.variance, objective.spread, value)
        else:
            key = (objective.spread, value, objective.variance)
        if best_key is None or key < best_key:
            best_key = key
            best_state = (counts, _last)
            best_objective = objective

    assert best_state is not None and best_objective is not None  # open_days is non-empty
    assign = [0] * problem.day_count
    state: State | None = best_state
    for k in range(problem.day_count - 1, -1, -1):
        assert state is not None
        assign[k] = state[1]
        state = layers[k][state]
    return assign, best_objective


# ---------------------------------------------------------------------------
# Heuristic solver: greedy construction + local search
# ---------------------------------------------------------------------------

def _greedy(problem: _Problem) -> tuple[list[int], list[int]]:
    """Assign days chronologically to the currently least-loaded available member."""
    n = problem.n
    assign: list[int] = []
    counts = [0] * n
    last_seen = [-1] * n
    last = -1
    for k in range(problem.day_count):
        previous = last if problem.adjacent(k) else -1
        best_i = -1
        best_key: tuple[int, int, int, int] | None = None
        for i in problem.available[k]:
            consecutive = 1 if i == previous else 0
            if problem.mode == "equal":
                primary = problem.base_loads[i] + counts[i]
            else:
                primary = (
                    (problem.base_loads[i] + counts[i]) * problem.sum_avail
                    - problem.total_active * problem.avail_count[i]
                )
            # Ties: prefer the member who did not work yesterday, then the one
            # whose last duty is longest ago, then the fixed member order.
            key = (primary, consecutive, last_seen[i], i)
            if best_key is None or key < best_key:
                best_key = key
                best_i = i
        assign.append(best_i)
        counts[best_i] += 1
        last_seen[best_i] = k
        last = best_i
    return assign, counts


def _count_consecutive(problem: _Problem, assign: Sequence[int]) -> int:
    return sum(
        1
        for k in range(1, problem.day_count)
        if problem.adjacent(k) and assign[k] == assign[k - 1]
    )


def _smoothness(problem: _Problem, assign: Sequence[int]) -> int:
    counts = [0] * problem.n
    total = 0
    for index in assign:
        counts[index] += 1
        total += _running_spread(problem, counts)
    return total


def _local_search(
    problem: _Problem,
    assign: list[int],
    counts: list[int],
    consecutive: int,
) -> tuple[list[int], int]:
    """Best-improvement local search over relocate and swap moves (in place).

    A relocate move changes the assignee of one day; a swap move exchanges the
    assignees of two days (only allowed when each member is available on the
    other day).  Every accepted move strictly improves the three-term
    ``fast_key``, so the search terminates; moves are scanned in a fixed
    order, which makes the whole solver deterministic.  Returns the updated
    ``counts`` and ``consecutive`` values; *assign* and *counts* are mutated.
    """
    days = problem.day_count
    adjacent = [problem.adjacent(k) for k in range(days)]
    available_sets = [frozenset(options) for options in problem.available]

    def fast_key(new_counts: Sequence[int], consec: int) -> tuple[int, int, int]:
        return _objective(problem, new_counts, consec).fast_key(problem.mode)

    current_key = fast_key(counts, consecutive)
    max_rounds = 8 * days + 100

    for _ in range(max_rounds):
        best_key: tuple[int, int, int] | None = None
        best_move: tuple | None = None

        # --- relocate: give day a to member i --------------------------------
        for a in range(days):
            old = assign[a]
            for i in problem.available[a]:
                if i == old:
                    continue
                delta = 0
                if a > 0 and adjacent[a]:
                    delta += (1 if assign[a - 1] == i else 0) - (1 if assign[a - 1] == old else 0)
                if a + 1 < days and adjacent[a + 1]:
                    delta += (1 if assign[a + 1] == i else 0) - (1 if assign[a + 1] == old else 0)
                new_counts = counts.copy()
                new_counts[old] -= 1
                new_counts[i] += 1
                candidate_key = fast_key(new_counts, consecutive + delta)
                if candidate_key < current_key and (best_key is None or candidate_key < best_key):
                    best_key = candidate_key
                    best_move = ("relocate", a, i, new_counts, consecutive + delta)

        # --- swap: exchange the assignees of days a and b --------------------
        for a in range(days):
            member_a = assign[a]
            options_a = available_sets[a]
            for b in range(a + 1, days):
                member_b = assign[b]
                if member_a == member_b:
                    continue
                if member_a not in available_sets[b] or member_b not in options_a:
                    continue
                delta = 0
                for p in {a - 1, a, b - 1, b}:
                    if p < 0 or p + 1 >= days or not adjacent[p + 1]:
                        continue
                    before = 1 if assign[p] == assign[p + 1] else 0
                    left = member_b if p == a else (member_a if p == b else assign[p])
                    right_index = p + 1
                    right = member_b if right_index == a else (
                        member_a if right_index == b else assign[right_index]
                    )
                    delta += (1 if left == right else 0) - before
                candidate_key = fast_key(counts, consecutive + delta)
                if candidate_key < current_key and (best_key is None or candidate_key < best_key):
                    best_key = candidate_key
                    best_move = ("swap", a, b, None, consecutive + delta)

        if best_move is None:
            break
        kind = best_move[0]
        if kind == "relocate":
            _, day_index, new_member, new_counts, new_consecutive = best_move
            assign[day_index] = new_member
            counts = new_counts
        else:
            _, a, b, _unused, new_consecutive = best_move
            assign[a], assign[b] = assign[b], assign[a]
        consecutive = new_consecutive
        assert best_key is not None
        current_key = best_key
    return counts, consecutive


def _solve_heuristic(problem: _Problem) -> tuple[list[int], Objective]:
    """Greedy start + iterated local search (deterministic, fixed seed).

    The greedy roster is polished by :func:`_local_search`.  To escape local
    optima, a few "kick" rounds follow: the best roster so far is perturbed
    by 2-5 random feasible moves (swaps when possible, otherwise relocations)
    and polished again; improvements are kept.  The random generator uses a
    fixed seed, so results are fully reproducible.  The number of kicks
    shrinks as the horizon grows.
    """
    import random

    days = problem.day_count
    assign, counts = _greedy(problem)
    consecutive = _count_consecutive(problem, assign)
    counts, consecutive = _local_search(problem, assign, counts, consecutive)

    def fast_key(candidate_counts: Sequence[int], consec: int) -> tuple[int, int, int]:
        return _objective(problem, candidate_counts, consec).fast_key(problem.mode)

    best_assign = assign[:]
    best_counts = counts[:]
    best_consec = consecutive
    best_key = fast_key(best_counts, best_consec)

    rng = random.Random(20261215)
    kick_budget = max(10, min(40, 2200 // max(days, 1)))
    stalls = 0
    for _ in range(kick_budget):
        cand = best_assign[:]
        cand_counts = best_counts[:]
        for _kick in range(rng.randint(2, 5)):
            a = rng.randrange(days)
            b = rng.randrange(days)
            # Prefer swapping days a and b when both members may work the other day.
            if (
                a != b
                and cand[a] != cand[b]
                and cand[a] in problem.available[b]
                and cand[b] in problem.available[a]
            ):
                cand[a], cand[b] = cand[b], cand[a]
                continue
            options = [i for i in problem.available[a] if i != cand[a]]
            if not options:
                continue
            i = rng.choice(options)
            cand_counts[cand[a]] -= 1
            cand_counts[i] += 1
            cand[a] = i
        cand_consec = _count_consecutive(problem, cand)
        cand_counts, cand_consec = _local_search(problem, cand, cand_counts, cand_consec)
        cand_key = fast_key(cand_counts, cand_consec)
        if cand_key < best_key:
            best_key = cand_key
            best_assign = cand
            best_counts = cand_counts
            best_consec = cand_consec
            stalls = 0
        else:
            stalls += 1
            if stalls >= 14:
                break

    objective = replace(
        _objective(problem, best_counts, best_consec),
        smoothness=_smoothness(problem, best_assign),
    )
    return best_assign, objective


# ---------------------------------------------------------------------------
# Reporting helpers
# ---------------------------------------------------------------------------

def fairness_metrics(values: Sequence[int]) -> dict[str, float]:
    """Return spread, population standard deviation and Gini coefficient.

    All three are 0 for a perfectly even distribution.  The Gini coefficient
    is 0 when every value is equal and approaches 1 when one value holds
    everything; it is defined as 0 when the total is 0.
    """
    vals = [int(v) for v in values]
    if not vals:
        return {"spread": 0.0, "stdev": 0.0, "gini": 0.0}
    n = len(vals)
    total = sum(vals)
    spread = float(max(vals) - min(vals))
    mean = total / n
    stdev = math.sqrt(sum((v - mean) ** 2 for v in vals) / n)
    if total == 0:
        gini = 0.0
    else:
        pair_sum = sum(abs(a - b) for a in vals for b in vals)
        gini = pair_sum / (2 * n * total)
    return {"spread": spread, "stdev": stdev, "gini": gini}
