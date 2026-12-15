/**
 * The knowledge graph's drag physics, on plain numbers so it is cheap per frame and testable
 * without a browser (`pnpm test`). cytoscape-canvas reads node positions into bodies once per
 * frame, runs a step here, and writes back only the bodies that moved.
 *
 * Collisions: anything moving shoves overlapping bodies aside, and bumped bodies keep pushing for
 * a few frames, so impacts ripple and then settle. Two rules make sure they do settle:
 * - an overlap under SETTLE_EPSILON counts as resolved (each push closes part of the gap, so the
 *   gap would otherwise shrink forever without reaching zero, and the loop would never stop);
 * - the caller stops the ripple MAX_SETTLE_MS after the node is let go, whatever is left.
 */

export const COLLISION_PADDING = 10;
export const BUMP_FRAMES = 14;
/** Overlap (model units) small enough to leave alone. Far below a pixel at any zoom we allow. */
export const SETTLE_EPSILON = 0.5;
/** After a node is let go, the ripple stops this long later even if something is still moving. */
export const MAX_SETTLE_MS = 1500;

export type Body = { id: string; x: number; y: number; r: number };

/**
 * Push overlapping bodies apart. Each mover (an index into `bodies`) is checked against the
 * bodies near it. `strength` < 1 resolves an overlap over several frames, which reads as a soft
 * bump. The pinned body (under the cursor, -1 for none) never moves; bodies it hits take the
 * whole push. Moves bodies in place, calls `onBump` with each body that got pushed (so impacts
 * can ripple) and returns whether anything moved.
 */
export function collide(
  bodies: Body[],
  movers: number[],
  pinned: number,
  strength: number,
  onBump: ((index: number) => void) | null,
): boolean {
  if (movers.length === 0 || bodies.length === 0) return false;
  const grid = new Grid(bodies);
  let moved = false;
  for (const ai of movers) {
    const a = bodies[ai];
    if (!a) continue;
    for (const bi of grid.near(a)) {
      if (bi === ai) continue;
      const b = bodies[bi];
      const min = a.r + b.r + COLLISION_PADDING;
      let dx = b.x - a.x;
      let dy = b.y - a.y;
      let dist = Math.hypot(dx, dy);
      if (min - dist <= SETTLE_EPSILON) continue;
      if (dist < 0.01) {
        // Exactly on top of each other: pick a stable direction from the ids.
        dx = a.id < b.id ? 1 : -1;
        dy = 0.5;
        dist = Math.hypot(dx, dy);
      }
      const push = (min - dist) * strength;
      const ux = dx / dist;
      const uy = dy / dist;
      if (bi === pinned) {
        a.x -= ux * push;
        a.y -= uy * push;
      } else if (ai === pinned) {
        b.x += ux * push;
        b.y += uy * push;
        onBump?.(bi);
      } else {
        a.x -= (ux * push) / 2;
        a.y -= (uy * push) / 2;
        b.x += (ux * push) / 2;
        b.y += (uy * push) / 2;
        onBump?.(bi);
      }
      moved = true;
    }
  }
  return moved;
}

/**
 * One frame of the collision ripple: `movers` plus every body still bumped from earlier frames
 * (`bumped`: body id → frames of push left, updated here). Returns whether anything moved; the
 * caller keeps stepping while this is true or `bumped` is not empty.
 */
export function rippleStep(
  bodies: Body[],
  movers: number[],
  pinned: number,
  strength: number,
  bumped: Map<string, number>,
): boolean {
  const index = new Map(bodies.map((b, i) => [b.id, i]));
  const active = new Set(movers);
  for (const [id, framesLeft] of bumped) {
    if (framesLeft <= 0) {
      bumped.delete(id);
      continue;
    }
    bumped.set(id, framesLeft - 1);
    const i = index.get(id);
    if (i !== undefined) active.add(i);
  }
  return collide(bodies, [...active], pinned, strength, (i) => bumped.set(bodies[i].id, BUMP_FRAMES));
}

/**
 * Buckets bodies by position so a mover only checks its neighbours, not all ~550 nodes. A cell is
 * as wide as the largest possible contact distance, so every body that can touch a mover is in
 * the 3×3 cells around it. Built once per step; pushes inside a step move bodies by a few units
 * at most, which the next step's grid picks up.
 */
class Grid {
  private readonly cell: number;
  private readonly cells = new Map<string, number[]>();
  private readonly bodies: Body[];

  constructor(bodies: Body[]) {
    this.bodies = bodies;
    let maxR = 0;
    for (const b of bodies) maxR = Math.max(maxR, b.r);
    this.cell = 2 * maxR + COLLISION_PADDING + 1;
    bodies.forEach((b, i) => {
      const key = this.key(Math.floor(b.x / this.cell), Math.floor(b.y / this.cell));
      const bucket = this.cells.get(key);
      if (bucket) bucket.push(i);
      else this.cells.set(key, [i]);
    });
  }

  private key(cx: number, cy: number): string {
    return `${cx},${cy}`;
  }

  *near(b: Body): Generator<number> {
    const cx = Math.floor(b.x / this.cell);
    const cy = Math.floor(b.y / this.cell);
    for (let dx = -1; dx <= 1; dx++) {
      for (let dy = -1; dy <= 1; dy++) {
        const bucket = this.cells.get(this.key(cx + dx, cy + dy));
        if (bucket) yield* bucket;
      }
    }
  }
}
