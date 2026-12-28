"""Every system email, in the platform's language, sent through Celery."""

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.db import transaction
from django.template.loader import render_to_string

# {placeholders} are filled from the context and escaped by the HTML template.
OTP_NOTE = "الرمز صالح لمدة 10 دقائق ولمرة واحدة. لا تشاركه مع أي شخص."
IGNORE_NOTE = "إذا لم تطلب ذلك، يمكنك تجاهل هذه الرسالة."
EMAILS = {
    "otp_verify_email": {
        "subject": "رمز تأكيد البريد الإلكتروني",
        "lines": ["مرحباً {name}، استخدم الرمز التالي لتأكيد بريدك الإلكتروني.", OTP_NOTE, IGNORE_NOTE],
    },
    "otp_reset_password": {
        "subject": "رمز استعادة كلمة المرور",
        "lines": ["مرحباً {name}، استخدم الرمز التالي لإعادة تعيين كلمة المرور.", OTP_NOTE, IGNORE_NOTE],
    },
    "otp_change_email": {
        "subject": "رمز تأكيد البريد الإلكتروني الجديد",
        "lines": ["مرحباً {name}، استخدم الرمز التالي لتأكيد عنوان بريدك الجديد.", OTP_NOTE, IGNORE_NOTE],
    },
    "signup_attempt": {
        "subject": "محاولة تسجيل باستخدام بريدك الإلكتروني",
        "lines": [
            "مرحباً {name}، حاول شخص ما إنشاء حساب جديد باستخدام بريدك الإلكتروني المسجل لدينا بالفعل.",
            "إذا كنت أنت من حاول ذلك، يمكنك تسجيل الدخول أو استعادة كلمة المرور. لم يتغير أي شيء في حسابك.",
        ],
        "button": ("تسجيل الدخول", "/login"),
    },
    "invitation": {
        "subject": "دعوة للانضمام إلى المنصة",
        "lines": [
            "مرحباً {name}، تمت دعوتك للانضمام إلى المنصة بصفة {role}.",
            "اضغط على الزر لتعيين كلمة المرور وتفعيل حسابك. الرابط صالح لمدة 3 أيام.",
        ],
        "button": ("تفعيل الحساب", "/invitation?uid={uid}&token={token}"),
    },
    "teacher_pending": {
        "subject": "طلب اعتماد محاضر جديد",
        "lines": ["قام {teacher} بتأكيد بريده الإلكتروني وينتظر اعتماد حسابه كمحاضر."],
        "button": ("مراجعة الطلبات", "/admin/approvals"),
    },
    "teacher_approved": {
        "subject": "تم اعتماد حسابك كمحاضر",
        "lines": ["مرحباً {name}، تم اعتماد حسابك ويمكنك الآن تسجيل الدخول إلى بوابة المحاضر."],
        "button": ("تسجيل الدخول", "/login"),
    },
    "teacher_rejected": {
        "subject": "بخصوص طلب اعتماد حسابك",
        "lines": ["مرحباً {name}، نأسف لإبلاغك بأنه لم تتم الموافقة على طلب اعتماد حسابك.", "السبب: {reason}"],
    },
    "account_suspended": {
        "subject": "تم إيقاف حسابك",
        "lines": ["مرحباً {name}، تم إيقاف حسابك على المنصة.", "السبب: {reason}"],
    },
    "password_changed": {
        "subject": "تم تغيير كلمة المرور",
        "lines": [
            "مرحباً {name}، تم تغيير كلمة مرور حسابك.",
            "إذا لم تقم بذلك، فاستعد كلمة المرور فوراً وتواصل معنا.",
        ],
    },
    "email_change_notice": {
        "subject": "طلب تغيير البريد الإلكتروني",
        "lines": [
            "مرحباً {name}، طُلب تغيير البريد الإلكتروني لحسابك إلى عنوان جديد.",
            "لن يتم التغيير قبل تأكيد العنوان الجديد. إذا لم تطلب ذلك، فغيّر كلمة المرور فوراً.",
        ],
    },
    "enrollment_approved": {
        "subject": "تم قبول اشتراكك",
        "lines": ["مرحباً {name}، تم قبول اشتراكك في مادة «{subject}» ويمكنك الآن الوصول إلى محتواها."],
        "button": ("فتح المادة", "/subjects/{slug}"),
    },
    "enrollment_rejected": {
        "subject": "بخصوص طلب اشتراكك",
        "lines": ["مرحباً {name}، نأسف لإبلاغك بأنه لم يتم قبول طلب اشتراكك في مادة «{subject}»."],
    },
    "enrollment_added": {
        "subject": "تمت إضافتك إلى مادة",
        "lines": ["مرحباً {name}، أضافتك الإدارة إلى مادة «{subject}»."],
        "button": ("فتح المادة", "/subjects/{slug}"),
    },
    "enrollment_removed": {
        "subject": "تم إنهاء اشتراكك في مادة",
        "lines": ["مرحباً {name}، تم إنهاء اشتراكك في مادة «{subject}» من قبل الإدارة."],
    },
}


def build_message(*, subject, lines, to, code=None, button=None, details=None, **headers):
    """An RTL HTML email with a plain-text version."""
    context = {
        "platform": settings.PLATFORM_NAME,
        "subject": subject,
        "lines": lines,
        "code": code,
        "button": button,
        "details": details or [],
    }
    text = [*lines]
    if code:
        text.insert(1, code)
    text += [f"{label}: {value}" for label, value in context["details"]]
    if button:
        text.append(f"{button[0]}: {button[1]}")
    message = EmailMultiAlternatives(subject, "\n\n".join(text), to=[to], **headers)
    message.attach_alternative(render_to_string("emails/base.html", context), "text/html")
    return message


def build_system_email(name, to, context):
    spec = EMAILS[name]
    button = spec.get("button")
    if button:
        button = (button[0], settings.FRONTEND_URL + button[1].format(**context))
    return build_message(
        subject=f"{spec['subject']} | {settings.PLATFORM_NAME}",
        lines=[line.format(**context) for line in spec["lines"]],
        to=to,
        code=context.get("code"),
        button=button,
    )


def send_system_email(template, to, /, **context):
    """Queue a system email once the current transaction commits."""
    from .tasks import deliver_system_email

    transaction.on_commit(
        # argsrepr keeps codes and invitation tokens out of worker logs.
        lambda: deliver_system_email.apply_async(args=[template, to, context], argsrepr="(hidden)")
    )
