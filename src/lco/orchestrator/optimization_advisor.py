# RECONSTRUCTED ENGINEERING FILE
# Rebuilt from LCO recovery evidence and verified contracts.
# Classification: RECONSTRUCTED_ENGINEERING_HIGH
# Sources: critical_path_analyzer imports and report contract.
class OptimizationAdvisor:
    def suggest(self, timings, bottlenecks):
        suggestions=[]
        for item in sorted(timings.values(), key=lambda value: value.node_id):
            if item.total_slack > 0:
                suggestions.append(f'consider scheduling {item.node_id} within {item.total_slack:g}s slack')
        for bottleneck in sorted(bottlenecks, key=lambda value: value.node_id):
            suggestions.append(f'reduce duration of bottleneck {bottleneck.node_id}')
        return suggestions
