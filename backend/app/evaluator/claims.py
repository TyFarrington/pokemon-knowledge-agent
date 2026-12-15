"""Atomic factual claim extraction (layer L4). Deterministic, no model.

An answer is split into sentences (and clauses), entity mentions are tagged from a lexicon built
from reference.db, and sentence patterns turn them into typed claims. "It ..." sentences refer
back to the last subject. A sentence that names an entity or states a number but matches no
pattern becomes an `unparsed` claim: it is counted (verdict unknown) rather than dropped, so an
extraction miss lowers coverage instead of inflating accuracy.
"""

import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

from app.evaluator.facts import Facts

EXTRACTOR_VERSION = "claims-v3"  # v2: headings, "Label: value" bullets, tables, lists under a field
# v3: numbered lists, several Pokémon as one subject, move lists with notes, flinch, no duplicates

STAT_WORDS = {
    "hp": "hp",
    "hit points": "hp",
    "attack": "attack",
    "atk": "attack",
    "defense": "defense",
    "defence": "defense",
    "def": "defense",
    "special attack": "special_attack",
    "sp atk": "special_attack",
    "sp. atk": "special_attack",
    "spatk": "special_attack",
    "special defense": "special_defense",
    "special defence": "special_defense",
    "sp def": "special_defense",
    "sp. def": "special_defense",
    "spdef": "special_defense",
    "speed": "speed",
    "spe": "speed",
}
STAT_RE = "|".join(sorted((re.escape(k) for k in STAT_WORDS), key=len, reverse=True))
COMPARE_WORDS = {
    "faster": ("speed", 1),
    "slower": ("speed", -1),
    "hits harder physically": ("attack", 1),
    "is bulkier physically": ("defense", 1),
    "hits harder with special moves": ("special_attack", 1),
    "has more hp": ("hp", 1),
    "has more attack": ("attack", 1),
    "has more defense": ("defense", 1),
    "has more special attack": ("special_attack", 1),
    "has more special defense": ("special_defense", 1),
    "has more speed": ("speed", 1),
}
LEARN_METHOD = {
    "level-up": r"by level[- ]up",
    "machine": r"from a tm(?: or hm)?|from an hm|by tm|via tm|from a technical machine",
    "egg": r"as an egg move|by breeding",
    "tutor": r"from a (?:move )?tutor",
}
SLOT = "⟨"  # placeholder delimiters; never appear in answers
SLOT_END = "⟩"


@dataclass
class Claim:
    """One atomic factual claim. `kind` decides how it's checked; `args` hold slugs/values."""

    kind: str
    text: str
    span: tuple[int, int]  # [start, end) of its sentence in the answer
    # Earlier sentences it depends on ("Pikachu is Electric-type. It has 90 Speed."): the span
    # where its subject, move or ranking was last named. Offsets are Unicode code points into
    # the answer exactly as stored, end exclusive (Python str slicing).
    context_spans: list[tuple[int, int]] = field(default_factory=list)

    @property
    def spans(self) -> list[tuple[int, int]]:
        return [self.span, *self.context_spans]

    subject: str | None = None
    args: dict[str, Any] = field(default_factory=dict)


@dataclass
class _Entity:
    kinds: dict[str, str]  # kind -> slug
    surface: str


class Lexicon:
    """Every name the reference data knows, matched loosely: case, hyphens, spaces, periods,
    apostrophes and gender signs don't matter (Mr. Mime, mr-mime, Nidoran♀ / nidoran-f)."""

    def __init__(self, facts: Facts) -> None:
        names: dict[str, dict[str, str]] = {}

        def add(kind: str, slug: str | None) -> None:
            if not slug:
                return
            key = _norm(slug.replace("-", " "))
            names.setdefault(key, {})[kind] = slug
            compact = key.replace(" ", "")
            if compact != key:
                names.setdefault(compact, {}).setdefault(kind, slug)

        for p in facts.types:
            add("pokemon", p)
        for t in facts.all_types:
            add("type", t)
        for m in facts.moves:
            add("move", m)
        for abilities in facts.abilities.values():
            for a in abilities:
                add("ability", a)
        for ev in facts.evolutions.values():
            add("item", ev.get("item"))
        for groups in facts.egg_groups.values():
            for g in groups:
                add("egg_group", g)
        for h in facts.habitat.values():
            add("habitat", h)
        for c in facts.color.values():
            add("color", c)
        self.names = names
        alternation = "|".join(re.escape(k) for k in sorted(names, key=len, reverse=True))
        self.pattern = re.compile(rf"(?<![a-z0-9])(?:{alternation})(?![a-z0-9])")


def _norm(text: str) -> str:
    return _normalise(text)[0]


def _normalise(text: str) -> tuple[str, list[int]]:
    """Lowercase, gender signs to f/m, hyphens and whitespace to one space, other punctuation
    dropped. Returns the text and, for each of its characters, the index in the original."""
    out, index = [], []
    for i, ch in enumerate(text):
        # A possessive "'s" ends the name before it (Arbok's -> "arbok s"); any other apostrophe
        # is part of the name (Farfetch'd -> "farfetchd").
        if ch in "'’" and text[i + 1 : i + 2].lower() == "s" and not text[i + 2 : i + 3].isalnum():
            if out and out[-1] != " ":
                out.append(" ")
                index.append(i)
            continue
        if ch == "♀":
            ch = "f"
        elif ch == "♂":
            ch = "m"
        if ch.isalnum():
            out.append(ch.lower())
            index.append(i)
        elif ch in " -\t\n/" and out and out[-1] != " ":
            out.append(" ")
            index.append(i)
    return "".join(out), index


# --- Sentences --------------------------------------------------------------------------------

_PROTECT = [
    (re.compile(r"\b(Mr|Mrs|Jr|vs|St|Dr|e\.g|i\.e)\."), "∯"),
    (re.compile(r"(?<=\d)\.(?=\d)"), "∯"),
]


def sentences(answer: str) -> Iterator[tuple[int, int, str]]:
    """(start, end, text) for each sentence or line, offsets into the original answer."""
    masked = answer
    for pattern, _ in _PROTECT:
        masked = pattern.sub(lambda m: m.group(0)[:-1] + "∯", masked)
    for m in re.finditer(r"[^\n.!?]+(?:[.!?]+|(?=\n)|$)", masked):
        start, end = m.start(), m.end()
        raw = answer[start:end]
        lead = len(raw) - len(raw.lstrip(" \t*-•#>|"))
        trail = len(raw) - len(raw.rstrip())
        if raw.strip(" \t*-•#>|"):
            yield start + lead, end - trail, answer[start + lead : end - trail]


