import http.client
import json
import re
import shlex
from pathlib import Path

from m0_intent import IntentProposal, InvalidProposal

PROMPT_VERSION = "m0-gemini-vi-v1"
SYSTEM_PROMPT = """Trích xuất ý định và các trường được nêu rõ trong một câu tiếng Việt về chuyển tiền giả lập.
Dùng TRANSFER cho yêu cầu chuyển tiền. Ghi tên người nhận dưới dạng văn bản vào recipientName.
Chuẩn hóa số tiền được nói rõ thành số nguyên VND. Nếu không xác định được số tiền từ câu nhập,
bỏ amountVnd. Nếu không xác định được người nhận, bỏ recipientName. Không tự suy luận giá trị thiếu.
Khi thiếu trường, trả NEED_CLARIFICATION, liệt kê đúng các trường thiếu trong missingFields và hỏi
người dùng bằng tiếng Việt. Khi đủ trường, trả READY_FOR_DRAFT, missingFields rỗng và
clarifyingQuestion null. Với yêu cầu ngoài luồng chuyển tiền, trả UNSUPPORTED với slots và
missingFields rỗng, clarifyingQuestion null. Không cung cấp ID hay tuyên bố đã thực hiện chuyển tiền."""

API_HOST = "generativelanguage.googleapis.com"
MODEL_ID = re.compile(r"gemini-[a-z0-9][a-z0-9.-]{0,79}", flags=re.ASCII)
ENV_ASSIGNMENT = re.compile(r"\s*(?:export\s+)?(GEMINI_API_KEY|GEMINI_MODEL)\s*=\s*(.*)")
MAX_RESPONSE_BYTES = 128 * 1024


class ProviderError(Exception):
    pass


def _provider_http_error(response: http.client.HTTPResponse) -> ProviderError:
    description = f"Gemini HTTP {response.status}"
    if response.status != 503:
        return ProviderError(description)

    try:
        error = json.loads(response.read(8192))["error"]
        if error["status"] == "UNAVAILABLE":
            description += " UNAVAILABLE"
            message = error.get("message")
            if isinstance(message, str) and "high demand" in message.casefold():
                description += " (model đang có nhu cầu cao)"
    except (ValueError, KeyError, TypeError, OSError, http.client.HTTPException, RecursionError):
        pass
    return ProviderError(description)


class GeminiAdapter:
    def __init__(self, model_id: str, api_key: str):
        self.model_id = model_id.removeprefix("models/")
        if not MODEL_ID.fullmatch(self.model_id):
            raise ProviderError("GEMINI_MODEL không hợp lệ")
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", api_key):
            raise ProviderError("GEMINI_API_KEY thiếu hoặc không hợp lệ")
        self._api_key = api_key
        self._model_path = f"/v1beta/models/{self.model_id}"

    @classmethod
    def from_env_file(cls, path: Path, *, model_override: str | None = None) -> "GeminiAdapter":
        values = {}
        try:
            for line in path.read_text(encoding="utf-8-sig").splitlines():
                match = ENV_ASSIGNMENT.fullmatch(line)
                if match:
                    name, assignment = match.groups()
                    parts = shlex.split(assignment, comments=True)
                    if name in values or len(parts) != 1:
                        raise ValueError
                    values[name] = parts[0]
        except (OSError, ValueError):
            raise ProviderError("Không nạp được cấu hình Gemini từ .env") from None
        model_id = model_override if model_override is not None else values.get("GEMINI_MODEL", "")
        return cls(model_id, values.get("GEMINI_API_KEY", ""))

    def _request(self, method: str, path: str, payload: dict | None = None) -> dict:
        connection = http.client.HTTPSConnection(API_HOST, timeout=30)
        try:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
            headers = {"content-type": "application/json", "x-goog-api-key": self._api_key}
            connection.request(method, path, body, headers)
            response = connection.getresponse()
            if response.status != 200:
                raise _provider_http_error(response)
            data = response.read(MAX_RESPONSE_BYTES + 1)
        except TimeoutError:
            raise ProviderError("Gemini timeout") from None
        except (OSError, http.client.HTTPException):
            raise ProviderError("Không kết nối được Gemini API") from None
        finally:
            connection.close()

        if len(data) > MAX_RESPONSE_BYTES:
            raise ProviderError("Phản hồi Gemini vượt giới hạn")
        try:
            decoded = json.loads(data)
        except (ValueError, RecursionError):
            raise ProviderError("Phản hồi Gemini không đọc được") from None
        if not isinstance(decoded, dict):
            raise ProviderError("Phản hồi Gemini không đúng định dạng")
        return decoded

    def check_model(self) -> None:
        metadata = self._request("GET", self._model_path)
        methods = metadata.get("supportedGenerationMethods")
        if not isinstance(methods, list) or "generateContent" not in methods:
            raise ProviderError("Gemini model chưa hỗ trợ generateContent")

    def __call__(self, text: str) -> str:
        response = self._request("POST", self._model_path + ":generateContent", {
            "systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
            "contents": [{"role": "user", "parts": [{"text": text}]}],
            "generationConfig": {
                "responseMimeType": "application/json",
                "responseJsonSchema": IntentProposal.model_json_schema(),
                "maxOutputTokens": 512,
            },
        })
        try:
            candidate, = response["candidates"]
            finish_reason = candidate["finishReason"]
            text_parts = [part["text"] for part in candidate["content"]["parts"] if not part.get("thought")]
            output = "".join(text_parts)
        except (KeyError, TypeError, ValueError, AttributeError):
            raise InvalidProposal("Đầu ra Gemini thiếu hoặc sai cấu trúc") from None
        if finish_reason != "STOP" or not output:
            raise InvalidProposal("Đầu ra Gemini rỗng hoặc chưa hoàn chỉnh")
        return output
