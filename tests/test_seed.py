from decimal import Decimal

from sqlalchemy import func, select

from app.db import session_scope
from app.models import Account, Bill, ComplaintLink, Outage
from app.seed import load_scenarios, seed
from tests.conftest import make_sqlite_engine


def seeded_engine():
    engine = make_sqlite_engine()
    seed(engine)
    return engine


def test_every_linked_scenario_has_an_account_and_two_bills():
    engine = seeded_engine()
    linked = [s for s in load_scenarios() if s["account"] is not None]
    with session_scope(engine) as s:
        assert s.scalar(select(func.count()).select_from(ComplaintLink)) == len(linked)
        assert s.scalar(select(func.count()).select_from(Bill)) == 2 * len(linked)


def test_bill_totals_equal_sum_of_lines():
    engine = seeded_engine()
    with session_scope(engine) as s:
        for bill in s.scalars(select(Bill)):
            assert bill.total == sum(line.amount for line in bill.lines), bill.id


def test_duplicate_charge_scenario_really_has_two_identical_plan_lines():
    engine = seeded_engine()
    with session_scope(engine) as s:
        link = s.get(ComplaintLink, "b2684a45da95ebe6c4064eb6e6ed1a6e")
        current = s.get(Account, link.account_id).bills[-1]
        plan_lines = [line for line in current.lines if line.category == "plan"]
        assert [line.amount for line in plan_lines] == [Decimal("64.99"), Decimal("64.99")]


def test_outage_hours_match_scenario():
    engine = seeded_engine()
    with session_scope(engine) as s:
        link = s.get(ComplaintLink, "a4e6c8ab1196886a30a84d86c3a4d89d")
        outage = s.scalars(select(Outage).where(Outage.account_id == link.account_id)).one()
        assert (outage.ended_at - outage.started_at).total_seconds() == 28 * 3600


def test_seed_is_repeatable_with_reset():
    engine = make_sqlite_engine()
    first = seed(engine)
    second = seed(engine, reset=True)
    assert first == second


def test_foreign_keys_are_enforced_in_tests(engine):
    """Guard: if this ever passes silently, our SQLite tests stop matching Postgres."""
    import pytest
    from sqlalchemy.exc import IntegrityError

    with pytest.raises(IntegrityError):
        with session_scope(engine) as s:
            s.add(ComplaintLink(complaint_id="x", account_id="ACC-DOES-NOT-EXIST"))
