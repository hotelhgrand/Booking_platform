import os
import sys
import unittest
from pathlib import Path
from unittest import mock

from flask import Flask
from sqlalchemy import event
from sqlalchemy.engine import Engine

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.extensions import db
from app.models import Booking, Branch, Payment, Room, RoomCategory, User
from seed_branches import SAMPLE_BRANCHES, main as seed_branches_main, seed_branches


@event.listens_for(Engine, "connect")
def _enable_sqlite_fk(dbapi_connection, connection_record):
    if dbapi_connection.__class__.__module__.startswith("sqlite3"):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


class TestSeedBranches(unittest.TestCase):
    """Isolated tests for idempotent ORM branch seeding."""

    def setUp(self):
        self.app = Flask(__name__)
        self.app.config["TESTING"] = True
        self.app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///:memory:"
        self.app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
        db.init_app(self.app)
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.create_all()

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.ctx.pop()

    def test_seed_branches_creates_four_and_is_idempotent(self):
        first_result = seed_branches()
        self.assertEqual(first_result, {"created": 4, "existing": 0})

        branches = db.session.execute(db.select(Branch).order_by(Branch.id)).scalars().all()
        self.assertEqual(len(branches), 4)
        self.assertEqual(
            [b.name for b in branches],
            [item["name"] for item in SAMPLE_BRANCHES],
        )

        # Mutate one field locally to verify a second run does not overwrite existing data
        branches[0].phone = "+91-40-99999999"
        db.session.commit()

        second_result = seed_branches()
        self.assertEqual(second_result, {"created": 0, "existing": 4})

        all_after = db.session.execute(db.select(Branch).order_by(Branch.id)).scalars().all()
        self.assertEqual(len(all_after), 4)
        self.assertEqual(all_after[0].phone, "+91-40-99999999")

        # Verify no unrelated entities were created
        for model_cls in (User, RoomCategory, Room, Booking, Payment):
            self.assertEqual(db.session.execute(db.select(model_cls)).scalars().all(), [])

    def test_seed_branches_blocks_production_and_remote_databases(self):
        self.assertEqual(seed_branches_main([]), 1)
        self.app.config["TESTING"] = False
        self.app.config["SQLALCHEMY_DATABASE_URI"] = (
            "postgresql+pg8000://postgres:secret@aws-1-ap-southeast-1.pooler.supabase.com:5432/postgres"
        )
        with mock.patch.dict(os.environ, {"APP_ENV": "development"}, clear=False):
            with self.assertRaises(RuntimeError):
                seed_branches()

        self.app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///:memory:"
        with mock.patch.dict(os.environ, {"APP_ENV": "production"}, clear=False):
            with self.assertRaises(RuntimeError):
                seed_branches()


if __name__ == "__main__":
    unittest.main(verbosity=2)
