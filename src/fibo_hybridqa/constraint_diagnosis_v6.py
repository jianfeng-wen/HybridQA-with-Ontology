"""Read-only diagnosis of object-property maxCount=1 conflicts in v6."""
from copy import deepcopy
from hashlib import sha256
import re

from .evidence_fusion_v6 import VENUE, title, violations
from .hybridqa_data import page_key
from .sequential_schema_v4 import digest

# Generated maxCount-001 program at robert-david/shacl-repairs e5b1cfa. No arbitrary solver files.
REFERENCE_HASH = '8c0b7145c37649267291874bfb2b0d1051d8e13508c83c3ebc6a9f2f17e41d7a'


def reference_repairs(path, count):
    """Run the paper artifact on a single anonymous maxCount=1 conflict."""
    import clingo
    text = path.read_text(encoding='utf-8')
    if sha256(text.encode()).hexdigest() != REFERENCE_HASH or not 2 <= count <= 32:
        raise ValueError('Expected pinned maxCount-001 rules and a small conflict')
    # Replace the upstream test graph. Keep the generated repair logic and optimization priorities.
    logic = text[text.index('% Repair Targets'):text.index('#script')]
    facts = ['targetNode("ex_InvalidPerson",ex_PersonShape).']
    for i in range(count):
        facts.append(f'ex_firstName("ex_InvalidPerson","v{i}"). xsd_string("v{i}").')

    class Context:
        # The only external function used in this fragment. Equivalent to the upstream Lua new().
        def new(self, *args):
            return clingo.String('new_' + str(sum(''.join(map(str, args)).encode())))

    ctl = clingo.Control(['--opt-mode=optN', '0', '--warn=none'])
    ctl.add('base', [], '\n'.join(facts) + '\n' + logic)
    ctl.ground([('base', [])], context=Context())
    options = set()
    with ctl.solve(yield_=True) as answers:
        for model in answers:
            if not model.optimality_proven:
                continue
            dropped = []
            for atom in model.symbols(shown=True):
                if atom.name == 'actualTarget':
                    continue
                if atom.name != 'del' or atom.arguments[0].name != 'ex_firstName':
                    raise ValueError('Unexpected reference repair')
                dropped.append(int(atom.arguments[0].arguments[1].string[1:]))
            options.add(tuple(sorted(dropped)))
    if len(options) != count or any(len(x) != count-1 for x in options):
        raise ValueError('Unexpected maxCount optimum')
    return sorted(options)


def one_limit(schema, role):
    rules = [r for r in schema['constraints'] if r['kind'] == 'max_cardinality'
             and r['property_id'] == role and r['count'] == 1 and not r.get('filler_class')]
    if len(rules) != 1:
        raise ValueError('Require one unqualified maximum of one')
    return rules[0]


def bounded_variant(schema, role, count, evidence):
    """Disposable counterfactual. Stable rule ID for the dependency tracker."""
    rule = one_limit(schema, role)
    if rule.get('origin') != 'modeling_inference' or type(count) is not int or count < 2 or not evidence:
        raise ValueError('Only test widening a model-inferred maximum')
    variant = deepcopy(schema)
    item = one_limit(variant, role)
    item.update(count=count, label=f'Experimental {role} maximum {count}',
                description=f'Counterfactual upper bound for {role} in a single source row.')
    # Original evidence supports the old version only. Proposal lineage lives in the audit record.
    item['evidence'] = deepcopy(evidence)
    return variant


def row_evidence(source, subject, target, parts, role):
    """Conservative sufficient evidence for a schema challenge, never a proof of a global bound."""
    names = [v for v, _ in parts]
    result = dict(role=role, source=target['id'], size=len(parts), names=names,
                  page=page_key(source['table']), subject=subject['raw_text'].strip().casefold(),
                  family=' '.join(re.sub(r'\b(?:19|20)\d{2}\b|[\W_]+', ' ',
                                         page_key(source['table'])).split()),
                  anchors=[])
    cells = {c['id']: c for c in source['table']['cells']}
    pages = {p['wiki_id']: p for p in source['paragraphs'] if p['kind'] == 'linked_passage'}
    if (cells.get(target['id']) != target or cells.get(subject['id']) != subject or not subject['row']
            or subject['row'] != target['row'] or subject['column'] == target['column']
            or len(subject['links']) > 1 or len(names) < 2 or not result['subject']):
        return dict(result, reason='invalid_row')
    headers = {c['column']:c['raw_text'].strip().casefold() for c in cells.values() if c['row']==0}
    permitted = {'homeGround': {'stadium', 'home ground'}, 'teamShirtSponsor': {'shirt sponsor'}}
    if (headers.get(subject['column']) not in {'team','club'}
            or headers.get(target['column']) not in permitted.get(role, set())):
        return dict(result, reason='unverified_header')
    if any(q for _, q in parts):
        return dict(result, reason='qualified')
    if any(not name.strip() or target['raw_text'].count(name) != 1 for name in names):
        return dict(result, reason='span_review')
    links = target['links']
    if len(links) == 1 and title(links[0]) == target['raw_text'].casefold():
        return dict(result, reason='single_link_name')
    if len(set(links)) < len(links):
        return dict(result, reason='repeated_link')
    if len(names) != len(links):
        return dict(result, reason='insufficient_links')
    for name, wiki in zip(names, links):
        page = pages.get(wiki)
        if (not page or target['id'] not in page['linked_cells']
                or page['text'].strip().casefold() in ('', 'n/a', 'unknown')):
            return dict(result, reason='missing_passage')
        lead = page['text'].split(' . ', 1)[0]
        if not (name.casefold() == title(wiki) or name.casefold() in lead.casefold()):
            return dict(result, reason='unresolved_alias')
        pattern = VENUE if role == 'homeGround' else re.compile(
            r'\b(?:company|corporation|organization|bank|airline|inc\.?|manufacturer|operator)\b', re.I)
        if not pattern.search(lead):
            return dict(result, reason='unverified_type')
        result['anchors'].append(dict(page=wiki, passage=page['id'],
                                      fingerprint=digest(' '.join(page['text'].casefold().split()))))
    if len({a['fingerprint'] for a in result['anchors']}) != len(names):
        return dict(result, reason='possible_redirect')
    return dict(result, reason='supported')


