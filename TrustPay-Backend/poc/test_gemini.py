import http.client
import unittest
from unittest.mock import Mock, patch

from gemini import GeminiAdapter, ProviderError
from m0_intent import process_turn


class GeminiProviderErrorTest(unittest.TestCase):
    def test_http_failure_stops_before_draft_and_reports_safe_details(self):
        adapter = GeminiAdapter("gemini-test", "synthetic-key")
        cases = (
            (
                503,
                b'{"error":{"status":"UNAVAILABLE","message":"High demand. Internal detail."}}',
                "Gemini HTTP 503 UNAVAILABLE (model đang có nhu cầu cao)",
            ),
            (503, b"invalid JSON", "Gemini HTTP 503"),
            (503, http.client.IncompleteRead(b""), "Gemini HTTP 503"),
            (403, b'{"error":{"status":"PERMISSION_DENIED"}}', "Gemini HTTP 403"),
        )

        for status, body, expected_message in cases:
            with self.subTest(status=status, expected_message=expected_message), patch(
                "gemini.http.client.HTTPSConnection"
            ) as https:
                connection = https.return_value
                response = connection.getresponse.return_value
                response.status = status
                if isinstance(body, Exception):
                    response.read.side_effect = body
                else:
                    response.read.return_value = body
                draft = Mock()

                with self.assertRaises(ProviderError) as error:
                    process_turn("Chuyển cho An 50 nghìn", adapter, draft)

                self.assertEqual(str(error.exception), expected_message)
                draft.assert_not_called()
                connection.request.assert_called_once()
                connection.close.assert_called_once()
