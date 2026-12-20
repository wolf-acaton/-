"""בדיקות לאישיו #130: בלי AKLIMA_SECRET אי אפשר להתחבר, והשרת לא עולה בכלל."""

import asyncio
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from auth.tokens import SECRET_ENV, MissingSecret, _secret, create_token, read_token
from db.seed import seed


class TestLoginSecret(unittest.TestCase):
    def setUp(self):
        self.old = os.environ.get(SECRET_ENV)

    def tearDown(self):
        if self.old is None:
            os.environ.pop(SECRET_ENV, None)
        else:
            os.environ[SECRET_ENV] = self.old

    def test_no_secret_raises(self):
        os.environ.pop(SECRET_ENV, None)
        with self.assertRaises(MissingSecret):
            _secret()

    def test_empty_secret_also_raises(self):
        os.environ[SECRET_ENV] = ""
        with self.assertRaises(MissingSecret):
            _secret()

    def test_with_secret_creates_a_valid_token(self):
        os.environ[SECRET_ENV] = "some-long-secret"
        token = create_token(42)
        self.assertEqual(read_token(token), 42)

    def test_different_secrets_reject_each_others_tokens(self):
        os.environ[SECRET_ENV] = "secret-a"
        token = create_token(1)
        os.environ[SECRET_ENV] = "secret-b"
        self.assertIsNone(read_token(token))

    def test_server_refuses_to_start_without_the_secret(self):
        os.environ.pop(SECRET_ENV, None)
        from main import app, lifespan

        async def boot():
            async with lifespan(app):
                pass

        with self.assertRaises(SystemExit):
            asyncio.run(boot())

    def test_server_starts_fine_with_the_secret(self):
        os.environ[SECRET_ENV] = "some-long-secret"
        # מסד זמני משלה, כדי לא לגעת ב-aklima.db האמיתי של המכונה (לוקחת upgrade() על מסד זר)
        tmp = tempfile.mkdtemp()
        old_db = os.environ.get("AKLIMA_DB")
        try:
            path, _ = seed(Path(tmp) / "test.db", data="demo", lessons_date="2026-12-17")
            os.environ["AKLIMA_DB"] = str(path)
            from main import app, lifespan

            async def boot():
                async with lifespan(app):
                    pass

            asyncio.run(boot())  # לא זורק
        finally:
            if old_db is None:
                os.environ.pop("AKLIMA_DB", None)
            else:
                os.environ["AKLIMA_DB"] = old_db
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
