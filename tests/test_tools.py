import pytest

from app.db import session_scope
from app.seed import seed
from app.tools import TOOLS, find_account, get_bills, get_outages, get_payments
from tests.conftest import make_sqlite_engine


@pytest.fixture(scope="module")
def engine():
    eng = make_sqlite_engine()
    seed(eng)
    return eng


def test_find_account_for_linked_complaint(engine):
    with session_scope(engine) as s:
        acc = find_account(s, "a4e6c8ab1196886a30a84d86c3a4d89d")
    assert acc.company == "CoxHelp" and acc.service_type == "internet"


def test_unlinked_complaint_returns_none_not_error(engine):
    with session_scope(engine) as s:
        assert find_account(s, "18b73c4e60b005634ac4fac801d02c59") is None
        assert get_bills(s, "ACC-NOPE") == []


def test_no_personal_data_in_account_view(engine):
    with session_scope(engine) as s:
        acc = find_account(s, "a4e6c8ab1196886a30a84d86c3a4d89d")
    assert "display_name" not in acc.model_dump()


def test_bills_show_unauthorized_line(engine):
    with session_scope(engine) as s:
        acc = find_account(s, "7c4e30314b108b1a668e361d84e05871")
        bills = get_bills(s, acc.account_id)
    flagged = [ln for ln in bills[-1].lines if not ln.authorized]
    assert [ln.description for ln in flagged] == ["Total Tech Expert"]


def test_outage_and_late_payment_views(engine):
    with session_scope(engine) as s:
        out = get_outages(s, find_account(s, "a4e6c8ab1196886a30a84d86c3a4d89d").account_id)
        pay = get_payments(s, find_account(s, "07f7394d498503f9d76d1ce669a45d82").account_id)
    assert out[0].hours == 28.0
    assert pay[0].days_after_due == 5


def test_tool_outputs_are_json_ready(engine):
    with session_scope(engine) as s:
        acc = find_account(s, "b2684a45da95ebe6c4064eb6e6ed1a6e")
        for name, (fn, _desc) in TOOLS.items():
            for item in fn(s, acc.account_id):
                assert isinstance(item.model_dump_json(), str), name
