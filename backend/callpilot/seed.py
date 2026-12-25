"""Seed a fake but realistic insurance book of business.

Everything here is invented. Phone numbers use the 555-0100..555-0199 block,
which the North American Numbering Plan reserves for fiction, so no seeded
number can ever ring a real person. Premium ranges are loosely shaped like
publicly reported US averages (auto roughly $1.2k-$2.8k/yr, home $1.1k-$3.5k,
renters $150-$300, term life $300-$1.2k) but no figure is a real quote.

The first four customers are fixed "scenario" customers used by the demo,
the evals and the docs; the rest are generated from a fixed random seed so
every run produces the same book.

Run:  python -m callpilot.seed             (drops and recreates all rows)
      python -m callpilot.seed --if-empty  (only seeds a fresh database; used by docker compose)
"""

from __future__ import annotations

import random
from datetime import date, timedelta

from sqlalchemy import delete

from . import db
from .db import (
    Call,
    Callback,
    CallTask,
    Campaign,
    Claim,
    ComplianceEvent,
    Customer,
    DoNotCall,
    FollowUp,
    Policy,
    Turn,
)

# (state, timezone, area code) - one fictional 555-01xx block per area code.
REGIONS = [
    ("NY", "America/New_York", "212"),
    ("FL", "America/New_York", "305"),
    ("IL", "America/Chicago", "312"),
    ("TX", "America/Chicago", "512"),
    ("CO", "America/Denver", "303"),
    ("AZ", "America/Phoenix", "602"),
    ("CA", "America/Los_Angeles", "415"),
    ("WA", "America/Los_Angeles", "206"),
]
FIRST = [
    "Maria",
    "James",
    "Priya",
    "Daniel",
    "Aisha",
    "Tomas",
    "Grace",
    "Kenji",
    "Olivia",
    "Marcus",
    "Fatima",
    "Liam",
    "Chloe",
    "Diego",
    "Hannah",
    "Samuel",
    "Mei",
    "Andre",
    "Nora",
    "Victor",
    "Leila",
    "Owen",
    "Rosa",
    "Elijah",
    "Ingrid",
    "Malik",
    "Sofia",
    "Caleb",
    "Yara",
    "Henry",
]
LAST = [
    "Delgado",
    "Okafor",
    "Raman",
    "Whitfield",
    "Novak",
    "Brennan",
    "Castillo",
    "Haddad",
    "Lindqvist",
    "Moreau",
    "Achebe",
    "Kowalski",
    "Nakamura",
    "Ferreira",
    "Osei",
    "Petrov",
    "Quinn",
    "Sato",
    "Varga",
    "Abernathy",
    "Ibarra",
    "Mensah",
    "Duarte",
    "Holm",
]

TODAY = date.today()


def _phone(area: str, n: int) -> str:
    return f"+1{area}55501{n:02d}"


def _scenario_customers() -> list[dict]:
    """Hand-written customers the demo and evals rely on. IDs 1-4."""
    return [
        dict(
            full_name="Maria Delgado",
            state="NY",
            timezone="America/New_York",
            area="212",
            n=1,
            dob=date(1984, 3, 14),
            zip_code="10027",
            policy=dict(line="auto", status="pending_renewal", premium=184_200, renew_in=12),
        ),
        dict(
            full_name="James Okafor",
            state="IL",
            timezone="America/Chicago",
            area="312",
            n=1,
            dob=date(1979, 11, 2),
            zip_code="60614",
            policy=dict(line="home", status="active", premium=231_000, renew_in=140),
            claim=dict(desc="Water damage, kitchen ceiling", docs=["repair estimate", "photos of the damage"]),
        ),
        dict(
            full_name="Priya Raman",
            state="CA",
            timezone="America/Los_Angeles",
            area="415",
            n=1,
            dob=date(1991, 6, 30),
            zip_code="94110",
            policy=dict(line="renters", status="active", premium=21_600, renew_in=200, due=5_400, due_in=6),
        ),
        dict(
            full_name="Daniel Whitfield",
            state="CO",
            timezone="America/Denver",
            area="303",
            n=1,
            dob=date(1968, 1, 22),
            zip_code="80206",
            policy=dict(line="life", status="pending_renewal", premium=64_800, renew_in=20),
        ),
    ]


