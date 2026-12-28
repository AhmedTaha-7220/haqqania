from datetime import timedelta

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from audit.models import AuditLog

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


def titles(response):
    return [item["title"] for item in response.json()["results"]]


def test_search_filters_ordering_and_pages_combine(anon):
    for number in range(5):
        SubjectFactory(title=f"Math {number}", level="beginner", is_free=True)
    SubjectFactory(title="Math hard", level="advanced", is_free=True)
    SubjectFactory(title="Math paid", level="beginner")
    SubjectFactory(title="Physics", level="beginner", is_free=True)
    query = "subjects/?search=MATH&level=beginner,intermediate&is_free=true&ordering=-title&page_size=2"
    first, last = anon.get(f"{query}&page=1"), anon.get(f"{query}&page=3")
    assert {k: first.json()[k] for k in ("count", "page", "page_size", "total_pages")} == {
        "count": 5, "page": 1, "page_size": 2, "total_pages": 3,
    }  # fmt: skip
    assert titles(first) == ["Math 4", "Math 3"] and titles(last) == ["Math 0"]


def test_arabic_partial_search(anon):
    SubjectFactory(title="القانون التجاري والشركات")
    SubjectFactory(title="الاقتصاد الكلي", teacher=TeacherFactory(full_name="سارة العتيبي"))
    assert titles(anon.get("subjects/?search=تجار")) == ["القانون التجاري والشركات"]
    assert titles(anon.get("subjects/?search=العتيبي")) == ["الاقتصاد الكلي"]


@pytest.mark.parametrize(
    "query",
    ["level=expert", "is_free=maybe", "ordering=password", "group_by=teacher", "price_min=abc",
     "start_after=yesterday", "teacher=1", "group_by=status", "group_by=level&group_size=-1"],
)  # fmt: skip
def test_bad_parameters_are_rejected(anon, query):
    assert anon.get(f"subjects/?{query}").status_code == 400


def test_unknown_and_admin_only_parameters_are_ignored(anon, client_for):
    SubjectFactory()
    SubjectFactory(status="draft", teacher=None)
    assert anon.get("subjects/?colour=red&status=draft").json()["count"] == 1
    admin = client_for(AdminFactory())
    assert admin.get("subjects/").json()["count"] == 2
    assert admin.get("subjects/?status=draft&has_teacher=false").json()["count"] == 1
    assert admin.get("subjects/?has_teacher=true").json()["count"] == 1


def test_group_counts_match_filtered_lists(anon):
    law = CategoryFactory(name="Law")
    for index in range(7):
        SubjectFactory(title=f"A{index}", category=law)
    SubjectFactory(title="A-none")
    SubjectFactory(title="Other", category=law)
    body = anon.get("subjects/?search=A&group_by=category&group_size=3&ordering=title").json()
    assert body["group_by"] == "category" and body["count"] == 2
    assert [(g["key"], g["label"], g["count"]) for g in body["groups"]] == [("law", "Law", 7), (None, None, 1)]
    assert [s["title"] for s in body["groups"][0]["results"]] == ["A0", "A1", "A2"]
    for group in body["groups"]:
        same = anon.get(f"subjects/?search=A&category={group['key'] or 'none'}").json()
        assert same["count"] == group["count"]


def test_every_group_by_works(client_for):
    admin = client_for(AdminFactory())
    lecture = LectureFactory()
    EnrollmentFactory(subject=lecture.subject)
    slug = lecture.subject.slug
    urls = {
        "subjects/": ["category", "level", "language", "is_free", "status"],
        "users/": ["role", "status", "country"],
        f"subjects/{slug}/students/": ["status"],
        f"subjects/{slug}/lectures/": ["subject", "month", "status"],
        f"subjects/{slug}/files/": ["file_type", "kind", "lecture"],
        "enrollments/": ["status", "subject"],
        "messages/": ["subject", "month"],
    }
    for url, names in urls.items():
        for name in names:
            response = admin.get(f"{url}?group_by={name}")
            assert response.status_code == 200, (url, name, response.json())
            assert "groups" in response.json()


def test_month_group_uses_the_viewers_timezone(client_for):
    from datetime import datetime, timezone as tz

    lecture = LectureFactory(starts_at=datetime(2030, 1, 31, 23, 0, tzinfo=tz.utc))
    teacher = lecture.subject.teacher
    client = client_for(teacher)
    assert client.get("me/lectures/?group_by=month").json()["groups"][0]["key"] == "2030-01"
    teacher.profile.timezone = "Africa/Cairo"
    teacher.profile.save()
    assert client.get("me/lectures/?group_by=month").json()["groups"][0]["key"] == "2030-02"


