from katib import language
from katib.textnorm import numbers_in, tokens


def test_darija_latin_is_not_msa():
    primary, _ = language.detect("Yes, I'll book the venue. Bch n3awedhom.", None)
    assert primary in ("en", "aeb")
    primary, _ = language.detect("Maandich idée, ghodwa nchoufou", "ar")
    assert primary == "aeb", "Latin-script darija must never be tagged as Arabic (MSA)"


def test_code_switching_reports_other_languages():
    primary, others = language.detect("That's too close lyoum. The venue needs more notice.", None)
    assert primary == "en"
    assert "aeb" in others


def test_french_and_english():
    assert language.detect("Bonjour à tous. La première question est la date.", None)[0] == "fr"
    assert language.detect("Let's cap catering at three hundred dinars.", None)[0] == "en"


def test_arabic_script_darija_transliteration():
    text = "كان تعطينا API key متاع كلود"
    assert language.script_of(text) == "arabic"
    latin = language.transliterate_arabic(text)
    assert "API" in latin and language.script_of(latin) != "arabic"


def test_dominant_language_shares():
    segs = [{"lang": "en", "t_start": 0, "t_end": 10, "text": "a"}, {"lang": "fr", "t_start": 10, "t_end": 13, "text": "b"}]
    dom, shares = language.dominant(segs)
    assert dom == "en" and shares["en"] > shares["fr"]


def test_arabizi_words_stay_whole():
    norms = [t.norm for t in tokens("Bch n3awedhom")]
    assert "n3awedhom" in norms


def test_number_words_normalised_across_languages():
    assert "300" in numbers_in("three hundred dinars")
    assert "22" in numbers_in("le vingt-deux novembre")
    assert "20" in numbers_in("November twentieth")
