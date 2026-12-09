"""Background job that nudges contacts who stopped answering and sends the closing message to threads inactive for a day."""

from __future__ import annotations

import asyncio
import logging
import os
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
from starlette.concurrency import run_in_threadpool

from agent_backend import ghl_calendar
from agent_backend.channels.ghl.client import (
    send_ghl_message_async,
)
from agent_backend.channels.ghl.config import (
    CompiledAgentGhlConfig,
    _closing_message_text,
    _follow_up_text,
    _reminder_text,
)
from agent_backend.channels.ghl.text import normalize_channel
from agent_backend.date_formatting import format_booking_time, format_full_date
from agent_backend.persistence.postgres import (
    claim_appointment_reminder,
    claim_conversations_needing_closing_message,
    claim_conversations_needing_follow_up,
    get_contact_conversation,
    mark_closing_message_sent,
    release_appointment_reminder,
    reset_closing_message_claim,
    reset_follow_up_claim,
)


async def run_closing_sweep_once(cfg: CompiledAgentGhlConfig) -> int:
    """One pass: find every thread of `cfg.slug` sitting at 23:45+ of inactivity with no closing message sent yet for this window, and send one.

    Module-level (not a closure inside build_compiled_agent_router) so it's directly testable/callable without spinning up the router.

    Deliberately bypasses the compiled graph entirely -- there's no new
    user message to run it against, and the message is intentionally
    generic (see CompiledAgentGhlConfig.closing_message's own docstring),
    so a direct send_ghl_message_async call is simpler and correct.

    Returns how many closing messages were actually sent (tests read this;
    production code doesn't need to).
    """
    logger = logging.getLogger(f"compiled_runner.ghl_endpoint.{cfg.slug}")
    # Atomically claim candidates to avoid duplicate sends across processes
    candidates = await run_in_threadpool(
        claim_conversations_needing_closing_message, cfg.slug, cfg.closing_message_lookback_days
    )
    sent = 0
    for row in candidates:
        thread_id = row["thread_id"]
        try:
            # If conversation was widget and the agent is configured
            # to redirect, send closing message via WhatsApp (2026-09-30)
            reply_channel = row.get("channel")
            if cfg.redirect_widget_to_whatsapp:
                ch = normalize_channel(reply_channel)
                if ch in {"LIVE_CHAT", "WEBCHAT", "TYPE_WEBCHAT"}:
                    reply_channel = "WHATSAPP"

            # Send directly; if GHL rejects (e.g., missing contact/conversation),
            # we'll catch the error and release the claim below.
            await send_ghl_message_async(
                contact_id=row["contact_id"],
                message=_closing_message_text(cfg, row.get("preferred_language")),
                channel=reply_channel,
                exec_id=f"{cfg.slug}:closing:{thread_id}",
                config=cfg.ghl_client_config(),
                location_id=row["location_id"],
                logger=logger,
            )
            logger.info("[%s] Closing message sent after ~24h of inactivity.", thread_id)
            sent += 1
        except httpx.HTTPStatusError as exc:
            code = exc.response.status_code if exc.response is not None else None
            canonical = None
            try:
                canonical = (exc.response.json() if exc.response is not None else {}).get("canonicalCode")
            except Exception:
                canonical = None
            if code == 400 and canonical == "CONVERSATIONS_CONTACT_NOT_FOUND":
                logger.warning(
                    "[%s] Skipping closing message: contact not found (400, canonical=%s).",
                    thread_id,
                    canonical,
                )
                # Do not retry this window: mark as sent to suppress future picks
                try:
                    await run_in_threadpool(
                        mark_closing_message_sent, cfg.slug, row["location_id"], row["contact_id"]
                    )
                except Exception:
                    logger.warning(
                        "[%s] Failed to mark closing message sent after contact-missing (non-fatal).",
                        thread_id,
                        exc_info=True,
                    )
            else:
                logger.error("[%s] Failed to send closing message.", thread_id, exc_info=True)
                # Allow a future sweep to retry: clear claim
                try:
                    await run_in_threadpool(
                        reset_closing_message_claim, cfg.slug, row["location_id"], row["contact_id"]
                    )
                except Exception:
                    logger.warning(
                        "[%s] Failed to reset closing message claim after send error (non-fatal).",
                        thread_id,
                        exc_info=True,
                    )
        except Exception:
            logger.error("[%s] Failed to send closing message.", thread_id, exc_info=True)
            try:
                await run_in_threadpool(
                    reset_closing_message_claim, cfg.slug, row["location_id"], row["contact_id"]
                )
            except Exception:
                logger.warning(
                    "[%s] Failed to reset closing message claim after send error (non-fatal).",
                    thread_id,
                    exc_info=True,
                )
    return sent


