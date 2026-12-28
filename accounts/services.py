"""Account rules: sign up, codes, sessions, passwords and admin management."""

import secrets

from django.conf import settings
from django.contrib.auth.hashers import check_password, make_password
from django.core import signing
from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken, OutstandingToken
from rest_framework_simplejwt.tokens import RefreshToken

from audit.services import record
from common.exceptions import ApiError, conflict
from common.files import delete_after_commit
from common.mail import send_system_email
from common.throttling import Counter

from .models import OtpCode, OtpPurpose, Profile, Role, User, UserStatus, normalize_email

ROLE_NAMES = {Role.ADMIN: "مدير", Role.TEACHER: "محاضر", Role.STUDENT: "طالب"}


# --- One-time codes -----------------------------------------------------------


def _hash_code(user_id, purpose, code):
    return salted_hmac(f"otp:{purpose}:{user_id}", code, algorithm="sha256").hexdigest()


def claim_otp_slot(email, purpose):
    """Limit how often a code can be requested.

    Keyed on the address alone, so the answer is the same whether or not an
    account exists.
    """
    resend = Counter(f"otp-resend-{purpose}", email, 1, settings.OTP_RESEND_SECONDS)
    hourly = Counter(f"otp-hourly-{purpose}", email, settings.OTP_MAX_PER_HOUR, 3600)
    resend.check()
    hourly.check()
    resend.hit()
    hourly.hit()


def send_otp(user, purpose, new_email=None):
    now = timezone.now()
    user.otp_codes.filter(purpose=purpose, consumed_at=None).update(consumed_at=now)
    code = f"{secrets.randbelow(1_000_000):06d}"
    OtpCode.objects.create(
        user=user,
        purpose=purpose,
        code_hash=_hash_code(user.pk, purpose, code),
        new_email=new_email,
        expires_at=now + settings.OTP_LIFETIME,
    )
    cache.delete(f"otp-miss:{purpose}:{user.email}")
    send_system_email(f"otp_{purpose}", new_email or user.email, name=user.full_name, code=code)


OTP_INVALID = ("otp_invalid", "The code is not correct.")
OTP_EXPIRED = ("otp_expired", "The code has expired. Request a new one.")
OTP_EXCEEDED = ("otp_attempts_exceeded", "Too many wrong attempts. Request a new code.")


def _miss(email, purpose):
    """Without a live code, behave as if there were one, to reveal nothing."""
    key = f"otp-miss:{purpose}:{email}"
    misses = cache.get(key, 0) + 1
    cache.set(key, misses, int(settings.OTP_LIFETIME.total_seconds()))
    raise ApiError(*(OTP_EXCEEDED if misses > settings.OTP_MAX_ATTEMPTS else OTP_INVALID))


def consume_otp(user, email, purpose, code):
    """Check and use up a code. Failed attempts stay counted."""
    error = None
    with transaction.atomic():
        otp = (
            OtpCode.objects.select_for_update()
            .filter(user=user, purpose=purpose, consumed_at=None)
            .order_by("-created_at")
            .first()
            if user
            else None
        )
        if otp:
            if otp.attempts >= settings.OTP_MAX_ATTEMPTS:
                error = OTP_EXCEEDED
            elif otp.expires_at <= timezone.now():
                error = OTP_EXPIRED
            elif not constant_time_compare(otp.code_hash, _hash_code(user.pk, purpose, code)):
                otp.attempts += 1
                otp.save(update_fields=["attempts", "updated_at"])
                error = OTP_INVALID
            else:
                otp.consumed_at = timezone.now()
                otp.save(update_fields=["consumed_at", "updated_at"])
    if otp is None:
        _miss(email, purpose)
    if error:  # Raised outside the transaction so the attempt count is kept.
        raise ApiError(*error)
    return otp


# --- Sessions --------------------------------------------------------------------


def new_session(user):
    User.objects.filter(pk=user.pk).update(last_login=timezone.now())
    return RefreshToken.for_user(user)


