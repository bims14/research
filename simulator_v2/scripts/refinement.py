"""Paired checks of individual v2 assumptions, with frozen historical inputs."""
import argparse
from bisect import bisect_right
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from functools import partial
from itertools import accumulate
import json
import math
from statistics import mean

from common import DAY, TRAIN, VALID, WORK, db, rows, write
from engine import AuctionEngine, Fitted, HistoricalBehaviorPolicy, MarketIndex, Simulation, TripEngine, unit
from fit_bid_recency import RECENCY_EDGES, recency_keys
from fit_idle_movement import movement_context
from fit_search_radius import radius_context
from fit_trip_duration import trip_context
from model import conditional
from replay import actual


class ImmediateLossAuction(AuctionEngine):
    """Sensitivity bound for the unrecorded duration of unsuccessful bids."""

    def send(self, *args, **kwargs):
        won, done, price, lag = super().send(*args, **kwargs)
        return won, done, price, lag if won else 0


class SourceAuctionFit(Fitted):
    def prob(self, group, keys):
        # Compare the full auction context with the corresponding
        # source-only estimate from the same training observations.
        return super().prob(group, keys[:1] if group in {"win", "complete"} else keys)


class DriverActivityPolicy(HistoricalBehaviorPolicy):
    def __init__(self, fit, activity):
        super().__init__(fit)
        self.activity = activity

    def bid_delay(self, *args, round_seconds=True):
        delay = super().bid_delay(*args, round_seconds=False) / self.activity
        return math.ceil(delay) if round_seconds and math.isfinite(delay) else delay


class RecencyPolicy(HistoricalBehaviorPolicy):
    anchor = None

    def __init__(self, fit, group, activity=1.0):
        super().__init__(fit)
        self.group = group
        self.activity = activity

    def bid_delay(self, zone, time, market, size, draw, *, round_seconds=True):
        if not size:
            return math.inf
        threshold = -math.log(max(1e-12, 1-draw))
        elapsed = None if self.anchor is None else time-self.anchor
        edges = [edge-elapsed for edge in RECENCY_EDGES if edge>elapsed] if elapsed is not None else []
        previous = 0.
        for boundary in (*edges, math.inf):
            rate = self.activity * self.fit.prob(self.group, recency_keys(
                zone, time, market, size, None if elapsed is None else elapsed+previous
            ))
            available = boundary-previous
            if rate and threshold/rate <= available:
                delay = previous + threshold/rate
                return math.ceil(delay) if round_seconds else delay
            if math.isinf(boundary):
                return math.inf
            threshold -= rate*available
            previous = boundary


class RecencySimulation(Simulation):
    def bid(self, t, *args, **kwargs):
        previous = self.metrics.m["bids"]
        super().bid(t, *args, **kwargs)
        if self.metrics.m["bids"] > previous:
            self.behavior.anchor = t


class AfterTripSimulation(Simulation):
    def refresh_feed(self, t):
        self.behavior.anchor = self.metrics.last_done
        super().refresh_feed(t)


class JointTripEngine(TripEngine):
    def __init__(self, fit, seed, observations):
        super().__init__(fit, seed)
        self.observations = observations

    def durations(self, order, pickup):
        for context in trip_context(order[5], pickup):
            population = self.observations.get(context, ())
            if len(population) >= 30:
                t_pickup, factor = population[int(len(population) * unit(self.seed, order[0], 17))]
                return max(1, t_pickup), max(1, round(order[5] * factor))
        return super().durations(order, pickup)


class RadiusTransitions:
    def __init__(self, histograms):
        self.contexts = {}
        for context, counts in histograms.items():
            if sum(counts.values()) < 30:
                continue
            values = sorted((int(radius), count) for radius, count in counts.items())
            self.contexts[context] = [radius for radius, _ in values], list(accumulate(count for _, count in values))

    def next(self, zone, time, radius, draw):
        for context in reversed(radius_context(zone, time, radius)):
            if context in self.contexts:
                values, cumulative = self.contexts[context]
                return values[bisect_right(cumulative, draw * cumulative[-1])]
        return radius


class DynamicRadiusSimulation(Simulation):
    def refresh_feed(self, t):
        if self.frame_started is not None:
            self.driver.radius = self.radius_transitions.next(
                self.driver.zone, t, self.driver.radius, unit(self.seed, t, 34)
            )
        super().refresh_feed(t)


