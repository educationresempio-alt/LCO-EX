class InstallationValidator:
    def validate(self, root) -> bool:
        return root.exists()