_LEAD_IN = re.compile(
    r"^(?:yes|no|also|so|note|overall|in short|then|before that|after that|for example)\s*[,:—-]\s*",
    re.IGNORECASE,
)


def _clean(sentence: str) -> str:
    """Markdown emphasis, code ticks and table pipes out; lead-ins like "Yes:" off; "it's" to
    "it is". Whitespace collapsed. A table row "| HP | 160 |" becomes "HP: 160"."""
    text = sentence.strip()
    if text.startswith("|") or text.count("|") >= 2:
        cells = [c.strip() for c in text.strip("|").split("|") if c.strip()]
        if all(re.fullmatch(r":?-{2,}:?", c) for c in cells):
            return ""  # a table's separator row
        text = ": ".join(cells)
    text = re.sub(r"\*\*|__|`|(?<!\w)[*_](?!\s)|(?<=\S)[*_](?!\w)", "", text)
    text = re.sub(r"\b(it|that|this)['’]s\b", r"\1 is", text, flags=re.IGNORECASE)
    text = _LEAD_IN.sub("", text)
    text = re.sub(r"^(?:and|but|plus|also)\s+", "", text, flags=re.IGNORECASE)  # "And it has..."
    return re.sub(r"\s+", " ", text).strip()


# --- Extraction -------------------------------------------------------------------------------


@dataclass
class _Context:
    pokemon: str | None = None
    move: str | None = None
    evolution: tuple[str, str] | None = None
    rank: tuple[str, str, int] | None = None  # (type, stat, last rank stated)
    mentions: dict[str, tuple[int, int]] = field(default_factory=dict)  # slug -> last span
    # Structured answers: the field a heading or "Weaknesses:" line opened, so the bare values
    # listed under it ("- Ground") are read as that field; and a table's header row.
    field: str | None = None
    columns: list[str] | None = None


# Field labels in bullets, tables and headings ("**Type:** Electric", "| Weak to | Ground |"),
# by the claim kind they state. Stat labels (HP, Speed, ...) come from STAT_WORDS.
FIELDS = {
    "type": "types",
    "types": "types",
    "typing": "types",
    "ability": "ability",
    "abilities": "ability",
    "possible abilities": "ability",
    "hidden ability": "hidden_ability",
    "moves": "learns",
    "notable moves": "learns",
    "key moves": "learns",
    "moveset": "learns",
    "learnset": "learns",
    "learns": "learns",
    "weak to": "weak",
    "weakness": "weak",
    "weaknesses": "weak",
    "resists": "resistant",
    "resistant to": "resistant",
    "resistance": "resistant",
    "resistances": "resistant",
    "immune to": "immune",
    "immunity": "immune",
    "immunities": "immune",
    "evolves into": "evolves_to",
    "evolves to": "evolves_to",
    "next evolution": "evolves_to",
    "evolves from": "evolves_from",
    "pre evolution": "evolves_from",
    "previous evolution": "evolves_from",
}
NAME_COLUMNS = {"pokemon", "pokémon", "name"}
# Words a heading may carry besides a Pokémon's name ("### Gengar's base stats").
HEADING_WORDS = {"base", "stats", "stat", "overview", "profile", "details", "info", "summary"}


def _label(text: str) -> str:
    """A field label as FIELDS / STAT_WORDS spell it: lowercase, no markdown or end colon."""
    return re.sub(r"\s+", " ", re.sub(r"[*_`:]|-", " ", text)).strip().lower()


# Words around a field label that don't change the field ("Recommended Moves for Hitmonlee").
LABEL_FILLER = {
    "recommended", "suggested", "best", "top", "key", "main", "good", "great", "strong",
    "useful", "its", "his", "her", "their", "for", "of",
}  # fmt: skip


def _field_of(label: str) -> str | None:
    """ "weak to" -> "weak", "speed" -> "stat:speed"; None if it isn't a field."""
    if label in FIELDS:
        return FIELDS[label]
    core = " ".join(w for w in label.split() if w not in LABEL_FILLER)
    if core != label and core in FIELDS:
        return FIELDS[core]
    if label.removeprefix("base ") in STAT_WORDS:
        return f"stat:{STAT_WORDS[label.removeprefix('base ')]}"
    return None


