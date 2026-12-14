"""Football source plans and evidence checks. No question, answer, or model feedback."""
from collections import defaultdict
from copy import deepcopy
import re

from .graph_identity_v6 import normalize_graph_ids, exact_reference


# Property names are local to each learned ontology. Resolve unique semantic roles.
ROWS = (
    ('appearances', (('record_player', ('player',)), ('record_club', ('club(s)', 'clubs', 'club')))),
    ('player_season', (('season_player', ('player', 'best scorers')), ('season_club', ('club', 'team')),
                       ('season_year', ('year', 'season')))),
    ('player_season', (('top_scorer_player', ('best scorers',)), ('top_scorer_club', ('club', 'team')),
                       ('top_scorer_season_label', ('season',)))),
    ('team_venue', (('stadium_tenancy_club', ('team', 'club')),
                 ('stadium_tenancy_stadium', ('ground', 'stadium', 'home ground')))),
    ('team_venue', (('table_row_club', ('team', 'club')),
                    ('table_row_stadium', ('ground', 'stadium', 'home ground')))),
)
TEAM = ('team', 'club')
SPONSOR = ('shirt sponsor', 'shirt sponsors')
MAKER = ('kit manufacturer', 'kit supplier')
HOME = re.compile(
    r"(?:^|(?<=[.!?])\s+)(?i:the (?:team|club)\s*['’]s|their|its) "
    r"(?i:home (?:matches are played at|games are played at|ground is)) "
    r"(?:(?i:the) )?(?:[\d,]+(?: capacity|-seat|-seater) )?"
    r"(?P<name>[A-ZÀ-Þ][\w’'-]*(?: [A-ZÀ-Þ][\w’'-]*){0,5} (?:Stadium|Park|Ground|Arena))"
    r"(?= (?:in |,|\.)|[,.]|$)"
)


def _headers(source):
    table = source.get('table', {})
    result = defaultdict(list)
    for c in table.get('cells', []):
        if c['row'] in table.get('header_rows', []):
            key = exact_reference(c['raw_text'])
            if key.replace(' ', '') == 'club(s)':
                key = 'club(s)'
            result[c['column']].append(key)
    return {i: names[0] for i, names in result.items() if len(names) == 1}


def _column(headers, names):
    matches = [i for i, h in headers.items() if h in names]
    return matches[0] if len(matches) == 1 else None


def _roles(schema):
    grouped = defaultdict(list)
    for group in ('object_properties', 'data_properties'):
        for p in schema.get(group, []):
            if p.get('semantic_role') and p.get('domain'):
                grouped[p['semantic_role']].append(p)
    return {k: v[0] for k, v in grouped.items() if len(v) == 1}


def _passages(source, column):
    cells = {c['id']: c for c in source['table']['cells']
             if c['column'] == column and c['row'] not in source['table']['header_rows']}
    for page in source.get('paragraphs', []):
        if page.get('kind') != 'linked_passage':
            continue
        for cid in sorted(set(page.get('linked_cells', [])) & cells.keys()):
            cell = cells[cid]
            if cell['raw_text'].strip() and cell['links'] == [page.get('wiki_id')]:
                yield cell, page


