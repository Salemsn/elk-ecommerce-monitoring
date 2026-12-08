"""Recherche plein texte bilingue : « paiement » et « payment » donnent le même résultat."""
from app.services.search import build_query
from app.services.text_search import expand_query, synonyms


def _sqs(q):
    return build_query({"q": q})["bool"]["must"][0]["simple_query_string"]["query"]


def test_french_and_english_words_are_equivalent():
    fr, en = expand_query("paiement")[0], expand_query("payment")[0]
    assert "payment" in fr and "paiement" in en
    assert set(fr.strip("()").split(" | ")) == set(en.strip("()").split(" | "))   # même ensemble de mots


def test_accents_case_and_plural_are_ignored():
    assert "failed" in synonyms("Échec") and "failed" in synonyms("echec")
    assert "payment" in synonyms("paiements") and "cart" in synonyms("Paniers")


def test_stopwords_phrases_ids_and_negation():
    q = expand_query('Échec de connexion -timeout "payment failed" ORD-100307')[0]
    assert " de " not in q and "login" in q
    assert "-(timeout |" in q and '"payment failed"' in q and "ORD-100307" in q


def test_typo_tolerance_and_multiword():
    assert expand_query("paymnet")[0] == "(paymnet | paymnet~1)"
    assert "database" in expand_query("erreur base de données")[0]


def test_search_api_uses_expansion(admin_client):
    assert "payment" in _sqs("paiement échoué") and "failed" in _sqs("paiement échoué")
    r = admin_client.get("/api/v1/logs?q=paiement").json
    assert r["expansions"][0]["term"] == "paiement" and "payment" in r["expansions"][0]["synonyms"]
