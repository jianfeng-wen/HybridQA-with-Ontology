"""Verify the actual selected source files and explain the football split."""
from collections import Counter
import json
from pathlib import Path
from fibo_hybridqa import hybridqa_data as h
from prepare_hybridqa_football_v1 import ROOT,RAW,OUT


def read(path):return json.loads(Path(path).read_text(encoding='utf-8'))
def lines(path):return [json.loads(line) for line in Path(path).read_text(encoding='utf-8').splitlines()]
def save(path,value):path.write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8')
def link(path,label=None):return '['+(label or path.name)+']('+str(path.resolve()).replace('\\','/')+')'


def run():
    manifest=read(OUT/'selection_manifest.json');pages={};qids={};text_hashes={};stats={}
    for split,original in [('train','train'),('test','dev')]:
        sources=lines(OUT/split/'sources.jsonl');questions=lines(OUT/split/'questions.jsonl');gold=lines(OUT/split/'gold.jsonl')
        lookup={q['question_id']:q for q in read(RAW/f'HybridQA/released_data/{original}.json')}
        assert len(sources)==len(questions)==len(gold)==(35 if split=='train' else 15)
        for name,expected in manifest['splits'][split]['file_hashes'].items():assert h.sha(OUT/split/name)==expected
        pages[split]=set();qids[split]=set();text_hashes[split]=set()
        for record,source,q,g in zip(manifest['splits'][split]['selection'],sources,questions,gold):
            table=read(record['source_table']);passages=read(record['source_passages'])
            expected=h.adapt_source(table,passages,split)
            assert source==expected
            original_q=lookup[q['source_uid']]
            assert original_q['table_id']==source['table']['uid']
            eq,eg=h.adapt_question(original_q,source,q['sequence']);assert q==eq and g==eg
            sample=h.sampled_source(source)
            assert sample['sampling']['sample_count']==3
            assert sample['column_header_rows'][0]['row']==0
            pages[split].add(h.page_key(table));qids[split].add(q['source_uid'])
            text_hashes[split].update(h.digest(p['text']) for p in source['paragraphs'] if p['kind']=='linked_passage')
        stats[split]={'questions':len(questions),'main_pages':len(pages[split]),
            'groups':dict(Counter(r['group'] for r in manifest['splits'][split]['selection'])),
            'cells':sum(len(s['table']['cells']) for s in sources),
            'linked_passage_occurrences':sum(p['kind']=='linked_passage' for s in sources for p in s['paragraphs']),
            'max_context_chars':max(r['context_chars'] for r in manifest['splits'][split]['selection'])}
    assert not pages['train']&pages['test'] and not qids['train']&qids['test']
    assert all(h.sha(path)==expected for path,expected in manifest['raw_inputs_sha256'].items())
    metric=h.official_metric_functions(RAW/'HybridQA/evaluate_script.py')
    assert metric['compute_exact']('The Manchester United!','Manchester United')==1
    result={'status':'passed','splits':stats,'main_table_pages_overlap':0,'question_ids_overlap':0,
        'shared_linked_entity_pages':manifest['shared_linked_entity_page_count'],
        'shared_exact_passage_texts':len(text_hashes['train']&text_hashes['test']),
        'adapted_contexts_equal_original_sources':True,'gold_equals_original_annotations':True,
        'all_linked_passages_preserved':True,'raw_files_rechecked':len(manifest['raw_inputs_sha256']),
        'raw_inputs_unchanged':True,'api_calls':0,'training_started':False}
    save(OUT/'validation.json',result)
    report=['# HybridQA足球主题：35题训练、15题评测','',
        '原数据集只读。所有新文件均位于FiboHybridQA的独立输出目录。本轮完成选集、数据适配和验证，没有开始API训练。',
        '', '## 选集结果','', '| 分组 | 题数 | 不同主表页面 | 球员 | 球队/球场 | 赛事 |', '|---|---:|---:|---:|---:|---:|']
    for split,label in [('train','训练'),('test','评测')]:
        st=stats[split];c=st['groups'];report.append(f"| {label} | {st['questions']} | {st['main_pages']} | {c.get('players',0)} | {c.get('clubs',0)} | {c.get('competitions',0)} |")
    report+=['', '训练来自原始train.json；评测来自有标准答案的dev.json。原始test.json没有公开答案，本轮不使用。',
        '先以标题关键词粗筛，再核对表头和原表介绍中的足球标记；排除板球印度超级联赛、美式足球、橄榄球、澳式足球等。候选标题和表头在本轮逐项查看，确认选中50表为足球相关。',
        '固定随机种子20261204，在球员/球队球场/赛事三个结构组内抽取；每个主表页面最多1题，再交错安排训练次序。只保留3—20数据行、2—10列表格，以维持小规模实验的表格大小范围。没有按答案、难度或模型能否答对来挑选，也没有宣称这些规则穷尽所有足球表。',
        '训练候选先排除官方dev中出现的主表页面编号，再核对最终50张表的实际Wikipedia URL。主表页面、题号和完整上下文指纹均无跨组重复。',
        '', '## 语料与泄漏边界','',
        '每题上下文只包含其原始表格、表自身介绍/章节文字和单元格或表头链接对应的维基段落。没有合并其他表格，也没有读取traced答案节点来筛选证据。',
        '原始表格文字和链接均保留，完整链接段落没有按问题或答案裁剪。构图可读取完整上下文；起草Schema使用显式表头、首/中/末3行样例、全部行首标签和所附文本。表头不再靠数字分布猜测，避免纯文本表漏掉样例。',
        f"两组仍共享{result['shared_linked_entity_pages']}个链接实体页面，且有{result['shared_exact_passage_texts']}份完全相同的链接段落文字。例如国家、俱乐部等公共实体会出现在不同表中。这里保证的是主表页面/完整上下文隔离，不是所有背景实体知识完全隔离；后续汇报须说明这一点。",
        f"完整上下文最长为训练{stats['train']['max_context_chars']}字符、评测{stats['test']['max_context_chars']}字符。文本未截断；后续构图需明确记录抽取预算及遗漏，不能把当前数据准备当作已有完整实例图。",
        '', '## 文件及字段','']
    for label,path in [('训练数据',OUT/'train'),('评测数据',OUT/'test'),('训练题目清单',OUT/'train/questions_zh.md'),
        ('评测题目清单',OUT/'test/questions_zh.md'),('选择与溯源清单',OUT/'selection_manifest.json'),
        ('完整候选目录',OUT/'candidate_catalog.json'),('Schema输入示例',OUT/'sampled_source_example.json'),('数据验证',OUT/'validation.json')]:
        report.append('- '+label+'：'+link(path))
    report+=['',
        '- sources.jsonl：每行一个上下文。context_id是上下文编号；split为train/test；table包含uid表编号、title标题、url原页面、header_rows=[0]显式表头、row_lengths各行列数、cells单元格。cells中的id是证据地址，row/column为从0开始的位置，raw_text为原文字，links为原维基链接。这里第0行为表头，原data第0行对应第1行。',
        '- sources中的paragraphs：id为文本证据地址，text为原文，kind区分table_metadata与linked_passage；source_uid表示原字段或维基链接，order为稳定顺序。链接段落另有wiki_id（原维基实体标识）和linked_cells（哪些单元格链接到它），用于后续表文实体对齐。',
        '- questions.jsonl：id适配题号，source_uid原question_id，context_id对应语料，question原英文问题，sequence本次运行顺序。不含标准答案。',
        '- gold.jsonl：id对应题目，reference.kind=hybridqa，answer_text原始标准答案，original_question_id原题号。此文件只用于评分与训练监督，不能传给评测构图或Agent。',
        '- questions_zh.md：中文表头的人工阅读清单，列序号、表格、子主题、原问题；原题没有翻译或改写，不含答案。',
        '- selection_manifest.json：seed抽样种子；selection_policy选集与隔离规则；quotas各主题题数；candidate_counts候选量；rejected_tables排除原因计数；splits中selection记录sequence/question_id/context_id/table_id/title/page_key/group/headers/data_rows及原文件路径、context_fingerprint内容指纹；file_hashes锁定准备文件；raw_inputs_sha256及raw_input_integrity核对读过的原文件；shared_linked_entity_pages明确记录两组共享的链接实体。',
        '- candidate_catalog.json：满足声明规则的候选表格，包含题目选择前的标题、表头、子主题、主题依据theme_evidence和原文件位置，不包含标准答案。',
        '- sampled_source_example.json：首个训练上下文的Schema起草输入；column_header_rows为显式表头，row_headers为行首标签，sample_rows为3行样例，paragraphs为所附原文，sampling说明选了哪些行；links/wiki_id/linked_cells保留表文对应线索。',
        '- validation.json：status验证状态；splits统计；main_table_pages_overlap/question_ids_overlap为主页面/题号重复数；shared_linked_entity_pages/shared_exact_passage_texts为背景文本共享量；其余布尔项记录适配内容、答案、链接完整性、原文件摘要检查；api_calls=0、training_started=false明确当前仅完成数据准备。',
        '', '## 新代码','',
        '- '+link(ROOT/'src/fibo_hybridqa/hybridqa_data.py')+'：只读适配、显式表头3行采样、维基链接保留，以及直接加载作者EM/F1纯函数；不执行作者评分脚本的命令行入口，不修改原文件。',
        '- '+link(ROOT/'scripts/prepare_hybridqa_football_v1.py')+'：固定规则抽样并另存数据；如果输出目录已存在会停止，防止无意重抽。',
        '- '+link(ROOT/'scripts/validate_hybridqa_football_v1.py')+'：逐题重读原表和文本核对，验证隔离和文件摘要，生成本说明。',
        '- '+link(ROOT/'tests/test_hybridqa_football_data.py')+'：7项检查涵盖链接原样保留、纯文本表3行样例、缺失文本拒绝、页面归一化、主题排除、真实划分及官方EM/F1。',
        '', '下一步接入同样的空S/F逐题训练、Qwen Judge联合修复、冻结S/F重构图回放与评测。当前没有生成足球Schema、函数库或实例图，也不沿用财报Schema或FIBO作为足球领域本体。']
    (OUT/'README_zh.md').write_text('\n'.join(report)+'\n',encoding='utf-8')
    print(json.dumps(result,ensure_ascii=True,indent=2))


if __name__=='__main__':run()
