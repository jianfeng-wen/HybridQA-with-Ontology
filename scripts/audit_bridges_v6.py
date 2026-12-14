"""Read-only replay of saved graphs. No scores, references or model requests."""
import argparse
from collections import Counter
from pathlib import Path

from experiment_data_hybridqa_v1 import PREPARED, lines, read, sha
from fibo_hybridqa.sequential_schema_v4 import digest, save
from fibo_hybridqa.bridge_audit_v6 import bridge_audit


def corpus(split, root=PREPARED):
    hashes = read(root / 'selection_manifest.json')['splits'][split]['file_hashes']
    def checked(name):
        path = root / split / name
        if sha(path) != hashes[name]:
            raise ValueError(f"Prepared data changed: {name}")
        return lines(path)
    return checked('questions.jsonl'), {s['context_id']: s for s in checked('sources.jsonl')}


def linked(sources):
    return {p['wiki_id'] for s in sources for p in s['paragraphs'] if p.get('kind') == 'linked_passage'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    run, output = args.run.resolve(), args.output.resolve()
    if output.is_relative_to(run):
        parser.error('Use a new directory outside the saved experiment')
    manifest = read(run / 'manifest.json')
    root = Path(manifest.get('transfer_cohort') or PREPARED)
    if manifest.get('evaluation_version') == 2 and sha(root/'selection_manifest.json') != manifest['selection_sha256']:
        raise ValueError('Data manifest mismatch')
    questions, sources = corpus(manifest['split'], root)
    _, train = corpus('train')
    seen = linked(train.values())
    indices = manifest['indices']
    if not indices or len(set(indices)) != len(indices) or not all(1 <= n <= len(questions) for n in indices):
        parser.error('Invalid experiment indices')
    selected = [sources[questions[n - 1]['context_id']] for n in indices]
    pages = linked(selected)
    summary = {'split': manifest['split'], 'n': len(indices), 'linked_pages': len(pages),
               'also_in_train': len(seen & pages),
               'contexts_with_overlap': sum(bool(linked([s]) & seen) for s in selected),
               'input_manifest_sha256': sha(run / 'manifest.json'), 'audit_sha256': sha(Path(__file__)),
               'module_sha256': sha(Path(__file__).parents[1] / 'src/fibo_hybridqa/bridge_audit_v6.py')}
    output.mkdir(parents=True, exist_ok=False)
    for condition in ('frozen', 'extended'):
        totals, missing, links = Counter(), [], Counter()
        for n, source in zip(indices, selected):
            folder = run / 'inputs' / condition / f'{n:03d}'
            if not (folder / 'build.json').exists():
                missing.append(n)
                continue
            graph = read(folder / 'graph.json')
            if digest(graph) != read(folder / 'build.json')['graph_sha256']:
                raise ValueError(f"Graph digest mismatch: {folder}")
            if any(e['source_id'].startswith('hybridqa:') and
                   not e['source_id'].startswith(source['context_id'] + ':')
                   for k in ('entities', 'object_facts', 'data_facts')
                   for r in graph[k] for e in r.get('evidence', [])):
                raise ValueError(f"Graph context mismatch: {folder}")
            audit = bridge_audit(source, graph)
            audit['graph_sha256'] = digest(graph)
            save(output / condition / f'{n:03d}.json', audit)
            totals.update({k: audit[k] for k in ('linked_passages', 'with_fact_citation', 'pair_count')})
            links.update(audit['counts'])
        summary[condition] = {**totals, 'counts': dict(links), 'missing_builds': missing}
    common = [n for n in indices if all(n not in summary[c]['missing_builds']
                                      for c in ('frozen', 'extended'))]
    summary['paired'] = {'indices': common}
    for condition in ('frozen', 'extended'):
        rows = [read(output / condition / f'{n:03d}.json') for n in common]
        summary['paired'][condition] = {
            **{k: sum(r[k] for r in rows) for k in ('linked_passages', 'with_fact_citation', 'pair_count')},
            'shared_endpoint': sum(r['counts'].get('shared_endpoint', 0) for r in rows)}
    save(output / 'summary.json', summary)
    print(summary)


if __name__ == '__main__':
    main()
