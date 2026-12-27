"""Published prompt texts and their independent revisions."""

from .choose import ASK
from .choose import VERSION as CHOOSE_VERSION
from .extract import EXTRACT
from .extract import VERSION as EXTRACT_VERSION
from .plan import PLAN
from .plan import VERSION as PLAN_VERSION

VERSIONS = {"plan": PLAN_VERSION, "choose": CHOOSE_VERSION, "extract": EXTRACT_VERSION}

__all__ = ["ASK", "EXTRACT", "PLAN", "VERSIONS"]
