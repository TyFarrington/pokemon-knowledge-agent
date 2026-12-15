// Run with `pnpm test` (Node's test runner; Node strips the types).
import assert from "node:assert/strict";
import { test } from "node:test";

import { BUMP_FRAMES, COLLISION_PADDING, SETTLE_EPSILON, collide, rippleStep, type Body } from "./graph-physics.ts";

/** A crowded cluster: rows of nodes packed a few units tighter than they like to be. */
function crowd(rows: number, cols: number, r = 14, squeeze = 3): Body[] {
  const gap = 2 * r + COLLISION_PADDING - squeeze;
  const bodies: Body[] = [];
  for (let i = 0; i < rows; i++)
    for (let j = 0; j < cols; j++)
      bodies.push({ id: `n${i}-${j}`, x: j * gap + (i % 2) * (gap / 2), y: i * gap * 0.87, r });
  return bodies;
}

function worstOverlap(bodies: Body[]): number {
  let worst = 0;
  for (let i = 0; i < bodies.length; i++)
    for (let j = i + 1; j < bodies.length; j++) {
      const [a, b] = [bodies[i], bodies[j]];
      worst = Math.max(worst, a.r + b.r + COLLISION_PADDING - Math.hypot(b.x - a.x, b.y - a.y));
    }
  return worst;
}

test("a bump in a crowded cluster settles instead of rippling forever", () => {
  // The bug: in a packed cluster every push re-armed its neighbours and each push only closed half
  // the gap, so the ripple never ended and the graph kept the main thread busy indefinitely.
  const bodies = crowd(12, 12);
  const bumped = new Map<string, number>();
  const centre = bodies.findIndex((b) => b.id === "n6-6");
  let frames = 0;
  let active = true;
  for (; frames < 2000 && (active || bumped.size > 0); frames++) {
    active = rippleStep(bodies, frames === 0 ? [centre] : [], -1, 0.5, bumped);
  }
  assert.ok(frames < 2000, `still rippling after ${frames} frames`);
});

test("the ripple still plays out: a bump pushes neighbours for a few frames", () => {
  const bodies = crowd(5, 5);
  const before = bodies.map((b) => ({ ...b }));
  const bumped = new Map<string, number>();
  rippleStep(bodies, [12], -1, 0.5, bumped);
  assert.ok(bumped.size > 0, "neighbours were bumped");
  assert.ok([...bumped.values()].every((n) => n === BUMP_FRAMES));
  assert.ok(bodies.some((b, i) => b.x !== before[i].x || b.y !== before[i].y), "something moved");
});

test("collisions separate overlapping nodes to within the settle margin", () => {
  let seed = 7;
  const rand = () => ((seed = (seed * 16807) % 2147483647) / 2147483647);
  const bodies: Body[] = Array.from({ length: 120 }, (_, i) => ({
    id: `b${i}`,
    x: rand() * 600,
    y: rand() * 600,
    r: i % 10 === 0 ? 40 : 8 + rand() * 10, // a few big type hubs among small Pokémon
  }));
  const all = bodies.map((_, i) => i);
  for (let pass = 0; pass < 400 && collide(bodies, all, -1, 1, null); pass++);
  assert.ok(worstOverlap(bodies) <= SETTLE_EPSILON + 1e-9, `overlap left: ${worstOverlap(bodies)}`);
});

test("the pinned node never moves; what it hits takes the whole push", () => {
  const bodies: Body[] = [
    { id: "held", x: 0, y: 0, r: 10 },
    { id: "hit", x: 15, y: 0, r: 10 },
  ];
  const bumped: number[] = [];
  collide(bodies, [0], 0, 1, (i) => bumped.push(i));
  assert.deepEqual([bodies[0].x, bodies[0].y], [0, 0]);
  assert.equal(bodies[1].x, 2 * 10 + COLLISION_PADDING);
  assert.deepEqual(bumped, [1]);
});

test("nodes exactly on top of each other split in a stable direction", () => {
  const bodies: Body[] = [
    { id: "a", x: 5, y: 5, r: 10 },
    { id: "b", x: 5, y: 5, r: 10 },
  ];
  assert.ok(collide(bodies, [0], -1, 1, null));
  assert.ok(bodies[1].x > bodies[0].x, "b goes right of a, by id order");
});

test("an overlap within the settle margin is left alone", () => {
  const min = 2 * 10 + COLLISION_PADDING;
  const bodies: Body[] = [
    { id: "a", x: 0, y: 0, r: 10 },
    { id: "b", x: min - SETTLE_EPSILON / 2, y: 0, r: 10 },
  ];
  assert.equal(collide(bodies, [0], -1, 0.5, null), false);
});
