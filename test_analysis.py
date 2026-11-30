"""Check the reported examples and a bounded donation-credit invariant."""

import json
from pathlib import Path

import policyengine as pe
import pytest
from hypothesis import given
from hypothesis import strategies as st

import analyze
import iowa_counterexample
import kansas_tax_increase


@pytest.fixture(scope="module")
def live_reports():
    return {
        "results.json": analyze.build_report(),
        "iowa_counterexample.json": iowa_counterexample.build_report(),
        "kansas_tax_increase.json": kansas_tax_increase.build_report(),
    }


def test_checked_in_reports_match_live_results(live_reports):
    for filename, report in live_reports.items():
        assert Path(filename).read_text() == json.dumps(report, indent=2) + "\n", filename


def test_reported_examples(live_reports):
    results = live_reports["results.json"]
    base, gift = results["texas_ordinary"]
    assert base["federal_income_tax"] - gift["federal_income_tax"] == 220
    assert gift["net_income_after_gift"] - base["net_income_after_gift"] == -780
    base, gift = results["arizona_qco"]
    assert base["state_income_tax"] - gift["state_income_tax"] == 500
    assert gift["net_income_after_gift"] == base["net_income_after_gift"]
    base, gift = results["uk_savings"]
    assert base["savings_allowance"] == 500
    assert gift["savings_allowance"] == 1_000
    assert base["income_tax"] - gift["income_tax"] == pytest.approx(100.20, abs=0.01)


def test_iowa_deduction_restores_childcare_credit(live_reports):
    report = live_reports["iowa_counterexample.json"]
    base, gift = report["baseline"], report["donation"]
    assert not base["tax_unit_itemizes"] and not gift["tax_unit_itemizes"]
    assert base["ia_taxable_income_consolidated"] == 90_000
    assert gift["ia_taxable_income_consolidated"] == 89_990
    assert base["ia_cdcc"] == 0 and gift["ia_cdcc"] == 180
    assert base["household_tax"] - gift["household_tax"] - 10 == pytest.approx(
        172.58, abs=0.01
    )
    assert report["net_resource_gain_after_gift"] == pytest.approx(172.58, abs=0.01)


def test_kansas_deduction_can_raise_net_tax(live_reports):
    report = live_reports["kansas_tax_increase.json"]
    base, gift = report["before"], report["after"]
    assert base["income_tax"] == gift["income_tax"]
    assert base["cdcc"] - gift["cdcc"] == 10
    assert base["ks_cdcc"] - gift["ks_cdcc"] == 5
    assert report["net_income_tax_increase"] == 5
    assert report["resource_change_after_gift"] == -105


@pytest.fixture(scope="module")
def az_sweep():
    return pe.us.calculate_household(
        people=[{"age": 40, "employment_income": 100_000}],
        tax_unit={"filing_status": "SINGLE"},
        household={"state_code": "AZ", "county_fips": "04013"},
        year=2026,
        axes=[
            [
                {
                    "name": "az_charitable_contributions_to_qualifying_charitable_organizations",
                    "min": 0,
                    "max": 506,
                    "count": 507,
                }
            ]
        ],
        extra_variables=["az_charitable_contributions_credit", "state_income_tax"],
    )


@given(donation=st.integers(min_value=0, max_value=506))
def test_qco_full_credit_for_gifts_through_cap(az_sweep, donation):
    """Enough tax liability: each dollar of gift replaces a dollar of tax."""
    tax = az_sweep.tax_unit.state_income_tax
    credit = az_sweep.tax_unit.az_charitable_contributions_credit
    assert 0 <= credit[donation] <= donation
    assert tax[0] - tax[donation] == pytest.approx(donation, abs=0.01)


def test_qco_helper_enforces_2026_cap():
    gift = analyze.us_case("AZ", 506, qco=True)
    assert gift["az_charitable_credit"] == 506
    assert gift["nonitemizer_deduction"] == 0
    with pytest.raises(ValueError, match="up to"):
        analyze.us_case("AZ", 506.01, qco=True)


def test_uk_individual_and_axis_paths_agree():
    """Differential check of scalar runs against a vectorized sweep."""
    result = pe.uk.calculate_household(
        people=[
            {"age": 40, "employment_income": 49_271, "savings_interest_income": 1_000}
        ],
        household={"region": "LONDON"},
        year=2026,
        axes=[[{"name": "gift_aid", "min": 0, "max": 2, "count": 3}]],
        extra_variables=["income_tax", "savings_allowance"],
    )
    for index in range(3):
        row = analyze.uk_savings_case(index)
        assert result.person[0].income_tax[index] == pytest.approx(
            row["income_tax"], abs=0.01
        )
        assert result.person[0].savings_allowance[index] == row["savings_allowance"]
    assert result.person[0].savings_allowance == [500, 1_000, 1_000]
