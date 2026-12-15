import { TypeIcon } from "@/components/type-icon";
import type { GraphNode } from "@/lib/api";
import { NODE_META, spriteUrl, typeColor } from "@/lib/pokemon-style";
import { TraitIcon, isTrait } from "@/lib/trait-icons";

/** Small visual stand-in for an entity: the sprite for Pokémon, the type symbol for types and
 * moves, a picture for egg groups, habitats and body shapes, a glowing dot otherwise. */
export function EntityGlyph({ node, size = 28 }: { node: GraphNode; size?: number }) {
  if (node.kind === "pokemon" && node.data.dex_id) {
    return (
      // eslint-disable-next-line @next/next/no-img-element -- 96px pixel sprite from PokéAPI
      <img
        src={spriteUrl(node.data.dex_id)}
        alt=""
        width={size}
        height={size}
        loading="lazy"
        className="pixelated shrink-0 rounded-full bg-white/5"
        style={{
          width: size,
          height: size,
          boxShadow: `0 0 0 1.5px ${typeColor(node.data.types?.[0])}`,
        }}
      />
    );
  }
  if (node.kind === "type" || node.kind === "move") {
    const type = node.kind === "type" ? node.id.slice("type:".length) : node.data.type;
    return (
      <span aria-hidden className="grid shrink-0 place-items-center" style={{ width: size, height: size }}>
        <TypeIcon type={type} size={Math.round(size * (node.kind === "type" ? 0.8 : 0.6))} />
      </span>
    );
  }
  const color = NODE_META[node.kind].color;
  if (isTrait(node.kind)) {
    return (
      <span
        aria-hidden
        className="grid shrink-0 place-items-center rounded-full"
        style={{ width: size, height: size, backgroundColor: color }}
      >
        <TraitIcon kind={node.kind} id={node.id.slice(node.kind.length + 1)} size={Math.round(size * 0.55)} />
      </span>
    );
  }
  return (
    <span aria-hidden className="grid shrink-0 place-items-center" style={{ width: size, height: size }}>
      <span
        className="h-2.5 w-2.5 rounded-full"
        style={{ backgroundColor: color, boxShadow: `0 0 8px ${color}` }}
      />
    </span>
  );
}
