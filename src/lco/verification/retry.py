# RECONSTRUCTED ENGINEERING FILE
# Rebuilt from LCO recovery evidence and verified contracts.
# Classification: RECONSTRUCTED_ENGINEERING_HIGH
# Sources: test_verification_engine_chapter_7_7.py.
class RetryController:
    def may_retry(self,result,attempt,policy,repaired=False):
        return attempt < policy.maximum_attempts and result.retryable and (policy.allow_simple_retry or repaired)
