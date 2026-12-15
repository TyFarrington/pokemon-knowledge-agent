# Notice

Pokébot is an unofficial, non-commercial fan project. It has no affiliation with, and is not
endorsed by, Nintendo, Game Freak, Creatures Inc. or The Pokémon Company.

## What the MIT license covers

The [MIT license](LICENSE) covers the source code written for this project. It does not cover
Pokémon names, sprites, cries, 3D models or game data. These belong to their respective owners,
and nothing in this repository grants any right to them.

## Asset folders

These folders hold Pokémon-related models and are not covered by the MIT license:

- `backend/assets/models/`: 3D models.
- `backend/assets/rigged/`: rigged and animated versions of 3D models.
- `desktop/assets/`: the app icon (`pokebot.ico`, `pokebot.icns`) and `installing.gif`, which show a Poké Ball design.

Sprites and cries are not stored here. The app loads them at run time from the sources named in the
[README](README.md#license--notices), and the database stores only their URLs. Pokémon facts in
`reference.db` come from PokéAPI and are built locally by `python -m app.ingest`.

## Takedown

If you own rights to something here and want it removed, open an issue in this repository and it
will be taken down.

## Third-party components

- **Embedding model:** `BAAI/bge-small-en-v1.5`, run through `fastembed` using the
  `Qdrant/bge-small-en-v1.5-onnx-Q` ONNX build (see `backend/app/semantic/embedding.py`). It is
  downloaded by the index rebuild (bundled in desktop builds) and not stored in this repository. See the model's page on Hugging Face for
  its license.
- **Fonts:** Figtree and Chakra Petch, loaded through `next/font/google` (see
  `frontend/src/app/layout.tsx`). See the upstream projects' terms.
- **Type icons:** `frontend/public/type-icons/`, MIT license, Copyright (c) 2022 James Watkins. The
  license text is in [`frontend/public/type-icons/LICENSE`](frontend/public/type-icons/LICENSE).
- **Draco decoder:** the vendored decoder in `frontend/public/draco/` is Google's Draco, under the
  Apache License 2.0 (see `frontend/public/draco/README.md`).
- **PokéAPI** (data, sprites, cries) and **Pokémon Showdown** (client assets): see each upstream
  project's terms.
- **Other dependencies:** each keeps its own license, listed in `backend/pyproject.toml` and the
  `package.json` files.
