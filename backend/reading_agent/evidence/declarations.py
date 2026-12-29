"""Validate the model's complete proof declarations before offering any correction."""

from ..contracts import EvidenceGroup, Rejected, ReviewResult, VerificationIssue
from ..guardrails.budget import MAX_CITATIONS
from .positions import position_issue


class DeclarationError(Rejected):
    """Keep the public rejection stable. Only bounded codes reach the model or observer."""

    def __init__(self, code, goal=None):
        super().__init__("invalid_selection")
        self.code = code
        self.goal = goal


def review_declaration(session, analysis) -> ReviewResult:
    options = (analysis.support, *analysis.alternatives)
    context = set(analysis.context)
    # Check every referenced ID, including alternatives that won't be selected.
    if not context <= session.spans.keys() or any(
        eid not in session.spans for support in options for row in support for eid in row
    ):
        raise DeclarationError("unknown_id")
    if len(context) != len(analysis.context):
        raise DeclarationError("duplicate_context")
    if analysis.alternatives and not all(analysis.support):
        raise DeclarationError("incomplete_alternative")

    groups = []
    assignments = set()
    duplicate = None
    issues = []
    for index, support in enumerate(options):
        if len(support) != len(session.plan.goals):
            raise DeclarationError("goal_count")
        rows = tuple(frozenset(ids) for ids in support)
        for goal, (ids, unique) in enumerate(zip(support, rows, strict=True), 1):
            if len(ids) != len(unique) and duplicate is None:
                duplicate = DeclarationError("duplicate_id", goal)

        required = set().union(*rows)
        if not context <= required:
            raise DeclarationError("unlinked_context")
        if not all(rows):
            if index:
                raise DeclarationError("incomplete_alternative")
            # A valid empty goal is a gap for reflection, not a syntax error.
            issues.extend(
                VerificationIssue("missing_fact", goal)
                for goal, row in enumerate(rows, 1)
                if not row
            )
            continue
        if any(not row - context for row in rows):
            raise DeclarationError("context_only")

        ordered = tuple(sorted(required, key=session.spans.get))
        group = EvidenceGroup(ordered, tuple(i for i in ordered if i in context))
        issue = position_issue(session, support, group)
        if issue is None and len(group.display_ids) > MAX_CITATIONS:
            issue = VerificationIssue("citation_limit")
        if issue:
            if issue not in issues:
                issues.append(issue)
                session.record_review(
                    "coverage", ReviewResult("unverified"), reason=issue.code, goal=issue.goal
                )
            continue
        if group in groups:
            if rows not in assignments:
                raise DeclarationError("ambiguous_group")
            if duplicate is None:
                duplicate = DeclarationError("duplicate_group")
        groups.append(group)
        assignments.add(rows)

    if duplicate:
        # Never return a locally normalized proof, including for an otherwise
        # valid primary with a malformed alternative.
        if issues or session.incomplete_context:
            raise DeclarationError("uncertified_group")
        raise duplicate
    if groups:
        return ReviewResult("ready", groups=tuple(groups))
    code = "missing_fact" if all(i.code == "missing_fact" for i in issues) else "unverified"
    return ReviewResult(code, issues=tuple(issues))
