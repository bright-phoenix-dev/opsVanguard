"""
OpsVanguard — Remediation Agent
==================================
Specialist agent for generating optimized mitigation scripts and
indexing patches. Cross-references a markdown knowledge base of past
runbooks and validates generated patches for safety.
"""

from __future__ import annotations

import logging
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from agents.base import BaseAgent
from config import Settings
from observability.inspect_hooks import InspectHook

logger = logging.getLogger("opsvanguard.agents.remediation")

# SQL operations considered dangerous for auto-execution
_DANGEROUS_PATTERNS = [
    re.compile(r"\bDROP\s+(TABLE|DATABASE|INDEX|SCHEMA)\b", re.IGNORECASE),
    re.compile(r"\bTRUNCATE\b", re.IGNORECASE),
    re.compile(r"\bDELETE\s+FROM\s+\w+\s*;", re.IGNORECASE),  # DELETE without WHERE
    re.compile(r"\bALTER\s+SYSTEM\b", re.IGNORECASE),
    re.compile(r"\brm\s+-rf\b", re.IGNORECASE),
    re.compile(r"\bshutdown\b", re.IGNORECASE),
    re.compile(r"\bformat\b", re.IGNORECASE),
]


class RemediationAgent(BaseAgent):
    """
    Specialist agent for generating safe, targeted remediation plans.
    Cross-references runbook knowledge base and validates patches.
    """

    def __init__(
        self,
        settings: Settings,
        inspect_hook: InspectHook,
        knowledge_base_path: str = "./knowledge_base",
    ) -> None:
        super().__init__(settings, inspect_hook)
        self._kb_path = Path(knowledge_base_path)

        # Register tool functions
        self.register_tool("search_knowledge_base", self._search_knowledge_base)
        self.register_tool("generate_mitigation_script", self._generate_mitigation_script)
        self.register_tool("validate_patch_safety", self._validate_patch_safety)

    @property
    def name(self) -> str:
        return "RemediationAgent"

    @property
    def system_prompt(self) -> str:
        return (
            "You are an expert Site Reliability Engineer (SRE) specializing in incident remediation. "
            "Your role is to take analytical findings from log analysis and infrastructure inspection, "
            "consult known runbooks, and generate safe, targeted remediation actions.\n\n"
            "You have access to the following tools:\n"
            "1. search_knowledge_base — Search runbook markdown files for relevant remediation procedures\n"
            "2. generate_mitigation_script — Create a targeted remediation script (SQL, shell, or config change)\n"
            "3. validate_patch_safety — Check a generated script for dangerous operations\n\n"
            "CRITICAL SAFETY RULES:\n"
            "- NEVER generate DROP TABLE, TRUNCATE, or DELETE without WHERE clauses\n"
            "- ALWAYS use CONCURRENTLY for index operations in production\n"
            "- ALWAYS validate generated scripts with validate_patch_safety before finalizing\n"
            "- Prefer non-destructive, reversible operations\n"
            "- Include rollback instructions with every remediation plan\n\n"
            "When generating remediation:\n"
            "1. First search the knowledge base for relevant runbooks\n"
            "2. Generate a targeted script based on the specific findings\n"
            "3. Validate the script for safety\n"
            "4. Provide a clear title, description, risk level, and the script itself"
        )

    def get_tool_definitions(self) -> List[Dict[str, Any]]:
        return [
            {
                "type": "function",
                "function": {
                    "name": "search_knowledge_base",
                    "description": (
                        "Search the runbook knowledge base for remediation procedures "
                        "matching the given keywords. Returns relevant sections from "
                        "markdown runbook files."
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "keywords": {
                                "type": "array",
                                "items": {"type": "string"},
                                "description": "List of keywords to search for (e.g., ['timeout', 'connection pool'])",
                            },
                        },
                        "required": ["keywords"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "generate_mitigation_script",
                    "description": (
                        "Generate a targeted remediation script (SQL index creation, "
                        "connection pool adjustment, or service restart command) "
                        "based on the analysis findings."
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "remediation_type": {
                                "type": "string",
                                "enum": ["sql_index", "connection_pool", "kill_queries", "config_change", "service_restart"],
                                "description": "Type of remediation to generate",
                            },
                            "target_details": {
                                "type": "string",
                                "description": "Specific details about what to remediate (table names, service names, etc.)",
                            },
                            "findings_summary": {
                                "type": "string",
                                "description": "Summary of the analysis findings driving this remediation",
                            },
                        },
                        "required": ["remediation_type", "target_details", "findings_summary"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "validate_patch_safety",
                    "description": (
                        "Validate a generated remediation script for safety. "
                        "Checks for dangerous operations like DROP, TRUNCATE, "
                        "DELETE without WHERE, rm -rf, etc."
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "script": {
                                "type": "string",
                                "description": "The remediation script to validate",
                            },
                        },
                        "required": ["script"],
                    },
                },
            },
        ]

    # ── Tool Implementations ──────────────────────────────────────────

    async def _search_knowledge_base(
        self, keywords: List[str]
    ) -> Dict[str, Any]:
        """Search runbook markdown files for relevant remediation procedures."""
        results = []

        if not self._kb_path.exists():
            return {
                "total_found": 0,
                "message": f"Knowledge base path '{self._kb_path}' not found",
                "results": [],
            }

        for md_file in self._kb_path.glob("*.md"):
            try:
                content = md_file.read_text(encoding="utf-8")
                content_lower = content.lower()

                # Calculate relevance score
                matches = sum(
                    1 for kw in keywords if kw.lower() in content_lower
                )

                if matches > 0:
                    # Extract the most relevant sections
                    sections = self._extract_relevant_sections(content, keywords)
                    results.append({
                        "file": md_file.name,
                        "relevance_score": matches,
                        "total_keywords_matched": matches,
                        "matched_keywords": [
                            kw for kw in keywords if kw.lower() in content_lower
                        ],
                        "sections": sections[:3],  # Top 3 sections
                    })
            except Exception as e:
                logger.warning("Error reading %s: %s", md_file, e)

        # Sort by relevance
        results.sort(key=lambda r: r["relevance_score"], reverse=True)

        return {
            "total_found": len(results),
            "keywords_searched": keywords,
            "results": results,
        }

    def _extract_relevant_sections(
        self, content: str, keywords: List[str]
    ) -> List[Dict[str, str]]:
        """Extract markdown sections that contain the keywords."""
        sections = []
        current_header = ""
        current_content: List[str] = []

        for line in content.split("\n"):
            if line.startswith("#"):
                if current_header and current_content:
                    section_text = "\n".join(current_content)
                    if any(kw.lower() in section_text.lower() for kw in keywords):
                        sections.append({
                            "header": current_header.strip(),
                            "content": section_text[:800],
                        })
                current_header = line
                current_content = []
            else:
                current_content.append(line)

        # Don't forget the last section
        if current_header and current_content:
            section_text = "\n".join(current_content)
            if any(kw.lower() in section_text.lower() for kw in keywords):
                sections.append({
                    "header": current_header.strip(),
                    "content": section_text[:800],
                })

        return sections

    async def _generate_mitigation_script(
        self,
        remediation_type: str,
        target_details: str,
        findings_summary: str,
    ) -> Dict[str, Any]:
        """Generate a targeted remediation script."""
        templates = {
            "sql_index": self._gen_index_script,
            "connection_pool": self._gen_pool_script,
            "kill_queries": self._gen_kill_queries_script,
            "config_change": self._gen_config_script,
            "service_restart": self._gen_restart_script,
        }

        generator = templates.get(remediation_type)
        if not generator:
            return {
                "error": f"Unknown remediation type: {remediation_type}",
                "valid_types": list(templates.keys()),
            }

        script = generator(target_details, findings_summary)

        return {
            "remediation_type": remediation_type,
            "script": script,
            "target": target_details,
            "notes": f"Generated based on: {findings_summary[:200]}",
        }

    def _gen_index_script(self, target: str, findings: str) -> str:
        return (
            f"-- OpsVanguard Auto-Generated Index Remediation\n"
            f"-- Target: {target}\n"
            f"-- Findings: {findings[:100]}\n"
            f"-- WARNING: Review before executing in production\n\n"
            f"-- Step 1: Create missing indexes (CONCURRENTLY to avoid table locks)\n"
            f"CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_{target.replace(', ', '_').replace(' ', '_')}_opt\n"
            f"ON {target.split(',')[0].strip() if ',' in target else target} ({target});\n\n"
            f"-- Step 2: Analyze table statistics after index creation\n"
            f"ANALYZE {target.split(',')[0].strip() if ',' in target else target};\n\n"
            f"-- Rollback: DROP INDEX CONCURRENTLY IF EXISTS idx_{target.replace(', ', '_').replace(' ', '_')}_opt;"
        )

    def _gen_pool_script(self, target: str, findings: str) -> str:
        return (
            f"-- OpsVanguard Auto-Generated Connection Pool Adjustment\n"
            f"-- Target: {target}\n"
            f"-- Findings: {findings[:100]}\n\n"
            f"-- Step 1: Increase max connections\n"
            f"ALTER SYSTEM SET max_connections = 300;\n\n"
            f"-- Step 2: Adjust connection timeout\n"
            f"ALTER SYSTEM SET idle_in_transaction_session_timeout = '30s';\n\n"
            f"-- Step 3: Reload configuration (no restart required)\n"
            f"SELECT pg_reload_conf();\n\n"
            f"-- Application-level (HikariCP):\n"
            f"-- spring.datasource.hikari.maximum-pool-size=250\n"
            f"-- spring.datasource.hikari.idle-timeout=300000\n"
            f"-- spring.datasource.hikari.connection-timeout=20000\n\n"
            f"-- Rollback:\n"
            f"-- ALTER SYSTEM SET max_connections = 200;\n"
            f"-- SELECT pg_reload_conf();"
        )

    def _gen_kill_queries_script(self, target: str, findings: str) -> str:
        return (
            f"-- OpsVanguard Auto-Generated Long Query Termination\n"
            f"-- Target: {target}\n"
            f"-- Findings: {findings[:100]}\n\n"
            f"-- Step 1: Identify and terminate long-running queries (> 30s)\n"
            f"SELECT pg_terminate_backend(pid)\n"
            f"FROM pg_stat_activity\n"
            f"WHERE state = 'active'\n"
            f"  AND query_start < NOW() - interval '30 seconds'\n"
            f"  AND query NOT ILIKE '%pg_stat_activity%'\n"
            f"  AND usename = 'app_service';\n\n"
            f"-- Step 2: Set statement timeout to prevent recurrence\n"
            f"ALTER ROLE app_service SET statement_timeout = '30s';\n\n"
            f"-- Rollback:\n"
            f"-- ALTER ROLE app_service RESET statement_timeout;"
        )

    def _gen_config_script(self, target: str, findings: str) -> str:
        return (
            f"# OpsVanguard Auto-Generated Configuration Change\n"
            f"# Target: {target}\n"
            f"# Findings: {findings[:100]}\n\n"
            f"# Step 1: Update database configuration\n"
            f"ALTER SYSTEM SET log_min_duration_statement = '5s';\n"
            f"ALTER SYSTEM SET statement_timeout = '30s';\n"
            f"ALTER SYSTEM SET lock_timeout = '10s';\n\n"
            f"# Step 2: Reload\n"
            f"SELECT pg_reload_conf();\n\n"
            f"# Rollback:\n"
            f"# ALTER SYSTEM RESET log_min_duration_statement;\n"
            f"# ALTER SYSTEM RESET statement_timeout;\n"
            f"# SELECT pg_reload_conf();"
        )

    def _gen_restart_script(self, target: str, findings: str) -> str:
        return (
            f"#!/bin/bash\n"
            f"# OpsVanguard Auto-Generated Service Restart Script\n"
            f"# Target: {target}\n"
            f"# Findings: {findings[:100]}\n\n"
            f"set -euo pipefail\n\n"
            f"echo '=== OpsVanguard Remediation: Service Restart ==='\n"
            f"echo 'Target: {target}'\n\n"
            f"# Step 1: Graceful restart attempt\n"
            f"echo 'Attempting graceful restart...'\n"
            f"systemctl restart {target.replace(' ', '-')}\n\n"
            f"# Step 2: Verify service is running\n"
            f"sleep 5\n"
            f"systemctl is-active --quiet {target.replace(' ', '-')} && \\\n"
            f"  echo 'Service restarted successfully' || \\\n"
            f"  echo 'WARNING: Service may not have restarted properly'\n\n"
            f"# Step 3: Verify health endpoint\n"
            f"curl -sf http://localhost:8080/health || echo 'Health check failed'\n"
        )

    async def _validate_patch_safety(self, script: str) -> Dict[str, Any]:
        """Check a remediation script for dangerous operations."""
        violations = []

        for pattern in _DANGEROUS_PATTERNS:
            matches = pattern.findall(script)
            if matches:
                violations.append({
                    "pattern": pattern.pattern,
                    "matches": matches,
                    "severity": "CRITICAL",
                })

        is_safe = len(violations) == 0

        return {
            "is_safe": is_safe,
            "total_violations": len(violations),
            "violations": violations,
            "verdict": (
                "SAFE — Script passed all safety checks"
                if is_safe
                else f"UNSAFE — Found {len(violations)} dangerous operation(s). Script must be revised."
            ),
        }

    # ── High-Level Remediation Entry Point ────────────────────────────

    async def generate_remediation(
        self,
        analysis_summary: str,
        incident_id: str,
    ) -> str:
        """
        Generate a remediation plan based on analysis findings.
        The LLM drives tool usage via the chat loop.
        """
        messages = [
            {
                "role": "user",
                "content": (
                    f"Based on the following analysis findings, generate a remediation plan:\n\n"
                    f"{analysis_summary}\n\n"
                    "Steps to follow:\n"
                    "1. Search the knowledge base for relevant runbooks (use keywords from the analysis)\n"
                    "2. Generate appropriate mitigation script(s) for the identified issues\n"
                    "3. Validate each generated script for safety\n\n"
                    "Provide your final remediation plan with:\n"
                    "- A clear title for the remediation action\n"
                    "- Description of what the remediation does\n"
                    "- Risk level (LOW, MEDIUM, HIGH, CRITICAL)\n"
                    "- The generated and validated script\n"
                    "- Rollback instructions\n"
                    "- Which knowledge base runbooks were consulted"
                ),
            }
        ]
        return await self.chat(messages, incident_id)
