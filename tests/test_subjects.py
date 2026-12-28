from datetime import timedelta

import pytest
from django.utils import timezone

from accounts.models import UserStatus
from audit.models import AuditLog
from common.exceptions import ApiError
from enrollments import services as enrollments
from enrollments.models import Enrollment, EnrollmentStatus
from subjects.models import Subject
from subjects.services import assign_teacher

from .conftest import error_code, run_together
from .factories import (
    AdminFactory,
    CategoryFactory,
    EnrollmentFactory,
    LectureFactory,
    SubjectFactory,
    TeacherFactory,
    UserFactory,
)

pytestmark = pytest.mark.django_db


def later(hours):
    return (timezone.now() + timedelta(hours=hours)).isoformat()


# --- Teachers ---


def test_teacher_cannot_have_two_subjects(client_for):
    admin = client_for(AdminFactory())
    taken, free = SubjectFactory(), SubjectFactory(teacher=None)
    response = admin.put(f"subjects/{free.slug}/teacher/", {"teacher_id": str(taken.teacher_id)})
    assert (response.status_code, error_code(response)) == (409, "teacher_already_assigned")
    pending = TeacherFactory(status=UserStatus.PENDING_APPROVAL)
    assert admin.put(f"subjects/{free.slug}/teacher/", {"teacher_id": str(pending.pk)}).status_code == 400


@pytest.mark.django_db(transaction=True)
def test_teacher_cannot_get_two_subjects_at_the_same_moment():
    admin, teacher = AdminFactory(), TeacherFactory()
    one, two = SubjectFactory(teacher=None), SubjectFactory(teacher=None)
    results = run_together(
        lambda: assign_teacher(admin, one, teacher.pk), lambda: assign_teacher(admin, two, teacher.pk)
    )
    assert [r.code for r in results if isinstance(r, ApiError)] == ["teacher_already_assigned"]
    assert Subject.objects.filter(teacher=teacher).count() == 1


def test_replaced_teacher_loses_access(client_for):
    subject, new = SubjectFactory(), TeacherFactory()
    old = client_for(subject.teacher)
    assert old.get(f"subjects/{subject.slug}/files/").status_code == 200
    client_for(AdminFactory()).put(f"subjects/{subject.slug}/teacher/", {"teacher_id": str(new.pk)})
    assert old.get(f"subjects/{subject.slug}/files/").status_code == 403
    assert client_for(new).get(f"subjects/{subject.slug}/files/").status_code == 200


def test_teacher_can_edit_only_two_fields_of_own_subject(client_for):
    subject, other = SubjectFactory(), SubjectFactory()
    client = client_for(subject.teacher)
    assert client.patch(f"subjects/{subject.slug}/", {"description": "Better"}).status_code == 200
    assert client.patch(f"subjects/{subject.slug}/", {"price": "1.00"}).status_code == 403
    assert client.patch(f"subjects/{subject.slug}/", {"description": "x", "title": "x"}).status_code == 403
    assert client.patch(f"subjects/{other.slug}/", {"description": "x"}).status_code == 403
    subject.refresh_from_db()
    assert subject.price == 100 and subject.description == "Better"


def test_teacher_cannot_touch_another_subject(client_for):
    subject, lecture = SubjectFactory(), LectureFactory()
    client, slug = client_for(subject.teacher), lecture.subject.slug
    new = {"title": "x", "starts_at": later(5), "duration_minutes": 30}
    assert client.post(f"subjects/{slug}/lectures/", new).status_code == 403
    assert client.patch(f"lectures/{lecture.pk}/", {"title": "x"}).status_code == 403
    assert client.delete(f"lectures/{lecture.pk}/").status_code == 403
    assert client.post(f"lectures/{lecture.pk}/cancel/").status_code == 403
    assert client.get(f"lectures/{lecture.pk}/").status_code == 403
    assert client.get(f"subjects/{slug}/students/").status_code == 403


# --- Life cycle ---


def test_subject_life_cycle(client_for, anon):
    admin = client_for(AdminFactory())
    data = {"title": "القانون التجاري", "code": "LAW-1", "price": "250.00"}
    response = admin.post("subjects/", data)
    assert response.status_code == 201, response.json()
    slug = response.json()["slug"]
    assert slug == "القانون-التجاري"
    assert anon.get(f"subjects/{slug}/").status_code == 404  # Drafts are hidden.
    response = admin.post(f"subjects/{slug}/publish/")
    assert set(response.json()["error"]["fields"]) == {
        "short_description", "description", "learning_outcomes", "teacher",
    }  # fmt: skip
    admin.patch(
        f"subjects/{slug}/", {"short_description": "s", "description": "d", "learning_outcomes": ["o"]}
    )
    admin.put(f"subjects/{slug}/teacher/", {"teacher_id": str(TeacherFactory().pk)})
    assert admin.post(f"subjects/{slug}/publish/").json()["status"] == "published"
    assert anon.get(f"subjects/{slug}/").status_code == 200
    renamed = admin.patch(f"subjects/{slug}/", {"title": "New title"}).json()
    assert renamed["slug"] == slug
    assert admin.patch(f"subjects/{slug}/", {"description": ""}).status_code == 400
    assert error_code(admin.delete(f"subjects/{slug}/")) == "subject_not_deletable"
    assert admin.post(f"subjects/{slug}/archive/").json()["status"] == "archived"
    assert anon.get(f"subjects/{slug}/").status_code == 404
    actions = set(AuditLog.objects.values_list("action", flat=True))
    assert {"subject.created", "subject.published", "subject.archived", "subject.teacher_assigned"} <= actions


