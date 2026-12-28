from datetime import timedelta

import factory
from django.utils import timezone

from accounts.models import Profile, Role, User, UserStatus
from enrollments.models import Enrollment, EnrollmentStatus
from subjects.models import Category, Lecture, Subject, SubjectStatus

PASSWORD = "Str0ng-Test-Pass"


class UserFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = User
        skip_postgeneration_save = True

    full_name = factory.Sequence(lambda n: f"User {n}")
    email = factory.Sequence(lambda n: f"user{n}@test.com")
    role = Role.STUDENT
    status = UserStatus.ACTIVE

    @factory.post_generation
    def setup(self, create, extracted, **kwargs):
        self.set_password(PASSWORD)
        self.save()
        Profile.objects.create(user=self)


class TeacherFactory(UserFactory):
    role = Role.TEACHER


class AdminFactory(UserFactory):
    role = Role.ADMIN
    is_staff = True


class CategoryFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = Category

    name = factory.Sequence(lambda n: f"Category {n}")


class SubjectFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = Subject

    title = factory.Sequence(lambda n: f"Subject {n}")
    code = factory.Sequence(lambda n: f"SUB-{n}")
    short_description = "Short"
    description = "Long"
    learning_outcomes = ["Learn"]
    teacher = factory.SubFactory(TeacherFactory)
    is_free = False
    price = factory.LazyAttribute(lambda o: 0 if o.is_free else 100)
    status = SubjectStatus.PUBLISHED


class LectureFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = Lecture

    subject = factory.SubFactory(SubjectFactory)
    title = factory.Sequence(lambda n: f"Lecture {n}")
    lecturer_name = "Guest"
    starts_at = factory.Sequence(lambda n: timezone.now() + timedelta(days=n + 1))
    duration_minutes = 60
    meeting_url = "https://zoom.us/j/1"


class EnrollmentFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = Enrollment

    student = factory.SubFactory(UserFactory)
    subject = factory.SubFactory(SubjectFactory)
    status = EnrollmentStatus.ACTIVE
    activated_at = factory.LazyFunction(timezone.now)
