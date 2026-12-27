"""Compatibility imports for the optional foreground-only API adapter."""

from .reading_agent.llm.external import ExternalModel, load_external_model

__all__ = ["ExternalModel", "load_external_model"]
