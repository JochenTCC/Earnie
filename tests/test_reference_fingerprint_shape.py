"""Reference fingerprints keep one tuple shape per kind (SonarCloud S8495)."""

from __future__ import annotations

import pytest

from data.tared_slot_prices import TARED_PRICING_KEY
from house_config.planning_flex_bridge import (
    hardware_reference_fingerprint,
    profile_reference_fingerprint,
    reference_fingerprint,
)

_EMPTY = ("", None, None, None, ())


@pytest.mark.parametrize("params", [None, {}, {"pv_kwp": 5.0}])
def test_params_without_profile_or_pricing_give_empty_fields(params):
    assert profile_reference_fingerprint(params) == _EMPTY


def test_profile_and_pricing_fill_the_same_shape():
    params = {
        "_house_profile": {"id": "h1"},
        TARED_PRICING_KEY: {
            "land": "AT",
            "region": "VKW",
            "netznutzung": {"ne": 7},
            "user_fixed": {"import": {"vat_percent": 20}},
        },
    }
    assert profile_reference_fingerprint(params) == (
        "h1",
        "AT",
        "VKW",
        (("ne", "7"),),
        (("import", 20.0),),
    )


@pytest.mark.parametrize("params", [None, {}, {"tariff": "x"}])
def test_hardware_fingerprint_without_pv_is_an_empty_3_tuple(params):
    assert hardware_reference_fingerprint(params) == (0.0, (), "")


def test_hardware_fingerprint_with_pv_keeps_the_3_tuple_shape():
    fingerprint = hardware_reference_fingerprint({"pv_kwp": 7.5})
    assert len(fingerprint) == 3
    assert fingerprint[0] == 7.5


def test_profile_without_pricing_keeps_the_5_tuple_shape():
    assert profile_reference_fingerprint({"_house_profile": {"id": "h1"}}) == (
        "h1",
        None,
        None,
        None,
        (),
    )


def test_none_and_empty_params_share_one_reference():
    assert reference_fingerprint(None) == reference_fingerprint({})
