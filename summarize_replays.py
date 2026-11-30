"""Publish only aggregate validation results from ignored record replays."""

import json
import math
from collections import Counter
from pathlib import Path

from population_run import (
    load_run,
    read_pickle,
    scenario_paths,
    screen_hits,
    write_json,
)

CREDIT_NAMES = (
    "ks_cdcc",
    "nj_cdcc",
    "ok_child_care_child_tax_credit",
    "me_child_care_credit",
    "la_refundable_cdcc",
    "la_non_refundable_cdcc",
)


def check_outputs(observed, national, position):
    for name in (
        "household_net_income",
        "household_tax",
        "household_benefits",
        "charitable_cash_donations",
    ):
        expected = float(national[name].iloc[position])
        assert abs(observed[name] - expected) <= abs(expected) * 1e-6 + 0.02, (
            f"Automatic replay does not reproduce national {name}"
        )
    assert (
        observed["tax_unit_itemizes"] == national["tax_unit_itemizes"].iloc[position]
    ), "Automatic replay does not reproduce national itemization"


def main():
    run, manifest = load_run()
    ids = read_pickle(run / manifest["household_ids"])
    positions = {int(value): position for position, value in enumerate(ids)}
    baseline = read_pickle(run / manifest["baseline"])
    replay = json.loads((run / manifest["replay"]).read_text())
    rows = {
        (r["household_id"], r["gift_per_tax_unit"], r["mode"]): r
        for r in replay["rows"]
    }
    contexts = replay["unit_context"]
    unit_counts = Counter(row["household_id"] for row in contexts)
    paths = scenario_paths(run, manifest)
    amounts = {0, *paths}
    modes = ["automatic", *range(2 ** max(unit_counts.values()))] if unit_counts else []
    expected_runs = {
        (household_id, amount, mode)
        for household_id in unit_counts
        for amount in amounts
        for mode in modes
    }
    assert len(rows) == len(replay["rows"]) and rows.keys() == expected_runs, (
        "Replay must contain one run for each household, gift and itemization election"
    )
    best_resources = {}
    for (household_id, amount, _), row in rows.items():
        resources = row["outputs"]["household_net_income"] - row["actual_added_gift"]
        assert math.isfinite(resources), (
            "Replay produced non-finite after-gift resources"
        )
        key = (household_id, amount)
        best_resources[key] = max(best_resources.get(key, -math.inf), resources)

    for household_id in unit_counts:
        before = rows[household_id, 0, "automatic"]
        check_outputs(before["outputs"], baseline, positions[household_id])
        assert before["actual_added_gift"] == 0, "Automatic baseline contains a gift"

    selected = set()
    candidate_ids = set()
    gains = []
    count_credit_increases = 0
    for amount, path in paths.items():
        original = read_pickle(path)
        if not amount:
            continue
        candidates, tax_increase = screen_hits(original)
        candidate_households = {int(value) for value in ids[candidates]}
        childcare_households = (
            {int(value) for value in ids[tax_increase]} if amount == 1 else set()
        )
        selected.update(candidate_households | childcare_households)
        assert selected <= unit_counts.keys(), "Replay omitted national screen hits"
        candidate_ids.update(candidate_households)
        for household_id in unit_counts:
            position = positions[household_id]
            before = rows[household_id, 0, "automatic"]["outputs"]
            donation = rows[household_id, amount, "automatic"]
            after = donation["outputs"]
            check_outputs(after, original["out"], position)
            gift = donation["actual_added_gift"]
            expected_gift = float(original["added_gift"].iloc[position])
            assert abs(gift - expected_gift) <= abs(expected_gift) * 1e-6 + 0.02, (
                "Automatic replay does not reproduce national added gift"
            )
            gain = after["household_net_income"] - before["household_net_income"] - gift
            tolerance = float(original["numerical_tolerance"].iloc[position])
            assert abs(gain - original["net_gain"].iloc[position]) <= tolerance, (
                "Automatic replay does not reproduce national net gain"
            )
            if household_id in candidate_households:
                assert gift > 0 and gain > tolerance, (
                    "Automatic replay lost a national gain"
                )
                gains.append(
                    best_resources[household_id, amount]
                    - best_resources[household_id, 0]
                )
            if household_id in childcare_households:
                assert after["household_tax"] - before["household_tax"] > 0.02, (
                    "Automatic replay lost a national household tax increase"
                )
                assert after["cdcc"] < before["cdcc"]
                assert any(
                    after[name] < before[name] - 0.001
                    for name in CREDIT_NAMES
                    if name in after
                )
                count_credit_increases += 1
    assert selected == unit_counts.keys(), (
        "Replay includes households outside the national screen"
    )
    statuses = {
        row["filing_status"] for row in contexts if row["household_id"] in candidate_ids
    }
    assert "SEPARATE" not in statuses, (
        "Check spousal itemization constraints for separate filers"
    )
    assert all(value < 0 for value in gains)
    result = {
        "year": manifest["summary"]["year"],
        "candidate_household_scenario_observations": len(gains),
        "unique_candidate_households": len(candidate_ids),
        "candidate_filing_statuses": sorted(statuses),
        "candidate_observations_with_positive_gain_after_comparing_filing_choices": sum(
            value > 0 for value in gains
        ),
        "largest_after_gift_gain_among_candidates_after_filing_comparison": max(
            gains, default=None
        ),
        "replayed_households": len(unit_counts),
        "itemization_configurations_including_automatic_per_amount": len(modes),
        "tested_amounts_in_replay": sorted(amounts) if rows else [],
        "one_dollar_gift_tax_increase_records_confirmed_to_lose_childcare_credits": count_credit_increases,
        "interpretation": (
            "All positive national-screen observations disappear when each household's baseline and donation filing choices are compared."
            if gains
            else "The national screen found no positive candidate observations."
        )
        + " The national screen does not prove no legal donation counterexample exists; the separate synthetic Iowa example demonstrates one.",
        "privacy": "No record identifiers or record-level input files are published.",
    }
    write_json(Path("population_validation_summary.json"), result)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
