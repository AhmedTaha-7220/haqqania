from datetime import timedelta

import pytest
from django.core import mail
from django.utils import timezone
from rest_framework_simplejwt.tokens import AccessToken

from accounts import services
from accounts.models import OtpCode, Role, User, UserStatus
from common.exceptions import ApiError
from common.tasks import daily_cleanup
from enrollments.models import Enrollment
from messaging.models import EmailRecipient

from .conftest import error_code, last_code, run_together
from .factories import PASSWORD, AdminFactory, EnrollmentFactory, SubjectFactory, TeacherFactory, UserFactory

pytestmark = pytest.mark.django_db
NEW = {"full_name": "Sara", "email": "Sara@Example.com", "password": PASSWORD, "role": "student"}


def sign_up(anon, db_commit, **changes):
    with db_commit():
        return anon.post("auth/register/", {**NEW, **changes})


def allow_new_code():
    from django.core.cache import cache

    cache.clear()


def login(client, email, password=PASSWORD):
    return client.post("auth/login/", {"email": email, "password": password})


# --- Sign up and verification ---


def test_public_sign_up_rejects_admin(anon, db_commit):
    response = sign_up(anon, db_commit, role="admin")
    assert response.status_code == 400
    assert "role" in response.json()["error"]["fields"]
    assert not User.objects.exists()


def test_student_signs_up_and_is_signed_in_after_otp(anon, db_commit):
    assert sign_up(anon, db_commit).status_code == 202
    user = User.objects.get()
    assert (user.email, user.status) == ("sara@example.com", UserStatus.PENDING_VERIFICATION)
    assert error_code(login(anon, "sara@example.com")) == "email_not_verified"
    response = anon.post("auth/verify-email/", {"email": "SARA@example.com", "code": last_code()})
    assert response.status_code == 200
    assert response.json()["user"]["status"] == "active"
    cookie = response.cookies["refresh_token"]
    assert cookie["httponly"] and cookie["samesite"] == "Lax" and cookie["path"] == "/api/v1/auth/"
    assert "refresh" not in response.json()


def test_existing_email_gives_the_same_answer(anon, db_commit):
    new = sign_up(anon, db_commit)
    UserFactory(email="taken@test.com", full_name="Owner")
    taken = sign_up(anon, db_commit, email="TAKEN@test.com", full_name="Attacker")
    assert (new.status_code, new.json()) == (taken.status_code, taken.json())
    assert User.objects.get(email="taken@test.com").full_name == "Owner"
    assert mail.outbox[-1].to == ["taken@test.com"]
    assert "محاولة تسجيل" in mail.outbox[-1].subject


def test_unverified_sign_up_is_replaced(anon, db_commit):
    sign_up(anon, db_commit)
    old = last_code()
    assert sign_up(anon, db_commit).status_code == 429  # 60 seconds between codes.
    allow_new_code()
    sign_up(anon, db_commit, full_name="Sara New")
    assert User.objects.get().full_name == "Sara New"
    if old != last_code():
        response = anon.post("auth/verify-email/", {"email": NEW["email"], "code": old})
        assert error_code(response) == "otp_invalid"
    assert anon.post("auth/verify-email/", {"email": NEW["email"], "code": last_code()}).status_code == 200


def test_teacher_needs_approval(anon, db_commit, client_for):
    admin = AdminFactory()
    sign_up(anon, db_commit, role="teacher")
    with db_commit():
        response = anon.post("auth/verify-email/", {"email": NEW["email"], "code": last_code()})
    assert response.json() == {"status": "pending_approval"}
    assert "refresh_token" not in response.cookies
    assert mail.outbox[-1].to == [admin.email]
    assert error_code(login(anon, NEW["email"])) == "account_pending_approval"

    subject = SubjectFactory(teacher=None)
    teacher = User.objects.get(role=Role.TEACHER)
    with db_commit():
        response = client_for(admin).post(f"users/{teacher.pk}/approve/", {"subject_id": str(subject.pk)})
    assert response.status_code == 200
    subject.refresh_from_db()
    assert subject.teacher == teacher
    assert login(anon, NEW["email"]).status_code == 200


