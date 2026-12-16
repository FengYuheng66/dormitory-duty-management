"""Unit tests for dorm_duty.scheduler (pure algorithm, no files involved)."""

from __future__ import annotations

import itertools
import random
import unittest
from datetime import date, timedelta

from dorm_duty.errors import ValidationError
from dorm_duty.scheduler import build_schedule, fairness_metrics

NAMES = ["A", "B", "C", "D"]
START = date(2026, 12, 15)


def make_days(count: int, start: date = START) -> list[date]:
    return [start + timedelta(days=i) for i in range(count)]


def random_instance(rng: random.Random, days_count: int, n: int):
    """Random interval-based absence instance: (names, days, is_available, base)."""
    names = NAMES[:n]
    days = make_days(days_count)
    blocked = {name: set() for name in names}
    for name in names:
        for _ in range(rng.randint(0, 2)):
            begin = rng.randrange(days_count)
            length = rng.randint(1, max(1, int(days_count * 0.4)))
            for index in range(begin, min(days_count, begin + length)):
                blocked[name].add(index)
    index_of = {day: i for i, day in enumerate(days)}
    base = [rng.randint(0, 3) for _ in names]

    def is_available(member: str, day: date) -> bool:
        return index_of[day] not in blocked[member]

    return names, days, is_available, base


def brute_force(names, days, allowed, base, mode) -> tuple[int, int, int, int]:
    """Enumerate every feasible assignment and return the best objective key."""
    active = [i for i in range(len(names)) if any(i in options for options in allowed)]
    best = None
    for combo in itertools.product(*allowed):
        loads = list(base)
        for i in combo:
            loads[i] += 1
        spread = max(loads[i] for i in active) - min(loads[i] for i in active)
        consecutive = sum(
            1 for k in range(1, len(days))
            if (days[k] - days[k - 1]).days == 1 and combo[k] == combo[k - 1]
        )
        if mode == "proportional":
            a_sum = sum(sum(1 for options in allowed if i in options) for i in active)
            total = sum(loads[i] for i in active)
            avail_count = [sum(1 for options in allowed if i in options) for i in range(len(names))]
            variance = sum((a_sum * loads[i] - total * avail_count[i]) ** 2 for i in active)
        else:
            k = len(active)
            total = sum(loads[i] for i in active)
            variance = sum((k * loads[i] - total) ** 2 for i in active)
        running = list(base)
        smoothness = 0
        for i in combo:
            running[i] += 1
            smoothness += max(running[j] for j in active) - min(running[j] for j in active)
        key = (variance, spread, consecutive, smoothness) if mode == "proportional" else (
            spread, consecutive, smoothness, variance
        )
        if best is None or key < best:
            best = key
    return best


class ExactSolverTests(unittest.TestCase):
    def test_exact_matches_brute_force_on_tiny_instances(self):
        rng = random.Random(2026)
        for trial in range(40):
            n = rng.choice([3, 4])
            day_count = rng.randint(3, 6)
            names = NAMES[:n]
            days = make_days(day_count)
            # Random non-empty availability subset for every day.
            subset_by_day = []
            for _ in range(day_count):
                while True:
                    subset = tuple(i for i in range(n) if rng.random() < 0.7)
                    if subset:
                        break
                subset_by_day.append(subset)
            base = [rng.randint(0, 2) for _ in names]
            allowed_by_member = {
                name: {day for day, subset in zip(days, subset_by_day) if i in subset}
                for i, name in enumerate(names)
            }
            mode = "equal" if trial % 2 == 0 else "proportional"
            result = build_schedule(
                names, days, lambda m, d: d in allowed_by_member[m], base, mode=mode, exact="exact"
            )
            expected = brute_force(names, days, subset_by_day, base, mode)
            self.assertEqual(result.objective.key(mode), expected, msg=f"trial {trial}")
            self.assertEqual(result.method, "exact")

    def test_optimality_with_base_loads(self):
        # A already has 5 duties; the others must catch up as far as possible.
        result = build_schedule(NAMES, make_days(6), lambda m, d: True, [5, 0, 0, 0])
        self.assertEqual(result.new_counts, {"A": 0, "B": 2, "C": 2, "D": 2})
        self.assertEqual(result.loads, {"A": 5, "B": 2, "C": 2, "D": 2})
        self.assertEqual(result.objective.spread, 3)
        self.assertEqual(result.objective.consecutive, 0)


