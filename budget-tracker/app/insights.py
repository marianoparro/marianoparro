"""Insights: turn a month of numbers into themes, a catch-up plan and
questions to talk through. Plain rules over the transactions, no AI (free).

Each theme is {kind, title, detail, amount}:
  kind = "headline" | "oneoff" | "habit" | "over" | "watch" | "win"
The plan lists concrete cuts ("levers"), biggest first, until this month's
overspend (plus a share of its one-offs) is covered.
"""

from collections import defaultdict
from datetime import date

from app import settings
from app.seed_data import BIRTHDAYS, BIRTHDAYS_YEARLY

# Merchants whose Food & Dining charges are home delivery, not eating out.
DELIVERY_WORDS = ("UBER", "UBR", "RAPPI", "DOORDASH", "DLO")
FRIDAY = 4
ONEOFF_SPREAD_MONTHS = 3     # absorb a month's one-offs over this many months
YEARLY_BILL = 3000           # ...but a single charge this big over 12 (e.g. insurance)
BIG_CHARGE = 250


def _is_delivery(description: str) -> bool:
    d = description.upper()
    return any(w in d for w in DELIVERY_WORDS)


# Readable names for merchants whose bank descriptions are cryptic. Keys are
# matched as text inside the cleaned merchant name.
FRIENDLY = {
    "UBER EATS": "Uber Eats", "UBEREATS": "Uber Eats", "UBER *EATS": "Uber Eats", "UBER*EATS": "Uber Eats",
    "PENDING.UBER": "Uber Eats", "RAPPI": "Rappi", "AMAZON": "Amazon", "AMZN": "Amazon",
    "BEN330913": "Farmacias Benavides", "INM RECAUDA": "INM (immigration)", "ZOLA": "Zola registry",
    "AMERICAN ACADEMY OF PEDI": "American Academy of Pediatrics", "AUNA": "Auna",
    "TOTAL PASS": "Total Pass (gym)", "EVER INSURANCE": "Ever Insurance", "TICKETMASTER": "Ticketmaster",
    "DUOLINGO": "Duolingo", "SPOTIFY": "Spotify", "NETFLIX": "Netflix", "APPLE.COM/BILL": "Apple (iCloud/apps)",
    "PRIME VIDEO": "Prime Video", "ANTHROPIC": "Claude", "CLAUDE": "Claude", "DEEPSTASH": "Deepstash",
    "SMARTFIT": "Smart Fit", "SUNBIZ": "Florida Sunbiz report", "AEROMEXICO": "Aeroméxico",
    "AIRBNB": "Airbnb", "BAMBINO": "IPM Montessori (Bambino)", "WAL MART": "Walmart", "COSTCO": "Costco",
    "ADIDAS": "Adidas", "LIVERPOOL": "Liverpool", "TEMU": "Temu", "CINEPOLIS": "Cinépolis",
}

# Recurring subscriptions to review together. A merchant with no charge in
# the last 3 months (and no yearly bill in the last year) counts as cancelled.
SUBSCRIPTIONS = ("SPOTIFY", "NETFLIX", "APPLE.COM/BILL", "PRIME VIDEO", "AMZN DIGITAL", "ANTHROPIC",
                 "CLAUDE", "DUOLINGO", "TOTAL PASS", "SMARTFIT", "DEEPSTASH", "UBER *ONE")
EASY_CANCELS = ("Duolingo", "Prime Video", "Netflix")  # nice-to-haves the family named or that overlap


def friendly(merchant: str) -> str:
    up = (merchant or "").upper()
    for key, name in FRIENDLY.items():
        if key in up:
            return name
    # "CLIP MX*BAMBINO IPM PO" -> "Bambino Ipm Po": drop payment-processor prefixes
    return (up.split("*", 1)[1] if "*" in up else up).strip().title()


def _money(x: float) -> str:
    return f"-${abs(x):,.0f}" if x < 0 else f"${x:,.0f}"


def _month_rows(conn, month: str) -> list:
    """Every counted transaction of a month (refunded pairs excluded)."""
    return conn.execute(
        """SELECT date, description, merchant_normalized, amount, category, is_oneoff
           FROM transactions WHERE month = ? AND refund_pair_id IS NULL AND COALESCE(category, '') NOT IN ('Yearly bill', 'Birthdays')""",
        (month,),
    ).fetchall()


