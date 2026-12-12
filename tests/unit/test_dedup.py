from __future__ import annotations

import uuid

from synoesis.processing.dedup import (
    DedupIndex,
    content_hash,
    detect_wire_agency,
    make_minhash,
    minhash_from_bytes,
    minhash_to_bytes,
)

DISPATCH = (
    "ALGER (AFP) - Le gouvernement algérien a annoncé jeudi un vaste programme de dessalement "
    "de l'eau de mer pour faire face à la sécheresse qui frappe l'ouest du pays depuis trois ans. "
    "Cinq nouvelles stations doivent entrer en service d'ici 2028, selon le ministre de "
    "l'Hydraulique, qui a précisé que le coût total dépasserait deux milliards de dollars."
)
REWRITTEN = (
    "Alger, 11 déc. 2026 (AFP) - Le gouvernement algérien a annoncé jeudi un programme de "
    "dessalement de l'eau de mer pour faire face à la sécheresse qui touche l'ouest du pays depuis "
    "trois ans. Cinq stations doivent entrer en service d'ici 2028, a indiqué le ministre de "
    "l'Hydraulique. Le coût total dépasserait deux milliards de dollars, selon la même source."
)
UNRELATED = (
    "TOKYO (Kyodo) - La Banque du Japon a maintenu ses taux inchangés vendredi, citant "
    "l'incertitude sur les salaires et la consommation des ménages au premier trimestre, alors que "
    "le yen reste faible face au dollar et que l'inflation sous-jacente ralentit progressivement."
)


def test_exact_fingerprint_ignores_case_and_spacing() -> None:
    assert content_hash("Titre", "Un  texte\nidentique.") == content_hash(
        "titre", "un texte identique"
    )
    assert content_hash("Titre", "Un texte") != content_hash("Titre", "Un autre texte")


def test_reworded_wire_dispatch_joins_the_same_origin() -> None:
    index = DedupIndex(near_dup_threshold=0.5, wire_threshold=0.25)
    original_id, cluster = uuid.uuid4(), uuid.uuid4()
    mh = make_minhash(DISPATCH)
    assert mh is not None
    index.add(original_id, cluster, mh, detect_wire_agency(DISPATCH))

    rewritten = make_minhash(REWRITTEN)
    assert rewritten is not None
    match = index.match(rewritten, detect_wire_agency(REWRITTEN))
    assert match is not None and match.origin_cluster_id == cluster

    other = make_minhash(UNRELATED)
    assert other is not None
    assert index.match(other, detect_wire_agency(UNRELATED)) is None


def test_minhash_roundtrip_and_short_texts() -> None:
    mh = make_minhash(DISPATCH)
    assert mh is not None
    assert minhash_from_bytes(minhash_to_bytes(mh)).jaccard(mh) == 1.0
    assert make_minhash("Trop court") is None
    assert detect_wire_agency("WASHINGTON (Reuters) - ...") == "Reuters"
