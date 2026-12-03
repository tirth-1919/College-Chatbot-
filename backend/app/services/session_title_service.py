"""Low-cost session title generation from a student's first question."""

import unicodedata


_STOP_WORDS = frozenset({
    "a", "an", "and", "are", "about", "at", "can", "could", "do", "does",
    "for", "from", "how", "i", "in", "is", "it", "me", "of", "on", "or",
    "please", "tell", "the", "this", "to", "what", "when", "where", "which",
    "who", "why", "with", "would", "you",
    "hai", "hain", "ka", "ki", "ke", "kya", "mein", "me", "mujhe", "batao",
    "kab", "kahan", "kaise", "hai", "hindi",
    "છે", "શું", "ક્યાં", "ક્યારે", "માટે", "અને", "માં", "નો", "ની", "નું",
})


def _is_word_character(character: str) -> bool:
    return unicodedata.category(character)[0] in {"L", "M", "N"}


def _extract_words(text: str) -> list[str]:
    words = []
    current = []
    for index, character in enumerate(text):
        if _is_word_character(character):
            current.append(character)
        elif (
            character in {"'", "’"}
            and current
            and index + 1 < len(text)
            and _is_word_character(text[index + 1])
        ):
            current.append(character)
        elif current:
            words.append("".join(current))
            current = []
    if current:
        words.append("".join(current))
    return words


def generate_session_title(question: str) -> str:
    """Create a concise, factual 3-5 word title without an extra AI request."""
    keywords = [
        word for word in _extract_words(question.strip())
        if word.casefold() not in _STOP_WORDS
    ]

    if not keywords:
        keywords = ["College", "Chat", "Information"]
    elif len(keywords) == 1:
        keywords.extend(["College", "Information"])
    elif len(keywords) == 2:
        keywords.append("College")

    title_words = keywords[:5]
    return " ".join(
        word if word.isupper() else word[:1].upper() + word[1:]
        for word in title_words
    )
