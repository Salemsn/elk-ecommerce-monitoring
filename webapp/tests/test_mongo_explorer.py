"""Requêtes de recherche MongoDB (lecture seule, administrateur)."""
import io

from test_files import CSV_OK


def _q(client, **body):
    return client.post("/api/v1/mongo/query", json=body)


def _seed(admin_client):
    for name in ("ventes.csv", "autre.csv"):
        admin_client.post("/api/v1/files", data={"file": (io.BytesIO(CSV_OK), name)},
                          content_type="multipart/form-data", query_string={"force": "true"})


def test_simple_text_search(admin_client):
    _seed(admin_client)
    r = _q(admin_client, collection="files", text="VENTES csv").json
    assert r["total"] == 1 and r["results"][0]["original_name"] == "ventes.csv"
    assert "preview" not in r["results"][0] and r["command"].startswith("db.files.find(")


def test_mongosh_filter_nested_field_and_sort(admin_client):
    _seed(admin_client)
    r = _q(admin_client, collection="files", mode="json", filter='{ format: "csv", "metadata.encoding": "UTF-8" }',
           sort_field="original_name", sort_order=1).json
    assert [d["original_name"] for d in r["results"]] == ["autre.csv", "ventes.csv"]
    assert r["results"][0]["uploaded_at"]["$date"].endswith("Z")


def test_group_by(admin_client):
    _seed(admin_client)
    r = _q(admin_client, collection="files", mode="json", filter="{}", group_by="format").json
    assert r["groups"] == [{"_id": "csv", "n": 2}] and "$group" in r["command"]


def test_passwords_never_returned(admin_client):
    r = _q(admin_client, collection="users", mode="json", filter="{}", projection="{ email: 1, password_hash: 1 }").json
    assert r["results"] and all("password_hash" not in d for d in r["results"])
    r = _q(admin_client, collection="users", text="admin").json
    assert all("password_hash" not in d for d in r["results"])


def test_security_and_validation(admin_client, client_user):
    assert _q(admin_client, collection="files", mode="json", filter='{ $where: "sleep(1000)" }').status_code == 400
    assert _q(admin_client, collection="files", mode="json", filter="{ status: ").status_code == 400
    assert _q(admin_client, collection="system.users", text="x").status_code == 422
    assert _q(admin_client, collection="files", limit=500).status_code == 422
    assert _q(client_user, collection="files", text="x").status_code == 403


def test_page_and_collections(admin_client, client_user):
    cols = admin_client.get("/api/v1/mongo/collections").json
    assert {c["name"] for c in cols} == {"files", "users", "search_history", "alerts", "alert_rules"}
    assert "password_hash" not in next(c for c in cols if c["name"] == "users")["fields"]
    assert "Requêtes MongoDB" in admin_client.get("/mongo").get_data(as_text=True)
    assert client_user.get("/mongo").status_code == 403