class Extractor:
    def __init__(self, lexicon: Lexicon) -> None:
        self.lexicon = lexicon

    def extract(self, answer: str, subject_hint: str | None = None) -> list[Claim]:
        """Claims in `answer`. `subject_hint` (a Pokémon slug) resolves a leading "it" when the
        answer itself never names one (a follow-up turn)."""
        ctx = _Context(pokemon=subject_hint)
        claims: list[Claim] = []
        for start, end, sentence in sentences(answer):
            if re.fullmatch(r"\s*\d+[.)]\s*", sentence):
                continue  # a list number the splitter cut off ("1."): no claim, list stays open
            # A markdown heading or a line that is all bold ("**Gengar**") can only name what
            # follows; it never states a fact itself.
            line = answer[answer.rfind("\n", 0, start) + 1 : start]
            if "#" in line or (line.endswith("**") and sentence.endswith("**")):
                form = "heading"
            elif "|" in line:
                form = "table"
            elif re.search(r"(?:[-*•]|\d+[.)])\s*(?:\*\*)?$", line):  # "- ", "* ", "1. ", "2) "
                form = "bullet"
            else:
                form = None
            claims += self._sentence(sentence, (start, end), ctx, form)
        # The same claim from the same sentence counts once (a clause read twice).
        seen: set[tuple[Any, ...]] = set()
        unique = []
        for c in claims:
            key = (c.kind, c.subject, repr(sorted(c.args.items())), c.span)
            if key not in seen:
                seen.add(key)
                unique.append(c)
        return unique

    def _tag(self, sentence: str) -> tuple[str, list[_Entity]]:
        normal, index = _normalise(sentence)
        entities: list[_Entity] = []
        pieces, last = [], 0
        for m in self.lexicon.pattern.finditer(normal):
            a, b = index[m.start()], index[m.end() - 1] + 1
            if a < last:
                continue
            pieces.append(sentence[last:a])
            pieces.append(f"{SLOT}{len(entities)}{SLOT_END}")
            entities.append(_Entity(self.lexicon.names[m.group(0)], sentence[a:b]))
            # An abbreviation's full stop inside a name (Mime Jr. can...) belongs to the name.
            if sentence[b : b + 1] == "." and re.match(r"\.\s+[a-z]", sentence[b : b + 3]):
                b += 1
            last = b
        pieces.append(sentence[last:])
        return "".join(pieces), entities

    def _row(self, sentence: str, span: tuple[int, int], ctx: _Context) -> list[Claim] | None:
        """A table row read by its header ("| Pokémon | Type |" then "| Gengar | Ghost/Poison |").
        None when the table has no header naming fields: the row is then read as a line."""
        cells = [c.strip() for c in sentence.strip("|").split("|")]
        cells = [c for c in cells if c]
        labels = [_label(c) for c in cells]
        if ctx.columns is None:
            header = any(lb in NAME_COLUMNS or _field_of(lb) for lb in labels)
            if header and not any(re.search(r"\d", c) for c in cells):
                ctx.columns = labels
                return []
            return None
        if len(cells) != len(ctx.columns):
            return None
        subject = ctx.pokemon
        tagged_cells = [self._tag(_clean(c)) for c in cells]
        for column, (tagged, ents) in zip(ctx.columns, tagged_cells, strict=True):
            if column in NAME_COLUMNS:
                subject = _only(tagged, ents, "pokemon") or subject
        found: Found = []
        all_ents: list[_Entity] = []
        for column, (tagged, ents) in zip(ctx.columns, tagged_cells, strict=True):
            kind = _field_of(column)
            got = _field_claims(kind, tagged, ents, subject) if kind else None
            found += got or []
            all_ents += ents
        if not found:
            return None
        ctx.pokemon = subject
        return self._emit(found, sentence, span, all_ents, ctx)

    def _structured(
        self,
        tagged: str,
        ents: list[_Entity],
        sentence: str,
        span: tuple[int, int],
        ctx: _Context,
        form: str | None,
    ) -> list[Claim] | None:
        """Headings, "Label: value" lines and values listed under a field. None: not one of
        these, so the sentence rules read it."""
        if ctx.field and form in ("bullet", "table"):  # "- Ground" under "Weaknesses:"
            got = _field_claims(ctx.field, tagged, ents, ctx.pokemon)
            if not got and ctx.field == "learns":
                got = _move_item(tagged, ents, ctx)
            if got:
                return self._emit(got, sentence, span, ents, ctx)
        lead_in = form is None and tagged.rstrip().endswith(":")  # "Hitmonlee should use:"
        if form not in ("bullet", "table") and not lead_in:
            ctx.field = None  # prose and headings close a list; a prose lead-in doesn't
        left, colon, right = tagged.partition(":")
        if not colon and form == "heading":  # "**Gengar**", "### Gengar's weaknesses"
            left, right = tagged, ""
        if not (colon or form == "heading"):
            return None
        pokemon = _first(left, ents, "pokemon")
        label = (
            _label(re.sub(rf"{ANY_E}(?:['’]s)?", "", left)) if pokemon or SLOT not in left else None
        )
        kind = _field_of(label) if label is not None else None
        if kind is None and pokemon and not label and right.strip():
            kind = _field_of(_label(right))  # "### Raichu: Weak to"
            if kind:
                right = ""
        if kind is None and not (
            form == "heading" and label is not None and set(label.split()) <= HEADING_WORDS
        ):
            return None
        subject = pokemon or ctx.pokemon
        if right.strip():  # "Type: Electric", "Raichu's weaknesses: Ground"
            got = _field_claims(kind, right, ents, subject) if kind else None
            if not got:
                return None
            if pokemon:
                ctx.pokemon = pokemon
            return self._emit(got, sentence, span, ents, ctx)
        ctx.field = kind  # a heading or "Weaknesses:": the lines under it fill this field
        if pokemon:
            ctx.pokemon = pokemon
            ctx.mentions[pokemon] = span
        return []

    def _sentence(
        self, sentence: str, span: tuple[int, int], ctx: _Context, form: str | None = None
    ) -> list[Claim]:
        if form == "table":
            row = self._row(sentence, span, ctx)
            if row is not None:
                return row
        else:
            ctx.columns = None
        text = _clean(sentence)
        if not text:
            return []
        tagged, ents = self._tag(text)
        structured = self._structured(tagged, ents, sentence, span, ctx, form)
        if structured is not None:
            return structured
        if tagged.endswith(":"):  # a heading ("Snorlax's base stats:") sets the subject only
            subject = next((e.kinds["pokemon"] for e in ents if "pokemon" in e.kinds), None)
            if subject:
                ctx.pokemon = subject
                ctx.mentions[subject] = span
            return []
        found: Found = []
        paren = re.match(
            rf"^{E('s')} \((?P<t>{ANY_E}(?:\s*/\s*{ANY_E})?)\)\s+(?P<rest>.+)$", tagged
        )
        if paren and _ent(ents, paren, "s", "pokemon"):  # "Gengar (Ghost/Poison) has ..."
            subject = _ent(ents, paren, "s", "pokemon")
            ctx.pokemon = subject
            types = _types_in(paren.group("t"), ents)
            if types:
                found.append(("types", subject, {"types": types, "exact": len(types) > 1}))
            tagged = f"{SLOT}{paren.group('s')}{SLOT_END} {paren.group('rest')}"
        main = _match(tagged, ents, ctx)
        if not main:
            # Clauses: "X is Fire-type and has 100 Speed", "... of 130 and 110 Speed",
            # "..., so Pikachu has the edge".
            parts = re.split(
                r";\s*|,\s*(?:and|so|which)\s+|\s+and\s+(?=(?:has|is|can|evolves|learns|takes|lives)\b|\d)",
                tagged,
            )
            if len(parts) > 1:
                parsed: Found = []
                for i, part in enumerate(parts):
                    # A clause that starts with its own subject keeps it; otherwise "it" does.
                    own = i == 0 or part.lstrip().startswith(SLOT)
                    clause = part if own else f"it {part}"
                    got = _match(clause, ents, ctx)
                    if not got and re.search(rf"{SLOT}|\d", part):
                        # A factual-looking clause no rule parsed still counts (as unknown).
                        idx = re.search(rf"{SLOT}(\d+){SLOT_END}", part)
                        subject = ents[int(idx.group(1))].kinds.get("pokemon") if idx else None
                        got = [("unparsed", subject, {})]
                    parsed += got
                if any(k != "unparsed" for k, _, _ in parsed):
                    main = parsed
        found += main
        if (
            not found
            and (ents or re.search(r"\d", sentence))
            and not sentence.rstrip().endswith("?")
        ):
            subject = next((e.kinds["pokemon"] for e in ents if "pokemon" in e.kinds), None)
            found = [("unparsed", subject, {})]
        return self._emit(found, sentence, span, ents, ctx)

    def _emit(
        self,
        found: "Found",
        sentence: str,
        span: tuple[int, int],
        ents: list[_Entity],
        ctx: _Context,
    ) -> list[Claim]:
        named = {slug for e in ents for slug in e.kinds.values()}
        claims = []
        for kind, subject, args in found:
            needed = [subject, args.get("move"), args.get("type") if kind == "rank" else None]
            context = [
                ctx.mentions[slug]
                for slug in needed
                if slug
                and slug not in named
                and slug in ctx.mentions
                and ctx.mentions[slug] != span
            ]
            claims.append(
                Claim(
                    kind=kind,
                    text=sentence,
                    span=span,
                    subject=subject,
                    args=args,
                    context_spans=sorted(set(context)),
                )
            )
        for slug in named:
            ctx.mentions[slug] = span
        return claims


