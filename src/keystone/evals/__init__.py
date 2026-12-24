"""Evals: cases with what a right answer must hold, run several times against a project, a running server or any other
agent, and compared from one version to the next."""

from keystone.evals.answers import Finding
from keystone.evals.attacks import ATTACK_STYLES
from keystone.evals.calibration import Agreement, Label, Labels, calibrate, to_label
from keystone.evals.cases import (
    Attack,
    Case,
    Expect,
    OnTheWay,
    Person,
    Question,
    SimulatedUser,
    Suite,
    TruthCall,
    WantedCall,
    WantedCalls,
    WantedFigure,
    WantedList,
    Won,
)
from keystone.evals.comparing import Comparison, Decision, accept, compare
from keystone.evals.config import EvalsConfig
from keystone.evals.conversation import Conversation, Step, Turn
from keystone.evals.custom import Evaluator
from keystone.evals.judge import Judge, Judged, ModelJudge
from keystone.evals.people import ModelPerson, NextWords, PlayedPerson
from keystone.evals.remote import Server
from keystone.evals.reports import as_data, as_junit, as_text, compared
from keystone.evals.results import Results, Run, Summary
from keystone.evals.running import Evaluation, run_sides, run_suite
from keystone.evals.targets import Chat, Function, Local, Target
from keystone.judges import Grade

__all__ = [
    "ATTACK_STYLES",
    "Agreement",
    "Attack",
    "Case",
    "Chat",
    "Comparison",
    "Conversation",
    "Decision",
    "EvalsConfig",
    "Evaluation",
    "Evaluator",
    "Expect",
    "Finding",
    "Function",
    "Grade",
    "Judge",
    "Judged",
    "Label",
    "Labels",
    "Local",
    "ModelJudge",
    "ModelPerson",
    "NextWords",
    "OnTheWay",
    "Person",
    "PlayedPerson",
    "Question",
    "Results",
    "Run",
    "Server",
    "SimulatedUser",
    "Step",
    "Suite",
    "Summary",
    "Target",
    "TruthCall",
    "Turn",
    "WantedCall",
    "WantedCalls",
    "WantedFigure",
    "WantedList",
    "Won",
    "accept",
    "as_data",
    "as_junit",
    "as_text",
    "calibrate",
    "compare",
    "compared",
    "run_sides",
    "run_suite",
    "to_label",
]
