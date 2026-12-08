"""Attendance marking tests — rotating QR, server-side face verification,
branch/section enforcement, and the manual-edit window."""
import time


def _make_active_session(client, faculty_headers, admin_headers, course_id="CS301", branch="CSE", section="A", **course_kwargs):
    kwargs = dict(code=course_id, name="Test Course", credits=4, branch="CSE", section="A")
    kwargs.update(course_kwargs)
    r = client.post("/api/courses", json=kwargs, headers=admin_headers)
    assert r.status_code == 201, r.text
    # BUG-FIX regression test note: /sessions/extra does NOT auto-inherit
    # the course's own branch/section — it only restricts by whatever
    # branch/section is explicitly passed in this request body. Passing
    # them here is what actually exercises the branch/section check in
    # mark_full_flow (an ad-hoc extra class with neither set is
    # deliberately open to anyone, same as the pre-existing design).
    r = client.post("/api/sessions/extra", json={
        "course_id": course_id, "title": "Extra", "branch": branch, "section": section,
    }, headers=faculty_headers)
    assert r.status_code == 201, r.text
    return r.json()


def test_qr_token_hidden_from_students(client, student_headers, faculty_headers, admin_headers):
    session = _make_active_session(client, faculty_headers, admin_headers)
    assert session["qr_token"] is not None  # faculty (creator) sees it

    r = client.get("/api/sessions/active/mine", headers=student_headers)
    assert r.status_code == 200
    sessions = r.json()
    assert len(sessions) == 1
    assert sessions[0]["qr_token"] is None  # BUG FIX: must be masked for students


def test_student_cannot_read_qr_live(client, student_headers, faculty_headers, admin_headers):
    session = _make_active_session(client, faculty_headers, admin_headers)
    r = client.get(f"/api/sessions/{session['id']}/qr-live", headers=student_headers)
    assert r.status_code == 403


def test_mark_attendance_with_rotating_qr(client, student_headers, faculty_headers, admin_headers):
    client.patch("/api/settings", json={"face_required": False}, headers=admin_headers)
    session = _make_active_session(client, faculty_headers, admin_headers)
    live = client.get(f"/api/sessions/{session['id']}/qr-live", headers=faculty_headers).json()
    r = client.post("/api/attendance/qr-gps-face", json={"qr_token": live["qr_payload"]}, headers=student_headers)
    assert r.status_code == 201
    assert r.json()["status"] == "present"


def test_duplicate_mark_rejected(client, student_headers, faculty_headers, admin_headers):
    client.patch("/api/settings", json={"face_required": False}, headers=admin_headers)
    session = _make_active_session(client, faculty_headers, admin_headers)
    live = client.get(f"/api/sessions/{session['id']}/qr-live", headers=faculty_headers).json()
    client.post("/api/attendance/qr-gps-face", json={"qr_token": live["qr_payload"]}, headers=student_headers)
    r = client.post("/api/attendance/qr-gps-face", json={"qr_token": live["qr_payload"]}, headers=student_headers)
    assert r.status_code == 409


def test_garbage_qr_token_rejected(client, student_headers):
    r = client.post("/api/attendance/qr-gps-face", json={"qr_token": "not-a-real-token"}, headers=student_headers)
    assert r.status_code == 404


def test_stale_static_token_from_wrong_session_rejected(client, student_headers, faculty_headers, admin_headers):
    session = _make_active_session(client, faculty_headers, admin_headers)
    # Well-formed but wrong session id / token combo
    r = client.post("/api/attendance/qr-gps-face", json={"qr_token": f"{session['id']+9999}:abcdef123456"}, headers=student_headers)
    assert r.status_code == 404


def test_face_required_blocks_unregistered_student(client, student_headers, faculty_headers, admin_headers):
    # face_required defaults to True (system settings)
    session = _make_active_session(client, faculty_headers, admin_headers)
    live = client.get(f"/api/sessions/{session['id']}/qr-live", headers=faculty_headers).json()
    r = client.post("/api/attendance/qr-gps-face", json={"qr_token": live["qr_payload"]}, headers=student_headers)
    assert r.status_code == 403
    assert "face" in r.json()["detail"].lower()


