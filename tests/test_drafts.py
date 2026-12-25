"""What an agent written over HTTP may hold."""

from typing import Any

import pytest

from keystone.agents import Keystone
from keystone.core.specs import WorkerSpec
from keystone.models.scripted import ScriptedChatModel
from keystone.server.drafts import read_draft


class Models:
    def get(self, name: str | None = None, effort: Any = None) -> ScriptedChatModel:
        return ScriptedChatModel()

    def names(self) -> list[str]:
        return ["m"]

    def context_tokens(self, name: str | None = None) -> int:
        return 32_000


def problems(**draft: Any) -> list[str]:
    keystone = Keystone([WorkerSpec.model_validate({"name": "a", "kind": "worker", "description": "d"})],
                        models=Models())
    return [p.location.path for p in read_draft(keystone, "a", {"kind": "worker", "description": "d", **draft})[1]
            if p.location]


@pytest.mark.parametrize("criterion", [{"impl": "some.module:Judge"}, "rubrics/own.md"])
def test_a_rubric_names_no_code_and_no_file(criterion: Any) -> None:
    assert problems(report={"rubric": {"criteria": ["It is short.", criterion]}}) \
        == ["agents.a.report.rubric.criteria[1]"]


def test_plain_criteria_are_fine() -> None:
    assert problems(report={"rubric": ["It says when the loan ends."]}) == []


def test_a_rubric_model_is_one_of_the_projects() -> None:
    assert problems(report={"rubric": {"criteria": ["It is short."], "model": "other"}}) \
        == ["agents.a.report.rubric.model"]
