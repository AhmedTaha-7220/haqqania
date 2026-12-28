import io
import zipfile
from datetime import timedelta
from unittest import mock

import pytest
from django.core.files.storage import storages
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone
from PIL import Image

from common.tasks import delete_orphan_files
from files.models import SubjectFile

from .conftest import error_code
from .factories import AdminFactory, EnrollmentFactory, LectureFactory, SubjectFactory, TeacherFactory, UserFactory

pytestmark = pytest.mark.django_db
PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF"
MP4 = b"\x00\x00\x00\x20ftypisom\x00\x00\x02\x00isomiso2avc1mp41" + b"\x00" * 64


def png():
    output = io.BytesIO()
    Image.new("RGB", (8, 8), "red").save(output, "PNG")
    return output.getvalue()


def office(main, *extra):
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        for name in ("[Content_Types].xml", main, *extra):
            archive.writestr(name, "<x/>")
    return output.getvalue()


def upload(client, subject, name="notes.pdf", content=PDF, **data):
    data = {"title": "Notes", **data, "file": SimpleUploadedFile(name, content)}
    return client.post(f"subjects/{subject.slug}/files/", data, format="multipart")


@pytest.mark.parametrize(
    "name,content,file_type",
    [
        ("مذكرة.pdf", PDF, "pdf"),
        ("photo.png", png(), "image"),
        ("marks.xlsx", office("xl/workbook.xml"), "excel"),
        ("slides.pptx", office("ppt/presentation.xml"), "powerpoint"),
        ("marks.csv", "الاسم,الدرجة\nسارة,95\n".encode(), "excel"),
    ],
)
def test_allowed_files(client_for, name, content, file_type):
    subject = SubjectFactory()
    response = upload(client_for(subject.teacher), subject, name, content)
    assert response.status_code == 201, response.json()
    assert response.json()["file_type"] == file_type
    assert response.json()["original_name"] == name
    stored = SubjectFile.objects.get().file.name
    assert stored.startswith(f"subjects/{subject.pk}/") and name.split(".")[0] not in stored.split("/")[-1]


@pytest.mark.parametrize(
    "name,content",
    [
        ("video.mp4", MP4),
        ("video.pdf", MP4),
        ("a.docx", office("word/document.xml")),
        ("a.svg", b"<svg/>"),
        ("a.zip", office("x")),
        ("a.xlsm", office("xl/workbook.xml", "xl/vbaProject.bin")),
        ("a.xlsx", office("xl/workbook.xml", "xl/vbaProject.bin")),
        ("a.xlsx", office("word/document.xml")),
        ("a.png", PDF),
        ("a.jpg", png()),
        ("a.csv", b"<!DOCTYPE html><html><script>1</script></html>"),
        ("a.pdf", b""),
    ],
)
def test_rejected_files(client_for, name, content):
    subject = SubjectFactory()
    response = upload(client_for(subject.teacher), subject, name, content)
    assert response.status_code == 400
    assert not SubjectFile.objects.exists()
    if content:
        assert error_code(response) == "file_type_not_allowed"


def test_size_limit(client_for, settings):
    settings.MAX_SUBJECT_FILE_SIZE = 10
    subject = SubjectFactory()
    response = upload(client_for(subject.teacher), subject)
    assert (response.status_code, error_code(response)) == (413, "file_too_large")


def test_teacher_cannot_upload_to_another_subject(client_for):
    assert upload(client_for(SubjectFactory().teacher), SubjectFactory()).status_code == 403


def test_certificates_are_private_to_one_student(client_for, anon):
    subject = SubjectFactory()
    owner, other = (EnrollmentFactory(subject=subject).student for _ in range(2))
    teacher = client_for(subject.teacher)
    assert upload(teacher, subject, kind="certificate").status_code == 400
    assert upload(teacher, subject, kind="certificate", recipient_id=str(UserFactory().pk)).status_code == 400
    assert upload(teacher, subject, kind="material", recipient_id=str(owner.pk)).status_code == 400
    item = upload(teacher, subject, kind="certificate", recipient_id=str(owner.pk)).json()["id"]

    assert client_for(owner).get(f"subjects/{subject.slug}/files/").json()["count"] == 1
    assert client_for(other).get(f"subjects/{subject.slug}/files/").json()["count"] == 0
    assert client_for(other).get(f"files/{item}/download/").status_code == 404
    assert client_for(TeacherFactory()).get(f"files/{item}/download/").status_code == 404
    assert anon.get(f"files/{item}/download/").status_code == 401
    assert client_for(other).get("me/certificates/").json()["count"] == 0

    # The recipient keeps access after leaving and archiving.
    client_for(owner).post(f"subjects/{subject.slug}/leave/")
    subject.status = "archived"
    subject.save()
    assert client_for(owner).get("me/certificates/").json()["count"] == 1
    assert client_for(owner).get(f"files/{item}/download/").status_code == 200

    assert teacher.patch(f"files/{item}/", {"kind": "material"}).status_code == 400
    assert teacher.patch(f"files/{item}/", {"title": "New"}).json()["title"] == "New"