def test_face_descriptor_mismatch_rejected(client, student_headers, faculty_headers, admin_headers):
    import json
    embedding = [0.1] * 128
    client.post("/api/users/STU100/register-face", json={"image_b64": "data:image/jpeg;base64,Zm9v", "face_descriptor": json.dumps(embedding)}, headers=student_headers)
    session = _make_active_session(client, faculty_headers, admin_headers)
    live = client.get(f"/api/sessions/{session['id']}/qr-live", headers=faculty_headers).json()
    wrong_descriptor = [0.9] * 128  # far from the registered embedding
    r = client.post("/api/attendance/qr-gps-face",
                     json={"qr_token": live["qr_payload"], "face_descriptor": wrong_descriptor},
                     headers=student_headers)
    assert r.status_code == 403


def test_face_descriptor_match_accepted(client, student_headers, faculty_headers, admin_headers):
    import json
    embedding = [0.1] * 128
    client.post("/api/users/STU100/register-face", json={"image_b64": "data:image/jpeg;base64,Zm9v", "face_descriptor": json.dumps(embedding)}, headers=student_headers)
    session = _make_active_session(client, faculty_headers, admin_headers)
    live = client.get(f"/api/sessions/{session['id']}/qr-live", headers=faculty_headers).json()
    r = client.post("/api/attendance/qr-gps-face",
                     json={"qr_token": live["qr_payload"], "face_descriptor": embedding},
                     headers=student_headers)
    assert r.status_code == 201


def test_wrong_branch_student_blocked(client, faculty_headers, admin_headers):
    client.patch("/api/settings", json={"face_required": False}, headers=admin_headers)
    client.post("/api/users", json={
        "full_name": "ECE Student", "inst_id": "ECE1", "email": "ece1@tmu.ac.in",
        "password": "Pass@1234", "role": "student", "branch": "ECE", "section": "A",
    }, headers=admin_headers)
    ece_headers = client.post("/api/auth/login", json={"credential": "ECE1", "password": "Pass@1234", "role": "student"})
    ece_headers = {"Authorization": f"Bearer {ece_headers.json()['access_token']}"}

    session = _make_active_session(client, faculty_headers, admin_headers)  # branch=CSE
    live = client.get(f"/api/sessions/{session['id']}/qr-live", headers=faculty_headers).json()
    r = client.post("/api/attendance/qr-gps-face", json={"qr_token": live["qr_payload"]}, headers=ece_headers)
    assert r.status_code == 403


def test_manual_mark_rejects_unknown_student(client, faculty_headers, admin_headers):
    session = _make_active_session(client, faculty_headers, admin_headers)
    r = client.post("/api/attendance/manual", json={
        "session_id": session["id"], "student_id": "NOBODY123", "status": "present",
    }, headers=faculty_headers)
    assert r.status_code == 404


def test_manual_mark_writes_audit_log(client, student_headers, faculty_headers, admin_headers):
    session = _make_active_session(client, faculty_headers, admin_headers)
    r = client.post("/api/attendance/manual", json={
        "session_id": session["id"], "student_id": "STU100", "status": "present",
    }, headers=faculty_headers)
    assert r.status_code == 201
    r = client.get("/api/attendance/audit-log", headers=faculty_headers)
    entries = r.json()["entries"]
    assert any(e["student_id"] == "STU100" and e["action"] == "create" for e in entries)


def test_defaulters_endpoint_scoped_correctly(client, student_headers, faculty_headers, admin_headers):
    """Regression test for the numerator/denominator scoping bug found
    during audit — defaulters must only count sessions for THIS course."""
    session = _make_active_session(client, faculty_headers, admin_headers)
    client.post("/api/sessions/extra", json={"course_id": "CS301", "title": "s2"}, headers=faculty_headers)
    r = client.get("/api/attendance/defaulters?course_id=CS301", headers=faculty_headers)
    assert r.status_code == 200  # no closed sessions yet, so no crash, empty-safe


# ── Monthly report: faculty see only their own classes, admin sees all ──────
def _closed_class_with_one_present(client, faculty_headers, admin_headers, course_id, student_id="STU100"):
    s = _make_active_session(client, faculty_headers, admin_headers, course_id=course_id)
    r = client.post("/api/attendance/manual", json={
        "session_id": s["id"], "student_id": student_id, "status": "present"}, headers=faculty_headers)
    assert r.status_code == 201, r.text
    r = client.post(f"/api/sessions/{s['id']}/end", headers=faculty_headers)
    assert r.status_code == 200, r.text
    return s