class HeuristicSolverTests(unittest.TestCase):
    def test_heuristic_never_beats_or_breaks_exact(self):
        rng = random.Random(42)
        for mode in ("equal", "proportional"):
            for trial in range(30):
                n = rng.choice([3, 4])
                names, days, is_available, base = random_instance(rng, rng.randint(6, 14), n)
                exact = build_schedule(names, days, is_available, base, mode=mode, exact="exact")
                heuristic = build_schedule(names, days, is_available, base, mode=mode, exact="heuristic")
                self.assertEqual(heuristic.method, "heuristic")
                # The exact solver is optimal, so no heuristic result can be strictly better.
                self.assertLessEqual(exact.objective.key(mode), heuristic.objective.key(mode))
                # Both solvers must respect absences.
                for day, member in heuristic.assignments.items():
                    self.assertTrue(is_available(member, day))

    def test_heuristic_matches_exact_on_most_random_instances(self):
        rng = random.Random(42)
        matches = total = 0
        for mode in ("equal", "proportional"):
            for _ in range(30):
                n = rng.choice([3, 4])
                names, days, is_available, base = random_instance(rng, rng.randint(6, 14), n)
                exact = build_schedule(names, days, is_available, base, mode=mode, exact="exact")
                heuristic = build_schedule(names, days, is_available, base, mode=mode, exact="heuristic")
                total += 1
                if exact.objective.fast_key(mode) == heuristic.objective.fast_key(mode):
                    matches += 1
        self.assertGreaterEqual(matches / total, 0.95, msg=f"{matches}/{total} matched")

    def test_heuristic_long_horizon_is_perfectly_balanced(self):
        result = build_schedule(
            NAMES, make_days(120), lambda m, d: True, [0, 0, 0, 0], exact="heuristic"
        )
        self.assertEqual(result.method, "heuristic")
        self.assertEqual(set(result.new_counts.values()), {30})
        self.assertEqual(result.objective.spread, 0)
        self.assertEqual(result.objective.consecutive, 0)

    def test_heuristic_is_deterministic(self):
        rng = random.Random(7)
        names, days, is_available, base = random_instance(rng, 70, 4)
        first = build_schedule(names, days, is_available, base, exact="heuristic")
        second = build_schedule(names, days, is_available, base, exact="heuristic")
        self.assertEqual(first.assignments, second.assignments)
        self.assertEqual(first.objective, second.objective)


