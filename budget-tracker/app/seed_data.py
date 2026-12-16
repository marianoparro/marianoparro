"""Starting data loaded into the database on every app start.

Seeding is idempotent: budget targets you've edited and merchant patterns
added by a user (added_by='user') are never overwritten.
"""

# Monthly variable-spending targets (USD).
BUDGET_TARGETS = {
    "Food & Dining": 800,
    "Travel": 1000,
    "Groceries": 800,
    "Health & Wellness": 450,
    "Taxes": 1000,  # set-aside for the year-end tax bill, not pure savings
    "Transport": 350,
    "Bills & Utilities": 215,
    "Shopping": 500,
    "Entertainment": 150,
    "Personal": 100,
    # Auna (parents insurance + Maura care) is charged on the Chase card, so it
    # counts as card spending; its budget lives here rather than in FIXED_COSTS.
    "Fixed": 450,
    # School costs charged on the card. Regular tuition (Plinio) is a fixed
    # cost paid outside the card, so no monthly target here.
    "Education": 0,
}

# Two special categories that drive the is_oneoff / is_fixed flags.
ONEOFF = "One-off"
FIXED = "Fixed"
# A big bill paid once a year (insurance): left out of monthly card spending
# and counted as 1/12 a month in fixed costs instead.
YEARLY = "Yearly bill"
# Kids' birthday parties: planned at 2 kids x $1,500 a year, so $250 a month
# sits in fixed costs. Charges tagged Birthdays are left out of monthly card
# spending (they're already budgeted) and tracked against the yearly plan.
BIRTHDAYS = "Birthdays"
BIRTHDAYS_YEARLY = 3000
BIRTHDAYS_PLAN_NAME = "Kids' birthdays (2 × $1,500 ÷ 12)"

