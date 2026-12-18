import unittest
from unittest.mock import patch

from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.api.developer_routes import (
    create_shared_skill,
    delete_shared_skill,
    list_shared_skills,
    update_shared_skill,
)
from app.core.config import settings
from app.models.database import Base, SharedSkill, User
from app.schemas.schemas import SharedSkillCreate, SharedSkillUpdate


class DeveloperSharedSkillTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine)
        self.developer = User(
            username="skilldeveloper",
            email="developer@example.com",
            password_hash="hash",
        )
        self.viewer = User(
            username="skillviewer",
            email="viewer@example.com",
            password_hash="hash",
        )
        self.db.add_all([self.developer, self.viewer])
        self.db.commit()
        self.config = patch.object(settings, "developer_email", "developer@example.com")
        self.config.start()

    def tearDown(self):
        self.config.stop()
        self.db.close()
        self.engine.dispose()

    def test_developer_can_create_edit_disable_list_and_delete_shared_skills(self):
        created = create_shared_skill(
            SharedSkillCreate(
                name="  Data review  ",
                description="  Inspect a dataset carefully.  ",
                content="  Read the schema, validate the inputs, then summarize.  ",
            ),
            self.db,
            self.developer,
        )
        original_description = created.description
        original_enabled = created.enabled
        updated = update_shared_skill(
            created.id,
            SharedSkillUpdate(name=None, enabled=False, description="Revised guidance"),
            self.db,
            self.developer,
        )
        listed = list_shared_skills(self.db, self.developer)
        delete_shared_skill(created.id, self.db, self.developer)

        self.assertEqual(created.name, "Data review")
        self.assertEqual(original_description, "Inspect a dataset carefully.")
        self.assertEqual(created.content, "Read the schema, validate the inputs, then summarize.")
        self.assertTrue(original_enabled)
        self.assertFalse(updated.enabled)
        self.assertEqual(updated.description, "Revised guidance")
        self.assertEqual([skill.id for skill in listed], [created.id])
        self.assertIsNone(self.db.get(SharedSkill, created.id))

    def test_only_developers_can_manage_shared_skills(self):
        with self.assertRaises(HTTPException) as error:
            list_shared_skills(self.db, self.viewer)
        self.assertEqual(error.exception.status_code, 403)

        with self.assertRaises(HTTPException) as error:
            create_shared_skill(
                SharedSkillCreate(name="Unauthorized", content="Do not create this."),
                self.db,
                self.viewer,
            )
        self.assertEqual(error.exception.status_code, 403)

    def test_shared_skill_names_are_unique_without_case_sensitivity(self):
        create_shared_skill(
            SharedSkillCreate(name="Map review", content="Inspect geometry and CRS."),
            self.db,
            self.developer,
        )
        with self.assertRaises(HTTPException) as error:
            create_shared_skill(
                SharedSkillCreate(name="map REVIEW", content="Duplicate skill."),
                self.db,
                self.developer,
            )
        self.assertEqual(error.exception.status_code, 409)

    def test_skill_content_and_name_cannot_be_blank(self):
        with self.assertRaises(ValueError):
            SharedSkillCreate(name=" ", content="Some instructions")
        with self.assertRaises(ValueError):
            SharedSkillCreate(name="Valid name", content="  ")

    def test_long_skill_content_is_accepted_up_to_the_configured_limit(self):
        content = "x" * 30_000
        skill = SharedSkillCreate(name="Long instructions", content=content)
        self.assertEqual(len(skill.content), 30_000)

        with self.assertRaises(ValueError):
            SharedSkillCreate(name="Too long", content="x" * 40_001)


if __name__ == "__main__":
    unittest.main()
