import unittest

from app.core.model_requests import apply_model_overrides, normalize_gemini_tool_schemas
from app.schemas.schemas import SettingsUpdate


class ModelRequestTests(unittest.TestCase):
    def test_gemini_tool_schema_normalizes_union_types_without_mutating_original(self):
        tools = [
            {
                "type": "function",
                "function": {
                    "name": "generate_document",
                    "parameters": {
                        "properties": {
                            "rows": {
                                "items": {
                                    "type": ["string", "number", "boolean", "null"]
                                }
                            }
                        }
                    },
                },
            }
        ]

        normalized = normalize_gemini_tool_schemas(tools)

        self.assertEqual(
            normalized[0]["function"]["parameters"]["properties"]["rows"]["items"]["anyOf"],
            [
                {"type": "string"},
                {"type": "number"},
                {"type": "boolean"},
                {"type": "null"},
            ],
        )
        self.assertEqual(
            tools[0]["function"]["parameters"]["properties"]["rows"]["items"]["type"],
            ["string", "number", "boolean", "null"],
        )

    def test_minimax_uses_its_requested_parameters_without_reasoning_effort(self):
        body = {"max_tokens": 1024, "top_p": 1.0, "stream": True}

        apply_model_overrides(body, "minimax", "premium", "minimax", "high")

        self.assertEqual(body["max_tokens"], 16384)
        self.assertEqual(body["seed"], 0)
        self.assertEqual(body["top_p"], 0.95)
        self.assertNotIn("reasoning_effort", body)

    def test_other_standard_models_keep_reasoning_effort(self):
        body = {"max_tokens": 1024}

        apply_model_overrides(body, "inkling", "premium", "minimax", "low")

        self.assertEqual(body["reasoning_effort"], "low")
        self.assertNotIn("seed", body)

    def test_premium_model_keeps_step5_parameters(self):
        body = {"max_tokens": 4096}

        apply_model_overrides(body, "premium", "premium", "minimax", "high")

        self.assertEqual(body["frequency_penalty"], 0)
        self.assertEqual(body["presence_penalty"], 0)
        self.assertNotIn("reasoning_effort", body)

    def test_nemotron_uses_documented_output_budget_and_reasoning_effort(self):
        body = {"max_tokens": 4096}

        apply_model_overrides(body, "nemotron", "premium", "minimax", "medium", "nemotron")

        self.assertEqual(body["max_tokens"], 16384)
        self.assertEqual(body["reasoning_effort"], "medium")

    def test_settings_accept_sixteen_thousand_tokens(self):
        settings = SettingsUpdate(max_tokens=16384, reasoning_effort="medium")

        self.assertEqual(settings.max_tokens, 16384)
        self.assertEqual(settings.reasoning_effort, "medium")

        with self.assertRaises(ValueError):
            SettingsUpdate(max_tokens=16385)


if __name__ == "__main__":
    unittest.main()
