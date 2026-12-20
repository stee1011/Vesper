import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from fastapi import HTTPException

from app.api.routes import models, validate_model_access
from app.core.config import settings
from app.core.model_registry import (
    google_model_options,
    groq_model_options,
    is_google_model,
    is_groq_model,
    supports_images,
)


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

    def test_gemini_is_listed_as_premium_with_image_support(self):
        db = self.create_db()

        catalog = models(db=db, user=SimpleNamespace(id=1))
        gemini = next(model for model in catalog["models"] if model["id"] == settings.gemini_model)

        self.assertEqual(gemini["tier"], "premium")
        self.assertTrue(gemini["supports_images"])
        self.assertTrue(supports_images(db, settings.gemini_model))

    def test_function_calling_gemini_variants_use_the_existing_premium_catalog(self):
        db = self.create_db()
        catalog = models(db=db, user=SimpleNamespace(id=1))
        available_ids = {model["id"] for model in catalog["models"]}
        expected_ids = {
            "gemini-4-hydrogen",
            "gemini-4-neon",
            "gemini-4-carbon",
            "gemini-helium",
            "gemma-4-26b-a4b-it",
            "gemma-4-31b-it",
        }

        self.assertTrue(expected_ids.issubset(available_ids))
        self.assertTrue(all(is_google_model(model_id) for model_id in expected_ids))
        self.assertTrue(all(supports_images(db, model_id) for model_id in expected_ids))
        self.assertTrue(
            all(
                next(model for model in catalog["models"] if model["id"] == model_id)["tier"]
                == "premium"
                for model_id in expected_ids
            )
        )
        option_ids = [model["id"] for model in google_model_options()]
        self.assertEqual(len(option_ids), len(set(option_ids)))

        with self.assertRaises(HTTPException) as error:
            validate_model_access("gemini-4-hydrogen", db, SimpleNamespace(id=1))
        self.assertEqual(error.exception.status_code, 403)
        validate_model_access(
            "gemini-4-hydrogen",
            self.create_db(entitlement=object()),
            SimpleNamespace(id=1),
        )

    def test_groq_model_is_listed_as_premium_and_text_only(self):
        db = self.create_db()
        catalog = models(db=db, user=SimpleNamespace(id=1))
        groq = next(model for model in catalog["models"] if model["id"] == settings.groq_model)

        self.assertEqual(groq["tier"], "premium")
        self.assertFalse(groq["supports_images"])
        self.assertFalse(supports_images(db, settings.groq_model))
        self.assertTrue(is_groq_model(settings.groq_model))
        self.assertEqual(groq_model_options()[0]["id"], settings.groq_model)

        with self.assertRaises(HTTPException) as error:
            validate_model_access(settings.groq_model, db, SimpleNamespace(id=1))
        self.assertEqual(error.exception.status_code, 403)
        validate_model_access(
            settings.groq_model,
            self.create_db(entitlement=object()),
            SimpleNamespace(id=1),
        )

    def test_gemini_requires_and_accepts_the_existing_premium_entitlement(self):
        with self.assertRaises(HTTPException) as error:
            validate_model_access(settings.gemini_model, self.create_db(), SimpleNamespace(id=1))

        self.assertEqual(error.exception.status_code, 403)
        validate_model_access(
            settings.gemini_model,
            self.create_db(entitlement=object()),
            SimpleNamespace(id=1),
        )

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