def test_weak_password_is_rejected(anon, db_commit):
    response = sign_up(anon, db_commit, password="12345678")
    assert response.status_code == 400
    assert "password" in response.json()["error"]["fields"]


def test_validation_messages_follow_the_requested_language(anon):
    response = anon.post("auth/register/", {}, HTTP_ACCEPT_LANGUAGE="ar")
    assert response.json()["error"]["fields"]["email"] == ["هذا الحقل مطلوب."]


# --- Codes ---


def test_code_fails_when_expired(anon, db_commit):
    sign_up(anon, db_commit)
    OtpCode.objects.update(expires_at=timezone.now() - timedelta(seconds=1))
    response = anon.post("auth/verify-email/", {"email": NEW["email"], "code": last_code()})
    assert error_code(response) == "otp_expired"


def test_code_fails_when_reused(anon, db_commit):
    sign_up(anon, db_commit)
    data = {"email": NEW["email"], "code": last_code()}
    assert anon.post("auth/verify-email/", data).status_code == 200
    assert error_code(anon.post("auth/verify-email/", data)) == "otp_invalid"


def test_code_fails_after_five_wrong_attempts(anon, db_commit):
    sign_up(anon, db_commit)
    code = last_code()
    wrong = "000000" if code != "000000" else "111111"
    for _ in range(5):
        response = anon.post("auth/verify-email/", {"email": NEW["email"], "code": wrong})
        assert error_code(response) == "otp_invalid"
    response = anon.post("auth/verify-email/", {"email": NEW["email"], "code": code})
    assert error_code(response) == "otp_attempts_exceeded"


def test_unknown_email_behaves_like_a_known_one(anon):
    codes = [
        error_code(anon.post("auth/verify-email/", {"email": "nobody@test.com", "code": "123456"}))
        for _ in range(6)
    ]
    assert codes == ["otp_invalid"] * 5 + ["otp_attempts_exceeded"]


def test_plain_code_is_never_stored(anon, db_commit):
    sign_up(anon, db_commit)
    assert last_code() not in OtpCode.objects.get().code_hash


def test_code_requests_are_limited_the_same_for_unknown_emails(anon):
    UserFactory(email="known@test.com")
    for email in ("known@test.com", "unknown@test.com"):
        assert anon.post("auth/password/forgot/", {"email": email}).status_code == 202
        response = anon.post("auth/password/forgot/", {"email": email})
        assert response.status_code == 429 and int(response["Retry-After"]) <= 60


# --- Sign in and sessions ---


def test_login_checks_password_before_revealing_status(anon):
    UserFactory(email="s@test.com", status=UserStatus.SUSPENDED)
    assert error_code(login(anon, "s@test.com", "wrong")) == "invalid_credentials"
    assert error_code(login(anon, "s@test.com")) == "account_suspended"
    assert error_code(login(anon, "nobody@test.com")) == "invalid_credentials"


def test_failed_logins_are_limited(anon):
    UserFactory(email="s@test.com")
    for _ in range(5):
        assert login(anon, "s@test.com", "wrong").status_code == 401
    response = login(anon, "s@test.com")
    assert response.status_code == 429 and response["Retry-After"]


def test_refresh_rotates_and_old_token_dies(anon, client_for):
    user = UserFactory()
    login(anon, user.email)
    first = anon.cookies["refresh_token"].value
    response = anon.post("auth/refresh/")
    assert response.status_code == 200
    assert client_for().get("me/", HTTP_AUTHORIZATION=f"Bearer {response.json()['access']}").status_code == 200
    second = anon.cookies["refresh_token"].value
    assert second != first
    anon.cookies["refresh_token"] = first
    response = anon.post("auth/refresh/")
    assert response.status_code == 401
    assert "refresh_token" not in response.cookies  # Another tab may hold a newer one.


def test_cookie_endpoints_check_origin(anon):
    user = UserFactory()
    login(anon, user.email)
    assert anon.post("auth/refresh/", HTTP_ORIGIN="https://evil.example").status_code == 403
    assert anon.post("auth/logout/", HTTP_ORIGIN="https://evil.example").status_code == 403


def test_logout_ends_the_session(anon):
    user = UserFactory()
    login(anon, user.email)
    token = anon.cookies["refresh_token"].value
    assert anon.post("auth/logout/").status_code == 204
    anon.cookies["refresh_token"] = token
    assert anon.post("auth/refresh/").status_code == 401


