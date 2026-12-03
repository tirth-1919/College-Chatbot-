import pytest

from app.services.multilingual_config import multilingual_config


@pytest.mark.parametrize("language", ["en", "hi", "gu", "hinglish"])
def test_supported_language_has_grounding_instruction_and_safe_fallback(language):
    assert multilingual_config.is_supported(language)
    assert multilingual_config.get_instruction(language)
    fallback = multilingual_config.get_fallback_message(language)
    assert fallback
    assert "BCA" not in fallback
    assert "₹" not in fallback


def test_hindi_gujarati_and_hinglish_instructions_are_not_mojibake():
    assert "हिन्दी" in multilingual_config.LANGUAGE_NAMES["hi"]
    assert "ગુજરાતી" in multilingual_config.LANGUAGE_NAMES["gu"]
    assert "देवनागरी" in multilingual_config.get_instruction("hi")
    assert "ગુજરાતીમાં" in multilingual_config.get_instruction("gu")
    assert "Latin script" in multilingual_config.get_instruction("hinglish")
