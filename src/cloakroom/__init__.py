"""Cloakroom: agents check their secrets at the door."""
from . import build  # noqa: F401  (first: it notes which code this process runs)
from .engine import ModelUnavailable, detect, mask
from .vault import Vault

__all__ = ["mask", "detect", "Vault", "ModelUnavailable"]
__version__ = "1.6.2"
