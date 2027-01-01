"""Human-in-the-loop approval storage, Telegram approval cards, and callbacks.

Security properties:
- Approval rows store the immutable tool name, arguments, requestState, and
  allowed choices in the database (`approvals.payload`). Callback data carries
  ONLY `(approval_id, choice_index)` — never executable arguments.
- Callbacks verify the pressing Telegram account is logged in AND maps to the
  exact `Approval.user_id` that created the request, in the same chat.
- Approvals are single-use: an atomic `UPDATE ... WHERE status='pending'`
  claims the row before execution so double-clicks / replays cannot run twice.
- Execution always resolves a FRESH OAuth token for `approval.user_id` from the
  database (`get_connection` refreshes if needed) — tokens are never stored in
  `Approval.payload` and never trusted from user input.
- Deny choices never call the MCP tool; they simply close the request locally.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import update as sa_update
from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from telegram_bot.core.database import AsyncSessionLocal
from telegram_bot.integrations.mcp.client import (
    call_mcp_tool,
    deep_copy_args,
    mcp_session,
    strip_markdown,
)
from telegram_bot.integrations.mcp.config import tool_scopes_granted
from telegram_bot.integrations.mcp.connections import get_connection
from telegram_bot.models.approval import Approval
from telegram_bot.services.auth_service import get_telegram_session
from telegram_bot.services.conversation_service import (
    get_or_create_conversation,
    save_message,
)

logger = logging.getLogger(__name__)

APPROVAL_TTL = timedelta(minutes=10)
CALLBACK_PATTERN = r"^mcpappr:"
_CALLBACK_RE = re.compile(r"^mcpappr:(\d+):(\d+)$")

_LABELS = {
    "ALLOW_ONCE": "✅ Allow once",
    "DENY_ONCE": "🚫 Don't allow",
    "ALLOW_TOOL_ALWAYS": "Always allow this tool",
    "ALLOW_AUDIENCE_ALWAYS": "Always allow for these recipients",
    "ALLOW_RESOURCE_ALWAYS": "Always allow for this item",
    "ALLOW_OWNER_ALWAYS": "Always allow for this owner",
}

_ACTION_LABELS = {
    "gmail.create_draft": "Gmail — create draft",
    "gmail.update_draft": "Gmail — update draft",
    "gmail.send_message": "Gmail — send email",
    "gmail.reply": "Gmail — reply to email",
    "gmail.forward": "Gmail — forward email",
    "gmail.trash_message": "Gmail — trash email",
    "gmail.trash_thread": "Gmail — trash thread",
    "calendar.create_event": "Google Calendar — create event",
    "calendar.update_event": "Google Calendar — update event",
    "calendar.delete_event": "Google Calendar — delete event",
    "calendar.respond_to_event": "Google Calendar — respond to event",
    "notion.create_page": "Notion — create page",
    "notion.update_page": "Notion — update page",
}


def _action_label(server_name: str, tool_name: str) -> str:
    return _ACTION_LABELS.get(f"{server_name}.{tool_name}", f"{server_name}.{tool_name}")


def build_approval_keyboard(
    approval_id: int, options: list[dict[str, str]]
) -> InlineKeyboardMarkup:
    indexed = list(enumerate(options or []))

    primary_idx = next(
        (i for i, o in indexed if o.get("value") == "ALLOW_ONCE"),
        next(
            (i for i, o in indexed if not str(o.get("value", "")).startswith("DENY")),
            None,
        ),
    )
    deny_idx = next(
        (i for i, o in indexed if o.get("value") == "DENY_ONCE"),
        next(
            (i for i, o in indexed if str(o.get("value", "")).startswith("DENY")),
            None,
        ),
    )

    def button(i: int) -> InlineKeyboardButton:
        opt = options[i]
        val = str(opt.get("value", ""))
        text = _LABELS.get(val, str(opt.get("label") or val))[:36]
        return InlineKeyboardButton(text, callback_data=f"mcpappr:{approval_id}:{i}")

    rows: list[list[InlineKeyboardButton]] = []
    first_row: list[InlineKeyboardButton] = []
    if primary_idx is not None:
        first_row.append(button(primary_idx))
    if deny_idx is not None and deny_idx != primary_idx:
        first_row.append(button(deny_idx))
    if first_row:
        rows.append(first_row)

    for i, _opt in indexed:
        if i not in {primary_idx, deny_idx}:
            rows.append([button(i)])

    return InlineKeyboardMarkup(rows)


def format_approval_text(payload: dict[str, Any]) -> str:
    label = payload.get("action_label") or "Action"
    message = (payload.get("message") or "Confirm this action.").strip()
    question = (payload.get("question_title") or "Confirm this action?").strip()
    max_msg = max(500, 3400 - len(question))
    if len(message) > max_msg:
        message = message[:max_msg] + "…"
    return (
        f"🔐 Approval required — {label}\n\n"
        f"{message}\n\n"
        f"{question}\n"
        "Tap a button below to decide (valid for 10 minutes)."
    )


async def create_and_send_telegram_approval(
    *,
    bot: Any,
    chat_id: int,
    user_id: int,
    server_name: str,
    url: str,
    provider: str,
    tool_name: str,
    arguments: dict[str, Any],
    elicitation: dict[str, Any],
) -> int | None:
    """Persist an immutable pending approval and send its Telegram card."""
    payload: dict[str, Any] = {
        "server_name": server_name,
        "url": url,
        "provider": provider,
        "tool_name": tool_name,
        "arguments": deep_copy_args(arguments),
        "request_state": elicitation.get("request_state"),
        "request_key": elicitation.get("request_key"),
        "decision_field": elicitation.get("decision_field"),
        "message": elicitation.get("message"),
        "question_title": elicitation.get("question_title"),
        "options": list(elicitation.get("options") or []),
        "chat_id": chat_id,
        "telegram_message_id": None,
        "action_label": _action_label(server_name, tool_name),
    }

    async with AsyncSessionLocal() as db:
        approval = Approval(
            user_id=user_id,
            action_type=f"mcp.{server_name}.{tool_name}"[:100],
            payload=payload,
            status="pending",
            expires_at=datetime.now(timezone.utc) + APPROVAL_TTL,
        )
        db.add(approval)
        await db.commit()
        await db.refresh(approval)
        approval_id = int(approval.id)

    try:
        sent = await bot.send_message(
            chat_id=chat_id,
            text=format_approval_text(payload),
            reply_markup=build_approval_keyboard(approval_id, payload["options"]),
        )
    except Exception:
        logger.exception(
            "Failed to send approval card for approval_id=%s to chat_id=%s",
            approval_id,
            chat_id,
        )
        async with AsyncSessionLocal() as db:
            row = await db.get(Approval, approval_id)
            if row is not None:
                row.status = "failed"
                await db.commit()
        return None

    async with AsyncSessionLocal() as db:
        row = await db.get(Approval, approval_id)
        if row is not None:
            row.payload = {**payload, "telegram_message_id": sent.message_id}
            await db.commit()

    return approval_id


async def _set_status(approval_id: int, status: str) -> None:
    async with AsyncSessionLocal() as db:
        row = await db.get(Approval, approval_id)
        if row is not None:
            row.status = status
            await db.commit()


async def _record_conversation_note(user_id: int, content: str) -> None:
    try:
        async with AsyncSessionLocal() as db:
            conv = await get_or_create_conversation(db, user_id=user_id)
            await save_message(
                db,
                conv.id,
                role="assistant",
                content=content,
            )
    except Exception:
        logger.exception("Failed to record approval outcome for user_id=%s", user_id)


def _extract_view_url(text: str) -> str | None:
    try:
        data = json.loads(text)
    except Exception:
        data = None

    def find_url(node: Any) -> str | None:
        if isinstance(node, dict):
            for k, v in node.items():
                if k == "viewUrl" and isinstance(v, str) and v.startswith("http"):
                    return v
            for v in node.values():
                found = find_url(v)
                if found:
                    return found
        elif isinstance(node, list):
            for item in node:
                found = find_url(item)
                if found:
                    return found
        return None

    if data is not None:
        found = find_url(data)
        if found:
            return found
    m = re.search(r'"viewUrl"\s*:\s*"(https?://[^"]+)"', text or "")
    return m.group(1) if m else None


def _result_preview(text: str, limit: int = 1200) -> str:
    try:
        data = json.loads(text)
        compact = json.dumps(data, ensure_ascii=False, indent=2)
    except Exception:
        compact = text or ""
    if len(compact) > limit:
        compact = compact[:limit] + "…"
    return compact


async def _safe_edit_or_send(
    query: Any, context: Any, chat_id: int | None, text: str, reply_markup=None
) -> None:
    try:
        await query.edit_message_text(text=text, reply_markup=reply_markup)
        return
    except Exception as exc:
        logger.debug("Could not edit approval message (%s); sending new one.", type(exc).__name__)
    target_chat = chat_id or (query.message.chat.id if query.message else None)
    if target_chat is not None:
        await context.bot.send_message(
            chat_id=target_chat, text=text, reply_markup=reply_markup
        )


async def handle_approval_callback(update: Any, context: Any) -> None:
    query = update.callback_query
    if query is None:
        return

    tg_user = query.from_user
    if tg_user is None:
        await query.answer("Unauthorized.", show_alert=True)
        return

    match = _CALLBACK_RE.match(query.data or "")
    if not match:
        await query.answer("Invalid approval action.")
        return
    approval_id, choice_idx = int(match.group(1)), int(match.group(2))

    async with AsyncSessionLocal() as db:
        session = await get_telegram_session(db, tg_user.id)
        if session is None:
            await query.answer("Please /login to your account first.", show_alert=True)
            return
        clicker_user_id = session.user_id

        approval = await db.get(Approval, approval_id)
        if approval is None:
            await query.answer("Approval request not found.", show_alert=True)
            return
        if approval.user_id != clicker_user_id:
            await query.answer(
                "You can only approve your own action requests.", show_alert=True
            )
            return
        if approval.status != "pending":
            await query.answer(f"This request was already {approval.status}.")
            return

        expires_at = approval.expires_at
        if expires_at is not None:
            if expires_at.tzinfo is None:
                expires_at = expires_at.replace(tzinfo=timezone.utc)
            if expires_at < datetime.now(timezone.utc):
                approval.status = "expired"
                await db.commit()
                payload_exp = dict(approval.payload or {})
                await _safe_edit_or_send(
                    query,
                    context,
                    payload_exp.get("chat_id"),
                    f"⌛ Approval expired — {payload_exp.get('action_label', 'Action')}\n\n"
                    "Nothing was executed. Ask me again to start a new request.",
                )
                await query.answer("This approval expired.", show_alert=True)
                return

        # Atomic single-use claim (prevents double-click / replay execution).
        claim = await db.execute(
            sa_update(Approval)
            .where(
                Approval.id == approval_id,
                Approval.user_id == clicker_user_id,
                Approval.status == "pending",
            )
            .values(status="processing")
        )
        await db.commit()
        if claim.rowcount != 1:
            await query.answer("This request is already being processed.")
            return

        approval_row = await db.get(Approval, approval_id)
        user_id = approval_row.user_id
        payload = dict(approval_row.payload or {})

    chat_id = payload.get("chat_id")
    action_label = payload.get("action_label") or payload.get("tool_name") or "Action"
    options = payload.get("options") or []
    short_msg = (payload.get("message") or "").strip()[:900]

    if choice_idx < 0 or choice_idx >= len(options):
        await _set_status(approval_id, "pending")
        await query.answer("Invalid option.")
        return

    chosen = options[choice_idx]
    value = str(chosen.get("value", ""))
    choice_label = str(chosen.get("label") or value)

    # --------------------------------------------------
    # DENY: never call MCP — close locally.
    # --------------------------------------------------
    if value.startswith("DENY"):
        await _set_status(approval_id, "denied")
        await query.answer("Declined")
        await _safe_edit_or_send(
            query,
            context,
            chat_id,
            f"🚫 Declined — {action_label}\n\n"
            "You chose not to allow this action. Nothing was executed.\n\n"
            f"{short_msg}",
        )
        await _record_conversation_note(
            user_id,
            f"[Action approval #{approval_id} ({action_label}): user DECLINED. "
            "The action was NOT executed. Do not claim it ran.]",
        )
        return

    # --------------------------------------------------
    # ALLOW: execute the exact stored call with fresh user token.
    # --------------------------------------------------
    await query.answer(f"{choice_label} — processing…")
    await _safe_edit_or_send(
        query,
        context,
        chat_id,
        f"⏳ Executing — {action_label} ({choice_label})…",
    )

    provider = payload.get("provider") or (
        "notion" if payload.get("server_name") == "notion" else "google"
    )
    server_name = payload.get("server_name") or ("notion" if provider == "notion" else "gmail")
    tool_name = payload.get("tool_name") or ""
    connect_cmd = f"/connect {server_name}" if server_name in ("gmail", "calendar", "notion") else "/connect"

    async with AsyncSessionLocal() as db:
        try:
            conn = await get_connection(db, user_id=user_id, provider=provider)
        except Exception as exc:
            logger.warning("Approval %s credential refresh failed: %s", approval_id, exc)
            conn = None

    if not conn or not conn.get("access_token"):
        await _set_status(approval_id, "failed")
        text = (
            f"❌ Could not execute — {action_label}\n\n"
            f"Your {provider} connection is no longer available. Run {connect_cmd} "
            "to reconnect, then ask me again."
        )
        await _safe_edit_or_send(query, context, chat_id, text)
        await _record_conversation_note(
            user_id,
            f"[Action approval #{approval_id} ({action_label}) FAILED: {provider} not connected.]",
        )
        return

    if not tool_scopes_granted(server_name, tool_name, conn.get("scopes")):
        await _set_status(approval_id, "failed")
        text = (
            f"❌ Missing permission — {action_label}\n\n"
            f"Your current authorization lacks the required {server_name} OAuth scope. "
            f"Run {connect_cmd} to grant it, then ask me again."
        )
        await _safe_edit_or_send(query, context, chat_id, text)
        await _record_conversation_note(
            user_id,
            f"[Action approval #{approval_id} ({action_label}) FAILED: insufficient OAuth scope.]",
        )
        return

    request_key = payload.get("request_key")
    decision_field = payload.get("decision_field")
    if not request_key or not decision_field:
        await _set_status(approval_id, "failed")
        text = f"❌ Approval state was incomplete for {action_label}. Nothing was executed."
        await _safe_edit_or_send(query, context, chat_id, text)
        return

    prior_responses = dict(payload.get("prior_input_responses") or {})
    input_responses = {
        **prior_responses,
        request_key: {
            "action": "accept",
            "content": {decision_field: value},
        },
    }

    url = payload.get("url") or ""
    async with mcp_session(url, headers={"Authorization": f"Bearer {conn['access_token']}"}) as session_ctx:
        result = await call_mcp_tool(
            session_ctx,
            tool_name,
            payload.get("arguments") or {},
            request_state=payload.get("request_state"),
            input_responses=input_responses,
        )

    if result.get("status") == "input_required":
        # Another confirmation round requested by the server.
        new_payload = {
            **payload,
            "prior_input_responses": input_responses,
            "request_state": result.get("request_state"),
            "request_key": result.get("request_key"),
            "decision_field": result.get("decision_field"),
            "message": result.get("message"),
            "question_title": result.get("question_title"),
            "options": result.get("options") or [],
        }
        async with AsyncSessionLocal() as db:
            row = await db.get(Approval, approval_id)
            if row is not None:
                row.payload = new_payload
                row.status = "pending"
                row.expires_at = datetime.now(timezone.utc) + APPROVAL_TTL
                await db.commit()
        await _safe_edit_or_send(
            query,
            context,
            chat_id,
            format_approval_text(new_payload),
            build_approval_keyboard(approval_id, new_payload["options"]),
        )
        return

    if result.get("status") == "success":
        await _set_status(approval_id, "approved")
        result_text = result.get("text") or ""
        view_url = _extract_view_url(result_text)
        preview = strip_markdown(_result_preview(result_text, limit=1200))
        final_text = (
            f"✅ Completed — {action_label}\n\n"
            f"Approved: {choice_label}\n\n"
            f"Result:\n{preview}"
        )
        if view_url and view_url not in final_text:
            final_text += f"\n\nOpen: {view_url}"
        await _safe_edit_or_send(query, context, chat_id, final_text[:3900])
        await _record_conversation_note(
            user_id,
            f"[Action approval #{approval_id} APPROVED and EXECUTED successfully ({action_label}). "
            f"Result summary: {result_text[:1500]}]"
            + (f" Link: {view_url}" if view_url else ""),
        )
        return

    # Failure
    is_denied = bool(result.get("is_denied"))
    is_scope = bool(result.get("is_scope_error"))
    await _set_status(approval_id, "denied" if is_denied else "failed")
    err_text = (result.get("text") or "Unknown error").strip()[:900]

    if is_denied:
        final_text = (
            f"🚫 Action cancelled — {action_label}\n\n"
            f"{err_text}\n\nNothing was executed."
        )
    elif is_scope:
        final_text = (
            f"❌ Permission denied — {action_label}\n\n"
            f"{err_text}\n\n"
            f"Please run {connect_cmd} to grant the required permission, then ask me again."
        )
    else:
        final_text = f"❌ Action failed — {action_label}\n\n{err_text}"

    await _safe_edit_or_send(query, context, chat_id, final_text[:3900])
    await _record_conversation_note(
        user_id,
        f"[Action approval #{approval_id} FAILED ({action_label}). "
        f"Reason: {err_text}. The action was NOT completed.]"
        + (f" User should run {connect_cmd}." if is_scope else ""),
    )
