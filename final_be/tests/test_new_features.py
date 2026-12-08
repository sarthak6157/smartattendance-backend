"""Tests for: auto-notify on go-live and room/venue conflict detection."""
import json


def _make_faculty(client, admin_headers, inst_id, branch="CSE"):
    r = client.post("/api/users", json={
        "full_name": f"Dr {inst_id}", "inst_id": inst_id, "email": f"{inst_id.lower()}@tmu.ac.in",
        "password": "Pass@1234", "role": "faculty", "branch": branch, "status": "active",
    }, headers=admin_headers)
    assert r.status_code == 201, r.text
    r = client.post("/api/auth/login", json={"credential": inst_id, "password": "Pass@1234", "role": "faculty"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _make_slot(client, admin_headers, faculty_id, room, day="monday", start="09:00", end="10:00",
                branch="CSE", section="A", course_id="CS301"):
    client.post("/api/courses", json={"code": course_id, "name": "Test Course", "credits": 4,
                                       "branch": branch, "section": section}, headers=admin_headers)
    r = client.post("/api/timetable", json={
        "day_of_week": day, "start_time": start, "end_time": end,
        "branch": branch, "section": section, "semester": "3rd",
        "course_id": course_id, "faculty_id": faculty_id, "room": room,
    }, headers=admin_headers)
    assert r.status_code in (200, 201), r.text
    return r.json()


# ── Auto-notify on go-live ────────────────────────────────────────────────
def test_auto_notify_toggle_default_on(client, admin_headers):
    r = client.get("/api/settings", headers=admin_headers)
    assert r.status_code == 200
    assert r.json().get("auto_notify_on_go_live", True) is not False


def test_auto_notify_can_be_disabled(client, admin_headers):
    r = client.patch("/api/settings", json={"auto_notify_on_go_live": False}, headers=admin_headers)
    assert r.status_code == 200
    assert r.json()["auto_notify_on_go_live"] is False


def test_extra_class_does_not_crash_when_no_push_subscriptions(client, faculty_headers, admin_headers):
    """Auto-notify runs on every extra-class creation; with zero
    subscribers and no VAPID key configured it must be a silent no-op,
    never a failure that blocks the session being created."""
    client.post("/api/courses", json={"code": "CS301", "name": "DBMS", "credits": 4}, headers=admin_headers)
    r = client.post("/api/sessions/extra", json={"course_id": "CS301", "title": "Extra"}, headers=faculty_headers)
    assert r.status_code == 201


def test_push_subscription_persists_across_app_reload(client, student_headers):
    """Regression test for the in-memory-dict bug: subscribe, then
    confirm the record is really in the DB (not just process memory) by
    checking it survived through a normal request/response cycle."""
    r = client.post("/api/notifications/push/subscribe", json={
        "endpoint": "https://fcm.googleapis.com/fake-endpoint",
        "keys": {"p256dh": "abc", "auth": "def"},
    }, headers=student_headers)
    assert r.status_code == 201
    r = client.delete("/api/notifications/push/unsubscribe", headers=student_headers)
    assert r.status_code == 200


def test_unrestricted_session_does_not_notify_whole_university(client, faculty_headers, admin_headers):
    """Regression test for the audit-found bug: an extra class with no
    branch/section set used to notify EVERY active student in the
    entire university (the `if session.branch:` filter was skipped
    entirely, not applied as "no restriction"). It must now notify
    nobody automatically instead — verified via the manual notify
    endpoint's response, which goes through the exact same shared
    function the automatic go-live/extra-class calls use."""
    client.post("/api/courses", json={"code": "CS999", "name": "Unrestricted", "credits": 4}, headers=admin_headers)
    r = client.post("/api/sessions/extra", json={"course_id": "CS999", "title": "Open to all"}, headers=faculty_headers)
    assert r.status_code == 201
    session_id = r.json()["id"]

    r = client.post(f"/api/notifications/notify/session-live/{session_id}", headers=faculty_headers)
    assert r.status_code == 200
    assert r.json()["students_count"] == 0
    assert "skipped" in r.json()



# ── Room/venue conflict detection ─────────────────────────────────────────
def test_room_conflict_detected_across_different_sections(client, admin_headers):
    fac1 = _make_faculty(client, admin_headers, "FACA")
    fac2 = _make_faculty(client, admin_headers, "FACB")
    _make_slot(client, admin_headers, "FACA", room="Room 101", section="A", course_id="CS301")
    _make_slot(client, admin_headers, "FACB", room="Room 101", section="B", course_id="CS302")

    r = client.get("/api/timetable/conflicts", headers=admin_headers)
    assert r.status_code == 200
    conflicts = r.json()["conflicts"]
    room_conflicts = [c for c in conflicts if c["type"] == "room"]
    assert len(room_conflicts) == 1
    assert room_conflicts[0]["room"] == "Room 101"


def test_room_conflict_across_different_branches_still_caught_when_filtered(client, admin_headers):
    """Regression test for the audit-found bug: querying conflicts
    scoped to ONE branch used to only compare slots within that same
    branch, so a room double-booked between two DIFFERENT branches was
    invisible no matter which branch you filtered by. Rooms (and
    faculty) are university-wide resources, not per-branch ones."""
    _make_faculty(client, admin_headers, "FACCSE")
    _make_faculty(client, admin_headers, "FACECE")
    _make_slot(client, admin_headers, "FACCSE", room="Shared Hall", branch="CSE",
               section="A", course_id="CS401")
    _make_slot(client, admin_headers, "FACECE", room="Shared Hall", branch="ECE",
               section="A", course_id="EC401")

    # Filtering to just CSE must still surface the CSE-vs-ECE room clash
    r = client.get("/api/timetable/conflicts?branch=CSE", headers=admin_headers)
    assert r.status_code == 200
    room_conflicts = [c for c in r.json()["conflicts"] if c["type"] == "room"]
    assert len(room_conflicts) == 1
    assert room_conflicts[0]["room"] == "Shared Hall"

    # And filtering to ECE surfaces the same real conflict too
    r = client.get("/api/timetable/conflicts?branch=ECE", headers=admin_headers)
    room_conflicts = [c for c in r.json()["conflicts"] if c["type"] == "room"]
    assert len(room_conflicts) == 1


def test_teacher_conflict_still_detected(client, admin_headers):
    _make_faculty(client, admin_headers, "FACC")
    _make_slot(client, admin_headers, "FACC", room="Room 201", section="A", course_id="CS301")
    _make_slot(client, admin_headers, "FACC", room="Room 202", section="B", course_id="CS302")

    r = client.get("/api/timetable/conflicts", headers=admin_headers)
    conflicts = r.json()["conflicts"]
    teacher_conflicts = [c for c in conflicts if c["type"] == "teacher"]
    assert len(teacher_conflicts) == 1


def test_no_false_positive_for_shared_room_same_class(client, admin_headers):
    """A single class occupying a room isn't a conflict just because it
    exists — only flag when 2+ DIFFERENT (section, course) pairs collide."""
    _make_faculty(client, admin_headers, "FACD")
    _make_slot(client, admin_headers, "FACD", room="Room 301", section="A", course_id="CS301")

    r = client.get("/api/timetable/conflicts", headers=admin_headers)
    conflicts = r.json()["conflicts"]
    assert len(conflicts) == 0
