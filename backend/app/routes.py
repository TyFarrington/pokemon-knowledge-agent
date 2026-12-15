import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field, SecretStr
from sqlalchemy.orm import Session

from app import chat_store, credentials, lm_studio, providers, settings_store
from app.agent import limits
from app.agent.loop import AgentEvent, ChatMessage, run_agent
from app.agent.tools import ToolInfo, tool_catalog
from app.battle import service as battle_service
from app.config import get_settings
from app.db import get_engine, get_session
from app.evaluator import runtime as evaluator_runtime
from app.evaluator.trace import TraceRef
from app.retrieval import graph, semantic, structured
from app.retrieval.graph import EdgeKind, Graph, NodeKind
from app.retrieval.schemas import HeadToHead, MoveDetail, PokemonDetail
from app.semantic.embedding import SemanticUnavailable
from evals.cases import CASES
from evals.run import Outcome, check_agent, check_retrieval

router = APIRouter()
SessionDep = Annotated[Session, Depends(get_session)]


@router.get("/pokemon")
def list_pokemon(session: SessionDep) -> list[structured.PokemonListItem]:
    return structured.list_pokemon(session)


@router.get("/pokemon/{name_or_id}")
def get_pokemon(name_or_id: str, session: SessionDep) -> PokemonDetail:
    result = structured.get_pokemon(session, name_or_id)
    if result is None:
        raise HTTPException(404, f"Unknown Pokémon: {name_or_id}")
    return result


@router.get("/pokemon/{name_or_id}/family")
def get_family(name_or_id: str, session: SessionDep) -> structured.EvolutionChain:
    """The whole evolution family with how each stage evolves (for the Pokédex card)."""
    result = structured.get_evolution_chain(session, name_or_id)
    if result is None:
        raise HTTPException(404, f"Unknown Pokémon: {name_or_id}")
    return result


# --- Battle simulator: computed on request from its inputs + seed, never stored ------


@router.post("/battle/prepare")
def battle_prepare(
    body: battle_service.BattleRequest, session: SessionDep
) -> battle_service.PreparedBattle:
    """Both sides resolved (stats at level, the four moves) without fighting: for the setup UI."""
    try:
        return battle_service.prepare(session, body)
    except battle_service.UnknownPokemon as exc:
        raise HTTPException(404, str(exc)) from exc


@router.post("/battle/simulate")
def battle_simulate(
    body: battle_service.BattleRequest, session: SessionDep
) -> battle_service.BattleResponse:
    """One seeded battle, turn by turn, plus a win-rate summary over `runs` seeded battles."""
    try:
        return battle_service.battle(session, body)
    except battle_service.UnknownPokemon as exc:
        raise HTTPException(404, str(exc)) from exc


@router.get("/battle/predict")
def battle_predict(
    session: SessionDep,
    pokemon: Annotated[str, Query(min_length=1, max_length=40)],
    opponent: Annotated[str, Query(min_length=1, max_length=40)],
) -> HeadToHead:
    """The pre-fight read: each side's best hit, hits to KO and speed, from the same
    database lookup as the agent's compare_matchup. No LLM, so it's free."""
    result = structured.get_matchup(session, pokemon, opponent)
    if result is None:
        raise HTTPException(404, f"Unknown Pokémon: {pokemon} or {opponent}")
    return result


@router.get("/search/semantic")
def semantic_search(
    session: SessionDep,
    query: Annotated[str, Query(min_length=1, max_length=1000)],
    limit: Annotated[int, Query(ge=1, le=20)] = 5,
) -> semantic.SemanticResults:
    try:
        return semantic.search(session, query, limit)
    except SemanticUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/moves/{name}")
def get_move(name: str, session: SessionDep) -> MoveDetail:
    result = structured.get_move(session, name)
    if result is None:
        raise HTTPException(404, f"Unknown move: {name}")
    return result


@router.get("/graph", response_model=Graph)
def get_graph(
    session: SessionDep,
    node_kinds: Annotated[set[NodeKind] | None, Query()] = None,
    edge_kinds: Annotated[set[EdgeKind] | None, Query()] = None,
) -> Response:
    # Pre-serialised and cached per data version (a fresh dump of ~9k models takes ~0.25 s).
    return Response(
        graph.full_graph_json(session, node_kinds, edge_kinds), media_type="application/json"
    )


