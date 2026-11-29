"""Explicitly injected, bounded answer orchestration. No configured provider or API side effects.

The caller must provide the authorized runtime; this core is not an external-call admission
boundary. DEV013 binds provider grants and durable spend admission before exposing chat.
"""

import asyncio
import threading
from uuid import uuid4

from vka_core.chat_contracts import (
    AnswerError,
    assess_evidence,
    build_prompt,
    question_text,
    retrieval_query,
    validate_answer,
    validate_evidence_assessment,
)
from vka_core.local_search import SearchError


class GroundedChatService:
    def __init__(self, repository, search, runtime=None, *, run_id=None):
        self.repository = repository
        self.search = search
        self.runtime = runtime
        self.run_id = str(run_id or uuid4())
        self._slot = threading.BoundedSemaphore(1)

    async def _db(self, method, *args):
        task = asyncio.create_task(asyncio.to_thread(getattr(self.repository, method), *args))
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            # Every DB boundary, including finish and the ordinary error-path fail,
            # owns its bounded transaction until it settles. Cancellation of an
            # awaiter cannot stop an already running thread or release our slot.
            try:
                await self._settle(task)
            except Exception:
                pass
            raise

    @staticmethod
    async def _settle(task):
        # DB work already running in a thread cannot be stopped by cancelling its awaiter.
        # Retain ownership and the local slot until its bounded transaction has finished.
        while True:
            try:
                return await asyncio.shield(task)
            except asyncio.CancelledError:
                if task.cancelled():
                    raise

    async def _begin(self, owner, topic, conversation_id, key, question):
        task = asyncio.create_task(
            self._db("begin", owner, topic, conversation_id, key, question, self.run_id)
        )
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            try:
                begun = await self._settle(task)
                if begun["created"]:
                    cleanup = asyncio.create_task(
                        self._db(
                            "fail",
                            owner,
                            topic,
                            begun["response"]["response_id"],
                            begun["token"],
                            "process_interrupted",
                        )
                    )
                    await self._settle(cleanup)
            except Exception:
                # A DB commit can be unknown; its existing key/deadline is the recovery path.
                pass
            raise

    async def _generate(self, owner, topic, response_id, token, snapshot, bundle):
        """Internal core injection; the public service overrides this with durable admission."""
        return await self.runtime.generate(bundle.payload)

    async def _empty_search(self, owner, topic, context):
        return None

    async def answer(self, owner, topic, conversation_id, key, question):
        question = question_text(question)
        # Recovering an existing key cannot dispatch a second model call.
        previous = await self._db("get_by_key", owner, topic, conversation_id, key)
        if previous is not None:
            # begin also validates that the key still identifies the exact input.
            begun = await self._begin(owner, topic, conversation_id, key, question)
            return await self._validated_response(owner, topic, begun["response"])
        if not self._slot.acquire(blocking=False):
            raise AnswerError("chat_busy")
        response_id = token = None
        dispatched = False
        try:
            begun = await self._begin(owner, topic, conversation_id, key, question)
            if not begun["created"]:
                return await self._validated_response(owner, topic, begun["response"])
            response_id, token = begun["response"]["response_id"], begun["token"]
            context = await self._db("context", owner, topic, conversation_id)
            # begin has persisted the current user message; it is sent as question, not history.
            context = {
                **context,
                "messages": [m for m in context["messages"] if m.get("response_id") != response_id],
            }
            query = retrieval_query(question, context["messages"])
            found = await self._empty_search(owner, topic, context)
            if found is None:
                answer_search = getattr(type(self.search), "search_for_answer", None)
                search_call = (
                    answer_search.__get__(self.search)
                    if answer_search is not None
                    else self.search.search
                )
                found = await asyncio.to_thread(search_call, owner, topic, query, 5)
            # A source change between context read and retrieval must not carry
            # obsolete excerpts into an otherwise current evidence request.
            snapshot = (
                {
                    k: found["snapshot"][k]
                    for k in ("generation_id", "index_revision", "data_revision")
                }
                if found["snapshot"] is not None
                else None
            )
            if context["snapshot"] != snapshot:
                raise AnswerError("evidence_changed")
            bundle = build_prompt(question, context, found["evidence"])
            if found.get("_relation_context_limited"):
                bundle.payload["context_limited"] = True
            usage = {"input_tokens": 0, "output_tokens": 0}
            model_id = None
            if not bundle.evidence:
                result = {
                    "status": "insufficient_evidence",
                    "answer": "当前资料中没有找到可核验的证据，请补充资料或换一种问法。",
                    "citations": [],
                }
            else:
                if self.runtime is None:
                    raise AnswerError("provider_not_configured")
                current = await self._db("get_response", owner, topic, response_id)
                if current["state"] != "running":
                    return current
                # Re-read just before outbound dispatch; final durable commit repeats this check.
                fresh = await self._db("context", owner, topic, conversation_id)
                if fresh["revision"] != bundle.context_revision:
                    raise AnswerError("context_changed")
                await self._resolve(owner, topic, snapshot, bundle)
                current = await self._db("get_response", owner, topic, response_id)
                if current["state"] != "running":
                    return current
                fresh = await self._db("context", owner, topic, conversation_id)
                if fresh["revision"] != bundle.context_revision:
                    raise AnswerError("context_changed")
                if fresh["snapshot"] != snapshot:
                    raise AnswerError("evidence_changed")
                # This post-await check closes the resolve waiting window. DEV013 adds
                # transactional dispatch admission; this is not an atomic external-call lock.
                dispatched = True
                generation = asyncio.create_task(
                    self._generate(owner, topic, response_id, token, snapshot, bundle)
                )
                try:
                    output = await asyncio.wait_for(asyncio.shield(generation), timeout=125)
                except BaseException:
                    # Own the child through cancellation/timeout and its billing cleanup.
                    # Repeated cancellation of this answer must not detach that child.
                    if not generation.done():
                        generation.cancel()
                    try:
                        await self._settle(generation)
                    except (Exception, asyncio.CancelledError):
                        pass
                    raise
                if not isinstance(output, dict):
                    raise AnswerError("invalid_provider_response")
                for name in usage:
                    if type(output.get(name)) is not int or not 0 <= output[name] <= 1_000_000:
                        raise AnswerError("invalid_provider_response")
                    usage[name] = output[name]
                result = validate_answer(output.get("text"), bundle)
                model_id = getattr(self.runtime, "model_id", None)
            # Re-resolve every supplied chunk, not only the citations the model chose to show.
            if bundle.evidence:
                await self._resolve(owner, topic, snapshot, bundle)
            result = assess_evidence(
                result, len(bundle.evidence), evidence=bundle.evidence, question=question
            )
            result.update(
                snapshot=snapshot,
                context_revision=bundle.context_revision,
                context_limited=bundle.payload["context_limited"],
                usage=usage,
                model_id=model_id,
            )
            validate_evidence_assessment(result)
            accepted = await self._db(
                "finish",
                owner,
                topic,
                response_id,
                token,
                result,
                snapshot,
                bundle.context_revision,
            )
            if not accepted:
                await self._db("fail", owner, topic, response_id, token, "context_changed")
            saved = await self._db("get_response", owner, topic, response_id)
            return await self._validated_response(owner, topic, saved)
        except asyncio.CancelledError:
            if response_id is not None:
                cleanup = asyncio.create_task(
                    self._db(
                        "fail",
                        owner,
                        topic,
                        response_id,
                        token,
                        "provider_outcome_unknown" if dispatched else "process_interrupted",
                    )
                )
                await self._settle(cleanup)
            raise
        except Exception as exc:
            if response_id is None:
                raise
            code = self._error_code(exc, dispatched)
            await self._db("fail", owner, topic, response_id, token, code)
            saved = await self._db("get_response", owner, topic, response_id)
            if saved["state"] == "succeeded":
                # A successful DB commit may have been followed by a stale-response check.
                # Do not turn that rejection into an unchecked replay of the audit record.
                raise AnswerError(code) from None
            return saved
        finally:
            self._slot.release()

    async def _resolve(self, owner, topic, snapshot, bundle):
        ids = [r["chunk_id"] for r in bundle.evidence]
        checked = await asyncio.to_thread(self.search.resolve, owner, topic, snapshot, ids)
        rows = {r["chunk_id"]: r for r in checked["evidence"]}
        if checked["missing_chunk_ids"] or set(rows) != set(ids):
            raise AnswerError("evidence_changed")
        for old in bundle.evidence:
            new = rows[old["chunk_id"]]
            if any(new[k] != old[k] for k in ("source_id", "version_sha256", "start")) or not new[
                "text"
            ].startswith(old["text"]):
                raise AnswerError("evidence_changed")

    async def _validated_response(self, owner, topic, response):
        """A durable receipt is history, not permission to replay obsolete answer text."""
        if response["state"] != "succeeded":
            return response
        result = response["result"]
        validate_evidence_assessment(result)
        current = await self._db("context", owner, topic, response["conversation_id"])
        if current["revision"] != result["context_revision"]:
            raise AnswerError("context_changed")
        if current["snapshot"] != result["snapshot"]:
            raise AnswerError("evidence_changed")
        citations = result["citations"]
        if citations:
            ids = list(dict.fromkeys(c["chunk_id"] for c in citations))
            try:
                checked = await asyncio.to_thread(
                    self.search.resolve, owner, topic, result["snapshot"], ids
                )
            except SearchError as exc:
                raise AnswerError(
                    "evidence_changed"
                    if exc.code == "snapshot_changed"
                    else "retrieval_unavailable"
                ) from None
            rows = {r["chunk_id"]: r for r in checked["evidence"]}
            if checked["missing_chunk_ids"] or set(rows) != set(ids):
                raise AnswerError("evidence_changed")
            for citation in citations:
                evidence = rows[citation["chunk_id"]]
                start = citation["start"] - evidence["start"]
                end = citation["end"] - evidence["start"]
                if (
                    start < 0
                    or end > len(evidence["text"])
                    or evidence["text"][start:end] != citation["quote"]
                    or any(evidence[k] != citation[k] for k in ("source_id", "version_sha256"))
                ):
                    raise AnswerError("evidence_changed")
        current = await self._db("context", owner, topic, response["conversation_id"])
        if current["revision"] != result["context_revision"]:
            raise AnswerError("context_changed")
        if current["snapshot"] != result["snapshot"]:
            raise AnswerError("evidence_changed")
        return response

    @staticmethod
    def _error_code(exc, dispatched):
        allowed = {
            "provider_not_configured",
            "context_changed",
            "evidence_changed",
            "invalid_model_answer",
            "invalid_provider_response",
            "provider_outcome_unknown",
            "provider_unavailable",
            "invalid_context",
            "invalid_evidence",
            "retrieval_unavailable",
        }
        if isinstance(exc, AnswerError) and exc.code in allowed:
            return exc.code
        if isinstance(exc, SearchError):
            return "evidence_changed" if exc.code == "snapshot_changed" else "retrieval_unavailable"
        # Never persist a provider/DB exception string; receipt details belong in the ledger.
        if getattr(exc, "code", None) in {
            "provider_outcome_unknown",
            "invalid_provider_response",
            "provider_unavailable",
        }:
            return exc.code
        return "provider_outcome_unknown" if dispatched else "operation_failed"