# --- Patterns ---------------------------------------------------------------------------------
# Every entity slot is a named group holding the entity's index in `ents`; `s` is the subject
# slot, and `it` a pronoun that refers back to the last subject.


def E(name: str) -> str:
    return f"{SLOT}(?P<{name}>\\d+){SLOT_END}"


ANY_E = f"{SLOT}\\d+{SLOT_END}"
SUBJ = f"(?:{E('s')}|(?P<it>it|its|this pok[ée]mon|they))"
NUM = r"\d+(?:\.\d+)?"
# "Red", "Blue" and "Yellow" are also Pokédex colours, so they may arrive tagged as entities.
_GAME = f"(?:{{name}}|{ANY_E})"
RBY = (
    r"(?: in (?:pok[ée]mon )?"
    + "/".join(_GAME.format(name=g) for g in ("red", "blue", "yellow"))
    + r"| in gen(?:eration)? (?:1|i|one))?"
)
Found = list[tuple[str, str | None, dict[str, Any]]]


def _ent(ents: list[_Entity], m: re.Match, name: str, kind: str) -> str | None:
    index = m.groupdict().get(name)
    return None if index is None else ents[int(index)].kinds.get(kind)


def _subject(m: re.Match, ents: list[_Entity], ctx: _Context) -> str | None:
    if m.groupdict().get("s") is not None:
        slug = _ent(ents, m, "s", "pokemon")
        if slug:
            ctx.pokemon = slug
        return slug
    return ctx.pokemon


def _number(value: str) -> float | int:
    n = float(value)
    return int(n) if n.is_integer() else n


def _types_in(text: str, ents: list[_Entity]) -> list[str]:
    found = re.findall(f"{SLOT}(\\d+){SLOT_END}", text)
    return [ents[int(i)].kinds["type"] for i in found if "type" in ents[int(i)].kinds]


def _first(text: str, ents: list[_Entity], kind: str) -> str | None:
    """The first entity of `kind` named in `text` (a tagged string)."""
    for i in re.findall(f"{SLOT}(\\d+){SLOT_END}", text):
        if kind in ents[int(i)].kinds:
            return ents[int(i)].kinds[kind]
    return None


def _only(text: str, ents: list[_Entity], kind: str) -> str | None:
    """The entity, if `text` is exactly one entity of `kind` ("Gengar" in a name column)."""
    m = re.fullmatch(f"\\s*{SLOT}(\\d+){SLOT_END}\\s*", text)
    return ents[int(m.group(1))].kinds.get(kind) if m else None


_ITEM = rf"{ANY_E}(?:[\s-]*types?)?(?: ?\({NUM}\s*[×x]\))?"
_SEP = r"(?:\s*,\s*(?:and |or )?|\s*/\s*|\s+and\s+|\s+or\s+)"


def _values(
    text: str, ents: list[_Entity], kind: str
) -> list[tuple[str, float | int | None]] | None:
    """A field's value as a list ("Rock (4×), Water and Grass"): each entity with the multiplier
    written after it. None unless the value is nothing but such a list: anything else written
    there might qualify it, so the line is left to the sentence rules (and counts as unknown)."""
    value = re.sub(r"\s+(?:moves|attacks)$", "", text.strip().rstrip("."), flags=re.IGNORECASE)
    if not re.fullmatch(rf"{_ITEM}(?:{_SEP}{_ITEM})*", value, re.IGNORECASE):
        return None
    out: list[tuple[str, float | int | None]] = []
    for m in re.finditer(
        f"{SLOT}(\\d+){SLOT_END}(?:[\\s-]*types?)?(?: ?\\(({NUM})\\s*[×x]\\))?", value
    ):
        slug = ents[int(m.group(1))].kinds.get(kind)
        if not slug:
            return None
        out.append((slug, _number(m.group(2)) if m.group(2) else None))
    return out


_VALUE_KIND = {
    "types": "type",
    "ability": "ability",
    "hidden_ability": "ability",
    "learns": "move",
    "weak": "type",
    "resistant": "type",
    "immune": "type",
    "evolves_to": "pokemon",
    "evolves_from": "pokemon",
}


