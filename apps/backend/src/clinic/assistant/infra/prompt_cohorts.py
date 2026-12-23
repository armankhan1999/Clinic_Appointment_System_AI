"""The version of each chat prompt the tenant in context runs, from the prompt registry (P6-S05-T02;
P6-S05-AC2, AC3; backend LLD 9.9; ADR-216).

`domain.cohorts.chosen` picks a rollout per prompt key: the tenant's own, then the percentage cohort, then
the last completed one, so a rollback puts the previous version back. A version is used only when this
process has its file, its content hash (`registry.hashes`) is the registered one, and it names the tools
the code gives the model; otherwise the version the code ships with applies and the mismatch is logged.
Every earlier version stays in the image, so a rollback needs no deploy. Choices are kept per tenant for
`TTL_S`, so a promotion or a rollback reaches every process within that time.
"""

import time
import uuid
from collections import OrderedDict
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any, Final

import structlog

from clinic.agent.tools import ToolSpec
from clinic.assistant.domain.cohorts import Rollout, chosen
from clinic.assistant.infra.rollouts import RolloutStore
from clinic.assistant.prompts.registry import Prompt, PromptError, hashes, load_prompt
from clinic.shared.db.unit_of_work import UnitOfWork

log = structlog.get_logger(__name__)

TTL_S: Final = 30.0
MAX_TENANTS: Final = 10_000


@dataclass(frozen=True, slots=True)
class ChosenPrompt:
    prompt: Prompt
    version_id: uuid.UUID | None  # the platform.prompt_versions row of the rollout that chose it, if any


class PromptCohorts:
    def __init__(
        self,
        platform_schema: str,
        specs: Iterable[ToolSpec[Any]],
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._store = RolloutStore(platform_schema)
        self._specs = tuple(specs)
        self._clock = clock
        self._known: OrderedDict[uuid.UUID, tuple[float, dict[str, ChosenPrompt]]] = OrderedDict()
        self._content: dict[tuple[str, int], str] = {}

    async def choose(self, uow: UnitOfWork, defaults: Mapping[str, Prompt]) -> dict[str, ChosenPrompt]:
        """Per name of `defaults` (a route, "" for the main prompt), the prompt this tenant runs."""
        tenant = uow.context.tenant_id
        now = self._clock()
        known = self._known.get(tenant)
        if known is not None and now - known[0] < TTL_S and known[1].keys() == defaults.keys():
            self._known.move_to_end(tenant)
            return known[1]
        rollouts = await self._store.read(uow, {prompt.key for prompt in defaults.values()})
        found = {}
        for name, default in defaults.items():
            rollout = chosen(default.key, tenant, rollouts[default.key])
            found[name] = ChosenPrompt(default, None) if rollout is None else self._usable(rollout, default)
        self._known[tenant] = (now, found)
        self._known.move_to_end(tenant)
        while len(self._known) > MAX_TENANTS:
            self._known.popitem(last=False)
        return found

    def _usable(self, rollout: Rollout, default: Prompt) -> ChosenPrompt:
        key, version = default.key, rollout.version
        try:
            if (content := self._content.get((key, version))) is None:
                content = self._content.setdefault((key, version), hashes(key, version, self._specs)[1])
            prompt = load_prompt(key, version)
        except PromptError as exc:
            log.warning("prompt_version_unusable", prompt_key=key, prompt_version=version, reason=str(exc))
            return ChosenPrompt(default, None)
        if bytes.fromhex(content) != rollout.content_sha256:
            log.warning("prompt_version_hash_mismatch", prompt_key=key, prompt_version=version)
            return ChosenPrompt(default, None)
        if set(prompt.front.tools) != set(default.front.tools):
            # The version was evaluated with other tools than this code gives the model.
            log.warning("prompt_version_tools_differ", prompt_key=key, prompt_version=version)
            return ChosenPrompt(default, None)
        return ChosenPrompt(prompt, rollout.version_id)
