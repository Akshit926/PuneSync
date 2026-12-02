"""Shared PuneSync application state.

Holds a single :class:`~shared.repository.PuneSyncRepository` instance that is
injected into both Stage-3 microservices so rider pulses, active trips, and
live diversions are visible across the ``/api/transit`` and ``/api/traffic``
routers.
"""

import os
import sys

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from shared.repository import PuneSyncRepository  # noqa: E402

shared_repo = PuneSyncRepository()
