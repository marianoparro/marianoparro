import os

import pytest
from fastapi.testclient import TestClient

from app.categorize import normalize_merchant

SAMPLE = """Transaction Date,Post Date,Description,Category,Type,Amount,Memo
04/20/2026,04/22/2026,DLO RAPPI,Food & Drink,Sale,-324.11,
04/20/2026,04/22/2026,DLO RAPPI,Food & Drink,Return,16.15,
04/19/2026,04/21/2026,DLO UBEREATS CA2,Food & Drink,Sale,-51.66,
04/20/2026,04/20/2026,UBER* EATS,Food & Drink,Sale,-20.80,
04/09/2026,04/12/2026,UBER   *TRIP,Travel,Sale,-5.24,
04/09/2026,04/12/2026,UBER   *TRIP,Travel,Sale,-5.24,
04/20/2026,04/22/2026,Amazon.com  Inc. AMZN,Bills & Utilities,Sale,-33.76,
03/09/2026,03/09/2026,AMZN Digital*BE9MG9S80,Shopping,Sale,-19.99,
04/04/2026,04/05/2026,AUNA ONCO ONLINE 4,Bills & Utilities,Sale,-431.01,
04/03/2026,04/03/2026,PUBLIC STORAGE 26904,Home,Sale,-281.00,
04/15/2026,04/17/2026,SUMESA OAXACA,Groceries,Sale,-1100.00,
04/10/2026,04/12/2026,SOME NEW PLACE,Food & Drink,Sale,-12.00,
04/05/2026,04/06/2026,JUAN VALDEZ ARP INTERN,Food & Drink,Sale,-8.54,
04/09/2026,04/11/2026,H&amp;M  0450MIAMI,Shopping,Sale,-39.38,
04/01/2026,04/01/2026,Payment Thank You-Mobile,,Payment,6931.34,
"""


@pytest.fixture
def client(tmp_path, monkeypatch):
    # Default: a fresh SQLite file per test. Set TEST_DATABASE_URL to run the
    # same tests against Postgres (wiped before each test).
    pg_url = os.environ.get("TEST_DATABASE_URL")
    if pg_url:
        import psycopg

        with psycopg.connect(pg_url, autocommit=True) as conn:
            conn.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public;")
        monkeypatch.setenv("DATABASE_URL", pg_url)
    else:
        monkeypatch.delenv("DATABASE_URL", raising=False)
        monkeypatch.setattr("app.db.DB_PATH", str(tmp_path / "test.db"))
    from app.main import app

    with TestClient(app) as c:
        yield c


def upload(client, text=SAMPLE, name="Chase6297_Activity.CSV"):
    return client.post("/import", files=[("files", (name, text, "text/csv"))]).json()


def test_normalize_merchant():
    assert normalize_merchant("AMAZON MKTPL*GK3V04R63") == "AMAZON MKTPL"
    assert normalize_merchant("PUBLIX #1662") == "PUBLIX"
    assert normalize_merchant("AMERICAN AIR0012318120817") == "AMERICAN AIR"
    assert normalize_merchant("UBER   *EATS") == "UBER *EATS"
    assert normalize_merchant("SUPERMERCADO LA GRANJI X3") == "SUPERMERCADO LA GRANJI"


def test_import_and_dedup(client):
    first = upload(client)
    assert first["imported"] == 14  # payment row skipped
    assert first["duplicates"] == 0
    assert first["uncategorized"] == 2  # SOME NEW PLACE, JUAN VALDEZ
    assert first["oneoffs"] == 1  # PUBLIC STORAGE, not JUAN VALDEZ "ARP IN"
    assert first["files"][0]["card_last4"] == "6297"
    flagged = {f["description"] for f in first["flagged"]}
    assert flagged == {"DLO RAPPI", "PUBLIC STORAGE 26904", "SUMESA OAXACA", "AUNA ONCO ONLINE 4"}

    again = upload(client)
    assert again["imported"] == 0
    assert again["duplicates"] == 14


