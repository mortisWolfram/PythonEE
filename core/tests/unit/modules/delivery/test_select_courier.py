from __future__ import annotations

from uuid import UUID

from modules.delivery.application.ports import CourierInfo
from modules.delivery.domain.services import select_courier

A = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
B = UUID("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")
C = UUID("cccccccc-cccc-4ccc-8ccc-cccccccccccc")


def test_no_candidates_returns_none() -> None:
    assert select_courier([], {}) is None


def test_selects_least_loaded_courier() -> None:
    candidates = [CourierInfo(A), CourierInfo(B), CourierInfo(C)]

    selected = select_courier(candidates, {A: 2, B: 0, C: 1})

    assert selected == CourierInfo(B)


def test_missing_count_defaults_to_zero() -> None:
    candidates = [CourierInfo(A), CourierInfo(B)]

    selected = select_courier(candidates, {A: 1})

    assert selected == CourierInfo(B)


def test_tie_break_by_courier_id_as_string() -> None:
    candidates = [CourierInfo(C), CourierInfo(A), CourierInfo(B)]

    selected = select_courier(candidates, {A: 1, B: 1, C: 1})

    assert selected == CourierInfo(A)
