"""The model a task runs on, when it names one instead of its Agent's own."""

from typing import List, Optional, Tuple

from common.log import logger


def available_models() -> List[dict]:
    """Providers with a credential on file and their models, as the chat's
    model switcher lists them."""
    try:
        from channel.web.api.sessions import _session_model_catalog

        return _session_model_catalog()
    except Exception as e:
        logger.warning(f"[Task] Model list unavailable: {e}")
        return []


def resolve(model: str, provider: str = "") -> Optional[Tuple[str, str]]:
    """``(provider, model)`` for a model that can be used here, matched
    case-insensitively and within ``provider`` when one is given. None when
    it cannot, so the task runs on its Agent's own model."""
    model = (model or "").strip()
    if not model:
        return None
    provider = (provider or "").strip()
    wanted = model.lower()
    for group in available_models():
        if provider and group.get("id") != provider:
            continue
        for name in group.get("models") or []:
            if str(name).lower() == wanted:
                return group["id"], name
    return None


def pin(task: dict, session_id: str, agent_id: str) -> None:
    """Point the task's session at the model the task names, or back at the
    Agent's own when it names none that can be used."""
    if not (task.get("model") or "").strip():
        return
    from agent.workspace import session_prefs

    route = resolve(task["model"], task.get("provider") or "")
    if route is None:
        logger.warning(f"[Task] #{task['id']} model {task['model']!r} is not available; "
                       "running on its Agent's own model")
    try:
        session_prefs.set_prefs(session_id, agent_id,
                                provider=route[0] if route else None,
                                model=route[1] if route else None)
    except Exception as e:
        logger.warning(f"[Task] #{task['id']} could not set its model: {e}")