def rotate_session(raw_token):
    """Exchange a refresh token for a new one. Each token works once."""
    failure = ApiError("not_authenticated", "Please sign in to continue.", 401)
    try:
        old = RefreshToken(raw_token)
    except TokenError as exc:
        raise failure from exc
    with transaction.atomic():
        user = User.objects.filter(pk=old["user_id"]).first()
        outstanding = OutstandingToken.objects.select_for_update().filter(jti=old["jti"]).first()
        if not user or not user.is_active or not outstanding:
            raise failure
        _, created = BlacklistedToken.objects.get_or_create(token=outstanding)
        if not created:
            raise failure
        return RefreshToken.for_user(user)


def end_session(raw_token):
    try:
        RefreshToken(raw_token).blacklist()
    except TokenError:
        pass  # Already expired or signed out.


def end_all_sessions(user):
    tokens = OutstandingToken.objects.filter(user=user, blacklistedtoken=None, expires_at__gt=timezone.now())
    BlacklistedToken.objects.bulk_create(
        [BlacklistedToken(token=token) for token in tokens], ignore_conflicts=True
    )


STATUS_ERRORS = {
    UserStatus.PENDING_VERIFICATION: ("email_not_verified", "Verify your email address first."),
    UserStatus.PENDING_APPROVAL: ("account_pending_approval", "Your account is waiting for approval."),
    UserStatus.REJECTED: ("account_rejected", "Your account request was not approved."),
    UserStatus.SUSPENDED: ("account_suspended", "Your account is suspended."),
}


def check_credentials(email, password):
    """The password is checked first; the account status is only then revealed."""
    user = User.objects.select_related("profile").filter(email=normalize_email(email)).first()
    if user is None:
        make_password(password)  # Same work as a real check, so timing reveals nothing.
    if user is None or not user.check_password(password):
        raise ApiError("invalid_credentials", "The email or password is not correct.", 401)
    if not user.is_active:
        raise ApiError(*STATUS_ERRORS[user.status], status_code=403)
    return user


# --- Sign up ------------------------------------------------------------------------


def register(*, full_name, email, password, role):
    email = normalize_email(email)
    claim_otp_slot(email, OtpPurpose.VERIFY_EMAIL)
    hashed = make_password(password)  # Always done, so every path takes as long.
    with transaction.atomic():
        user = User.objects.select_for_update().filter(email=email).first()
        if user is None:
            try:
                with transaction.atomic():
                    user = User(email=email, full_name=full_name, role=role, password=hashed)
                    user.save()
                    Profile.objects.create(user=user)
            except IntegrityError:
                return  # A simultaneous sign up with this address won.
        elif user.status == UserStatus.PENDING_VERIFICATION:
            user.full_name, user.role, user.password = full_name, role, hashed
            user.save()
        else:
            send_system_email("signup_attempt", user.email, name=user.full_name)
            return
        send_otp(user, OtpPurpose.VERIFY_EMAIL)


def resend_verification(email):
    email = normalize_email(email)
    claim_otp_slot(email, OtpPurpose.VERIFY_EMAIL)
    user = User.objects.filter(email=email, status=UserStatus.PENDING_VERIFICATION).first()
    if user:
        with transaction.atomic():
            send_otp(user, OtpPurpose.VERIFY_EMAIL)


def verify_email(email, code):
    email = normalize_email(email)
    user = User.objects.filter(email=email, status=UserStatus.PENDING_VERIFICATION).first()
    consume_otp(user, email, OtpPurpose.VERIFY_EMAIL, code)
    with transaction.atomic():
        user = User.objects.select_for_update(of=("self",)).select_related("profile").get(pk=user.pk)
        if user.status != UserStatus.PENDING_VERIFICATION:
            raise ApiError(*OTP_INVALID)
        teacher = user.role == Role.TEACHER
        user.status = UserStatus.PENDING_APPROVAL if teacher else UserStatus.ACTIVE
        user.email_verified_at = timezone.now()
        user.save()
        if teacher:
            for address in active_admins().values_list("email", flat=True):
                send_system_email("teacher_pending", address, teacher=user.full_name)
    return user


# --- Passwords and email -----------------------------------------------------------------


def _fingerprint(user):
    # Changes with every new password hash, which makes tokens single use.
    return salted_hmac("account-token", user.password, algorithm="sha256").hexdigest()[:32]


