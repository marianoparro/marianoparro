"""Private household settings, read from environment variables so they
never land in git. Shared by the dashboard (/config) and the assistant."""

import os


def env_money(name: str) -> float | None:
    value = os.environ.get(name)
    return float(value) if value else None


def _named_amounts(var: str) -> list[dict]:
    """"Name:amount,Name:amount" from an env var -> [{name, amount}, ...]."""
    items = []
    for entry in os.environ.get(var, "").split(","):
        name, sep, amount = entry.rpartition(":")
        if sep and name.strip():
            try:
                items.append({"name": name.strip(), "amount": float(amount)})
            except ValueError:
                pass  # skip a malformed entry rather than break the page
    return items


def income_sources() -> list[dict]:
    """MONTHLY_NET_INCOME (Mariano's pay) plus any EXTRA_INCOME entries,
    e.g. EXTRA_INCOME="Maura (World Bank):1500". All net, per month."""
    items = []
    main = env_money("MONTHLY_NET_INCOME")
    if main is not None:
        items.append({"name": "Mariano (Pearson, net)", "amount": main})
    return items + _named_amounts("EXTRA_INCOME")


def fixed_costs() -> list[dict]:
    """FIXED_COSTS="Rent:2500,Domestic help:1561,..." -> [{name, amount}, ...].

    Itemized so the page can show what the fixed total is made of; change
    rent or add a line by editing this one variable, no code change.
    """
    items = []
    for entry in os.environ.get("FIXED_COSTS", "").split(","):
        name, sep, amount = entry.rpartition(":")
        if sep and name.strip():
            try:
                items.append({"name": name.strip(), "amount": float(amount)})
            except ValueError:
                pass  # skip a malformed entry rather than break the page
    return items


def yearly_bills(conn) -> list[dict]:
    """Yearly bills paid on the card in the last 12 months, as monthly items.

    E.g. a $9,746 insurance charge becomes "Ever Insurance (yearly bill ÷ 12)"
    at $812 a month, added to the fixed costs.
    """
    from datetime import date, timedelta

    from app.insights import friendly

    (latest,) = conn.execute("SELECT MAX(date) FROM transactions").fetchone()
    if not latest:
        return []
    cutoff = (date.fromisoformat(latest) - timedelta(days=365)).isoformat()
    rows = conn.execute(
        """SELECT merchant_normalized, SUM(amount) AS total FROM transactions
           WHERE category = 'Yearly bill' AND refund_pair_id IS NULL AND date > ?
           GROUP BY merchant_normalized""",
        (cutoff,),
    ).fetchall()
    return [{"name": f"{friendly(r['merchant_normalized'])} (yearly bill ÷ 12)",
             "amount": round(r["total"] / 12, 2), "yearly": True}
            for r in rows if r["total"] > 0]


def plan(conn=None) -> dict:
    """Income, fixed costs and goal. With a database connection, yearly bills
    paid on the card are added to the fixed costs at 1/12 a month."""
    items = fixed_costs()
    base = round(sum(i["amount"] for i in items), 2) if items else env_money("MONTHLY_FIXED_COSTS")
    if base is not None:
        # planned yearly costs (kids' birthdays), always counted at 1/12
        from app.seed_data import BIRTHDAYS_PLAN_NAME, BIRTHDAYS_YEARLY
        planned = [{"name": BIRTHDAYS_PLAN_NAME, "amount": round(BIRTHDAYS_YEARLY / 12, 2), "yearly": True}]
        yearly = yearly_bills(conn) if conn is not None else []
        items = items + planned + yearly
        base = round(base + sum(i["amount"] for i in planned + yearly), 2)
    income = income_sources()
    return {
        # total of all sources; None when no income is configured
        "monthly_net_income": round(sum(i["amount"] for i in income), 2) if income else None,
        "income_sources": income,
        "fixed_costs": items,
        # single total with no breakdown still works via MONTHLY_FIXED_COSTS
        "monthly_fixed_costs": base,
        "yearly_savings_goal": env_money("YEARLY_SAVINGS_GOAL"),
    }


def optional(name: str) -> str | None:
    """An optional text setting. Blank or "none" means not set (hosting forms
    sometimes refuse an empty box, so "none" is the way to leave it out)."""
    value = os.environ.get(name, "").strip()
    return None if value.lower() in ("", "none", "-") else value
