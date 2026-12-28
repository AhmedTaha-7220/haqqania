"""Sample data for development. Refuses to run in production."""

import io
from datetime import timedelta

from django.conf import settings
from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone
from PIL import Image, ImageDraw

from accounts.models import Role, User, UserStatus
from audit.services import record
from enrollments.models import Enrollment, EnrollmentSource, EnrollmentStatus
from files.models import FileKind, SubjectFile
from subjects.models import Category, Lecture, LectureStatus, Level, Subject, SubjectStatus

PASSWORD = "Demo-Pass-2026"
STUDENTS = [
    ("student@example.com", "أحمد العلي", "مصر", "القاهرة"),
    ("salman@example.com", "سلمان الحربي", "السعودية", "الرياض"),
    ("reem@example.com", "ريم السبيعي", "السعودية", "جدة"),
    ("mona@example.com", "منى عبد الله", "مصر", "الإسكندرية"),
    ("yousef@example.com", "يوسف الكندري", "الكويت", "الكويت"),
]
SUBJECTS = [
    {
        "teacher": ("teacher@example.com", "د. عبد الرحمن المنصور", "القانون التجاري"),
        "title": "القانون التجاري والشركات",
        "code": "LAW-101",
        "category": "القانون",
        "level": Level.BEGINNER,
        "price": 250,
        "short": "صياغة العقود التجارية وحوكمة الشركات المساهمة وتسوية المنازعات.",
        "outcomes": ["صياغة عقد تجاري متكامل", "فهم مسؤوليات مجلس الإدارة", "اختيار الوسيلة المناسبة لتسوية النزاع"],
        "lectures": ["أصول القانون التجاري وصياغة العقود", "حوكمة الشركات المساهمة", "أحكام الإفلاس التجاري"],
    },
    {
        "teacher": ("sara@example.com", "أ.د. سارة العتيبي", "الاقتصاد الكلي"),
        "title": "الاقتصاد الكلي والسياسات النقدية",
        "code": "ECO-201",
        "category": "الاقتصاد",
        "level": Level.INTERMEDIATE,
        "price": 0,
        "short": "تحليل المؤشرات الاقتصادية وأدوات البنوك المركزية ومعدلات التضخم.",
        "outcomes": ["قراءة المؤشرات الاقتصادية الرئيسية", "تفسير قرارات أسعار الفائدة", "تحليل أسباب التضخم"],
        "lectures": ["مبادئ الاقتصاد الكلي", "أدوات السياسة النقدية ومعدلات التضخم"],
    },
    {
        "teacher": ("faisal@example.com", "د. فيصل الدوسري", "التحكيم الدولي"),
        "title": "التحكيم التجاري الدولي",
        "code": "LAW-305",
        "category": "القانون",
        "level": Level.ADVANCED,
        "price": 400,
        "short": "دراسة حالات تطبيقية وإجراءات التحكيم وصياغة شروط تسوية النزاعات.",
        "outcomes": ["صياغة شرط تحكيم نافذ", "إدارة إجراءات التحكيم", "تنفيذ أحكام التحكيم الأجنبية"],
        "lectures": ["صياغة عقود الاستثمار الأجنبي المباشر", "تنفيذ أحكام التحكيم"],
    },
    {
        "teacher": ("noura@example.com", "د. نورة القحطاني", "تقييم المشاريع"),
        "title": "دراسات الجدوى وتقييم المشاريع",
        "code": "ECO-310",
        "category": "الاقتصاد",
        "level": Level.ALL,
        "price": 300,
        "short": "إعداد نماذج التدفقات النقدية وتحليل الحساسية للمشاريع الاستثمارية.",
        "outcomes": ["بناء نموذج تدفقات نقدية", "حساب صافي القيمة الحالية", "عرض نتائج دراسة الجدوى"],
        "lectures": ["مدخل إلى دراسات الجدوى"],
    },
]


def sample_pdf(text):
    page = Image.new("RGB", (595, 842), "white")
    ImageDraw.Draw(page).text((60, 60), text, fill="black")
    output = io.BytesIO()
    page.save(output, "PDF")
    return output.getvalue()