def extraction_plan(schema, source):
    headers, roles = _headers(source), _roles(schema)
    plans = []
    for name, fields in ROWS:
        columns = [_column(headers, options) for _, options in fields]
        if None in columns or any(role not in roles for role, _ in fields):
            continue
        props = [roles[role] for role, _ in fields]
        if len({p['domain'] for p in props}) != 1 or not all(p.get('range') for p in props[:2]):
            continue
        if name == 'player_season' and not props[2].get('datatype'):
            continue
        plans.append({'kind':name, 'association':props[0]['domain'],
                      'fields':[{'column':col, 'predicate':p['id']} for col, p in zip(columns, props)]})
    team = _column(headers, TEAM)
    if team is None:
        return plans
    sponsor = _column(headers, SPONSOR)
    role = roles.get('team_shirt_sponsor', {})
    if sponsor is not None and role.get('range'):
        plans.append({'kind':'sponsor', 'subject_column':team, 'value_column':sponsor,
                      'excluded_column':_column(headers, MAKER), 'predicate':role['id']})
    coach, captain = _column(headers, ('coach', 'manager')), _column(headers, ('captain',))
    former = roles.get('coach_former_club', {})
    if coach is not None and captain is not None and former.get('range'):
        plans.append({'kind':'coach_history', 'subject_column':coach, 'excluded_column':captain,
                      'predicate':former['id']})
    ground, label = roles.get('club_home_ground', {}), roles.get('stadium_name', {})
    venue = _column(headers, ('ground', 'stadium', 'home ground'))
    if ground.get('range') and venue is not None:
        plans.append({'kind':'team_venue', 'subject_column':team, 'value_column':venue,
                      'predicate':ground['id']})
    if (ground.get('range') and ground['range'] == label.get('domain') and label.get('datatype') == 'string'
            and ground['domain'] != ground['range']):
        pages = sorted({p['id'] for _, p in _passages(source, team) if HOME.search(p['text'])})
        if pages:
            plans.append({'kind':'home_ground', 'subject_column':team, 'predicate':ground['id'],
                          'name_predicate':label['id'], 'passages_to_check':pages})
    return plans


def _cites(item, source_id, text):
    return any(ref['source_id'] == source_id and ref['quote'].strip() and ref['quote'] in text
               for ref in item.get('evidence', []))


def _team_anchors(graph, cell, page, class_id):
    # A page may mention other clubs. A mention alone cannot identify the page subject.
    return {e['id'] for e in graph['entities'] if e['class_id'] == class_id and (
        _cites(e, cell['id'], cell['raw_text']) or
        (_cites(e, page['id'], page['text']) and exact_reference(e['label']) and
         exact_reference(page['text']).startswith(exact_reference(e['label']) + ' ')))}


def _add_ground(schema, source, graph, plan, report):
    roles = _roles(schema)
    ground, name = roles['club_home_ground'], roles['stadium_name']
    cls = next((c for c in schema['classes'] if c['id'] == ground['range']), None)
    if not cls or cls.get('primary_key') != [[name['id']]]:
        return
    for cell, page in _passages(source, plan['subject_column']):
        matches = list(HOME.finditer(page['text']))
        if not matches:
            continue
        actors = _team_anchors(graph, cell, page, ground['domain'])
        if len(actors) != 1 or len(matches) != 1:
            report['unresolved'].append({'cell':cell['id'], 'reason':'ambiguous_or_missing_anchor'})
            continue
        club = next(iter(actors))
        match = matches[0]
        label = match.group('name')
        targets = {e['id'] for e in graph['entities'] if e['class_id'] == ground['range']
                   and exact_reference(e['label']) == exact_reference(label)}
        targets.update(f['subject'] for f in graph['data_facts'] if f['predicate'] == name['id']
                       and exact_reference(f['value']) == exact_reference(label))
        existing = {f['object'] for f in graph['object_facts'] if f['subject'] == club
                    and f['predicate'] == ground['id']}
        if len(targets) > 1 or (existing and existing != targets):
            report['unresolved'].append({'cell':cell['id'], 'reason':'conflicting_ground'})
            continue
        if existing:
            continue
        ev = [{'source_id':page['id'], 'quote':label}]
        if not targets:
            # Reuse the ordinary entity ID algorithm and keep all inserted facts subject to validation.
            fragment = {'entities':[dict(id='venue', label=label, class_id=cls['id'], evidence=ev)],
                        'data_facts':[dict(id='label', subject='venue', predicate=name['id'],
                                           value=label, unit=None, evidence=ev)], 'object_facts':[]}
            normalized, _ = normalize_graph_ids(fragment, schema, source['context_id'])
            graph['entities'].extend(normalized['entities'])
            graph['data_facts'].extend(normalized['data_facts'])
            targets.add(normalized['entities'][0]['id'])
        target = next(iter(targets))
        graph['object_facts'].append(dict(id='ground_' + club, subject=club, predicate=ground['id'],
            object=target, evidence=[{'source_id':cell['id'], 'quote':cell['raw_text']},
                                     {'source_id':page['id'], 'quote':match.group().strip()}]))
        report['added_ground_links'].append({'subject':club, 'object':target, 'cell':cell['id'],
                                             'passage':page['id']})


