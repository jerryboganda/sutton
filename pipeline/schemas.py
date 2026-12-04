"""JSON schemas for Phase 2 study-card synthesis, flowchart OCR, and Gate-2 verification."""

STUDY_CARD_SCHEMA = {
    "type": "object",
    "required": [
        "topic_title",
        "exam_tier",
        "core_pattern",
        "modality_of_choice",
        "key_imaging_findings",
        "top_differentials",
        "cutoffs_and_staging",
        "pitfalls_and_contraindications",
        "next_best_step",
        "toacs_viva_script",
        "bullets_with_provenance",
        "flashcards",
        "entities",
        "skipped_fluff_summary",
    ],
    "additionalProperties": False,
    "properties": {
        "topic_title": {"type": "string"},
        "exam_tier": {"type": "integer", "enum": [1, 2, 3]},
        "core_pattern": {"type": "string"},
        "modality_of_choice": {"type": "string"},
        "key_imaging_findings": {"type": "array", "items": {"type": "string"}},
        "top_differentials": {"type": "array", "items": {"type": "string"}},
        "cutoffs_and_staging": {"type": "array", "items": {"type": "string"}},
        "pitfalls_and_contraindications": {"type": "array", "items": {"type": "string"}},
        "next_best_step": {"type": "string"},
        "toacs_viva_script": {"type": "string"},
        "bullets_with_provenance": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["section", "bullet", "source_chunk_ids", "supporting_quote"],
                "additionalProperties": False,
                "properties": {
                    "section": {
                        "type": "string",
                        "enum": [
                            "modality",
                            "finding",
                            "differential",
                            "cutoff_staging",
                            "pitfall",
                            "management",
                            "viva",
                        ],
                    },
                    "bullet": {"type": "string"},
                    "source_chunk_ids": {
                        "type": "array",
                        "minItems": 1,
                        "items": {"type": "string"},
                    },
                    "supporting_quote": {"type": "string"},
                },
            },
        },
        "flashcards": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["card_type", "front", "back", "source_chunk_ids"],
                "additionalProperties": False,
                "properties": {
                    "card_type": {"type": "string", "enum": ["seq_ddx", "cutoff", "sign", "physics_safety"]},
                    "front": {"type": "string"},
                    "back": {"type": "string"},
                    "source_chunk_ids": {
                        "type": "array",
                        "minItems": 1,
                        "items": {"type": "string"},
                    },
                },
            },
        },
        "entities": {
            "type": "object",
            "required": ["diseases", "signs", "modalities", "lexicons_staging"],
            "additionalProperties": False,
            "properties": {
                "diseases": {"type": "array", "items": {"type": "string"}},
                "signs": {"type": "array", "items": {"type": "string"}},
                "modalities": {"type": "array", "items": {"type": "string"}},
                "lexicons_staging": {"type": "array", "items": {"type": "string"}},
            },
        },
        "skipped_fluff_summary": {"type": "string"},
    },
}

FLOWCHART_OCR_SCHEMA = {
    "type": "object",
    "required": ["figure_id", "label", "entry_node", "decision_rules", "key_cutoffs", "summary_bullets"],
    "additionalProperties": False,
    "properties": {
        "figure_id": {"type": "string"},
        "label": {"type": "string"},
        "entry_node": {"type": "string"},
        "decision_rules": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["condition_path", "action_or_diagnosis"],
                "additionalProperties": False,
                "properties": {
                    "condition_path": {"type": "string"},
                    "action_or_diagnosis": {"type": "string"},
                },
            },
        },
        "key_cutoffs": {"type": "array", "items": {"type": "string"}},
        "summary_bullets": {"type": "array", "items": {"type": "string"}},
    },
}

AUDIT_VERDICT_SCHEMA = {
    "type": "object",
    "required": ["overall_status", "claim_checks", "critical_issues"],
    "additionalProperties": False,
    "properties": {
        "overall_status": {"type": "string", "enum": ["PASS", "NEEDS_REVISION"]},
        "claim_checks": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["bullet_index", "verdict", "reason"],
                "additionalProperties": False,
                "properties": {
                    "bullet_index": {"type": "integer"},
                    "verdict": {"type": "string", "enum": ["SUPPORTED", "PARTIAL", "UNSUPPORTED", "CONTRADICTED"]},
                    "reason": {"type": "string"},
                },
            },
        },
        "critical_issues": {"type": "array", "items": {"type": "string"}},
    },
}
