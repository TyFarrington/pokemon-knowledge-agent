"""Generate a 3D model from a Pokémon's official HOME render, for Pokémon no 3D source has
(Perrserker, Mr. Rime). Uses Microsoft's TRELLIS.2 image-to-3D model via its public Hugging Face
Space (the original TRELLIS Space with --space trellis). Anonymous GPU quota runs out after about
one model a day; a free Hugging Face token (HF_TOKEN in the environment or the repo's .env, read
access is enough) gets a separate, larger quota.

    uv run --with gradio_client python -m app.ingest.generate3d 866   # writes assets/models/866.glb
    uv run python -m app.ingest                                       # then picks it up

Generated models are presentation-only (like every model) and checked by eye before use: delete
the file to fall back to the 2D image. They're committed (GENERATED_DIR), so every clone has them;
ingestion serves any file there as that Pokémon's model (models3d.build_posed).
"""

import argparse
import os
import shutil
import tempfile
from pathlib import Path

import httpx

import app.config  # noqa: F401 - loads the repo's .env, so HF_TOKEN can live there
from app.ingest.models3d import GENERATED_DIR

SPACES = {"trellis2": "microsoft/TRELLIS.2", "trellis": "trellis-community/TRELLIS"}
HOME = "https://raw.githubusercontent.com/PokeAPI/sprites/master/sprites/pokemon/other/home/{dex_id}.png"
# As small as the Space allows (a few MB), still detailed enough for a card-sized model.
FACES = 100_000  # the Space's minimum
TEXTURE = 1024


def _trellis2(client, image, seed: int, texture: int = TEXTURE) -> str:
    from gradio_client import handle_file

    client.predict(api_name="/start_session")
    prepared = client.predict(input=image, api_name="/preprocess_image")
    client.predict(
        image=handle_file(prepared), seed=seed, resolution="1024", api_name="/image_to_3d"
    )
    glb, _download = client.predict(
        decimation_target=FACES, texture_size=texture, api_name="/extract_glb"
    )
    return glb


def _trellis(client, image, seed: int) -> str:
    from gradio_client import handle_file

    client.predict(api_name="/start_session")
    prepared = client.predict(image=image, api_name="/preprocess_image")
    result = client.predict(
        image=handle_file(prepared),
        multiimages=[],
        seed=seed,
        ss_guidance_strength=7.5,
        ss_sampling_steps=12,
        slat_guidance_strength=3.0,
        slat_sampling_steps=12,
        multiimage_algo="stochastic",
        mesh_simplify=0.95,
        texture_size=TEXTURE,
        api_name="/generate_and_extract_glb",
    )
    return result[1]


def generate(
    dex_id: int,
    seed: int = 7,
    space: str = "trellis2",
    texture: int = TEXTURE,
    out: Path | None = None,
) -> Path:
    # Optional dependency: uv run --with gradio_client
    from gradio_client import Client, handle_file

    image = httpx.get(HOME.format(dex_id=dex_id), timeout=60, follow_redirects=True)
    image.raise_for_status()
    # A closed file in a temp folder: Windows can't reopen a NamedTemporaryFile that's still open.
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / f"{dex_id}.png"
        path.write_bytes(image.content)
        client = Client(SPACES[space], token=os.environ.get("HF_TOKEN"), verbose=False)
        run = _trellis2 if space == "trellis2" else _trellis
        glb = (
            _trellis2(client, handle_file(str(path)), seed, texture)
            if space == "trellis2"
            else run(client, handle_file(str(path)), seed)
        )
    GENERATED_DIR.mkdir(parents=True, exist_ok=True)
    out = out or GENERATED_DIR / f"{dex_id}.glb"
    shutil.copy(glb, out)
    print(
        f"wrote {out} ({out.stat().st_size / 1e6:.1f} MB); check it in the Pokédex before keeping it"
    )
    return out


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("dex_ids", type=int, nargs="+")
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--space", choices=SPACES, default="trellis2")
    parser.add_argument("--texture", type=int, default=TEXTURE, help="texture size (1024 or 2048)")
    parser.add_argument("--out-dir", type=Path, help="write here instead of assets/models")
    args = parser.parse_args()
    for dex_id in args.dex_ids:
        out = args.out_dir / f"{dex_id}.glb" if args.out_dir else None
        generate(dex_id, args.seed, args.space, args.texture, out)
