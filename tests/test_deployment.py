from sample_seed import seed_database


def test_api_key_protects_business_routes(api, monkeypatch):
    monkeypatch.setenv("ATTENDANCE_API_KEY", "local-test-key")
    assert api.get("/health").status_code == 200
    assert api.get("/openapi.json").status_code == 200
    assert api.get("/employees").status_code == 401
    assert api.get("/employees", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert api.get("/employees", headers={"Authorization": "Bearer local-test-key"}).status_code == 200


def test_sample_seed_preserves_existing_documents(database):
    seed_database(database)
    original = database.employees.find_one()
    database.employees.update_one({"_id": original["_id"]}, {"$set": {"name": "Existing record"}})
    seed_database(database)
    assert database.employees.count_documents({}) == 6
    assert database.attendance_logs.count_documents({}) == 9
    assert database.employees.find_one({"_id": original["_id"]})["name"] == "Existing record"
