"""Exception types raised by the ManageBac client."""

from __future__ import annotations


class ManageBacError(Exception):
    """Base class for all ManageBac MCP errors."""


class ConfigurationError(ManageBacError):
    """Credentials or settings are missing or invalid."""


class AuthenticationError(ManageBacError):
    """ManageBac rejected the login or the session could not be established."""


class CredentialsRejected(AuthenticationError):
    """ManageBac refused the email or password (as opposed to an expired session)."""


class NotFoundError(ManageBacError):
    """The requested ManageBac resource does not exist or is not visible to this account."""


class AccessDeniedError(ManageBacError):
    """The account is signed in but not allowed to view the resource."""


class UpstreamError(ManageBacError):
    """ManageBac returned an unexpected response."""