def test_lecture_time_state_filter(client_for):
    subject, now = SubjectFactory(), timezone.now()
    LectureFactory(subject=subject, title="past", starts_at=now - timedelta(hours=5))
    LectureFactory(subject=subject, title="live", starts_at=now - timedelta(minutes=10))
    LectureFactory(subject=subject, title="next", starts_at=now + timedelta(hours=5))
    client = client_for(subject.teacher)
    for state, title in (("past", "past"), ("live", "live"), ("upcoming", "next")):
        response = client.get(f"me/lectures/?time_state={state}")
        assert titles(response) == [title] and response.json()["results"][0]["time_state"] == state


def test_teacher_sees_only_own_active_students(client_for):
    subject = SubjectFactory()
    mine = EnrollmentFactory(subject=subject).student
    waiting = EnrollmentFactory(subject=subject, status="pending").student
    stranger = EnrollmentFactory().student
    client = client_for(subject.teacher)
    url = f"subjects/{subject.slug}/students/"
    for query in ("", "?status=pending", f"?search={stranger.email}&subject=x", f"?search={waiting.email}"):
        emails = {row["student"]["email"] for row in client.get(url + query).json()["results"]}
        assert emails <= {mine.email}
    assert client.get(f"{url}?group_by=status").status_code == 400
    assert client.get(f"users/{mine.pk}/").status_code == 200
    for hidden in (waiting, stranger):
        assert client.get(f"users/{hidden.pk}/").status_code == 404
    admin = client_for(AdminFactory())
    assert admin.get(f"{url}?status=pending").json()["count"] == 1


def test_user_filters(client_for):
    admin = client_for(AdminFactory())
    enrollment = EnrollmentFactory()
    student = enrollment.student
    student.profile.date_of_birth = timezone.localdate().replace(month=1, day=1, year=2000)
    student.profile.country = "Egypt"
    student.profile.save()
    age = student.profile.age
    assert admin.get(f"users/?subject={enrollment.subject.pk}").json()["count"] == 2
    assert admin.get(f"users/?age_min={age}&age_max={age}").json()["count"] == 1
    assert admin.get(f"users/?age_min={age + 1}").json()["count"] == 0
    assert admin.get("users/?country=Egypt&role=student").json()["count"] == 1
    assert admin.get("users/?role=teacher&ordering=full_name").json()["count"] == 1


@pytest.mark.parametrize(
    "url", ["subjects/", "subjects/?group_by=level", "users/", "enrollments/", "audit-log/", "messages/"]
)
def test_query_count_does_not_grow(client_for, url):
    client = client_for(AdminFactory())

    def add():
        enrollment = EnrollmentFactory(subject=SubjectFactory(category=CategoryFactory()))
        AuditLog.objects.create(action="x", target_type="user", target_id=enrollment.student_id)

    def count():
        with CaptureQueriesContext(connection, ) as queries:
            assert client.get(url).status_code == 200
        return len(queries)

    add()
    before = count()
    for _ in range(4):
        add()
    assert count() == before


def test_dashboards(client_for):
    lecture = LectureFactory()
    enrollment = EnrollmentFactory(subject=lecture.subject)
    admin = client_for(AdminFactory()).get("me/dashboard/").json()
    assert admin["users_by_role"] == {"admin": 1, "teacher": 1, "student": 1}
    assert admin["students_by_subject"][0]["count"] == 1
    assert len(admin["new_enrollments_by_day"]) == 7 and admin["new_enrollments_by_day"][-1]["count"] == 1
    teacher = client_for(lecture.subject.teacher).get("me/dashboard/").json()
    assert teacher["students_count"] == 1 and teacher["upcoming_lectures"]["count"] == 1
    student = client_for(enrollment.student).get("me/dashboard/").json()
    assert len(student["active_subjects"]) == 1
    assert student["upcoming_lectures"]["results"][0]["meeting_url"]
    assert client_for(TeacherFactory()).get("me/dashboard/").json()["subject"] is None


def test_my_subjects(client_for):
    student = UserFactory()
    active = EnrollmentFactory(student=student, subject=LectureFactory().subject).subject
    EnrollmentFactory(student=student, status="pending")
    EnrollmentFactory(student=student, status="cancelled")
    body = client_for(student).get("me/subjects/").json()
    assert body["count"] == 2
    row = next(s for s in body["results"] if s["slug"] == active.slug)
    assert row["viewer"] == {"enrollment_status": "active", "can_view_content": True, "can_manage": False}
    assert row["upcoming_lectures_count"] == 1 and row["students_count"] == 1
    assert [s["id"] for s in client_for(student).get("me/").json()["subjects"]] == [str(active.pk)]
