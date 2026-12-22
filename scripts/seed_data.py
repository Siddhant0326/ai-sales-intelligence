import random
from datetime import datetime, timedelta, timezone

from faker import Faker

from app.core.db import SessionLocal
from app.models import Company, Interaction, Lead

fake = Faker("en_IN")
random.seed(42)  # same fake data every time you run it

INDUSTRIES = ["Logistics", "Retail", "Healthcare", "Education", "Finance", "Manufacturing", "IT Services"]
TITLES = ["CEO", "VP of Operations", "Head of Sales", "Operations Manager", "IT Manager", "Procurement Lead", "Founder"]
SOURCES = ["Webinar", "Website", "Referral", "LinkedIn", "Cold Outreach", "Trade Show"]

OUTBOUND = [
    "Hi, thanks for signing up for our webinar. Would you like a quick demo?",
    "Following up on my earlier email. Do you have time for a short call?",
    "Sharing a case study from a company similar to yours.",
    "Just checking in to see if you had any questions.",
]

INBOUND = {
    "hot": [
        "Thanks for the demo. Can you send pricing for 50 seats?",
        "We need to decide before the end of the quarter. What are the next steps?",
        "Our CFO wants ROI numbers. Can you share a case study?",
        "Can we set up a call with our team this week?",
        "We are also looking at a competitor, but we like your product.",
    ],
    "warm": [
        "Thanks for sharing the brochure. We will review it internally.",
        "Can you tell me more about integrations?",
        "We might revisit this next quarter.",
        "Please send more details about your features.",
    ],
    "cold": [
        "Not the right time for us.",
        "We have no budget for this right now.",
        "We already use another tool.",
        "Please remove me from your mailing list.",
    ],
}

# For each temperature: how many messages, how many days back, possible statuses
PROFILE = {
    "hot": {"messages": (4, 7), "days": (0, 10), "status": ["qualified", "proposal"]},
    "warm": {"messages": (2, 5), "days": (5, 25), "status": ["contacted", "qualified"]},
    "cold": {"messages": (1, 3), "days": (20, 60), "status": ["new", "contacted", "lost"]},
}


def make_interactions(lead_id, temperature):
    profile = PROFILE[temperature]
    count = random.randint(*profile["messages"])
    now = datetime.now(timezone.utc)

    times = sorted(
        now - timedelta(days=random.uniform(*profile["days"]), hours=random.randint(0, 23))
        for _ in range(count)
    )

    interactions = []
    for i, when in enumerate(times):
        if i % 2 == 0:  # our rep writes first, then the lead replies
            direction, content = "outbound", random.choice(OUTBOUND)
        else:
            direction, content = "inbound", random.choice(INBOUND[temperature])
        kind = random.choices(["email", "call"], weights=[85, 15])[0]
        interactions.append(
            Interaction(
                lead_id=lead_id,
                type=kind,
                direction=direction,
                content=content,
                occurred_at=when,
            )
        )
    return interactions


def main():
    db = SessionLocal()
    try:
        if db.query(Lead).count() > 0:
            print("Database already has leads. Nothing was added.")
            return

        companies = []
        for _ in range(30):
            company = Company(
                name=fake.company(),
                industry=random.choice(INDUSTRIES),
                employee_count=random.choice([15, 40, 80, 200, 500, 1200]),
                location=fake.city(),
            )
            companies.append(company)
        db.add_all(companies)
        db.flush()  # gives each company its id

        lead_count = 0
        interaction_count = 0
        for _ in range(100):
            temperature = random.choices(["hot", "warm", "cold"], weights=[20, 40, 40])[0]
            lead = Lead(
                company_id=random.choice(companies).id,
                name=fake.name(),
                email=fake.unique.email(),
                title=random.choice(TITLES),
                source=random.choice(SOURCES),
                status=random.choice(PROFILE[temperature]["status"]),
            )
            db.add(lead)
            db.flush()  # gives the lead its id

            interactions = make_interactions(lead.id, temperature)
            db.add_all(interactions)
            lead_count += 1
            interaction_count += len(interactions)

        db.commit()
        print(f"Added {len(companies)} companies, {lead_count} leads, {interaction_count} interactions.")
    finally:
        db.close()


if __name__ == "__main__":
    main()