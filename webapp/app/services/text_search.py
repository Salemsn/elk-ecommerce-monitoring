"""Recherche plein texte bilingue : « paiement » trouve aussi « payment » (et inversement).

Les messages de logs sont en anglais technique, les utilisateurs écrivent souvent en français.
Avant d'envoyer la recherche à Elasticsearch, chaque mot est remplacé par son groupe de
synonymes français / anglais :

    paiement échoué   →   (paiement | payment | payments …) (failed | échec | échoué …)

On ajoute aussi :
- l'insensibilité aux accents et aux majuscules (« echec » = « Échec ») ;
- le singulier / pluriel simple (« paiements » → « paiement ») ;
- la tolérance aux fautes de frappe (« paymnet » → payment) pour les mots de 5 lettres et plus.
Les phrases entre guillemets et les opérateurs (|, -, *, parenthèses) sont conservés tels quels.
"""
import re
import unicodedata

# Chaque ligne = un groupe de mots équivalents (français et anglais). Un mot peut appartenir
# à plusieurs groupes (« connexion » = login et connection).
SYNONYM_GROUPS = [
    ["paiement", "payment", "payer", "pay", "réglement", "règlement"],
    ["panier", "cart", "basket", "caddie"],
    ["commande", "order", "achat", "purchase"],
    ["échec", "échoué", "échouée", "failed", "failure", "fail", "raté"],
    ["erreur", "error", "bug", "panne"],
    ["timeout", "délai", "expiré", "expiration"],
    ["connexion", "login", "authentification", "identification"],
    ["connexion", "connection", "connect"],
    ["fraude", "fraud", "frauduleux", "frauduleuse", "arnaque"],
    ["produit", "product", "article", "item"],
    ["lent", "lente", "lenteur", "slow", "latence", "latency"],
    ["banque", "bancaire", "bank"],
    ["carte", "card", "cb"],
    ["remboursement", "rembourser", "remboursé", "refund", "refunded"],
    ["refusé", "refusée", "refus", "declined", "rejected", "rejet"],
    ["bloqué", "bloquée", "blocage", "blocked", "block"],
    ["indisponible", "indisponibilité", "unavailable", "down"],
    ["bdd", "database", "db"],
    ["abandon", "abandonné", "abandonnée", "abandoned"],
    ["stock", "inventaire", "inventory"],
    ["jeton", "token"],
    ["consulté", "consultée", "vu", "vue", "viewed", "view"],
    ["créé", "créée", "created", "create"],
    ["réponse", "response"],
    ["invalide", "invalid", "incorrect"],
    ["insuffisant", "insuffisante", "insufficient"],
    ["fonds", "funds", "solde"],
    ["émetteur", "issuer"],
    ["passerelle", "gateway"],
    ["validation", "checkout", "caisse"],
    ["ajouté", "ajoutée", "ajout", "added", "add"],
    ["accueil", "home"],
    ["page", "page"],
    ["vérification", "verification", "contrôle"],
    ["signature", "signature"],
    ["cache", "cache"],
    ["livraison", "delivery", "shipping"],
    ["client", "customer", "user", "utilisateur"],
    ["service", "service"],
    ["serveur", "server", "upstream"],
]


def normalize(word):
    """Minuscules et sans accents : « Échoué » → « echoue »."""
    word = unicodedata.normalize("NFKD", word.lower())
    return "".join(c for c in word if not unicodedata.combining(c))


_INDEX = {}
for _group in SYNONYM_GROUPS:
    for _w in _group:
        _INDEX.setdefault(normalize(_w), set()).update(_group)


def synonyms(word):
    """Synonymes d'un mot (sans lui-même), avec gestion simple du pluriel."""
    key = normalize(word)
    found = _INDEX.get(key)
    if found is None and len(key) > 3 and key.endswith(("s", "x")):
        found = _INDEX.get(key[:-1])           # paiements → paiement, failures → failure
    if not found:
        return []
    out = set(found)
    out |= {w + "s" for w in found                      # payments, orders, paniers…
            if re.fullmatch(r"[a-z]+", w) and len(w) > 3 and not w.endswith(("s", "x", "ed", "ing", "y"))}
    out.discard(word.lower())
    return sorted(out, key=lambda w: (normalize(w) != w, w))   # anglais / sans accent d'abord


# Petits mots ignorés (« échec de connexion » = « échec connexion »), sinon ils seraient obligatoires
STOPWORDS = {normalize(w) for w in (
    "de du des la le les l d un une et ou en à au aux pour par sur dans avec sans est a "
    "the of for on in an and or to with at by is was").split()}


# Phrase entre guillemets | opérateur ou parenthèse | mot
_TOKEN = re.compile(r'"[^"]*"|[()|+]|-?[^\s()|+"]+')


def expand_query(q):
    """Réécrit la recherche de l'utilisateur. Renvoie (requête réécrite, liste des extensions)."""
    if not q or not q.strip():
        return q, []
    q = re.sub(r"(?i)base\s+de\s+donn[ée]es", "bdd", q)  # expression française en plusieurs mots
    parts, expansions = [], []
    for token in _TOKEN.findall(q):
        word, neg = (token[1:], "-") if token.startswith("-") and len(token) > 1 else (token, "")
        if token.startswith('"') or token in "()|+" or not re.search(r"\w", word) \
                or any(c in word for c in "*~\\") or re.search(r"\d", word):
            parts.append(token)                    # phrase, opérateur, identifiant (ORD-100307)…
            continue
        if normalize(word) in STOPWORDS and not neg:
            continue                               # mot vide : ignoré
        syns = synonyms(word)
        if syns:
            terms = [word] + syns
            parts.append(f"{neg}({' | '.join(terms)})")
            expansions.append({"term": word, "synonyms": syns, "type": "synonymes"})
        elif len(normalize(word)) >= 5:
            parts.append(f"{neg}({word} | {word}~1)")  # tolérance d'une faute de frappe
            expansions.append({"term": word, "synonyms": [], "type": "fautes de frappe tolérées"})
        else:
            parts.append(token)
    return (" ".join(parts) or q), expansions