@router.get("/graph/neighborhood/{entity}")
def get_neighborhood(
    entity: str,
    session: SessionDep,
    depth: Annotated[int, Query(ge=1, le=graph.MAX_DEPTH)] = 1,
    edge_kinds: Annotated[set[EdgeKind] | None, Query()] = None,
) -> Graph:
    result = graph.neighborhood(session, entity, depth, edge_kinds)
    if result is None:
        raise HTTPException(404, f"Unknown entity: {entity}")
    return result


MAX_MESSAGE_CHARS = 4000


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=MAX_MESSAGE_CHARS)
    conversation_id: uuid.UUID | None = None
    model: str | None = None


class ModelStatus(BaseModel):
    name: str
    ready: bool
    missing_keys: list[str]


class ModelsResponse(BaseModel):
    models: list[ModelStatus]
    default: str


def _model_status(name: str, lm_servers: dict[str, lm_studio.Server]) -> ModelStatus:
    """Whether the provider's credentials are configured (no network call, no key values)."""
    ready, missing = credentials.is_ready(name, lm_servers)
    return ModelStatus(name=name, ready=ready, missing_keys=missing)


@router.get("/agent/tools")
def agent_tools() -> list[ToolInfo]:
    """The chat agent's tools, straight from its registry, for the settings panel."""
    return tool_catalog()


@router.get("/chat/models")
def chat_models(session: SessionDep) -> ModelsResponse:
    names = settings_store.enabled_models(session)
    lm_servers = lm_studio.server_map(session)
    return ModelsResponse(models=[_model_status(n, lm_servers) for n in names], default=names[0])


def _admit(model: str) -> None:
    """Refuse model work over the operational limits before anything starts (PR A)."""
    refusal = limits.admit(model)
    if refusal is not None:
        raise HTTPException(429 if refusal == limits.TOO_MANY else 409, refusal)


def _busy_event() -> str:
    return AgentEvent(type="error", data={"message": limits.BUSY}).sse()


