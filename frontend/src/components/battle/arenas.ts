/**
 * Where a battle takes place: Pokémon Showdown's battle backgrounds, matched to the
 * Kanto location they fit best. Cosmetic only: a location never changes the battle math.
 * Source: play.pokemonshowdown.com/fx (see the README's media sources).
 */

const SHOWDOWN = "https://play.pokemonshowdown.com/fx";

export interface Arena {
  id: string;
  name: string;
  subtitle: string;
  type: string | null; // for the picker swatch
  image: string | null; // null: the built-in Holo stage
}

export const ARENAS: Arena[] = [
  { id: "holo", name: "Holo Arena", subtitle: "Default", type: null, image: null },
  { id: "pewter", name: "Pewter Gym", subtitle: "Rock", type: "rock", image: `${SHOWDOWN}/bg-mountain.png` },
  { id: "cerulean", name: "Cerulean Gym", subtitle: "Water", type: "water", image: `${SHOWDOWN}/bg-beach.png` },
  { id: "vermilion", name: "Vermilion Gym", subtitle: "Electric", type: "electric", image: `${SHOWDOWN}/bg-thunderplains.png` },
  { id: "celadon", name: "Celadon Gym", subtitle: "Grass", type: "grass", image: `${SHOWDOWN}/bg-forest.png` },
  { id: "fuchsia", name: "Fuchsia Gym", subtitle: "Poison", type: "poison", image: `${SHOWDOWN}/bg-meadow.png` },
  { id: "saffron", name: "Saffron Gym", subtitle: "Psychic", type: "psychic", image: `${SHOWDOWN}/bg-city.png` },
  { id: "cinnabar", name: "Cinnabar Gym", subtitle: "Fire", type: "fire", image: `${SHOWDOWN}/bg-volcanocave.png` },
  { id: "viridian", name: "Viridian Gym", subtitle: "Ground", type: "ground", image: `${SHOWDOWN}/bg-earthycave.png` },
  { id: "seafoam", name: "Seafoam Islands", subtitle: "Ice cave", type: "ice", image: `${SHOWDOWN}/bg-icecave.png` },
  { id: "route", name: "Route 1", subtitle: "Path", type: null, image: `${SHOWDOWN}/bg-route.png` },
  { id: "river", name: "River", subtitle: "Riverbank", type: null, image: `${SHOWDOWN}/bg-river.png` },
  { id: "desert", name: "Desert", subtitle: "Dunes", type: null, image: `${SHOWDOWN}/bg-desert.png` },
];

export const arenaById = (id: string | null | undefined) => ARENAS.find((a) => a.id === id) ?? ARENAS[0];
