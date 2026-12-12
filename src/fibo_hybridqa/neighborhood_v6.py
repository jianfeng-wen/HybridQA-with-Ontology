"""Bounded relation metadata for observed entities, never answer evidence."""
from collections import defaultdict
from .oak_runtime_v6 import resolve


class Neighborhood:
    def __init__(self, graph):
        self.types = {e['id']: e['class_id'] for e in graph['entities']}
        self.edges = defaultdict(lambda: defaultdict(set))
        self.failed = []
        self.current = {}
        for fact in graph['object_facts']:
            a, b, pred = fact['subject'], fact['object'], fact['predicate']
            if a not in self.types or b not in self.types:
                continue
            self.edges[a]['outgoing', pred, self.types[b]].add(b)
            self.edges[b]['incoming', pred, self.types[a]].add(a)

    def observe(self, fn, args, trace):
        steps = {step['id']: step for step in fn['steps']}
        values, observed, last = {}, set(), []
        for row in trace:
            if 'value' not in row:
                continue
            sid, value = row['step_id'], row['value']
            values[sid] = value
            rows = value.get('entities') if isinstance(value, dict) else value
            if not isinstance(rows, list):
                continue
            ids = [e['id'] for e in rows if isinstance(e, dict) and e.get('id') in self.types]
            if ids:
                observed.update(ids)
                last = ids
            if not rows and row['operator'] == 'traverse_relations' and sid in steps:
                a = resolve(steps[sid]['arguments'], args, values)
                starts = sorted(set(a['start_entity_ids']) & observed)
                if starts:
                    last = starts
                    failure = dict(starts=starts[:6], direction=a.get('direction','outgoing'),
                                   relations=a.get('relation_types'), hops=a.get('max_hops',1))
                    if failure not in self.failed:
                        self.failed.append(failure)
                    break
        if last:
            nodes = []
            for eid in sorted(set(last))[:6]:
                links = self.edges.get(eid, {})
                nodes.append(dict(id=eid, type=self.types[eid],
                    relations=[[direction, pred, kind, len(links[direction,pred,kind])]
                               for direction,pred,kind in sorted(links)[:16]],
                    omitted_relations=max(0,len(links)-16)))
            self.current = dict(nodes=nodes, omitted_nodes=max(0,len(set(last))-6))
        return dict(self.current, failed_traversals=self.failed[-8:])