@router.post("/chat")
async def chat(request: ChatRequest) -> StreamingResponse:
    settings = get_settings()
    with Session(get_engine()) as session:
        enabled = settings_store.enabled_models(session)
        lm_servers = lm_studio.server_map(session)
        if request.conversation_id and not chat_store.get_conversation(
            session, request.conversation_id
        ):
            raise HTTPException(404, "Conversation not found")
    model = request.model or enabled[0]
    if model not in enabled:
        raise HTTPException(400, f"Model '{model}' is not enabled. Add it in Settings.")
    _admit(model)
    try:
        llm_kwargs = credentials.call_kwargs(model, lm_servers)
    except credentials.CredentialStoreError as exc:
        raise HTTPException(503, str(exc)) from exc

    async def events() -> AsyncIterator[str]:
        # The stream owns its session: it must outlive the request handler, which a `yield`
        # dependency isn't guaranteed to do for streaming responses.
        with Session(get_engine()) as session:
            conversation = (
                chat_store.get_conversation(session, request.conversation_id)
                if request.conversation_id
                else chat_store.create_conversation(session, request.message, model)
            )
            assert conversation is not None  # checked before streaming started
            history = chat_store.history(session, conversation)
            history.append(ChatMessage(role="user", content=request.message))
            question = chat_store.add_message(session, conversation, "user", request.message)
            session.commit()
            yield AgentEvent(
                type="conversation", data={"id": str(conversation.id), "title": conversation.title}
            ).sse()

            text, error, finished = "", None, False
            tool_results: list[AgentEvent] = []
            # Evaluator off (the default): no collector, so nothing is traced or queued.
            evaluator = evaluator_runtime.service()
            collector = evaluator.collector() if evaluator else None
            try:
                async for event in run_agent(
                    history,
                    session,
                    model,
                    settings.agent_max_steps,
                    llm_kwargs=llm_kwargs,
                    sink=collector,
                    # The reference is the saved question; the score is linked to the saved
                    # answer by its message id when the trace is submitted below.
                    ref=TraceRef(
                        trace_id=uuid.uuid4(),
                        conversation_id=conversation.id,
                        user_message_id=question.id,
                    ),
                ):
                    if event.type == "token":
                        text += event.data["text"]
                    elif event.type == "tool_result":
                        tool_results.append(event)
                    elif event.type == "error":
                        error = event.data["message"]
                    finished = finished or event.type in ("done", "error")
                    yield event.sse()
            finally:
                # Runs on completion, on error, and when the client presses Stop or disconnects,
                # so a partial answer is still recorded.
                if not finished:
                    error = "Stopped before the answer finished."
                message = chat_store.add_message(
                    session, conversation, "assistant", text, model=model, error=error
                )
                for event in tool_results:
                    audit = event.audit or {}
                    chat_store.add_tool_call(
                        session,
                        message,
                        name=event.data["name"],
                        arguments=audit.get("arguments"),
                        ok=event.data["ok"],
                        result=audit.get("result"),
                        entities=event.data["entities"],
                        duration_ms=audit.get("duration_ms", 0),
                    )
                session.commit()
                if collector is not None:
                    # After the answer is saved: the evaluation links to it by id and fingerprint.
                    # Never blocks: a full queue records a skipped evaluation instead.
                    collector.submit(
                        text, assistant_message_id=message.id, conversation_id=conversation.id
                    )

    return StreamingResponse(
        limits.guarded(model, events(), _busy_event),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/conversations")
def conversations(
    session: SessionDep, limit: Annotated[int, Query(ge=1, le=200)] = 50
) -> list[chat_store.ConversationSummary]:
    return chat_store.list_conversations(session, limit)


@router.get("/conversations/{conversation_id}")
def conversation(conversation_id: uuid.UUID, session: SessionDep) -> chat_store.ConversationDetail:
    detail = chat_store.conversation_detail(session, conversation_id)
    if detail is None:
        raise HTTPException(404, "Conversation not found")
    return detail


@router.delete("/conversations/{conversation_id}", status_code=204)
def delete_conversation(conversation_id: uuid.UUID, session: SessionDep) -> None:
    if not chat_store.delete_conversation(session, conversation_id):
        raise HTTPException(404, "Conversation not found")
    session.commit()


class EntityRef(BaseModel):
    id: str
    label: str
    kind: NodeKind
    dex_id: int | None = None
    types: list[str] = []
    move_type: str | None = None


@router.get("/entities")
def entities(session: SessionDep) -> list[EntityRef]:
    """Every graph entity, without edges: a small lookup for chat chips and links."""
    return [
        EntityRef(
            id=n.id,
            label=n.label,
            kind=n.kind,
            dex_id=n.data.get("dex_id"),
            types=n.data.get("types", []),
            move_type=n.data.get("type"),
        )
        for n in graph.full_graph(session, edge_kinds={"has_type"}).nodes
    ]


# --- Settings: API keys (OS credential store) and enabled models -------------------------------

LOOPBACK_HOSTS = {"127.0.0.1", "::1", "localhost", "testclient"}


def local_only(request: Request) -> None:
    """Defense in depth for settings: the API binds to loopback, but also refuse non-local
    clients and cross-site browser requests (a page on another origin calling localhost)."""
    host = request.client.host if request.client else ""
    origin = request.headers.get("origin")
    if host not in LOOPBACK_HOSTS or (origin and origin != get_settings().frontend_origin):
        raise HTTPException(403, "Settings can only be changed from this computer's app.")


LocalOnly = Annotated[None, Depends(local_only)]


class SettingsResponse(BaseModel):
    keys: list[credentials.KeyStatus]
    models: list[ModelStatus]
    default_model: str
    lm_studio_servers: list[lm_studio.ServerStatus]
    providers: list[str]


class SaveKeyRequest(BaseModel):
    # SecretStr keeps the value out of reprs and logs. Length/format checks happen in the
    # endpoint with generic messages, because framework validation errors echo raw input.
    key: SecretStr


class ModelsRequest(BaseModel):
    models: list[str] = Field(min_length=1, max_length=settings_store.MAX_MODELS)


class LmServerItem(BaseModel):
    id: str | None = Field(default=None, max_length=32)  # omitted for a new server
    name: str = Field(default="LM Studio", max_length=40)
    base_url: str = Field(max_length=200)


class LmServersRequest(BaseModel):
    servers: list[LmServerItem] = Field(max_length=lm_studio.MAX_SERVERS)


class LmKeyRequest(BaseModel):
    key: SecretStr


def _settings(session: Session) -> SettingsResponse:
    try:
        keys = [credentials.status(p) for p in credentials.KEY_PROVIDERS]
    except credentials.CredentialStoreError as exc:
        raise HTTPException(503, str(exc)) from exc
    names = settings_store.enabled_models(session)
    lm_servers = lm_studio.server_map(session)
    try:
        server_status = [lm_studio.status(s) for s in lm_servers.values()]
    except credentials.CredentialStoreError as exc:
        raise HTTPException(503, str(exc)) from exc
    return SettingsResponse(
        keys=keys,
        models=[_model_status(n, lm_servers) for n in names],
        default_model=names[0],
        lm_studio_servers=server_status,
        providers=list(settings_store.PROVIDERS),
    )


@router.get("/settings")
def get_app_settings(_: LocalOnly, session: SessionDep) -> SettingsResponse:
    return _settings(session)


@router.put("/settings/keys/{provider}")
def save_key(
    provider: credentials.KeyProvider, body: SaveKeyRequest, _: LocalOnly
) -> credentials.KeyStatus:
    value = body.key.get_secret_value().strip()
    if not 20 <= len(value) <= 300:
        raise HTTPException(422, "That doesn't look like a full API key; check what was pasted.")
    if any(c.isspace() for c in value):
        raise HTTPException(422, "API keys don't contain spaces; check what was pasted.")
    try:
        credentials.save(provider, value)
        return credentials.status(provider)
    except credentials.CredentialStoreError as exc:
        raise HTTPException(503, str(exc)) from exc


@router.delete("/settings/keys/{provider}")
def delete_key(provider: credentials.KeyProvider, _: LocalOnly) -> credentials.KeyStatus:
    try:
        credentials.delete(provider)
        return credentials.status(provider)
    except credentials.CredentialStoreError as exc:
        raise HTTPException(503, str(exc)) from exc


@router.get("/settings/providers")
def list_providers(_: LocalOnly) -> list[providers.ProviderInfo]:
    return providers.PROVIDERS


@router.get("/settings/providers/{provider}/models")
def discover_models(provider: providers.KeyedProvider, _: LocalOnly) -> providers.Discovery:
    """Ask the provider which models this key can use. Also a free key check."""
    try:
        return providers.discover(provider)
    except credentials.CredentialStoreError as exc:
        raise HTTPException(503, str(exc)) from exc


# --- LM Studio servers: any address, any number, optional key per server ------------------------

ServerId = Annotated[str, Query(pattern=r"^[a-z0-9][a-z0-9-]{0,31}$")]


def _server(session: Session, server_id: str) -> lm_studio.Server:
    server = lm_studio.server_map(session).get(server_id)
    if server is None:
        raise HTTPException(404, "No LM Studio server with that id. Save the server first.")
    return server


@router.put("/settings/lm-studio/servers")
def save_lm_servers(body: LmServersRequest, _: LocalOnly, session: SessionDep) -> SettingsResponse:
    """Replace the server list. Removing a server also removes its enabled models and its key;
    changing a server's address removes its key, so the old key never goes to the new address."""
    try:
        result = lm_studio.save_servers(session, [s.model_dump() for s in body.servers])
        settings_store.drop_server_models(session, result.removed)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    # Keys go first, each on its own: if any can't be deleted, nothing is saved, so a server
    # never ends up at a new address while its old key is still stored. (If the commit then
    # failed, the keys are gone but the old list stays: the safe direction; re-enter the key.)
    failed = []
    for server_id in [*result.removed, *result.readdressed]:
        try:
            lm_studio.delete_key(server_id)
        except credentials.CredentialStoreError:
            failed.append(server_id)
    if failed:
        session.rollback()
        raise HTTPException(
            503,
            "The OS credential store couldn't delete the saved key for "
            f"{', '.join(failed)}, so the server list was not changed. Try again.",
        )
    session.commit()
    return _settings(session)


@router.get("/settings/lm-studio/models")
def discover_lm_models(
    _: LocalOnly, session: SessionDep, server: ServerId = "local"
) -> lm_studio.LmDiscovery:
    """Ask one LM Studio server which models it can serve. Free: no tokens are generated."""
    try:
        return lm_studio.discover(_server(session, server))
    except credentials.CredentialStoreError as exc:
        raise HTTPException(503, str(exc)) from exc


@router.put("/settings/lm-studio/servers/{server_id}/key")
def save_lm_key(
    server_id: str, body: LmKeyRequest, _: LocalOnly, session: SessionDep
) -> lm_studio.ServerStatus:
    """Only for a server that requires an API key. Stored in the OS credential store."""
    server = _server(session, server_id)
    value = body.key.get_secret_value().strip()
    if not lm_studio.valid_key(value):  # printable ASCII only: it goes into an HTTP header
        raise HTTPException(422, "That key is not valid; check what was pasted.")
    try:
        lm_studio.save_key(server.id, value)
        return lm_studio.status(server)
    except credentials.CredentialStoreError as exc:
        raise HTTPException(503, str(exc)) from exc


@router.delete("/settings/lm-studio/servers/{server_id}/key")
def delete_lm_key(server_id: str, _: LocalOnly, session: SessionDep) -> lm_studio.ServerStatus:
    server = _server(session, server_id)
    try:
        lm_studio.delete_key(server.id)
        return lm_studio.status(server)
    except credentials.CredentialStoreError as exc:
        raise HTTPException(503, str(exc)) from exc


@router.put("/settings/models")
def save_models(body: ModelsRequest, _: LocalOnly, session: SessionDep) -> SettingsResponse:
    try:
        settings_store.set_models(session, body.models)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    session.commit()
    return _settings(session)


# --- Evals: run the eval set from the UI's side panel -------------------------------------------


class EvalCaseInfo(BaseModel):
    id: str
    category: str
    question: str
    turns: list[str] = []  # earlier questions in the same conversation (agent level)


class EvalRunRequest(BaseModel):
    agent: bool = False  # also run the full agent: uses the LLM, so it costs tokens
    model: str | None = None
    category: str | None = None


def _sse(event: str, data: dict[str, object]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, default=str)}\n\n"


