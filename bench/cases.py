"""Public call interfaces and private, independently specified before/after oracles."""


# Implementations can share helpers or split paths across files. Only these observable
# functions are fixed. Integer cents make fee and discount assertions exact.
INTERFACES = {
    1: (("shipping_tier", "checkout_fee", "invoice_total"), "(total_eur: int, urgent: bool): tier string, fee cents, invoice cents respectively. Standard fee 500, courier 1500."),
    2: (("cart_preview", "payment_charge", "receipt_total"), "(subtotal_cents: int, points: int) -> discounted cents, rounded down."),
    3: (("password_locked", "token_locked", "mfa_locked"), "(failed_attempts: int) -> bool, True means locked."),
    4: (("quote", "bill"), "(base_cents: int, weekday: int) -> final cents, rounded down; Monday=0."),
    5: (("label_route", "carrier_route"), "(weight_kg: int) -> 'freight' or 'parcel'."),
    6: (("portal_eligible", "processor_eligible", "email_eligible"), "(days_since_delivery: int) -> bool."),
    7: (("gateway_allowed", "usage_allowed"), "(plan: str, requests_per_min: int) -> bool; paid plan unrestricted."),
    8: (("cart_vat", "invoice_vat"), "(region: str, net_cents: int) -> VAT cents, ordinary rate 20%, rounded down."),
    9: (("quote_surcharge", "slip_surcharge"), "(fragile: bool) -> surcharge cents, zero otherwise."),
    10: (("access_status", "dunning_status"), "(overdue_days: int) -> 'active' or 'past_due'."),
    11: (("catalog_price", "confirmation_price"), "(unit_cents: int, quantity: int) -> discounted unit cents, rounded down."),
    12: (("router_escalates", "sla_escalates"), "(priority: str, age_minutes: int) -> bool."),
}


def cases(task: int, changed: bool) -> list[tuple]:
    names, _ = INTERFACES[task]
    examples = []
    if task == 1:
        limit = 200 if changed else 100
        for total in (100, 101, 150, 200, 201):
            for urgent in (False, True):
                tier = "free" if total > limit else "courier" if urgent else "standard"
                fee = {"free": 0, "courier": 1500, "standard": 500}[tier]
                for name, answer in zip(names, (tier, fee, total * 100 + fee)):
                    examples.append((name, (total, urgent), answer))
        return examples

    samples = []
    if task == 2:
        for n in (499, 500, 749, 750, 751):
            samples.append(((10000, n), 8500 if n >= (750 if changed else 500) else 10000))
    elif task == 3:
        samples = [((n,), n >= (3 if changed else 5)) for n in (2, 3, 4, 5, 6)]
    elif task == 4:
        surge = 1400 if changed else 1250
        samples = [((1000, day), surge if day >= 5 else 1000) for day in (0, 4, 5, 6)]
    elif task == 5:
        samples = [((n,), "freight" if n > (25 if changed else 30) else "parcel") for n in (24, 25, 26, 30, 31)]
    elif task == 6:
        samples = [((n,), n <= (30 if changed else 14)) for n in (14, 15, 29, 30, 31)]
    elif task == 7:
        for plan in ("free", "paid"):
            for n in (60, 61, 100, 101):
                samples.append(((plan, n), plan != "free" or n <= (100 if changed else 60)))
    elif task == 8:
        exempt = {"DE-FREE"} if changed else {"DE-FREE", "CH-ZUG"}
        samples = [((region, 10000), 0 if region in exempt else 2000) for region in ("DE-FREE", "CH-ZUG", "DE")]
    elif task == 9:
        samples = [((False,), 0), ((True,), 600 if changed else 450)]
    elif task == 10:
        samples = [((n,), "active" if n <= (3 if changed else 7) else "past_due") for n in (3, 4, 7, 8)]
    elif task == 11:
        samples = [((1000, n), 900 if n >= (25 if changed else 20) else 1000) for n in (19, 20, 24, 25, 26)]
    elif task == 12:
        for priority in ("urgent", "normal"):
            for n in (10, 11, 15, 16):
                samples.append(((priority, n), priority == "urgent" and n > (10 if changed else 15)))
    for name in names:
        for args, answer in samples:
            examples.append((name, args, answer))
    return examples


def oracle_source(task: int, changed: bool) -> str:
    rows = cases(task, changed)
    return (
        "import pytest\nimport solution\n\n"
        f"@pytest.mark.parametrize(('name', 'args', 'expected'), {rows!r})\n"
        "def test_policy(name, args, expected):\n"
        "    actual = getattr(solution, name)(*args)\n"
        "    assert type(actual) is type(expected) and actual == expected\n"
    )