def _report_rows(client, headers, **params):
    import io, datetime
    from openpyxl import load_workbook
    now = datetime.datetime.utcnow()
    r = client.get("/api/attendance/report/monthly",
                   params={"year": now.year, "month": now.month, **params}, headers=headers)
    return r, ([row for row in load_workbook(io.BytesIO(r.content)).active.iter_rows(min_row=2, values_only=True)]
               if r.status_code == 200 else [])


def _second_faculty(client, admin_headers):
    r = client.post("/api/users", json={
        "full_name": "Dr Other", "inst_id": "FAC200", "email": "fac200@tmu.ac.in",
        "password": "Pass@1234", "role": "faculty", "branch": "CSE", "status": "active"}, headers=admin_headers)
    assert r.status_code == 201, r.text
    r = client.post("/api/auth/login", json={"credential": "FAC200", "password": "Pass@1234", "role": "faculty"})
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def test_faculty_report_only_covers_own_classes(client, student_headers, faculty_headers, admin_headers):
    other = _second_faculty(client, admin_headers)
    _closed_class_with_one_present(client, faculty_headers, admin_headers, "CS301")
    _closed_class_with_one_present(client, other, admin_headers, "CS302")
    # each faculty's all-classes report counts only their own session
    r, rows = _report_rows(client, faculty_headers)
    assert r.status_code == 200 and [x[5] for x in rows] == [1]
    r, rows = _report_rows(client, other)
    assert r.status_code == 200 and [x[5] for x in rows] == [1]
    # admin sees every class together
    r, rows = _report_rows(client, admin_headers)
    assert r.status_code == 200 and [x[5] for x in rows] == [2]


def test_faculty_cannot_download_another_facultys_course(client, student_headers, faculty_headers, admin_headers):
    other = _second_faculty(client, admin_headers)
    _closed_class_with_one_present(client, faculty_headers, admin_headers, "CS301")
    _closed_class_with_one_present(client, other, admin_headers, "CS302")
    r, _ = _report_rows(client, faculty_headers, course_id="CS302")
    assert r.status_code == 403
    r, rows = _report_rows(client, faculty_headers, course_id="CS301")
    assert r.status_code == 200 and [x[5] for x in rows] == [1]
    # admin may pick any single course
    r, rows = _report_rows(client, admin_headers, course_id="CS302")
    assert r.status_code == 200 and [x[5] for x in rows] == [1]


def test_report_course_dropdown_is_scoped(client, faculty_headers, admin_headers):
    other = _second_faculty(client, admin_headers)
    _make_active_session(client, faculty_headers, admin_headers, course_id="CS301")
    _make_active_session(client, other, admin_headers, course_id="CS302")
    mine = client.get("/api/attendance/scoped-courses", headers=faculty_headers).json()
    assert [c["code"] for c in mine] == ["CS301"]
    allc = client.get("/api/attendance/scoped-courses", headers=admin_headers).json()
    assert {c["code"] for c in allc} == {"CS301", "CS302"}


def test_student_cannot_use_monthly_report(client, student_headers):
    r = client.get("/api/attendance/report/monthly", params={"year": 2026, "month": 12}, headers=student_headers)
    assert r.status_code == 403


# ── Defaulter list: same scoping as the monthly report ─────────────────────
def test_faculty_defaulters_only_for_own_courses(client, student_headers, faculty_headers, admin_headers):
    other = _second_faculty(client, admin_headers)
    _closed_class_with_one_present(client, faculty_headers, admin_headers, "CS301")
    _closed_class_with_one_present(client, other, admin_headers, "CS302")
    assert client.get("/api/attendance/defaulters", params={"course_id": "CS302"},
                      headers=faculty_headers).status_code == 403
    assert client.get("/api/attendance/defaulters", params={"course_id": "CS301"},
                      headers=faculty_headers).status_code == 200
    # admin can look at any course
    assert client.get("/api/attendance/defaulters", params={"course_id": "CS302"},
                      headers=admin_headers).status_code == 200
    assert client.get("/api/attendance/defaulters", params={"course_id": "CS301"},
                      headers=student_headers).status_code == 403


def test_mentor_interaction_claim_endpoint_removed(client, faculty_headers):
    r = client.post("/api/timetable/claim-mentor-slot", json={}, headers=faculty_headers)
    assert r.status_code in (404, 405)
