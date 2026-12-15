import { TYPE_COLORS, typeIconUrl } from "@/lib/pokemon-style";

/**
 * A Pokémon type's symbol (flame, droplet, leaf…) as a round badge in the type's color.
 * Decorative by default: callers show the type's name next to it.
 */
export function TypeIcon({
  type,
  size = 16,
  className = "",
  label,
}: {
  type: string | undefined;
  size?: number;
  className?: string;
  /** Accessible name, for when the icon appears without visible text. */
  label?: string;
}) {
  if (!type || !(type in TYPE_COLORS)) {
    return <span aria-hidden className={`inline-block shrink-0 ${className}`} style={{ width: size, height: size }} />;
  }
  return (
    // eslint-disable-next-line @next/next/no-img-element -- tiny vendored SVG, no optimization needed
    <img
      src={typeIconUrl(type)}
      alt={label ?? ""}
      aria-hidden={label ? undefined : true}
      width={size}
      height={size}
      draggable={false}
      className={`inline-block shrink-0 rounded-full ${className}`}
      style={{ width: size, height: size }}
    />
  );
}