def test_categories(client):
    upload(client)
    txs = {t["description"]: t for t in client.get("/transactions?month=2026-04").json()}
    assert txs["UBER* EATS"]["category"] == "Food & Dining"  # odd spacing still matches
    assert txs["Amazon.com  Inc. AMZN"]["category"] == "Shopping"
    assert txs["H&M  0450MIAMI"]["category"] == "Shopping"  # '&amp;' unescaped
    assert txs["AUNA ONCO ONLINE 4"]["is_fixed"] is True
    assert txs["PUBLIC STORAGE 26904"]["is_oneoff"] is True
    march = client.get("/transactions?month=2026-03").json()
    assert march[0]["category"] == "Bills & Utilities"  # AMZN DIGITAL beats AMZN


def test_summary(client):
    upload(client)
    s = client.get("/summary/2026-04").json()
    cats = {c["category"]: c for c in s["categories"]}
    food = cats["Food & Dining"]
    # the $324 Rappi order is a grocery run ($150+ delivery rule)
    assert food["actual"] == round(-16.15 + 51.66 + 20.80, 2)
    assert food["over_target"] is False
    assert cats["Groceries"]["actual"] == round(1100 + 324.11, 2)
    assert cats["Groceries"]["over_target"] is True  # 37.5% over target
    assert cats["Transport"]["actual"] == 10.48
    assert s["fixed_on_card_total"] == 431.01
    assert s["oneoff_total"] == 281.0
    assert s["uncategorized_total"] == 20.54


def test_bad_month(client):
    assert client.get("/summary/2026-4").status_code == 400


def test_new_patterns(client):
    text = """Transaction Date,Post Date,Description,Category,Type,Amount,Memo
08/20/2026,08/23/2026,DLO UBERRIDES CA2,Travel,Sale,-35.43,
08/21/2026,08/23/2026,DLO*UBER,Travel,Sale,-4.37,
08/22/2026,08/23/2026,DLO*UBER EATS,Food & Drink,Sale,-61.32,
05/18/2026,05/19/2026,TARGET        00021881,Shopping,Sale,-107.02,
03/22/2026,03/23/2026,CARULLA FRESH COUNTRY,Groceries,Sale,-169.77,
"""
    upload(client, text)
    txs = {t["description"]: t for m in ("2026-03", "2026-05", "2026-08")
           for t in client.get(f"/transactions?month={m}").json()}
    assert txs["DLO UBERRIDES CA2"]["category"] == "Transport"
    assert txs["DLO*UBER"]["category"] == "Transport"
    assert txs["DLO*UBER EATS"]["category"] == "Food & Dining"  # longer pattern wins
    assert txs["TARGET        00021881"]["is_oneoff"] is True
    assert txs["CARULLA FRESH COUNTRY"]["category"] == "Groceries"


def test_user_rule_recategorizes(client):
    upload(client)
    r = client.post("/merchant-map", json={"pattern": "some new place", "category": "Food & Dining"})
    assert r.json()["transactions_updated"] == 1
    txs = {t["description"]: t for t in client.get("/transactions?month=2026-04").json()}
    assert txs["SOME NEW PLACE"]["category"] == "Food & Dining"
    bad = client.post("/merchant-map", json={"pattern": "X", "category": "Nope"})
    assert bad.status_code == 400


def test_large_medical_bill_is_oneoff_but_recorded(client):
    text = """Transaction Date,Post Date,Description,Category,Type,Amount,Memo
09/15/2026,09/16/2026,MSMC MYCHART BILLPAY,Health & Wellness,Sale,-1028.84,
09/16/2026,09/17/2026,MSMC MAIN GARAGE,Health & Wellness,Sale,-12.00,
"""
    upload(client, text)
    s = client.get("/summary/2026-09").json()
    health = next(c for c in s["categories"] if c["category"] == "Health & Wellness")
    assert health["actual"] == 12.0  # parking counts, the big bill doesn't
    assert s["oneoffs"] == [{"date": "2026-09-15", "description": "MSMC MYCHART BILLPAY",
                             "amount": 1028.84, "category": "Health & Wellness"}]


def test_frontend_and_months(client, monkeypatch):
    assert "Family Budget" in client.get("/").text
    upload(client)
    months = client.get("/months").json()
    assert [m["month"] for m in months] == ["2026-03", "2026-04"]
    april = months[1]
    # same number /summary reports: everything except one-offs and fixed
    assert april["variable_total"] == client.get("/summary/2026-04").json()["variable_total"]
    assert april["variable_target"] == 5815  # 5,365 + 450 for Auna (on the card)
    # all card spending = everything, including one-offs
    assert april["card_total"] == round(april["variable_total"] + april["oneoff_total"], 2)


