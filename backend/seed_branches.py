"""Legacy development-only sample branch seeder.

WARNING: SAMPLE_BRANCHES contains historical sample locations and MUST NEVER
be run against production or staging databases. Approved production branches
are Hastinapuram, Panjagutta, Hayathnagar, and LB Nagar.
"""

import argparse
import os
import sys
from pathlib import Path

from flask import current_app
from sqlalchemy.engine.url import make_url

BACKEND_DIR = Path(__file__).resolve().parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app import create_app
from app.extensions import db
from app.models import Branch

_ALLOWED_LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_BLOCKED_ENVS = frozenset({"production", "prod", "staging"})

SAMPLE_BRANCHES = (
    {
        "name": "HotelHGrand Hyderabad",
        "code": "HGR-HYD-01",
        "address": "Plot 42, Road No. 12, Banjara Hills",
        "city": "Hyderabad",
        "state": "Telangana",
        "country": "India",
        "postal_code": "500034",
        "phone": "+91-40-40001001",
        "email": "hyderabad@hotelhgrand.in",
        "is_active": True,
    },
    {
        "name": "HotelHGrand Bengaluru",
        "code": "HGR-BLR-01",
        "address": "88, 100 Feet Road, Indiranagar",
        "city": "Bengaluru",
        "state": "Karnataka",
        "country": "India",
        "postal_code": "560038",
        "phone": "+91-80-40002002",
        "email": "bengaluru@hotelhgrand.in",
        "is_active": True,
    },
    {
        "name": "HotelHGrand Chennai",
        "code": "HGR-CHN-01",
        "address": "15, Cathedral Road, Gopalapuram",
        "city": "Chennai",
        "state": "Tamil Nadu",
        "country": "India",
        "postal_code": "600086",
        "phone": "+91-44-40003003",
        "email": "chennai@hotelhgrand.in",
        "is_active": True,
    },
    {
        "name": "HotelHGrand Vijayawada",
        "code": "HGR-VJA-01",
        "address": "27-14-9, MG Road, Governorpet",
        "city": "Vijayawada",
        "state": "Andhra Pradesh",
        "country": "India",
        "postal_code": "520002",
        "phone": "+91-866-4000404",
        "email": "vijayawada@hotelhgrand.in",
        "is_active": True,
    },
)


def _assert_local_development_database() -> None:
    """Block execution against production, staging, or non-local databases."""
    is_testing = bool(current_app.config.get("TESTING", False))
    env_name = (
        str(
            os.getenv("APP_ENV")
            or os.getenv("FLASK_ENV")
            or current_app.config.get("APP_ENV")
            or "development"
        )
        .strip()
        .lower()
    )
    if not is_testing and env_name in _BLOCKED_ENVS:
        raise RuntimeError(
            f"Refusing to run legacy seed_branches.py in {env_name!r} environment."
        )

    raw_uri = str(current_app.config.get("SQLALCHEMY_DATABASE_URI") or "").strip()
    if not raw_uri:
        raise RuntimeError("SQLALCHEMY_DATABASE_URI is not configured.")
    parsed = make_url(raw_uri)
    backend_name = (parsed.get_backend_name() or "").lower()
    db_name = (parsed.database or "").strip().lower()
    if "prod" in db_name:
        raise RuntimeError("Refusing to run against a database whose name references 'prod'.")
    if backend_name != "sqlite":
        host = (parsed.host or "").strip().strip("[]").lower()
        if host not in _ALLOWED_LOCAL_HOSTS:
            raise RuntimeError(
                f"Refusing to run legacy seed_branches.py against non-local host {host!r}."
            )


def seed_branches() -> dict[str, int]:
    """Idempotently seed legacy sample HotelHGrand branches into a local/test DB only."""
    _assert_local_development_database()
    created_count = 0
    existing_count = 0

    try:
        for branch_data in SAMPLE_BRANCHES:
            normalized_code = branch_data["code"].strip().upper()
            existing_branch = db.session.execute(
                db.select(Branch).where(
                    (Branch.code == normalized_code)
                    | (Branch.name == branch_data["name"])
                )
            ).scalar_one_or_none()

            if existing_branch is not None:
                existing_count += 1
                print(
                    f"[EXISTS] Branch already exists: "
                    f"{existing_branch.name} ({existing_branch.code}) - skipping."
                )
                continue

            branch = Branch(**branch_data)
            db.session.add(branch)
            db.session.flush()
            created_count += 1
            print(
                f"[CREATED] Seeded branch: "
                f"{branch.name} ({branch.code}) in {branch.city}, {branch.state}."
            )

        if created_count > 0:
            db.session.commit()
        else:
            db.session.rollback()

    except Exception:
        db.session.rollback()
        raise

    print(
        f"Branch seeding complete: {created_count} created, "
        f"{existing_count} already existed."
    )
    return {"created": created_count, "existing": existing_count}


def main(argv: list[str] | None = None) -> int:
    """Create the Flask app context and execute legacy sample branch seeding when explicitly confirmed."""
    parser = argparse.ArgumentParser(
        description="Legacy development-only sample branch seeder (never run on production)."
    )
    parser.add_argument(
        "--confirm",
        action="store_true",
        help="Confirm seeding legacy sample branches into the local development database.",
    )
    args = parser.parse_args(argv)
    if not args.confirm:
        print(
            "Refusing to seed legacy sample branches without --confirm. "
            "Never run this script against production or real HotelHGrand branches."
        )
        return 1

    app = create_app()
    with app.app_context():
        seed_branches()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