def request_password_reset(email):
    email = normalize_email(email)
    claim_otp_slot(email, OtpPurpose.RESET_PASSWORD)
    user = User.objects.filter(email=email, status=UserStatus.ACTIVE).first()
    if user:
        with transaction.atomic():
            send_otp(user, OtpPurpose.RESET_PASSWORD)


def reset_token_for(email, code):
    email = normalize_email(email)
    user = User.objects.filter(email=email, status=UserStatus.ACTIVE).first()
    consume_otp(user, email, OtpPurpose.RESET_PASSWORD, code)
    return signing.dumps({"id": str(user.pk), "f": _fingerprint(user)}, salt="password-reset")


INVALID_TOKEN = ("invalid_token", "This link or token is no longer valid.")


def user_from_token(token, salt, lifetime, status, user_id=None):
    try:
        data = signing.loads(token, salt=salt, max_age=lifetime)
    except signing.BadSignature as exc:
        raise ApiError(*INVALID_TOKEN) from exc
    user = User.objects.select_for_update().filter(pk=data["id"], status=status).first()
    if (
        user is None
        or (user_id is not None and str(user.pk) != str(user_id))
        or not constant_time_compare(data["f"], _fingerprint(user))
    ):
        raise ApiError(*INVALID_TOKEN)
    return user


def set_new_password(user, password):
    user.set_password(password)
    user.save(update_fields=["password", "updated_at"])
    end_all_sessions(user)
    send_system_email("password_changed", user.email, name=user.full_name)


def request_email_change(user, new_email):
    new_email = normalize_email(new_email)
    claim_otp_slot(f"{user.pk}", OtpPurpose.CHANGE_EMAIL)
    if User.objects.filter(email=new_email).exists():
        raise ApiError(
            "email_taken", "This email cannot be used.", fields={"new_email": ["This email cannot be used."]}
        )
    with transaction.atomic():
        send_otp(user, OtpPurpose.CHANGE_EMAIL, new_email=new_email)
        send_system_email("email_change_notice", user.email, name=user.full_name)


def confirm_email_change(user, code):
    otp = consume_otp(user, user.email, OtpPurpose.CHANGE_EMAIL, code)
    try:
        with transaction.atomic():
            user.email = otp.new_email
            user.save(update_fields=["email", "updated_at"])
    except IntegrityError as exc:  # Someone registered the address meanwhile.
        raise ApiError("email_taken", "This email cannot be used.") from exc


# --- Admin management ----------------------------------------------------------------------


def active_admins():
    return User.objects.filter(role=Role.ADMIN, status=UserStatus.ACTIVE)


def lock_target(actor, user_id):
    """Lock a user for a management action.

    For admins, every active admin row is locked, so two admins cannot remove
    each other at the same moment. Must run inside a transaction.
    """
    target = User.objects.filter(pk=user_id).values("role").first()
    if target and target["role"] == Role.ADMIN:
        admins = {user.pk for user in active_admins().select_for_update().order_by("id")}
        if actor.pk not in admins:
            raise ApiError("permission_denied", "You are not allowed to do this.", 403)
    return User.objects.select_for_update().get(pk=user_id)


def forbid_self(actor, target):
    if actor.pk == target.pk:
        raise ApiError("cannot_modify_self", "You cannot do this to your own account.", 403)


def require_status(target, *allowed):
    if target.status not in allowed:
        raise conflict("invalid_status", "This action is not possible in the current status.")


def send_invitation(user):
    # A new random unusable password also cancels earlier invitation links.
    user.set_unusable_password()
    user.save(update_fields=["password", "updated_at"])
    token = signing.dumps({"id": str(user.pk), "f": _fingerprint(user)}, salt="invitation")
    send_system_email(
        "invitation", user.email, name=user.full_name, role=ROLE_NAMES[user.role], uid=str(user.pk), token=token
    )


@transaction.atomic
def invite_user(actor, *, full_name, email, role):
    is_admin = role == Role.ADMIN
    user = User.objects.create_user(
        email,
        full_name=full_name,
        role=role,
        status=UserStatus.INVITED,
        is_staff=is_admin,
        is_superuser=is_admin,
    )
    if role == Role.TEACHER:
        user.approved_by, user.approved_at = actor, timezone.now()
        user.save()
    record(actor, "user.created", user, role=role)
    send_invitation(user)
    return user


