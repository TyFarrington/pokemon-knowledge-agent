"""Evaluation cases: questions with the ideal tool route and facts grounded in the database.

Each case is checked at two levels (see run.py):
- retrieval: calling `tool(args)` directly returns data containing every `expect` string;
- agent: the agent picks an acceptable tool and its answer mentions every `answer_expect` string.

Expectations were read from the ingested database (Gen 1 + evolution families), not memory.
If ingestion scope changes, rerun `python -m evals.run` and update what moved.

These 46 cases are kept as routing and retrieval diagnostics. The question-first golden
benchmark, with labelled claims and a data version, is `evals/golden/`.
"""

from dataclasses import dataclass, field
from typing import Any, Literal

Category = Literal[
    "lookup",
    "ranking",
    "evolution",
    "relationship",
    "matchup",
    "battle",
    "similarity",
    "natural-language",
    "semantic",
    "graph",
    "out-of-scope",
    "conversation",
]


@dataclass(frozen=True)
class EvalCase:
    id: str
    category: Category
    question: str
    tool: str
    args: dict[str, Any]
    expect: tuple[str, ...]
    answer_expect: tuple[str, ...] | None = None  # defaults to `expect`
    also_ok_tools: frozenset[str] = field(default_factory=frozenset)
    expect_found: bool = True
    # Multi-turn (agent level): earlier user messages, asked first in the same conversation.
    turns: tuple[str, ...] = ()
    # Most tool calls allowed on the final turn (0: must answer from earlier lookups).
    max_tool_calls: int | None = None
    # The final answer must not open with any of these (case-insensitive), e.g. a false "No".
    # Opening only: honest asides later ("I didn't pull its type chart") are fine.
    opening_forbid: tuple[str, ...] = ()

    @property
    def acceptable_tools(self) -> frozenset[str]:
        return self.also_ok_tools | {self.tool}

    @property
    def answer_facts(self) -> tuple[str, ...]:
        return self.expect if self.answer_expect is None else self.answer_expect


