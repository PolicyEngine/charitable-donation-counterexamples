"""Replay unusual records in a closed, managed household cohort.

Outputs contain record-level values and therefore stay ignored. The replay
enumerates tax-unit itemization choices within each selected household.
"""

import gc

import policyengine as pe
from policyengine.core.scoping_strategy import RowFilterStrategy

from population_run import (
    check_bundle,
    load_run,
    read_pickle,
    scenario_paths,
    screen_hits,
    write_json,
)
from population_search import log

EXTRAS = [
    "household_id",
    "household_net_income",
    "household_tax",
    "household_benefits",
    "charitable_cash_donations",
    "income_tax",
    "state_income_tax",
    "taxable_income",
    "tax_unit_itemizes",
    "charitable_deduction_for_non_itemizers",
    "charitable_deduction",
    "cdcc",
    "cdcc_potential",
    "ks_cdcc",
    "nj_cdcc",
    "ok_child_care_child_tax_credit",
    "me_child_care_credit",
    "la_refundable_cdcc",
    "la_non_refundable_cdcc",
    "ga_itemizer_credit_potential",
    "ia_cdcc",
    "dc_kccatc",
    "md_deductions",
    "md_standard_deduction",
    "md_itemized_deductions",
    "md_taxable_income",
    "md_income_tax",
    "md_local_income_tax_before_credits",
    "va_deductions",
    "va_standard_deduction",
    "va_itemized_deductions",
    "va_taxable_income",
    "va_income_tax",
    "tax_liability_if_itemizing",
    "tax_liability_if_not_itemizing",
]


def snapshot(sim, year):
    return {
        name: sim.calc(name, period=year, map_to="household")
        for name in EXTRAS
        if name in sim.tax_benefit_system.variables
    }


def main():
    run, manifest = load_run()
    year = manifest["summary"]["year"]
    replay_path = run / manifest["replay"]
    ids = read_pickle(run / manifest["household_ids"])
    selected = set()
    scenarios = []
    for amount, path in sorted(scenario_paths(run, manifest).items()):
        result = read_pickle(path)
        if amount == 0:
            continue
        candidates, tax_increase = screen_hits(result)
        selected.update(int(value) for value in ids[candidates])
        if amount == 1:
            selected.update(int(value) for value in ids[tax_increase])
        scenarios.append(amount)
    if not selected:
        write_json(replay_path, {"unit_context": [], "rows": []})
        log("No records selected for replay")
        return
    log(f"Replaying {len(selected)} households")
    base = pe.us.managed_microsimulation(
        scoping_strategy=RowFilterStrategy(
            variable_name="household_id", variable_value=sorted(selected)
        )
    )
    check_bundle(manifest, base.policyengine_bundle)
    household_ids = base.calc("household_id", period=year)
    assert set(household_ids) == selected, "Scoped replay omitted households"
    base_out = snapshot(base, year)
    cash = base.calc("charitable_cash_donations", period=year)
    heads = base.calc("is_tax_unit_head", period=year)
    units = base.calc("tax_unit_id", period=year)
    person_units = base.calc("tax_unit_id", period=year, map_to="person")
    person_households = base.calc("household_id", period=year, map_to="person")
    # Only structural ID memberships are handled here; monetary quantities
    # and weights continue to use the engine's entity mapping.
    unit_household = {}
    for unit_id, household_id in zip(person_units, person_households):
        previous = unit_household.setdefault(int(unit_id), int(household_id))
        assert previous == int(household_id)
    household_units = {}
    unit_rank = {}
    for unit_id in units:
        group = household_units.setdefault(unit_household[int(unit_id)], [])
        unit_rank[int(unit_id)] = len(group)
        group.append(int(unit_id))
    max_units = max(len(group) for group in household_units.values())
    assert max_units <= 6, "Split a cohort with many tax units into smaller replays"
    ranks = units.map(unit_rank)
    modes = ["automatic", *range(2**max_units)]
    filing_status = base.calc("filing_status", period=year)
    unit_context = [
        {
            "household_id": unit_household[int(unit_id)],
            "tax_unit_id": int(unit_id),
            "rank": unit_rank[int(unit_id)],
            "filing_status": str(filing_status.iloc[index]),
        }
        for index, unit_id in enumerate(units)
    ]
    result_rows = []
    for amount in [0, *scenarios]:
        for mode in modes:
            name = f"replay_{amount:g}_{mode}"
            branch = base.get_branch(name)
            branch.set_input("charitable_cash_donations", year, cash + heads * amount)
            if mode != "automatic":
                branch.set_input(
                    "tax_unit_itemizes",
                    year,
                    ranks.map(lambda rank, mode=mode: (mode >> int(rank)) & 1),
                )
            branch.drop_computed_arrays()
            out = snapshot(branch, year)
            for index, household_id in enumerate(household_ids):
                added_gift = (
                    out["charitable_cash_donations"].iloc[index]
                    - base_out["charitable_cash_donations"].iloc[index]
                )
                result_rows.append(
                    {
                        "household_id": int(household_id),
                        "gift_per_tax_unit": amount,
                        "mode": mode,
                        "actual_added_gift": float(added_gift),
                        "outputs": {
                            key: float(series.iloc[index])
                            for key, series in out.items()
                        },
                    }
                )
            base.branches.pop(name)
            del branch, out
            gc.collect()
            log(f"Finished {name}")
    write_json(replay_path, {"unit_context": unit_context, "rows": result_rows})
    log("Replay completed")


if __name__ == "__main__":
    main()
