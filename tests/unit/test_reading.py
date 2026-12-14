from synoesis.analysis.reading import stance_of, tone_of


def test_stance_requires_an_explicit_cue():
    assert stance_of("Les deux capitales ont signé un accord énergétique.") is not None
    assert stance_of("Les deux capitales ont signé un accord énergétique.").stance == "partner"
    assert stance_of("Le président a visité une usine.") is None


def test_tone_stays_neutral_without_cues():
    assert tone_of("La réunion s'est tenue mardi.").label == "neutral"
    assert tone_of("Plusieurs morts après l'attaque.").label == "negative"
