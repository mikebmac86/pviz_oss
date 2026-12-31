# SPDX-License-Identifier: AGPL-3.0-only
"""The slice parameter contract the frontend tests against is what the API's models say.

tests/contract/slice_params.schema.json is generated from backend/schemas/slices.py by
dev/ci/slice_params_contract.py. The frontend's contract test (frontend/tests/contract/) validates every request
its slice forms build against it; this test fails when a model changed and the file was not regenerated, so the
frontend can never be checked against a stale contract.
"""
from __future__ import annotations

import json
from pathlib import Path

CONTRACT = Path(__file__).resolve().parents[1] / "contract" / "slice_params.schema.json"


def _expected() -> dict:
    from typing import get_args

    from schemas.slices import CORE_PARAM_MODELS, FLAG_PARAM_MODELS, SliceId, SliceMode

    return {
        "slices": {sid: {"kind": "flag" if sid in FLAG_PARAM_MODELS else "core", "schema": model.model_json_schema()}
                   for sid, model in {**CORE_PARAM_MODELS, **FLAG_PARAM_MODELS}.items()},
        "slice_ids": sorted(get_args(SliceId)),
        "modes": sorted(get_args(SliceMode)),
    }


def test_the_committed_contract_is_what_the_models_produce():
    committed = json.loads(CONTRACT.read_text(encoding="utf-8"))
    expected = _expected()
    for key in ("slices", "slice_ids", "modes"):
        assert committed[key] == expected[key], (
            f"tests/contract/slice_params.schema.json is stale ({key}): regenerate it with "
            "`python dev/ci/slice_params_contract.py --write tests/contract/slice_params.schema.json` in the backend image")


def test_every_slice_with_parameters_is_a_slice_id():
    committed = json.loads(CONTRACT.read_text(encoding="utf-8"))
    assert set(committed["slices"]) <= set(committed["slice_ids"])