def source_partitions(source, facts):
    """Split a proposed subject by independently linked sources. A different URL alone is insufficient."""
    pages = {p['id']: p for p in source['paragraphs'] if p['kind'] == 'linked_passage'}
    cells = {c['id']: c for c in source['table']['cells']}
    if len({(f['subject'], f['predicate']) for f in facts}) != 1:
        return []
    partitions, seen_rows = {}, set()
    for fact in facts:
        refs = {r['source_id'] for r in fact['evidence'] if r['source_id'] in pages
                and r['quote'].strip() and r['quote'] in pages[r['source_id']]['text']}
        if len(refs) != 1:
            return []
        page = pages[refs.pop()]
        anchors = [cells[k] for k in page['linked_cells'] if k in cells
                   and cells[k]['links'] == [page['wiki_id']] and cells[k]['row'] > 0]
        rows = {c['row'] for c in anchors}
        if not rows or rows & seen_rows or page['wiki_id'] in partitions:
            return []
        seen_rows.update(rows)
        partitions[page['wiki_id']] = dict(wiki=page['wiki_id'], rows=sorted(rows), fact=fact['id'],
                                           value=fact['object'], text=digest(page['text'].casefold()))
    if (len({v['text'] for v in partitions.values()}) != len(facts)
            or len({v['value'] for v in partitions.values()}) != len(facts)):
        return []
    return list(partitions.values()) if len(partitions) > 1 else []


def independent(rows):
    """Maximum set packing. Repeated seasons, subjects or linked target sets get no extra vote."""
    import clingo
    rows = sorted(rows, key=lambda r: r['source'])
    if not rows:
        return []
    labels = {}
    facts = []
    for i, r in enumerate(rows):
        keys = [r['family'], r['subject'], tuple(sorted(a['fingerprint'] for a in r['anchors']))]
        for j, key in enumerate(keys):
            number = labels.setdefault((j, key), len(labels))
            facts.append(f'uses({i},{number}).')
    program = """
    { choose(I) } :- uses(I,_).
    :- uses(I,K), uses(J,K), choose(I), choose(J), I<J.
    #maximize { 1,I : choose(I) }.
    #show choose/1.
    """
    ctl = clingo.Control(['--opt-mode=opt'])
    ctl.add('base', [], program+'\n'.join(facts))
    ctl.ground([('base', [])])
    with ctl.solve(yield_=True) as answers:
        for model in answers:
            chosen = sorted(a.arguments[0].number for a in model.symbols(shown=True))
        if not answers.get().satisfiable:
            raise ValueError('No support selection')
    return [rows[i]['source'] for i in chosen]


def decision(schema, role, rows, minimum=2):
    """Only a tested local view can be proposed. Never auto-publish a schema."""
    if minimum < 2:
        raise ValueError('Require replication')
    rule = one_limit(schema, role)
    relevant = [r for r in rows if r['role'] == role]
    valid = [r for r in relevant if r['reason'] == 'supported']
    levels = {}
    for n in sorted({r['size'] for r in valid}):
        levels[n] = independent([r for r in valid if r['size'] >= n])
    bound = max([1]+[n for n, witnesses in levels.items() if len(witnesses) >= minimum])
    if rule.get('origin') != 'modeling_inference':
        bound = 1
    return dict(rule=rule['id'], role=role, before=1, candidate=bound, witnesses=levels,
                schema=digest(schema), evidence=digest(sorted(relevant, key=lambda x: x['source'])),
                eligible=sorted(r['source'] for r in valid if r['size'] <= bound),
                policy='scoped_trial' if bound > 1 else 'retain', minimum=minimum)


def authorize(schema, trial, proposal, live_support, row, graph, fn):
    """Validate a disposable row view before using even a freshly recomputed tool result."""
    role = row['role']
    current = decision(schema, role, live_support, proposal['minimum'])
    if current['policy'] != 'scoped_trial':
        return 'no_replication'
    if any(proposal.get(k) != v for k, v in current.items()):
        return 'stale_proposal'
    if row['reason'] != 'supported' or row['size'] > current['candidate']:
        return 'unverified_row'
    if digest(graph) != row['graph'] or digest(fn) != row['function']:
        return 'stale_projection'
    if digest(trial) != proposal['trial_sha256']:
        return 'stale_schema'
    if violations(trial, graph):
        return 'shape_violation'
    return 'eligible'