def test_expired_access_token_has_its_own_code(client_for):
    token = AccessToken.for_user(UserFactory())
    token.set_exp(lifetime=-timedelta(minutes=1))
    response = client_for().get("me/", HTTP_AUTHORIZATION=f"Bearer {token}")
    assert (response.status_code, error_code(response)) == (401, "token_expired")
    assert error_code(client_for().get("me/")) == "not_authenticated"


# --- Passwords and email changes ---


def test_password_reset_invalidates_sessions(anon, db_commit):
    user = UserFactory()
    login(anon, user.email)
    with db_commit():
        assert anon.post("auth/password/forgot/", {"email": user.email}).status_code == 202
    token = anon.post("auth/password/verify-otp/", {"email": user.email, "code": last_code()}).json()["reset_token"]
    data = {"reset_token": token, "new_password": "An0ther-Pass-1"}
    with db_commit():
        assert anon.post("auth/password/reset/", data).status_code == 200
    assert "تم تغيير كلمة المرور" in mail.outbox[-1].subject
    assert anon.post("auth/refresh/").status_code == 401
    assert error_code(anon.post("auth/password/reset/", data)) == "invalid_token"  # Single use.
    assert login(anon, user.email).status_code == 401
    assert login(anon, user.email, "An0ther-Pass-1").status_code == 200


def test_forgot_password_ignores_inactive_accounts(anon, db_commit):
    user = UserFactory(status=UserStatus.SUSPENDED)
    with db_commit():
        assert anon.post("auth/password/forgot/", {"email": user.email}).status_code == 202
    assert not mail.outbox


def test_password_change_keeps_this_device_only(client_for, anon, db_commit):
    user = UserFactory()
    login(anon, user.email)
    client = client_for(user)
    bad = client.post("auth/password/change/", {"current_password": "x", "new_password": "An0ther-Pass-1"})
    assert "current_password" in bad.json()["error"]["fields"]
    with db_commit():
        response = client.post(
            "auth/password/change/", {"current_password": PASSWORD, "new_password": "An0ther-Pass-1"}
        )
    assert response.status_code == 200
    assert client.post("auth/refresh/").status_code == 200
    assert anon.post("auth/refresh/").status_code == 401


def test_email_change_needs_code_sent_to_new_address(client_for, db_commit):
    user = UserFactory(email="old@test.com")
    client = client_for(user)
    with db_commit():
        response = client.post("auth/email/change/", {"new_email": "New@test.com", "current_password": PASSWORD})
    assert response.status_code == 202
    assert {m.to[0] for m in mail.outbox} == {"new@test.com", "old@test.com"}
    mail.outbox.sort(key=lambda m: m.to[0] == "new@test.com")
    user.refresh_from_db()
    assert user.email == "old@test.com"
    assert client.post("auth/email/confirm/", {"code": last_code()}).status_code == 200
    user.refresh_from_db()
    assert user.email == "new@test.com"


# --- Admin management ---


def test_invitation_flow(client_for, anon, db_commit):
    import re

    admin = client_for(AdminFactory())
    with db_commit():
        response = admin.post("users/", {"full_name": "T", "email": "t@test.com", "role": "teacher"})
    assert response.status_code == 201
    assert error_code(login(anon, "t@test.com", "anything")) == "invalid_credentials"
    first = re.search(r"uid=(\S+?)&token=(\S+)", mail.outbox[-1].body).groups()
    with db_commit():
        assert admin.post(f"users/{first[0]}/resend-invitation/").status_code == 202
    second = re.search(r"uid=(\S+?)&token=(\S+)", mail.outbox[-1].body).groups()

    def accept(uid, token):
        return anon.post("auth/invitation/accept/", {"uid": uid, "token": token, "new_password": PASSWORD})

    assert error_code(accept(*first)) == "invalid_token"  # Replaced by the second.
    assert accept(*second).status_code == 200
    assert error_code(accept(*second)) == "invalid_token"
    assert login(anon, "t@test.com").status_code == 200


