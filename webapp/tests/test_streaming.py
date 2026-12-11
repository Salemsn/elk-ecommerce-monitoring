"""Streaming de l'indexation d'un fichier (WebSocket /ws/files/<id>)."""
import io
import json

import simple_websocket

from conftest import cookie_header
from test_files import CSV_OK
from app.services import files as files_svc


def _upload(admin_client):
    r = admin_client.post("/api/v1/files", data={"file": (io.BytesIO(CSV_OK), "stream.csv")},
                          content_type="multipart/form-data")
    assert r.status_code == 201
    return r.json


def test_snapshot_reads_count_levels_and_timeline(app, admin_client, clients, monkeypatch):
    f = _upload(admin_client)
    captured = {}

    def fake_search(**kw):
        captured.update(kw)
        return {"hits": {"total": {"value": 2}},
                "aggregations": {"levels": {"buckets": [{"key": "ERROR", "doc_count": 1}, {"key": "INFO", "doc_count": 1}]},
                                 "timeline": {"buckets": [{"key": 1764547200000, "doc_count": 2, "errors": {"doc_count": 1}}]}}}
    monkeypatch.setattr(clients["es"], "search", fake_search)
    with app.app_context():
        snap = files_svc.stream_snapshot(files_svc.get_file_doc(f["id"]))
    assert captured["query"] == {"term": {"file_id": f["id"]}} and captured["track_total_hits"] is True
    assert snap["indexed"] == 2 and snap["expected"] == f["expected_count"]
    assert snap["levels"] == {"ERROR": 1, "INFO": 1} and snap["timeline"][0]["errors"] == 1


def test_websocket_streams_progress_until_done(app, admin_client, live_http, monkeypatch):
    f = _upload(admin_client)
    app.config["STREAM_INTERVAL"] = 0.01
    steps = iter([0, 0, f["expected_count"]])   # rien, rien, puis tout le fichier
    monkeypatch.setattr(files_svc, "stream_snapshot", lambda doc: {
        "indexed": next(steps), "expected": doc["expected_count"], "levels": {"INFO": 1}, "timeline": []})
    monkeypatch.setattr(files_svc, "refresh_status", lambda doc: {**doc, "status": "indexed", "status_message": "ok"})
    ws = simple_websocket.Client.connect(f"ws://{live_http}/ws/files/{f['id']}", headers={"Cookie": cookie_header(admin_client)})
    msgs = []
    try:
        while True:
            m = json.loads(ws.receive(timeout=3))
            msgs.append(m)
            if m["event"] == "done":
                break
    finally:
        ws.close()
    progress = [m["indexed"] for m in msgs if m["event"] == "progress"]
    assert progress == [0, 0, f["expected_count"]]
    assert msgs[-1]["status"] == "indexed" and msgs[-1]["indexed"] == f["expected_count"]
    assert all("rate" in m and "elapsed" in m for m in msgs[:-1])


def test_stream_requires_admin_and_existing_file(client_user, admin_client, live_http):
    import pytest
    for client, path in [(client_user, "/ws/files/" + "a" * 24), (admin_client, "/ws/files/inconnu")]:
        ws = simple_websocket.Client.connect(f"ws://{live_http}{path}", headers={"Cookie": cookie_header(client)})
        with pytest.raises(simple_websocket.ConnectionClosed):
            ws.receive(timeout=3)


def test_import_page_has_live_panel(admin_client):
    html = admin_client.get("/import").get_data(as_text=True)
    assert 'id="stream-card"' in html and "/ws/files/" in html
