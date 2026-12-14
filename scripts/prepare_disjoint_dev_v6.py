"""Reserve a reproducible page-disjoint transfer cohort from official HybridQA dev."""
import argparse
from collections import Counter, defaultdict
import json
from hashlib import sha256
from pathlib import Path
import random
from urllib.parse import unquote, urlsplit

from experiment_data_hybridqa_v1 import PREPARED, METRIC, lines, read, sha
from fibo_hybridqa.hybridqa_data import adapt_source, adapt_question
from prepare_hybridqa_football_v1 import RAW, WIKI, Inputs, save


def page_id(value):
    path = unquote(urlsplit(value).path).replace('_', ' ').casefold().rstrip('/')
    if not path.startswith('/wiki/'):
        raise ValueError('Expected Wikipedia page path')
    return ' '.join(path.split())


def pages(source):
    return {page_id(source['table']['url'])} | {
        page_id(p['wiki_id']) for p in source['paragraphs'] if p.get('kind') == 'linked_passage'}


def text_keys(source):
    return {sha256(' '.join(p['text'].casefold().split()).encode()).hexdigest()
            for p in source['paragraphs'] if p.get('kind') == 'linked_passage'}


def reserve(output, size, seed):
    if size < 1 or output.exists() or output.resolve().is_relative_to(RAW.resolve()):
        raise ValueError('Choose a positive size and fresh output outside raw data')
    base = read(PREPARED/'selection_manifest.json')
    blocked, previous_text = set(), set()
    for split in ('train', 'test'):
        path = PREPARED/split/'sources.jsonl'
        if sha(path) != base['splits'][split]['file_hashes'][path.name]:
            raise ValueError('Source file changed')
        for source in lines(path):
            blocked.update(pages(source))
            previous_text.update(text_keys(source))
    inputs = Inputs()
    mapping = inputs.read(WIKI/'windows_filename_map.json')
    dev = inputs.read(RAW/'HybridQA/released_data/dev.json')
    by_table = defaultdict(dict)
    for item in dev:
        by_table[item['table_id']][item['question_id']] = item

    def raw(folder, tid):
        key = f'{folder}/{tid}.json'
        path = (WIKI / mapping.get(key, key)).resolve()
        if not path.is_relative_to(WIKI.resolve()):
            raise ValueError('Invalid mapping')
        return inputs.read(path)

    ids = sorted(by_table)
    rng = random.Random(seed)
    rng.shuffle(ids)
    taken, chosen, reasons = set(), [], Counter()
    used_text = set()
    for tid in ids:
        try:
            table = raw('tables_tok', tid)
            if table['uid'] != tid:
                raise ValueError('UID mismatch')
            if not (3 <= len(table['data']) <= 20 and 2 <= len(table['header']) <= 10):
                reasons['size'] += 1
                continue
            source = adapt_source(table, raw('request_tok', tid), 'test')
            page_set = pages(source)
        except (ValueError, FileNotFoundError):
            reasons['unusable'] += 1
            continue
        if not any(p.get('kind') == 'linked_passage' for p in source['paragraphs']):
            reasons['no_link'] += 1
        elif page_set & blocked:
            reasons['previous_page'] += 1
        elif page_set & taken:
            reasons['within_cohort'] += 1
        elif text_keys(source) & (previous_text | used_text):
            reasons['repeated_text'] += 1
        else:
            used_text.update(text_keys(source))
            taken.update(page_set)
            chosen.append((source, rng.choice(sorted(by_table[tid]))))
            if len(chosen) == size:
                break
    if len(chosen) != size:
        raise ValueError(f'Only {len(chosen)} eligible contexts')
    # Only materialize question text and references after fixing membership.
    questions, gold = zip(*(adapt_question(by_table[src['table']['uid']][qid], src, i)
                            for i, (src, qid) in enumerate(chosen, 1)))
    if len(set(q['id'] for q in questions)) != size:
        raise ValueError('Duplicate question')
    inputs.verify()
    if sha(METRIC) != base['raw_inputs_sha256'][str(METRIC.resolve())]:
        raise ValueError('Metric changed')
    inputs.hashes[str(METRIC.resolve())] = sha(METRIC)
    output.mkdir(parents=True, exist_ok=False)
    folder = output/'test'
    folder.mkdir()
    hashes = {}
    for name, rows in [('sources', [s for s, _ in chosen]), ('questions', questions), ('gold', gold)]:
        file = folder/(name + '.jsonl')
        file.write_text(''.join(json.dumps(x, ensure_ascii=False) + '\n' for x in rows),
                        encoding='utf8', newline='\n')
        hashes[file.name] = sha(file)
    manifest = {'version': 'disjoint-dev-v6-2', 'seed': seed, 'source': 'released_data/dev.json',
                'excluded_manifest_sha256': sha(PREPARED/'selection_manifest.json'),
                'sampler_sha256': sha(Path(__file__)), 'excluded_pages': len(blocked),
                'reserved_pages': len(taken), 'rejected_before_quota': dict(reasons),
                'raw_inputs_sha256': inputs.hashes,
                'splits': {'test': {'questions': size, 'file_hashes': hashes}}}
    save(output/'selection_manifest.json', manifest)
    print(size, 'contexts;', len(taken), 'pages;', 'question file SHA256', hashes['questions.jsonl'])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--size', type=int, default=150)
    parser.add_argument('--seed', type=int, default=20261214)
    args = parser.parse_args()
    reserve(args.output, args.size, args.seed)
