from .harness import WindowsAcceptanceHarness


class FaultCampaign:
    def run_all(self, root):
        return WindowsAcceptanceHarness(root).run_all()
