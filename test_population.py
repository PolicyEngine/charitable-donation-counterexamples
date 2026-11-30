"""Exercise population reporting with synthetic households and model outputs."""

import json
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

import inspect_population
import population_search
import replay_candidates
import summarize_replays
from population_run import load_run, scenario_paths, write_json

IDS = (101, 102, 103)


@pytest.fixture
def population(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    dataset = tmp_path / "synthetic.h5"
    pd.DataFrame({"household_id": IDS, "state_fips": [19, 19, 20]}).to_hdf(
        dataset, key="household"
    )
    bundle = {
        "bundle_id": "synthetic",
        "runtime_dataset_source": str(dataset),
        "runtime_dataset_sha256": sha256(dataset.read_bytes()).hexdigest(),
    }
    options = {"rates": dict.fromkeys(IDS, 0), "zero_drift": False}
    variables = {
        "household_net_income",
        "household_tax",
        "household_benefits",
        "household_market_income",
        "household_health_costs",
        "charitable_cash_donations",
        "tax_unit_itemizes",
        "aca_ptc",
        "cdcc",
        "ks_cdcc",
    }

    class Simulation:
        def __init__(self, ids=IDS):
            self.ids = pd.Series(list(ids))
            self.cash = pd.Series(0.0, index=self.ids.index)
            self.mode = None
            self.gift_set = False
            self.branch_name = "baseline"
            self.branches = {}
            self.tax_benefit_system = SimpleNamespace(variables=variables)
            self.policyengine_bundle = bundle

        def calc(self, name, period, map_to=None):
            tax = 100 + (period - 2026) - self.cash * self.ids.map(options["rates"])
            if self.mode is not None:
                tax = 70 + (period - 2026) + self.mode * 35
            return {
                "household_id": self.ids,
                "tax_unit_id": self.ids,
                "is_tax_unit_head": pd.Series(1, index=self.ids.index),
                "filing_status": pd.Series("SINGLE", index=self.ids.index),
                "household_tax": tax,
                "household_net_income": 1000 - tax,
                "household_market_income": pd.Series(1000, index=self.ids.index),
                "charitable_cash_donations": self.cash,
                "tax_unit_itemizes": self.mode
                if self.mode is not None
                else self.cash * 0,
                "cdcc": 10 - self.cash,
                "ks_cdcc": 5 - self.cash / 2,
                "aca_ptc": self.cash * 0
                + 0.01 * (self.gift_set and options["zero_drift"]),
            }.get(name, self.cash * 0)

        def get_branch(self, name):
            branch = Simulation(self.ids)
            branch.branch_name = name
            self.branches[name] = branch
            return branch

        def set_input(self, name, year, value):
            if name == "charitable_cash_donations":
                self.cash = value
                self.gift_set = True
            else:
                self.mode = value

        def drop_computed_arrays(self):
            pass

    def simulate(scoping_strategy=None):
        return Simulation(
            IDS if scoping_strategy is None else scoping_strategy.variable_value
        )

    monkeypatch.setattr(population_search.pe.us, "managed_microsimulation", simulate)
    return options, bundle


def test_manifest_isolates_years_and_requires_declared_files(population):
    _, bundle = population
    population_search.search([100], 2025)
    old_run, _ = load_run()
    population_search.search([0, 10], 2026, baseline_only=True)
    run, manifest = load_run()
    assert run != old_run
    assert set(scenario_paths(run, manifest)) == {0, 10}
    Path("population_summary.json").unlink()
    with pytest.raises(ValueError, match="tax year"):
        population_search.search([10], 2025, reuse_baseline=True)
    with pytest.raises(ValueError, match="not declared"):
        population_search.search([100], 2026, reuse_baseline=True)
    original_hash = bundle["runtime_dataset_sha256"]
    bundle["runtime_dataset_sha256"] = "another-hash"
    with pytest.raises(ValueError, match="runtime_dataset_sha256"):
        population_search.search([10], 2026, reuse_baseline=True)
    bundle["runtime_dataset_sha256"] = original_hash
    population_search.search([100], 2025, reuse_baseline=True, run=old_run)
    assert not Path("population_summary.json").exists()

    population_search.search([0], 2026, reuse_baseline=True)
    with pytest.raises(FileNotFoundError):
        inspect_population.main()
    with pytest.raises(FileNotFoundError):
        replay_candidates.main()
    population_search.search([10], 2026, reuse_baseline=True)
    public = json.loads(Path("population_summary.json").read_text())
    assert public["year"] == 2026
    assert [row["additional_gift_per_tax_unit"] for row in public["scenarios"]] == [
        0,
        10,
    ]
    (run / "ordinary_cash_gift_100.pkl").write_bytes(b"unlisted")
    inspect_population.main()
    reports = json.loads(Path("population_inspection_summary.json").read_text())
    assert [row["additional_gift_per_tax_unit"] for row in reports] == [0, 10]
    replay_candidates.main()
    summarize_replays.main()
    assert validation()["year"] == 2026
    Path(bundle["runtime_dataset_source"]).write_bytes(b"different dataset")
    with pytest.raises(ValueError, match="Inspection dataset"):
        inspect_population.main()


def test_inspection_schema_suppresses_singletons(population):
    options, _ = population
    options["rates"] = dict.fromkeys(IDS, 2)
    population_search.search([10], 2026)
    inspect_population.main()
    (report,) = json.loads(Path("population_inspection_summary.json").read_text())
    cells = report["unverified_candidate_counts_by_state"]
    assert cells == {
        "IA": {"raw_records": 2, "weighted_households": 2, "maximum_net_gain": 10}
    }
    run, manifest = load_run()
    scenario = scenario_paths(run, manifest)[10]
    private_report = scenario.with_stem(f"{scenario.stem}_inspection").with_suffix(
        ".json"
    )
    assert len(json.loads(private_report.read_text())) == 3


def validation():
    return json.loads(Path("population_validation_summary.json").read_text())


def replay_path():
    run, manifest = load_run()
    return run / manifest["replay"]


def test_replay_requires_national_gain_and_every_election(population):
    options, _ = population
    options["rates"][101] = 2
    population_search.search([10], 2025)
    replay_candidates.main()
    summarize_replays.main()
    result = validation()
    assert result["year"] == 2025
    assert result["candidate_household_scenario_observations"] == 1
    assert (
        result["largest_after_gift_gain_among_candidates_after_filing_comparison"]
        == -10
    )

    path = replay_path()
    replay = json.loads(path.read_text())
    automatic_after = next(
        row
        for row in replay["rows"]
        if row["gift_per_tax_unit"] == 10 and row["mode"] == "automatic"
    )
    automatic_after["outputs"]["household_net_income"] -= 30
    write_json(path, replay)
    with pytest.raises(AssertionError, match="national household_net_income"):
        summarize_replays.main()
    automatic_after["outputs"]["household_net_income"] += 30
    replay["rows"] = [row for row in replay["rows"] if row["mode"] == "automatic"]
    write_json(path, replay)
    with pytest.raises(AssertionError, match="each household, gift and itemization"):
        summarize_replays.main()


@pytest.mark.parametrize("tax_increase", [False, True])
def test_replay_without_positive_candidates(population, tax_increase):
    options, _ = population
    if tax_increase:
        options["rates"][103] = -0.03
    population_search.search([1], 2026)
    replay_candidates.main()
    summarize_replays.main()
    result = validation()
    assert result["candidate_household_scenario_observations"] == 0
    assert (
        result["largest_after_gift_gain_among_candidates_after_filing_comparison"]
        is None
    )
    key = "one_dollar_gift_tax_increase_records_confirmed_to_lose_childcare_credits"
    assert result[key] == int(tax_increase)
    if tax_increase:
        path = replay_path()
        replay = json.loads(path.read_text())
        for row in replay["rows"]:
            if row["gift_per_tax_unit"] == 1 and row["mode"] == "automatic":
                row["outputs"]["household_tax"] = 100.01
        write_json(path, replay)
        with pytest.raises(
            AssertionError, match="lost a national household tax increase"
        ):
            summarize_replays.main()
    else:
        assert json.loads(replay_path().read_text()) == {"unit_context": [], "rows": []}


def test_zero_gift_rejects_one_cent_change(population):
    options, _ = population
    options["zero_drift"] = True
    with pytest.raises(AssertionError, match="Zero-gift control changed aca_ptc"):
        population_search.search([0], 2026)
