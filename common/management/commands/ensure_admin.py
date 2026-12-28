import os
import secrets
from pathlib import Path

from django.core.management.base import BaseCommand

from accounts.models import Role, User


class Command(BaseCommand):
    help = "Create the first admin if the platform has none. Safe to run on every start."

    def handle(self, *args, **options):
        if User.objects.filter(role=Role.ADMIN).exists():
            return
        email = os.environ.get("ADMIN_EMAIL") or "admin@example.com"
        password = os.environ.get("ADMIN_PASSWORD")
        User.objects.create_superuser(email, password or self.generate(), full_name="مدير المنصة")
        self.stdout.write(f"Created the first admin: {email}")

    def generate(self):
        password = secrets.token_urlsafe(16)
        path = Path(os.environ.get("SECRETS_DIR", "/run/courses")) / "admin_password"
        path.touch(mode=0o600)
        path.write_text(password + "\n")
        self.stdout.write(f"The generated password was saved to {path} inside the api container.")
        return password
