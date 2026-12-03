"""Insert missing examples from sample_data without replacing stored records."""

import os
from pathlib import Path

from bson import json_util
from dotenv import load_dotenv
from pymongo import MongoClient, UpdateOne

def seed_database(database):
    sample_dir = Path(__file__).parent / "sample_data"
    key_fields = {"employees": ("emp_code",), "attendance_logs": ("emp_code", "date")}
    for name, keys in key_fields.items():
        documents = json_util.loads(
            (sample_dir / f"{name}.json").read_text(encoding="utf-8"),
            json_options=json_util.JSONOptions(tz_aware=True),
        )
        operations = []
        for document in documents:
            document.pop("_id", None)
            natural_key = {key: document[key] for key in keys}
            operations.append(UpdateOne(natural_key, {"$setOnInsert": document}, upsert=True))
        if operations:
            result = database[name].bulk_write(operations)
            print(f"Inserted {result.upserted_count} new documents into '{database.name}.{name}'.")


if __name__ == "__main__":
    load_dotenv()
    with MongoClient(os.getenv("MONGO_URI", "mongodb://localhost:27017"), tz_aware=True) as client:
        seed_database(client[os.getenv("MONGO_DB", "attendance_db")])
