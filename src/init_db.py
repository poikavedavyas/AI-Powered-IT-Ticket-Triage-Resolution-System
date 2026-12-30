
from db.session import Base, engine
from db import models
from src.pg_data import (
    seed_tickets_from_csv,
    seed_kb_from_json,
)


def initialize_database():
    print("Starting database initialization...")

    # Step 1: Create all missing database tables
    Base.metadata.create_all(bind=engine)
    print("Database tables created or already exist.")

    # Step 2: Seed historical tickets
    ticket_count = seed_tickets_from_csv()
    print(f"Tickets seeded: {ticket_count}")

    # Step 3: Seed approved knowledge-base entries
    kb_count = seed_kb_from_json()
    print(f"Knowledge-base entries seeded: {kb_count}")

    print("Database initialization completed successfully.")


if __name__ == "__main__":
    initialize_database()
