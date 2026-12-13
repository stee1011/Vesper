import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from fastapi import HTTPException

from app.api.routes import models, validate_model_access
from app.core.config import settings


class ModelAccessTests(unittest.TestCase):
    def test_minimax_is_listed_as_premium(self):
        db = Mock()
        db.get.return_value = None

        catalog = models(db=db, user=SimpleNamespace(id=1))
        minimax = next(model for model in catalog["models"] if model["id"] == settings.minimax_model)

        self.assertEqual(minimax["tier"], "premium")

    def test_minimax_requires_the_existing_premium_entitlement(self):
        db = Mock()
        db.get.return_value = None

        with self.assertRaises(HTTPException) as error:
            validate_model_access(settings.minimax_model, db, SimpleNamespace(id=1))

        self.assertEqual(error.exception.status_code, 403)

    def test_minimax_is_available_with_the_existing_premium_entitlement(self):
        db = Mock()
        db.get.return_value = object()

        validate_model_access(settings.minimax_model, db, SimpleNamespace(id=1))


if __name__ == "__main__":
    unittest.main()