class Command(BaseCommand):
    help = __doc__

    @transaction.atomic
    def handle(self, *args, **options):
        if not settings.DEBUG:
            raise CommandError("seed_demo only runs with DJANGO_DEBUG=true.")
        if Subject.objects.exists():
            self.stdout.write("Sample data already exists.")
            return
        admin = User.objects.filter(role=Role.ADMIN).first() or User.objects.create_superuser(
            "admin@example.com", PASSWORD, full_name="مدير المنصة"
        )
        students = [self.person(email, name, Role.STUDENT, country=country, city=city) for email, name, country, city in STUDENTS]
        subjects = [self.subject(admin, number, data) for number, data in enumerate(SUBJECTS)]
        Subject.objects.create(
            title="القانون الإداري والعقود الحكومية",
            code="LAW-220",
            category=Category.objects.get(name="القانون"),
            short_description="المناقصات العامة والتعاقدات الإدارية والرقابة القضائية.",
            price=280,
            created_by=admin,
        )
        self.person(
            "majed@example.com", "د. ماجد السالم", Role.TEACHER, UserStatus.PENDING_APPROVAL,
            specialization="القانون الإداري", bio="خبرة عشر سنوات في العقود الحكومية.",
        )  # fmt: skip

        active, pending = EnrollmentStatus.ACTIVE, EnrollmentStatus.PENDING
        plan = [(0, 0, active), (1, 0, active), (2, 0, active), (3, 0, pending), (0, 1, active), (4, 1, active),
                (1, 2, active), (0, 2, pending), (3, 1, active)]  # fmt: skip
        for student, subject, status in plan:
            self.enroll(admin, students[student], subjects[subject], status)
        self.stdout.write(f"Sample data created. Every account uses the password {PASSWORD}")

    def person(self, email, name, role, status=UserStatus.ACTIVE, **profile):
        user = User.objects.create_user(
            email, PASSWORD, full_name=name, role=role, status=status, email_verified_at=timezone.now()
        )
        for field, value in {"timezone": "Africa/Cairo", **profile}.items():
            setattr(user.profile, field, value)
        user.profile.save()
        return user

    def subject(self, admin, number, data):
        email, name, field = data["teacher"]
        teacher = self.person(
            email, name, Role.TEACHER, specialization=field, years_of_experience=12,
            bio=f"أستاذ متخصص في {field} وباحث في الدراسات العليا.",
        )  # fmt: skip
        today = timezone.localdate()
        subject = Subject.objects.create(
            title=data["title"],
            code=data["code"],
            short_description=data["short"],
            description=data["short"] + "\n\nتجمع المادة بين المحاضرات المباشرة والتطبيقات العملية مع مذكرات قابلة للتحميل.",
            learning_outcomes=data["outcomes"],
            requirements=["معرفة أساسية بالمصطلحات", "حضور المحاضرات المباشرة"],
            category=Category.objects.get_or_create(name=data["category"])[0],
            level=data["level"],
            teacher=teacher,
            is_free=not data["price"],
            price=data["price"],
            capacity=30,
            status=SubjectStatus.PUBLISHED,
            start_date=today,
            end_date=today + timedelta(days=90),
            created_by=admin,
        )
        record(admin, "subject.published", subject, title=subject.title)
        platforms = ["https://zoom.us/j/0000000000", "https://meet.google.com/abc-defg-hij"]
        base = timezone.now().replace(minute=0, second=0, microsecond=0)
        for index, title in enumerate(data["lectures"]):
            Lecture.objects.create(
                subject=subject,
                title=title,
                description="يرجى مراجعة المذكرة المرفوعة قبل المحاضرة.",
                lecturer_name=teacher.full_name,
                starts_at=base + timedelta(days=number + 1 + index * 7, hours=number),
                duration_minutes=90,
                meeting_url=platforms[index % 2],
                status=LectureStatus.SCHEDULED,
            )
        self.file(subject, f"مذكرة {data['title']}", "notes.pdf", sample_pdf(f"{data['code']} - notes"), "pdf", "application/pdf")
        table = "الأسبوع,الموضوع\n" + "\n".join(f"{i + 1},{t}" for i, t in enumerate(data["lectures"]))
        self.file(subject, "خطة المادة", "plan.csv", table.encode("utf-8-sig"), "excel", "text/csv")
        return subject

    def file(self, subject, title, name, content, file_type, mime, **extra):
        extra.setdefault("kind", FileKind.MATERIAL)
        return SubjectFile.objects.create(
            subject=subject, title=title, file=ContentFile(content, name=name), file_type=file_type,
            original_name=f"{title}.{name.split('.')[-1]}", mime_type=mime, size_bytes=len(content),
            uploaded_by=subject.teacher, **extra,
        )  # fmt: skip

    def enroll(self, admin, student, subject, status):
        active = status == EnrollmentStatus.ACTIVE
        enrollment = Enrollment.objects.create(
            student=student,
            subject=subject,
            status=status,
            source=EnrollmentSource.SELF,
            activated_at=timezone.now() if active else None,
        )
        if active and not subject.is_free:
            record(admin, "enrollment.approved", enrollment, title=subject.title, student_id=str(student.pk))