def _field_claims(kind: str, value: str, ents: list[_Entity], subject: str | None) -> Found | None:
    """Claims for one field of `subject` ("weak", "Rock (4×), Water") or None if the value
    isn't a plain list of the right entities (or a number, for a stat)."""
    if subject is None:
        return None
    if kind.startswith("stat:"):
        m = re.fullmatch(rf"\s*({NUM})\s*", value.rstrip("."))
        return [("stat", subject, {"stat": kind[5:], "value": _number(m.group(1))})] if m else None
    vals = _values(value, ents, _VALUE_KIND[kind])
    if not vals:
        return None
    slugs = [v for v, _ in vals]
    if kind == "types":
        return [("types", subject, {"types": slugs, "exact": len(slugs) > 1})]
    if kind in ("ability", "hidden_ability"):
        hidden = True if kind == "hidden_ability" else None
        return [("ability", subject, {"ability": a, "hidden": hidden}) for a in slugs]
    if kind == "learns":
        return [("learns", subject, {"move": mv, "can": True}) for mv in slugs]
    if kind == "evolves_to":
        return [("evolves_to", subject, {"to": p}) for p in slugs]
    if kind == "evolves_from":
        return [("evolves_from", subject, {"from": p}) for p in slugs]
    # Matchups. As in prose, a multiplier covers the types listed since the previous one.
    relation = {"weak": "weak", "resistant": "resistant", "immune": "immune"}[kind]
    out: Found = []
    pending: list[str] = []
    for t, x in vals:
        pending.append(t)
        if x is not None:
            out += [("matchup", subject, {"attacking": p, "multiplier": x}) for p in pending]
            pending = []
    out += [("matchup_relation", subject, {"attacking": p, "relation": relation}) for p in pending]
    return out


def _match(s: str, ents: list[_Entity], ctx: _Context) -> Found:
    s = s.strip().rstrip(".!")
    for rule in RULES:
        out = rule(s, ents, ctx)
        if out:
            return out
    return []


def _m(pattern: str, s: str) -> re.Match | None:
    return re.match(pattern, s, re.IGNORECASE)


def r_scope(s: str, ents: list[_Entity], ctx: _Context) -> Found:
    where = r"(?:in|part of|covered by) (?:this|the|our) (?:knowledge base|pok[ée]dex|database)"
    name = rf"(?P<name>{ANY_E}|[A-Z0-9][\w'.♀♂ -]*?)"
    m = _m(rf"^{name} (?P<neg>isn't|is not|isnt) {where}", s) or _m(
        rf"^{name} (?P<pos>is) {where}", s
    )
    if not m:
        return []
    raw = m.group("name")
    slot = re.fullmatch(f"{SLOT}(\\d+){SLOT_END}", raw)
    slug = ents[int(slot.group(1))].kinds.get("pokemon") if slot else None
    slug = slug or _norm(re.sub(f"[{SLOT}{SLOT_END}]", "", raw)).replace(" ", "-")
    return [("scope", slug, {"in_kb": m.groupdict().get("neg") is None})]


def r_types(s: str, ents: list[_Entity], ctx: _Context) -> Found:
    m = _m(
        rf"^{SUBJ}(?:'s)? (?:is|are|is an?|types? (?:is|are)|typing is) (?:an? |pure |dual )?"
        rf"(?P<t>{ANY_E}(?:\s*(?:/|and|,)\s*{ANY_E})?)(?:[\s-]*types?)?(?: pok[ée]mon)?$",
        s,
    )
    if not m:
        return []
    types = _types_in(m.group("t"), ents)
    if not types:
        return []
    subject = _subject(m, ents, ctx)
    if subject is None and m.group("s") is not None:  # a name the data doesn't know as a Pokémon
        subject = ents[int(m.group("s"))].surface.lower()
    return [("types", subject, {"types": types, "exact": len(types) > 1})]


def r_types_unknown_subject(s: str, ents: list[_Entity], ctx: _Context) -> Found:
    """ "Garchomp is a Dragon-type Pokémon": a type claim about a name the data doesn't know."""
    m = re.match(rf"^(?P<name>[A-Z][\w'.♀♂-]+) is an? (?P<t>{ANY_E}(?:/{ANY_E})?)[\s-]*type", s)
    if not m:
        return []
    types = _types_in(m.group("t"), ents)
    return [("types", m.group("name").lower(), {"types": types, "exact": False})] if types else []


def r_stat(s: str, ents: list[_Entity], ctx: _Context) -> Found:
    stat = rf"(?P<stat>{STAT_RE})"
    m = _m(rf"^(?:base )?{stat}(?: stat)?\s*[:=]\s*(?P<v>{NUM})$", s)  # "HP: 78" under a subject
    if m and ctx.pokemon:
        key = STAT_WORDS[m.group("stat").lower()]
        return [("stat", ctx.pokemon, {"stat": key, "value": _number(m.group("v"))})]
    for p in (
        rf"^{SUBJ} (?:has )?(?P<v>{NUM}) (?:base )?{stat}$",
        rf"^{SUBJ}(?:'s)? base {stat}(?: stat)? is (?P<v>{NUM})$",
        rf"^{SUBJ} has an? base {stat}(?: stat)? of (?P<v>{NUM})$",
        rf"^{SUBJ} has (?P<v>{NUM}) base {stat}$",
        rf"^{SUBJ}(?:'s)? {stat}(?: stat)? is (?P<v>{NUM})$",
    ):
        m = _m(p, s)
        if m:
            key = STAT_WORDS[m.group("stat").lower()]
            return [("stat", _subject(m, ents, ctx), {"stat": key, "value": _number(m.group("v"))})]
    m = _m(rf"^{SUBJ}(?:'s)? base stats? (?:add up to|total(?: is)?|sum to) (?P<v>{NUM})$", s)
    if m:
        return [("stat", _subject(m, ents, ctx), {"stat": "total", "value": _number(m.group("v"))})]
    return []


def r_ability(s: str, ents: list[_Entity], ctx: _Context) -> Found:
    m = _m(
        rf"^{SUBJ} (?:can have|has|gets) (?:the ability )?{E('a')}"
        r"(?: as (?:its|a) (?P<hidden>hidden) ability| as (?:its|a) (?:regular|normal) ability)?$",
        s,
    )
    ability = _ent(ents, m, "a", "ability") if m else None
    if not ability:
        return []
    hidden = True if m.group("hidden") else None
    return [("ability", _subject(m, ents, ctx), {"ability": ability, "hidden": hidden})]


def _how(text: str, ents: list[_Entity]) -> dict[str, Any]:
    level = re.search(r"level (\d+)", text)
    if level:
        return {"min_level": int(level.group(1))}
    if re.search(r"\btrad(?:e|ing|ed)\b", text, re.IGNORECASE):
        return {"trigger": "trade"}
    if re.search(r"\b(?:friendship|happiness)\b", text, re.IGNORECASE):
        return {"trigger": "friendship"}
    item = re.search(f"{SLOT}(\\d+){SLOT_END}", text)
    if item and "item" in ents[int(item.group(1))].kinds:
        return {"item": ents[int(item.group(1))].kinds["item"]}
    return {"other": text.strip()}


