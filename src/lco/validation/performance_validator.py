class PerformanceValidator:
    def validate(self, duration_seconds: float, limit_seconds: float) -> bool:
        return duration_seconds <= limit_seconds
