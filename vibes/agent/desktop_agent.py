"""Autonomous multi-step DesktopAgent using Observe (UIA) -> Plan (LLM) -> Act (ActionExecutor)."""

from __future__ import annotations

import asyncio
import logging
import threading
from typing import Awaitable, Callable

from vibes.models import ActionStep, ActionType, DesktopStepPlan, WindowContext
from vibes.windows_control.action_executor import ActionExecutor
from vibes.windows_control.context_inspector import ContextInspector

logger = logging.getLogger("vibes.desktop_agent")


class DesktopAgent:
    """Executes multi-step cross-app Windows goals with UIA observation and safety gates."""

    def __init__(
        self,
        inspector: ContextInspector,
        action_executor: ActionExecutor,
        max_steps: int = 8,
    ) -> None:
        self.inspector = inspector
        self.action_executor = action_executor
        self.max_steps = max_steps

    def run_mission(
        self,
        goal: str,
        planner_fn: Callable[[str, WindowContext, list[str]], Awaitable[DesktopStepPlan]],
        on_progress: Callable[[int, int, str], None] | None = None,
        confirm_fn: Callable[[str, str], bool] | None = None,
        abort_event: threading.Event | None = None,
    ) -> tuple[bool, str]:
        history: list[str] = []

        for step_num in range(1, self.max_steps + 1):
            if abort_event is not None and abort_event.is_set():
                return False, "Mission aborted"

            if on_progress:
                on_progress(step_num, self.max_steps, "Inspecting desktop UI...")

            ctx = self.inspector.capture(include_tree=True)
            plan = asyncio.run(planner_fn(goal, ctx, history))

            if abort_event is not None and abort_event.is_set():
                return False, "Mission aborted"

            if plan.done or plan.action.upper() == "DONE":
                return True, plan.summary or plan.thought or "Desktop mission complete"

            desc = plan.thought or f"{plan.action} {plan.args}"
            if on_progress:
                on_progress(step_num, self.max_steps, desc)

            # Safety Gate for destructive OS actions
            if plan.action.upper() == "WINDOW_OP" and str(plan.args.get("op", "")).upper() == "CLOSE":
                if confirm_fn is not None:
                    approved = confirm_fn(
                        "Confirm Close Window",
                        f"Close active window '{ctx.window_title[:45]}'?",
                    )
                    if not approved:
                        return False, "Cancelled closing window"

            try:
                act_type = ActionType(plan.action.upper())
            except ValueError:
                return False, f"Unknown desktop action: {plan.action}"

            ok, msg = self.action_executor.execute_plan(
                [ActionStep(type=act_type, args=plan.args)],
                context=ctx,
                cancel_event=abort_event,
            )
            history.append(f"Step {step_num}: {plan.action} {plan.args} -> {msg}")
            if not ok:
                return False, msg

            if abort_event is not None:
                if abort_event.wait(0.35):
                    return False, "Mission aborted"

        return False, f"Reached max steps ({self.max_steps})"

