from app.services.domain_query_normalizer import normalize_domain_query


def test_normalizes_common_college_terms_and_preserves_case():
    normalized, corrections = normalize_domain_query(
        "ADMISSON and Hostle admission details"
    )

    assert normalized == "ADMISSION and Hostel admission details"
    assert corrections == [("ADMISSON", "ADMISSION"), ("Hostle", "Hostel")]


def test_corrects_latin_terms_in_mixed_language_without_touching_native_script():
    query = "ગુજરાતી text: hostle ની fees શું છે?"

    normalized, corrections = normalize_domain_query(query)

    assert normalized == "ગુજરાતી text: hostel ની fees શું છે?"
    assert corrections == [("hostle", "hostel")]


def test_leaves_unknown_and_valid_words_unchanged():
    query = "The student is hostile, and asked about an unknown typo."

    normalized, corrections = normalize_domain_query(query)

    assert normalized == query
    assert corrections == []


def test_empty_query_is_unchanged():
    assert normalize_domain_query("") == ("", [])
