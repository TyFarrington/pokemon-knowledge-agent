"""Run ingestion's model step (models3d.build_posed) for some ids and point their rows at the
results, without a full re-ingest. Run from backend/: PYTHONPATH=. uv run python <this> 6,126"""

import sys

from sqlalchemy import text

from app.config import get_settings
from app.db import reference_engine
from app.ingest import models3d as m
from app.ingest.pokeapi import PokeApiClient

ids = [int(i) for i in sys.argv[1].split(",")]
client, index = PokeApiClient(), m.load_index()
available = set(m.check_available([u for i in ids for u in index.get(i, {}).values()]))
shapes = {i: (client.get("pokemon-species", i).get("shape") or {}).get("name") for i in ids}
served = m.build_posed(index, ids, available, shapes)
# Pokémon rows live in reference.db (the app opens it read-only).
with reference_engine(get_settings().reference_db, writable=True).begin() as c:
    for dex in ids:
        urls = served.get(dex)
        if not urls:
            print(dex, "not posed")
            continue
        sets = {"model_3d_url": urls["regular"]} if urls.get("regular") else {}
        if "shiny" in urls:
            sets["model_3d_shiny_url"] = urls["shiny"]
        c.execute(
            text("update pokemon set " + ", ".join(f"{k}=:{k}" for k in sets) + " where id=:i"),
            {**sets, "i": dex},
        )
        print(dex, shapes[dex], urls)
