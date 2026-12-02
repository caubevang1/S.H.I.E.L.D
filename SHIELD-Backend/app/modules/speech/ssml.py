from xml.sax.saxutils import escape

VIETNAMESE_VOICE = "vi-VN-HoaiMyNeural"


def format_vnd_vi(amount_vnd: int) -> str:
    """Format integer VND with Vietnamese thousands dots (e.g. 1.250.000)."""
    return f"{amount_vnd:,}".replace(",", ".")


def build_safe_ssml(speech_text: str, *, voice_id: str = VIETNAMESE_VOICE) -> str:
    escaped_text = escape(speech_text, {'"': "&quot;", "'": "&apos;"})
    return (
        '<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" xml:lang="vi-VN">'
        f'<voice name="{escape(voice_id)}">{escaped_text}</voice></speak>'
    )
