import smtplib
import uuid
from datetime import datetime, timezone
from unittest import mock

import pytest
from django.core import mail

from messaging.models import EmailMessage, EmailRecipient
from messaging.tasks import send_one

from .conftest import error_code
from .factories import AdminFactory, EnrollmentFactory, LectureFactory, SubjectFactory, UserFactory

pytestmark = pytest.mark.django_db


@pytest.fixture
def send(client_for, db_commit):
    def call(user, subject, key=None, **data):
        body = {"audience": "all", "title": "Hello", "body": "Text", **data}
        with db_commit():
            return client_for(user).post(
                f"subjects/{subject.slug}/messages/", body, HTTP_IDEMPOTENCY_KEY=key or str(uuid.uuid4())
            )

    return call


def test_all_reaches_each_active_student_once_and_privately(send, client_for):
    subject = SubjectFactory()
    active = {EnrollmentFactory(subject=subject).student.email for _ in range(3)}
    EnrollmentFactory(subject=subject, status="pending")
    EnrollmentFactory(subject=subject, status="removed")
    EnrollmentFactory()
    response = send(subject.teacher, subject)
    assert response.status_code == 202 and response.json()["recipients_count"] == 3
    assert sorted(m.to[0] for m in mail.outbox) == sorted(active)
    for message in mail.outbox:
        assert len(message.to) == 1 and not message.cc and not message.bcc
        others = active - set(message.to)
        assert not any(email in str(message.message()) for email in others)
        assert message.reply_to == [subject.teacher.email]
    detail = client_for(subject.teacher).get(f"messages/{response.json()['id']}/").json()
    assert detail["sent_count"] == 3 and {r["status"] for r in detail["recipients"]} == {"sent"}


def test_same_key_sends_once(send):
    subject = EnrollmentFactory().subject
    key = str(uuid.uuid4())
    first, second = send(subject.teacher, subject, key), send(subject.teacher, subject, key)
    assert first.json() == second.json()
    assert len(mail.outbox) == 1 and EmailMessage.objects.count() == 1


def test_key_is_required(client_for):
    subject = EnrollmentFactory().subject
    data = {"audience": "all", "title": "x", "body": "x"}
    assert client_for(subject.teacher).post(f"subjects/{subject.slug}/messages/", data).status_code == 400


def test_recipient_rules(send):
    subject = SubjectFactory()
    assert error_code(send(subject.teacher, subject)) == "no_recipients"
    student = EnrollmentFactory(subject=subject).student
    outsider = UserFactory()
    ids = [str(student.pk), str(outsider.pk)]
    response = send(subject.teacher, subject, audience="selected", recipient_ids=ids)
    assert error_code(response) == "invalid_recipients" and not mail.outbox
    assert error_code(send(subject.teacher, subject, audience="selected")) == "no_recipients"
    assert send(subject.teacher, subject, audience="selected", recipient_ids=ids[:1]).status_code == 202


def test_teacher_cannot_email_another_subject(send):
    assert send(SubjectFactory().teacher, EnrollmentFactory().subject).status_code == 403
    assert send(AdminFactory(), EnrollmentFactory().subject).status_code == 202


def test_lecture_time_uses_the_students_timezone(send):
    lecture = LectureFactory(starts_at=datetime(2030, 1, 15, 17, 0, tzinfo=timezone.utc))
    student = EnrollmentFactory(subject=lecture.subject).student
    student.profile.timezone = "Asia/Riyadh"
    student.profile.save()
    send(lecture.subject.teacher, lecture.subject, lecture_id=str(lecture.pk), body="<b>hi</b>")
    text, html = mail.outbox[0].body, mail.outbox[0].alternatives[0][0]
    assert "20:00 (Asia/Riyadh)" in text and "https://zoom.us/j/1" in text
    assert "&lt;b&gt;hi&lt;/b&gt;" in html and "<b>hi</b>" not in html


def test_title_line_breaks_are_removed(send):
    subject = EnrollmentFactory().subject
    assert send(subject.teacher, subject, title="Hi\r\nBcc: x@y.z").status_code == 202
    assert mail.outbox[0].subject == "Hi Bcc: x@y.z"


def test_daily_limit(send, settings):
    settings.MESSAGES_PER_DAY = 1
    subject = EnrollmentFactory().subject
    assert send(subject.teacher, subject).status_code == 202
    response = send(subject.teacher, subject)
    assert (response.status_code, error_code(response)) == (429, "daily_message_limit")


def test_failures_are_retried_then_recorded(send):
    subject = EnrollmentFactory().subject
    failing = mock.patch("messaging.tasks.build", side_effect=smtplib.SMTPServerDisconnected)
    with failing as build:
        send(subject.teacher, subject)
    recipient = EmailRecipient.objects.get()
    assert (recipient.status, recipient.error) == ("failed", "SMTPServerDisconnected")
    assert build.call_count == 4  # The first try and three retries.


def test_repeated_task_skips_sent_recipients(send):
    subject = EnrollmentFactory().subject
    send(subject.teacher, subject)
    send_one(str(EmailRecipient.objects.get().pk))
    assert len(mail.outbox) == 1


def test_history_is_limited_to_own_messages(send, client_for):
    one, two = EnrollmentFactory().subject, EnrollmentFactory().subject
    message = send(one.teacher, one).json()["id"]
    assert client_for(one.teacher).get("messages/").json()["count"] == 1
    assert client_for(two.teacher).get("messages/").json()["count"] == 0
    assert client_for(two.teacher).get(f"messages/{message}/").status_code == 404
    assert client_for(AdminFactory()).get("messages/").json()["count"] == 1
    assert client_for(UserFactory()).get("messages/").status_code == 403