def test_auna_counts_as_card_spending(client):
    upload(client)
    s = client.get("/summary/2026-04").json()
    fixed = next(c for c in s["categories"] if c["category"] == "Fixed")
    assert fixed["actual"] == 431.01 and fixed["target"] == 450
    others = sum(c["actual"] for c in s["categories"] if c["category"] != "Fixed")
    assert s["variable_total"] == round(others + 431.01 + s["uncategorized_total"], 2)


def test_config_reads_income_from_env(client, monkeypatch):
    cfg = client.get("/config").json()
    assert cfg["monthly_net_income"] is None  # not set -> savings tile hidden
    assert "Food & Dining" in cfg["categories"] and "One-off" in cfg["categories"]
    monkeypatch.setenv("MONTHLY_NET_INCOME", "1000")
    assert client.get("/config").json()["monthly_net_income"] == 1000.0


def test_login_required_when_users_configured(client, monkeypatch):
    monkeypatch.setenv("APP_USERS", "Mariano:pw-one, Maura:pw-two")
    assert client.get("/").status_code == 401
    assert client.get("/docs").status_code == 401
    assert client.get("/", auth=("maura", "wrong")).status_code == 401
    r = client.get("/config", auth=("maura", "pw-two"))  # name is case-insensitive
    assert r.status_code == 200 and r.json()["user"] == "Maura"
    assert client.get("/config", auth=("Mariano", "pw-one")).json()["user"] == "Mariano"


def test_open_without_app_users(client):
    assert client.get("/config").json()["user"] is None


def test_fixed_costs_itemized_from_env(client, monkeypatch):
    monkeypatch.setenv("FIXED_COSTS", "Rent:2500, Domestic help:1561,Internet (Totalplay):61,bad")
    cfg = client.get("/config").json()
    assert cfg["fixed_costs"] == [
        {"name": "Rent", "amount": 2500.0},
        {"name": "Domestic help", "amount": 1561.0},
        {"name": "Internet (Totalplay)", "amount": 61.0},
        {"name": "Kids' birthdays (2 × $1,500 ÷ 12)", "amount": 250.0, "yearly": True},
    ]
    assert cfg["monthly_fixed_costs"] == 4372.0


def test_icon_public_but_data_private(client, monkeypatch):
    monkeypatch.setenv("APP_USERS", "Maura:pw")
    assert client.get("/static/icon-180.png").status_code == 200
    assert client.get("/static/manifest.webmanifest").status_code == 200
    assert client.get("/static/app.js").status_code == 401
    assert client.get("/months").status_code == 401


def test_page_links_versioned_assets(client):
    r = client.get("/")
    assert r.headers["cache-control"] == "no-cache"
    assert "/static/app.js?v=" in r.text and "/static/style.css?v=" in r.text


REFUNDS = """Transaction Date,Post Date,Description,Category,Type,Amount,Memo
11/13/2026,11/15/2026,Amazon.com  Inc. AMZN,Shopping,Sale,-509.90,
11/13/2026,11/15/2026,Amazon.com  Inc. AMZN,Shopping,Return,508.73,
11/13/2026,11/15/2026,Amazon.com  Inc. AMZN,Shopping,Sale,-97.49,
11/13/2026,11/15/2026,Amazon.com  Inc. AMZN,Shopping,Sale,-97.49,
11/13/2026,11/20/2026,Amazon.com  Inc. AMZN,Shopping,Return,96.88,
11/13/2026,11/15/2026,Amazon.com  Inc. AMZN,Shopping,Sale,-288.58,
11/13/2026,11/15/2026,Amazon.com  Inc. AMZN,Shopping,Sale,-288.58,
11/20/2026,11/21/2026,LIVERPOOL TOREO,Shopping,Sale,-100.00,
11/22/2026,11/23/2026,LIVERPOOL TOREO,Shopping,Return,40.00,
10/30/2026,11/01/2026,ZARA ANTARA,Shopping,Sale,-120.00,
11/02/2026,11/03/2026,ZARA ANTARA,Shopping,Return,120.00,
"""


