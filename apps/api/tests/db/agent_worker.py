"""A worker that dies mid-action, for ``test_agent.py``.

Run as ``python -m tests.db.agent_worker <database url> <case id> <decision id>``
from ``apps/api``. It resumes the case's graph with the decision and kills its
own process (``os._exit``, no cleanup, no exception handlers) straight after the
first action has taken effect outside, before that action is recorded as done.
"""

import asyncio
import os
import sys
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from driftline.agents.db import DbJournal, DbStore, DbToolbox
from driftline.agents.graph import CaseGraph, Deps
from driftline.agents.policy import load_policy
from driftline.agents.ports import CaseFacts
from driftline.agents.runner import Agent, Limits, postgres_checkpointer
from driftline.core.db import make_sessionmaker
from driftline.ml.paths import repo_root
from driftline.sim.carrier import Faults
from tests.agents.fakes import ScriptedModels

KILLED = 3


class DiesAfterFirstEffect(DbToolbox):
    async def perform(
        self, case: CaseFacts, kind: str, payload: dict[str, Any], key: str, at: datetime
    ) -> bool:
        await super().perform(case, kind, payload, key, at)
        os._exit(KILLED)


async def main(url: str, case_id: str, decision_id: int) -> None:
    engine = create_async_engine(url, poolclass=NullPool)
    sessions = make_sessionmaker(engine)
    policy = load_policy((repo_root() / "config" / "policy.toml").read_text(encoding="utf-8"))
    async with postgres_checkpointer(url) as saver:
        deps = Deps(
            DbStore(sessions),
            DiesAfterFirstEffect(sessions, Faults(timeout=0, error=0, conflict=0)),
            DbJournal(sessions),
            ScriptedModels(),
            policy,
        )
        agent = Agent(
            sessions,
            CaseGraph(deps).compile(saver),
            policy,
            Limits("replay", 10, 3, timedelta(minutes=5)),
        )
        await agent.run(case_id, decision_id)


if __name__ == "__main__":
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    asyncio.run(main(sys.argv[1], sys.argv[2], int(sys.argv[3])))
    sys.exit(0)