# category -> substrings to look for in the transaction description.
# Matching is case-insensitive and ignores spacing around '*'; when several patterns
# match, the LONGEST one wins (so "AMZN DIGITAL" beats "AMZN").
MERCHANT_MAP = {
    "Food & Dining": [
        "UBER *EATS", "DLO*UBER EATS", "DLO UBEREATS", "UBEREATS", "RAPPI",
        "DLO*RAPPI", "CASA NAGI", "EKILORE", "EL TIGRE", "GIORNALE",
        "BOSTON BAKERY", "JOE VENTURES", "LU PARTNERS", "TST*", "MAMAN",
        "CHICK-FIL", "MCDONALD", "MC DONALD", "BURGER", "STARBUCKS", "DOORDASH",
        "UBER EATS",
        # CDMX restaurants, cafes, bakeries (Dec 2026 review)
        "^REST", "RESTAURANTE", "TACOS", "HELADOS", "ESPERANZA", "CAFEBRERIA",
        "MAISON KAYSER", "HOTARU", "MITE MAKI", "IWASHI", "RINCON DE TEMPORADA",
        "MANAW", "KINGPING", "COLIMA CONSTELA", "PARQUE FELIX", "TABERNA",
        "WUZIPAY*MAXIMUS", "IVOIRE", "FRATELLI", "SLIDERS", "AZUL CONDESA",
        "NO BAD COFFEE",
        "PENDING.UBER.COM",  # Uber Eats charges billed under this name
        "PANADERIA", "PAN GPO EMP", "TIERRA GARAT", "CLIP MX*PEKA", "SINENSIS",
    ],
    "Shopping": [
        "AMAZON", "AMZN", "WALMART.COM", "TEMU", "NORDSTROM",
        "ZARA", "HUGO BOSS", "OLD NAVY", "MADEWELL", "BRFACTORY", "CARTERS",
        "BAMBIBABY", "INTER MIAMI CF RETAIL", "LEVI", "J.CREW", "VICTORIA",
        "H&M", "DECATHLON", "DEEPSTASH",
        # Rare but recurring, so they count in averages (not one-offs):
        "I RUN & COMPANY",  # running shoes, ~1x/year
        "MONICA VINADER",  # gifts, ~2x/year
        "LIVERPOOL", "ADIDAS", "SEPHORA", "GANDHI", "CASA PALACIO",
    ],
    "Travel": [
        "AMERICAN AI", "LATAM AIRLIN", "TACAINTL", "UNITED AIR", "MARRIOTT",
        "FOUR SEASONS", "FOUR POINTS", "SHERATON", "AIRBNB",
        "AEROMEXICO",
        "TRAVEL CREDIT",  # the card's $300/yr credit: lowers Travel spending
    ],
    "Transport": [
        "UBER *TRIP", "DLO*UBER RIDES", "UBR FLEX", "DLO*UBER RIDE", "LYFT",
        "SHELL", "CHEVRON", "MARATHON", "GASOL", "EXXON", "SUNPASS",
        "MPA PARKING", "SPOTHERO", "MIDTOWN MIAMI CDD", "PAYBYPHONE",
        "CORAL GABLES PAY",
        # Uber rides in CDMX: real, ongoing transport while we have no car.
        "DLO UBERRIDES", "UBER RIDES", "UBER TRIP", "DLO*UBER",  # "DLO*UBER EATS" is longer, so eats still win
        "PEMEX", "ESTACIONAMIENTO",
    ],
    "Groceries": [
        "SUMESA", "PUBLIX", "ALDI", "WHOLEFDS", "TRADER JOE", "OXXO",
        "WALMART",  # in-store; WALMART.COM (longer) wins for online orders
        "PRICE CHOICE", "7 ELEVEN", "NATURAL POLANCO", "CK LIEJA",
        "MERPAGO*ANEC", "MERPAGO*DELI", "EST NATURAL",
        # Lima / Bogota supermarkets
        "CARULLA", "WONG", "VIVANDA", "PVEA", "JUMBO", "TIENDAS D1",
        "SUPERMERCADO", "LA MARGARITA", "ZOCO FRESH",
        "COSTCO", "WAL MART",
        "CHEDRAUI", "CITY MARKET", "LA COMER", "SORIANA", "^ABTS",  # ABTS = abarrotes (grocery shops)
    ],
    "Health & Wellness": [
        "UHEALTH", "MSMC", "NICKLAUS", "QUEST DIAG", "CVS", "WALGREEN",
        "FARMATO", "CLINICA", "AWAKE ANIMAL", "DRA YOLANDA", "CLIP MX*AMAM",
        "AMAMANTANDO", "SMARTFIT", "CONEKTA*SICLO", "ZTL*SICLO",
        "ACUATIC",  # Mateo's swim lessons
        "SICLO", "UNIVERSITY OF MIAMI",
        "BEN330913", "BENAVIDES",  # Farmacias Benavides
        "TOTAL PASS",  # gym pass
        "DR SERGIO BENITES", "SOYMAMAYPED",
    ],
    "Education": [
        "BAMBINO",  # IPM Montessori: tuition + annual fee (Mateo left; one-off below)
    ],
    "Entertainment": [
        "CINEPOLIS", "ZOO DE CHAP", "PINECREST", "FROST SCIENCE",
        "TICKETMASTER",
        "GOLIIIVE", "TEATRO",
        "KIDS EMPIRE", "JUNGLE ISLAND",
    ],
    "Bills & Utilities": [
        "SPOTIFY", "NETFLIX", "APPLE.COM/BILL", "ANTHROPIC", "CLAUDE",
        "PRIME VIDEO", "AMZN DIGITAL",
        "TELCEL",
        "ANNUAL MEMBERSHIP FEE", "ANNUAL FEE REFUND",  # card fee (refunded in 2026)
    ],
    "Personal": [
        "BARBA NEGRA", "THE BAR BARBER", "NAILS", "SALON", "HARMONY SALON",
        "BONBONITE", "CHILDRENSALON", "FRESKO SAL", "SAL CONFIDENCE",
        "GO NAILS",
        "SHANNON-USHER",  # recurring coaching
        "VAGARO",
        "CHONGUITOS",  # kids' haircuts
        "DHL",  # immigration paperwork errands, ~1x/year
    ],
    ONEOFF: [
        "ARPIN", "PUBLIC STORAGE", "USCIS", "INM RECAUDA", 
        "USCUSTOMS",
        "TARGET",  # one-time clothes shopping, not ongoing
        "PALACIO HIERRO", "APRENDE PEQUE",
        "ZOLA",  # one-time gift to a friend
    ],
    YEARLY: [
        "EVER INSURANCE",  # yearly insurance, ~$10k (Dec 2026)
        "AMERICAN ACADEMY OF PEDI",  # yearly membership (for the babies)
        "NIC*-FL SUNBIZ",  # Florida annual business report
        "DUOLINGO",  # 12-month subscription
    ],
    FIXED: [
        "AUNA",  # parents' insurance + Maura care
        "TOTALPLAY",  # internet
    ],
}

# Merchants that keep their normal category but become one-offs above a
# dollar threshold: large medical bills are recorded under Health & Wellness
# but kept out of averages; routine co-pays and parking still count.
CONDITIONAL_ONEOFFS = {
    "QUEST DIAG": 100,
    "BAMBINO": 0,  # Mateo left IPM Montessori: these won't repeat
    "MSMC": 100,
    "UHEALTH": 100,
    "UNIVERSITY OF MIAMI": 100,
    "NICKLAUS": 100,
}

# Delivery apps: a big order is groceries, not a meal (family rule: $150+).
DELIVERY_WORDS = ("UBER", "UBR", "RAPPI", "DOORDASH", "DLO")
DELIVERY_GROCERY_MIN = 150
