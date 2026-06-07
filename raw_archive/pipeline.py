"""
Raw Archive injection pipeline.

Two entry points:
  1. build_injection()         — automatic pre-injection into user messages
  2. execute_tool_search()     — model-initiated tool call

Both follow the same flow:
  FTS search → read centered context → DS summary/rerank → format output
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Any, Optional

logger = logging.getLogger(__name__)


# ── Data types ───────────────────────────────────────────────

@dataclass
class InjectionResult:
    context_text: Optional[str] = None
    trace: dict[str, Any] = field(default_factory=dict)

    @property
    def injected(self) -> bool:
        return bool(self.context_text)


# ── Formatting helpers ───────────────────────────────────────
# Customize _role_label() to match your application's speaker names.

def _role_label(role: str) -> str:
    if role == "user":
        return "User"
    if role == "assistant":
        return "Assistant"
    return role or "unknown"


def _message_text(msg: dict[str, Any], max_chars: int = 1800) -> str:
    content = msg.get("content")
    text = ""
    if isinstance(content, str):
        text = content
    elif isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, dict) and block.get("type") == "text":
                parts.append(str(block.get("text") or ""))
        text = "".join(parts)
    else:
        text = str(content or "")
    text = text.strip()
    if len(text) > max_chars:
        return text[:max_chars].rstrip() + "\n[truncated]"
    return text


def _format_exchange(exchange: dict[str, Any], *, max_chars: int = 1800) -> str:
    lines = []
    for msg in exchange.get("messages") or []:
        label = _role_label(msg.get("role", ""))
        text = _message_text(msg, max_chars=max_chars)
        lines.append(f"- {label}: {json.dumps(text, ensure_ascii=False)}")
    return "\n".join(lines)


def _format_history_for_slm(
    payload: dict[str, Any], *, max_chars: int
) -> str:
    """Format centered context exchanges for the DS summary prompt."""
    parts = []
    total = 0
    for idx, exchange in enumerate(payload.get("exchanges") or [], start=1):
        is_center = bool(exchange.get("is_center"))
        marker = " [CENTER_MATCHED_EXCHANGE]" if is_center else ""
        header = f"Turn {idx}{marker} time={exchange.get('time') or 'unknown'}"
        body = _format_exchange(exchange, max_chars=1400)
        if is_center:
            block = (
                "<center_matched_exchange>\n"
                + header + "\n" + body
                + "\n</center_matched_exchange>"
            )
        else:
            block = header + "\n" + body
        if total + len(block) + 2 > max_chars:
            break
        parts.append(block)
        total += len(block) + 2
    return "\n\n".join(parts)


# ── Injection formatters ─────────────────────────────────────

def format_auto_context(
    kept_items: list[dict[str, Any]],
    context_by_message_id: dict[str, dict[str, Any]],
    *,
    max_injected: int,
    max_context_chars: int,
) -> Optional[str]:
    """Format kept hits as an <raw_archive_context> block for auto-injection."""
    selected = kept_items[:max_injected]
    if not selected:
        return None

    parts = [
        "<raw_archive_context>",
        "The following historical chat excerpt was automatically retrieved "
        "based on the current user message.",
        "It is not part of the live conversation. Use it only as reference "
        "for understanding the current request.",
        "The surrounding context summary may be incomplete; it only covers "
        "the retrieved window around the matched exchange.",
        "The current user message always takes precedence.",
        "",
    ]
    total = sum(len(p) + 1 for p in parts)

    for idx, item in enumerate(selected, start=1):
        mid = str(item.get("message_id") or "")
        ctx = context_by_message_id.get(mid) or {}
        center = ctx.get("center_exchange") or {}
        center_time = center.get("time") or item.get("timestamp") or "unknown"
        summary = str(item.get("context_summary") or "").strip()
        exact = _format_exchange(center, max_chars=1800).strip()
        if not exact:
            continue
        block_parts = [
            f"Archive hit {idx}:",
            f"[archive time: {center_time}]",
            "",
            "Context summary around the matched exchange:",
            summary or "No additional relevant surrounding context was found.",
            "",
            "Exact matched exchange:",
            exact,
        ]
        block = "\n".join(block_parts)
        if total + len(block) + len("</raw_archive_context>") + 2 > max_context_chars:
            break
        parts.append(block)
        parts.append("")
        total += len(block) + 2

    if len(parts) <= 6:
        return None
    parts.append("</raw_archive_context>")
    return "\n".join(parts).strip()


def format_tool_result(
    kept_items: list[dict[str, Any]],
    context_by_message_id: dict[str, dict[str, Any]],
    *,
    max_results: int,
    max_context_chars: int,
) -> str:
    """Format kept hits as a <raw_archive_tool_result> block for tool calls."""
    selected = kept_items[:max_results]
    if not selected:
        return (
            "<raw_archive_tool_result>\n"
            "No relevant historical chat excerpt was found for this query.\n"
            "</raw_archive_tool_result>"
        )

    parts = [
        "<raw_archive_tool_result>",
        "Historical chat excerpts retrieved for the model's explicit tool call.",
        "The surrounding context summaries may be incomplete; use them only "
        "as reference.",
        "The current user message always takes precedence.",
        "",
    ]
    total = sum(len(p) + 1 for p in parts)

    for idx, item in enumerate(selected, start=1):
        mid = str(item.get("message_id") or "")
        ctx = context_by_message_id.get(mid) or {}
        center = ctx.get("center_exchange") or {}
        center_time = center.get("time") or item.get("timestamp") or "unknown"
        summary = str(item.get("context_summary") or "").strip()
        exact = _format_exchange(center, max_chars=1800).strip()
        if not exact:
            continue
        block = "\n".join([
            f"Result {idx}:",
            f"[archive time: {center_time}]",
            "",
            "Context summary around the matched exchange:",
            summary or "No additional relevant surrounding context was found.",
            "",
            "Exact matched exchange:",
            exact,
        ])
        if total + len(block) + len("</raw_archive_tool_result>") + 2 > max_context_chars:
            break
        parts.append(block)
        parts.append("")
        total += len(block) + 2

    if len(parts) <= 5:
        return (
            "<raw_archive_tool_result>\n"
            "No relevant historical chat excerpt was found for this query.\n"
            "</raw_archive_tool_result>"
        )
    parts.append("</raw_archive_tool_result>")
    return "\n".join(parts).strip()


# ── Core pipeline ────────────────────────────────────────────

async def _run_pipeline(
    *,
    query: str,
    search_intent: str,
    slm: Any,
    storage: Any,
    cfg: Any,
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    """Shared pipeline: FTS → centered context → DS summary → filter.

    Returns (kept_items, context_by_message_id).

    `slm` must have:
      - raw_archive_summarize_context(user_text, search_intent, candidate, centered_context)

    `storage` must have:
      - search(query, limit) → list[dict]
      - get_centered_context(message_id, turns_before, turns_after) → dict
    """
    candidates = await storage.search(query, limit=cfg.max_candidates)
    if not candidates:
        return [], {}

    kept: list[dict[str, Any]] = []
    context_by_message_id: dict[str, dict[str, Any]] = {}

    for cand in candidates[:cfg.max_candidates]:
        mid = str(cand.get("message_id") or "")
        if not mid:
            continue
        try:
            ctx = await storage.get_centered_context(
                mid,
                turns_before=cfg.context_turns_before,
                turns_after=cfg.context_turns_after,
            )
        except Exception:
            logger.warning(
                "failed to read centered context for %s", mid, exc_info=True
            )
            continue
        if not ctx:
            continue

        context_by_message_id[mid] = ctx
        history_text = _format_history_for_slm(ctx, max_chars=cfg.max_context_chars)

        try:
            judged = await slm.raw_archive_summarize_context(
                user_text=query,
                search_intent=search_intent,
                candidate=cand,
                centered_context=history_text,
            )
        except Exception:
            logger.warning(
                "centered summary failed for %s", mid, exc_info=True
            )
            continue

        if not judged.get("keep"):
            continue
        try:
            score = float(judged.get("score") or 0.0)
        except (TypeError, ValueError):
            score = 0.0
        if score < cfg.min_relevance_score:
            continue

        kept.append({
            "message_id": mid,
            "conversation_id": cand.get("conversation_id"),
            "timestamp": cand.get("timestamp"),
            "score": score,
            "reason": judged.get("reason"),
            "context_summary": judged.get("context_summary"),
            "matched_message_ids": judged.get("matched_message_ids") or [],
        })

    kept.sort(key=lambda item: float(item.get("score") or 0.0), reverse=True)
    return kept, context_by_message_id


# ── Entry point 1: Automatic injection ──────────────────────

async def build_injection(
    *,
    user_text: str,
    slm: Any,
    storage: Any,
    cfg: Any,
    router: Optional[dict[str, Any]] = None,
) -> InjectionResult:
    """Build a <raw_archive_context> block for automatic pre-injection.

    Call this from your chat handler after the memory router decides
    route=raw_archive.

    `slm` must have:
      - raw_archive_build_query(user_text, router) → {query, search_intent, ...}
      - raw_archive_summarize_context(...)
    """
    trace: dict[str, Any] = {
        "enabled": cfg.auto_inject_enabled,
        "triggered": False,
        "injected": False,
    }

    if not cfg.auto_inject_enabled:
        trace["skip_reason"] = "disabled"
        return InjectionResult(trace=trace)
    if slm is None or storage is None:
        trace["skip_reason"] = "missing_slm_or_storage"
        return InjectionResult(trace=trace)

    text = (user_text or "").strip()
    if not text:
        trace["skip_reason"] = "empty_user_text"
        return InjectionResult(trace=trace)

    if router is not None:
        trace["router"] = router
        if router.get("route") != "raw_archive":
            trace["skip_reason"] = "route_not_raw_archive"
            return InjectionResult(trace=trace)
    trace["triggered"] = True

    try:
        plan = await slm.raw_archive_build_query(text, router or {})
    except Exception as exc:
        logger.exception("raw archive query planning failed")
        trace.update({"skip_reason": "query_error", "error": str(exc)})
        return InjectionResult(trace=trace)

    query = str(plan.get("query") or "").strip()
    trace["query_plan"] = plan
    if not query:
        trace["skip_reason"] = "empty_query"
        return InjectionResult(trace=trace)

    kept, context_by_message_id = await _run_pipeline(
        query=query,
        search_intent=str(plan.get("search_intent") or query),
        slm=slm,
        storage=storage,
        cfg=cfg,
    )

    trace["kept"] = [
        {
            "message_id": item.get("message_id"),
            "conversation_id": item.get("conversation_id"),
            "score": item.get("score"),
            "reason": item.get("reason"),
        }
        for item in kept
    ]
    trace["kept_count"] = len(kept)
    trace["candidate_count"] = len(context_by_message_id)

    if not kept:
        trace["skip_reason"] = "no_kept_candidates"
        return InjectionResult(trace=trace)

    context_text = format_auto_context(
        kept,
        context_by_message_id,
        max_injected=cfg.max_injected,
        max_context_chars=cfg.max_context_chars,
    )
    if not context_text:
        trace["skip_reason"] = "empty_context"
        return InjectionResult(trace=trace)

    trace["injected"] = True
    trace["context_chars"] = len(context_text)
    return InjectionResult(context_text=context_text, trace=trace)


# ── Entry point 2: Model-initiated tool search ──────────────

async def execute_tool_search(
    *,
    arguments: dict[str, Any],
    slm: Any,
    storage: Any,
    cfg: Any,
) -> tuple[str, dict[str, Any]]:
    """Handle a raw_archive_search tool call from the main model.

    Returns (formatted_result_text, trace_dict).
    """
    query = str(arguments.get("query") or "").strip()
    if not query:
        return (
            "<raw_archive_tool_result>\n"
            "Missing required query.\n"
            "</raw_archive_tool_result>",
            {"route": "tool_call", "triggered": False, "skip_reason": "empty_query"},
        )

    try:
        requested = int(arguments.get("max_results") or cfg.max_injected or 2)
    except (TypeError, ValueError):
        requested = cfg.max_injected or 2
    max_results = max(1, min(5, requested))

    trace: dict[str, Any] = {
        "route": "tool_call",
        "triggered": True,
        "injected": False,
        "query_plan": {
            "query": query,
            "search_intent": str(arguments.get("reason") or query),
        },
    }

    if slm is None or storage is None:
        trace["skip_reason"] = "missing_slm_or_storage"
        return (
            "<raw_archive_tool_result>\n"
            "Raw Archive search is unavailable.\n"
            "</raw_archive_tool_result>",
            trace,
        )

    kept, context_by_message_id = await _run_pipeline(
        query=query,
        search_intent=str(arguments.get("reason") or query),
        slm=slm,
        storage=storage,
        cfg=cfg,
    )

    trace["kept"] = [
        {
            "message_id": item.get("message_id"),
            "conversation_id": item.get("conversation_id"),
            "score": item.get("score"),
            "reason": item.get("reason"),
        }
        for item in kept
    ]
    trace["kept_count"] = len(kept)

    if not kept:
        trace["skip_reason"] = "no_kept_candidates"

    result = format_tool_result(
        kept,
        context_by_message_id,
        max_results=max_results,
        max_context_chars=cfg.max_context_chars,
    )
    trace["context_chars"] = len(result)
    return result, trace