async def run_follow_up_sweep_once(cfg: CompiledAgentGhlConfig) -> int:
    """One pass of the nudges: message the contacts who stopped answering before the conversation ended.

    Goes through the configured follow-ups from the longest silence to the shortest, so a contact who is already
    past a later one (the sweep was down) gets only that one, not both. Each follow-up goes out once per silence
    (the contact's next message starts over) and never to a conversation sitting in a terminal node.

    Returns:
        How many nudges were sent.
    """
    logger = logging.getLogger(f"compiled_runner.ghl_endpoint.{cfg.slug}")
    sent = 0
    for step in range(len(cfg.follow_ups) - 1, -1, -1):
        follow_up = cfg.follow_ups[step]
        rows = await run_in_threadpool(
            claim_conversations_needing_follow_up,
            cfg.slug,
            step,
            follow_up.after,
            cfg.closing_message_lookback_days,
            cfg.terminal_states,
        )
        for row in rows:
            thread_id = row["thread_id"]
            reply_channel = row.get("channel")
            if cfg.redirect_widget_to_whatsapp and normalize_channel(reply_channel) in {
                "LIVE_CHAT",
                "WEBCHAT",
                "TYPE_WEBCHAT",
            }:
                reply_channel = "WHATSAPP"
            try:
                await send_ghl_message_async(
                    contact_id=row["contact_id"],
                    message=_follow_up_text(follow_up, row.get("preferred_language")),
                    channel=reply_channel,
                    exec_id=f"{cfg.slug}:follow_up{step + 1}:{thread_id}",
                    config=cfg.ghl_client_config(),
                    location_id=row["location_id"],
                    logger=logger,
                )
                logger.info("[%s] Follow-up %d sent after %s of silence.", thread_id, step + 1, follow_up.after)
                sent += 1
            except Exception:
                logger.error("[%s] Failed to send follow-up %d.", thread_id, step + 1, exc_info=True)
                try:
                    await run_in_threadpool(
                        reset_follow_up_claim, cfg.slug, row["location_id"], row["contact_id"], step
                    )
                except Exception:
                    logger.warning("[%s] Failed to release the follow-up claim (non-fatal).", thread_id, exc_info=True)
    return sent


REMINDER_WINDOW = timedelta(hours=1, minutes=30)
"""A reminder goes out when the appointment is at most this much closer than its notice (or the sweep was down)."""


def _parse_time(value: object) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _contact_timezone(row: dict, default: str) -> ZoneInfo:
    """The time zone the contact gave while scheduling (kept in the conversation), or the default."""
    summary = row.get("slots_summary") or {}
    for key, value in summary.items():
        if key.endswith("user_timezone") and isinstance(value, str) and value.strip():
            try:
                return ZoneInfo(value.strip())
            except Exception:
                break
    return ZoneInfo(default)


def _reminder_message(template: str, name: str, start: datetime, language: str | None) -> str:
    first_name = (name or "").strip().split(" ")[0]
    if not first_name:
        template = template.replace(" {name}", "").replace("{name}", "")
    return (
        template.replace("{name}", first_name)
        .replace("{date}", format_full_date(start, language or "es"))
        .replace("{time}", format_booking_time(start, language or "es"))
    )