def test_download_link_works_then_expires(client_for, anon):
    subject = SubjectFactory()
    student = EnrollmentFactory(subject=subject).student
    item = upload(client_for(subject.teacher), subject, "مذكرة.pdf").json()["id"]
    assert client_for(UserFactory()).get(f"files/{item}/download/").status_code == 404
    link = client_for(student).get(f"files/{item}/download/").json()
    assert link["expires_in"] == 300
    response = anon.get(link["url"])
    assert b"".join(response.streaming_content) == PDF
    assert "attachment" in response["Content-Disposition"] and "%D9%85" in response["Content-Disposition"]
    import time

    now = time.time()
    with mock.patch("django.core.signing.time.time", return_value=now + 301):
        assert error_code(anon.get(link["url"])) == "link_expired"
    assert anon.get("download/?token=forged").status_code == 403


def test_private_files_have_no_public_address(client_for, anon):
    subject = SubjectFactory()
    upload(client_for(subject.teacher), subject)
    name = SubjectFile.objects.get().file.name
    for path in (f"/media/{name}", f"/media/private/{name}", f"/media/../private/{name}"):
        assert anon.get(path).status_code in (400, 404)


def test_deleting_removes_the_stored_object(client_for, db_commit):
    subject = SubjectFactory()
    teacher = client_for(subject.teacher)
    item = upload(teacher, subject).json()["id"]
    name, storage = SubjectFile.objects.get().file.name, storages["default"]
    assert storage.exists(name)
    with db_commit():
        assert teacher.delete(f"files/{item}/").status_code == 204
    assert not storage.exists(name)


def test_lecture_must_belong_to_subject(client_for):
    subject, lecture = SubjectFactory(), LectureFactory()
    response = upload(client_for(subject.teacher), subject, lecture_id=str(lecture.pk))
    assert "lecture_id" in response.json()["error"]["fields"]


def test_bio_files(client_for, settings):
    settings.MAX_PROFILE_FILES = 1
    enrollment = EnrollmentFactory()
    client = client_for(enrollment.student)

    def add(name="cv.pdf", content=PDF):
        data = {"title": "CV", "kind": "cv", "file": SimpleUploadedFile(name, content)}
        return client.post("me/files/", data, format="multipart")

    assert add("cv.xlsx", office("xl/workbook.xml")).status_code == 400
    item = add().json()["id"]
    assert add().status_code == 409
    url = f"profile-files/{item}/download/"
    assert client.get(url).status_code == 200
    assert client_for(enrollment.subject.teacher).get(url).status_code == 200
    assert client_for(AdminFactory()).get(url).status_code == 200
    assert client_for(TeacherFactory()).get(url).status_code == 404
    assert client_for(UserFactory()).patch(f"me/files/{item}/", {"title": "x"}).status_code == 404
    assert client.patch(f"me/files/{item}/", {"title": "x"}).json()["title"] == "x"


def test_avatar(client_for, anon, db_commit):
    client = client_for(UserFactory())
    bad = client.put("me/avatar/", {"avatar": SimpleUploadedFile("a.png", PDF)}, format="multipart")
    assert bad.status_code == 400
    good = client.put("me/avatar/", {"avatar": SimpleUploadedFile("a.png", png())}, format="multipart")
    url = good.json()["profile"]["avatar_url"]
    assert anon.get(url).status_code == 200
    with db_commit():
        assert client.delete("me/avatar/").status_code == 204
    assert anon.get(url).status_code == 404


def test_orphan_cleanup_keeps_known_and_recent_files(client_for):
    subject = SubjectFactory()
    upload(client_for(subject.teacher), subject)
    storage = storages["default"]
    orphan = storage.save("subjects/x/orphan.pdf", io.BytesIO(PDF))
    assert delete_orphan_files() == 0
    old = timezone.now() + timedelta(days=2)
    with mock.patch("common.tasks.timezone.now", return_value=old):
        delete_orphan_files()
    assert not storage.exists(orphan)
    assert storage.exists(SubjectFile.objects.get().file.name)
