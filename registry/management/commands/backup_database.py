"""Nightly encrypted copy of the database in Cloudflare R2, in a bucket that keeps data in the EU.

Set BACKUP_URL (https://<account>.eu.r2.cloudflarestorage.com/<bucket>/<app>), R2_ACCESS_KEY_ID,
R2_SECRET_ACCESS_KEY and BACKUP_ALERT_EMAIL. The bucket deletes copies after 30 days.
The server can't open the backups. Whoever has the private key restores one with:

    openssl cms -decrypt -binary -inform DER -in FILE -inkey sda-backup-key.pem -out db.dump
    pg_restore --no-owner --no-acl -d DATABASE_URL db.dump
"""
import os
import subprocess
import tempfile
from pathlib import Path

from django.core.mail import send_mail
from django.core.management.base import BaseCommand, CommandError
from django.db import connection
from django.utils import timezone

CERTIFICATE = Path(__file__).resolve().parents[2] / "backup_cert.pem"


class Command(BaseCommand):
    help = "Store an encrypted copy of the database in the EU."

    def handle(self, *args, **options):
        try:
            name = self.backup()
        except Exception as exc:
            # Tools quote their input in errors, so the email only says which step failed.
            step = Path(exc.cmd[0]).name if isinstance(exc, subprocess.SubprocessError) else type(exc).__name__
            if address := os.environ.get("BACKUP_ALERT_EMAIL"):
                send_mail(
                    "Database backup failed",
                    f"The backup of {connection.settings_dict['NAME']} failed at: {step}. See the app's logs.",
                    None, [address],
                )
            raise CommandError(f"Backup failed at: {step}") from exc
        self.stdout.write(f"Stored {name}")

    def backup(self):
        url = os.environ["BACKUP_URL"].rstrip("/")
        credentials = f"{os.environ['R2_ACCESS_KEY_ID']}:{os.environ['R2_SECRET_ACCESS_KEY']}"
        db = connection.settings_dict
        name = f"{timezone.now():%Y-%m-%dT%H%M%SZ}.dump.cms"
        with tempfile.TemporaryDirectory() as folder:
            dump, encrypted = f"{folder}/db.dump", f"{folder}/{name}"
            subprocess.run(
                ["pg_dump", "--format=custom", "--no-owner", "--no-acl", "--file", dump],
                check=True, timeout=600,
                env={**os.environ, "PGHOST": db["HOST"], "PGPORT": str(db["PORT"] or 5432), "PGUSER": db["USER"],
                     "PGPASSWORD": db["PASSWORD"], "PGDATABASE": db["NAME"], "PGSSLMODE": "require"},
            )
            subprocess.run(
                ["openssl", "cms", "-encrypt", "-binary", "-aes-256-gcm", "-outform", "DER",
                 "-in", dump, "-out", encrypted, str(CERTIFICATE)],
                check=True, timeout=600,
            )
            # The credentials go through standard input: other processes can read arguments.
            subprocess.run(
                ["curl", "--silent", "--show-error", "--fail", "--retry", "3", "--config", "-",
                 "--aws-sigv4", "aws:amz:auto:s3", "--upload-file", encrypted, f"{url}/{name}"],
                check=True, timeout=600, input=f'user = "{credentials}"\n', text=True,
            )
        return name
