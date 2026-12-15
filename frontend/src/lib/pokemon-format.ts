/** Formatting shared by the knowledge graph's details panel and the Pokédex. */

import { titleCase } from "@/lib/pokemon-style";

/** "level 16", "Thunder Stone", "trade holding Metal Coat", "knows a Fairy move"… */
export function evolutionMethod(e: { trigger: string | null; min_level: number | null; item: string | null }) {
  if (e.min_level) return `level ${e.min_level}`;
  const knows = e.trigger?.match(/^knows-(.+)-move$/);
  if (knows) return `knows a ${titleCase(knows[1])} move`;
  if (e.trigger === "trade") return e.item ? `trade holding ${titleCase(e.item)}` : "trade";
  if (e.item) return titleCase(e.item);
  if (e.trigger === "friendship") return "high friendship";
  if (e.trigger === "special-location") return "level up at a special place";
  return e.trigger ? titleCase(e.trigger).toLowerCase() : "special condition";
}

/** ("near-identical spread", "stronger by 40 base stat total") -> "Near-identical · stronger by 40". */
export function similarNote(shape: string, power: string): string {
  const kind = shape.replace(/ spread$/, "");
  return `${kind[0].toUpperCase()}${kind.slice(1)} · ${power.replace(/ base stat total$/, "")}`;
}

/** "mega-drain" -> "Mega Drain". No move means no Gen 1 learnset: name the type it was judged by. */
export function moveLabel(move: string | null, type: string | null): string {
  if (move) return titleCase(move);
  return type ? `${titleCase(type)}-type` : "Own type";
}

export function formatMultiplier(m: number): string {
  if (m === 0) return "0×";
  if (m === 0.25) return "¼×";
  if (m === 0.5) return "½×";
  return `${m}×`;
}

export const dexNumber = (id: number) => `#${String(id).padStart(3, "0")}`;

/** Edit distance, for "did you mean" on misspelled names (pichachu -> pikachu). */
export function editDistance(a: string, b: string): number {
  const row = Array.from({ length: b.length + 1 }, (_, i) => i);
  for (let i = 1; i <= a.length; i++) {
    let diagonal = row[0];
    row[0] = i;
    for (let j = 1; j <= b.length; j++) {
      const above = row[j];
      row[j] = Math.min(row[j] + 1, row[j - 1] + 1, diagonal + (a[i - 1] === b[j - 1] ? 0 : 1));
      diagonal = above;
    }
  }
  return row[b.length];
}

/** Normalise a typed name like the backend does: "Mr. Mime" -> "mr-mime". */
export const nameSlug = (text: string) =>
  text.trim().toLowerCase().replace(/[.']/g, "").split(/\s+/).filter(Boolean).join("-");