def test_full_refunds_net_out_partial_ones_count(client):
    assert upload(client, REFUNDS)["refunds_matched"] == 3
    # November Shopping: 97.49 + 288.58 x2 + 100 - 40 (partial refund stays)
    nov = {c["category"]: c for c in client.get("/summary/2026-11").json()["categories"]}
    assert nov["Shopping"]["actual"] == round(97.49 + 2 * 288.58 + 100 - 40, 2)
    # Zara returned in November: October's purchase disappears too
    assert "2026-10" not in [m["month"] for m in client.get("/months").json()]
    refunds = client.get("/refunds").json()
    assert sorted((r["amount"], r["matched"]) for r in refunds) == [
        (-508.73, True), (-120.0, True), (-96.88, True), (-40.0, False)]
    big = next(r for r in refunds if r["amount"] == -508.73)
    assert big["charge_amount"] == 509.90 and big["charge_date"] == "2026-11-13"
    # the list still has every row, with the pair link for the screen
    txs = client.get("/transactions?month=2026-11").json()
    assert sum(1 for t in txs if t["refund_pair_id"]) == 5  # 2 Amazon pairs + Zara refund
    # importing again changes nothing
    assert upload(client, REFUNDS)["imported"] == 0
    assert len(client.get("/refunds").json()) == 4


def test_new_category_rules(client):
    text = """Transaction Date,Post Date,Description,Category,Type,Amount,Memo
11/04/2026,11/05/2026,CLIP MX*BAMBINO IPM PO,Shopping,Sale,-839.24,
10/09/2026,10/10/2026,ZOLA.COM*REGISTRY,Shopping,Sale,-410.00,
10/26/2026,10/27/2026,AMERICAN ACADEMY OF PEDI,Health,Sale,-352.50,
10/20/2026,10/21/2026,REST IWASHI,Food & Drink,Sale,-120.00,
"""
    upload(client, text)
    txs = {t["description"]: t for m in ("2026-10", "2026-11")
           for t in client.get(f"/transactions?month={m}").json()}
    assert txs["CLIP MX*BAMBINO IPM PO"]["category"] == "Education"
    assert txs["CLIP MX*BAMBINO IPM PO"]["is_oneoff"] is True  # left the school
    assert txs["ZOLA.COM*REGISTRY"]["is_oneoff"] is True
    assert txs["AMERICAN ACADEMY OF PEDI"]["category"] == "Yearly bill"  # yearly membership
    assert txs["REST IWASHI"]["category"] == "Food & Dining"


def test_insights_themes_plan_and_questions(client):
    # Oct 2/9/16 2026 are Fridays
    rows = ["10/02/2026,10/03/2026,REST HOTARU LOMAS,Food,Sale,-99.00,",
            "10/09/2026,10/10/2026,COM REST MANAW,Food,Sale,-91.00,",
            "10/16/2026,10/17/2026,REST IWASHI,Food,Sale,-120.00,",
            "10/19/2026,10/20/2026,INM RECAUDACIONMU,Bills,Sale,-303.75,",
            "10/19/2026,10/20/2026,INM RECAUDACIONMU,Bills,Sale,-303.75,",
            "10/13/2026,10/14/2026,Amazon.com  Inc. AMZN,Shopping,Sale,-288.58,",
            "10/13/2026,10/14/2026,Amazon.com  Inc. AMZN,Shopping,Sale,-288.58,"]
    rows += [f"10/{d:02d}/2026,10/{d:02d}/2026,DLO*UBER EATS,Food,Sale,-70.00," for d in range(1, 31, 2)]
    upload(client, "Transaction Date,Post Date,Description,Category,Type,Amount,Memo\n" + "\n".join(rows) + "\n")
    d = client.get("/insights/2026-10").json()
    titles = [t["title"] for t in d["themes"]]
    assert d["themes"][0]["kind"] == "headline"
    food = next(t for t in d["themes"] if t["title"].startswith("Food & Dining"))
    assert food["title"] == "Food & Dining: $1,360, $560 over"
    assert "delivery $1,050 (15 orders" in food["detail"].lower()
    assert "friday nights $310 (3 fridays" in food["detail"].lower()
    oneoff = next(t for t in d["themes"] if t["kind"] == "oneoff")
    assert "INM (immigration) $608 (2 charges)" in oneoff["detail"]
    assert "Charged twice? Amazon $289" in titles
    plan = d["plan"]
    assert plan["overspend"] == 0  # 1,627 card spend vs 5,815 target
    assert plan["oneoff_share"] == round(607.5 / 3, 2)
    levers = {lv["title"]: lv for lv in plan["levers"]}
    assert levers["No Amazon next month"]["saving"] == 577.16
    assert levers["Delivery: 2 orders a week, max"]["budget"] == 560
    assert levers["Friday nights: go out 2 Fridays, max $90 each"]["budget"] == 180
    assert plan["levers"][0]["title"] == "No Amazon next month"  # biggest saving first
    assert any("two nights" in q for q in d["questions"])