def test_only_empty_drafts_can_be_deleted(client_for):
    admin = client_for(AdminFactory())
    draft = SubjectFactory(status="draft")
    enrollment = EnrollmentFactory(subject=draft)
    assert admin.delete(f"subjects/{draft.slug}/").status_code == 409
    enrollment.delete()
    assert admin.delete(f"subjects/{draft.slug}/").status_code == 204


@pytest.mark.parametrize(
    "changes", [{"is_free": True, "price": "5.00"}, {"is_free": False, "price": "0"}, {"is_free": False}]
)
def test_price_rule(client_for, changes):
    response = client_for(AdminFactory()).post("subjects/", {"title": "T", "code": "C", **changes})
    assert "price" in response.json()["error"]["fields"]


def test_draft_visibility(client_for):
    draft = SubjectFactory(status="draft")
    assert client_for(draft.teacher).get(f"subjects/{draft.slug}/").status_code == 200
    assert client_for(TeacherFactory()).get(f"subjects/{draft.slug}/").status_code == 404
    assert client_for(UserFactory()).get(f"subjects/{draft.slug}/").status_code == 404


# --- Content access ---


def access(client, subject):
    lecture = subject.lectures.first()
    listed = client.get(f"subjects/{subject.slug}/lectures/").json()["results"][0]
    detail = client.get(f"lectures/{lecture.pk}/").status_code
    files = client.get(f"subjects/{subject.slug}/files/").status_code
    return listed["meeting_url"], detail, files


def test_paid_content_needs_an_active_enrollment(client_for, anon):
    subject = LectureFactory(description="secret").subject
    student = UserFactory()
    client, admin = client_for(student), client_for(AdminFactory())
    assert access(anon, subject) == (None, 401, 401)
    assert "secret" not in anon.get(f"subjects/{subject.slug}/lectures/").content.decode()
    assert access(client, subject) == (None, 403, 403)

    assert client.post(f"subjects/{subject.slug}/subscribe/").json()["status"] == "pending"
    assert access(client, subject) == (None, 403, 403)
    assert error_code(client.post(f"subjects/{subject.slug}/subscribe/")) == "already_enrolled"

    enrollment = Enrollment.objects.get()
    assert admin.post(f"enrollments/{enrollment.pk}/approve/", {"note": "REF-1"}).status_code == 200
    assert access(client, subject) == ("https://zoom.us/j/1", 200, 200)

    assert admin.delete(f"subjects/{subject.slug}/students/{student.pk}/").status_code == 204
    assert access(client, subject) == (None, 403, 403)


def test_free_subject_is_open_to_signed_in_students(client_for, anon):
    subject = LectureFactory(subject=SubjectFactory(is_free=True)).subject
    assert access(client_for(UserFactory()), subject)[1:] == (200, 200)
    assert access(anon, subject) == (None, 401, 401)


def test_archived_subject_is_closed_to_students(client_for):
    enrollment = EnrollmentFactory(subject=SubjectFactory(status="archived"))
    client = client_for(enrollment.student)
    assert client.get(f"subjects/{enrollment.subject.slug}/").status_code == 404
    assert client.post(f"subjects/{enrollment.subject.slug}/subscribe/").status_code == 404
    assert client.get("me/subjects/").json()["count"] == 0


def test_public_details_do_not_leak(anon):
    lecture = LectureFactory()
    EnrollmentFactory(subject=lecture.subject, student=UserFactory(full_name="Hidden Student"))
    text = anon.get(f"subjects/{lecture.subject.slug}/").content.decode()
    text += anon.get(f"subjects/{lecture.subject.slug}/lectures/").content.decode()
    for secret in ("Hidden Student", "zoom.us", lecture.subject.teacher.email):
        assert secret not in text
    assert '"students_count":1' in text


# --- Enrollment ---


