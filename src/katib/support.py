"""Does a sentence written by the model say something the verified notes also say?

``check_text`` already refuses numbers and people that are absent from the notes. That
is not enough: with few or no notes the model filled the gap with typical meeting
content ("a financial report must be sent to management") that names nobody and states
no number. Here the content words of a sentence are compared with the words of the
notes, by word stem so that conjugation and plurals do not matter. A sentence most of
whose content words appear nowhere in the notes is not supported.
"""

from __future__ import annotations

import re

from .textnorm import MONTHS, fold, norm_list

_WORD = re.compile(r"[^\W\d_]+", re.UNICODE)
_STEM = 5

# Words that describe a meeting or its minutes, or link clauses: neither facts nor support.
_GENERIC = """
reunion reunions meeting meetings recording enregistrement participants participant intervenant intervenants
speaker speakers personne personnes people person someone somebody quelqu equipe team groupe group everyone
discussion discussions discuter discute discutent discussed discuss echange echanger conversation
parle parler parlent talk talks talked speaking evoque evoquer evoquent aborde aborder abordent mention mentionne mentioned
porte porter concerne concerner concern concerns about sujet sujets topic topics theme themes point points
question questions decision decisions decide decider decided action actions tache taches task tasks item items
resume summary compte rendu minutes brouillon draft notes note important importance principal principale main key
explique expliquer explains explain indique indiquer precise preciser souligne souligner affirme affirmer
says said dire disent stated state states selon according estime pense penser thinks think believes
faut falloir doit doivent devoir must should need needs besoin necessaire necessary
faire fait font avoir ayant etre sont etait etaient sera seront avait ont been being were have
prendre prise prises pris taken made make done effectuer realiser realise
aucun aucune none without sans avec entre pendant durant during lors avant apres before after ensuite then puis
cette cela celui celle ceux leurs leur notre votre their there these those this that which dont quel quelle
plusieurs certains certaines some several various divers diverses different differents differentes
autre autres other others egalement aussi also ainsi encore toujours still ouvert ouverte ouvertes open
reste restent remain remains suite following suivant suivante next prochain prochaine derniere dernier last
notamment comme pour dans mais plus moins tres bien when where while quand comment pourquoi because parce
premier premiere first second nouveau nouvelle ensemble together exprime exprimer lieu place part partie
semble semblent seems appears peut peuvent pouvoir could would peut-etre possible
voir savoir mettre donner veut veulent wants vouloir souhaite souhaiter
""".split()
GENERIC = {fold(w)[:_STEM] for w in _GENERIC}


def stems(text: str) -> set[str]:
    out = set()
    for word in _WORD.findall(fold(text or "").replace("'", " ")):
        if "\u0600" <= word[0] <= "\u06ff":
            word = word.removeprefix("ال")
            if len(word) >= 3:
                out.add(word[:4])
        elif len(word) >= 4:
            out.add(word[:_STEM])
    return out


def content_stems(text: str) -> set[str]:
    return {s for s in stems(text) if s not in GENERIC}


def unsupported_words(sentence: str, source: str | set[str]) -> list[str]:
    """Content stems of ``sentence`` found nowhere in ``source``, when they are too many
    for the sentence to be a restatement of it; [] when the sentence is supported."""
    known = source if isinstance(source, set) else stems(source)
    words = content_stems(sentence)
    if not words:
        return []
    missing = {w for w in words if w not in known and not any(k.startswith(w[:4]) for k in known)}
    if len(missing) == len(words):
        return sorted(missing)
    return sorted(missing) if len(missing) >= 3 and len(missing) / len(words) > 0.6 else []


def is_generic(sentence: str) -> bool:
    """True for a sentence that carries no content of its own ("A discussion took place")."""
    return not content_stems(sentence)


def months_in(text: str) -> set[int]:
    """Months named next to a day number ("le vingt novembre", "March 3rd"); "may" and
    "mars" alone are ordinary words."""
    norms = norm_list(text)
    found = set()
    for i, word in enumerate(norms):
        if word in MONTHS:
            near = [norms[j] for j in (i - 2, i - 1, i + 1) if 0 <= j < len(norms)]
            if any(n.isdigit() for n in near):
                found.add(MONTHS[word])
    return found
