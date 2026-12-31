# RECONSTRUCTED ENGINEERING FILE
# Classification: RECONSTRUCTED_ENGINEERING_HIGH
# Sources: dependency graph test assertions and core dependency contracts.

import hashlib,json
from pydantic import BaseModel, Field
from lco.core.dependency_models import DependencyNodeKind, DependencyEdgeKind

class DependencyNode(BaseModel):
    node_id:str; kind:DependencyNodeKind; name:str; metadata:dict=Field(default_factory=dict)
class DependencyEdge(BaseModel):
    source_id:str; target_id:str; kind:DependencyEdgeKind
class DependencyGraph(BaseModel):
    repository_id:str; nodes:list[DependencyNode]=Field(default_factory=list); edges:list[DependencyEdge]=Field(default_factory=list); checksum_value:str|None=None
    def _compute_checksum(self):
        data=self.model_dump(mode='json',exclude={'checksum_value'}); return hashlib.sha256(json.dumps(data,sort_keys=True).encode()).hexdigest()
    @property
    def checksum(self): return self._compute_checksum()
    def model_dump_json(self,*a,**k): return super().model_dump_json(*a,**k)
class DependencyBuilder:
    def __init__(self, reference_resolver=None): self.reference_resolver=reference_resolver
    def build(self, repository_id, sources):
        nodes=[DependencyNode(node_id=f'repository:{repository_id}',kind=DependencyNodeKind.REPOSITORY,name=repository_id)]; edges=[]; modules={s.module for s in sources}
        for s in sources:
            mid=f'module:{s.module}'; fid=f'file:{s.path}'; nodes += [DependencyNode(node_id=fid,kind=DependencyNodeKind.FILE,name=s.path),DependencyNode(node_id=mid,kind=DependencyNodeKind.MODULE,name=s.module)]; edges += [DependencyEdge(source_id=f'repository:{repository_id}',target_id=fid,kind=DependencyEdgeKind.CONTAINS),DependencyEdge(source_id=fid,target_id=mid,kind=DependencyEdgeKind.CONTAINS)]
            if '.' in s.module:
                package='.'.join(s.module.split('.')[:-1]); pid=f'package:{package}'
                if not any(n.node_id == pid for n in nodes): nodes.append(DependencyNode(node_id=pid,kind=DependencyNodeKind.PACKAGE,name=package))
                edges.append(DependencyEdge(source_id=f'repository:{repository_id}',target_id=pid,kind=DependencyEdgeKind.CONTAINS))
            for name in s.symbols:
                sid=f'symbol:{s.module}.{name}'; nodes.extend([DependencyNode(node_id=sid,kind=DependencyNodeKind.FUNCTION,name=name),DependencyNode(node_id=f'{sid}:symbol',kind=DependencyNodeKind.SYMBOL,name=name)]); edges.append(DependencyEdge(source_id=mid,target_id=sid,kind=DependencyEdgeKind.CONTAINS))
            for imp in s.imports:
                target=f'module:{imp}'; edge=DependencyEdge(source_id=mid,target_id=target,kind=DependencyEdgeKind.IMPORTS); ref=DependencyEdge(source_id=mid,target_id=target,kind=DependencyEdgeKind.REFERENCES)
                if edge not in edges: edges.append(edge)
                if ref not in edges: edges.append(ref)
        graph=DependencyGraph(repository_id=repository_id,nodes=nodes,edges=edges); return graph.model_copy(update={'checksum_value':graph._compute_checksum()})
