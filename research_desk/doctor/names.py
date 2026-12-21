"""The DB names the app needs: every table and DB function that ``migrations/*.sql`` create.

``doctor`` compares these with the names in the database's catalog (it reads no row). A test keeps
this list equal to the table owners of the structure check (``research_desk/tests/
architecture_rules.py``) and to what the migrations create, so a new migration fails that test
until its tables and functions are added here.
"""
from __future__ import annotations

TABLES = (
    "reports",
    "failed_attempts",
    "report_summaries",
    "stock_price_snapshot",
    "price_update_runs",
    "stock_price_daily",
    "company_profiles",
    "company_segments",
    "company_embeddings",
    "segment_embeddings",
    "peer_builds",
    "investor_flow_daily",
    "investor_flow_runs",
    "investor_flow_days",
    "investor_flow_stocks",
)

FUNCTIONS = (
    "match_company_profiles",
    "match_company_segments",
    "rank_investor_flows",
    "investor_flow_coverage",
)
