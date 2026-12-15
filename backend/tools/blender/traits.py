"""What each re-rigged model is, so the right builder and fixes apply (see the 3d-model-rigging
skill). Body plan picks the skeleton builder; features add or adjust parts of it.

Body plans: "biped" (upright: arms, legs, optional tail), "quad" (four legs, neck, head, tail),
"chain" (long bodies: fish, seahorses, Steelix: a spine chain along the body's long axis),
"clam" (Shellder: an upper shell hinged at the back and a tongue chain),
"hopper" (a round body on two short legs, optional tail: Poliwag, Tangela),
"crab" (claws on arms rising from the body, sprawled legs: Krabby, Kingler),
"bat" (wings off a narrow body: Golbat, Crobat),
"plesio" (a long neck rising from a shelled body, four flippers: Lapras).
Features:
  tail        has a tail: a 3-bone chain is placed from the vertices behind the body
  big_head    the head is most of the body (Cleffa, Hitmontop): neck searched just above the arms
  pendulum    Hypno: the rip leaves its pendulum below its feet; it moves into the right hand
  vine_arms   long, floppy vine arms (Tangrowth): 7-bone chains instead of arm/forearm/hand
  jaw         a lower jaw bone hinging the bottom of the body open (Golbat)
  four_wings  a second, lower pair of wings (Crobat)
  shoulder_pads  round pads at the shoulders (Magmar): the joint sits in the pad, the pad stays put
  merge_seams the rip is cut into panels along seams: weld into one surface, smooth shading
  weld_close  near-touching separate pieces share weights too (Lapras' panels: no hairlines)
  rigid_head  a big head is one solid piece (Slowking): the neck's weights go to the head
  rigid_body  the body (and a shell on it) is one solid piece: only neck, limbs, tail bend
  feet_only   short feet under a round body (Tangela): leg bones move only the feet
  long        a very long body (Steelix): more chain segments
  three_tails three tails from one root (Tauros): one chain each, split by fan direction
  mane        a mane along the neck (Ponyta's flames): a hair chain from the neck top to its tip
  puffy       round, swollen body that skinning pinches (Smoochum's face): keep joints out of it
  tongue      a long tongue held straight out of the mouth (Politoed): a TongueA1..8 chain off the
              head, and the tongue's vertices move only with it

Only facts about the Pokémon go here, never fixes for one bad result.
"""

BODY_PLAN: dict[int, str] = {
    **dict.fromkeys(
        (
            143,
            35,
            106,
            124,
            186,
            238,
            239,
            242,
            439,
            463,
            465,
            96,
            97,
            108,
            113,
            125,
            126,
            141,
            173,
            199,
            237,
            240,
            464,
            467,
            863,
            866,
        ),
        "biped",
    ),
    **dict.fromkeys((77, 111, 128), "quad"),  # Ponyta, Rhyhorn, Tauros
    # Goldeen, Seaking, Horsea, Seadra, Kingdra, Steelix: one chain along the body
    **dict.fromkeys((118, 119, 116, 117, 230, 208), "chain"),
    90: "clam",  # Shellder: hinged upper shell, tongue chain
    **dict.fromkeys((98, 99), "crab"),
    **dict.fromkeys((42, 169), "bat"),
    131: "plesio",  # Lapras: long neck, flippers, shell  # Golbat, Crobat: wings off a narrow body  # Krabby, Kingler: claws on arms, sprawled legs
    **dict.fromkeys((60, 114), "hopper"),  # Poliwag, Tangela: round body on two short legs
}

FEATURES: dict[int, set[str]] = {
    108: {"tail"},
    125: {"tail"},
    126: {"tail", "shoulder_pads"},
    141: {"tail"},
    239: {"tail"},
    240: {"tail"},
    464: {"tail"},
    467: {"tail"},
    77: {"tail", "mane"},
    111: {"tail"},
    128: {"tail", "three_tails"},
    60: {"tail"},
    97: {"pendulum"},
    465: {"vine_arms"},  # Tangrowth
    208: {"long"},  # Steelix: more segments
    114: {"feet_only"},
    42: {"jaw"},  # Golbat: its huge mouth opens and closes
    169: {"four_wings"},
    131: {"rigid_body", "merge_seams"},
    199: {
        "tail",
        "rigid_head",
    },  # Slowking: its big crowned head doesn't flex  # Lapras: body and shell don't flex  # Crobat  # Tangela: only the feet move, at the ankle
    173: {"big_head"},
    237: {"big_head"},
    439: {"big_head"},
    186: {"tongue"},  # Politoed
    238: {"puffy"},
    242: {"puffy"},
    113: {"puffy"},
    143: {"puffy"},
    35: {"tail", "puffy"},
}