@transaction.atomic
def resend_invitation(actor, user_id):
    user = lock_target(actor, user_id)
    require_status(user, UserStatus.INVITED)
    send_invitation(user)
    return user


@transaction.atomic
def accept_invitation(uid, token, password):
    user = user_from_token(token, "invitation", settings.INVITATION_LIFETIME, UserStatus.INVITED, uid)
    user.set_password(password)
    user.status = UserStatus.ACTIVE
    user.email_verified_at = timezone.now()
    user.save()
    return user


@transaction.atomic
def approve_teacher(actor, user_id, subject=None):
    from subjects.services import assign_teacher

    user = lock_target(actor, user_id)
    if user.role != Role.TEACHER:
        raise conflict("invalid_status", "Only teacher accounts need approval.")
    require_status(user, UserStatus.PENDING_APPROVAL, UserStatus.REJECTED)
    user.status, user.status_reason = UserStatus.ACTIVE, None
    user.approved_by, user.approved_at = actor, timezone.now()
    user.save()
    record(actor, "teacher.approved", user)
    if subject:
        assign_teacher(actor, subject, user.pk)
    send_system_email("teacher_approved", user.email, name=user.full_name)
    return user


@transaction.atomic
def reject_teacher(actor, user_id, reason):
    user = lock_target(actor, user_id)
    require_status(user, UserStatus.PENDING_APPROVAL)
    user.status, user.status_reason = UserStatus.REJECTED, reason
    user.save()
    record(actor, "teacher.rejected", user)
    send_system_email("teacher_rejected", user.email, name=user.full_name, reason=reason)
    return user


@transaction.atomic
def suspend_user(actor, user_id, reason):
    user = lock_target(actor, user_id)
    forbid_self(actor, user)
    require_status(user, UserStatus.ACTIVE)
    user.status, user.status_reason = UserStatus.SUSPENDED, reason
    user.save()
    end_all_sessions(user)
    record(actor, "user.suspended", user)
    send_system_email("account_suspended", user.email, name=user.full_name, reason=reason)
    return user


@transaction.atomic
def reactivate_user(actor, user_id):
    user = lock_target(actor, user_id)
    require_status(user, UserStatus.SUSPENDED)
    user.status, user.status_reason = UserStatus.ACTIVE, None
    user.save()
    record(actor, "user.reactivated", user)
    return user


@transaction.atomic
def delete_user(actor, user_id):
    """Erase personal data but keep the row, so history stays valid."""
    from enrollments.models import Enrollment, EnrollmentStatus
    from files.models import SubjectFile
    from messaging.models import EmailRecipient
    from subjects.models import Subject

    user = lock_target(actor, user_id)
    forbid_self(actor, user)
    if user.status == UserStatus.DELETED:
        raise conflict("invalid_status", "This account is already deleted.")

    placeholder = f"deleted-{user.pk}@example.invalid"
    end_all_sessions(user)
    user.otp_codes.all().delete()

    profile = user.profile
    certificates = SubjectFile.objects.filter(recipient=user)
    delete_after_commit(
        profile.avatar, *[f.file for f in user.profile_files.all()], *[f.file for f in certificates]
    )
    user.profile_files.all().delete()
    certificates.delete()
    profile.delete()
    Profile.objects.create(user=user)

    Enrollment.objects.filter(student=user).exclude(status=EnrollmentStatus.REMOVED).update(
        status=EnrollmentStatus.REMOVED, note="", decided_by=actor, decided_at=timezone.now()
    )
    EmailRecipient.objects.filter(student=user).update(email=placeholder)
    Subject.objects.filter(teacher=user).update(teacher=None)

    user.full_name, user.email = "مستخدم محذوف", placeholder
    user.status, user.status_reason = UserStatus.DELETED, None
    user.is_staff = user.is_superuser = False
    user.set_unusable_password()
    user.save()
    record(actor, "user.deleted", user, role=user.role)


def password_matches(user, password):
    return check_password(password, user.password)
