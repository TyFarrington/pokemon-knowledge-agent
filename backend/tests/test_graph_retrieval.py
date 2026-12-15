from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app.retrieval import graph as gr


def _ids(g: gr.Graph) -> set[str]:
    return {n.id for n in g.nodes}


def _edges(g: gr.Graph, kind: str) -> set[tuple[str, str]]:
    return {(e.source, e.target) for e in g.edges if e.kind == kind}


def test_full_graph_is_consistent_and_covers_every_kind(session: Session) -> None:
    g = gr.full_graph(session)
    node_ids = _ids(g)
    assert all(e.source in node_ids and e.target in node_ids for e in g.edges)
    assert len({e.id for e in g.edges}) == len(g.edges)
    assert {n.kind for n in g.nodes} == set(gr.NODE_KINDS)
    # Every stored relationship kind appears with the seed data.
    stored = {
        "has_type",
        "has_ability",
        "evolves_to",
        "learns",
        "move_type",
        "in_egg_group",
        "lives_in",
        "has_color",
        "has_shape",
        "super_effective",
        "not_very_effective",
        "no_effect",
    }
    assert stored <= {e.kind for e in g.edges}


def test_type_chart_edges(session: Session) -> None:
    g = gr.full_graph(session)
    assert ("type:ground", "type:electric") in _edges(g, "super_effective")
    assert ("type:electric", "type:ground") in _edges(g, "no_effect")


def test_derived_battle_edges(session: Session) -> None:
    g = gr.full_graph(session)
    assert ("pokemon:25", "type:ground") in _edges(g, "weak_to")
    assert ("pokemon:50", "type:electric") in _edges(g, "immune_to")
    # Bulbasaur is Grass/Poison: Ground does 0.5x to Grass and 2x to Poison => neutral, no edge.
    assert ("pokemon:1", "type:ground") not in _edges(g, "weak_to") | _edges(g, "resists")
    # Diglett (Ground) hits Pikachu 2x and is immune to its Electric STAB.
    assert ("pokemon:50", "pokemon:25") in _edges(g, "counters")


def test_trait_nodes_are_shared(session: Session) -> None:
    g = gr.full_graph(session)
    forest = {s for s, t in _edges(g, "lives_in") if t == "habitat:forest"}
    assert forest == {"pokemon:25", "pokemon:26"}


def test_filters_drop_dangling_edges(session: Session) -> None:
    g = gr.full_graph(session, node_kinds={"pokemon", "type"})
    assert {n.kind for n in g.nodes} == {"pokemon", "type"}
    assert "learns" not in {e.kind for e in g.edges}
    only = gr.full_graph(session, edge_kinds={"evolves_to"})
    assert {e.kind for e in only.edges} == {"evolves_to"}


def test_resolve_node_id_variants(session: Session) -> None:
    assert gr.resolve_node_id(session, "Pikachu") == "pokemon:25"
    assert gr.resolve_node_id(session, "25") == "pokemon:25"
    assert gr.resolve_node_id(session, "type:Grass") == "type:grass"
    assert gr.resolve_node_id(session, "static") == "ability:static"
    assert gr.resolve_node_id(session, "Thunderbolt") == "move:thunderbolt"
    assert gr.resolve_node_id(session, "forest") == "habitat:forest"
    assert gr.resolve_node_id(session, "egg_group:monster") == "egg_group:monster"
    assert gr.resolve_node_id(session, "missingno") is None


def test_neighborhood_respects_edge_filter(session: Session) -> None:
    g = gr.neighborhood(session, "pikachu", depth=1, edge_kinds={"has_type", "evolves_to"})
    assert g is not None and g.focus == "pokemon:25"
    assert _ids(g) == {"pokemon:25", "pokemon:26", "type:electric"}


def test_evolution_graph_only_follows_evolutions(session: Session) -> None:
    g = gr.evolution_graph(session, "ivysaur")
    assert g is not None
    assert _ids(g) == {"pokemon:1", "pokemon:2", "pokemon:3"}
    assert {e.kind for e in g.edges} == {"evolves_to"}


def test_entities_endpoint_lists_every_node(session: Session) -> None:
    from app.routes import entities

    refs = {e.id: e for e in entities(session)}
    assert refs["pokemon:25"].label == "Pikachu" and refs["pokemon:25"].types == ["electric"]
    assert refs["move:thunderbolt"].move_type == "electric"
    assert len(refs) == len(gr.full_graph(session).nodes)


def test_pokemon_nodes_carry_individual_stats(session: Session) -> None:
    nodes = {n.id: n for n in gr.full_graph(session, node_kinds={"pokemon"}).nodes}
    raichu = nodes["pokemon:26"].data
    assert raichu["stats"] == {
        "hp": 60,
        "attack": 90,
        "defense": 55,
        "special_attack": 90,
        "special_defense": 80,
        "speed": 110,
    }
    assert raichu["total"] == sum(raichu["stats"].values())


def test_graph_is_built_fresh_inside_a_transaction_with_its_own_writes(session: Session) -> None:
    # The fixture seeds without committing: the write counters can't see that, so no cache.
    assert gr._built(session)[0] is not gr._built(session)[0]


def test_graph_is_reused_while_the_data_is_unchanged(migrated_engine: Engine) -> None:
    with Session(migrated_engine) as s:  # read-only: built once, then served from the cache
        assert gr._built(s)[0] is gr._built(s)[0]


def test_graph_json_matches_the_graph_with_and_without_filters(session: Session) -> None:
    assert gr.Graph.model_validate_json(gr.full_graph_json(session)) == gr.full_graph(session)
    kinds: set[gr.EdgeKind] = {"evolves_to"}
    filtered = gr.Graph.model_validate_json(gr.full_graph_json(session, edge_kinds=kinds))
    assert filtered == gr.full_graph(session, edge_kinds=kinds)
    assert {e.kind for e in filtered.edges} == {"evolves_to"}
