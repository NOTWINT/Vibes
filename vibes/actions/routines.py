"""Workspace Routine ('Vibe Modes') runner chaining hardware, apps, timers, and webhooks."""

from __future__ import annotations

import asyncio
import logging

from vibes.actions.timers import TimerManager
from vibes.actions.webhooks import fire_webhook
from vibes.models import ActionStep, ActionType, WebhookTrigger, WorkspaceRoutine
from vibes.windows_control.action_executor import ActionExecutor
from vibes.windows_control.system_controls import SystemControls

logger = logging.getLogger("vibes.actions.routines")


class RoutineRunner:
    """Executes a WorkspaceRoutine's steps cleanly in sequence."""

    @staticmethod
    def run(
        routine: WorkspaceRoutine,
        system_controls: SystemControls,
        action_executor: ActionExecutor,
        timer_manager: TimerManager,
        webhooks: list[WebhookTrigger] | None = None,
    ) -> tuple[bool, str]:
        if not routine.steps:
            return True, f"{routine.name.title()} activated"

        for step in routine.steps:
            act = step.action.strip().lower()
            val = step.value.strip()
            try:
                if act == "set_brightness":
                    system_controls.set_brightness(int(val))
                elif act == "set_volume":
                    system_controls.set_volume(int(val))
                elif act == "mute_app":
                    system_controls.set_app_mute(val, True)
                elif act == "open_app":
                    action_executor.app_launcher.launch(val)
                elif act == "open_url":
                    action_executor.execute_step(
                        ActionStep(type=ActionType.OPEN_URL, args={"url": val})
                    )
                elif act == "dark_mode":
                    system_controls.set_theme_mode("dark")
                elif act == "light_mode":
                    system_controls.set_theme_mode("light")
                elif act == "start_timer":
                    secs = int(val) if val.isdigit() else 1500
                    timer_manager.start_timer(secs, label=routine.name.title())
                elif act == "fire_webhook" and webhooks:
                    for wh in webhooks:
                        if wh.trigger_phrase.strip().lower() == val.lower():
                            asyncio.run(fire_webhook(wh, transcript=routine.name, app="routine"))
                            break
            except Exception as exc:
                logger.warning("Routine '%s' step %s(%s) failed: %s", routine.name, act, val, exc)

        return True, f"{routine.name.title()} activated"