def _measures(rows) -> dict:
    """The numbers every rule needs, for one month of rows."""
    m = {
        "card": 0.0, "oneoffs": 0.0, "by_cat": defaultdict(float), "delivery": 0.0,
        "delivery_orders": 0, "eat_out": 0.0, "friday_out": 0.0, "fridays": set(),
        "amazon": 0.0, "amazon_orders": 0, "uncategorized": 0.0,
        "merchants": defaultdict(lambda: defaultdict(float)), "oneoff_rows": [], "big": [],
    }
    for r in rows:
        amt, cat, desc = r["amount"], r["category"], r["description"]
        if r["is_oneoff"]:
            m["oneoffs"] += amt
            m["oneoff_rows"].append(r)
            continue
        m["card"] += amt
        m["by_cat"][cat or "Uncategorized"] += amt
        m["merchants"][cat or "Uncategorized"][friendly(r["merchant_normalized"] or desc)] += amt
        if cat is None:
            m["uncategorized"] += amt
        if cat == "Food & Dining":
            if _is_delivery(desc):
                m["delivery"] += amt
                m["delivery_orders"] += amt > 5  # tips/fees aren't orders
            else:
                m["eat_out"] += amt
                if date.fromisoformat(r["date"]).weekday() == FRIDAY:
                    m["friday_out"] += amt
                    m["fridays"].add(r["date"])
        if "AMAZON" in desc.upper() or "AMZN" in desc.upper():
            m["amazon"] += amt
            m["amazon_orders"] += amt > 0
        if amt >= BIG_CHARGE:
            m["big"].append(r)
    return m


def _top_merchants(m: dict, category: str, n: int = 3) -> str:
    items = sorted(m["merchants"][category].items(), key=lambda kv: -kv[1])[:n]
    return ", ".join(f"{name} {_money(v)}" for name, v in items if v > 0)


def _unrefunded_doubles(conn, month: str) -> list:
    """Same merchant, same amount, same day, charged twice, never refunded."""
    return conn.execute(
        """SELECT date, description, amount, COUNT(*) AS n FROM transactions
           WHERE month = ? AND refund_pair_id IS NULL AND amount >= 20 AND is_oneoff = 0
           GROUP BY date, description, amount HAVING COUNT(*) > 1 ORDER BY amount DESC""",
        (month,),
    ).fetchall()


