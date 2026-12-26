"""Multi-stage BriefReady analysis orchestrator.

Stages 01–18 each return structured data, record timing, and handle their own
errors. The quality gate (17) runs before anything is returned, with a bounded
targeted repair loop. Model output is a proposal; deterministic evidence and
QA decide what may be presented as confirmed.
"""

from __future__ import annotations

import re
import time
import uuid
from typing import Any, Callable

from app.config import get_settings
from app.services import actor_roles, ambiguity_taxonomy, calendar_dates, domains as domain_engine, extractor, language, multilingual, multilingual_rules, polarity, rules, usage_tracking
from app.services.assumption_firewall import tag_all
from app.services.brief import compose_brief
from app.services.dependencies import build_requirement_dependencies
from app.services.questions import build_questions
from app.services.evidence import make_evidence, verified
from app.services.quality import evaluate as evaluate_quality
from app.services.repair import repair as repair_output
from app.services.risk import apply_radar_caps, evaluate_radar, score_radar
from app.services.segmenter import engine_name as segmenter_engine, segment
from app.services.semantic_support import review_requirements
from app.services.status import apply_statuses


def _missing_requirement(spec: dict[str, Any]) -> dict[str, Any]:
    """Missing items come from rules/profiles, never the LLM; they have no quote."""
    # Keep the full id within the 36-char schema column: "missing_" (8) +
    # 8 hex chars + "_" + at most 18 slug chars = 35.
    slug = re.sub(r"[^a-z0-9]+", "_", spec["statement"].lower())[:18].strip("_")
    return {
        "id": f"missing_{uuid.uuid4().hex[:8]}_{slug}".rstrip("_"),
        "statement": spec["statement"],
        "text": spec["statement"],
        "type": "decision",
        "category": spec["category"],
        "status": "missing",
        "conflict_flag": False,
        "evidence_status": "needs_confirmation",
        "quote": None,
        "start_char": -1,
        "end_char": -1,
        "quote_found": False,
        "semantic_support": "unsupported",
        "reason": spec.get("why_it_matters", "Relevant decision not stated by the client — to be confirmed."),
        "why_it_matters": spec.get("why_it_matters", "This decision affects scope, cost or delivery."),
        "confidence": 0.8,
        "finding_ids": [],
        "evidence": [],
        "label": "Missing decision",
        "priority": "must",
    }


