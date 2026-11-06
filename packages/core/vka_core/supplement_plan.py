"""Generate local research drafts for a validated pair of conflicting citations."""

from vka_core.source_jobs import supplement_question


def conflict_steps(question: str, first_source: str, second_source: str):
    """Keep both source references even when the original question cannot fit."""
    pair = f"来源 {first_source} 和 {second_source}"
    prompts = (
        ("effective_date", f"{pair}的两种说法分别何时生效？有无明确的替代或失效日期？"),
        ("applicability", f"{pair}的两种说法分别适用于哪些对象和条件？它们是否指同一范围？"),
    )
    steps = []
    for kind, prompt in prompts:
        try:
            draft = supplement_question(f"{question} {prompt}")
        except ValueError:
            draft = supplement_question(prompt)
        steps.append({"kind": kind, "question": draft})
    return steps