def r_evolve_list(s: str, ents: list[_Entity], ctx: _Context) -> Found:
    """ "Eevee can evolve into Vaporeon (Water Stone), Jolteon (Thunder Stone) or Flareon"."""
    item = rf"{ANY_E}(?: \({ANY_E}\))?"
    m = _m(
        rf"^{SUBJ} (?:can )?evolves? into (?P<list>{item}(?:(?:, | or | and |, or |, and ){item})+)$",
        s,
    )
    if not m:
        return []
    frm = _subject(m, ents, ctx)
    out: Found = []
    for one in re.finditer(
        f"{SLOT}(\\d+){SLOT_END}(?: \\({SLOT}(\\d+){SLOT_END}\\))?", m.group("list")
    ):
        to = ents[int(one.group(1))].kinds.get("pokemon")
        if not to:
            return []
        out.append(("evolves_to", frm, {"to": to}))
        if one.group(2) and "item" in ents[int(one.group(2))].kinds:
            out.append(
                ("evolution_method", frm, {"to": to, "item": ents[int(one.group(2))].kinds["item"]})
            )
    return out


def r_evolve(s: str, ents: list[_Entity], ctx: _Context) -> Found:
    m = _m(rf"^{SUBJ} evolves from {E('o')}(?P<how> [^,;]+)?$", s)  # a method never spans clauses
    if m:
        frm, to = _ent(ents, m, "o", "pokemon"), _subject(m, ents, ctx)
        if not frm:
            return []
        out_from: Found = [("evolves_from", to, {"from": frm})]
        if m.group("how"):
            how = _how(m.group("how"), ents)
            if "other" in how:
                return []  # an unrecognised method: let the sentence count as unparsed
            out_from.append(("evolution_method", frm, {"to": to, **how}))
        return out_from
    how = (
        rf"(?P<how> (?:at level {NUM}|(?:with|using|via|by using|when exposed to|after using|from) "
        rf"an? {ANY_E}|(?:by|through|via|with) (?:high |a )?(?:trade|trading|friendship|happiness)"
        rf"|when [\w ]+))?"
    )
    m = _m(rf"^{SUBJ} (?:can )?evolves? into {E('o')}{how}$", s)
    if m:
        frm, to = _subject(m, ents, ctx), _ent(ents, m, "o", "pokemon")
        if not to:
            return []
        ctx.evolution = (frm, to)
        out: Found = [("evolves_to", frm, {"to": to})]
        if m.group("how"):
            out.append(("evolution_method", frm, {"to": to, **_how(m.group("how"), ents)}))
        return out
    m = _m(
        rf"^(?:it|this pok[ée]mon) evolves(?P<how> at level {NUM}| with an? {ANY_E}| using an? {ANY_E})$",
        s,
    )
    if m and ctx.evolution:
        frm, to = ctx.evolution
        return [("evolution_method", frm, {"to": to, **_how(m.group("how"), ents)})]
    return []


def r_matchup_list(s: str, ents: list[_Entity], ctx: _Context) -> Found:
    """ "It is weak to Rock (4×), Water and Electric (2×)": a multiplier covers the types since
    the previous one."""
    item = rf"{ANY_E}(?:[\s-]*type)?(?: \({NUM}\s*[×x]\))?"
    m = _m(
        rf"^{SUBJ} is weak to (?P<list>{item}(?:(?:, | and |, and | or ){item})+)(?: (?:moves|attacks))?$",
        s,
    )
    if not m:
        return []
    subject = _subject(m, ents, ctx)
    out: Found = []
    pending: list[str] = []
    for one in re.finditer(
        f"{SLOT}(\\d+){SLOT_END}(?:[\\s-]*type)?(?: \\(({NUM})\\s*[×x]\\))?", m.group("list")
    ):
        t = ents[int(one.group(1))].kinds.get("type")
        if not t:
            return []
        pending.append(t)
        if one.group(2):
            out += [
                ("matchup", subject, {"attacking": x, "multiplier": _number(one.group(2))})
                for x in pending
            ]
            pending = []
    out += [("matchup_relation", subject, {"attacking": x, "relation": "weak"}) for x in pending]
    return out


def r_matchup(s: str, ents: list[_Entity], ctx: _Context) -> Found:
    m = _m(
        rf"^{SUBJ} takes (?P<x>{NUM})\s*[×x] damage from {E('t')}(?:[\s-]*type)? (?:moves|attacks)$",
        s,
    )
    if m:
        t = _ent(ents, m, "t", "type")
        return (
            [
                (
                    "matchup",
                    _subject(m, ents, ctx),
                    {"attacking": t, "multiplier": _number(m.group("x"))},
                )
            ]
            if t
            else []
        )
    m = _m(
        rf"^{SUBJ} (?:is (?P<rel>weak|immune|resistant) to|(?P<res>resists)) {E('t')}(?:[\s-]*type)?(?: (?:moves|attacks))?$",
        s,
    )
    if m:
        t = _ent(ents, m, "t", "type")
        rel = (m.group("rel") or "resistant").lower()
        return (
            [("matchup_relation", _subject(m, ents, ctx), {"attacking": t, "relation": rel})]
            if t
            else []
        )
    return []


def r_type_chart(s: str, ents: list[_Entity], ctx: _Context) -> Found:
    verdicts = {
        "is super effective against": "super",
        "are super effective against": "super",
        "is not very effective against": "resisted",
        "are not very effective against": "resisted",
        "has no effect on": "immune",
        "have no effect on": "immune",
        "is neutral against": "neutral",
        "does normal damage to": "neutral",
    }
    alt = "|".join(re.escape(v) for v in verdicts)
    atk = rf"{E('a')}(?:[\s-]*type)?(?: moves| attacks)?"
    dfn = rf"{E('d')}(?:[\s-]*types?)?(?: pok[ée]mon)?"
    m = _m(rf"^{atk} (?P<v>{alt}) {dfn}(?: \((?P<x>{NUM})\s*[×x]\))?$", s)
    if m:
        a, d = _ent(ents, m, "a", "type"), _ent(ents, m, "d", "type")
        if a and d:
            args: dict[str, Any] = {
                "attacking": a,
                "defending": [d],
                "relation": verdicts[m.group("v").lower()],
            }
            if m.group("x"):
                args["multiplier"] = _number(m.group("x"))
            return [("type_chart", None, args)]
    m = _m(rf"^{atk} (?:does|deals?) (?P<x>{NUM})\s*[×x] damage (?:to|against) {dfn}$", s)
    if m:
        a, d = _ent(ents, m, "a", "type"), _ent(ents, m, "d", "type")
        if a and d:
            return [
                (
                    "type_chart",
                    None,
                    {"attacking": a, "defending": [d], "multiplier": _number(m.group("x"))},
                )
            ]
    return []


