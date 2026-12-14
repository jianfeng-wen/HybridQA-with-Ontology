"""Render the seven-arm experiment as a Chinese report with per-question traceability."""
import argparse
from collections import Counter
from pathlib import Path

from experiment_data_hybridqa_v1 import load_inputs, read

ARMS = ['ext_both', 'ext_functions', 'ext_operators',
        'frozen_both', 'frozen_functions', 'frozen_operators', 'direct']
LABEL = {
    'ext_both': '扩展Schema + 函数库 + 算子程序',
    'ext_functions': '扩展Schema + 仅函数库',
    'ext_operators': '扩展Schema + 仅算子程序',
    'frozen_both': '冻结Schema + 函数库 + 算子程序',
    'frozen_functions': '冻结Schema + 仅函数库',
    'frozen_operators': '冻结Schema + 仅算子程序',
    'direct': '直接给问题+语料（无Schema/图/工具）',
}


def cell(value):
    return str(value).replace('|', '/').replace('\n', ' ')


def short(reason, limit=60):
    text = ' '.join(str(reason or '').split())
    return text if len(text) <= limit else text[:limit] + '…'


def pct(value):
    return '待运行' if value is None else f'{value * 100:.2f}%'


def build_rows(output):
    rows = []
    for condition in ('frozen', 'extended'):
        for path in sorted((output / 'inputs' / condition).glob('*/build.json')):
            row = read(path)
            rows.append({'condition': condition, 'n': int(path.parent.name), **row})
    return rows


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    output = args.output
    summary = read(output / 'summary.json')
    manifest = read(output / 'manifest.json')
    if summary.get('evaluation_version') != 2 or manifest.get('evaluation_version') != 2:
        parser.error('Historical reports are read-only')
    costs = summary['stage_costs']
    per_arm = summary['per_arm']
    results = summary['results']
    skipped = summary.get('skipped', [])
    builds = build_rows(output)
    rows = {n: {row['arm']: row for row in results if row['n'] == n}
            for n in manifest['indices']}
    _, questions, gold, _ = load_inputs(manifest['split'], prepared=manifest['transfer_cohort'])
    for n in manifest['indices']:
        if manifest['question_ids'][str(n)] != questions[n-1]['id']:
            parser.error('Question set changed')

    lines = ['# 七臂实验报告', '',
             '主表按预定题集计算。跳过和运行错误计零，未运行的题目使该臂暂不出分。'
             '条件分仅统计有结果文件的题目，含显式弃答。配对表仅比较共同有结果的题目。', '',
             '## 一、设置', '',
             f"- 样本清单 `{manifest['selection_sha256']}`，来源 {manifest['transfer_cohort'] or '足球开发实验'}。",
             f"- 划分：{manifest['split']}，题号 {manifest['indices']}，结构化臂最多 {manifest['turns']} 轮，开启邻域规划。",
             f"- 冻结内核：schema `{manifest['kernel']['schema_sha256'][:16]}`，functions "
             f"`{manifest['kernel']['functions_sha256'][:16]}`，来源 `{manifest['kernel']['source']}`。",
             f"- 内核状态 {manifest['kernel'].get('release_status', 'unverified')}，冻结阻塞项 {manifest['kernel'].get('freeze_blockers', [])}。",
             f"- 内核说明：{manifest['kernel']['note']}",
             f"- 代码摘要（runner 记录）：提示词 `{hashlib_prefix(manifest['prompts'])}`，"
             f"直接回答提示词 `{manifest['direct_prompt_sha256'][:16]}`，runner `{manifest['runner_sha256'][:16]}`。",
             f"- 代码和提示词快照 `{manifest['source_snapshot']}`，列清单 {manifest['column_ledger']}。",
             f"- 正文对账模式 `{manifest['bridge_mode']}`，参数引用提示 {manifest['suggest_bindings']}。子实验只统计新增成本，完整成本还需加上父实验共享构图。",
             f"- 直接回答保留单元格链接坐标 {manifest['direct_links']}。按一次生成设计。"
             '各臂请求数按成功的模型调用计，不含传输层内部重试。'
             '构图为共享成本，调用时间为累计耗时。',
             f"- 构图成功调用 {costs.get('build', {}).get('requests', 0)} 次。"
             f"全流程成功 {summary['cost']['requests']} 次，失败 {summary['cost']['failed']} 次，"
             f"累计 {summary['cost']['seconds']} 秒。",
             '', '| 臂 | 含义 |', '|---|---|']
    lines += [f'| `{arm}` | {LABEL[arm]} |' for arm in ARMS]

    lines += ['', '## 二、主表', '',
              '| 臂 | 有结果/预定 | EM | 答对 | F1 | 条件 EM | 条件 F1 | 弃答 | 有答但错 | 跳过 | 运行错误 | 待运行 | 轮次 | 成功调用 |',
              '|---|' + '---:|' * 13]
    for arm in ARMS:
        row = per_arm.get(arm)
        if not row:
            continue
        lines.append(
            f"| `{arm}` | {row['observed']}/{row['questions']} | {pct(row['em'])} | {row['em_count']} | "
            f"{pct(row['f1'])} | {pct(row['conditional']['em'])} | {pct(row['conditional']['f1'])} | "
            f"{row['abstained']} | {row['answered_wrong']} | {row['skipped']} | "
            f"{len(row['missing']['error'])} | {len(row['missing']['pending'])} | {row['turns']} | "
            f"{costs.get(arm, {}).get('requests', 0)} |")
    skipped_total = len(skipped)
    if skipped_total:
        lines += ['', f'另有 {skipped_total} 个「臂×题」因输入构建失败被跳过（主表计零，见 `skipped.json`）：']
        for row in skipped:
            lines.append(f"- `{row['arm']}` 第 {row['n']} 题：{row.get('reason')}")

    lines += ['', '## 三、逐题对照（EM）', '',
              '| 题 | 标准答案 | ' + ' | '.join(f'`{arm}`' for arm in ARMS) + ' |',
              '|---|---|' + '---|' * len(ARMS)]
    for n in sorted(rows):
        question = questions[n - 1]
        marks = []
        for arm in ARMS:
            row = rows[n].get(arm)
            if row is None:
                marks.append('—')
            else:
                marks.append('✓' if row['metrics']['em'] == 1 else ('弃答' if row['abstained'] else '✗'))
        lines.append(f"| {n} | {cell(gold[question['id']]['answer_text'])} | " + ' | '.join(marks) + ' |')

    lines += ['', '## 四、配对变化（只看两臂之间翻转的题）', '']
    for pair, value in summary['paired'].items():
        lines.append(f"- `{pair}` 共同 {len(value['common'])} 题，排除 {value['excluded']}，"
                     f"左胜 {value['only_left']}，右胜 {value['only_right']}，"
                     f"左减右 EM {pct(value['mean_delta']['em']) if value['common'] else '不可比'}，"
                     f"F1 {pct(value['mean_delta']['f1']) if value['common'] else '不可比'}。")

    lines += ['', '## 五、输入构建与差异', '',
              '| 题 | 条件 | 扩展(类/对象/数据) | 实体 | 事实 | 复用冻结图 | Schema摘要 | 图摘要 |',
              '|---|---|---|---:|---:|---|---|---|']
    for row in builds:
        added = row.get('added') or {}
        added_text = '—' if row['condition'] == 'frozen' else \
            f"{added.get('classes', 0)}/{added.get('object_properties', 0)}/{added.get('data_properties', 0)}"
        lines.append(f"| {row['n']} | {row['condition']} | {added_text} | {row['entities']} | "
                     f"{row['facts']} | {'是' if row.get('reused_frozen_graph') else '否'} | "
                     f"`{row['schema_sha256'][:8]}` | `{row['graph_sha256'][:8]}` |")

    lines += ['', '## 六、弃答与错误分布', '']
    for arm in ARMS:
        arm_rows = [row for row in results if row['arm'] == arm]
        if not arm_rows:
            continue
        reasons = Counter(short(row.get('reason')) for row in arm_rows if row['abstained'])
        errors = Counter(error.split(':')[0] for row in arm_rows for error in row['errors'])
        lines.append(f"- `{arm}`：弃答 {len([row for row in arm_rows if row['abstained']])}，"
                     f"原因 {dict(reasons.most_common(4))}；执行错误 {dict(errors)}")

    if manifest['bridge_mode'] != 'off':
        lines += ['', '## 正文目标核验', '',
                  '仅检查模型声明的目标。空清单不代表抽取完整。匹配不证明事实语义正确。', '',
                  '| 题 | 目标 | 初始匹配 | 尝试重建 | 候选匹配 | 采用 | 异常 |',
                  '|---|---:|---:|---|---:|---|---|']
        for n in manifest['indices']:
            folder = output / 'inputs' / 'extended' / f'{n:03d}'
            if not (folder / 'build.json').exists():
                continue
            trial = read(folder / 'bridge_trial.json')
            initial = sum(bool(r['matched_ids']) for r in trial['before'])
            new = sum(bool(r['matched_ids']) for r in trial['after']) if 'after' in trial else '—'
            lines.append(f"| {n} | {len(trial['before'])} | {initial} | {trial['attempted']} | "
                         f"{new} | {trial['accepted']} | {trial.get('error_type', '')} |")

    lines += ['', '## 七、如何读这张表', '',
              '1. EM 为官方 HybridQA 精确匹配；F1 对列表题会给部分分，因此列表题的 F1 不能单独当作正确性。',
              '2. 「弃答」与「有答但错」分开计数：两者 EM 都是 0，但含义不同。',
              '3. 臂间比较只在同一冻结内核、同一 build 提示词下成立；绝对数字不可与历史运行直接对比。',
              '4. 训练题及固定开发集仅用于诊断；只报计数与配对翻转，不宣称统计显著。',
              '5. 补丁由模型生成，同一题不同批次可能给出不同扩展；本表的扩展内容以 `inputs/extended/*/patch.json` 为准。']
    (output / 'report_zh.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    print('wrote', output / 'report_zh.md')
    print({arm: (row['em_count'], pct(row['em'])) for arm, row in per_arm.items()})


def hashlib_prefix(prompts):
    return ','.join(f'{name}:{value[:8]}' for name, value in sorted(prompts.items()))


if __name__ == '__main__':
    main()
