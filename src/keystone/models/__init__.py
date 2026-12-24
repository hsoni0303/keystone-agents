"""keystone.models: chat models by name, how their calls are made (the fair queue, retries, failures said plainly), the
local-model adapter and a scripted model for tests."""

from keystone.core.principal import Effort
from keystone.models.arguments import repair_json
from keystone.models.caching import PromptCaching, is_marked
from keystone.models.calling import ModelCallMiddleware, ModelCalls
from keystone.models.config import ModelConfig, ModelsSection, Price
from keystone.models.factory import ConfiguredModels, build_model, calls_for, probe_context_tokens
from keystone.models.failures import (
    ContextFullError,
    ModelFailedError,
    ModelRefusedError,
    ModelUnavailableError,
    ReplyBrokenError,
    ReplyCutError,
)
from keystone.models.fitting import FitRequest
from keystone.models.forms import reply
from keystone.models.local import LocalModelMiddleware, adapt
from keystone.models.protocols import ModelProvider
from keystone.models.queue import ModelQueue
from keystone.models.scripted import ScriptedChatModel, call, calls
from keystone.models.spending import METER, Meter, PriceOf, Prices, Spent, Used, reply_in, used_by

__all__ = [
    "METER", "ConfiguredModels", "ContextFullError", "Effort", "FitRequest", "LocalModelMiddleware", "Meter",
    "ModelCallMiddleware", "ModelCalls", "ModelConfig", "ModelFailedError", "ModelProvider", "ModelQueue",
    "ModelRefusedError", "ModelUnavailableError", "ModelsSection", "Price", "PriceOf", "Prices", "PromptCaching",
    "ReplyBrokenError", "ReplyCutError", "ScriptedChatModel", "Spent", "Used", "adapt", "build_model", "call", "calls",
    "calls_for", "is_marked", "probe_context_tokens", "repair_json", "reply", "reply_in", "used_by",
]
