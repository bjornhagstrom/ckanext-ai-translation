"""The language code rule (``language_codes.py``). The same tests are in each extension that has a copy of the module."""

from ckanext.ai_translation import language_codes as codes


def test_a_code_is_written_as_ckan_writes_it():
    assert codes.normalise("pt-BR") == "pt_BR"
    assert codes.base("zh_Hant_TW") == "zh"
    assert codes.candidates("sv_SE") == ["sv_SE", "sv"]
    assert codes.candidates("sv") == ["sv"]
    assert codes.candidates("") == [""]


def test_a_regional_code_finds_its_base_language_and_a_base_language_its_one_variant():
    assert codes.match("sv_SE", ["en", "sv"]) == "sv"
    assert codes.match("sv", ["en", "sv_SE"]) == "sv_SE"
    assert codes.match("pt-BR", ["pt_BR", "en"]) == "pt_BR"
    assert codes.match("pt_BR", ["pt-BR"]) == "pt-BR"   # as the list writes it
    assert codes.match("sv_SE", ["sv_SE", "sv"]) == "sv_SE"   # itself first


def test_two_regional_variants_are_two_languages():
    assert codes.match("pt_PT", ["pt_BR"]) is None
    assert codes.match("pt", ["pt_BR", "pt_PT"]) is None   # which one is not known
    assert not codes.same("pt_PT", "pt_BR")
    assert codes.same("sv", "sv_SE") and codes.same("sv-SE", "sv")
    assert not codes.same("", "")
    assert codes.match("", ["en"]) is None


def test_a_mapping_is_read_by_the_rule():
    assert codes.lookup({"sv": "Titel", "en": "Title"}, "sv_SE") == "Titel"
    assert codes.lookup({"sv_SE": "Titel"}, "sv") == "Titel"
    assert codes.lookup({"pt_BR": "x"}, "pt_PT", "none") == "none"
    assert codes.lookup("not a mapping", "sv") is None