class ConstraintTests(unittest.TestCase):
    def test_random_instances_respect_all_constraints(self):
        rng = random.Random(99)
        for trial in range(90):
            n = rng.choice([2, 3, 4])
            day_count = rng.randint(1, 45)
            names, days, is_available, base = random_instance(rng, day_count, n)
            mode = "equal" if trial % 2 == 0 else "proportional"
            result = build_schedule(names, days, is_available, base, mode=mode)

            # Every open day is assigned to exactly one available member.
            open_days = [day for day in days if any(is_available(m, day) for m in names)]
            closed_days = [day for day in days if day not in open_days]
            self.assertEqual(sorted(result.assignments), open_days)
            self.assertEqual(list(result.closed_days), closed_days)
            for day, member in result.assignments.items():
                self.assertIn(member, names)
                self.assertTrue(is_available(member, day), msg=f"trial {trial}: {member} is away on {day}")

            # Counts add up.
            for name in names:
                expected = sum(1 for member in result.assignments.values() if member == name)
                self.assertEqual(result.new_counts[name], expected)
                self.assertEqual(result.loads[name], base[names.index(name)] + expected)

    def test_closed_day_when_everyone_is_away(self):
        days = make_days(5)
        closed = days[2]

        def is_available(member, day):
            return day != closed

        result = build_schedule(NAMES, days, is_available, [0, 0, 0, 0])
        self.assertEqual(list(result.closed_days), [closed])
        self.assertNotIn(closed, result.assignments)
        self.assertEqual(len(result.assignments), 4)
        for day, member in result.assignments.items():
            self.assertTrue(is_available(member, day))

    def test_no_open_days_returns_trivial_result(self):
        days = make_days(3)
        result = build_schedule(NAMES, days, lambda m, d: False, [2, 1, 0, 0])
        self.assertEqual(result.method, "trivial")
        self.assertEqual(result.assignments, {})
        self.assertEqual(list(result.closed_days), days)
        self.assertEqual(result.active, ())
        self.assertEqual(result.new_counts, {"A": 0, "B": 0, "C": 0, "D": 0})
        self.assertEqual(result.loads, {"A": 2, "B": 1, "C": 0, "D": 0})
        self.assertEqual(result.objective.spread, 0)

    def test_single_active_member_does_every_open_day(self):
        # Only A is ever present; inactive members are excluded from fairness.
        result = build_schedule(NAMES, make_days(5), lambda m, d: m == "A", [0, 0, 0, 0])
        self.assertEqual(result.assignments, {day: "A" for day in make_days(5)})
        self.assertEqual(result.active, ("A",))
        self.assertEqual(result.objective.spread, 0)
        self.assertEqual(result.objective.consecutive, 4)

    def test_closed_day_breaks_calendar_adjacency(self):
        # Days 1 and 3 are open (only A present), day 2 is closed: A works
        # day 1 and day 3, which are not back-to-back on the calendar.
        days = make_days(3)

        def is_available(member, day):
            return member == "A" and day != days[1]

        result = build_schedule(NAMES, days, is_available, [0, 0, 0, 0])
        self.assertEqual(result.assignments, {days[0]: "A", days[2]: "A"})
        self.assertEqual(result.objective.consecutive, 0)
        self.assertEqual(list(result.closed_days), [days[1]])


class FairnessModeTests(unittest.TestCase):
    def test_equal_mode_is_round_robin_without_absences(self):
        result = build_schedule(NAMES, make_days(30), lambda m, d: True, [0, 0, 0, 0])
        self.assertEqual(result.method, "exact")
        self.assertEqual(sorted(result.new_counts.values()), [7, 7, 8, 8])
        self.assertEqual(result.objective.spread, 1)
        self.assertEqual(result.objective.consecutive, 0)
        # Smooth rotation: the first four days go to four different people and
        # the running spread is 1 after every day except every 4th day.
        self.assertEqual(len(set(list(result.assignments.values())[:4])), 4)
        self.assertEqual(result.objective.smoothness, 30 - 7)
        # Deterministic.
        again = build_schedule(NAMES, make_days(30), lambda m, d: True, [0, 0, 0, 0])
        self.assertEqual(result.assignments, again.assignments)

    def test_proportional_mode_follows_availability(self):
        days = make_days(30)
        away = set(days[10:30])  # A is only present for the first 10 days

        def is_available(member, day):
            return not (member == "A" and day in away)

        proportional = build_schedule(NAMES, days, is_available, [0, 0, 0, 0], mode="proportional")
        # Targets: A = 30 * 10/100 = 3, others = 30 * 30/100 = 9 each.
        self.assertEqual(proportional.new_counts, {"A": 3, "B": 9, "C": 9, "D": 9})
        self.assertEqual(proportional.objective.variance, 0)

        equal = build_schedule(NAMES, days, is_available, [0, 0, 0, 0], mode="equal")
        self.assertIn(equal.new_counts["A"], (7, 8))
        self.assertEqual(sorted(equal.new_counts.values()), [7, 7, 8, 8])
        for day, member in equal.assignments.items():
            self.assertTrue(is_available(member, day))

    def test_equal_mode_never_assigns_absent_member(self):
        days = make_days(21)
        blocked = {"A": set(days[0:10]), "B": set(days[5:9]), "C": set(), "D": set()}

        def is_available(member, day):
            return day not in blocked[member]

        result = build_schedule(NAMES, days, is_available, [0, 0, 0, 0], mode="equal")
        for day, member in result.assignments.items():
            self.assertNotIn(day, blocked[member])
        self.assertLessEqual(result.objective.spread, 2)
        self.assertEqual(result.objective.consecutive, 0)


