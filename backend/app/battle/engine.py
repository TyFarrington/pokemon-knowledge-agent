"""Turn-by-turn 1v1 battle engine. Pure: no database, no I/O; a seeded `random.Random` makes every
battle reproducible, so fights are recomputed from their inputs instead of stored.

How a turn works (modern rules, Gen 1 learnsets):
1. Each side picks a move (its AI), unless it must recharge or is mid-charge.
2. Higher priority goes first, then higher effective Speed (paralysis halves it), ties random.
3. Each move: status checks (sleep, freeze, paralysis, flinch, confusion), accuracy, then its
   effect: damage (STAB, type chart, crits, random roll, burn, screens), status, stat stages,
   drain/recoil, healing, multi-hit, one-hit KOs, charge/recharge moves.
4. End of turn: burn, poison, Toxic and Leech Seed damage; screens tick down.
A side wins when the other faints; 100 turns is a draw. No abilities or items (Gen 1 had none).
"""

import math
import random
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Literal

from app.battle.data import MoveInfo, Species, World

Training = Literal["wild", "trained", "maxed"]
AI = Literal["strongest", "smart", "random"]

# IVs and EVs (per stat) for each training preset; neutral nature throughout.
TRAINING: dict[str, tuple[int, int]] = {"wild": (15, 0), "trained": (31, 84), "maxed": (31, 252)}
STAT_KEYS = ("hp", "attack", "defense", "special_attack", "special_defense", "speed")
STAGE_KEYS = (
    "attack",
    "defense",
    "special-attack",
    "special-defense",
    "speed",
    "accuracy",
    "evasion",
)
STAGE_NAMES = {
    "attack": "Attack",
    "defense": "Defense",
    "special-attack": "Sp. Atk",
    "special-defense": "Sp. Def",
    "speed": "Speed",
    "accuracy": "accuracy",
    "evasion": "evasiveness",
}
MAX_TURNS = 100

CHARGE_MOVES = {"solar-beam", "sky-attack", "skull-bash", "razor-wind", "dig", "fly"}
RECHARGE_MOVES = {"hyper-beam"}
SELF_KO_MOVES = {"self-destruct", "explosion"}
FIXED_DAMAGE = {"sonic-boom": 20, "dragon-rage": 40}
LEVEL_DAMAGE = {"seismic-toss", "night-shade"}
# Moves the engine doesn't model; they're shown but can't be picked, and auto sets skip them.
UNSUPPORTED = {
    "counter",
    "bide",
    "metronome",
    "mimic",
    "mirror-move",
    "transform",
    "substitute",
    "disable",
    "conversion",
    "teleport",
    "splash",
    "roar",
    "whirlwind",
    "mist",
    "focus-energy",
    "rage",
    "pay-day",
    "thrash",
    "petal-dance",
    "wrap",
    "bind",
    "fire-spin",
    "clamp",
    "dream-eater",
}

STRUGGLE = MoveInfo(
    name="struggle",
    type_id=None,
    type_name="typeless",
    damage_class="physical",
    power=50,
    accuracy=None,
    pp=1,
    category="damage",
    drain=-25,
)
CONFUSION_HIT = MoveInfo(
    name="confusion-self-hit",
    type_id=None,
    type_name="typeless",
    damage_class="physical",
    power=40,
    accuracy=None,
    pp=1,
)

# Status immunities (modern): Electric can't be paralyzed, Fire burned, Ice frozen,
# Poison/Steel poisoned; Grass can't be Leech Seeded.
IMMUNE = {
    "paralysis": {"electric"},
    "burn": {"fire"},
    "freeze": {"ice"},
    "poison": {"poison", "steel"},
    "toxic": {"poison", "steel"},
    "leech-seed": {"grass"},
}
STATUS_TEXT = {
    "paralysis": "was paralyzed! It may be unable to move!",
    "burn": "was burned!",
    "poison": "was poisoned!",
    "toxic": "was badly poisoned!",
    "sleep": "fell asleep!",
    "freeze": "was frozen solid!",
}


def display(name: str) -> str:
    return " ".join(w.capitalize() for w in name.split("-"))


