"""Language codes, one rule for all (2026-11-24).

The same file is in each of the author's extensions that compares language codes, with the same tests
(``tests/test_language_codes.py``); ckanext-actor-registry's ``language.py`` follows the same rule. Keep the copies
alike.

The rule:

- ``pt-BR`` and ``pt_BR`` are one code; CKAN writes ``pt_BR``.
- A code is looked for as itself, then as its base language: ``sv_SE`` finds ``sv``.
- A base language finds its one regional variant: ``sv`` finds ``sv_SE`` when that is the only Swedish there is.
- Two regional variants are two languages: ``pt_PT`` does not find ``pt_BR``.

So a portal whose ``ckan.locale_default`` is ``sv_SE`` and whose multilingual (ckanext-fluent) fields have the box ``sv``
reads and writes that box, and does not take Swedish for a language to translate into.
"""

from __future__ import annotations

from typing import Iterable, Mapping, Optional


def normalise(code: object) -> str:
    """``pt_BR`` for ``pt-BR``: a code as CKAN writes it."""
    return str(code or "").strip().replace("-", "_")


def base(code: object) -> str:
    """``sv`` for ``sv_SE``: the language without its region or script."""
    return normalise(code).split("_")[0].lower()


def candidates(code: object) -> list:
    """The codes to look for, in order: the code itself, then its base language."""
    code = normalise(code)
    return [code] if not code or base(code) == code else [code, base(code)]


def match(code: object, available: Iterable[object]) -> Optional[str]:
    """The code among ``available`` that stands for ``code``, as ``available`` writes it, or None (see the rule above)."""
    spelled = {}
    for item in available:
        spelled.setdefault(normalise(item), item)
    for candidate in candidates(code):
        if candidate and candidate in spelled:
            return spelled[candidate]
    code = normalise(code)
    if code and base(code) == code:
        variants = [item for key, item in spelled.items() if base(key) == code]
        if len(variants) == 1:
            return variants[0]
    return None


def same(one: object, other: object) -> bool:
    """Whether two codes stand for one language by the rule (``sv`` and ``sv_SE``; not ``pt_PT`` and ``pt_BR``)."""
    return bool(normalise(one)) and match(one, [other]) is not None


def lookup(texts: Mapping, code: object, default=None):
    """The value for ``code`` in a ``{language: value}`` mapping, by the rule, or ``default``."""
    if not isinstance(texts, Mapping):
        return default
    key = match(code, texts.keys())
    return texts[key] if key is not None else default
