import os
import subprocess
from unittest.mock import patch

from django.core import mail
from django.core.management import CommandError, call_command
from django.test import TestCase

ENV = {
    "BACKUP_URL": "https://storage.test/bucket/app", "R2_ACCESS_KEY_ID": "id", "R2_SECRET_ACCESS_KEY": "s3cret",
    "BACKUP_ALERT_EMAIL": "admin@example.com",
}
run = subprocess.run


@patch.dict("os.environ", ENV)
class BackupTests(TestCase):
    def fake_run(self, args, **kwargs):
        """Stands in for pg_dump and curl. openssl is real."""
        self.assertNotIn("s3cret", str(args))
        if args[0] == self.broken:
            raise subprocess.CalledProcessError(1, args)
        if args[0] == "pg_dump":
            with open(args[-1], "wb") as dump:
                dump.write(b"personal data")
        elif args[0] == "openssl":
            return run(args, **kwargs)
        else:
            self.assertIn("s3cret", kwargs["input"])
            with open(args[args.index("--upload-file") + 1], "rb") as upload:
                self.uploaded = upload.read()
            self.assertTrue(args[-1].startswith("https://storage.test/bucket/app/20"))

    def backup(self, broken=None):
        self.broken = broken
        with patch("subprocess.run", side_effect=self.fake_run):
            call_command("backup_database", verbosity=0)

    def test_uploads_only_encrypted_data(self):
        self.backup()
        self.assertGreater(len(self.uploaded), 500)
        self.assertNotIn(b"personal data", self.uploaded)
        self.assertEqual(mail.outbox, [])

    def test_failure_is_reported(self):
        for step in ("pg_dump", "openssl", "curl"):
            with self.subTest(step=step), self.assertRaises(CommandError):
                self.backup(step)
            self.assertIn(step, mail.outbox[-1].body)
            self.assertNotIn("s3cret", mail.outbox[-1].body)

    def test_missing_settings_are_reported(self):
        with patch.dict("os.environ", {"BACKUP_URL": ""}), self.assertRaises(CommandError):
            del os.environ["BACKUP_URL"]
            self.backup()
        self.assertEqual(len(mail.outbox), 1)