def level_stats(species: Species, level: int, training: str) -> dict[str, int]:
    iv, ev = TRAINING[training]
    out = {}
    for key in STAT_KEYS:
        base = getattr(species.base, key)
        core = (2 * base + iv + ev // 4) * level // 100
        out[key] = core + level + 10 if key == "hp" else core + 5
    return out


def is_supported(move: MoveInfo) -> bool:
    return move.name not in UNSUPPORTED


def is_damaging(move: MoveInfo) -> bool:
    return (
        move.power is not None
        or move.name in FIXED_DAMAGE
        or move.name in LEVEL_DAMAGE
        or move.name in ("super-fang", "psywave", "low-kick")
        or move.category == "ohko"
    )


@dataclass
class Fighter:
    side: int
    species: Species
    level: int
    training: str
    ai: str
    stats: dict[str, int]
    moves: list[MoveInfo]
    hp: int = 0
    pp: dict[str, int] = field(default_factory=dict)
    status: str | None = None
    sleep_turns: int = 0
    toxic_n: int = 0
    stages: dict[str, int] = field(default_factory=lambda: dict.fromkeys(STAGE_KEYS, 0))
    confusion: int = 0
    seeded: bool = False
    recharging: bool = False
    charging: MoveInfo | None = None
    flinched: bool = False
    reflect: int = 0
    light_screen: int = 0

    def __post_init__(self) -> None:
        self.hp = self.hp or self.stats["hp"]
        self.pp = self.pp or {m.name: m.pp for m in self.moves}

    @property
    def max_hp(self) -> int:
        return self.stats["hp"]

    @property
    def name(self) -> str:
        return display(self.species.name)

    def stat(self, key: str, *, crit_attacker: bool = False, crit_defender: bool = False) -> float:
        stage_key = key.replace("_", "-")
        stage = self.stages.get(stage_key, 0)
        if crit_attacker:
            stage = max(stage, 0)  # a crit ignores the attacker's drops...
        if crit_defender:
            stage = min(stage, 0)  # ...and the defender's boosts
        value = self.stats[key] * max(2, 2 + stage) / max(2, 2 - stage)
        if key == "speed" and self.status == "paralysis":
            value /= 2
        return value


@dataclass
class BattleResult:
    events: list[dict[str, Any]]
    winner: int | None  # 0 left, 1 right, None draw
    turns: int
    moves_used: tuple[Counter, Counter]


def make_fighter(
    side: int,
    species: Species,
    level: int,
    training: str,
    ai: str,
    moves: list[MoveInfo],
) -> Fighter:
    return Fighter(
        side=side,
        species=species,
        level=level,
        training=training,
        ai=ai,
        stats=level_stats(species, level, training),
        moves=moves,
    )


class Battle:
    def __init__(self, left: Fighter, right: Fighter, world: World, seed: int) -> None:
        self.fighters = (left, right)
        self.world = world
        self.rng = random.Random(seed)
        self.events: list[dict[str, Any]] = []
        self.turn = 0
        self.used: tuple[Counter, Counter] = (Counter(), Counter())
        # Who wins if both faint at once (modern rules): the recoil user wins; a Self-Destruct /
        # Explosion user loses. Anything else (e.g. both poisoned out) is a draw.
        self.double_ko_winner: int | None = None

    # --- events ---------------------------------------------------------------------------

    def emit(self, kind: str, side: int | None, text: str, **data: Any) -> None:
        self.events.append(
            {"turn": self.turn, "type": kind, "side": side, "text": text, "data": data}
        )

    def foe(self, f: Fighter) -> Fighter:
        return self.fighters[1 - f.side]

    # --- the loop --------------------------------------------------------------------------

    def run(self) -> BattleResult:
        left, right = self.fighters
        self.emit(
            "start", None, f"{left.name} (Lv. {left.level}) vs. {right.name} (Lv. {right.level})!"
        )
        for f in self.fighters:
            self.emit("switch_in", f.side, f"Go! {f.name}!", hp=f.hp, max_hp=f.max_hp)
        while self.turn < MAX_TURNS:
            self.turn += 1
            self.emit("turn", None, f"Turn {self.turn}")
            choices = [self.choose(f) for f in self.fighters]
            order = self.order(choices)
            for f in self.fighters:
                f.flinched = False
            for index, side in enumerate(order):
                user = self.fighters[side]
                if user.hp <= 0 or self.foe(user).hp <= 0:
                    continue
                self.act(user, choices[side], moved_first=index == 0)
                if winner := self.check_end():
                    return winner
            self.end_of_turn()
            if winner := self.check_end():
                return winner
        self.emit("draw", None, "The battle went on too long. It's a draw!")
        return BattleResult(self.events, None, self.turn, self.used)

    def check_end(self) -> BattleResult | None:
        fainted = [f for f in self.fighters if f.hp <= 0]
        if not fainted:
            return None
        for f in fainted:
            if not any(e["type"] == "faint" and e["side"] == f.side for e in self.events):
                self.emit("faint", f.side, f"{f.name} fainted!")
        if len(fainted) == 2:
            if self.double_ko_winner is None:
                self.emit("draw", None, "Both Pokémon fainted. It's a draw!")
                return BattleResult(self.events, None, self.turn, self.used)
            winner = self.fighters[self.double_ko_winner]
            self.emit("win", winner.side, f"{winner.name} wins!")
            return BattleResult(self.events, winner.side, self.turn, self.used)
        winner = self.foe(fainted[0])
        self.emit("win", winner.side, f"{winner.name} wins!")
        return BattleResult(self.events, winner.side, self.turn, self.used)

    def order(self, choices: list[MoveInfo | None]) -> list[int]:
        def key(side: int) -> tuple[int, float, float]:
            move = choices[side]
            return (
                move.priority if move else 0,
                self.fighters[side].stat("speed"),
                self.rng.random(),
            )

        return sorted((0, 1), key=key, reverse=True)

    # --- choosing ----------------------------------------------------------------------------

    def choose(self, f: Fighter) -> MoveInfo | None:
        if f.recharging:
            return None
        if f.charging:
            return f.charging
        usable = [m for m in f.moves if f.pp.get(m.name, 0) > 0]
        if not usable:
            return STRUGGLE
        return choose_move(f, self.foe(f), usable, self.world, self.rng, self.turn)

    # --- acting ------------------------------------------------------------------------------

    def act(self, user: Fighter, move: MoveInfo | None, moved_first: bool) -> None:
        target = self.foe(user)
        if user.recharging or move is None:
            user.recharging = False
            self.emit("cant_move", user.side, f"{user.name} must recharge!", reason="recharge")
            return
        if not self.can_move(user):
            user.charging = None
            return
        if user.confusion:
            user.confusion -= 1
            if user.confusion == 0:
                self.emit(
                    "status_end",
                    user.side,
                    f"{user.name} snapped out of its confusion!",
                    status="confusion",
                )
            else:
                self.emit("confused", user.side, f"{user.name} is confused!")
                if self.rng.random() < 1 / 3:
                    damage = self.damage(user, user, CONFUSION_HIT, crit=False, effectiveness=1.0)
                    self.hurt(user, damage, "It hurt itself in its confusion!", source="confusion")
                    user.charging = None
                    return

        charging_now = user.charging is not None
        if move.name in CHARGE_MOVES and not charging_now:
            user.charging = move
            user.pp[move.name] = user.pp.get(move.name, 1) - 1
            self.used[user.side][move.name] += 1
            self.emit(
                "move", user.side, f"{user.name} used {display(move.name)}!", **move_data(move)
            )
            self.emit("charge", user.side, charge_text(user, move), move=move.name)
            return
        user.charging = None
        if not charging_now and move is not STRUGGLE:
            user.pp[move.name] = user.pp.get(move.name, 1) - 1
            self.used[user.side][move.name] += 1
        if charging_now:
            self.emit(
                "move", user.side, f"{user.name} unleashed {display(move.name)}!", **move_data(move)
            )
        else:
            self.emit(
                "move", user.side, f"{user.name} used {display(move.name)}!", **move_data(move)
            )

        targets_foe = move.target not in ("user", "users-field", "user-and-allies", "entire-field")
        if targets_foe and not self.hits(user, target, move):
            self.emit("miss", user.side, f"{user.name}'s attack missed!", move=move.name)
            return
        self.resolve(user, target, move, moved_first)

    def can_move(self, user: Fighter) -> bool:
        if user.status == "freeze":
            if self.rng.random() < 0.2:
                user.status = None
                self.emit("status_end", user.side, f"{user.name} thawed out!", status="freeze")
                return True
            self.emit("cant_move", user.side, f"{user.name} is frozen solid!", reason="freeze")
            return False
        if user.status == "sleep":
            user.sleep_turns -= 1
            if user.sleep_turns <= 0:
                user.status = None
                self.emit("status_end", user.side, f"{user.name} woke up!", status="sleep")
                return True
            self.emit("cant_move", user.side, f"{user.name} is fast asleep.", reason="sleep")
            return False
        if user.flinched:
            self.emit(
                "cant_move", user.side, f"{user.name} flinched and couldn't move!", reason="flinch"
            )
            return False
        if user.status == "paralysis" and self.rng.random() < 0.25:
            self.emit(
                "cant_move",
                user.side,
                f"{user.name} is paralyzed! It can't move!",
                reason="paralysis",
            )
            return False
        return True

    def hits(self, user: Fighter, target: Fighter, move: MoveInfo) -> bool:
        if move.category == "ohko":
            if target.level > user.level:
                return False
            return self.rng.random() * 100 < 30 + (user.level - target.level)
        if move.accuracy is None:
            return True
        stage = max(-6, min(6, user.stages["accuracy"] - target.stages["evasion"]))
        factor = max(3, 3 + stage) / max(3, 3 - stage)
        return self.rng.random() * 100 < move.accuracy * factor

    def resolve(self, user: Fighter, target: Fighter, move: MoveInfo, moved_first: bool) -> None:
        name = move.name
        if name in UNSUPPORTED:
            self.emit("fail", user.side, "But nothing happened!")
            return
        if name == "rest":
            if user.hp == user.max_hp:
                self.emit("fail", user.side, "But it failed!")
                return
            user.status, user.sleep_turns, user.toxic_n = "sleep", 3, 0  # sleeps through 2 turns
            self.heal(user, user.max_hp - user.hp, f"{user.name} slept and became healthy!")
            self.emit("status", user.side, f"{user.name} fell asleep!", status="sleep")
            return
        if name == "haze":
            for f in self.fighters:
                f.stages = dict.fromkeys(STAGE_KEYS, 0)
            self.emit("stat", None, "All stat changes were eliminated!", stat="all", change=0)
            return
        if name in ("reflect", "light-screen"):
            attr = name.replace("-", "_")
            if getattr(user, attr):
                self.emit("fail", user.side, "But it failed!")
                return
            setattr(user, attr, 5)
            kind = "physical" if name == "reflect" else "special"
            self.emit(
                "screen",
                user.side,
                f"{display(name)} made {user.name} stronger against {kind} moves!",
                screen=name,
            )
            return
        if name == "leech-seed":
            if target.seeded or set(target.species.type_names) & IMMUNE["leech-seed"]:
                self.emit("fail", user.side, f"It doesn't affect {target.name}…")
                return
            target.seeded = True
            self.emit("status", target.side, f"{target.name} was seeded!", status="leech-seed")
            return

        if is_damaging(move):
            self.damage_move(user, target, move, moved_first)
            return
        if move.category == "ailment" or (move.category == "swagger"):
            self.inflict(user, target, move, always=True)
            if move.category == "swagger":
                self.change_stats(target, move.stat_changes)
            return
        if move.category == "net-good-stats":
            receiver = user if move.target == "user" else target
            self.change_stats(receiver, move.stat_changes)
            return
        if move.category == "heal" or move.healing > 0:
            if user.hp == user.max_hp:
                self.emit("fail", user.side, "But it failed!")
                return
            amount = max(1, user.max_hp * move.healing // 100)
            self.heal(user, amount, f"{user.name} restored its HP!")
            return
        self.emit("fail", user.side, "But nothing happened!")

    def damage_move(
        self, user: Fighter, target: Fighter, move: MoveInfo, moved_first: bool
    ) -> None:
        effectiveness = self.world.multiplier(move.type_id, target.species.type_ids)
        if move.category == "ohko":
            if effectiveness == 0:
                self.emit("immune", target.side, f"It doesn't affect {target.name}…")
                return
            self.hurt(
                target, target.hp, "It's a one-hit KO!", effectiveness=effectiveness, ohko=True
            )
            return

        fixed = self.fixed_damage(user, target, move)
        if fixed is not None:
            if effectiveness == 0:
                self.emit("immune", target.side, f"It doesn't affect {target.name}…")
                return
            self.hurt(target, fixed, None, effectiveness=1.0)
        else:
            if effectiveness == 0:
                self.emit("immune", target.side, f"It doesn't affect {target.name}…")
                return
            hits = self.hit_count(move)
            total, crits = 0, 0
            for _ in range(hits):
                crit = self.rng.random() < crit_chance(move.crit_rate)
                crits += crit
                amount = self.damage(user, target, move, crit=crit, effectiveness=effectiveness)
                total += min(amount, target.hp - total)
                if total >= target.hp:
                    break
            notes = []
            if crits:
                notes.append("A critical hit!")
            if effectiveness > 1:
                notes.append("It's super effective!")
            elif effectiveness < 1:
                notes.append("It's not very effective…")
            if hits > 1:
                notes.append(f"It hit {hits} times!")
            self.hurt(
                target,
                total,
                " ".join(notes) or None,
                effectiveness=effectiveness,
                crit=bool(crits),
                hits=hits,
            )
            if move.drain > 0 and total > 0 and user.hp > 0:
                self.heal(
                    user,
                    max(1, total * move.drain // 100),
                    f"{target.name} had its energy drained!",
                )
            elif move.drain < 0 and total > 0:
                recoil = max(1, total * -move.drain // 100)
                if target.hp <= 0:
                    self.double_ko_winner = user.side
                self.hurt(user, recoil, f"{user.name} is damaged by recoil!", source="recoil")

        if move.name in SELF_KO_MOVES:
            self.double_ko_winner = target.side
            self.hurt(user, user.hp, f"{user.name} fainted from the blast!", source="self-destruct")
            return
        if target.hp <= 0:
            return
        if move.name in RECHARGE_MOVES:
            user.recharging = True
        chance = move.ailment_chance or 100
        if move.category == "damage-ailment" and move.ailment and self.rng.random() * 100 < chance:
            self.inflict(user, target, move, always=False)
        if move.flinch_chance and moved_first and self.rng.random() * 100 < move.flinch_chance:
            target.flinched = True
        if move.stat_changes and self.rng.random() * 100 < (move.stat_chance or 100):
            if move.category == "damage-lower":
                self.change_stats(target, move.stat_changes)
            elif move.category == "damage-raise":
                self.change_stats(user, move.stat_changes)

    def fixed_damage(self, user: Fighter, target: Fighter, move: MoveInfo) -> int | None:
        if move.name in FIXED_DAMAGE:
            return FIXED_DAMAGE[move.name]
        if move.name in LEVEL_DAMAGE:
            return user.level
        if move.name == "super-fang":
            return max(1, target.hp // 2)
        if move.name == "psywave":
            return self.rng.randint(1, max(1, int(user.level * 1.5)))
        return None

    def hit_count(self, move: MoveInfo) -> int:
        lo, hi = move.min_hits, move.max_hits
        if not lo or not hi:
            return 1
        if (lo, hi) == (2, 5):
            return self.rng.choices((2, 3, 4, 5), weights=(35, 35, 15, 15))[0]
        return self.rng.randint(lo, hi)

    def damage(
        self, user: Fighter, target: Fighter, move: MoveInfo, *, crit: bool, effectiveness: float
    ) -> int:
        power = move.power or 50  # Low Kick: Gen 1's fixed 50
        physical = move.damage_class == "physical"
        attack = user.stat("attack" if physical else "special_attack", crit_attacker=crit)
        defense = target.stat("defense" if physical else "special_defense", crit_defender=crit)
        base = (2 * user.level / 5 + 2) * power * attack / defense / 50 + 2
        modifier = self.rng.uniform(0.85, 1.0) * effectiveness
        if crit:
            modifier *= 1.5
        if move.type_id is not None and move.type_id in user.species.type_ids:
            modifier *= 1.5
        if physical and user.status == "burn":
            modifier *= 0.5
        if not crit and ((physical and target.reflect) or (not physical and target.light_screen)):
            modifier *= 0.5
        return max(1, math.floor(base * modifier))

    # --- effects ----------------------------------------------------------------------------

    def hurt(self, target: Fighter, amount: int, text: str | None, **data: Any) -> None:
        amount = max(0, min(amount, target.hp))
        target.hp -= amount
        lost = f"{target.name} lost {round(100 * amount / target.max_hp)}% of its HP."
        # Effectiveness notes and hit counts lead; residual damage keeps its own message.
        message = lost if text is None else text if "source" in data else f"{text} {lost}"
        self.emit(
            "damage",
            target.side,
            message,
            amount=amount,
            hp=target.hp,
            max_hp=target.max_hp,
            pct=round(100 * amount / target.max_hp, 1),
            **data,
        )

    def heal(self, target: Fighter, amount: int, text: str) -> None:
        amount = max(0, min(amount, target.max_hp - target.hp))
        target.hp += amount
        self.emit("heal", target.side, text, amount=amount, hp=target.hp, max_hp=target.max_hp)

    def inflict(self, user: Fighter, target: Fighter, move: MoveInfo, *, always: bool) -> None:
        ailment = "toxic" if move.name == "toxic" else move.ailment
        if not ailment:
            return
        if (
            move.name == "thunder-wave"
            and self.world.multiplier(move.type_id, target.species.type_ids) == 0
        ):
            self.emit("immune", target.side, f"It doesn't affect {target.name}…")
            return
        if ailment == "confusion":
            if target.confusion:
                if always:
                    self.emit("fail", target.side, f"{target.name} is already confused!")
                return
            target.confusion = self.rng.randint(2, 5)
            self.emit("status", target.side, f"{target.name} became confused!", status="confusion")
            return
        if ailment not in STATUS_TEXT:
            if always:
                self.emit("fail", user.side, "But nothing happened!")
            return
        if target.status or set(target.species.type_names) & IMMUNE.get(ailment, set()):
            if always:
                self.emit(
                    "fail",
                    target.side,
                    f"It doesn't affect {target.name}…" if not target.status else "But it failed!",
                )
            return
        target.status = ailment
        if ailment == "sleep":
            lo, hi = move.min_turns or 1, move.max_turns or 3
            target.sleep_turns = self.rng.randint(lo, hi) + 1  # +1: the turn it falls asleep
        if ailment == "toxic":
            target.toxic_n = 0
        self.emit("status", target.side, f"{target.name} {STATUS_TEXT[ailment]}", status=ailment)

    def change_stats(self, target: Fighter, changes: tuple[tuple[str, int], ...]) -> None:
        for stat, change in changes:
            if stat not in target.stages:
                continue
            before = target.stages[stat]
            target.stages[stat] = max(-6, min(6, before + change))
            label = STAGE_NAMES[stat]
            if target.stages[stat] == before:
                word = "higher" if change > 0 else "lower"
                self.emit(
                    "stat",
                    target.side,
                    f"{target.name}'s {label} won't go any {word}!",
                    stat=stat,
                    change=0,
                )
                continue
            size = abs(change)
            verb = (
                ("rose" if change > 0 else "fell")
                if size == 1
                else ("sharply rose" if change > 0 else "harshly fell")
                if size == 2
                else ("rose drastically" if change > 0 else "severely fell")
            )
            self.emit(
                "stat", target.side, f"{target.name}'s {label} {verb}!", stat=stat, change=change
            )

    def end_of_turn(self) -> None:
        for f in self.fighters:
            if f.hp <= 0:
                continue
            if f.status == "burn":
                self.hurt(
                    f, max(1, f.max_hp // 16), f"{f.name} was hurt by its burn!", source="burn"
                )
            elif f.status == "poison":
                self.hurt(
                    f, max(1, f.max_hp // 8), f"{f.name} was hurt by poison!", source="poison"
                )
            elif f.status == "toxic":
                f.toxic_n += 1
                self.hurt(
                    f,
                    max(1, f.max_hp * f.toxic_n // 16),
                    f"{f.name} was hurt by poison!",
                    source="poison",
                )
            if f.seeded and f.hp > 0:
                other = self.foe(f)
                amount = min(f.hp, max(1, f.max_hp // 8))
                self.hurt(
                    f, amount, f"{f.name}'s health is sapped by Leech Seed!", source="leech-seed"
                )
                if other.hp > 0:
                    self.heal(other, amount, f"{other.name} absorbed some health.")
            for screen in ("reflect", "light_screen"):
                if getattr(f, screen):
                    setattr(f, screen, getattr(f, screen) - 1)
                    if not getattr(f, screen):
                        self.emit(
                            "screen_end",
                            f.side,
                            f"{f.name}'s {display(screen.replace('_', '-'))} wore off!",
                            screen=screen,
                        )


# --- helpers shared with the AI and move picking ------------------------------------------------


def crit_chance(stage: int) -> float:
    return (1 / 24, 1 / 8, 1 / 2)[stage] if stage < 3 else 1.0


def move_data(move: MoveInfo) -> dict[str, Any]:
    return {
        "move": move.name,
        "move_type": move.type_name,
        "damage_class": move.damage_class,
        "damaging": is_damaging(move),
    }


def charge_text(user: Fighter, move: MoveInfo) -> str:
    return {
        "solar-beam": f"{user.name} took in sunlight!",
        "sky-attack": f"{user.name} became cloaked in a harsh light!",
        "skull-bash": f"{user.name} tucked in its head!",
        "razor-wind": f"{user.name} whipped up a whirlwind!",
        "dig": f"{user.name} burrowed its way underground!",
        "fly": f"{user.name} flew up high!",
    }.get(move.name, f"{user.name} is charging up!")


def expected_damage(user: Fighter, target: Fighter, move: MoveInfo, world: World) -> float:
    """Average damage of one use (no crits, average roll), weighted by accuracy."""
    effectiveness = world.multiplier(move.type_id, target.species.type_ids)
    if effectiveness == 0:
        return 0.0
    if move.name in FIXED_DAMAGE:
        value = float(FIXED_DAMAGE[move.name])
    elif move.name in LEVEL_DAMAGE:
        value = float(user.level)
    elif move.name == "super-fang":
        value = target.hp / 2
    elif move.name == "psywave":
        value = user.level * 0.75
    elif move.category == "ohko":
        value = target.hp * 0.3 if user.level >= target.level else 0.0
    elif move.power or move.name == "low-kick":
        physical = move.damage_class == "physical"
        attack = user.stat("attack" if physical else "special_attack")
        defense = target.stat("defense" if physical else "special_defense")
        value = (2 * user.level / 5 + 2) * (move.power or 50) * attack / defense / 50 + 2
        value *= 0.925 * effectiveness
        if move.type_id in user.species.type_ids:
            value *= 1.5
        if physical and user.status == "burn":
            value *= 0.5
        if move.min_hits and move.max_hits:
            value *= (
                3.0
                if (move.min_hits, move.max_hits) == (2, 5)
                else (move.min_hits + move.max_hits) / 2
            )
    else:
        return 0.0
    accuracy = 1.0 if move.accuracy is None or move.category == "ohko" else move.accuracy / 100
    if move.name in CHARGE_MOVES or move.name in RECHARGE_MOVES:
        value *= 0.55  # takes two turns
    return value * accuracy


SLEEP, PARALYZE = ("sleep",), ("paralysis",)


def status_value(user: Fighter, target: Fighter, move: MoveInfo, world: World) -> float:
    """How useful a status move is right now (0 = pointless)."""
    ailment = "toxic" if move.name == "toxic" else move.ailment
    if move.category == "ailment" and ailment:
        if ailment == "confusion":
            return 0.0 if target.confusion else 0.3
        if target.status or set(target.species.type_names) & IMMUNE.get(ailment, set()):
            return 0.0
        if (
            move.name == "thunder-wave"
            and world.multiplier(move.type_id, target.species.type_ids) == 0
        ):
            return 0.0
        accuracy = 1.0 if move.accuracy is None else move.accuracy / 100
        weight = {
            "sleep": 1.0,
            "paralysis": 0.8,
            "toxic": 0.6,
            "burn": 0.5,
            "poison": 0.4,
            "freeze": 1.0,
        }
        return weight.get(ailment, 0.2) * accuracy
    if move.category == "net-good-stats" and move.target == "user":
        boosts = [user.stages.get(s, 0) for s, c in move.stat_changes if c > 0]
        return 0.5 if boosts and max(boosts) < 2 else 0.0
    if move.category == "net-good-stats":
        return 0.15
    if move.name == "leech-seed":
        return 0.0 if target.seeded or "grass" in target.species.type_names else 0.4
    if move.name in ("reflect", "light-screen"):
        return 0.0 if getattr(user, move.name.replace("-", "_")) else 0.3
    return 0.0


def choose_move(
    user: Fighter,
    target: Fighter,
    usable: list[MoveInfo],
    world: World,
    rng: random.Random,
    turn: int,
) -> MoveInfo:
    if user.ai == "random":
        return rng.choice(usable)
    scored = sorted(
        ((expected_damage(user, target, m, world), m) for m in usable),
        key=lambda x: (x[0], -(x[1].accuracy or 101), x[1].name),
        reverse=True,
    )
    best_damage, best = scored[0]
    if user.ai == "strongest":
        safe = [(d, m) for d, m in scored if m.name not in SELF_KO_MOVES or d >= target.hp]
        return (safe or scored)[0][1] if (safe or scored)[0][0] > 0 else rng.choice(usable)

    # smart: take a sure KO, heal when low, set up a status or a boost early, else hit hardest.
    kos = [m for d, m in scored if d / ((m.accuracy or 100) / 100) * 0.92 >= target.hp]
    if kos:
        return max(kos, key=lambda m: (m.priority, m.accuracy or 101, -len(m.name)))
    healing = [
        m for m in usable if (m.category == "heal" or m.name == "rest") and user.hp < user.max_hp
    ]
    if healing and user.hp < user.max_hp * 0.35:
        return healing[0]
    if user.hp > user.max_hp * 0.5:
        status = sorted(
            ((status_value(user, target, m, world), m) for m in usable if not is_damaging(m)),
            key=lambda x: (x[0], x[1].name),
            reverse=True,
        )
        if status and status[0][0] >= 0.5 and turn <= 3:
            return status[0][1]
    if user.hp < target.hp and best.name in SELF_KO_MOVES and len(scored) > 1:
        return scored[1][1]
    return best if best_damage > 0 else rng.choice(usable)


def auto_moves(user: Fighter, target: Fighter, world: World) -> list[MoveInfo]:
    """A sensible set of four: the hardest-hitting moves of different types against this
    opponent, plus its most useful status move if it has one."""
    # One-hit-KO moves are a 30% gamble: pickable by hand, never chosen automatically.
    pool = [m for m in user.species.learnset if is_supported(m) and m.category != "ohko"]
    damaging = sorted(
        ((expected_damage(user, target, m, world), m) for m in pool if is_damaging(m)),
        key=lambda x: (x[0], x[1].name),
        reverse=True,
    )
    chosen: list[MoveInfo] = []
    types: set[str] = set()
    for value, m in damaging:
        if len(chosen) == 3:
            break
        if value > 0 and m.type_name not in types and m.name not in SELF_KO_MOVES:
            chosen.append(m)
            types.add(m.type_name)
    status = sorted(
        ((status_value(user, target, m, world), m) for m in pool if not is_damaging(m)),
        key=lambda x: (x[0], x[1].name),
        reverse=True,
    )
    if status and status[0][0] > 0:
        chosen.append(status[0][1])
    for value, m in damaging:  # fill up with the next best hits
        if len(chosen) >= 4:
            break
        if m not in chosen and value > 0:
            chosen.append(m)
    if not chosen:
        chosen = pool[:4] or [STRUGGLE]
    return chosen[:4]


def simulate(left: Fighter, right: Fighter, world: World, seed: int) -> BattleResult:
    """One battle. Fighters are copied, so the same setups can be reused across runs."""
    fresh = [
        make_fighter(f.side, f.species, f.level, f.training, f.ai, list(f.moves))
        for f in (left, right)
    ]
    return Battle(fresh[0], fresh[1], world, seed).run()
