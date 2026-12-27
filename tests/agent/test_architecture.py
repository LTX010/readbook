"""Protect dependency directions independently of model answers or prompt wording."""

import ast
from graphlib import TopologicalSorter
from importlib.util import resolve_name
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / "backend" / "reading_agent"


def imports(path):
    package = "backend.reading_agent." + ".".join(path.parent.relative_to(ROOT).parts)
    for node in ast.walk(ast.parse(path.read_text(encoding="utf8"))):
        if isinstance(node, ast.Import):
            yield from (entry.name for entry in node.names)
        elif isinstance(node, ast.ImportFrom):
            yield resolve_name("." * node.level + (node.module or ""), package.rstrip("."))


def test_dependencies_are_acyclic_and_inner_components_do_not_import_the_app():
    graph = TopologicalSorter()
    for path in ROOT.rglob("*.py"):
        layer = path.relative_to(ROOT).with_suffix("").parts[0]
        for imported in imports(path):
            if imported.startswith("backend.reading_agent."):
                dependency = imported.split(".")[2]
                if layer != dependency:
                    graph.add(layer, dependency)
                if layer in {"llm", "tools", "memory", "evidence", "guardrails"}:
                    assert dependency != "runtime", path
                if layer in {"memory", "evidence"}:
                    assert dependency not in {"llm", "tools", "tasks"}, path
                if layer == "tools":
                    assert dependency != "llm", path
            elif imported.startswith("backend."):
                assert imported in {"backend.text", "backend.bm25"}, (path, imported)
            if layer in {"evidence", "tools", "memory"}:
                assert imported.split(".")[0] not in {"fastapi", "httpx"}, path
            if layer != "memory":
                assert imported != "sqlite3", path
    assert "runtime" in tuple(graph.static_order())


def test_legacy_imports_reuse_the_canonical_implementations():
    from backend import (
        agent,
        comparison,
        external,
        handoff,
        inference,
        joins,
        joint,
        planning,
        rules,
    )
    from backend.reading_agent import contracts, language
    from backend.reading_agent.evidence.checks import comparison as time_checks
    from backend.reading_agent.evidence.checks import handoff as handoffs
    from backend.reading_agent.evidence.checks import joins as joins_impl
    from backend.reading_agent.evidence.checks import joint as joint_impl
    from backend.reading_agent.llm import external as external_impl
    from backend.reading_agent.runtime.state import Session

    assert planning.Session is Session
    assert agent.Span is contracts.Span
    assert inference.Action is contracts.Action
    assert comparison.compare_times is time_checks.compare_times
    assert handoff.evidence is handoffs.evidence
    assert joins.joined_evidence is joins_impl.joined_evidence
    assert joint.linked_answer is joint_impl.linked_answer
    assert rules.label is language.label
    assert external.ExternalModel is external_impl.ExternalModel