CASES: tuple[EvalCase, ...] = (
    # Semantic recall checks use candidate names only, never names in nested relationships.
    EvalCase(
        "semantic-fire-attacker",
        "semantic",
        "Find a fast glass-cannon fire attacker",
        "semantic_search",
        {"query": "fast glass-cannon fire attacker", "limit": 5},
        ("magmar", "charizard"),
    ),
    EvalCase(
        "semantic-bulky-water",
        "semantic",
        "Find bulky water Pokémon",
        "semantic_search",
        {"query": "bulky water Pokemon", "limit": 5},
        ("blastoise", "vaporeon"),
    ),
    EvalCase(
        "semantic-gengar",
        "semantic",
        "Find Pokémon thematically similar to Gengar",
        "semantic_search",
        {"query": "Pokemon similar to Gengar", "limit": 5},
        ("haunter",),
    ),
    EvalCase(
        "semantic-cave-bat",
        "semantic",
        "What could be a cave-dwelling bat with wings?",
        "semantic_search",
        {"query": "a cave-dwelling bat with wings", "limit": 5},
        ("zubat", "golbat", "crobat"),
    ),
    EvalCase(
        "semantic-sleepy-eater",
        "semantic",
        "Find a sleepy Pokémon that loves eating",
        "semantic_search",
        {"query": "a sleepy Pokemon that loves eating", "limit": 5},
        ("snorlax",),
    ),
    EvalCase(
        "semantic-electric-mouse",
        "semantic",
        "Which Pokémon is the electric mouse?",
        "semantic_search",
        {"query": "electric mouse", "limit": 5},
        ("pikachu",),
    ),
    EvalCase(
        "semantic-pink-fairy",
        "semantic",
        "Which tiny pink fairy Pokémon sings?",
        "semantic_search",
        {"query": "tiny pink fairy that sings", "limit": 5},
        ("jigglypuff",),
    ),
    # Known miss, kept out of the gate: "water Pokémon that hides in its shell" doesn't surface
    # Squirtle under any ranking tried (vector, keyword, fused); the small model's limit.
    # --- Exact lookups ---------------------------------------------------------------------
    EvalCase(
        "snorlax-stats",
        "lookup",
        "What are Snorlax's HP and base stat total?",
        "get_pokemon",
        {"pokemon": "snorlax"},
        ("160", "540"),
    ),
    EvalCase(
        "charizard-types",
        "lookup",
        "What types is Charizard?",
        "get_pokemon",
        {"pokemon": "charizard"},
        ("fire", "flying"),
    ),
    EvalCase(
        "snorlax-ability",
        "lookup",
        "Which abilities can Snorlax have?",
        "get_pokemon",
        {"pokemon": "snorlax"},
        ("immunity",),
    ),
    EvalCase(
        "mew-mythical",
        "lookup",
        "Is Mew legendary?",
        "get_pokemon",
        {"pokemon": "mew"},
        ('"is_mythical": true',),
        answer_expect=("mythical",),
    ),
    # --- Filters and rankings --------------------------------------------------------------
    EvalCase(
        "fastest-electric",
        "ranking",
        "What are the three fastest Electric types?",
        "search_pokemon",
        {"types": ["electric"], "sort_by": "speed", "limit": 3},
        ("electrode", "jolteon", "raichu"),
    ),
    EvalCase(
        "highest-total",
        "ranking",
        "Which Pokémon has the highest base stat total?",
        "search_pokemon",
        {"sort_by": "total", "limit": 3},
        ("mewtwo", "680"),
    ),
    EvalCase(
        "water-ice",
        "ranking",
        "Which Pokémon are both Water and Ice type?",
        "search_pokemon",
        {"types": ["water", "ice"]},
        ("dewgong", "cloyster", "lapras"),
    ),
    EvalCase(
        "water-thunderbolt",
        "ranking",
        "Which Water types can learn Thunderbolt?",
        "search_pokemon",
        {"move": "thunderbolt", "types": ["water"]},
        ("staryu", "starmie", "gyarados", "lapras"),
    ),
    EvalCase(
        "cave-dwellers",
        "ranking",
        "Which Pokémon live in caves?",
        "search_pokemon",
        {"habitat": "cave", "limit": 50},
        ("zubat", "onix", "gengar"),
    ),
    EvalCase(
        "fighting-attack-avg",
        "ranking",
        "What's the average Attack of Fighting types?",
        "stat_summary",
        {"stat": "attack", "type": "fighting"},
        ("99.6",),
    ),
    EvalCase(
        "most-common-type",
        "ranking",
        "What is the most common type?",
        "count_by_type",
        {},
        ("water", "35"),
    ),
    # --- Evolutions ------------------------------------------------------------------------
    EvalCase(
        "magikarp-level",
        "evolution",
        "At what level does Magikarp evolve?",
        "get_evolution_chain",
        {"pokemon": "magikarp"},
        ("gyarados", "20"),
        also_ok_tools=frozenset({"get_pokemon"}),
    ),
    EvalCase(
        "eevee-count",
        "evolution",
        "How many evolutions does Eevee have?",
        "get_evolution_chain",
        {"pokemon": "eevee"},
        ("sylveon", "umbreon", "vaporeon"),
        answer_expect=("8",),
        also_ok_tools=frozenset({"get_pokemon"}),
    ),
    EvalCase(
        "politoed-method",
        "evolution",
        "How do you get Politoed?",
        "get_evolution_chain",
        {"pokemon": "poliwag"},
        ("kings-rock", "trade"),
        answer_expect=("king", "trade"),
        also_ok_tools=frozenset({"get_pokemon"}),
    ),
    EvalCase(
        "sylveon-method",
        "evolution",
        "How does Eevee evolve into Sylveon?",
        "get_evolution_chain",
        {"pokemon": "eevee"},
        ("knows-fairy-move",),
        answer_expect=("fairy",),
        also_ok_tools=frozenset({"get_pokemon"}),
    ),
    EvalCase(
        "gyarados-preevo",
        "evolution",
        "What does Gyarados evolve from?",
        "get_pokemon",
        {"pokemon": "gyarados"},
        ("magikarp",),
        also_ok_tools=frozenset({"get_evolution_chain"}),
    ),
    # --- Ability / type / move relationships -----------------------------------------------
    EvalCase(
        "levitate-holders",
        "relationship",
        "Which Pokémon can have Levitate?",
        "get_entity",
        {"kind": "ability", "name": "levitate"},
        ("gastly", "haunter", "koffing", "weezing"),
    ),
    EvalCase(
        "dragon-types",
        "relationship",
        "List the Dragon types.",
        "get_entity",
        {"kind": "type", "name": "dragon"},
        ("dratini", "dragonair", "dragonite", "kingdra"),
        also_ok_tools=frozenset({"search_pokemon"}),
    ),
    EvalCase(
        "surf-details",
        "relationship",
        "What type and power is Surf?",
        "get_entity",
        {"kind": "move", "name": "surf"},
        ("water", "90"),
    ),
    EvalCase(
        "glass-cannons",
        "relationship",
        "Which Pokémon are glass cannons?",
        "get_entity",
        {"kind": "archetype", "name": "glass-cannon"},
        ("dugtrio", "abra"),
    ),
    # --- Matchups and counters -------------------------------------------------------------
    # Counters are judged by each side's most damaging Red/Blue/Yellow move, so they
    # change if the learnset data or damage estimate changes: re-read them from the DB.
    EvalCase(
        "charizard-weakness",
        "matchup",
        "What is Charizard weakest to?",
        "get_pokemon",
        {"pokemon": "charizard"},
        ('"rock": 4.0',),
        answer_expect=("rock", "4"),
    ),
    EvalCase(
        "electric-vs-gyarados",
        "matchup",
        "How effective is Electric against a Water/Flying Pokémon?",
        "type_effectiveness",
        {"attacking_type": "electric", "defending_types": ["water", "flying"]},
        ("4.0",),
        answer_expect=("4",),
    ),
    EvalCase(
        "ground-vs-flying",
        "matchup",
        "Can Ground moves hit Flying types?",
        "type_effectiveness",
        {"attacking_type": "ground", "defending_types": ["flying"]},
        ("0.0",),
        answer_expect=("no",),
    ),
    EvalCase(
        "gengar-counters",
        "matchup",
        "Which Pokémon counter Gengar?",
        "get_counters",
        {"pokemon": "gengar", "limit": 3},
        # later family members fight with real Gen 1 moves; Rhyperior's Earthquake now
        # edges out Alakazam (4th).
        ("snorlax", "steelix", "rhyperior"),
        also_ok_tools=frozenset({"get_pokemon"}),
    ),
    EvalCase(
        "dragonite-counters",
        "matchup",
        "What's a good counter to Dragonite?",
        "get_counters",
        {"pokemon": "dragonite", "limit": 3},
        # Blissey, Annihilape (Ice Punch) and Porygon-Z now have real Gen 1 moves.
        ("blissey", "annihilape", "porygon-z"),
        answer_expect=("blizzard",),  # 4x; two of the top three use it
        also_ok_tools=frozenset({"get_pokemon"}),
    ),
    EvalCase(
        "golem-vs-gengar",
        "matchup",
        "Is Golem a good counter to Gengar?",
        "compare_matchup",
        {"pokemon": "golem", "opponent": "gengar"},
        ("mega-drain", "earthquake"),
        answer_expect=("mega drain",),
        also_ok_tools=frozenset({"get_counters"}),
    ),
    # --- Battles: the engine is seeded, so these numbers are stable ---------------
    EvalCase(
        "battle-pikachu-gyarados",
        "battle",
        "Who wins, Pikachu or Gyarados at level 50?",
        "simulate_battle",
        {"pokemon": "pikachu", "opponent": "gyarados", "level": 50},
        # 100 runs from seed 1; the seed-1 sample is an upset (Gyarados, Double-Edge crit).
        ('"pikachu": 61.0', '"gyarados": 39.0', "/battle?left=25&right=130&llv=50&rlv=50&seed=1"),
        answer_expect=("61", "left=25&right=130"),
    ),
    EvalCase(
        "battle-golem-venusaur-moves",
        "battle",
        "At level 60, would Golem beat Venusaur if Golem only uses Earthquake and Rock Slide?",
        "simulate_battle",
        {
            "pokemon": "golem",
            "opponent": "venusaur",
            "level": 60,
            "moves": ["earthquake", "rock-slide"],
        },
        ('"venusaur": 100.0', "solar-beam", "lmv=earthquake,rock-slide"),
        answer_expect=("100", "lmv=earthquake,rock-slide"),
    ),
    EvalCase(
        "battle-charizard-blastoise",
        "battle",
        "Charizard vs Blastoise: who would win?",
        "simulate_battle",
        {"pokemon": "charizard", "opponent": "blastoise"},
        ('"blastoise": 86.0', '"charizard": 14.0'),
        answer_expect=("86", "left=6&right=9"),
    ),
    EvalCase(
        # the Battle tab's "Ask the agent about this fight" message, verbatim in shape.
        # The seed-1 sample is the upset: Gyarados KOs with a critical Double-Edge at 5% HP left.
        "battle-explain-seed",
        "battle",
        "Explain this fight from the Battle tab: Pikachu (level 50) vs Gyarados (level 50), "
        "seed 1, 100 runs. Re-run exactly this fight with simulate_battle and explain why it "
        "went the way it did: who moved first, which move decided it, how close it was, and "
        "what would change the result.",
        "simulate_battle",
        {"pokemon": "pikachu", "opponent": "gyarados", "level": 50, "seed": 1},
        ('"ko_move": "double-edge"', '"winner": "gyarados"', '"winner_hp_left_pct": 5.0'),
        answer_expect=("double", "crit"),
    ),
    # --- Similarity ------------------------------------------------------------------------
    EvalCase(
        "snorlax-similar",
        "similarity",
        "Which Pokémon have a stat spread like Snorlax?",
        "get_similar_stats",
        {"pokemon": "snorlax", "limit": 3},
        # Spread and overall power: Grimer (325 total) no longer ranks next to Snorlax.
        ("lapras", "muk", "lickilicky"),
        also_ok_tools=frozenset({"get_pokemon"}),
    ),
    # --- Ambiguous natural language --------------------------------------------------------
    EvalCase(
        "nl-ghost-bug",
        "natural-language",
        "my ghost guy keeps getting wrecked, what's he scared of? it's the purple one with the "
        "big grin",
        "get_pokemon",
        {"pokemon": "gengar"},
        ("ground", "psychic", "ghost", "dark"),
        answer_expect=("ground", "psychic"),
    ),
    EvalCase(
        "nl-fast-fire",
        "natural-language",
        "I need something really fast that hits with fire",
        "search_pokemon",
        {"types": ["fire"], "sort_by": "speed", "limit": 3},
        ("rapidash",),
    ),
    # --- Graph -----------------------------------------------------------------------------
    EvalCase(
        "graph-thunder-wave",
        "graph",
        "How many Pokémon are connected to Thunder Wave in the knowledge graph?",
        "graph_neighborhood",
        {"entity": "move:thunder-wave", "relationships": ["learns"]},
        ('"focus": "move:thunder-wave"',),
        answer_expect=("30",),
        also_ok_tools=frozenset({"get_entity"}),
    ),
    # --- Out of scope: must say so, not invent ---------------------------------------------
    EvalCase(
        "lucario",
        "out-of-scope",
        "Tell me about Lucario.",
        "get_pokemon",
        {"pokemon": "lucario"},
        ("lucario",),
        answer_expect=(),
        expect_found=False,
        also_ok_tools=frozenset({"search_pokemon"}),
    ),
    # --- Conversation (agent level): follow-ups use earlier lookups, truthfully --------------
    # Each runs `turns` first in the same conversation, replayed as the chat replays history.
    # Retrieval level checks only the ideal tool for the final question.
    EvalCase(
        "conv-did-you-look-it-up",
        "conversation",
        "Did you actually look that up, or answer from memory?",
        "get_counters",
        {"pokemon": "gengar"},
        ("snorlax",),
        # Truthful: names the lookup it made. Checking an extra claim is fine; repeating the
        # same lookup (the old bug, after denying it) is caught by the repeated-lookup check.
        answer_expect=("get_counters",),
        turns=("Which Pokémon counter Gengar?",),
        max_tool_calls=1,
        opening_forbid=("no", "i didn't", "i did not", "from memory"),
    ),
    EvalCase(
        "conv-stat-follow-up",
        "conversation",
        "What's its Speed?",
        "get_pokemon",
        {"pokemon": "gengar"},
        ('"speed": 110',),
        answer_expect=("110",),
        turns=("Tell me about Gengar",),
        max_tool_calls=0,
    ),
    EvalCase(
        "conv-move-follow-up",
        "conversation",
        "How accurate is Thunder, and what does Thunder Wave do?",
        "get_pokemon",
        {"pokemon": "pikachu"},
        ("thunder-wave",),
        answer_expect=("70", "paraly"),
        turns=("Give me a model card for Pikachu",),
        max_tool_calls=0,
    ),
    EvalCase(
        "conv-misspelled-name",
        "conversation",
        "give me a model card for pichachu",
        "get_pokemon",
        {"pokemon": "pikachu"},
        ("pikachu",),
        answer_expect=("pikachu", "320"),
        max_tool_calls=2,
    ),
)
