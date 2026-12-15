"""Battle API layer: resolve two setups from the database, run seeded battles, summarise.

Nothing is stored. A battle is fully described by its request (both setups and a seed), so the
same request always returns the same fight.
"""

from collections import Counter
from typing import Any, Literal

from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.battle import data, engine
from app.retrieval.schemas import PokemonMedia
from app.retrieval.structured import learnset_note

MAX_RUNS = 500


class SideSetup(BaseModel):
    pokemon: str = Field(description="Name or Pokédex number")
    level: int = Field(default=50, ge=1, le=100)
    moves: list[str] = Field(default=[], max_length=4, description="Empty: pick automatically")
    training: Literal["wild", "trained", "maxed"] = "trained"
    ai: Literal["strongest", "smart", "random"] = "smart"


class BattleRequest(BaseModel):
    left: SideSetup
    right: SideSetup
    seed: int = Field(default=1, ge=0, le=2**31 - 1)
    runs: int = Field(
        default=100, ge=1, le=MAX_RUNS, description="Battles for the win-rate summary"
    )


class BattleMove(BaseModel):
    name: str
    type: str
    damage_class: str
    power: int | None
    accuracy: int | None
    pp: int
    priority: int
    short_effect: str | None
    supported: bool  # False: the engine doesn't model it (shown, but can't be picked)


class BattleSide(BaseModel):
    id: int
    name: str
    types: list[str]
    level: int
    training: str
    ai: str
    stats: dict[str, int]  # at this level and training
    max_hp: int
    moves: list[BattleMove]  # the four it fights with
    learnset: list[BattleMove]  # everything it could pick
    learnset_note: str  # where those moves come from
    media: PokemonMedia


class BattleEvent(BaseModel):
    turn: int
    type: str
    side: int | None
    text: str
    data: dict[str, Any]


class BattleSummary(BaseModel):
    runs: int
    wins: list[int]  # [left, right]
    draws: int
    win_rate: list[float]  # percentages
    average_turns: float
    top_moves: list[list[tuple[str, int]]]  # per side: most-used moves across all runs


class PreparedBattle(BaseModel):
    sides: list[BattleSide]


class BattleResponse(BaseModel):
    seed: int
    sides: list[BattleSide]
    events: list[BattleEvent]  # the battle for `seed`, turn by turn
    winner: int | None
    turns: int
    summary: BattleSummary
    # Caveats that make the result unreliable, e.g. a side that can only Struggle.
    warnings: list[str] = []


class UnknownPokemon(ValueError):
    pass


def _move_out(m: data.MoveInfo) -> BattleMove:
    return BattleMove(
        name=m.name,
        type=m.type_name,
        damage_class=m.damage_class,
        power=m.power,
        accuracy=m.accuracy,
        pp=m.pp,
        priority=m.priority,
        short_effect=m.short_effect,
        supported=engine.is_supported(m),
    )


def _load(
    session: Session, request: BattleRequest
) -> tuple[data.World, list[engine.Fighter], list[Any]]:
    world = data.load_world(session)
    rows, species = [], []
    for setup in (request.left, request.right):
        row = data.resolve(session, setup.pokemon)
        if row is None:
            raise UnknownPokemon(f"Unknown Pokémon: {setup.pokemon}")
        rows.append(row)
        species.append(data.load_species(session, row, world))
    fighters = [
        engine.make_fighter(side, species[side], setup.level, setup.training, setup.ai, [])
        for side, setup in enumerate((request.left, request.right))
    ]
    for side, setup in enumerate((request.left, request.right)):
        fighter = fighters[side]
        by_name = {m.name: m for m in fighter.species.learnset}
        picked = [
            by_name[n]
            for n in dict.fromkeys(setup.moves)
            if n in by_name and engine.is_supported(by_name[n])
        ]
        fighter.moves = picked or engine.auto_moves(fighter, fighters[1 - side], world)
        fighter.pp = {m.name: m.pp for m in fighter.moves}
    return world, fighters, rows


def _sides(fighters: list[engine.Fighter], rows: list[Any]) -> list[BattleSide]:
    return [
        BattleSide(
            id=f.species.id,
            name=f.species.name,
            types=list(f.species.type_names),
            level=f.level,
            training=f.training,
            ai=f.ai,
            stats=f.stats,
            max_hp=f.max_hp,
            moves=[_move_out(m) for m in f.moves],
            learnset=[_move_out(m) for m in f.species.learnset],
            learnset_note=learnset_note(row.learnset_source, len(f.species.learnset)),
            media=PokemonMedia.model_validate(row),
        )
        for f, row in zip(fighters, rows, strict=True)
    ]


def _warnings(fighters: list[engine.Fighter]) -> list[str]:
    """A side with no usable move fights with Struggle only (which also hurts itself), so the
    result says nothing about the matchup. Today: Ditto, whose only move (Transform) the engine
    doesn't model."""
    out = []
    for f in fighters:
        if [m.name for m in f.moves] != [engine.STRUGGLE.name]:
            continue
        unmodelled = sorted(engine.display(m.name) for m in f.species.learnset)
        why = (
            f"the engine doesn't model {', '.join(unmodelled)}"
            if unmodelled
            else "it learns no moves here"
        )
        out.append(
            f"{engine.display(f.species.name)} can only use Struggle ({why}), so this result "
            "doesn't reflect a real battle."
        )
    return out


def prepare(session: Session, request: BattleRequest) -> PreparedBattle:
    """Resolve both sides (stats at level, the four moves) without fighting: for the setup UI."""
    _, fighters, rows = _load(session, request)
    return PreparedBattle(sides=_sides(fighters, rows))


def battle(session: Session, request: BattleRequest) -> BattleResponse:
    world, fighters, rows = _load(session, request)
    shown = engine.simulate(fighters[0], fighters[1], world, request.seed)
    wins, draws, turns = [0, 0], 0, 0
    usage: tuple[Counter, Counter] = (Counter(), Counter())
    for offset in range(request.runs):
        result = (
            shown
            if offset == 0
            else engine.simulate(fighters[0], fighters[1], world, request.seed + offset)
        )
        if result.winner is None:
            draws += 1
        else:
            wins[result.winner] += 1
        turns += result.turns
        for side in (0, 1):
            usage[side].update(result.moves_used[side])
    return BattleResponse(
        seed=request.seed,
        sides=_sides(fighters, rows),
        events=[BattleEvent(**e) for e in shown.events],
        winner=shown.winner,
        turns=shown.turns,
        warnings=_warnings(fighters),
        summary=BattleSummary(
            runs=request.runs,
            wins=wins,
            draws=draws,
            win_rate=[round(100 * w / request.runs, 1) for w in wins],
            average_turns=round(turns / request.runs, 1),
            top_moves=[usage[side].most_common(4) for side in (0, 1)],
        ),
    )
