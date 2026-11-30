"""Inspect population candidates without publishing record-level data."""

import json
from hashlib import file_digest
from pathlib import Path

import pandas as pd
import us


from population_run import load_run, read_pickle, scenario_paths, screen_hits


def main():
    run, manifest = load_run()
    ids = read_pickle(run / manifest["household_ids"])
    # Geography is an input label only. Aggregates below remain MicroSeries
    # operations; no raw survey weights are fetched or reconstructed.
    provenance = manifest["summary"]["provenance"]
    dataset = Path(provenance["runtime_dataset_source"])
    with dataset.open("rb") as handle:
        if file_digest(handle, "sha256").hexdigest() != provenance["runtime_dataset_sha256"]:
            raise ValueError("Inspection dataset does not match the population run")
    households = pd.read_hdf(dataset, "household")
    fips_by_id = households.set_index("household_id")["state_fips"]
    states = ids.map(fips_by_id).map(
        lambda code: us.states.lookup(str(int(code)).zfill(2)).abbr
    )
    reports = []
    for amount, path in sorted(scenario_paths(run, manifest).items()):
        result = read_pickle(path)
        gain = result["net_gain"]
        candidate, _ = screen_hits(result)
        counts = {}
        for state in states[candidate].unique():
            keep = candidate & (states == state)
            state_gains = gain[keep]
            if len(state_gains) < 2:
                continue
            counts[state] = {
                "raw_records": len(state_gains),
                "weighted_households": float(keep.sum()),
                "maximum_net_gain": float(state_gains.max()),
            }
        report = {
            "additional_gift_per_tax_unit": amount,
            "unverified_candidate_counts_by_state": counts,
            "mean_added_gift_per_household": float(result["added_gift"].mean()),
            "mean_household_tax_reduction": float(
                (-result["delta"]["household_tax"]).mean()
            ),
            "mean_net_income_change_after_gift": float(gain.mean()),
            "tax_reduction_share_of_added_gifts": float(
                (-result["delta"]["household_tax"]).sum() / result["added_gift"].sum()
            )
            if amount
            else None,
            "maximum_household_benefit_change": float(
                result["delta"]["household_benefits"].abs().max()
            ),
            "maximum_aca_credit_change": float(result["delta"]["aca_ptc"].abs().max()),
        }
        reports.append(report)
        # All record IDs and cell values stay in the ignored directory.
        rows = []
        for index in gain[candidate].sort_values(ascending=False).head(30).index:
            rows.append(
                {
                    "household_id": int(ids.loc[index]),
                    "record_index": int(index),
                    "state": states.loc[index],
                    "additional_gift": float(result["added_gift"].loc[index]),
                    "net_gain": float(gain.loc[index]),
                    "delta": {
                        key: float(series.loc[index])
                        for key, series in result["delta"].items()
                    },
                    "after": {
                        key: float(series.loc[index])
                        for key, series in result["out"].items()
                    },
                }
            )
        path.with_stem(f"{path.stem}_inspection").with_suffix(".json").write_text(
            json.dumps(rows, indent=2) + "\n"
        )
    Path("population_inspection_summary.json").write_text(
        json.dumps(reports, indent=2) + "\n"
    )
    print(json.dumps(reports, indent=2))


if __name__ == "__main__":
    main()
