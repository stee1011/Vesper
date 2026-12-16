import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from fastapi import HTTPException

from app.api.routes import models, validate_model_access
from app.core.config import settings


class ModelAccessTests(unittest.TestCase):
    def create_db(self, entitlement=None):
        db = Mock()
        db.get.return_value = entitlement
        db.scalar.return_value = None
        db.scalars.return_value.all.return_value = []
        return db

    def test_minimax_is_listed_as_premium(self):
        db = self.create_db()

        catalog = models(db=db, user=SimpleNamespace(id=1))
        minimax = next(model for model in catalog["models"] if model["id"] == settings.minimax_model)

        self.assertEqual(minimax["tier"], "premium")

    def test_minimax_requires_the_existing_premium_entitlement(self):
        db = self.create_db()

        with self.assertRaises(HTTPException) as error:
            validate_model_access(settings.minimax_model, db, SimpleNamespace(id=1))

        self.assertEqual(error.exception.status_code, 403)

    def test_minimax_is_available_with_the_existing_premium_entitlement(self):
        db = self.create_db(entitlement=object())

        validate_model_access(settings.minimax_model, db, SimpleNamespace(id=1))

    def test_nemotron_is_listed_as_premium_with_image_support(self):
        db = self.create_db()

        catalog = models(db=db, user=SimpleNamespace(id=1))
        nemotron = next(model for model in catalog["models"] if model["id"] == settings.nemotron_model)

        self.assertEqual(nemotron["tier"], "premium")
        self.assertTrue(nemotron["supports_images"])

    def test_nemotron_requires_premium_entitlement(self):
        db = self.create_db()

        with self.assertRaises(HTTPException) as error:
            validate_model_access(settings.nemotron_model, db, SimpleNamespace(id=1))

        self.assertEqual(error.exception.status_code, 403)

    def test_nemotron_is_available_with_premium_entitlement(self):
        db = self.create_db(entitlement=object())

        validate_model_access(settings.nemotron_model, db, SimpleNamespace(id=1))


if __name__ == "__main__":
    unittest.main()
