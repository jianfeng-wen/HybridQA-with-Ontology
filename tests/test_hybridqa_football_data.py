"""Source isolation, explicit headers, link fidelity and official metric checks."""
from pathlib import Path
import json
import sys
import pytest
from fibo_hybridqa import hybridqa_data as h

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
from prepare_hybridqa_football_v1 import classify
PREPARED=ROOT/'outputs/hybridqa_football_35_15_v1/prepared'


def tiny_table():
    return {'uid':'Example_0','title':'Example football clubs','url':'https://en.wikipedia.org/wiki/Example',
        'header':[['Club',[]],['Home ground',[]]],
        'data':[[['Alpha',['/wiki/Alpha']],['North Park',[]]],
                [['Beta',[]],['East Park',[]]],[['Gamma',[]],['West Park',[]]],
                [['Delta',[]],['South Park',[]]]],
        'intro':'A list of association football clubs.','section_title':'Clubs','section_text':''}


def test_links_and_only_referenced_passages_survive_losslessly():
    table=tiny_table();original=json.dumps(table,sort_keys=True)
    source=h.adapt_source(table,{'/wiki/Alpha':'Alpha is an association football club.',
                                '/wiki/Unlinked':'Unlinked content.'},'train')
    cell=next(c for c in source['table']['cells'] if c['row']==1 and c['column']==0)
    p=next(p for p in source['paragraphs'] if p['kind']=='linked_passage')
    assert cell['raw_text']=='Alpha' and cell['links']==['/wiki/Alpha']
    assert p['linked_cells']==[cell['id']] and p['wiki_id']=='/wiki/Alpha'
    assert p['text']=='Alpha is an association football club.'
    assert not any(p.get('wiki_id')=='/wiki/Unlinked' for p in source['paragraphs'])
    assert json.dumps(table,sort_keys=True)==original


def test_text_only_table_still_samples_three_actual_data_rows():
    source=h.adapt_source(tiny_table(),{'/wiki/Alpha':'Alpha is a football club.'},'train')
    sample=h.sampled_source(source)
    assert [r['row'] for r in sample['column_header_rows']]==[0]
    assert sample['sampling']['selected_rows']==[1,3,4]
    assert sample['sample_rows'][0]['cells'][0]['links']==['/wiki/Alpha']
    assert sample['sampling']['sample_count']==3


def test_missing_linked_text_is_not_silently_dropped():
    with pytest.raises(ValueError,match='Missing linked'):h.adapt_source(tiny_table(),{},'train')


def test_primary_page_identity_ignores_fragment_encoding_and_underscores():
    assert h.page_key({'url':'https://en.wikipedia.org/wiki/Team_Name#History'})==h.page_key({'url':'https://en.wikipedia.org/wiki/Team%20Name'})


def test_non_football_premier_league_and_awards_are_excluded():
    table=tiny_table();table['title']='Indian Premier League'
    assert classify(table)[0] is None
    table=tiny_table();table['title']='FIFA Order of Merit';table['header']=[['Recipient',[]],['Year',[]]]
    assert classify(table)[0] is None


def read_lines(path):return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()]


def test_real_split_uses_disjoint_pages_contexts_and_separate_gold():
    manifest=json.loads((PREPARED/'selection_manifest.json').read_text(encoding='utf-8'))
    pages={};qids={};fingerprints={}
    for split,n in [('train',35),('test',15)]:
        source=read_lines(PREPARED/split/'sources.jsonl');qs=read_lines(PREPARED/split/'questions.jsonl');gold=read_lines(PREPARED/split/'gold.jsonl')
        assert len(source)==len(qs)==len(gold)==n
        pages[split]={h.page_key(s['table']) for s in source};qids[split]={q['source_uid'] for q in qs}
        fingerprints[split]={r['context_fingerprint'] for r in manifest['splits'][split]['selection']}
        assert len(pages[split])==n
        assert all(set(q)=={'id','source_uid','context_id','question','sequence'} for q in qs)
        by_context={s['context_id']:s for s in source}
        assert all(q['context_id'] in by_context for q in qs)
        assert {g['id'] for g in gold}=={q['id'] for q in qs}
        def check_keys(value):
            if isinstance(value,dict):
                assert not {'answer-text','answer-node','question','question_id','question_postag'}&value.keys()
                for v in value.values():check_keys(v)
            elif isinstance(value,list):
                for v in value:check_keys(v)
        check_keys(source)
        for name,expected in manifest['splits'][split]['file_hashes'].items():assert h.sha(PREPARED/split/name)==expected
    assert not pages['train']&pages['test'] and not qids['train']&qids['test'] and not fingerprints['train']&fingerprints['test']
    assert all(h.sha(p)==expected for p,expected in manifest['raw_inputs_sha256'].items())


def test_official_metric_wrapping_and_prediction_formatting():
    metric_path=Path('D:/研究生/知识图谱/数据集/HybridQA/HybridQA/evaluate_script.py')
    before=h.sha(metric_path);metric=h.official_metric_functions(metric_path)
    reference={'kind':'hybridqa','answer_text':'Manchester United'}
    result=h.score({'answer':{'kind':'text','value':'Manchester'},'abstained':False},reference,metric)
    assert result['em']==0 and result['f1']==pytest.approx(2/3)
    assert h.score({'answer':{'kind':'text','value':'The Manchester United!'}},reference,metric)['em']==1
    assert h.prediction_text({'kind':'numeric','value':'2019.0'})=='2019'
    assert h.prediction_text({'kind':'numeric','value':'1000'})=='1000'
    assert h.sha(metric_path)==before
