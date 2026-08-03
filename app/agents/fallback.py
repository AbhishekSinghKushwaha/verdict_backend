from openai import RateLimitError, APIStatusError, APITimeoutError

RETRYABLE = (RateLimitError, APITimeoutError)


class FallbackChat:
    """Duck-types the two methods our agents use (ainvoke, invoke).
    Primary provider first; on 429/timeout/5xx, retry once on backup."""

    def __init__(self, primary, backup):
        self.primary, self.backup = primary, backup

    async def ainvoke(self, *args, **kwargs):
        try:
            return await self.primary.ainvoke(*args, **kwargs)
        except RETRYABLE:
            return await self.backup.ainvoke(*args, **kwargs)
        except APIStatusError as e:
            if e.status_code >= 500:
                return await self.backup.ainvoke(*args, **kwargs)
            raise

    def invoke(self, *args, **kwargs):
        try:
            return self.primary.invoke(*args, **kwargs)
        except RETRYABLE:
            return self.backup.invoke(*args, **kwargs)