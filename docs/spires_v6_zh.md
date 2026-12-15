# v6 接入官方 OntoGPT 与本地 SPIRES 实验

2026-12-15。结论是优先直接读取能够确定的字段，为难以用规则解决的段落保留模型入口。官方 SPIRES 的递归分解在本轮四类小样本上没有提高通过校验的记录数。该入口属于离线实验，不会修改训练中的 S、F 或已采纳图，也不会进入冻结问答。

## 复用了什么

使用 [OntoGPT 官方源码](https://github.com/monarch-initiative/ontogpt/tree/b8f3dee7ea7c315a9be892b30a6a263ac4f1e873)，BSD-3-Clause 许可。克隆版本为 `b8f3dee7ea7c315a9be892b30a6a263ac4f1e873`，包版本 1.2.0。本机安装的 [spires_engine.py](https://github.com/monarch-initiative/ontogpt/blob/b8f3dee7ea7c315a9be892b30a6a263ac4f1e873/src/ontogpt/engines/spires_engine.py) 和克隆的文件 SHA-256 一致。没有复制整仓或修改上游。项目运行时从独立环境的已安装包导入，源代码目录可离线保留用于核查。

- `src/fibo_hybridqa/spires_v6.py` 在 v6 环境运行。`compile_projection` 从根类与字段集合生成小型 LinkML 模板，自动补齐直接主键、必需关系和所指向的类型。`compile_function` 还可从 F 声明的 Schema 依赖寻找有向根。字段保留原 ID 映射，转换为 SPIRES 解析器可识别的小写名称。
- `scripts/spires_worker_v6.py` 在另一 Python 环境运行。它动态生成 Pydantic 类型，将模板传给官方 `SPIRESEngine.extract_from_text`。模板解析、提示构建、嵌套抽取与响应解析由上游实现。自定义的模型客户端只访问本机 127.0.0.1 的 Ollama，使用 qwen2.5:7b，温度 0、种子 42。未启用外部术语服务。上游的 oaklib 与本项目执行函数使用的内置 OAK 相互隔离。
- `candidate_graph` 将候选转换回 v6 图，核对 Schema 摘要、完整字段、同一行、表格原文、段落双向链接以及整数证据，随后执行 ID 规范化、图契约、主键绑定和 SHACL 检查。缺失的单元格及未通过的候选不写入图。单次任务只表示一个记录，不把不同时间或页面的观测合并。候选能通过这些检查仍不代表自然语言关系一定成立。

## 静态编译

44 个最终函数中，33 个能由声明依赖生成有向树模板。6 个无法确定唯一根，3 个含不支持的字面量类型，2 个触发重复类型、环或深度保护。编译成功只说明字段结构可表示，尚未验证这 33 个函数都能自动抽取或回答。当前仅支持直接所属字段、单跳主键分量和单个填充值，整数进入图时还需提供计数单位。多跳键、不同角色复用同一类型、多个必需填充值应单独设计。

## 实验一　同一输入比较三条路径

使用足球训练链最终 S 与第 35 轮队长和球衣赞助商、第 4 轮跨年射手、第 2 轮球场段落。共 18 个任务输入，队长和赞助商有部分共享行。选取了 14 个非空样例和 4 个空白字段。球场任务隐藏表中容量值，仅提供球队、场地名称及关联正文。5 个球场样本特意选用已有模式能找到单个容量的页面，以检查模型值和原文是否一致。

| 路径 | 队长 / 3 | 赞助商 / 3 | 跨年射手 / 3 | 球场 / 5 | 空白未补值 / 4 | 模型调用 |
|---|---:|---:|---:|---:|---:|---:|
| 官方 SPIRES 递归 | 3 | 3 | 3 | 2 | 4 | 38 |
| 单次平铺模板 | 3 | 3 | 3 | 3 | 2 | 18 |
| 直接读取表格和标题，模型只补正文 | 3 | 3 | 3 | 5 | 4 | 5 |

表中正例按整条记录通过证据与图校验计数。平铺方式在两个空队长字段中返回了未获原表支持的非空候选，均被拦下。球场记录主要因队名或场地名与原文不完全一致而待审，未放宽匹配。每条路径还实际运行了已有赞助商函数和此前适配的队长查询，各 3 行的返回值与关系事实 ID 均通过核对。

表头与字段绑定由实验脚本指定，混合方式直接从已知位置读取表格和标题。其 14 条正例中有 9 条完全不需要模型。该结果不能视为端到端抽取准确率。队长、射手和球场使用指定的根和目标字段，赞助商模板直接从已有函数生成。

## 实验二　规则未命中的新页面

`scripts/audit_spires_passages_v6.py` 读取[上一轮 LinkML 研究](linkml_study_v6_zh.md)的样本清单及链接资格，核验原文件摘要，重新读取原始正文、运行旧容量模式并排除训练出现过的页面。对 35 个不同页面各调用一次官方引擎，模型只看段落。以原文数字唯一性、容量用语、时间和近似词等条件进行保守检查。

| 模型解析后 | 页面数 |
|---|---:|
| 证据匹配且候选图通过校验 | 9 |
| 涉及看台、近似量或其他限定，待复核 | 4 |
| 多个容量候选，待复核 | 3 |
| 未解析到可用数值，包括空输出和格式遗漏 | 19 |

例如，700th Anniversary Stadium 页面出现的 4,500 指主看台，不能直接填入全场容量。Skonto 页面同时描述座位数和建设时间，保守检查也会拦下一些合理值。

**同一套新核验规则直接扫描全部数字，得到的 9 个值和模型通过核验的 9 个值完全相同。** 因此不能把相对于旧模式的增量归功于模型。规则开发中看过本批页面，缺乏独立标注，不报告精确率或召回率。接下来应在独立材料上测试跨句关系、同一人物多角色和时间冲突，交替比较纯规则、模型和混合方案。

## 本机复现

在当前机器上已有 `work/ontogpt-v6` 和本机模型，可跳过安装。新机器先按项目 README 安装 v6，另行准备 Ollama 和 qwen2.5:7b。在项目根目录运行下列 PowerShell 命令。已有上游仓库时不要覆盖它，先核对 git rev-parse HEAD。

```powershell
git clone https://github.com/monarch-initiative/ontogpt.git ../ontogpt
git -C ../ontogpt checkout --detach b8f3dee7ea7c315a9be892b30a6a263ac4f1e873
uv venv --python 3.11 work/ontogpt-v6
uv pip install --python work/ontogpt-v6/Scripts/python.exe ../ontogpt linkml-runtime==1.12.1
```

运行时保留项目原有 Python 环境。每次使用新的输出目录。补充试验还需要先按 LinkML 文档生成匹配的清单。检查结果包含模板及程序摘要，候选和观测文件仅供本机分析。

```powershell
$train = 'outputs/schema_generalization_full35_test15_seed20261210_v1/train'
$worker = 'work/ontogpt-v6/Scripts/python.exe'
python -B scripts/study_spires_v6.py --train $train --worker-python $worker --output outputs/spires_new
python -B scripts/audit_spires_passages_v6.py --train $train --audit outputs/linkml_20261215_v3 --worker-python $worker --output outputs/spires_passages_new
python -B -m pytest tests/test_spires_v6.py -q
```

本次输出为 `outputs/spires_20261215_v2` 与 `outputs/spires_passages_20261215_v2`。summary.json 记录模型、引擎和计数，checks.json 保存每项检查，compilation.json 给出各函数的编译结果。没有调用外部付费模型或使用问答标签。
