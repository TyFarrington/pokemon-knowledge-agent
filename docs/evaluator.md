# The answer evaluator (experimental)

Pokébot can check the facts in its own answers against its Pokédex database. This is an
**experimental, optional** feature: it's **off by default**, and you turn it on in
**Models & evals**. The app works fully without it.

It runs on your computer. It doesn't use an AI judge, it makes no paid calls, and nothing leaves
your machine.

## What it does

After an answer, the evaluator:

1. **Finds factual claims** in the answer, in sentences, bullet lists (including numbered ones),
   tables and headings. For example: "Gengar is Ghost/Poison", "Jolteon's Speed is 130".
2. **Checks each claim** against the database and marks it:
   - **supported:** the database agrees;
   - **contradicted:** the database disagrees;
   - **unknown:** it can't check this claim. It never guesses.
3. **Checks grounding:** whether the model actually looked the fact up with a tool in that
   answer, rather than recalling it.

### What it can check

- types;
- base stats and stat comparisons ("faster than", "highest Speed of any Electric type");
- abilities;
- evolutions and how they happen;
- type matchups (weaknesses, resistances, immunities) and the type chart;
- learnsets and how a move is learned, including moves listed under a Pokémon ("Recommended
  moves for Hitmonlee: 1. High Jump Kick ...");
- a move's type, category, power, accuracy, and whether it can make the target flinch;
- habitat, colour, egg groups and legendary status;
- one claim per Pokémon when several share a line ("Onix/Steelix - Rock/Ground types").

### What it doesn't check (always "unknown")

- strategy and role advice ("a physical wall", "an HP tank", "good coverage");
- explanations of game mechanics (who moves first, damage reasoning);
- loose effect wording, such as "high recoil";
- moves and Pokémon outside the database. Moves from later generations aren't in it.

## How to read the scores

- **CAI-v1 (0–100)** rewards answers that are both checked and correct. Unchecked claims pull it
  down. It's **not** a probability that an answer is correct.
- **Correctness** covers only the claims that could be checked. 100% means "every checked claim
  was right", not "the answer was right".
- **Coverage** is the share of claims that could be checked. When it's below half, the panel shows
  **Low coverage**, and the other numbers describe only a small part of the answer.
- Every metric has an info button with its exact formula.

## How well it works (and what isn't proven)

On development examples, version `claims-v3`:

| Measure | Result |
|---|---|
| Claims it could check, in 18 real model answers | 59 of 169 (about 35%) |
| Known false sentences in those answers it caught | 3 of 9 |
| True claims it wrongly called false | 0 |
| Planted false facts in four formats | 720 of 720 caught, 0 false alarms |
| Perturbation suite (swapped stats, wrong types, invented moves) | 410 of 410 caught, 0 false alarms |

**Limits of these numbers:**

- **They're development numbers.** The 18 real answers were also used to improve the evaluator,
  and their labels were made by an AI, not a person.
- **The planted and perturbed facts** use formats the evaluator was built for.
- **Most of an answer is still unchecked:** about two-thirds of claims, in typical answers.

**Not yet established:** how accurate it is on new, real-world answers. A human-labelled
validation study is prepared but not yet done; see
[realworld-validation-plan.md](benchmarks/realworld-validation-plan.md). Until it reports,
treat the evaluator's numbers as a careful, partial fact-check, not a measure of answer quality.

## Privacy and storage

- **Never stored:** answer text, claim text, your questions, tool output or keys. The evaluator
  keeps counts, verdicts and each claim's position in the saved answer. Claim text in the
  inspector is cut from your saved chat, and only while that message is unchanged.
- **Retention:** per-answer details are kept for 90 days, and anonymised daily totals are kept.
  The evaluator's storage is capped at 250 MB; at the cap, the oldest details go first.
- **Deleting:** you can delete the evaluator's details or its whole history from the panel.

## For developers

- **Design:** [ADR-003](architecture/adr-003-local-evaluator.md).
- **Benchmarks:** [evaluator-validation.md](benchmarks/evaluator-validation.md).
- **Regression gate**, run before any evaluator change: `uv run python -m evals.realworld.regress`.
- **The frozen validation study** uses `claims-v2` (`backend/evals/realworld/freeze.json`). Score
  it only at the commit it was frozen with; on later code, `freeze --check` refuses.