# Approved by the user after review: rerig.py won't touch these without --force. Snorlax's rig
# is hand-built (hand_rigs/143_snorlax.py), not from the generic builder.
LOCKED: dict[int, str] = {
    143: "hand_rigs/143_snorlax.py",
    106: "generic biped",
    439: "generic biped (big_head)",
    # Approved 2026-10-10 (reviewed, no notes):
    **dict.fromkeys(
        (
            35,
            96,
            97,
            108,
            113,
            124,
            125,
            141,
            173,
            186,
            199,
            237,
            238,
            239,
            240,
            242,
            463,
            464,
            465,
            467,
        ),
        "generic biped",
    ),
    **dict.fromkeys((111, 128), "quad"),
    **dict.fromkeys((116, 117, 118, 119, 208, 230), "chain"),
    102: "split.py 102 6",
    60: "hopper",
}


# Hand-placed skeletons for generated models (fractions of the model's bounds: x, depth,
# height; L is the model's left = +x). Read off front views in Blender.
MANUAL: dict[int, dict] = {
    863: {
        "bones": {  # Perrserker: dagger in its right hand (-x), left fist down
            "Waist": (None, [0.5, 0.5, 0.12], [0.5, 0.5, 0.3]),
            "Spine1": ("Waist", [0.5, 0.5, 0.3], [0.5, 0.5, 0.55]),
            "Neck": ("Spine1", [0.5, 0.5, 0.55], [0.5, 0.5, 0.62]),
            "Head": ("Neck", [0.5, 0.5, 0.62], [0.5, 0.5, 0.95]),
            "LArm": ("Spine1", [0.74, 0.5, 0.45], [0.88, 0.5, 0.4]),
            "LForearm": ("LArm", [0.88, 0.5, 0.4], [0.93, 0.5, 0.3]),
            "LHand": ("LForearm", [0.93, 0.5, 0.3], [0.94, 0.5, 0.22]),
            "RArm": ("Spine1", [0.32, 0.5, 0.45], [0.23, 0.5, 0.46]),
            "RForearm": ("RArm", [0.23, 0.5, 0.46], [0.2, 0.5, 0.52]),
            "RHand": ("RForearm", [0.2, 0.5, 0.52], [0.12, 0.5, 0.65]),
            "LThigh": ("Waist", [0.69, 0.5, 0.22], [0.7, 0.5, 0.1]),
            "LLeg": ("LThigh", [0.7, 0.5, 0.1], [0.72, 0.5, 0.04]),
            "LFoot": ("LLeg", [0.72, 0.5, 0.04], [0.73, 0.3, 0.01]),
            "RThigh": ("Waist", [0.42, 0.5, 0.22], [0.4, 0.5, 0.1]),
            "RLeg": ("RThigh", [0.4, 0.5, 0.1], [0.38, 0.5, 0.04]),
            "RFoot": ("RLeg", [0.38, 0.5, 0.04], [0.37, 0.3, 0.01]),
            # The long spiky tail, straight out behind it (only visible from the side).
            "Tail1": ("Waist", [0.55, 0.56, 0.25], [0.49, 0.7, 0.37]),
            "Tail2": ("Tail1", [0.49, 0.7, 0.37], [0.52, 0.81, 0.35]),
            "Tail3": ("Tail2", [0.52, 0.81, 0.35], [0.53, 0.9, 0.35]),
            "Tail4": ("Tail3", [0.53, 0.9, 0.35], [0.5, 1.0, 0.35]),
        },
        # Solid parts (applied in order): head with horns and beard top; the dagger arm from the
        # shoulder to the dagger's tip.
        "rigid_boxes": [
            ("Head", [0.0, 0.0, 0.62], [1.0, 1.0, 1.0]),  # head and both horns
            ("RArm", [0.0, 0.0, 0.3], [0.33, 0.45, 0.62]),  # dagger arm
            ("RArm", [0.0, 0.0, 0.5], [0.19, 0.45, 1.0]),
        ],  # dagger blade (outside the horn)
        # The white beard (front, sides and underneath) and the pink mouth ride with the head
        # as one solid piece, so neither smears into the other.
        "rigid_boxes_late": [
            ("Head", [0.34, 0.0, 0.36], [0.72, 0.75, 0.62])
        ],  # lower face between the arms
        "colour_rigid": [
            ("Head", [0.22, 0.0, 0.26], [0.92, 0.75, 0.62], "white"),
            ("Head", [0.3, 0.0, 0.35], [0.85, 0.5, 0.62], "pink"),
        ],
        # Bones that may not move vertices in a region: the tail only moves what is behind
        # the body (it tore the belly open).
        "strip_boxes": [("Tail", [0.0, 0.0, 0.0], [1.0, 0.6, 1.0])],
        "fill_holes": True,
    },
    866: {
        "bones": {  # Mr. Rime: right glove raised (-x), cane in its left hand (+x)
            "Waist": (None, [0.5, 0.5, 0.1], [0.5, 0.5, 0.3]),
            "Spine1": ("Waist", [0.5, 0.5, 0.3], [0.5, 0.5, 0.48]),
            "Neck": ("Spine1", [0.5, 0.5, 0.48], [0.5, 0.5, 0.55]),
            "Head": ("Neck", [0.5, 0.5, 0.55], [0.5, 0.5, 0.9]),
            "RArm": ("Spine1", [0.4, 0.5, 0.48], [0.27, 0.5, 0.55]),
            "RForearm": ("RArm", [0.27, 0.5, 0.55], [0.16, 0.5, 0.6]),
            "RHand": ("RForearm", [0.16, 0.5, 0.6], [0.08, 0.5, 0.62]),
            "LArm": ("Spine1", [0.62, 0.5, 0.48], [0.76, 0.5, 0.46]),
            "LForearm": ("LArm", [0.76, 0.5, 0.46], [0.86, 0.5, 0.45]),
            "LHand": ("LForearm", [0.86, 0.5, 0.45], [0.95, 0.5, 0.45]),
            "RThigh": ("Waist", [0.4, 0.5, 0.18], [0.37, 0.5, 0.1]),
            "RLeg": ("RThigh", [0.37, 0.5, 0.1], [0.32, 0.5, 0.05]),
            "RFoot": ("RLeg", [0.32, 0.5, 0.05], [0.28, 0.3, 0.01]),
            "LThigh": ("Waist", [0.59, 0.5, 0.18], [0.63, 0.5, 0.1]),
            "LLeg": ("LThigh", [0.63, 0.5, 0.1], [0.66, 0.5, 0.05]),
            "LFoot": ("LLeg", [0.66, 0.5, 0.05], [0.68, 0.3, 0.01]),
            # Hair: the big strand sweeping back and up off the hat's right side, and the
            # smaller one hanging off its left side. Whippy chains.
            "RHairA1": ("Head", [0.32, 0.55, 0.74], [0.28, 0.66, 0.81]),
            "RHairA2": ("RHairA1", [0.28, 0.66, 0.81], [0.2, 0.75, 0.88]),
            "RHairA3": ("RHairA2", [0.2, 0.75, 0.88], [0.15, 0.85, 0.97]),
            "LHairA1": ("Head", [0.68, 0.5, 0.8], [0.82, 0.5, 0.75]),
            "LHairA2": ("LHairA1", [0.82, 0.5, 0.75], [0.92, 0.5, 0.62]),
        },
        "rigid_boxes": [("LHand", [0.8, 0.0, 0.0], [1.0, 1.0, 0.43])],
    },  # the cane below the hand
}


def for_blender(ids: list[int]) -> dict:
    """The tables the Blender script reads, for these ids."""
    return {
        "ids": ids,
        "plan": {str(i): BODY_PLAN.get(i, "biped") for i in ids},
        "features": {str(i): sorted(FEATURES.get(i, set())) for i in ids},
        "manual": {str(i): MANUAL[i] for i in ids if i in MANUAL},
    }
