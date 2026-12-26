from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HTML = (ROOT / "app/static/dashboard.html").read_text(encoding="utf-8")
JS = (ROOT / "app/static/agent_catalog.js").read_text(encoding="utf-8")
CSS = (ROOT / "app/static/agent_catalog.css").read_text(encoding="utf-8")


def test_agent_catalog_tools_tab_exposes_pipeline_and_all_core_agents():
    from app.agents import AGENTS
    assert len(AGENTS) == 61
    assert all(f'\"{name}\":' in JS for name in AGENTS)
    assert 'id="agentCatalogPanel"' in HTML
    assert "21 Production Stages" in HTML
    assert "61 Core Specialist Agents" in HTML
    assert 'id="agentPipelineStages"' in HTML
    assert 'id="agentCatalogCards"' in HTML
    assert 'data-mobile-tab="tools"' in HTML
    assert 'href="#agentCatalogPanel"' in HTML


def test_agent_catalog_uses_real_backend_status_and_persistent_validation_api():
    assert 'api("/api/agents")' in JS
    assert 'api("/api/providers")' in JS
    assert 'api("/api/capabilities")' in JS
    assert 'api("/api/admin/agent-system/status")' in JS
    assert '"/api/production-factory/plan"' in JS
    assert '"/api/admin/agent-catalog/validate"' in JS
    assert "localConfigured" in JS
    assert "recentRuns" in JS
    assert "Ready · on-demand" in JS
    assert "Needs Key" in JS
    assert "Active" in JS
    assert "Registered roles run on demand" in HTML


def test_projects_tab_contains_persisted_agent_run_ledger():
    assert 'id="agentCatalogProjectRuns"' in HTML
    assert 'id="agentProjectRunsRefresh"' in HTML
    assert 'api/admin/agent-system/status' in JS


def test_agent_catalog_layout_is_responsive_and_overflow_safe():
    assert "minmax(0,1fr)" in CSS
    assert "@media(max-width:767px)" in CSS
    assert "overflow-wrap:anywhere" in CSS

def test_dashboard_has_unique_dom_ids_and_pipeline_contract_is_21_stages():
    from app.production_factory_orchestrator import _STAGE_DEFINITIONS
    ids = [match.split('"')[0] for match in __import__("re").findall(r'id="([^"]+)"', HTML)]
    assert len(ids) == len(set(ids))
    assert len(_STAGE_DEFINITIONS) == 21
