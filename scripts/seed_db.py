"""Create the tables in Neon and load the mock billing data.

Run:  uv run python scripts/seed_db.py --reset
--reset drops and recreates the tables first (safe here: it is mock data we can rebuild).
"""

import argparse

from sqlalchemy import func, select

from app.db import get_engine, session_scope
from app.models import Account, Bill, BillLine
from app.seed import seed


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--reset", action="store_true", help="drop and recreate all tables")
    args = parser.parse_args()

    engine = get_engine()
    print(f"Connecting to {engine.url.host} ...")
    counts = seed(engine, reset=args.reset)
    print(f"Seeded: {counts}")

    with session_scope(engine) as s:
        print("Rows in database:",
              {"accounts": s.scalar(select(func.count()).select_from(Account)),
               "bills": s.scalar(select(func.count()).select_from(Bill)),
               "bill_lines": s.scalar(select(func.count()).select_from(BillLine))})
        acc = s.get(Account, "ACC-0001")
        bill = acc.bills[-1]
        print(f"\nExample: {acc.id} {acc.plan_name}, bill {bill.id}, total ${bill.total}")
        for line in bill.lines:
            print(f"  {line.description:<45} {line.category:<10} ${line.amount:>8}")


if __name__ == "__main__":
    main()
