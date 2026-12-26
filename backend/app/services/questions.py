"""Question builder: findings and dependencies become a prioritised queue."""

import re
from typing import Any

PRIORITY = {
    1: "blocking",
    2: "planning",
    3: "refinement",
}
SEVERITY_PRIORITY = {
    "conflict": 1,
    "missing_decision": 2,
    "dependency": 1,
    "vague_term": 3,
    "acceptance_gap": 3,
}


_STOP_QUESTION_WORDS = {
    "which", "should", "what", "when", "that", "with", "this", "have", "from", "must",
    "whose", "where", "about", "please", "confirm", "the", "and", "for", "are", "will",
    "how", "does", "need", "handled", "your", "you",
}


def _question_key(text: str) -> str:
    words = [w for w in re.findall(r"[a-z]{3,}", (text or "").lower()) if w not in _STOP_QUESTION_WORDS]
    return " ".join(sorted(set(words)))


def _lifecycle_defaults(question: dict[str, Any], *, rule_id: str = "", parent_id: str = "") -> dict[str, Any]:
    """Deterministic lifecycle metadata attached to every question."""
    question.setdefault("normalized_answer", "")
    question.setdefault("answer_branch", "")
    question.setdefault("rule_id", rule_id or "generic")
    question.setdefault("parent_question_id", parent_id)
    question.setdefault("lineage", {"triggered_by_question_id": parent_id} if parent_id else {})
    question.setdefault("follow_up_state", "open" if not parent_id else "open")
    question.setdefault("retired_reason", "")
    question.setdefault("retired_at", "")
    question.setdefault("follow_up_ids", [])
    question.setdefault("answer_history", [])
    question.setdefault("answer_revision", 0)
    question.setdefault("linked_requirement_id", "")
    question.setdefault("answered_at", "")
    question.setdefault("answered_by", "")
    return question


def build_questions(findings: list[dict[str, Any]], dependencies: list[dict[str, Any]]) -> list[dict[str, Any]]:
    questions: list[dict[str, Any]] = []
    sort_keys: list[tuple[int, int]] = []
    index_by_key: dict[str, int] = {}
    topic_index: list[tuple[frozenset[str], int]] = []

    def find_duplicate(key: str, topic: frozenset[str], threshold: float) -> int | None:
        if key and key in index_by_key:
            return index_by_key[key]
        if topic:
            for existing_topic, index in topic_index:
                if len(topic & existing_topic) / max(1, len(topic | existing_topic)) >= threshold:
                    return index
        return None

    def register(key: str, topic: frozenset[str], index: int) -> None:
        if key:
            index_by_key[key] = index
        if topic:
            topic_index.append((topic, index))

    for finding in findings:
        number = finding.get("priority_num") or SEVERITY_PRIORITY.get(finding["type"], 3)
        question = finding.get("clarification_question") or finding["title"]
        key = _question_key(question)
        topic = frozenset(w for w in key.split() if len(w) >= 4)
        existing = find_duplicate(key, topic, 0.75)
        if existing is not None:
            # The same question can be raised by an ambiguity finding and by a
            # missing-decision finding. Keep one question at the higher priority
            # (lower priority number) so a critical decision is not buried as
            # an optional refinement.
            if number < questions[existing]["priority_num"]:
                questions[existing].update(
                    {
                        "text": question,
                        "priority": PRIORITY[number],
                        "priority_num": number,
                        "finding_id": finding["id"],
                        "evidence": finding.get("evidence", []),
                    }
                )
                sort_keys[existing] = (int(number), int(finding.get("order", 1000)))
            continue
        index = len(questions)
        register(key, topic, index)
        sort_keys.append((int(number), int(finding.get("order", 1000))))
        questions.append(
            _lifecycle_defaults(
                {
                    "id": f"q_{finding['id']}",
                    "text": question,
                    "category": finding["dimension"],
                    "priority": PRIORITY[number],
                    "priority_num": number,
                    "finding_id": finding["id"],
                    "evidence": finding.get("evidence", []),
                    "status": "open",
                    "resolved": False,
                    "answer": "",
                },
                rule_id=str(finding.get("type") or "generic"),
            )
        )
    for dependency in dependencies:
        if dependency.get("ask_question") is False:
            continue
        target = dependency.get("to_decision", "")
        key = _question_key(target)
        if not key or find_duplicate(key, frozenset(w for w in key.split() if len(w) >= 4), 0.5) is not None:
            continue
        topic = frozenset(w for w in key.split() if len(w) >= 4)
        index = len(questions)
        register(key, topic, index)
        sort_keys.append((1, 900))
        questions.append(
            _lifecycle_defaults(
                {
                    "id": f"q_{dependency['id']}",
                    "text": f"Please confirm: {target}",
                    "category": "dependencies",
                    "priority": "blocking",
                    "priority_num": 1,
                    "finding_id": "",
                    "evidence": [],
                    "status": "open",
                    "resolved": False,
                    "answer": "",
                },
                rule_id=str(dependency.get("rule_id") or "dependency"),
            )
        )
    # Stable ordering: critical questions first, then the order the findings
    # were produced in (domain decisions carry their own explicit order), then
    # optional refinement questions. No random id tie-breaker.
    ordered = [question for _, question in sorted(zip(sort_keys, questions), key=lambda pair: pair[0])]
    return ordered


def answer_question(questions: list[dict[str, Any]], question_id: str, answer: str) -> list[dict[str, Any]]:
    for question in questions:
        if question["id"] == question_id:
            question["answer"] = answer
            question["status"] = "answered" if answer else "open"
            question["resolved"] = bool(answer)
    return questions