class IdleMovementSimulation(Simulation):
    phase_since = None

    def set_phase(self, phase, t, reschedule_feed=True):
        if self.driver.phase != phase:
            self.phase_since = t
        super().set_phase(phase, t, reschedule_feed)

    def refresh_feed(self, t):
        if self.driver.phase == "idle" and self.frame_started is not None:
            source = self.driver.zone
            start = max(self.frame_started, self.phase_since or self.frame_started)
            contexts = movement_context(source, start)
            movement = self.movement
            rate = conditional(contexts, movement["rates"])
            probability = -math.expm1(-rate * (t - start))
            if unit(self.seed, t, 35) < probability:
                destinations = movement["destinations"]
                counts = destinations.get(contexts[1]) or destinations.get(contexts[0])
                if counts:
                    threshold = unit(self.seed, t, 36) * sum(counts.values())
                    for zone, count in counts.items():
                        threshold -= count
                        if threshold < 0:
                            self.driver.zone = zone
                            self.present = {}
                            self.exposure.before = {}
                            self.plan_notice(t, zone)
                            break
        super().refresh_feed(t)


def task_runs(task, variants, seeds):
    day, shifts = task
    model = json.loads((WORK / "calibrated.json").read_text())
    fit = Fitted(model)
    source_variants = {"source_auction", "after_trip_source", "joint_source"}
    joint_variants = {"after_trip_joint", "joint_source"}
    trip_variants = {"after_trip", "after_trip_source", "after_trip_driver"} | joint_variants
    activity_variants = {"driver_activity", "after_trip_driver"}
    source_fit = SourceAuctionFit(model) if source_variants & set(variants) else None
    raw_fit = (Fitted({**model, "beta": json.loads((WORK / "raw_choice.json").read_text())["beta"]})
               if "raw_choice" in variants else None)
    radius_transitions = (RadiusTransitions(json.loads((WORK / "search_radius.json").read_text()))
                          if "dynamic_radius" in variants else None)
    movement = (json.loads((WORK / "idle_movement.json").read_text())
                if "idle_movement" in variants else None)
    activity = (json.loads((WORK / "driver_activity.json").read_text())["factors"]
                if activity_variants & set(variants) else None)
    paired_durations = (json.loads((WORK / "trip_duration.json").read_text())["samples"]
                        if joint_variants & set(variants) else None)
    groups_to_load = {"after_trip"} if trip_variants & set(variants) else set()
    groups_to_load.update({"bid_recency"} & set(variants))
    for group in groups_to_load:
        fit.data["stats"][group] = json.loads((WORK / f"{group}.json").read_text())
    simulation_types = {"dynamic_radius": DynamicRadiusSimulation, "idle_movement": IdleMovementSimulation,
                        "bid_recency": RecencySimulation}
    simulation_types.update({name: AfterTripSimulation for name in trip_variants})
    with db() as connection:
        index = MarketIndex(connection, day * DAY, max(s["shift_end"] for s in shifts), model["lookback"])
        out = []
        for shift in shifts:
            sid = shift["shift_id"]
            frames = []
            last = -10**9
            initial = None
            for t, zone, radius, ids in connection.execute(
                "SELECT t,zone,radius,ids FROM feed WHERE shift_id=? ORDER BY t,rowid", (sid,)
            ):
                if t - last < 15:
                    continue
                frames.append(ids.count(";") + 1 if ids else 0)
                last = t
                if initial is None and zone in index.zones:
                    initial = (t, zone, radius)
            if initial is None or initial[0] > shift["shift_start"] + 300 or initial[2] <= 0:
                continue
            history = actual(connection, index, shift, frames)
            for seed in seeds:
                derived = int(unit(seed, sid) * 2**50)
                closing_times = {}
                out.append(dict(shift=sid, driver=shift["driver_id"], day=day + 1, seed=seed,
                                variant="history", **history))
                for variant in variants:
                    policy_fit = source_fit if variant in source_variants else raw_fit if variant == "raw_choice" else fit
                    simulation = simulation_types.get(variant, Simulation)
                    sim = simulation(index, policy_fit, shift, initial, derived,
                                     include_refresh_boundary=variant == "boundary",
                                     continuous_feed_clock=variant in (
                                         {"continuous_clock", "bid_recency"} | trip_variants | source_variants
                                     ))
                    sim.market.closes = closing_times
                    if variant == "dynamic_radius":
                        sim.radius_transitions = radius_transitions
                    if variant == "idle_movement":
                        sim.movement = movement
                    if variant == "driver_activity":
                        sim.behavior = DriverActivityPolicy(fit, activity.get(str(shift["driver_id"]), 1.0))
                    if variant in joint_variants:
                        sim.trip = JointTripEngine(fit, derived, paired_durations)
                    if variant == "bid_recency" or variant in trip_variants:
                        group = "after_trip" if variant in trip_variants else variant
                        factor = activity.get(str(shift["driver_id"]), 1.0) if variant in activity_variants else 1.0
                        sim.behavior = RecencyPolicy(fit, group, factor)
                    if variant == "immediate_loss":
                        sim.auction = ImmediateLossAuction(index, fit, sim.market, derived)
                    result = sim.run()
                    out.append(dict(shift=sid, driver=shift["driver_id"], day=day + 1, seed=seed,
                                    variant=variant, **{name: result[name] for name in history}))
    print(f"day {day + 1}: {len(out)} rows", flush=True)
    return out


