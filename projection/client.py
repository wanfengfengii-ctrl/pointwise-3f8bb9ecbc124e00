"""Archive-side HTTP client for the independent projector store.

The projector keeps its own database; the archive may only reach it over HTTP.
Inconclusive transport problems become :class:`ProjectorUnavailable` so the
cued-release workflow can answer 202 and keep the request retryable.
"""
import json
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.request import urlopen

from program.catalog import missing


class ProjectorUnavailable(Exception):
    """Raised when the projector answer cannot establish a final verdict."""


def _get(base, path):
    try:
        with urlopen(f'{base}{path}', timeout=4) as response:
            return json.load(response)
    except HTTPError as error:
        with error:
            if error.code == 404:
                return None
            raise ProjectorUnavailable(f'Projector answered HTTP {error.code}') from error
    except (OSError, HTTPException, ValueError) as error:
        raise ProjectorUnavailable('Cannot reach the projector') from error


def fetch_display(base, display_id):
    """Return the original receipt of one display turn.

    A 404 means the projector has definitively no such turn.
    """
    receipt = _get(base, f'/v1/display?display_id={display_id}')
    if receipt is None:
        raise missing('display', display_id)
    return receipt


def fetch_current(base, screening):
    """Return the screening's current display, or None when nothing is shown."""
    return _get(base, f'/v1/display?screening={screening}')