def subscriptions(conn, month: str) -> list[dict]:
    """Active subscriptions as of the end of `month`, each with a monthly cost.

    Yearly ones (category 'Yearly bill') cost amount/12; monthly ones the
    average of the last 3 months.
    """
    end = date(int(month[:4]) + int(month[5:]) // 12, int(month[5:]) % 12 + 1, 1)
    year_ago = date(end.year - 1, end.month, 1).isoformat()
    quarter_ago = date(end.year if end.month > 3 else end.year - 1, (end.month - 4) % 12 + 1, 1).isoformat()
    found: dict = {}
    for r in conn.execute(
        """SELECT date, description, merchant_normalized, amount, category FROM transactions
           WHERE refund_pair_id IS NULL AND date >= ? AND date < ?""", (year_ago, end.isoformat())):
        up = r["description"].upper()
        if not any(w in up.replace(" ", "") or w in up for w in SUBSCRIPTIONS):
            continue
        name = friendly(r["merchant_normalized"] or r["description"])
        sub = found.setdefault(name, {"name": name, "yearly": 0.0, "recent": 0.0, "last": ""})
        if r["category"] == "Yearly bill":
            sub["yearly"] += r["amount"]
        elif r["date"] >= quarter_ago:
            sub["recent"] += r["amount"]
        sub["last"] = max(sub["last"], r["date"])
    out = []
    for sub in found.values():
        monthly = sub["yearly"] / 12 + sub["recent"] / 3
        if monthly >= 0.5:  # nothing lately = cancelled (e.g. Deepstash)
            out.append({"name": sub["name"], "monthly": round(monthly, 2), "yearly_bill": sub["yearly"] > 0})
    return sorted(out, key=lambda x: -x["monthly"])


def build(conn, month: str) -> dict:
    targets = {r["category"]: r["monthly_target"] for r in conn.execute(
        "SELECT category, monthly_target FROM budget_targets")}
    target = sum(targets.values())
    tax = targets.get("Taxes", 0)
    all_months = [r["month"] for r in conn.execute(
        "SELECT DISTINCT month FROM transactions WHERE refund_pair_id IS NULL ORDER BY month")]
    prev = [x for x in all_months if x < month][-3:]
    cur = _measures(_month_rows(conn, month))
    past = [_measures(_month_rows(conn, x)) for x in prev]

    def avg(key):
        return sum(p[key] for p in past) / len(past) if past else None

    plan = settings.plan(conn)
    name = date.fromisoformat(month + "-01").strftime("%B")
    # The latest month is usually still in progress: say so.
    (last,) = conn.execute("SELECT MAX(date) FROM transactions WHERE month = ?", (month,)).fetchone()
    first_of_next = date(int(month[:4]) + int(month[5:]) // 12, int(month[5:]) % 12 + 1, 1)
    partial = bool(last) and month == all_months[-1] and (first_of_next - date.fromisoformat(last)).days > 3
    if partial:
        name += f" so far (through {date.fromisoformat(last).strftime('%b %-d')})"
    themes, questions, levers = [], [], []

    # 1. Headline ------------------------------------------------------------
    over = cur["card"] - target
    headline = (f"Card spending was {_money(cur['card'])}, "
                + (f"{_money(over)} over your {_money(target)} target" if over > 0
                   else f"{_money(-over)} under your {_money(target)} target"
                   + (" with the month still going" if partial else "")))
    if cur["oneoffs"] > 0:
        headline += f", plus {_money(cur['oneoffs'])} of one-offs"
    if plan["monthly_net_income"] is not None and plan["monthly_fixed_costs"] is not None:
        saved = plan["monthly_net_income"] - plan["monthly_fixed_costs"] - cur["card"] - tax - cur["oneoffs"]
        headline += (f". You saved {_money(saved)}" if saved >= 0
                     else f". You spent {_money(-saved)} more than you earned")
        goal = plan["yearly_savings_goal"]
        if goal:
            headline += f" (goal {_money(goal / 12)} a month)"
    themes.append({"kind": "headline", "title": f"{name} in one line", "detail": headline + ".", "amount": cur["card"]})

    # 2. One-offs, grouped by merchant -----------------------------------------
    if cur["oneoffs"] > 0:
        groups = defaultdict(lambda: [0.0, 0])
        for r in cur["oneoff_rows"]:
            g = groups[friendly(r["merchant_normalized"] or r["description"])]
            g[0] += r["amount"]
            g[1] += 1
        parts = [f"{k} {_money(v[0])}" + (f" ({v[1]} charges)" if v[1] > 1 else "")
                 for k, v in sorted(groups.items(), key=lambda kv: -kv[1][0])[:4]]
        themes.append({
            "kind": "oneoff", "title": f"One-offs added {_money(cur['oneoffs'])}",
            "detail": "Not part of your normal month, but real money: " + "; ".join(parts) + ".",
            "amount": cur["oneoffs"],
        })

    # 2b. Yearly bills paid this month: spread over 12 months in fixed costs ---
    for r in conn.execute(
        """SELECT merchant_normalized, description, SUM(amount) AS total FROM transactions
           WHERE month = ? AND category = 'Yearly bill' AND refund_pair_id IS NULL
           GROUP BY merchant_normalized, description""", (month,)):
        who = friendly(r["merchant_normalized"] or r["description"])
        themes.append({
            "kind": "oneoff", "title": f"{who}: {_money(r['total'])} yearly bill",
            "detail": f"Paid this month, but counted as {_money(r['total'] / 12)} a month in your fixed costs, "
                      "so it doesn't distort this month.",
            "amount": r["total"],
        })
        questions.append(f"{who} is about {_money(r['total'] / 12)} a month. Should we move that into a separate "
                         "savings pot each month so next year's bill is already covered?")

    # 2c. Kids' birthdays: paid from the planned $3,000 a year -----------------
    (bday_month,) = conn.execute(
        """SELECT COALESCE(SUM(amount), 0) FROM transactions
           WHERE month = ? AND category = ? AND refund_pair_id IS NULL""", (month, BIRTHDAYS)).fetchone()
    if bday_month:
        (bday_year,) = conn.execute(
            """SELECT COALESCE(SUM(amount), 0) FROM transactions
               WHERE month >= ? AND month <= ? AND category = ? AND refund_pair_id IS NULL""",
            (month[:4] + "-01", month, BIRTHDAYS)).fetchone()
        left = BIRTHDAYS_YEARLY - bday_year
        themes.append({
            "kind": "over" if left < 0 else "oneoff",
            "title": f"Kids' birthdays: {_money(bday_month)} this month",
            "detail": f"{month[:4]} so far: {_money(bday_year)} of the {_money(BIRTHDAYS_YEARLY)} planned "
                      f"(2 kids × $1,500). " + (f"{_money(-left)} over the plan." if left < 0 else
                      f"{_money(left)} left for the year.") +
                      " Already in fixed costs at $250 a month, so it doesn't count against this month.",
            "amount": bday_month,
        })

    def examples(cat: str, skip: str = "", n: int = 3) -> list[str]:
        """The month's biggest merchants in a category, as things to skip."""
        items = sorted(cur["merchants"][cat].items(), key=lambda kv: -kv[1])
        return [f"{k} {_money(v)}" for k, v in items if v > 0 and k != skip][:n]

    # 3. Food & Dining: delivery, eating out and Friday nights in one card ------
    food = cur["by_cat"].get("Food & Dining", 0)
    food_t = targets.get("Food & Dining", 0)
    if food > 0:
        n_fri = len(cur["fridays"])
        per_fri = cur["friday_out"] / n_fri if n_fri else 0
        per_order = cur["delivery"] / cur["delivery_orders"] if cur["delivery_orders"] else 0
        parts = []
        if cur["delivery"] > 0:
            parts.append(f"delivery {_money(cur['delivery'])} ({cur['delivery_orders']} orders, ~{_money(per_order)} each)")
        if cur["eat_out"] > 0:
            fri = (f", of which Friday nights {_money(cur['friday_out'])} "
                   f"({n_fri} Friday{'s' if n_fri != 1 else ''}, ~{_money(per_fri)} each)") if n_fri else ""
            parts.append(f"eating out {_money(cur['eat_out'])}{fri}")
        a = avg("delivery"), avg("eat_out")
        trend = (f" 3-month average: delivery {_money(a[0])}, eating out {_money(a[1])}." if a[0] is not None else "")
        over_by = food - food_t
        themes.append({
            "kind": "over" if over_by > food_t * 0.1 else "habit",
            "title": f"Food & Dining: {_money(food)}" + (f", {_money(over_by)} over" if over_by > 0 else ""),
            "detail": f"Target {_money(food_t)}. " + "; ".join(parts)[:1].upper() + "; ".join(parts)[1:] + "." + trend
                      + " (Uber/Rappi orders of $150+ count as groceries.)",
            "amount": food,
        })
        if cur["delivery_orders"] > 8:
            budget = 8 * per_order
            levers.append({
                "title": "Delivery: 2 orders a week, max",
                "detail": f"{cur['delivery_orders']} orders → 8 at ~{_money(per_order)} each. Pick two nights; cook the rest.",
                "budget": budget, "saving": cur["delivery"] - budget})
            questions.append(f"We ordered delivery {cur['delivery_orders']} times. Which two nights a week do we keep?")
        if n_fri > 2:
            budget = 2 * min(per_fri, 90)
            levers.append({
                "title": "Friday nights: go out 2 Fridays, max $90 each",
                "detail": f"Was {n_fri} Fridays at ~{_money(per_fri)}. Other Fridays: dinner at home "
                          "(skip the Amorino stop too).",
                "budget": budget, "saving": cur["friday_out"] - budget})
        elif n_fri > 0:
            levers.append({
                "title": "Friday nights: eat at home next month",
                "detail": f"A bigger cut: {n_fri} Friday{'s' if n_fri != 1 else ''} out cost {_money(cur['friday_out'])}.",
                "budget": 0, "saving": cur["friday_out"]})
        if n_fri:
            questions.append(f"Friday dinners are ~{_money(per_fri)} a night. Keep 2 a month, or eat at home "
                             "until we're back on budget?")

    # 4. Shopping, with Amazon inside it ------------------------------------------
    shop = cur["by_cat"].get("Shopping", 0)
    shop_t = targets.get("Shopping", 0)
    if shop > 0:
        others = examples("Shopping", skip="Amazon")
        a = avg("amazon")
        trend = f" Amazon's 3-month average: {_money(a)}." if a is not None else ""
        themes.append({
            "kind": "over" if shop > shop_t * 1.1 else "habit",
            "title": f"Shopping: {_money(shop)}" + (f", {_money(shop - shop_t)} over" if shop > shop_t else ""),
            "detail": f"Target {_money(shop_t)}. Amazon {_money(cur['amazon'])} in {cur['amazon_orders']} orders"
                      + (f"; also {', '.join(others)}" if others else "") + "." + trend,
            "amount": shop,
        })
        if cur["amazon"] > 50:
            levers.append({
                "title": "No Amazon next month",
                "detail": f"Was {_money(cur['amazon'])} in {cur['amazon_orders']} orders. "
                          "Essentials (diapers, household) at Costco or Chedraui with a list.",
                "budget": 0, "saving": cur["amazon"]})
            questions.append(f"{cur['amazon_orders']} Amazon orders this month. Can we do a month with none?")
        rest = shop - cur["amazon"]
        if rest > shop_t:
            levers.append({
                "title": f"Other shopping: essentials only, max {_money(shop_t)}",
                "detail": "Skip things like " + ", ".join(others) + "." if others else "",
                "budget": shop_t, "saving": rest - shop_t})

    # 5. Travel: lumpy, so judge it over the year -------------------------------
    year = month[:4]
    travel_t = targets.get("Travel", 0)
    ytd_travel = conn.execute(
        """SELECT COALESCE(SUM(amount), 0) FROM transactions
           WHERE category = 'Travel' AND is_oneoff = 0 AND refund_pair_id IS NULL
             AND month >= ? AND month <= ?""", (f"{year}-01", month)).fetchone()[0]
    if travel_t and ytd_travel:
        months_in = int(month[5:])
        big_trips = conn.execute(
            """SELECT date, description, merchant_normalized, amount FROM transactions
               WHERE category = 'Travel' AND refund_pair_id IS NULL AND month >= ? AND month <= ?
                 AND amount >= 300 ORDER BY amount DESC LIMIT 4""", (f"{year}-01", month)).fetchall()
        so_far = travel_t * months_in
        themes.append({
            "kind": "over" if ytd_travel > so_far * 1.1 else "habit",
            "title": f"Travel {year}: {_money(ytd_travel)} of {_money(travel_t * 12)} for the year",
            "detail": f"Budget so far (Jan–{date.fromisoformat(month + '-01').strftime('%b')}): {_money(so_far)}. "
                      + ("Biggest: " + "; ".join(f"{friendly(r['merchant_normalized'] or r['description'])} "
                                                f"{_money(r['amount'])} ({date.fromisoformat(r['date']).strftime('%b %-d')})"
                                                for r in big_trips) + ". " if big_trips else "")
                      + "Card travel credits are already subtracted.",
            "amount": ytd_travel,
        })
        if ytd_travel > so_far:
            questions.append(f"Travel is {_money(ytd_travel - so_far)} over its budget for the year so far. "
                             "Which trips are already booked, and can any wait?")

    # 6. Other categories over target, with real examples to skip ------------
    TIPS = {
        "Entertainment": "Skip paid events and cinema snacks; free options: parks, Chapultepec, museums on Sundays.",
        "Personal": "Space out salon and barber visits; skip extras.",
        "Health & Wellness": "Doctor and pharmacy are essentials; check gym and class passes are used.",
        "Transport": "Group errands into one trip; walk or bike short hops instead of Uber.",
        "Groceries": "Plan the week's meals and shop once, with a list.",
        "Bills & Utilities": "Check for subscriptions you don't use.",
    }
    for cat, actual in sorted(cur["by_cat"].items(), key=lambda kv: -kv[1]):
        t = targets.get(cat)
        if not t or cat in ("Taxes", "Food & Dining", "Shopping", "Travel") or actual <= t * 1.1:
            continue
        ex = examples(cat)
        themes.append({
            "kind": "over", "title": f"{cat}: {_money(actual - t)} over",
            "detail": f"{_money(actual)} against a {_money(t)} target. Biggest: {', '.join(ex)}.",
            "amount": actual - t,
        })
        if cat in ("Entertainment", "Personal", "Transport", "Groceries"):
            levers.append({
                "title": f"{cat}: back to {_money(t)}",
                "detail": f"This month: {', '.join(ex)}. {TIPS.get(cat, '')}",
                "budget": t, "saving": actual - t})

    # 6b. Subscriptions: what they add up to, and which are easy to cancel ----
    subs = subscriptions(conn, month)
    if subs:
        total = sum(x["monthly"] for x in subs)
        themes.append({
            "kind": "watch", "title": f"Subscriptions: {_money(total)} a month ({_money(total * 12)} a year)",
            "detail": ", ".join(f"{x['name']} {_money(x['monthly'])}" + (" (paid yearly)" if x["yearly_bill"] else "")
                                for x in subs) + ".",
            "amount": total,
        })
        easy = [x for x in subs if x["name"] in EASY_CANCELS]
        q = (f"Subscriptions cost about {_money(total)} a month. Which ones do we really use?")
        if easy:
            q += " Easy ones to cancel: " + ", ".join(
                f"{x['name']} ({_money(x['monthly'] * 12)} a year)" for x in easy) + "."
        questions.append(q)

    # 7. Big single charges (not one-offs) --------------------------------------
    big = sorted(cur["big"], key=lambda r: -r["amount"])[:4]
    if big:
        themes.append({
            "kind": "watch", "title": f"{len(cur['big'])} big charge{'s' if len(cur['big']) > 1 else ''} over {_money(BIG_CHARGE)}",
            "detail": "; ".join(f"{friendly(r['merchant_normalized'] or r['description'])} {_money(r['amount'])} "
                                f"({date.fromisoformat(r['date']).strftime('%b %-d')})" for r in big) + ".",
            "amount": sum(r["amount"] for r in cur["big"]),
        })

    # 8. Possible double charges never refunded --------------------------------
    for r in _unrefunded_doubles(conn, month):
        themes.append({
            "kind": "watch", "title": f"Charged twice? {friendly(r['description'])} {_money(r['amount'])}",
            "detail": f"{r['n']} identical charges on {date.fromisoformat(r['date']).strftime('%b %-d')} "
                      "and no refund yet. Worth checking.",
            "amount": r["amount"] * (r["n"] - 1),
        })

    # 9. Wins: categories well under target -------------------------------------
    wins = [f"{c} ({_money(cur['by_cat'].get(c, 0))} of {_money(t)})" for c, t in targets.items()
            if c not in ("Taxes", "Fixed") and t >= 100 and cur["by_cat"].get(c, 0) < t * 0.6]
    if wins:
        themes.append({"kind": "win", "title": "Under budget", "detail": ", ".join(wins[:4]) + ".", "amount": 0})

    if cur["uncategorized"] > 100:
        themes.append({"kind": "watch", "title": f"{_money(cur['uncategorized'])} uncategorized",
                       "detail": "Give these a category in Transactions so the themes above are complete.",
                       "amount": cur["uncategorized"]})

    # Catch-up plan --------------------------------------------------------------
    # One-offs are made up over a few months; a big yearly bill (insurance)
    # over a year, which is when it comes around again.
    oneoff_share = sum(r["amount"] / (12 if r["amount"] >= YEARLY_BILL else ONEOFF_SPREAD_MONTHS)
                       for r in cur["oneoff_rows"] if r["amount"] > 0)
    to_cover = max(0.0, over) + oneoff_share
    levers.sort(key=lambda lv: -lv["saving"])
    running = 0.0
    for lv in levers:
        lv["saving"] = round(lv["saving"], 2)
        if lv.get("budget") is not None:
            lv["budget"] = round(lv["budget"])
        running += lv["saving"]
        lv["covered"] = running >= to_cover > 0
    plan_out = {
        "overspend": round(max(0.0, over), 2),
        "oneoff_share": round(oneoff_share, 2),
        "spread_months": ONEOFF_SPREAD_MONTHS,
        "to_cover": round(to_cover, 2),
        "levers": levers,
        "total_saving": round(running, 2),
    }

    # Household income: is Maura's World Bank income in yet?
    if not any("MAURA" in i["name"].upper() for i in plan.get("income_sources", [])):
        questions.append("Maura's World Bank income isn't in the budget yet. How much comes in each month "
                         "after tax, and is it regular? Does it go to household costs, or straight to savings?")

    if over > 0 and levers:
        questions.append(f"To make up {_money(to_cover)} next month, which two of the cuts below are we "
                         "actually willing to do?")
    if over <= 0 and cur["oneoffs"] <= 0:
        questions.append("We stayed on target. Do we move the extra into savings, or keep a buffer?")

    return {"month": month, "partial": partial, "compared_with": prev, "themes": themes,
            "plan": plan_out, "questions": questions}