def aggregate(data):
    by_variant = defaultdict(list)
    for row in data:
        by_variant[row["variant"]].append(row)
    metrics = ("gross", "bids", "rides", "pickup", "drive", "feed_size", "notices", "feed_bids", "notice_bids")
    results = {}
    for variant, records in by_variant.items():
        summary = {name: mean(row[name] for row in records) for name in metrics}
        summary["zero"] = mean(row["gross"] == 0 for row in records)
        gaps = [row for row in records if row["gap_n"]]
        if gaps:
            summary["gap"] = sum(row["gap"] * row["gap_n"] for row in gaps) / sum(row["gap_n"] for row in gaps)
        results[variant] = summary
    histories = results.pop("history")
    return [
        dict(variant=variant, metric=metric, historical=histories[metric], simulated=value,
             relative=(value / histories[metric] - 1) if histories[metric] else "",
             shifts=len({row["shift"] for row in by_variant[variant]}),
             seeds=len({row["seed"] for row in by_variant[variant]}))
        for variant, summary in results.items()
        for metric, value in summary.items()
        if metric in histories
    ]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--split", default="validation", choices=("validation", "test"))
    parser.add_argument("--variants", default="baseline,boundary,immediate_loss,raw_choice,dynamic_radius,idle_movement")
    parser.add_argument("--seeds", default="109,577,1091")
    parser.add_argument("--per-day", type=int, help="Use a uniformly spaced subset for a quick probe.")
    parser.add_argument("--workers", type=int, default=3)
    args = parser.parse_args()
    variants = tuple(args.variants.split(","))
    if set(variants) - {"baseline", "boundary", "continuous_clock", "immediate_loss", "raw_choice",
                        "dynamic_radius", "idle_movement", "driver_activity", "bid_recency", "after_trip",
                        "source_auction", "after_trip_source", "after_trip_driver", "after_trip_joint",
                        "joint_source"}:
        parser.error("unknown variant")
    if args.per_day is not None and args.per_day <= 0:
        parser.error("--per-day must be positive")
    seeds = tuple(map(int, args.seeds.split(",")))
    groups = defaultdict(list)
    start, stop = (TRAIN, VALID) if args.split == "validation" else (VALID, 21 * DAY)
    with db() as connection:
        for row in connection.execute(
            "SELECT s.* FROM shifts s JOIN cohort USING(shift_id) "
            "WHERE shift_start>=? AND shift_start<? ORDER BY shift_start,shift_id", (start, stop)
        ):
            groups[row["shift_start"] // DAY].append(dict(row))
    if args.per_day:
        for day, shifts in groups.items():
            n = min(len(shifts), args.per_day)
            groups[day] = [shifts[(2 * i + 1) * len(shifts) // (2 * n)] for i in range(n)]
    run = partial(task_runs, variants=variants, seeds=seeds)
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        data = [row for batch in pool.map(run, sorted(groups.items())) for row in batch]
    name = "-".join((args.split, *variants, args.seeds.replace(",", "_"), str(args.per_day or "all")))
    write(WORK / f"refinement-{name}-paired.csv", data)
    summary = aggregate(data)
    write(WORK / f"refinement-{name}-summary.csv", summary)
    for row in summary:
        if row["metric"] in {"gross", "bids", "rides", "gap", "pickup", "zero"}:
            print(row)


if __name__ == "__main__":
    main()