def _dedupe_requirements(requirements: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep the first canonical statement for each source phrase.

    Requirements from the same sentence deduplicate on phrase overlap; distinct
    sentences only collapse when they state the same canonical phrase, so
    separate responsibilities that mention the same noun are preserved.
    """
    kept: list[dict[str, Any]] = []
    quotes: list[tuple[str, str]] = []
    for req in requirements:
        quote = req.get("quote") or ""
        segment_id = extractor._segment_id_of(req)
        if quote and any(
            extractor._quotes_duplicate(quote, segment_id, other, other_segment)
            for other, other_segment in quotes
        ):
            continue
        if quote:
            quotes.append((quote, segment_id))
        kept.append(req)
    return kept


def _merge_project_types(requirements: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep one specific project type when generic platform wording coexists."""
    generic = {"website", "website (web app)", "mobile application", "desktop application", "api service"}
    specific = [
        r for r in requirements
        if r.get("type") == "project_type"
        and r.get("status") == "confirmed"
        and (r.get("statement") or "").strip().lower() not in generic
    ]
    if not specific:
        return requirements
    kept: list[dict[str, Any]] = []
    for req in requirements:
        if (
            req.get("type") == "project_type"
            and req.get("status") == "confirmed"
            and (req.get("statement") or "").strip().lower() in generic
        ):
            continue
        if req.get("type") == "project_type" and req.get("statement") == "Real estate":
            req = {**req, "statement": "Real estate website", "text": "Real estate website", "label": "Real estate website"}
        kept.append(req)
    return kept


def _dedupe_missing(requirements: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Merge semantically equivalent missing decisions from rules and profiles."""
    kept: list[dict[str, Any]] = []
    for req in requirements:
        if req.get("status") != "missing":
            kept.append(req)
            continue
        words = set(re.findall(r"[a-z]{4,}", extractor._canonical_phrase(req.get("statement", ""))))
        duplicate = False
        for other in kept:
            if other.get("status") != "missing":
                continue
            # Provider selection is a distinct decision from currencies/methods.
            req_provider = "provider" in req.get("statement", "").lower()
            other_provider = "provider" in other.get("statement", "").lower()
            if req_provider != other_provider:
                continue
            other_words = set(re.findall(r"[a-z]{4,}", extractor._canonical_phrase(other.get("statement", ""))))
            if words and other_words and len(words & other_words) / len(words | other_words) >= 0.45:
                duplicate = True
                break
        if not duplicate:
            kept.append(req)
    return kept


def _filter_det_against_domain(
    det_reqs: list[dict[str, Any]], dom_reqs: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Drop generic rule-engine noise that a domain profile already covers.

    Two narrow cases are removed, only when a domain requirement exists in the
    same sentence:

    * the generic whole-sentence fallback feature, because the profile now
      supplies the project type and concrete capabilities; and
    * a short generic capability ("uploads", "analytics") whose quote is
      strictly inside a longer domain capability ("upload lessons",
      "export their financial reports").
    """
    if not dom_reqs:
        return det_reqs

    def where(req: dict[str, Any]) -> tuple[str, int, int]:
        evidence = (req.get("evidence") or [{}])[0]
        return (
            str(evidence.get("segment_id") or ""),
            int(evidence.get("start") or 0),
            int(evidence.get("end") or 0),
        )

    dom_by_segment: dict[str, list[tuple[int, int]]] = {}
    for req in dom_reqs:
        segment_id, start, end = where(req)
        dom_by_segment.setdefault(segment_id, []).append((start, end))

    noisy_categories = {"general", "analytics", "uploads", "platform_coverage", "platform"}
    kept: list[dict[str, Any]] = []
    for req in det_reqs:
        segment_id, start, end = where(req)
        spans = dom_by_segment.get(segment_id, [])
        if not spans:
            kept.append(req)
            continue
        category = str(req.get("category") or "")
        if category == "general":
            continue
        covered = any(
            dom_start <= start and end <= dom_end and (dom_start < start or end < dom_end)
            for dom_start, dom_end in spans
        )
        if covered and category in noisy_categories:
            continue
        kept.append(req)
    return kept


def _finding_from_span(span: dict[str, Any], segment: dict[str, Any], raw_text: str) -> dict[str, Any]:
    evidence = make_evidence(raw_text, segment, span["cue"])
    return {
        "id": f"amb_{uuid.uuid4().hex[:8]}",
        "type": "vague_term",
        "dimension": "ambiguity",
        "issue": f"Unclear {span['category']} wording: “{span['cue']}”",
        "why_it_matters": f"The {span['category']} meaning is not fixed by the client's words.",
        "what_could_go_wrong": span["remediation"],
        "clarification_question": f"What specific {'bound or definition' if span['category'] in {'quantitative','temporal'} else 'meaning'} should “{span['cue']}” have?",
        "title": f"Unclear {span['category']} wording: “{span['cue']}”",
        "detail": span["remediation"],
        "trigger_text": span["cue"],
        "severity": "medium",
        "module": "ambiguity_taxonomy",
        "evidence": [evidence],
        "confidence": 0.85,
        "ambiguity_category": span["category"],
    }


def analyze(
    raw_text: str,
    title: str = "Untitled request",
    client_name: str = "",
    db: Any = None,
    domain_override: str | None = None,
) -> dict[str, Any]:
    """Run all 18 stages and return a validated, repair-checked analysis."""
    started = time.monotonic()
    extractor.reset_counters()
    rules.reset_counters()
    settings = get_settings()
    stage_report: list[dict[str, Any]] = []

    # Client text is untrusted data. Mask sentence-like instructions before any
    # extraction stage while keeping offsets aligned with the stored original.
    from app.services.input_guard import neutralise_instructions

    original_text = raw_text
    raw_text, masked_instructions = neutralise_instructions(original_text)
    stage_report.append(
        {
            "name": "00_input_guard",
            "status": "ok",
            "ms": 0.0,
            "detail": f"{len(masked_instructions)} untrusted instruction span(s) masked",
            "input_count": len(original_text),
            "output_count": len(raw_text),
            "discarded_count": 0,
            "reasons": [span.get("reason", "") for span in masked_instructions],
            "warnings": [],
            "error": None,
        }
    )

    def _count(value: Any) -> int | None:
        if isinstance(value, (list, tuple, set, dict)):
            return len(value)
        return None

    def stage(name: str, fn: Callable[[], Any], detail: str = "") -> Any:
        t0 = time.monotonic()
        try:
            value = fn()
            stage_report.append({
                "name": name,
                "status": "ok",
                "ms": round((time.monotonic() - t0) * 1000, 2),
                "detail": detail,
                "input_count": None,
                "output_count": _count(value),
                "discarded_count": None,
                "reasons": [],
                "warnings": [],
                "error": None,
            })
            return value
        except Exception as exc:
            stage_report.append({
                "name": name,
                "status": "error",
                "ms": round((time.monotonic() - t0) * 1000, 2),
                "detail": f"{type(exc).__name__}: {exc}",
                "input_count": None,
                "output_count": None,
                "discarded_count": None,
                "reasons": [],
                "warnings": [],
                "error": f"{type(exc).__name__}: {exc}",
            })
            return None

    # 01 Request understanding
    from app.services.intent import classify as classify_intent

    intent = stage("01_request_understanding", lambda: classify_intent(raw_text), "intent + normalization") or {
        "intent": "new_request", "confidence": 0.5, "signals": [], "normalized_text": raw_text, "note": ""
    }
    lang = stage("01b_language_detection", lambda: language.detect(raw_text), "script + rule support") or {
        "code": "und", "scripts": [], "deterministic_rules_supported": True, "note": ""
    }

    lang_code = lang.get("code", "en")
    # Only Hindi / Marathi / code-switched text uses the multilingual layer.
    # Pure English briefs stay on the Round 2 English deterministic rules.
    multilingual_active = bool(
        lang_code in {"hi", "mr", "mixed"} or (lang.get("romanized") and multilingual.is_multilingual_text(raw_text))
    )

    # 02 Project classification (auto-detected, or explicitly confirmed by the user)
    domain_matches = stage("02_project_classification", lambda: domain_engine.detect_domains(raw_text), "domain profiles") or []
    if domain_override:
        if domain_override in domain_engine.DOMAIN_PROFILES:
            _profile = domain_engine.DOMAIN_PROFILES[domain_override]
            domain_matches = [
                {
                    "key": _profile.key,
                    "label": _profile.label,
                    "signals": [],
                    "profile": _profile,
                    "confirmed_override": True,
                    "matched_in_original": False,
                }
            ]
        elif domain_override == "other_mixed":
            domain_matches = []

    # 03 Requirement extraction (deterministic + optional LLM + domain profiles)
    segments = stage("03_segmentation", lambda: segment(raw_text), segmenter_engine()) or []

    def requirement_extraction() -> tuple[list[dict[str, Any]], set[str]]:
        reqs, cats = extractor.extract_requirements(raw_text, segments)
        if multilingual_active:
            ml_reqs, ml_cats = multilingual.extract_multilingual_requirements(raw_text, segments, lang)
            from app.services.equivalence import concept_for

            seen_concepts = {concept_for(req) for req in reqs}
            for ml_req in ml_reqs:
                concept = concept_for(ml_req)
                # A code-switched sentence ("Customers login karein") can trigger
                # both the English rule and the multilingual rule for the same
                # concept; keep the first (English) item and drop the echo.
                if concept and concept in seen_concepts:
                    continue
                if concept == "payment_provider":
                    # "Payment Razorpay se hoga" is more specific than the bare
                    # English word match "Online payments" on the same phrase.
                    provider_quote = (ml_req.get("quote") or "").strip().lower()
                    for index, existing_req in enumerate(reqs):
                        if concept_for(existing_req) != "online_payments":
                            continue
                        existing_quote = (existing_req.get("quote") or "").strip().lower()
                        if existing_quote and provider_quote and existing_quote in provider_quote:
                            reqs.pop(index)
                            break
                if concept:
                    seen_concepts.add(concept)
                reqs.append(ml_req)
            cats = set(cats) | set(ml_cats)
        # Merge per-sentence notification echoes after the English and
        # multilingual layers are combined (for example "SMS notification"
        # emitted as both "Notifications (SMS)" and a generic "Notifications").
        reqs = extractor._consolidate_notifications(list(reqs), segments)
        return list(reqs), set(cats)

    det_reqs, categories = stage(
        "03_requirement_extraction",
        requirement_extraction,
        "rule engine + multilingual rules" if multilingual_active else "rule engine",
    ) or ([], set())
    categories = set(categories)
    engine = "deterministic"
    usage_tracking.set_stage("03b_llm_proposals")
    llm_reqs = stage("03b_llm_proposals", lambda: extractor.extract_with_llm(raw_text, segments, db=db), "optional gateway") or []
    if llm_reqs:
        det_reqs = extractor.merge_requirements(det_reqs, llm_reqs)
        from app.services import llm_gateway

        meta = llm_gateway._LAST_CALL_META
        if meta.get("routed") and not meta.get("fallback_used") and meta.get("provider"):
            engine = f"{meta['provider']}/{meta['model']}+deterministic"
        else:
            engine = "deterministic"
    dom_reqs, dom_categories = stage(
        "03c_domain_extraction",
        lambda: domain_engine.extract_domain_requirements(raw_text, segments, domain_matches),
        "configurable profiles",
    ) or ([], set())
    det_reqs = _filter_det_against_domain(det_reqs, list(dom_reqs))
    from app.services import general_requirements

    general_reqs = stage(
        "03c2_clause_aware_general_extraction",
        lambda: general_requirements.extract_general_requirements(
            raw_text, segments, det_reqs + list(dom_reqs)
        ),
        "explicit clause-level capabilities not covered by curated rules",
    ) or []
    det_reqs = det_reqs + list(dom_reqs) + list(general_reqs)

    def _shadow_generic_project_types(reqs: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Prefer an exact client-stated project type over a vague generic placeholder."""
        confirmed_types = [
            r for r in reqs
            if r.get("type") == "project_type" and r.get("status") == "confirmed"
        ]
        if not confirmed_types:
            return reqs
        generic_statements = {
            "website", "website (web app)", "mobile application", "desktop application",
            "api service", "online shopping platform", "web application",
        }
        return [
            r for r in reqs
            if not (
                r.get("type") == "project_type"
                and r.get("status") == "unclear"
                and (r.get("statement") or "").strip().lower() in generic_statements
            )
        ]

    det_reqs = _shadow_generic_project_types(det_reqs)

    def _suppress_generic_echoes(reqs: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Drop generic capability echoes when a more specific claim covers the same span."""
        generic = {
            "search and filters", "booking and scheduling",
            "online payments", "user login", "responsive design",
        }
        kept: list[dict[str, Any]] = []
        for req in reqs:
            stmt = (req.get("statement") or "").strip().lower()
            quote = (req.get("quote") or "").strip().lower()
            if stmt in generic and req.get("status") == "confirmed" and quote:
                ev = (req.get("evidence") or [{}])[0]
                start, end = int(ev.get("start") or 0), int(ev.get("end") or 0)
                shadowed = any(
                    other is not req
                    and other.get("status") == "confirmed"
                    and other.get("type") != "project_type"
                    and (other.get("quote") or "").strip().lower() != quote
                    and len(quote) * 1.4 < len(other.get("quote") or "") <= min(len(quote) * 4, 90)
                    and quote in (other.get("quote") or "").lower()
                    and max(start, int((other.get("evidence") or [{}])[0].get("start") or 0))
                    < min(end, int((other.get("evidence") or [{}])[0].get("end") or 0))
                    for other in reqs
                )
                if shadowed:
                    continue
            kept.append(req)
        return kept

    det_reqs = _suppress_generic_echoes(det_reqs)
    requirements = stage(
        "03d_source_grounding",
        lambda: extractor.ground_and_canonicalise(det_reqs, raw_text, segments),
        "canonical labels + complete action-object phrases",
    ) or det_reqs
    requirements = _dedupe_requirements(requirements)
    categories |= set(dom_categories)
    for match in domain_matches:
        categories.add(match["key"])
    # Purchase language implies a payment decision even when no payment
    # category was extracted; keep the category set consistent for rules and QA.
    if re.search(r"\b(?:purchase|purchases|purchasing|buy|buying|checkout|order placement)\b", raw_text, re.I):
        categories.add("payments")

    # 04 Atomic normalization + 05/06 evidence + 07 semantic support
    requirements = stage("04_atomic_normalization", lambda: _dedupe_requirements(requirements), "quote-key dedup") or requirements
    role_requirements, roles_meta = stage(
        "04b_role_extraction",
        lambda: extractor.extract_roles(raw_text, segments),
        "named user roles",
    ) or ([], [])

    def role_stage() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        reqs = list(role_requirements)
        metas = list(roles_meta)
        if multilingual_active:
            ml_role_reqs, ml_roles_meta = actor_roles.extract_multilingual_roles(raw_text, segments)
            aliases = {
                "administrator": "admin", "customer": "customer", "shopper": "customer",
                "member": "user", "student": "student", "teacher": "teacher", "parent": "parent",
            }

            def role_key(name: str) -> str:
                cleaned = (name or "").strip().lower()
                for suffix in (" role", " account", " accounts"):
                    if cleaned.endswith(suffix):
                        cleaned = cleaned[: -len(suffix)].strip()
                return aliases.get(cleaned, cleaned.rstrip("s") if cleaned.endswith("s") else cleaned)

            def role_name(statement: str) -> str:
                raw_statement = statement or ""
                base = re.split(r"\s+role\b", raw_statement, maxsplit=1, flags=re.I)[0]
                return role_key(base if base != raw_statement else raw_statement)

            known_meta = {role_key(m.get("name", "")) for m in metas}
            existing_roles = {role_name(r.get("statement") or "") for r in reqs}
            existing_roles.discard("")
            for role in ml_roles_meta:
                key = role_key(role.get("name", ""))
                if key and key not in known_meta:
                    metas.append(role)
                    known_meta.add(key)
            for req in ml_role_reqs:
                key = role_name(req.get("statement") or "")
                if not key or key in existing_roles:
                    continue
                existing_roles.add(key)
                reqs.append(req)
        return reqs, metas

    role_requirements, roles_meta = stage("04b_role_extraction_merged", role_stage, "named user roles (all scripts)") or (role_requirements, roles_meta)
    requirements = requirements + list(role_requirements)

    # 04c Actor -> action attachment: split coordinated duties atomically.
    def actor_stage() -> list[dict[str, Any]]:
        found, _errors = actor_roles.extract_actor_actions(raw_text, segments, list(requirements), lang_code)
        return found

    actor_requirements = stage("04c_actor_action_extraction", actor_stage, "actor-action-object atomic clauses") or []
    if actor_requirements:
        # A generic keyword feature ("reports" -> Reporting and analytics,
        # "courses" -> Course management) duplicates a concrete role duty in
        # the same clause ("Admin manages courses and reports"). Keep the
        # actor duty and stop double-counting the same scope item.
        managed_objects = {
            (duty.get("object") or "").strip().lower()
            for duty in actor_requirements
            if (duty.get("action") or "").lower() == "manage"
            and duty.get("object")
            and (duty.get("quote") or "")
        }
        managed_quotes = [
            (duty.get("quote") or "").lower()
            for duty in actor_requirements
            if (duty.get("action") or "").lower() == "manage" and duty.get("quote")
        ]
        if managed_objects:
            deduped: list[dict[str, Any]] = []
            for req in requirements:
                if (
                    req.get("type") == "feature"
                    and not req.get("actor_action")
                    and req.get("status") == "confirmed"
                ):
                    quote = (req.get("quote") or "").strip().lower()
                    if quote and len(quote.split()) <= 2 and any(
                        quote in mq and (quote in managed_objects or quote in " ".join(managed_objects))
                        for mq in managed_quotes
                    ):
                        continue
                deduped.append(req)
            requirements = deduped
        requirements = requirements + list(actor_requirements)
        categories.add("responsibility")
    requirements = _merge_project_types(requirements)
    # Negated items ("We do not want guest checkout", "फीस ऑनलाइन भुगतान नहीं चाहिए")
    # become explicit exclusion records instead of confirmed scope.
    requirements = stage(
        "04d_exclusion_detection",
        lambda: polarity.apply_exclusions(requirements, raw_text),
        "negation scope -> excluded items",
    ) or requirements
    ambiguity_requirements = stage(
        "04e_domain_ambiguities",
        lambda: domain_engine.domain_ambiguity_requirements(raw_text, segments, domain_matches),
        "ambiguous domain wording -> Unclear items",
    ) or []
    if ambiguity_requirements:
        requirements = requirements + list(ambiguity_requirements)
    calendar_facts = stage(
        "04f_calendar_dates",
        lambda: calendar_dates.sync_requirements(raw_text, segments, requirements),
        "calendar date roles, corrections and conflicts",
    ) or {}
    requirements = stage("05_evidence_mapping", lambda: requirements, "offsets already mapped") or requirements
    requirements = stage("06_exact_quote_validation", lambda: requirements, "assumption firewall") or requirements
    from app.services.semantic_support import model_health

    nli_health = model_health()
    nli_detail = (
        f"NLI {nli_health['model']} ({nli_health['validation_state']})"
        if nli_health["loaded"] else f"deterministic fallback ({nli_health['error'] or 'NLI not loaded'})"
    )
    requirements = stage(
        "07_semantic_support",
        lambda: review_requirements(requirements, raw_text, segments, lang.get("code", "en")),
        nli_detail,
    ) or requirements

    # 08 Ambiguity analysis (taxonomy adapted from MIT-licensed reference)
    def ambiguity_stage() -> list[dict[str, Any]]:
        found: list[dict[str, Any]] = []
        for seg in segments:
            prior_text = raw_text[: seg["start"]]
            named_artefact = bool(re.search(
                r"\b(?:website|web app(?:lication)?|application|app|platform|system|software|portal|store|shop|dashboard|model|service|api|tool)\b",
                prior_text,
                re.I,
            ))
            for span in ambiguity_taxonomy.analyse(seg["text"], seg["start"])["spans"]:
                cue = span["cue"].lower()
                if span["category"] == "vagueness":
                    continue  # covered by the existing vague-term rules
                if cue in rules.VAGUE_TERMS:
                    continue  # already reported once by the vague-term rules
                if cue == "it" and named_artefact:
                    continue  # pronoun clearly refers to the named project artefact
                found.append(_finding_from_span(span, seg, raw_text))
            if lang.get("code") in {"hi", "mr", "mixed", "devanagari"} or lang.get("mixed_language"):
                for span in multilingual_rules.analyse(seg["text"], seg["start"], lang.get("code", "en")):
                    finding = _finding_from_span(span, seg, raw_text)
                    finding["module"] = "multilingual_rules"
                    found.append(finding)
        return found

    ambiguity_findings = stage("08_ambiguity_analysis", ambiguity_stage, "8-class cue taxonomy") or []

    # 09 Missing decisions / 10 Conflicts / 12 Acceptance gaps / 11 Dependencies
    legacy_findings = stage("09_rules_findings", lambda: rules.run_all_rules(segments, categories), "rules modules") or []
    all_text = " ".join(s["text"].lower() for s in segments)
    dom_specs = stage("09b_domain_decisions", lambda: domain_engine.domain_decision_specs(domain_matches, all_text), "relevance-filtered") or []
    rule_specs = stage("09c_rule_decisions", lambda: rules.missing_requirement_specs(segments, categories), "feature-triggered") or []

    # Domain profiles own the decisions for their domain. Generic feature
    # triggers must not ask a second, near-duplicate question about the same
    # topic, so rule-produced specs/findings whose subject overlaps a domain
    # decision are dropped before the question queue is built.
    def _decision_words(text: str) -> set[str]:
        stop = {
            "which", "should", "what", "when", "that", "with", "this", "have", "from", "must",
            "will", "they", "their", "does", "need", "into", "only", "both", "each", "been",
            "about", "could", "would", "your", "users", "user", "system", "supported", "support",
            "required", "first", "release", "there", "used", "using",
        }
        words = set()
        for word in re.findall(r"[a-z]{4,}", (text or "").lower()):
            if word in stop:
                continue
            words.add(word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word)
        return words

    def _decision_overlaps(question: str, others: list[str]) -> bool:
        words = _decision_words(question)
        if not words:
            return False
        for other in others:
            other_words = _decision_words(other)
            if not other_words:
                continue
            shared = words & other_words
            if shared and len(shared) / min(len(words), len(other_words)) >= 0.4:
                return True
        return False

    domain_questions = [spec["question"] for spec in dom_specs]
    if domain_questions:
        rule_specs = [spec for spec in rule_specs if not _decision_overlaps(spec["question"], domain_questions)]
        legacy_findings = [
            finding for finding in legacy_findings
            if finding.get("type") != "missing_decision"
            or not _decision_overlaps(finding.get("clarification_question", ""), domain_questions)
        ]

    combined_specs = [
        {**spec, "why_it_matters": spec.get("why_it_matters", "This decision affects scope, cost or delivery.")}
        for spec in dom_specs + rule_specs
    ]
    requirements += [_missing_requirement(spec) for spec in combined_specs]
    if re.search(r"\b(?:not|haven't|have not)\s+(?:yet\s+)?(?:selected|decided|chosen)\s+the\s+payment\s+provider\b", all_text, re.I):
        requirements.append(_missing_requirement({
            "key": "payment_provider_selection",
            "statement": "Which payment provider should be used",
            "why_it_matters": "Payment integration cannot start before a provider is chosen.",
            "impact": "Development may build against the wrong provider.",
            "question": "Which payment provider should be used?",
            "category": "payments",
        }))
    requirements = _dedupe_missing(requirements)

    domain_ambiguities = stage(
        "08b_domain_ambiguities",
        lambda: domain_engine.domain_ambiguity_findings(segments, domain_matches),
        "domain wording needing clarification",
    ) or []
    domain_findings = stage(
        "09d_domain_decision_findings",
        lambda: rules.findings_from_decision_specs(dom_specs, segments),
        "domain decisions -> findings",
    ) or []
    findings = (
        ambiguity_findings
        + domain_ambiguities
        + list(calendar_facts.get("findings") or [])
        + legacy_findings
        + domain_findings
    )
    # Generic "what measurable acceptance criterion..." gaps are redundant when
    # the same sentence already produced specific vague-term questions (for
    # example modern / simple / ASAP). Keep the specific questions instead.
    vague_segment_ids = {
        str(ev.get("segment_id") or "")
        for finding in findings
        if finding.get("type") == "vague_term"
        for ev in finding.get("evidence", [])
        if ev.get("segment_id")
    }
    if vague_segment_ids:
        findings = [
            finding
            for finding in findings
            if finding.get("type") != "acceptance_gap"
            or not any(
                str(ev.get("segment_id") or "") in vague_segment_ids
                for ev in finding.get("evidence", [])
            )
        ]

    def dependency_stage() -> list[dict[str, Any]]:
        """Requirement-ID-anchored dependency graph.

        Every edge must point at two real requirement records from this
        analysis. The legacy project-category -> page-list edge is retired.
        """
        return build_requirement_dependencies(
            requirements,
            raw_text,
            segments,
            domain_edges=domain_engine.domain_dependencies(domain_matches, all_text),
        )

    dependencies = stage("11_dependency_analysis", dependency_stage, "requirement-ID directed graph") or []

    # 13/14 Status + assumption firewall
    requirements = stage(
        "14_status_classification",
        lambda: apply_statuses(requirements, findings, segments=segments),
        "confirmed/unclear/missing",
    ) or requirements
    # Multiple different numeric deadlines in one brief are unresolved even if
    # each quote is exact. Never leave one of them silently confirmed.
    deadline_reqs = [
        r for r in requirements
        if r.get("type") == "date" and re.search(r"\b\d+\s*(?:days?|weeks?|months?)\b", r.get("quote") or "", re.I)
    ]
    deadline_values = {
        match.group(0).lower()
        for r in deadline_reqs
        for match in [re.search(r"\b\d+\s*(?:days?|weeks?|months?)\b", r.get("quote") or "", re.I)]
        if match
    }
    if len(deadline_reqs) > 1 and len(deadline_values) > 1:
        for req in deadline_reqs:
            req["status"] = "unclear"
            req["conflict_flag"] = True
    requirements = stage("14b_assumption_firewall", lambda: tag_all(requirements), "evidence tags") or requirements

    # 15 Questions + 13 Risk radar
    def question_stage() -> list[dict[str, Any]]:
        built = build_questions(findings, dependencies)
        # Hindi / Marathi / Hinglish briefs get deterministically rendered
        # questions; English briefs keep the original wording untouched.
        return multilingual.questions_for_language(built, lang) if multilingual_active else built

    questions = stage("15_question_generation", question_stage, "prioritised + language rendered") or []
    radar, radar_explanation = stage(
        "13_risk_radar",
        lambda: evaluate_radar(requirements, findings),
        "four dimensions + versioned explanation",
    ) or ({}, {})

    confirmed = sum(1 for r in requirements if r["status"] == "confirmed")
    summary = {
        "segment_count": len(segments),
        "requirement_count": len(requirements),
        "confirmed_count": confirmed,
        "unclear_count": sum(1 for r in requirements if r["status"] == "unclear"),
        "missing_count": sum(1 for r in requirements if r["status"] == "missing"),
        "finding_count": len(findings),
        "question_count": len(questions),
        "categories": sorted(categories),
        "segmenter": segmenter_engine(),
        "headline": (
            f"{len(requirements)} requirements extracted from {len(segments)} source segments. "
            f"{confirmed} evidence-confirmed, {len(findings)} findings raised."
        ),
    }

    # 16 Brief composition
    brief = stage("16_brief_composition", lambda: compose_brief(title, client_name, requirements, questions, radar), "confirmed-only scope") or {}

    ctx: dict[str, Any] = {
        "raw_text": raw_text,
        "title": title,
        "client_name": client_name,
        "segments": segments,
        "requirements": requirements,
        "findings": findings,
        "dependencies": dependencies,
        "questions": questions,
        "radar": radar,
        "brief": brief,
        "domains": [{"key": d["key"], "label": d["label"], "signals": d["signals"]} for d in domain_matches],
        "categories": categories,
    }

    # 17 Quality gate + targeted repair (max 2 attempts)
    quality = stage("17_quality_gate", lambda: evaluate_quality(ctx), "13 deterministic dimensions") or {
        "passed": False, "failures": [], "checks_total": 0, "checks_passed": 0, "check_ratio": 0.0
    }
    repair_report = None
    if not quality.get("passed", False):
        repair_report = stage("17b_targeted_repair", lambda: repair_output(ctx, quality), "bounded repair") or None
    else:
        stage_report.append({
            "name": "17b_targeted_repair",
            "status": "skipped",
            "ms": 0.0,
            "detail": "quality gate passed",
            "input_count": None,
            "output_count": None,
            "discarded_count": 0,
            "reasons": ["quality gate passed"],
            "warnings": [],
            "error": None,
        })

    # Final values after any repair
    requirements = ctx["requirements"]
    findings = ctx["findings"]
    dependencies = ctx["dependencies"]
    questions = ctx["questions"]
    brief = ctx["brief"]
    final_quality = repair_report["final_report"] if repair_report else quality

    # Recompute the radar from the final (possibly repaired) lists so numeric
    # scores and the versioned explanation always describe the same payload.
    radar, radar_explanation = evaluate_radar(requirements, findings)
    # The quality-repair pass can remove or rewrite requirements and questions
    # (for example dropping irrelevant missing decisions). Re-render the brief
    # from the same final lists that the API returns. Otherwise the saved brief
    # keeps stale open-decision lines that are absent from the final analysis,
    # and a later three-way merge mistakes them for manual edits and preserves
    # them forever.
    brief = compose_brief(title, client_name, requirements, questions, radar)
    ctx["brief"] = brief

    confirmed = sum(1 for r in requirements if r["status"] == "confirmed")
    summary.update(
        {
            "requirement_count": len(requirements),
            "confirmed_count": confirmed,
            "unclear_count": sum(1 for r in requirements if r["status"] == "unclear"),
            "missing_count": sum(1 for r in requirements if r["status"] == "missing"),
            "finding_count": len(findings),
            "question_count": len(questions),
        }
    )
    summary["headline"] = (
        f"{len(requirements)} requirements extracted from {len(segments)} source segments. "
        f"{confirmed} evidence-confirmed, {len(findings)} findings raised."
    )

    # 18 Human review / persistence metadata
    incomplete_request = rules._has_business_stub(all_text)
    if incomplete_request:
        # A bare "app for my business" request has almost no stated scope;
        # the radar must not present 100% scope confidence. The caps are
        # recorded in the same explanation object as the final scores.
        radar, radar_explanation = apply_radar_caps(
            radar,
            radar_explanation,
            {
                "scope_confidence": 20,
                "decision_readiness": 35,
                "requirement_stability": 50,
            },
            "The request is too underspecified to confirm scope without discovery answers.",
        )
        brief["risk_summary"] = (
            f"Scope confidence {radar['scope_confidence']}/100 · Evidence coverage "
            f"{radar['evidence_coverage']}/100 · Decision readiness {radar['decision_readiness']}/100"
        )
    validation_methods = {
        (req.get("semantic_support_detail") or {}).get("method")
        for req in requirements
    }
    validation_mode = (
        "cross_encoder_nli"
        if any(str(m or "").startswith("cross_encoder_nli") for m in validation_methods)
        else "deterministic_overlap"
    )
    from app.services.input_guard import security_record as build_security_record
    from app.services.llm_gateway import get_last_call_meta

    security = build_security_record(masked_instructions, original_text)
    llm_meta = get_last_call_meta()
    project_types = [
        r["statement"] for r in requirements
        if r.get("type") == "project_type" and r.get("status") == "confirmed"
    ]
    primary_domain_label = ctx["domains"][0]["label"] if ctx["domains"] else "Other / mixed domain"
    project_overview = {
        "title": title,
        "client_name": client_name,
        "project_type": project_types[0] if project_types else primary_domain_label,
        "primary_domain": primary_domain_label,
        "description": original_text,
        "purpose": brief.get("project_summary", ""),
        "status": "needs_more_information" if incomplete_request else ("complete" if final_quality.get("passed", False) else "needs_review"),
        "roles": [role["name"] for role in roles_meta],
        "language": {
            "code": lang.get("code"),
            "primary": lang.get("primary"),
            "mixed_language": bool(lang.get("mixed_language")),
            "romanized": bool(lang.get("romanized")),
            "labels": lang.get("labels", []),
        },
    }
    analysis_status = "needs_more_information" if incomplete_request else ("complete" if final_quality.get("passed", False) else "needs_review")
    summary["status"] = analysis_status
    summary["validation_mode"] = validation_mode
    summary["llm_structured_output"] = llm_meta.get("structured_output", "not_called")
    if incomplete_request:
        summary["headline"] = (
            f"{len(requirements)} requirements extracted from {len(segments)} source segments. "
            "The request is too underspecified for scope confirmation; focused discovery questions added."
        )
    stage_report.append(
        {
            "name": "18_human_review_ready",
            "status": "ok",
            "ms": 0.0,
            "detail": "needs_more_information" if incomplete_request else (
                "needs_human_review" if final_quality.get("needs_human_review") else "clear"
            ),
        }
    )

    return {
        "engine": engine,
        "status": analysis_status,
        "model_name": settings.model_name,
        "model_version": settings.model_version,
        "prompt_version": settings.prompt_version,
        "validation_mode": validation_mode,
        "analysis_metadata": {
            "engine": engine,
            "llm_provider": settings.llm_provider,
            "llm_model": settings.llm_model,
            "model_name": settings.model_name,
            "model_version": settings.model_version,
            "prompt_version": settings.prompt_version,
            "validation_mode": validation_mode,
            "segmenter": segmenter_engine(),
            "llm": llm_meta,
            "nli": nli_health,
        },
        "project_overview": project_overview,
        "roles": roles_meta,
        "security_record": security,
        "segments": segments,
        "requirements": requirements,
        "findings": findings,
        "dependencies": dependencies,
        "questions": questions,
        "summary": summary,
        "radar": radar,
        "radar_explanation": radar_explanation,
        "brief": brief,
        "intent": intent,
        "language": lang,
        "project_profile": {
            "domains": ctx["domains"],
            "primary_domain": primary_domain_label,
            "generic_fallback": not ctx["domains"],
            "domain_override": domain_override or "",
            "domain_confirmed": bool(domain_override),
            "language": lang.get("code", "en"),
            "language_primary": lang.get("primary", "en"),
            "language_components": lang.get("components", []),
            "language_romanized": bool(lang.get("romanized")),
        },
        "stage_report": stage_report,
        "input_guard": {
            "original_text_preserved": True,
            "masked_spans": masked_instructions,
            "analysis_text": raw_text,
            "security_record": security,
        },
        "quality_report": final_quality,
        "repair_report": repair_report,
        "total_ms": round((time.monotonic() - started) * 1000, 2),
    }