@router.get("/evals/cases")
def eval_cases() -> list[EvalCaseInfo]:
    return [
        EvalCaseInfo(id=c.id, category=c.category, question=c.question, turns=list(c.turns))
        for c in CASES
    ]


@router.post("/evals/run")
async def run_evals(body: EvalRunRequest, _: LocalOnly) -> StreamingResponse:
    """Stream one `result` event per case and level, then a `done` summary. Same checks as
    `python -m evals.run`; closing the stream stops the run (and any further LLM calls)."""
    cases = [c for c in CASES if not body.category or c.category == body.category]
    if not cases:
        raise HTTPException(422, f"No eval cases in category '{body.category}'.")
    model = None
    if body.agent:
        with Session(get_engine()) as session:
            enabled = settings_store.enabled_models(session)
            lm_servers = lm_studio.server_map(session)
        model = body.model or enabled[0]
        if model not in enabled:
            raise HTTPException(400, f"Model '{model}' is not enabled. Add it in Settings.")
        ready, missing = credentials.is_ready(model, lm_servers)
        if not ready:
            raise HTTPException(400, f"{model} needs {', '.join(missing)}. Add it first.")
        try:
            credentials.call_kwargs(model, lm_servers)
        except credentials.CredentialStoreError as exc:
            raise HTTPException(503, str(exc)) from exc
        _admit(model)

    async def events() -> AsyncIterator[str]:
        levels = ["retrieval", "agent"] if model else ["retrieval"]
        tally = {level: [0, 0] for level in levels}
        yield _sse("start", {"total": len(cases) * len(levels), "levels": levels, "model": model})
        with Session(get_engine()) as session:
            for level in levels:
                for case in cases:
                    try:
                        if level == "retrieval":
                            # Sync DB + embedding work: keep it off the event loop.
                            outcome = await asyncio.to_thread(check_retrieval, session, case)
                        else:
                            assert model is not None
                            outcome = await check_agent(session, case, model)
                    except Exception as exc:  # noqa: BLE001 - one broken case shouldn't end the run
                        session.rollback()
                        outcome = Outcome(case, False, f"error: {exc}")
                    tally[level][0] += outcome.passed
                    tally[level][1] += 1
                    yield _sse(
                        "result",
                        {
                            "level": level,
                            "id": case.id,
                            "category": case.category,
                            "question": case.question,
                            "turns": list(case.turns) if level == "agent" else [],
                            "passed": outcome.passed,
                            "detail": outcome.detail,
                        },
                    )
        yield _sse("done", {level: {"passed": p, "total": t} for level, (p, t) in tally.items()})

    return StreamingResponse(
        limits.guarded(model, events(), _busy_event) if model else events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
