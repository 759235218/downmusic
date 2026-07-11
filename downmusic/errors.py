class DownmusicError(Exception):
    """Base class for expected application failures."""


class ConfigError(DownmusicError, ValueError):
    """Raised when configuration cannot be loaded or validated."""


ConfigurationError = ConfigError


class ProviderError(DownmusicError):
    """Raised when a search provider request fails."""


class ProviderResponseError(ProviderError):
    """Raised when a provider returns an unusable response."""


class ResolverError(DownmusicError):
    """Raised when a media URL cannot be resolved."""


class MediaUnavailableError(ResolverError):
    """Raised when no requested quality is available."""


class RateLimitedError(ResolverError, ProviderError):
    """Raised when a source has rate-limited a request."""


class BlockedSourceError(ResolverError, ProviderError):
    """Raised when a source has blocked requests for this process."""


class DownloadError(DownmusicError):
    """Raised when a media download fails."""


class InvalidMediaError(DownloadError):
    """Raised when a response is not recognized as audio media."""