def test_admin_cannot_suspend_or_delete_self(client_for):
    admin = AdminFactory()
    AdminFactory()
    client = client_for(admin)
    assert client.post(f"users/{admin.pk}/suspend/", {"reason": "x"}).status_code == 403
    assert client.delete(f"users/{admin.pk}/").status_code == 403
    admin.refresh_from_db()
    assert admin.is_active


@pytest.mark.django_db(transaction=True)
def test_two_admins_cannot_remove_each_other():
    one, two = AdminFactory(), AdminFactory()
    results = run_together(
        lambda: services.suspend_user(one, two.pk, "x"), lambda: services.suspend_user(two, one.pk, "x")
    )
    assert sum(isinstance(r, ApiError) for r in results) == 1
    assert services.active_admins().count() == 1


def test_suspension_is_immediate(client_for, anon):
    user = UserFactory()
    client = client_for(user)
    login(anon, user.email)
    assert client.get("me/").status_code == 200
    response = client_for(AdminFactory()).post(f"users/{user.pk}/suspend/", {"reason": "Rules"})
    assert response.status_code == 200
    assert client.get("me/").status_code == 401
    assert anon.post("auth/refresh/").status_code == 401


def test_rejected_teacher_can_be_approved_later(client_for):
    admin = client_for(AdminFactory())
    teacher = TeacherFactory(status=UserStatus.PENDING_APPROVAL)
    assert admin.post(f"users/{teacher.pk}/reject/").status_code == 400  # A reason is required.
    assert admin.post(f"users/{teacher.pk}/reject/", {"reason": "CV"}).json()["status"] == "rejected"
    assert admin.post(f"users/{teacher.pk}/approve/").json()["status"] == "active"
    assert error_code(admin.post(f"users/{teacher.pk}/approve/")) == "invalid_status"


def test_delete_erases_personal_data(client_for, anon, db_commit):
    admin = AdminFactory()
    enrollment = EnrollmentFactory()
    user = enrollment.student
    email = user.email
    user.profile.phone = "+201234567890"
    user.profile.save()
    assert client_for(admin).delete(f"users/{user.pk}/").status_code == 204
    user = User.objects.select_related("profile").get(pk=user.pk)
    assert (user.full_name, user.status, user.profile.phone) == ("مستخدم محذوف", "deleted", None)
    assert user.email == f"deleted-{user.pk}@example.invalid"
    assert Enrollment.objects.get().status == "removed"
    assert not EmailRecipient.objects.filter(email=email).exists()
    sign_up(anon, db_commit, email=email)
    assert User.objects.filter(email=email).exists()


def test_deleting_a_teacher_frees_the_subject(client_for):
    subject = SubjectFactory()
    client_for(AdminFactory()).delete(f"users/{subject.teacher_id}/")
    subject.refresh_from_db()
    assert subject.teacher is None and subject.status == "published"


def test_users_endpoint_is_for_admins(client_for):
    for user in (UserFactory(), TeacherFactory()):
        assert client_for(user).get("users/").status_code == 403


def test_own_profile_ignores_protected_fields(client_for):
    user = UserFactory()
    data = {
        "full_name": "New",
        "role": "admin",
        "status": "deleted",
        "profile": {"city": "Cairo", "age": 5, "date_of_birth": "2000-01-01", "timezone": "Africa/Cairo"},
    }
    body = client_for(user).patch("me/", data).json()
    assert (body["full_name"], body["role"], body["status"]) == ("New", "student", "active")
    assert body["profile"]["city"] == "Cairo" and body["profile"]["age"] >= 26
    bad = client_for(user).patch("me/", {"profile": {"timezone": "Mars/Base"}})
    assert "profile.timezone" in bad.json()["error"]["fields"]


def test_cleanup_removes_stale_unverified_accounts():
    old = UserFactory(status=UserStatus.PENDING_VERIFICATION)
    User.objects.filter(pk=old.pk).update(created_at=timezone.now() - timedelta(days=8))
    fresh = UserFactory(status=UserStatus.PENDING_VERIFICATION)
    daily_cleanup()
    assert list(User.objects.all()) == [fresh]


def test_createsuperuser_is_a_full_admin():
    user = User.objects.create_superuser("root@test.com", PASSWORD, full_name="Root")
    assert user.role == "admin" and user.is_active and user.email_verified_at and user.is_staff
