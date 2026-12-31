# RECONSTRUCTED ENGINEERING FILE
# Classification: RECONSTRUCTED_ENGINEERING_HIGH
# Sources: dependency graph validator test assertions.

from lco.core.exceptions import DependencyGraphValidationError
class DependencyValidator:
    def validate(self,graph):
        ids={n.node_id for n in graph.nodes}
        if any(e.source_id not in ids or (e.target_id not in ids and not (e.kind.value in ('IMPORTS','REFERENCES') and e.target_id.startswith('module:'))) for e in graph.edges): raise DependencyGraphValidationError('orphan edge')
        if graph.checksum_value is not None and graph.checksum_value != graph.checksum: raise DependencyGraphValidationError('checksum mismatch')
        return graph
