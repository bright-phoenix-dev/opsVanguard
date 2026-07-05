"""
OpsVanguard — Log Analytics Agent
====================================
Specialist agent for log forensics. Connects to MongoDB to parse
unstructured trace logs, extract stack traces, exception errors,
and crash timestamps using regex pattern matching.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from agents.base import BaseAgent
from config import Settings
from database.mongo_client import MongoDBClient
from observability.inspect_hooks import InspectHook

logger = logging.getLogger("opsvanguard.agents.log_analytics")

# ── Regex Patterns for Log Parsing ────────────────────────────────────

STACK_TRACE_PATTERN = re.compile(
    r"(?:at\s+[\w.$]+\([\w.]+:\d+\))|"           # Java stack traces
    r"(?:File\s+\"[^\"]+\",\s+line\s+\d+)|"       # Python tracebacks
    r"(?:^\s+at\s+.+\(.+\)$)",                     # Generic stack frames
    re.MULTILINE,
)

EXCEPTION_PATTERN = re.compile(
    r"([\w.]+(?:Exception|Error|Fault|Failure))\s*:\s*(.+?)(?:\n|$)",
    re.MULTILINE,
)

TIMESTAMP_PATTERN = re.compile(
    r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?"
)

CORRELATION_ID_PATTERN = re.compile(
    r"(?:correlation[_-]?id|request[_-]?id|trace[_-]?id)\s*[:=]\s*([a-zA-Z0-9\-_]+)",
    re.IGNORECASE,
)


class LogAnalyticsAgent(BaseAgent):
    """
    Specialist agent for parsing and analyzing application logs.
    Exposes tools for searching error logs, parsing stack traces,
    and aggregating error frequencies.
    """

    def __init__(
        self,
        settings: Settings,
        inspect_hook: InspectHook,
        mongo_client: MongoDBClient,
    ) -> None:
        super().__init__(settings, inspect_hook)
        self._mongo = mongo_client

        # Register tool functions
        self.register_tool("search_error_logs", self._search_error_logs)
        self.register_tool("parse_stack_traces", self._parse_stack_traces)
        self.register_tool("get_error_frequency", self._get_error_frequency)

    @property
    def name(self) -> str:
        return "LogAnalyticsAgent"

    @property
    def system_prompt(self) -> str:
        return (
            "You are an expert Log Forensics Analyst specializing in distributed systems. "
            "Your role is to analyze application logs, identify error patterns, parse stack traces, "
            "and pinpoint the root cause of infrastructure incidents.\n\n"
            "You have access to the following tools:\n"
            "1. search_error_logs — Search the log repository for entries matching a pattern\n"
            "2. parse_stack_traces — Extract structured data from raw log messages\n"
            "3. get_error_frequency — Aggregate error counts by type\n\n"
            "When analyzing an incident:\n"
            "- First search for logs related to the alert\n"
            "- Parse any stack traces found to identify exception types and source locations\n"
            "- Check error frequency to understand if this is a recurring or new issue\n"
            "- Provide a clear summary of findings with specific evidence\n\n"
            "Always cite specific log entries, timestamps, and error types in your analysis."
        )

    def get_tool_definitions(self) -> List[Dict[str, Any]]:
        return [
            {
                "type": "function",
                "function": {
                    "name": "search_error_logs",
                    "description": (
                        "Search application logs in MongoDB for entries matching a regex pattern. "
                        "Returns matching log entries with timestamps, services, and error details."
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "pattern": {
                                "type": "string",
                                "description": "Regex pattern to search for in log messages (e.g., 'timeout|connection refused')",
                            },
                            "service_filter": {
                                "type": "string",
                                "description": "Optional: filter by service name (e.g., 'order-service')",
                            },
                            "limit": {
                                "type": "integer",
                                "description": "Maximum number of results to return (default: 20)",
                            },
                        },
                        "required": ["pattern"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "parse_stack_traces",
                    "description": (
                        "Parse raw log messages to extract structured information: "
                        "exception class names, error messages, file paths, line numbers, "
                        "timestamps, and correlation IDs."
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "log_messages": {
                                "type": "array",
                                "items": {"type": "string"},
                                "description": "List of raw log message strings to parse",
                            },
                        },
                        "required": ["log_messages"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "get_error_frequency",
                    "description": (
                        "Aggregate error counts grouped by error type to identify "
                        "the most frequent errors and trending issues."
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {},
                        "required": [],
                    },
                },
            },
        ]

    # ── Tool Implementations ──────────────────────────────────────────

    async def _search_error_logs(
        self,
        pattern: str,
        service_filter: Optional[str] = None,
        limit: int = 20,
    ) -> Dict[str, Any]:
        """Search MongoDB application logs by regex pattern."""
        try:
            results = await self._mongo.search_logs(
                pattern=pattern,
                collection="application_logs",
                limit=limit,
            )

            # Apply optional service filter
            if service_filter:
                results = [
                    r for r in results
                    if r.get("service", "").lower() == service_filter.lower()
                ]

            # Clean up results for readability
            cleaned = []
            for r in results:
                cleaned.append({
                    "timestamp": r.get("timestamp", "unknown"),
                    "level": r.get("level", "unknown"),
                    "service": r.get("service", "unknown"),
                    "server": r.get("server", "unknown"),
                    "error_type": r.get("error_type", "unknown"),
                    "message": r.get("message", "")[:500],
                    "correlation_id": r.get("correlation_id", ""),
                    "http_status": r.get("http_status"),
                })

            return {
                "total_found": len(cleaned),
                "pattern": pattern,
                "service_filter": service_filter,
                "entries": cleaned,
            }
        except Exception as e:
            return {"error": str(e), "total_found": 0, "entries": []}

    async def _parse_stack_traces(
        self, log_messages: List[str]
    ) -> Dict[str, Any]:
        """Parse raw log messages to extract structured trace information."""
        parsed_results = []

        for idx, message in enumerate(log_messages):
            # Extract exceptions
            exceptions = []
            for match in EXCEPTION_PATTERN.finditer(message):
                exceptions.append({
                    "class": match.group(1),
                    "message": match.group(2).strip(),
                })

            # Extract stack frames
            stack_frames = []
            for match in STACK_TRACE_PATTERN.finditer(message):
                frame = match.group(0).strip()
                stack_frames.append(frame)

            # Extract timestamps
            timestamps = TIMESTAMP_PATTERN.findall(message)

            # Extract correlation IDs
            correlation_ids = CORRELATION_ID_PATTERN.findall(message)

            parsed_results.append({
                "log_index": idx,
                "exceptions": exceptions,
                "stack_frames": stack_frames[:10],  # Limit stack depth
                "stack_depth": len(stack_frames),
                "timestamps": timestamps,
                "correlation_ids": correlation_ids,
                "has_stack_trace": len(stack_frames) > 0,
                "error_count": len(exceptions),
            })

        return {
            "total_parsed": len(parsed_results),
            "total_exceptions_found": sum(
                len(r["exceptions"]) for r in parsed_results
            ),
            "total_stack_traces_found": sum(
                1 for r in parsed_results if r["has_stack_trace"]
            ),
            "results": parsed_results,
        }

    async def _get_error_frequency(self) -> Dict[str, Any]:
        """Aggregate error counts by error type."""
        try:
            results = await self._mongo.get_error_frequency(
                collection="application_logs",
                group_field="$error_type",
            )

            return {
                "total_error_types": len(results),
                "frequency": [
                    {"error_type": r.get("_id", "unknown"), "count": r.get("count", 0)}
                    for r in results
                ],
            }
        except Exception as e:
            return {"error": str(e), "total_error_types": 0, "frequency": []}

    # ── High-Level Analysis Entry Point ───────────────────────────────

    async def analyze_logs(
        self, alert_context: str, incident_id: str
    ) -> str:
        """
        Run a full log analysis for an incident.
        The LLM drives tool usage via the chat loop.
        """
        messages = [
            {
                "role": "user",
                "content": (
                    f"Analyze the following infrastructure alert and investigate the application logs:\n\n"
                    f"{alert_context}\n\n"
                    "Use your tools to:\n"
                    "1. Search for related error logs (search for keywords from the alert)\n"
                    "2. Parse any stack traces found in the matching logs\n"
                    "3. Check the overall error frequency distribution\n\n"
                    "Provide a structured analysis with:\n"
                    "- Error types found and their frequencies\n"
                    "- Key stack trace details (exception classes, source locations)\n"
                    "- Timestamps of the first and most recent occurrences\n"
                    "- Your assessment of the root cause based on log evidence"
                ),
            }
        ]
        return await self.chat(messages, incident_id)
