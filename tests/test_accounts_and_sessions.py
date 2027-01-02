import uuid


def test_wrong_password_and_missing_token_are_refused(app_client, person):
    wrong = app_client.post(
        "/api/v1/auth/login", data={"username": person.email, "password": "nope-nope"}
    )
    assert wrong.status_code == 401
    assert app_client.get("/api/v1/auth/me").status_code == 401


def test_an_email_can_be_used_once_whatever_its_case(app_client, person):
    again = app_client.post(
        "/api/v1/auth/signup", json={"email": person.email.upper(), "password": "another-password"}
    )
    assert again.status_code in (400, 409)


def test_the_password_is_never_returned(person):
    me = person.get("/auth/me")
    assert me.json()["email"] == person.email
    assert "password" not in me.text


def test_sessions_are_private(person, other_person):
    session_id = person.new_session("Mine")
    assert person.get(f"/sessions/{session_id}").json()["title"] == "Mine"

    for path in ("", "/messages/", "/interview"):
        response = other_person.get(f"/sessions/{session_id}{path}")
        assert response.status_code in (403, 404), path
    assert other_person.post(
        f"/sessions/{session_id}/chat/stream", json={"content": "hi"}
    ).status_code in (403, 404)
    assert session_id not in other_person.get("/sessions/").text


def test_a_deleted_session_is_gone_with_its_documents(person):
    session_id = person.new_session()
    document = person.upload("Needs PostgreSQL and FastAPI experience.", session_id=session_id)
    assert person.request("DELETE", f"/sessions/{session_id}").status_code in (200, 204)
    assert person.get(f"/sessions/{session_id}").status_code == 404
    assert person.get(f"/documents/{document['id']}").status_code == 404


def test_an_unknown_session_is_not_found(person):
    assert person.get(f"/sessions/{uuid.uuid4()}").status_code == 404
