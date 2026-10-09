"""Tests use a new disposable database, never MONGO_DB or the supplied seed script."""
import os
from pathlib import Path
from uuid import uuid4

import pytest
from bson import json_util
from fastapi.testclient import TestClient
from pymongo import MongoClient
from pymongo.errors import PyMongoError

from app import main


@pytest.fixture
def database(monkeypatch):
    client = MongoClient(os.getenv("TEST_MONGO_URI", "mongodb://localhost:27017"),
                         tz_aware=True, serverSelectionTimeoutMS=1500)
    try:
        client.admin.command("ping")
    except PyMongoError:
        client.close()
        pytest.skip("Real MongoDB unavailable; set TEST_MONGO_URI")
    db = client["attendance_test_" + uuid4().hex]
    monkeypatch.setattr(main, "db", db)
    main.create_indexes()
    try:
        yield db
    finally:
        if os.getenv("TEST_KEEP_DATABASES") != "1":
            client.drop_database(db.name)
        client.close()


@pytest.fixture
def api(database):
    with TestClient(main.app) as client:
        yield client


@pytest.fixture
def seeded(database):
    root = Path(__file__).resolve().parents[1] / "sample_data"
    for name in ("employees", "attendance_logs"):
        docs = json_util.loads((root / f"{name}.json").read_text(),
                               json_options=json_util.JSONOptions(tz_aware=True))
        database[name].insert_many(docs)
    return database