class ValidationTests(unittest.TestCase):
    def test_rejects_bad_inputs(self):
        days = make_days(3)
        always = lambda m, d: True
        cases = [
            ([], days, always, []),                                        # no members
            (["A", "A"], days, always, [0, 0]),                            # duplicate members
            (["A", " "], days, always, [0, 0]),                            # blank member
            (NAMES, [days[1], days[0], days[2]], always, [0, 0, 0, 0]),    # unsorted days
            (NAMES, [days[0], days[0], days[1]], always, [0, 0, 0, 0]),    # duplicate days
            (NAMES, days, always, [0, 0, 0]),                              # base load length
            (NAMES, days, always, [0, 0, -1, 0]),                          # negative base load
            (NAMES, days, always, [0, 0, True, 0]),                        # bool is not a load
            (NAMES, days, always, {"A": 0, "B": 0, "C": 0, "X": 0}),       # unknown member in base
        ]
        for members, day_list, available, base in cases:
            with self.subTest(members=members, base=base):
                with self.assertRaises(ValidationError):
                    build_schedule(members, day_list, available, base)

    def test_rejects_bad_options(self):
        days = make_days(3)
        always = lambda m, d: True
        with self.assertRaises(ValidationError):
            build_schedule(NAMES, days, always, [0, 0, 0, 0], mode="random")
        with self.assertRaises(ValidationError):
            build_schedule(NAMES, days, always, [0, 0, 0, 0], exact="magic")
        with self.assertRaises(ValidationError):
            build_schedule(NAMES, days, always, [0, 0, 0, 0], exact_max_days=-1)

    def test_solver_selection_and_thresholds(self):
        always = lambda m, d: True
        base = [0] * len(NAMES)
        self.assertEqual(build_schedule(NAMES, make_days(31), always, base).method, "exact")
        self.assertEqual(build_schedule(NAMES, make_days(32), always, base).method, "heuristic")
        self.assertEqual(
            build_schedule(NAMES, make_days(32), always, base, exact="exact").method, "exact"
        )
        self.assertEqual(
            build_schedule(NAMES, make_days(10), always, base, exact="heuristic").method, "heuristic"
        )
        self.assertEqual(
            build_schedule(NAMES, make_days(11), always, base, exact_max_days=10).method, "heuristic"
        )
        six = ["A", "B", "C", "D", "E", "F"]
        result = build_schedule(six, make_days(10), lambda m, d: True, [0] * 6)
        self.assertEqual(result.method, "heuristic")  # more than 5 members: no exact DP


class FairnessMetricsTests(unittest.TestCase):
    def test_perfectly_even(self):
        metrics = fairness_metrics([5, 5, 5, 5])
        self.assertEqual(metrics, {"spread": 0.0, "stdev": 0.0, "gini": 0.0})

    def test_uneven(self):
        metrics = fairness_metrics([4, 0, 0, 0])
        self.assertEqual(metrics["spread"], 4.0)
        self.assertAlmostEqual(metrics["stdev"], 3 ** 0.5)
        self.assertAlmostEqual(metrics["gini"], 0.75)

    def test_empty_and_zero(self):
        self.assertEqual(fairness_metrics([]), {"spread": 0.0, "stdev": 0.0, "gini": 0.0})
        self.assertEqual(fairness_metrics([0, 0, 0]), {"spread": 0.0, "stdev": 0.0, "gini": 0.0})


if __name__ == "__main__":
    unittest.main()