def build(rng_seed: int = 7, n_generated: int = 56) -> None:
    db.init_db()
    rng = random.Random(rng_seed)
    with db.session() as s:
        for model in (
            Turn,
            ComplianceEvent,
            Callback,
            FollowUp,
            Call,
            CallTask,
            Campaign,
            Claim,
            Policy,
            DoNotCall,
            Customer,
        ):
            s.execute(delete(model))

        used: dict[str, int] = {}
        pol_seq, clm_seq = 100_000, 50_000

        def add_customer(spec: dict) -> Customer:
            nonlocal pol_seq, clm_seq
            area = spec["area"]
            n = spec.get("n") or used.get(area, 1) + 1
            used[area] = max(used.get(area, 1), n)
            first, last = spec["full_name"].split(" ", 1)
            c = Customer(
                full_name=spec["full_name"],
                phone=_phone(area, n),
                email=f"{first.lower()}.{last.lower().replace(' ', '')}@example.com",
                date_of_birth=spec["dob"],
                zip_code=spec["zip_code"],
                state=spec["state"],
                timezone=spec["timezone"],
            )
            s.add(c)
            s.flush()
            p = spec["policy"]
            pol_seq += rng.randint(3, 97)
            prefix = {"auto": "AU", "home": "HO", "renters": "RN", "life": "TL"}[p["line"]]
            pol = Policy(
                policy_number=f"{prefix}-{pol_seq}",
                customer_id=c.id,
                line=p["line"],
                status=p["status"],
                annual_premium_cents=p["premium"],
                renewal_date=TODAY + timedelta(days=p["renew_in"]),
                amount_due_cents=p.get("due", 0),
                premium_due_date=(TODAY + timedelta(days=p["due_in"])) if p.get("due_in") else None,
            )
            s.add(pol)
            s.flush()
            if spec.get("claim"):
                clm_seq += rng.randint(11, 300)
                s.add(
                    Claim(
                        claim_number=f"CL-{clm_seq}",
                        policy_id=pol.id,
                        status="awaiting_documents",
                        description=spec["claim"]["desc"],
                        missing_documents=spec["claim"]["docs"],
                    )
                )
            return c

        for spec in _scenario_customers():
            add_customer(spec)

        lines = [
            ("auto", 120_000, 280_000),
            ("home", 110_000, 350_000),
            ("renters", 15_000, 30_000),
            ("life", 30_000, 120_000),
        ]
        docs_pool = [
            "police report",
            "repair estimate",
            "photos of the damage",
            "proof of ownership",
            "medical bills",
            "signed proof of loss form",
        ]
        claim_descs = [
            "Rear-end collision",
            "Hail damage to roof",
            "Stolen bicycle",
            "Burst pipe in basement",
            "Windshield crack",
            "Kitchen fire, minor",
        ]
        reserved = {c["full_name"] for c in _scenario_customers()}
        reserved |= {n.split()[0] for n in reserved}  # also avoid scenario first names: keeps demos unambiguous
        names = set()
        while len(names) < n_generated:
            first = rng.choice(FIRST)
            if first not in reserved:
                names.add(f"{first} {rng.choice(LAST)}")
        for name in sorted(names):
            state, tz, area = rng.choice(REGIONS)
            line, lo, hi = rng.choice(lines)
            premium = rng.randrange(lo, hi, 100)
            kind = rng.random()
            policy = dict(line=line, premium=premium, status="active", renew_in=rng.randint(60, 300))
            spec = dict(
                full_name=name,
                state=state,
                timezone=tz,
                area=area,
                dob=date(rng.randint(1950, 2001), rng.randint(1, 12), rng.randint(1, 28)),
                zip_code=f"{rng.randint(10000, 99999)}",
                policy=policy,
            )
            if kind < 0.35:
                policy.update(status="pending_renewal", renew_in=rng.randint(5, 30))
            elif kind < 0.6:
                policy.update(due=round(premium / 12, -2), due_in=rng.randint(2, 14))
            elif kind < 0.8 and line in ("auto", "home", "renters"):
                spec["claim"] = dict(desc=rng.choice(claim_descs), docs=rng.sample(docs_pool, rng.randint(1, 2)))
            add_customer(spec)
        s.flush()

        # One generated customer has already opted out, so the DNC gate has something to block.
        dnc_customer = s.query(Customer).order_by(Customer.id).offset(10).first()
        s.add(
            DoNotCall(
                phone=dnc_customer.phone, reason="Asked not to be called (prior campaign)", source="customer_request"
            )
        )
        s.flush()
        seed_campaigns(s)


def seed_campaigns(s) -> None:
    """Three starter campaigns, one per call type, each with its eligible customers queued."""
    from .campaigns import service  # local import: service imports db

    for name, kind in [
        ("Renewals - next 30 days", "renewal_reminder"),
        ("Claims - missing documents", "missing_documents"),
        ("Premium due this fortnight", "premium_due"),
    ]:
        service.create_campaign(s, name=name, kind=kind)


if __name__ == "__main__":
    import sys

    if "--if-empty" in sys.argv:
        db.init_db()
        with db.session() as s:
            if s.query(Customer).count():
                print("Database already seeded; leaving it alone.")
                sys.exit(0)
    build()
    with db.session() as s:
        print(
            f"Seeded {s.query(Customer).count()} customers, {s.query(Policy).count()} policies, "
            f"{s.query(Claim).count()} claims, {s.query(Campaign).count()} campaigns, "
            f"{s.query(CallTask).count()} call tasks."
        )
