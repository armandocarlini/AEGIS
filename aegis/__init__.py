"""AEGIS: detecção de bugs em produção com Machine Learning + debug por agente com aprovação humana."""
__version__ = "1.0.0"

import os as _os

# The Claude model the developer agent (Claude Code CLI) runs on. It is pinned instead of using the CLI
# default so every run states which model produced the diagnosis. Override with AEGIS_AGENT_MODEL.
DEFAULT_AGENT_MODEL = "claude-opus-5-5"


def agent_model() -> str:
    return _os.environ.get("AEGIS_AGENT_MODEL", "").strip() or DEFAULT_AGENT_MODEL