METHODS_RE = "|".join(f"(?P<{k.replace('-', '_')}>{v})" for k, v in LEARN_METHOD.items())


def _method(m: re.Match) -> str | None:
    return next((k for k in LEARN_METHOD if m.groupdict().get(k.replace("-", "_"))), None)


def r_learn(s: str, ents: list[_Entity], ctx: _Context) -> Found:
    m = _m(
        rf"^{SUBJ} (?:can(?:no|')t|cannot|can not|doesn't|does not) (?:learn|get) {E('mv')}{RBY}$",
        s,
    )
    if m:
        move = _ent(ents, m, "mv", "move")
        if not move:
            return []
        ctx.move = move
        return [("learns", _subject(m, ents, ctx), {"move": move, "can": False})]
    m = _m(
        rf"^{SUBJ} (?:can learn|learns|gets) {E('mv')}(?: (?:{METHODS_RE})(?: at level (?P<lv>\d+))?)?{RBY}$",
        s,
    )
    if m:
        move = _ent(ents, m, "mv", "move")
        if not move:
            return []
        ctx.move = move
        subject = _subject(m, ents, ctx)
        out: Found = [("learns", subject, {"move": move, "can": True})]
        method = _method(m)
        if method:
            level = int(m.group("lv")) if m.group("lv") else None
            out.append(("learn_method", subject, {"move": move, "method": method, "level": level}))
        return out
    m = _m(rf"^it learns it (?:{METHODS_RE})(?: at level (?P<lv>\d+))?$", s)
    if m and ctx.move and ctx.pokemon:
        level = int(m.group("lv")) if m.group("lv") else None
        return [
            ("learn_method", ctx.pokemon, {"move": ctx.move, "method": _method(m), "level": level})
        ]
    return []


def r_move(s: str, ents: list[_Entity], ctx: _Context) -> Found:
    m = _m(rf"^{E('mv')} is an? {E('t')}[\s-]*type (?P<cls>physical|special|status) move$", s)
    if m and _ent(ents, m, "mv", "move") and _ent(ents, m, "t", "type"):
        move = _ent(ents, m, "mv", "move")
        ctx.move = move
        return [
            ("move_attr", move, {"attribute": "type", "value": _ent(ents, m, "t", "type")}),
            ("move_attr", move, {"attribute": "damage_class", "value": m.group("cls").lower()}),
        ]
    m = _m(rf"^(?:{E('mv')}|it|its) (?:has|is) (?P<v>{NUM}) (?:base )?power$", s) or _m(
        rf"^(?:{E('mv')}|it)(?:'s)? (?:base )?power is (?P<v>{NUM})$", s
    )
    if m:
        move = _ent(ents, m, "mv", "move") if m.group("mv") else ctx.move
        if move:
            ctx.move = move
            return [("move_attr", move, {"attribute": "power", "value": _number(m.group("v"))})]
    m = _m(rf"^(?:{E('mv')}(?:'s)?|its) accuracy is (?P<v>{NUM})\s*%?$", s)
    if m:
        move = _ent(ents, m, "mv", "move") if m.group("mv") else ctx.move
        if move:
            return [("move_attr", move, {"attribute": "accuracy", "value": _number(m.group("v"))})]
    return []


def r_rank(s: str, ents: list[_Entity], ctx: _Context) -> Found:
    m = _m(
        rf"^{E('p')} has the (?:highest|best|top) (?:base )?(?P<stat>{STAT_RE}) (?:of any|among|of all) {E('t')}"
        rf"[\s-]*type(?:s| pok[ée]mon)?(?: here| in the knowledge base)?(?:,? at (?P<v>{NUM}))?$",
        s,
    )
    if m:
        p, t = _ent(ents, m, "p", "pokemon"), _ent(ents, m, "t", "type")
        stat = STAT_WORDS[m.group("stat").lower()]
        if p and t:
            ctx.rank, ctx.pokemon = (t, stat, 1), p
            value = _number(m.group("v")) if m.group("v") else None
            return [("rank", p, {"type": t, "stat": stat, "rank": 1, "value": value})]
    m = _m(rf"^{E('p')} (?:is|comes) (?:next|second)(?:,? at (?P<v>{NUM}))?$", s)
    if m and ctx.rank:
        p = _ent(ents, m, "p", "pokemon")
        t, stat, r = ctx.rank
        if p:
            ctx.rank = (t, stat, r + 1)
            value = _number(m.group("v")) if m.group("v") else None
            return [("rank", p, {"type": t, "stat": stat, "rank": r + 1, "value": value})]
    return []


def r_count(s: str, ents: list[_Entity], ctx: _Context) -> Found:
    m = _m(
        rf"^there are (?P<v>{NUM}) {E('t')}[\s-]*type pok[ée]mon(?: in the (?:knowledge base|pok[ée]dex))?$",
        s,
    )
    t = _ent(ents, m, "t", "type") if m else None
    return [("count", None, {"type": t, "value": _number(m.group("v"))})] if t else []


def r_biology(s: str, ents: list[_Entity], ctx: _Context) -> Found:
    m = _m(rf"^{SUBJ} lives in the {E('h')}(?: habitat)?$", s) or _m(
        rf"^{SUBJ}(?:'s)? habitat is (?:the )?{E('h')}$", s
    )
    if m and _ent(ents, m, "h", "habitat"):
        return [("habitat", _subject(m, ents, ctx), {"value": _ent(ents, m, "h", "habitat")})]
    m = _m(rf"^{SUBJ}(?:'s)? (?:pok[ée]dex )?colou?r is {E('c')}$", s)
    if m and _ent(ents, m, "c", "color"):
        return [("color", _subject(m, ents, ctx), {"value": _ent(ents, m, "c", "color")})]
    m = _m(rf"^{SUBJ} (?:is|belongs) in the (?P<g>.+?) egg groups?$", s)
    if m:
        found = re.findall(f"{SLOT}(\\d+){SLOT_END}", m.group("g"))
        groups = [
            ents[int(i)].kinds["egg_group"] for i in found if "egg_group" in ents[int(i)].kinds
        ]
        if groups:
            return [("egg_groups", _subject(m, ents, ctx), {"value": groups})]
    return []


