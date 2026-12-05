"""Compare reviewable story content while preserving exact published snapshots."""
from app.services.approved_visual_run import digest


STORY_FIELDS = ("story_id", "title", "description", "acceptance_criteria", "out_of_scope")


def story_snapshot(document):
    return {key: document.get(key) for key in STORY_FIELDS}


def requirements_digest(document):
    # Keep punctuation, words, order, and line boundaries. Empty lines and
    # horizontal spacing are presentation differences for these plain-text fields.
    fields = story_snapshot(document)
    for key in STORY_FIELDS[1:]:
        lines = [" ".join(line.split()) for line in (fields[key] or "").splitlines()]
        fields[key] = [line for line in lines if line]
    return digest(fields)


def equivalent_baseline(document):
    baseline = document.get("review_formatting_baseline")
    if baseline and requirements_digest(baseline) == requirements_digest(document):
        return baseline
    return story_snapshot(document)


def story_matches(record, document):
    identity = record.get("story_requirements_digest")
    if identity:
        return identity == requirements_digest(document)
    return record.get("story_digest") in (
        digest(story_snapshot(document)), digest(equivalent_baseline(document)),
    )
