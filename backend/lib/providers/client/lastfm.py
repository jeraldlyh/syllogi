from typing import Any, ClassVar

import httpx

from lib.env import get_environment_variable
from lib.models.provider import ProviderAuthError


class LastFMClient:
    """Shared HTTP client for the Last.fm API."""

    _AUTH_ERROR_CODES: ClassVar[dict[str, str]] = {
        "10": "Last.fm rejected the API key as invalid; check LASTFM_API_KEY.",
        "26": "Last.fm suspended the API key; contact Last.fm support or request a new key.",
    }
    _AUTH_ERROR_HINTS = (
        "api key",
        "subscription",
        "upgrade",
    )

    async def _http(
        self,
        path: str = "",
        method: str = "GET",
        params: dict[str, Any] | None = None,
        headers: dict[str, Any] | None = None,
        json: dict[str, Any] | list[Any] | None = None,
        data: dict[str, Any] | None = None,
        timeout: float = 30.0,
    ) -> Any:
        """HTTP helper for the Last.fm API."""

        base_headers = {
            "Content-Type": "application/json",
        }
        api_key = get_environment_variable("LASTFM_API_KEY", ignore_error=False)
        api_url = get_environment_variable("LASTFM_URL", ignore_error=False)

        default_params = {
            "api_key": api_key,
            "format": "json",
        }
        default_params.update(params or {})

        async with httpx.AsyncClient() as client:
            response = await client.request(
                method=method.upper(),
                url=f"{api_url}{path}",
                headers={**base_headers, **(headers or {})},
                params={**default_params},
                json=json,
                data=data,
                timeout=timeout,
            )
        try:
            payload = response.json()
        except ValueError:
            payload = None

        error = str(payload.get("error")) if isinstance(payload, dict) else ""
        message = str(payload.get("message", "")) if isinstance(payload, dict) else ""

        if error != "29":
            if error in self._AUTH_ERROR_CODES:
                raise ProviderAuthError(self._AUTH_ERROR_CODES[error])

            if response.status_code in (401, 403) or any(
                hint in message.casefold() for hint in self._AUTH_ERROR_HINTS
            ):
                raise ProviderAuthError(
                    "Last.fm rejected the API key; the key owner may need a Last.fm Pro "
                    "subscription from 1 December 2026, and ListenBrainz is a free "
                    "alternative for recommendations."
                )

        response.raise_for_status()

        if response.status_code == 204 or not response.content:
            return None
        return response.json()

    def _get_nested_value(self, data: Any, path: str) -> Any:
        value: Any = data

        for key in path.split("."):
            if not isinstance(value, dict):
                return None
            value = value.get(key)
        return value