def _exclude_manufacturers(graph, source, plan, report):
    if plan['excluded_column'] is None:
        return
    table = source['table']
    makers = {c['id'] for c in table['cells'] if c['column'] == plan['excluded_column']
              and c['row'] not in table['header_rows']}
    subjects = {c['id'] for c in table['cells'] if c['column'] == plan['subject_column']
                and c['row'] not in table['header_rows']}

    def exclusive(item):
        refs = {e['source_id'] for e in item['evidence']} - subjects
        return bool(refs) and refs <= makers

    kept, suspect = [], set()
    for fact in graph['object_facts']:
        if fact['predicate'] == plan['predicate'] and exclusive(fact):
            report['quarantined'].append({'item':fact, 'kind':'object_facts', 'reason':'manufacturer_as_sponsor'})
            suspect.add(fact['object'])
        else:
            kept.append(fact)
    graph['object_facts'] = kept
    # Preserve any entity with independent evidence or another incident relation.
    suspect -= {f[k] for f in kept for k in ('subject', 'object')}
    suspect -= {f['subject'] for f in graph['data_facts'] if not exclusive(f)}
    orphan = {e['id'] for e in graph['entities'] if e['id'] in suspect and exclusive(e)}
    for group, key in [('data_facts', 'subject'), ('entities', 'id')]:
        for item in graph[group]:
            if item[key] in orphan:
                report['quarantined'].append({'item':item, 'kind':group, 'reason':'manufacturer_only_node'})
        graph[group] = [x for x in graph[group] if x[key] not in orphan]


def _check_biographies(graph, source, plan, report):
    """A captain's biography does not establish a coach's playing history by co-occurrence."""
    players = {p['id']:p for _, p in _passages(source, plan['excluded_column'])}
    coaches = list(_passages(source, plan['subject_column']))
    nodes = {e['id']:e for e in graph['entities']}
    kept = []
    for f in graph['object_facts']:
        refs = {ev['source_id'] for ev in f['evidence']}
        actor = nodes.get(f['subject'])
        if actor and f['predicate'] == plan['predicate'] and refs and refs <= players.keys():
            own = {p['id'] for c, p in coaches if _cites(actor, c['id'], c['raw_text'])}
            if (own and own.isdisjoint(refs) and
                    all(exact_reference(actor['label']) not in exact_reference(players[k]['text']) for k in refs)):
                report['quarantined'].append({'item':f, 'kind':'object_facts',
                                              'reason':'wrong_biography_for_coach'})
                report['unresolved'].append({'passages':sorted(own), 'reason':'review_playing_history'})
                continue
        kept.append(f)
    graph['object_facts'] = kept


def reconcile(schema, source, graph):
    """Apply source rules before ordinary validation and OWL closure. Never edit the input."""
    graph = deepcopy(graph)
    report = {'quarantined':[], 'added_ground_links':[], 'unresolved':[]}
    for plan in extraction_plan(schema, source):
        if plan['kind'] == 'home_ground':
            _add_ground(schema, source, graph, plan, report)
        elif plan['kind'] == 'sponsor':
            _exclude_manufacturers(graph, source, plan, report)
        elif plan['kind'] == 'coach_history':
            _check_biographies(graph, source, plan, report)
    return graph, report