def r_legendary(s: str, ents: list[_Entity], ctx: _Context) -> Found:
    m = _m(
        rf"^{SUBJ} is (?P<neg>not )?an? (?P<status>legendary|mythical)(?P<either> or mythical)?(?: pok[ée]mon)?$",
        s,
    )
    if not m:
        return []
    args = {
        "status": m.group("status").lower(),
        "negated": bool(m.group("neg")),
        "either": bool(m.group("either")),
    }
    return [("legendary", _subject(m, ents, ctx), args)]


def r_compare(s: str, ents: list[_Entity], ctx: _Context) -> Found:
    alt = "|".join(re.escape(w) for w in sorted(COMPARE_WORDS, key=len, reverse=True))
    m = _m(rf"^{E('p')} (?:is )?(?P<w>{alt}) than {E('q')}$", s)
    if not m:
        return []
    a, b = _ent(ents, m, "p", "pokemon"), _ent(ents, m, "q", "pokemon")
    w = m.group("w").lower()
    if not (a and b and w in COMPARE_WORDS):
        return []
    stat, direction = COMPARE_WORDS[w]
    return [("compare", a, {"other": b, "stat": stat, "direction": direction})]


_LIST_SEP = r"\s*(?:,|/|&|\+|\bor\b|\band\b)\s*(?:and\s+|or\s+)?"


def _move_item(tagged: str, ents: list[_Entity], ctx: _Context) -> Found:
    """A moves-list item that starts with its moves and goes on with a note:
    "**Double-Edge** or **Self-Destruct** - risky", "**Surf** (Water-type) - coverage". One
    learnset claim per move for the Pokémon the list is about, and the move's type if given.
    The note isn't read: it may be judgement, not fact."""
    m = re.match(
        rf"^\s*(?P<list>{ANY_E}(?:{_LIST_SEP}{ANY_E})*)\s*"
        rf"(?:\((?P<t>{ANY_E})[\s-]*type\))?\s*(?:[-–—:]\s+\S.*)?$",
        tagged,
    )
    if not m or ctx.pokemon is None:
        return []
    moves = [
        ents[int(i)].kinds.get("move")
        for i in re.findall(rf"{SLOT}(\d+){SLOT_END}", m.group("list"))
    ]
    if not moves or not all(moves):
        return []
    found: Found = [("learns", ctx.pokemon, {"move": mv, "can": True}) for mv in moves]
    move_type = _types_in(m.group("t") or "", ents)
    if move_type and len(moves) == 1:
        found.append(("move_attr", moves[0], {"attribute": "type", "value": move_type[0]}))
    ctx.move = moves[0]
    return found


def _pokemon_list(text: str, ents: list[_Entity]) -> list[str] | None:
    """Every slot in `text` is a Pokémon ("Onix/Steelix", "Bulbasaur and Ivysaur"), else None."""
    slots = re.findall(rf"{SLOT}(\d+){SLOT_END}", text)
    names = [ents[int(i)].kinds.get("pokemon") for i in slots]
    return names if slots and all(names) else None


def r_types_many(s: str, ents: list[_Entity], ctx: _Context) -> Found:
    """Several Pokémon given one typing, in a list line or a sentence:
    "Onix/Steelix - Rock/Ground types ...", "Gengar - The famous Ghost/Poison type ...",
    "Onix and Steelix are both Rock/Ground types". One claim per Pokémon, so a wrong one stands
    out instead of the whole line staying unread."""
    group = rf"(?P<ps>{ANY_E}(?:{_LIST_SEP}{ANY_E})*)"
    types = rf"(?P<t>{ANY_E}(?:\s*/\s*{ANY_E})?)"
    m = _m(
        rf"^{group}\s*[-–—]\s*(?:(?:the|an?)\s+(?:[a-z]+\s+){{0,2}})?{types}[\s-]*types?\b", s
    ) or _m(
        rf"^{group} are (?:both |all )?(?:pure |dual )?{types}(?:[\s-]*types?)?(?: pok[ée]mon)?$", s
    )
    if not m:
        return []
    pokemon = _pokemon_list(m.group("ps"), ents)
    found = _types_in(m.group("t"), ents)
    if not pokemon or not found or len(found) != len(re.findall(SLOT, m.group("t"))):
        return []
    ctx.pokemon = pokemon[-1]
    return [("types", p, {"types": found, "exact": len(found) > 1}) for p in pokemon]


_TARGET = r"(?:the |a |an )?(?:target|foe|opponent|enemy|opposing pok[ée]mon)"
_FLINCH = (
    rf"(?:(?:make|makes|making) {_TARGET} flinch|flinch(?:es|ing)?|"
    rf"(?:cause|causes|causing) (?:{_TARGET} to )?flinch(?:ing)?)"
)


def r_flinch(s: str, ents: list[_Entity], ctx: _Context) -> Found:
    """Whether a move can make the target flinch, checked against the move's flinch chance.
    The move is named, or the one a list item or sentence just named."""
    who = rf"(?:{E('mv')}\s+|it\s+|this move\s+)?"
    yes = (
        _m(rf"^{who}(?:has|have|with) an? (?:\d+\s*%\s*)?chance (?:to|of) {_FLINCH}$", s)
        or _m(rf"^{who}(?:can|may|might|will|often|sometimes|also) {_FLINCH}$", s)
        or _m(rf"^{who}{_FLINCH}$", s)
    )
    no = _m(
        rf"^{who}(?:can(?:no|')t|cannot|can not|doesn't|does not|won't|will not|never) {_FLINCH}$",
        s,
    )
    m = no or yes
    if not m:
        return []
    move = _ent(ents, m, "mv", "move") if m.groupdict().get("mv") else ctx.move
    if not move:
        return []
    ctx.move = move
    return [("move_attr", move, {"attribute": "flinch", "value": no is None})]


RULES = [
    r_scope,
    r_rank,
    r_compare,
    r_count,
    r_type_chart,
    r_matchup_list,
    r_matchup,
    r_learn,
    r_flinch,
    r_move,
    r_evolve_list,
    r_evolve,
    r_ability,
    r_legendary,
    r_biology,
    r_stat,
    r_types_many,
    r_types,
    r_types_unknown_subject,
]
