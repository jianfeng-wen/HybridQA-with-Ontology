from fibo_hybridqa import prompt_templates_v6 as prompts


def test_template_edits_change_protocol_even_without_python_edits(tmp_path, monkeypatch):
    original = prompts.ROOT
    for name in prompts.NAMES:
        (tmp_path/(name+'.md')).write_bytes((original/(name+'.md')).read_bytes())
    monkeypatch.setattr(prompts, 'ROOT', tmp_path)
    before = prompts.manifest()
    target = tmp_path/'temporal_review.md'
    target.write_text(target.read_text(encoding='utf-8')+'\nAdditional review contract.\n', encoding='utf-8')
    after = prompts.manifest()
    assert [name for name in before if before[name] != after[name]] == ['stage_template/temporal_review']
    assert 'Additional review contract.' in prompts.load_prompt('temporal_review')