def test_yearly_bill_spread_into_fixed_costs(client, monkeypatch):
    monkeypatch.setenv("FIXED_COSTS", "Rent:2500")
    upload(client, """Transaction Date,Post Date,Description,Category,Type,Amount,Memo
12/11/2026,12/13/2026,EVER INSURANCE GLOBAL,Bills & Utilities,Sale,-9746.00,
12/12/2026,12/13/2026,UBER   *TRIP,Travel,Sale,-14.52,
""")
    cfg = client.get("/config").json()
    assert cfg["fixed_costs"][-1] == {"name": "Ever Insurance (yearly bill ÷ 12)", "amount": 812.17, "yearly": True}
    assert cfg["monthly_fixed_costs"] == 3562.17  # rent + birthdays 250 + insurance
    s = client.get("/summary/2026-12").json()
    assert s["variable_total"] == 14.52 and s["oneoff_total"] == 0  # not in monthly spending
    dec = client.get("/months").json()[-1]
    assert dec["yearly_total"] == 9746.0 and dec["card_total"] == 9760.52  # still on the card chart
    assert any(t["title"].startswith("Ever Insurance: $9,746 yearly bill")
               for t in client.get("/insights/2026-12").json()["themes"])


def test_birthdays_planned_not_monthly_spending(client, monkeypatch):
    monkeypatch.setenv("FIXED_COSTS", "Rent:2500")
    upload(client, """Transaction Date,Post Date,Description,Category,Type,Amount,Memo
12/05/2026,12/06/2026,FIESTA KIDS CDMX,Shopping,Sale,-900.00,
12/12/2026,12/13/2026,UBER   *TRIP,Travel,Sale,-14.52,
""")
    assert client.post("/merchant-map", json={"pattern": "FIESTA KIDS", "category": "Birthdays"}).status_code == 200
    cfg = client.get("/config").json()
    assert "Birthdays" in cfg["categories"]
    assert cfg["monthly_fixed_costs"] == 2750.0  # rent + 3,000/12
    s = client.get("/summary/2026-12").json()
    assert s["variable_total"] == 14.52  # the party isn't this month's spending
    dec = client.get("/months").json()[-1]
    assert dec["yearly_total"] == 900.0 and dec["card_total"] == 914.52
    theme = next(t for t in client.get("/insights/2026-12").json()["themes"] if "birthdays" in t["title"])
    assert "$900 of the $3,000 planned" in theme["detail"] and "$2,100 left" in theme["detail"]


def test_income_sources_add_up(client, monkeypatch):
    monkeypatch.setenv("MONTHLY_NET_INCOME", "15293")
    cfg = client.get("/config").json()
    assert cfg["monthly_net_income"] == 15293
    upload(client)
    assert any("Maura's World Bank income" in q for q in client.get("/insights/2026-04").json()["questions"])
    monkeypatch.setenv("EXTRA_INCOME", "Maura (World Bank):1500")
    cfg = client.get("/config").json()
    assert cfg["monthly_net_income"] == 16793
    assert [i["name"] for i in cfg["income_sources"]] == ["Mariano (Pearson, net)", "Maura (World Bank)"]
    assert not any("Maura's World Bank income" in q for q in client.get("/insights/2026-04").json()["questions"])