async def run_appointment_reminder_sweep_once(cfg: CompiledAgentGhlConfig) -> int:
    """One pass of the reminders: message the contacts whose appointment is about to start.

    Lists the appointments of the configured calendar in the coming days and, for each reminder (for example 48 h and
    24 h before), messages the contact once. A cancelled appointment is not reminded; a rescheduled one is reminded
    again for its new time; an appointment booked too late for a reminder (it was made when that notice had already
    passed) never gets it. Only contacts who talked to this agent are reminded (the conversation gives their
    language, name and time zone).

    Returns:
        How many reminders were sent.
    """
    reminders = cfg.appointment_reminders
    if reminders is None or not reminders.reminders:
        return 0
    logger = logging.getLogger(f"compiled_runner.ghl_endpoint.{cfg.slug}")
    calendar_id = os.getenv(reminders.calendar_id_env, "").strip()
    location_id = os.getenv(reminders.location_id_env, "").strip()
    client_config = cfg.ghl_client_config()
    if not (calendar_id and location_id and client_config.token):
        logger.warning("Appointment reminders skipped: calendar, location or token missing in the environment.")
        return 0
    now = datetime.now(UTC)
    longest = max(item.before for item in reminders.reminders)
    try:
        data = await ghl_calendar.list_events(
            client_config.token, location_id, calendar_id, now, now + longest + REMINDER_WINDOW
        )
    except Exception:
        logger.error("Could not list the appointments to remind.", exc_info=True)
        return 0
    sent = 0
    for event in data.get("events", []) if isinstance(data, dict) else []:
        status = str(event.get("appointmentStatus", event.get("status", ""))).lower()
        event_id = str(event.get("id") or "")
        contact_id = str(event.get("contactId") or event.get("contact_id") or "")
        raw_start = event.get("startTime") or event.get("start_time")
        start = _parse_time(raw_start)
        if status in {"cancelled", "canceled", "noshow", "no_show", "invalid"} or not (event_id and contact_id and start):
            continue
        booked_at = _parse_time(event.get("dateAdded")) if event.get("dateAdded") else None
        until = start - now
        for item in reminders.reminders:
            if not (item.before - REMINDER_WINDOW < until <= item.before):
                continue
            if booked_at is not None and booked_at > start - item.before:
                continue  # booked after this notice had passed: the reminder makes no sense
            row = await run_in_threadpool(get_contact_conversation, cfg.slug, contact_id)
            if row is None:
                continue
            minutes = int(item.before.total_seconds() // 60)
            if not await run_in_threadpool(claim_appointment_reminder, cfg.slug, event_id, str(raw_start), minutes):
                continue
            language = row.get("preferred_language")
            local_start = start.astimezone(_contact_timezone(row, reminders.default_timezone))
            try:
                await send_ghl_message_async(
                    contact_id=contact_id,
                    message=_reminder_message(
                        _reminder_text(item, language), row.get("contact_name") or "", local_start, language
                    ),
                    channel="WHATSAPP",
                    exec_id=f"{cfg.slug}:reminder{minutes}:{event_id}",
                    config=client_config,
                    location_id=row.get("location_id") or location_id,
                    logger=logger,
                )
                logger.info("[%s] Reminder %d min before the appointment sent to %s.", event_id, minutes, contact_id)
                sent += 1
            except Exception:
                logger.error("[%s] Failed to send the %d min reminder.", event_id, minutes, exc_info=True)
                await run_in_threadpool(release_appointment_reminder, cfg.slug, event_id, str(raw_start), minutes)
    return sent


async def _closing_sweep_loop(cfg: CompiledAgentGhlConfig) -> None:
    logger = logging.getLogger(f"compiled_runner.ghl_endpoint.{cfg.slug}")
    interval_seconds = float(os.getenv("CLOSING_MESSAGE_SWEEP_INTERVAL_SECONDS", "300"))
    startup_delay = float(os.getenv("CLOSING_MESSAGE_SWEEP_STARTUP_DELAY_SECONDS", "10"))
    # Give the app a brief window to handle first user messages on cold start
    # before the sweep kicks in (avoids contention in serverless environments).
    if startup_delay > 0:
        try:
            await asyncio.sleep(startup_delay)
        except asyncio.CancelledError:
            return
    while True:
        try:
            await run_follow_up_sweep_once(cfg)
            await run_closing_sweep_once(cfg)
            await run_appointment_reminder_sweep_once(cfg)
        except Exception:
            logger.error("Closing-message sweep iteration failed.", exc_info=True)
        await asyncio.sleep(interval_seconds)
