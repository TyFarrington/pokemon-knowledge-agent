/**
 * Orientation corrections for 3D models whose files don't face the camera, found by rendering
 * every model front-on (see). Applied as <model-viewer>'s `orientation` ("roll pitch yaw")
 * once, before the model loads: model-viewer folds it in before framing, and never changing it
 * afterwards sidesteps its AR-hook bug. Keyed by model path, since shiny files are separate rips
 * with their own axes.
 */
const ORIENTATION: Record<string, string> = {
  "regular/25": "0deg -90deg 0deg", // Pikachu: rests mid-leap, belly down
  "shiny/25": "0deg -90deg 0deg", // shiny Pikachu: same belly-down rest pose
  "shiny/95": "0deg -90deg 0deg", // shiny Onix: an unposed straight line lying toward the camera
  "shiny/208": "0deg -60deg 0deg", // shiny Steelix: lying diagonally
  "shiny/182": "0deg -90deg -90deg", // shiny Bellossom: tipped over, facing sideways
};

/**
 * Models whose only built-in animation isn't an idle, though its name looks generic
 * ("Armature|ArmatureAction"): looping it would carry the Pokémon off, so hold its first frame,
 * which faces front. Found by sampling every generic animation across its loop.
 */
const HOLD_FIRST_FRAME = new Set([
  "regular/133", // Eevee: a jump that leaves the frame
  "regular/136", // Flareon: turns all the way around
  "regular/197", // Umbreon: turns its back
]);

/** "regular/25" for a 3D API file (".../models/opt/regular/25.glb"). */
const key = (url: string | null | undefined) => url?.match(/\/models\/opt\/(.+)\.glb$/)?.[1];

/** The same key for a copy our API serves with an idle baked in ("/media/models/182-shiny.glb?v=…"):
 * it's the same rip, so it needs the same orientation fix. */
const servedKey = (url: string | null | undefined) => {
  const m = url?.match(/\/media\/models\/(\d+)(-shiny)?\.glb(\?|$)/);
  return m ? `${m[2] ? "shiny" : "regular"}/${m[1]}` : undefined;
};

/** True when the model should show its animation's first frame instead of looping it. Only the
 * 3D API's own files: served copies carry a real idle (the trick clip is renamed "Trick"). */
export function holdsFirstFrame(url: string | null | undefined): boolean {
  const k = key(url);
  return k ? HOLD_FIRST_FRAME.has(k) : false;
}

/** Served copies that already stand upright (Pikachu's rig with the Thunderbolt clip): the rip's
 * fix would tip them over onto their belly. */
const SERVED_UPRIGHT = new Set(["regular/25", "shiny/25"]);

/** The orientation fix for a model URL (".../models/opt/regular/25.glb"), if it needs one. */
export function modelOrientation(url: string | null | undefined): string | undefined {
  const raw = key(url);
  if (raw) return ORIENTATION[raw];
  const served = servedKey(url);
  return served && !SERVED_UPRIGHT.has(served) ? ORIENTATION[served] : undefined;
}

/**
 * model-viewer caches every load by URL for the whole page session, failures included (a failed
 * load is cached as an empty model and never refetched). Retries therefore need a different URL.
 */
export function withAttempt(url: string, attempt: number): string {
  if (attempt === 0) return url;
  return `${url}${url.includes("?") ? "&" : "?"}retry=${attempt}`;
}

/** True when model-viewer "loaded" its cached empty stand-in for a failed download. */
export const loadedEmpty = (el: { model?: { materials: unknown[] } }) => (el.model?.materials.length ?? 0) === 0;

export const MAX_RETRIES = 2;
