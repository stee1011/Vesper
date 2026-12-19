import unittest

import nbformat
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.api.python_routes import executions, export_notebook
from app.models.database import Base, Conversation, PythonExecution, User


class PythonExecutionVisibilityTests(unittest.TestCase):
    def test_history_and_notebook_include_only_assistant_executions(self):
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(engine)
        with Session(engine) as db:
            user = User(username="tester", email="tester@example.com", password_hash="hash")
            db.add(user)
            db.flush()
            conversation = Conversation(user_id=user.id)
            db.add(conversation)
            db.flush()
            db.add_all([
                PythonExecution(
                    id="assistant-execution",
                    conversation_id=conversation.id,
                    code="print('assistant')",
                    source="assistant",
                    status="complete",
                    outputs="[]",
                ),
                PythonExecution(
                    id="user-execution",
                    conversation_id=conversation.id,
                    code="print('user')",
                    source="user",
                    status="complete",
                    outputs="[]",
                ),
                PythonExecution(
                    id="r-execution",
                    conversation_id=conversation.id,
                    code="print('R')",
                    language="r",
                    source="assistant",
                    status="complete",
                    outputs="[]",
                ),
                PythonExecution(
                    id="legacy-execution",
                    conversation_id=conversation.id,
                    code="print('legacy')",
                    source="legacy",
                    status="complete",
                    outputs="[]",
                ),
            ])
            db.commit()

            history = executions(conversation.id, db, user)
            notebook_response = export_notebook(conversation.id, db, user)

        notebook = nbformat.reads(notebook_response.body.decode("utf-8"), as_version=4)
        self.assertEqual(
            [item["id"] for item in history],
            ["assistant-execution", "r-execution"],
        )
        self.assertEqual(history[1]["language"], "r")
        self.assertEqual([cell.source for cell in notebook.cells], ["print('assistant')"])


if __name__ == "__main__":
    unittest.main()
