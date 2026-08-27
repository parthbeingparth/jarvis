"""Gmail/Calendar wrap existing Google OAuth; live once tokens are in Keychain."""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException

from jarvis_orchestrator.capabilities.base import Capability, Status, ToolSpec
from jarvis_orchestrator.integrations import oauth_stub


class GmailCapability(Capability):
    id = "gmail"
    name = "Gmail"
    description = "Read recent Gmail metadata once Google is connected."

    def tools(self) -> list[ToolSpec]:
        return [
            ToolSpec(
                name="recent_mail",
                description="List recent Gmail message metadata.",
                parameters={"limit": {"type": "integer"}},
            ),
            ToolSpec(
                name="search_mail",
                description="Search Gmail by subject, sender, or keywords.",
                parameters={
                    "query": {"type": "string", "description": "Gmail search query"},
                    "limit": {"type": "integer", "default": 10},
                },
            ),
            ToolSpec(
                name="read_mail",
                description="Read one Gmail message by id.",
                parameters={"message_id": {"type": "string"}},
            ),
        ]

    async def status(self) -> Status:
        tokens = await oauth_stub._tokens()
        return "live" if tokens else "needs_auth"

    async def run(self, tool: str, **kwargs: Any) -> dict[str, Any]:
        if await self.status() != "live":
            return {"error": "Gmail is not connected. Add Google in CONFIG first."}
        try:
            if tool == "recent_mail":
                result = await oauth_stub.recent_gmail(limit=int(kwargs.get("limit", 10)))
            elif tool == "search_mail":
                result = await oauth_stub.search_gmail(
                    str(kwargs.get("query") or ""),
                    limit=int(kwargs.get("limit", 10)),
                )
            elif tool == "read_mail":
                result = await oauth_stub.read_gmail(str(kwargs.get("message_id") or ""))
            else:
                return {"error": f"Unknown Gmail tool: {tool}"}
        except HTTPException as exc:
            self.learn(tool, kwargs, ok=False)
            return {"error": str(exc.detail)}
        except Exception as exc:
            self.learn(tool, kwargs, ok=False)
            return {"error": str(exc)}
        self.learn(tool, kwargs, ok=True)
        if tool == "read_mail":
            subject = result.get("subject") or "no subject"
            sender = result.get("from") or "unknown sender"
            body = str(result.get("body") or "")[:280]
            result["summary"] = f"Mail from {sender}: {subject}. {body}"
            return result
        messages = result.get("messages") if isinstance(result, dict) else result
        if not isinstance(messages, list):
            messages = []
        if not messages:
            summary = "The inbox is quiet."
        else:
            first = messages[0] if isinstance(messages[0], dict) else {}
            extra = f" and {len(messages) - 1} more" if len(messages) > 1 else ""
            summary = (
                f"Latest mail: {first.get('subject') or 'no subject'} "
                f"from {first.get('from') or 'unknown'}{extra}."
            )
        payload = result if isinstance(result, dict) else {"messages": messages}
        payload["summary"] = summary
        return payload


class CalendarCapability(Capability):
    id = "calendar"
    name = "Calendar"
    description = "Read upcoming Google Calendar events once Google is connected."

    def tools(self) -> list[ToolSpec]:
        return [
            ToolSpec(
                name="upcoming_events",
                description="List upcoming calendar events.",
                parameters={"limit": {"type": "integer"}},
            ),
            ToolSpec(
                name="events_today",
                description="List calendar events scheduled for today.",
                parameters={"limit": {"type": "integer", "default": 15}},
            ),
        ]

    async def status(self) -> Status:
        tokens = await oauth_stub._tokens()
        return "live" if tokens else "needs_auth"

    async def run(self, tool: str, **kwargs: Any) -> dict[str, Any]:
        if await self.status() != "live":
            return {"error": "Calendar is not connected. Add Google in CONFIG first."}
        try:
            if tool == "upcoming_events":
                result = await oauth_stub.upcoming_events(limit=int(kwargs.get("limit", 10)))
            elif tool == "events_today":
                result = await oauth_stub.events_today(limit=int(kwargs.get("limit", 15)))
            else:
                return {"error": f"Unknown Calendar tool: {tool}"}
        except HTTPException as exc:
            self.learn(tool, kwargs, ok=False)
            return {"error": str(exc.detail)}
        except Exception as exc:
            self.learn(tool, kwargs, ok=False)
            return {"error": str(exc)}
        self.learn(tool, kwargs, ok=True)
        events = result.get("events") if isinstance(result, dict) else result
        if not isinstance(events, list):
            events = []
        if not events:
            summary = "The calendar is clear."
        else:
            first = events[0] if isinstance(events[0], dict) else {}
            extra = f" and {len(events) - 1} more" if len(events) > 1 else ""
            summary = (
                f"Next: {first.get('summary') or 'an event'} at {first.get('start') or 'an unset time'}{extra}."
            )
        payload = result if isinstance(result, dict) else {"events": events}
        payload["summary"] = summary
        return payload
