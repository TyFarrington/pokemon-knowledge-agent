/**
 * Procedural motion for 3D Pokémon. Only 28 of 188 models ship animations, so every model gets
 * whole-body motion: breathing and a gentle sway while idle, plus one-shot moves (hop, attack,
 * twirl). Works on any model, rigged or not, and layers on top of built-in skeletal animations.
 *
 * Applied as: `yaw` through <model-viewer>'s turntable (a real 3D turn), and roll/pitch/scale/lift
 * as a CSS transform anchored at the feet. Not via its `orientation`/`scale` properties: in
 * model-viewer 4.3 those throw in an AR-only hook outside AR and then skip the redraw.
 */

export type Move = "hop" | "attack" | "twirl" | "hit" | "faint";

export interface Pose {
  roll: number; // degrees, CSS rotate
  pitch: number; // degrees; rendered as a small forward/back shift (CSS can't tilt in depth)
  yaw: number; // degrees, a real 3D turn
  scaleX: number; // also used for z
  scaleY: number;
  lift: number; // px, applied as a CSS translate on the viewer
  shiftX: number; // px toward the opponent (battle only; the Pokédex has no direction)
}

export const MOVE_MS: Record<Move, number> = { hop: 720, attack: 900, twirl: 950, hit: 520, faint: 1000 };

const TAU = Math.PI * 2;
const easeOut = (t: number) => 1 - (1 - t) ** 3;
const easeInOut = (t: number) => (t < 0.5 ? 4 * t ** 3 : 1 - (-2 * t + 2) ** 3 / 2);
/** Piecewise-linear keyframes: [[time 0..1, value], …]. */
const keys = (t: number, frames: [number, number][]) => {
  for (let i = 1; i < frames.length; i++) {
    const [t1, v1] = frames[i];
    const [t0, v0] = frames[i - 1];
    if (t <= t1) return v0 + (v1 - v0) * easeInOut((t - t0) / (t1 - t0 || 1));
  }
  return frames[frames.length - 1][1];
};

/** Idle: slow breathing (squash and stretch) and a gentle sway. `seconds` since mount. */
export function idlePose(seconds: number): Pose {
  const breath = Math.sin((TAU * seconds) / 3.2);
  return {
    roll: 1.6 * Math.sin((TAU * seconds) / 5.1),
    pitch: 1.2 * Math.sin((TAU * seconds) / 3.2 + 1),
    yaw: 5 * Math.sin((TAU * seconds) / 7.3),
    scaleX: 1 - 0.012 * breath,
    scaleY: 1 + 0.024 * breath,
    lift: 0,
    shiftX: 0,
  };
}

/** A one-shot move at progress `t` (0..1), as offsets added to the base pose (scales are deltas). */
export function movePose(move: Move, t: number): Pose {
  if (move === "hop") {
    return {
      roll: 0,
      pitch: keys(t, [[0, 0], [0.2, 6], [0.5, -4], [0.8, 3], [1, 0]]),
      yaw: 0,
      scaleX: keys(t, [[0, 0], [0.18, 0.09], [0.4, -0.05], [0.78, 0.07], [1, 0]]),
      scaleY: keys(t, [[0, 0], [0.18, -0.13], [0.4, 0.1], [0.78, -0.09], [1, 0]]),
      lift: keys(t, [[0, 0], [0.2, 0], [0.5, 46], [0.78, 0], [1, 0]]),
      shiftX: 0,
    };
  }
  if (move === "attack") {
    // Wind up (lean back, crouch), lunge at the camera (lean in, grow), recover.
    return {
      roll: keys(t, [[0, 0], [0.3, -3], [0.5, 4], [1, 0]]),
      pitch: keys(t, [[0, 0], [0.3, -14], [0.48, 18], [0.7, 6], [1, 0]]),
      yaw: 0,
      scaleX: keys(t, [[0, 0], [0.3, 0.05], [0.48, 0.16], [0.7, 0.04], [1, 0]]),
      scaleY: keys(t, [[0, 0], [0.3, -0.08], [0.48, 0.14], [0.7, 0.03], [1, 0]]),
      lift: keys(t, [[0, 0], [0.48, 10], [1, 0]]),
      shiftX: keys(t, [[0, 0], [0.3, -14], [0.48, 72], [0.7, 24], [1, 0]]),
    };
  }
  if (move === "hit") {
    // Knocked back, a wobble, then settle.
    return {
      roll: keys(t, [[0, 0], [0.15, -7], [0.4, 4], [1, 0]]),
      pitch: keys(t, [[0, 0], [0.15, -6], [1, 0]]),
      yaw: 0,
      scaleX: keys(t, [[0, 0], [0.15, -0.05], [1, 0]]),
      scaleY: keys(t, [[0, 0], [0.15, -0.07], [1, 0]]),
      lift: 0,
      shiftX: keys(t, [[0, 0], [0.15, -26], [0.45, 6], [1, 0]]),
    };
  }
  if (move === "faint") {
    // Sway, then sink and squash down (the caller fades it out and keeps it down).
    return {
      roll: keys(t, [[0, 0], [0.25, 6], [0.5, -4], [1, -10]]),
      pitch: 0,
      yaw: 0,
      scaleX: keys(t, [[0, 0], [0.5, 0.04], [1, 0.12]]),
      scaleY: keys(t, [[0, 0], [0.5, -0.08], [1, -0.55]]),
      lift: keys(t, [[0, 0], [0.5, 4], [1, -40]]),
      shiftX: 0,
    };
  }
  // twirl: a happy full turn with a small hop
  return {
    roll: 0,
    pitch: 0,
    yaw: 360 * easeOut(t),
    scaleX: keys(t, [[0, 0], [0.15, 0.05], [0.5, -0.03], [1, 0]]),
    scaleY: keys(t, [[0, 0], [0.15, -0.08], [0.5, 0.06], [1, 0]]),
    lift: keys(t, [[0, 0], [0.5, 22], [1, 0]]),
    shiftX: 0,
  };
}

/** Base pose plus a move's offsets (move scales are deltas around 0, not factors). */
export const addPose = (base: Pose, offset: Pose): Pose => ({
  roll: base.roll + offset.roll,
  pitch: base.pitch + offset.pitch,
  yaw: base.yaw + offset.yaw,
  scaleX: base.scaleX + offset.scaleX,
  scaleY: base.scaleY + offset.scaleY,
  lift: base.lift + offset.lift,
  shiftX: base.shiftX + offset.shiftX,
});

export const REST: Pose = { roll: 0, pitch: 0, yaw: 0, scaleX: 1, scaleY: 1, lift: 0, shiftX: 0 };
