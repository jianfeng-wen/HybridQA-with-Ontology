"""Render the seven-arm experiment as a Chinese report with per-question traceability."""
import argparse
import json
from collections import Counter
from pathlib import Path

from fibo_hybridqa import sequential_schema_v4 as s
from experiment_data_hybridqa_v1 import ROOT, load_inputs, read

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
    return f'{value * 100:.2f}%'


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
    costs = read(output / 'costs.json') if (output / 'costs.json').exists() else {}
    per_arm = summary['per_arm']
    results = summary['results']
    skipped = summary.get('skipped', [])
    builds = build_rows(output)
    rows = {n: {row['arm']: row for row in results if row['n'] == n}
            for n in sorted({row['n'] for row in results})}
    sources, questions, gold, metric = load_inputs(manifest['split'])

    def count(arm):
        row = per_arm.get(arm)
        return None if not row else row['em_count']

    def delta(left, right):
        if left not in per_arm or right not in per_arm:
            return '—'
        return f"{count(left)} - {count(right)} = {count(left) - count(right):+d}"

    best_structured = max((arm for arm in ARMS if arm != 'direct' and arm in per_arm),
                          key=lambda arm: per_arm[arm]['em_count'], default=None)
    lines = ['# 七臂测试期实验报告', '',
             '同一冻结内核（Schema base + 函数库）下，只改变测试期的 Schema 条件与工具访问；'
             '第 7 臂为无 Schema/图/工具的直接回答。所有输入、摘要与逐题结果均落盘，可追溯。', '',
             '## 零、结论摘要', '',
             (f"- 直接回答臂（无 Schema/图/工具）答对 {count('direct')}/"
              f"{per_arm.get('direct', {}).get('questions', 0)}；最好的结构化臂 "
              f"`{best_structured}` 答对 {count(best_structured)}/"
              f"{per_arm[best_structured]['questions']}。")
             if best_structured else '- 结构化臂缺失',
             f"- Schema 效应（扩展 − 冻结）：函数库+算子 {delta('ext_both', 'frozen_both')}；"
             f"仅算子 {delta('ext_operators', 'frozen_operators')}；仅函数库 {delta('ext_functions', 'frozen_functions')}。",
             f"- 工具效应（仅函数库 → 加入算子程序）：扩展 Schema {delta('ext_both', 'ext_functions')}；"
             f"冻结 Schema {delta('frozen_both', 'frozen_functions')}。",
             f"- 仅函数库在两种 Schema 下分别答对 {count('ext_functions')}/"
             f"{per_arm.get('ext_functions', {}).get('questions', 0)}、{count('frozen_functions')}/"
             f"{per_arm.get('frozen_functions', {}).get('questions', 0)}，"
             f"弃答 {per_arm.get('ext_functions', {}).get('abstained', '—')}、"
             f"{per_arm.get('frozen_functions', {}).get('abstained', '—')} 题。", '',
             '## 一、设置', '',
             f"- 划分：{manifest['split']}，题号 {manifest['indices']}，每题最多 {manifest['turns']} 轮，邻域规划全部开启。",
             f"- 冻结内核：schema `{manifest['kernel']['schema_sha256'][:16]}`，functions "
             f"`{manifest['kernel']['functions_sha256'][:16]}`，来源 `{manifest['kernel']['source']}`。",
             f"- 内核说明：{manifest['kernel']['note']}",
             f"- 代码摘要（runner 记录）：提示词 `{hashlib_prefix(manifest['prompts'])}`，"
             f"直接回答提示词 `{manifest['direct_prompt_sha256'][:16]}`，runner `{manifest['runner_sha256'][:16]}`。",
             '- 构图：两种 Schema 条件都用当前 build 提示词重建；**补丁为空时扩展臂直接复用冻结臂的图**，'
             '避免同一输入被随机重建两次。',
             '', '| 臂 | 含义 |', '|---|---|']
    lines += [f'| `{arm}` | {LABEL[arm]} |' for arm in ARMS]

    lines += ['', '## 二、主表', '',
              '| 臂 | 计分题数 | EM | 答对 | F1 | 弃答 | 有答但错 | 工具轮次 | 请求数 |',
              '|---|---:|---:|---:|---:|---:|---:|---:|---:|']
    for arm in ARMS:
        row = per_arm.get(arm)
        if not row:
            continue
        lines.append(
            f"| `{arm}` | {row['questions']} | {pct(row['em'])} | {row['em_count']} | {pct(row['f1'])} | "
            f"{row['abstained']} | {row['answered_wrong']} | {row['turns']} | "
            f"{requests_for(output, arm)} |")
    skipped_total = len(skipped)
    if skipped_total:
        lines += ['', f'另有 {skipped_total} 个「臂×题」因输入构建失败被跳过（不计分，见 `skipped.json`）：']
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
        if not value['only_left'] and not value['only_right']:
            continue
        lines.append(f"- `{pair}`：左胜 {value['only_left']}，右胜 {value['only_right']}")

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

    lines += ['', '## 七、如何读这张表', '',
              '1. EM 为官方 HybridQA 精确匹配；F1 对列表题会给部分分，因此列表题的 F1 不能单独当作正确性。',
              '2. 「弃答」与「有答但错」分开计数：两者 EM 都是 0，但含义不同。',
              '3. 臂间比较只在同一冻结内核、同一 build 提示词下成立；绝对数字不可与历史运行直接对比。',
              '4. 15 题为固定开发集，1 题 = 6.67 个百分点；只报计数与配对翻转，不宣称统计显著。',
              '5. 补丁由模型生成，同一题不同批次可能给出不同扩展；本表的扩展内容以 `inputs/extended/*/patch.json` 为准。']
    (output / 'report_zh.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    print('wrote', output / 'report_zh.md')
    print({arm: (row['em_count'], round(row['em'], 3)) for arm, row in per_arm.items()})


def requests_for(output, arm):
    """Exact request count per arm from the recorded response cache."""
    return len(list((output / 'answers' / arm).glob('*/cache/**/*.json')))


def hashlib_prefix(prompts):
    return ','.join(f'{name}:{value[:8]}' for name, value in sorted(prompts.items()))


if __name__ == '__main__':
    main()
