class SecurityValidator:
    def validate(self, payload: str) -> bool:
        return not any(
            secret in payload.lower() for secret in ("api_key", "token", "cookie")
        )