def row_paths(schema, source, graph):
    """Find witnessed paths per row. A shared record and citations to each slot are mandatory."""
    table = source.get('table', {})
    rows = defaultdict(dict)
    for cell in table.get('cells', []):
        if cell['row'] not in table['header_rows']:
            rows[cell['row']][cell['column']] = cell
    facts = defaultdict(list)
    for f in graph['object_facts'] + graph['data_facts']:
        facts[f['predicate']].append(f)
    nodes = {e['id']:e for e in graph['entities']}
    props = {p['id']:p for p in schema.get('object_properties', [])}
    name_fields = {p['id'] for p in schema.get('data_properties', [])
                   if p.get('semantic_role') in ('club_name', 'stadium_name', 'team_label')}
    pages = defaultdict(list)
    plans = extraction_plan(schema, source)
    for column in {p[k] for p in plans if 'value_column' in p for k in ('subject_column','value_column')}:
        for cell, page in _passages(source, column):
            pages[cell['id']].append(page)

    def anchored(cell, class_id):
        found = {n for n, e in nodes.items() if e['class_id'] == class_id and
                 _cites(e, cell['id'], cell['raw_text'])}
        for field in name_fields:
            found.update(f['subject'] for f in facts[field]
                         if nodes[f['subject']]['class_id'] == class_id and
                         _cites(f, cell['id'], cell['raw_text']) and
                         exact_reference(f['value']) == exact_reference(cell['raw_text']))
        for page in pages[cell['id']]:
            found.update(_team_anchors(graph, cell, page, class_id))
        return found

    checks = {}
    for plan in plans:
        kind = plan['kind']
        if kind in ('home_ground', 'coach_history'):
            continue
        for row, cells in sorted(rows.items()):
            fields = plan.get('fields') or [dict(column=plan['value_column'], predicate=plan['predicate'])]
            if not all(f['column'] in cells for f in fields):
                continue
            slots = [cells[f['column']] for f in fields]
            direct = 'subject_column' in plan
            if direct:
                team = cells.get(plan['subject_column'])
                if not team:
                    continue
                prop = props[plan['predicate']]
                allowed = anchored(team, prop['domain'])
            else:
                allowed = {n for n, e in nodes.items() if e['class_id'] == plan['association']}
            if any(exact_reference(c['raw_text']) in ('', '-', '–', 'n/a') for c in slots):
                continue
            hits = []
            for field, cell in zip(fields, slots):
                group = [f for f in facts[field['predicate']] if _cites(f, cell['id'], cell['raw_text'])]
                if direct and kind == 'team_venue':
                    # A page-based statement counts only when both endpoints align to this row.
                    targets = anchored(cell, prop['range'])
                    group.extend(f for f in facts[field['predicate']] if f not in group and
                                 f['object'] in targets and any(_cites(f, p['id'], p['text'])
                                 for p in pages[team['id']] + pages[cell['id']]))
                group = [f for f in group if f.get('object') in nodes or
                         ('value' in f and str(f['value']).strip() == cell['raw_text'].strip())]
                allowed &= {f['subject'] for f in group}
                hits.extend(group)
            check = checks.setdefault((kind, row), {
                'kind':kind, 'row':row, 'status':'review', 'witnesses':[],
                'sources':([team['id']] if direct else []) + [c['id'] for c in slots]})
            for subject in sorted(allowed):
                if kind == 'player_season' and any(
                        len({f.get('object', f.get('value')) for f in facts[field['predicate']]
                             if f['subject'] == subject}) != 1 for field in fields):
                    # A record combining two seasons/players/clubs cannot prove their pairing.
                    continue
                check['status'] = 'witnessed'
                check['witnesses'].append({
                    'via':plan.get('association', plan.get('predicate')), 'subject':subject,
                    'fact_ids':sorted(f['id'] for f in hits if f['subject'] == subject)})
            if check['status'] == 'review' and direct and kind == 'team_venue':
                actors = anchored(team, prop['domain'])
                check['other_venue_facts'] = sorted(f['id'] for f in facts[prop['id']]
                                                    if f['subject'] in actors)
            if check['status'] == 'review' and kind == 'player_season':
                check['season_literal'] = slots[-1]['raw_text']
    return list(checks.values())