def test_free_subscription_and_rejoining(client_for):
    subject, student = SubjectFactory(is_free=True), UserFactory()
    client, admin = client_for(student), client_for(AdminFactory())

    def subscribe():
        return client.post(f"subjects/{subject.slug}/subscribe/").json()["status"]

    def leave():
        return client.post(f"subjects/{subject.slug}/leave/").status_code

    assert subscribe() == "active"
    assert leave() == 204
    assert leave() == 409
    assert subscribe() == "active"
    admin.delete(f"subjects/{subject.slug}/students/{student.pk}/")
    assert subscribe() == "pending"
    # Withdrawing the request must not be a way around the removal.
    assert leave() == 204
    assert subscribe() == "pending"
    assert Enrollment.objects.count() == 1


@pytest.mark.django_db(transaction=True)
def test_simultaneous_approvals_cannot_exceed_capacity():
    admin, subject = AdminFactory(), SubjectFactory(capacity=1)
    requests = [EnrollmentFactory(subject=subject, status="pending") for _ in range(2)]
    results = run_together(*[lambda e=e: enrollments.approve(admin, e.pk) for e in requests])
    assert [r.code for r in results if isinstance(r, ApiError)] == ["subject_full"]
    assert subject.enrollments.filter(status=EnrollmentStatus.ACTIVE).count() == 1


def test_adding_students_is_all_or_nothing(client_for):
    admin, subject = client_for(AdminFactory()), SubjectFactory(capacity=2)
    students = [str(UserFactory().pk) for _ in range(3)]
    url = f"subjects/{subject.slug}/students/"
    assert error_code(admin.post(url, {"student_ids": students})) == "subject_full"
    assert admin.post(url, {"student_ids": [students[0], str(TeacherFactory().pk)]}).status_code == 400
    assert Enrollment.objects.count() == 0
    assert admin.post(url, {"student_ids": students[:2]}).status_code == 201
    assert error_code(admin.post(url, {"student_ids": students[:1]})) == "already_enrolled"


def test_making_a_subject_free_activates_waiting_students(client_for):
    subject = SubjectFactory(capacity=1)
    first = EnrollmentFactory(subject=subject, status="pending")
    second = EnrollmentFactory(subject=subject, status="pending")
    assert client_for(AdminFactory()).patch(f"subjects/{subject.slug}/", {"is_free": True}).status_code == 200
    first.refresh_from_db()
    second.refresh_from_db()
    assert (first.status, second.status) == ("active", "pending")  # Oldest first, within capacity.


def test_enrollment_permissions(client_for):
    enrollment = EnrollmentFactory(status="pending")
    slug = enrollment.subject.slug
    teacher = client_for(enrollment.subject.teacher)
    assert teacher.post(f"enrollments/{enrollment.pk}/approve/").status_code == 403
    assert teacher.post(f"subjects/{slug}/students/", {"student_ids": []}).status_code == 403
    assert teacher.post(f"subjects/{slug}/subscribe/").status_code == 403
    assert client_for(enrollment.student).get(f"subjects/{slug}/students/").status_code == 403


# --- Lectures ---


def test_lecture_rules(client_for):
    subject = SubjectFactory()
    client = client_for(subject.teacher)
    url = f"subjects/{subject.slug}/lectures/"
    base = {"title": "One", "starts_at": later(10), "duration_minutes": 60, "meeting_url": "https://zoom.us/j/9"}
    created = client.post(url, base)
    assert created.status_code == 201
    assert created.json()["lecturer_name"] == subject.teacher.full_name
    assert created.json()["time_state"] == "upcoming"
    assert error_code(client.post(url, {**base, "starts_at": later(10.5)})) == "lecture_overlap"
    assert client.post(url, {**base, "starts_at": later(-1)}).status_code == 400
    assert client.post(url, {**base, "starts_at": later(20), "meeting_url": "http://x.com"}).status_code == 400
    assert client.post(url, {**base, "starts_at": later(20), "duration_minutes": 601}).status_code == 400
    assert client.post(f"lectures/{created.json()['id']}/cancel/").json()["status"] == "cancelled"
    assert client.post(url, {**base, "starts_at": later(10.5)}).status_code == 201  # Cancelled ones do not clash.


def test_past_lecture_can_be_renamed_but_not_moved_back(client_for):
    lecture = LectureFactory(starts_at=timezone.now() - timedelta(days=1))
    client = client_for(lecture.subject.teacher)
    assert client.patch(f"lectures/{lecture.pk}/", {"title": "Fixed"}).json()["time_state"] == "past"
    assert client.patch(f"lectures/{lecture.pk}/", {"starts_at": later(-5)}).status_code == 400


def test_categories(client_for, anon):
    category = CategoryFactory()
    admin = client_for(AdminFactory())
    assert anon.get("categories/").json()[0]["name"] == category.name
    assert anon.post("categories/", {"name": "x"}).status_code == 401
    assert client_for(UserFactory()).post("categories/", {"name": "x"}).status_code == 403
    assert admin.post("categories/", {"name": "قانون"}).json()["slug"] == "قانون"
    subject = SubjectFactory(category=category)
    assert admin.delete(f"categories/{category.pk}/").status_code == 204
    subject.refresh_from_db()
    assert subject.category is None
