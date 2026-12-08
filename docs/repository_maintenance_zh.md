# 仓库整理与独立运行

远程：`https://github.com/jianfeng-wen/HybridQA-with-Ontology.git`。

## 这次整理

1. 将本机独立复现的 Oak 组件复制到 `src/fibo_hybridqa/_vendor/oak/`，不是作者官方实现。迁入文件保持复制时原始字节，现有三个执行器改为相对包导入；不再读取 `OAK_PROJECT_ROOT`、旁边的 Oak 目录，也不注入其 `sys.path`。
2. 主 README 改为当前 HybridQA v6 使用说明，旧 README 保存在 `docs/implementation_history.md`，便于查历史差异。
3. 补充 `.env.judge.example` 和空密钥的主模型配置示例。真实 `.env/.env.judge` 留在本机。
4. 更新 `.gitignore`，排除数据、实验产物、缓存、密钥、私人备份、编辑器配置和本地规划日志。保留代码、提示词、测试、环境文件、文档及允许公开的参考元数据。
5. 重大修改完成验证后提交并正常推送；不强制推送、不篡改旧实验成绩。换代码后使用新输出目录。

## 内置组件

| 文件 | 用途 |
|---|---|
| `operators.py` | 实体查询、关系遍历、投影、筛选、聚合等公共算子，导出参数抽取入口 |
| `core.py` | 类型检查、图操作和算子通用实现 |
| `slots.py` | 从问题提取有原文依据的类型化参数，提示词直接写在这里 |
| `expressions.py` | 受控表达式计算及字段分析 |
| `__init__.py` | 包入口 |
| `provenance.json` | 来源、复制日期、各文件 SHA256 和本地导入策略 |
| `SOURCE_NOTICE.md` | 原独立复现项目的来源说明，保留其非官方实现与权利说明 |

`provenance.json` 字段：`source` 是来源说明；`copied_on` 是迁入日期；`files` 是“文件名→原始哈希”；`runtime_policy` 是只加载本包的约定。后续若修改内置实现，应同步记录变更并更新快照，不把变更后的代码描述为原样复制。

执行器的 `operator_manifest()` 会记录新的项目内实现目录与文件哈希；旧实验中的绝对目录属于历史来源记录，不应回写。

## 独立检查

```powershell
python -m pytest tests/test_bundled_operators.py tests/test_named_axioms_v6.py -q
```

`test_bundled_operators.py` 检查：即使环境变量指向不存在的外部 Oak、顶层 `oak` 包被其他包占用，三个执行器仍使用本项目组件；复制哈希一致；参数抽取可用模拟模型后端离线执行。

`test_named_axioms_v6.py` 检查 Schema/OWL/实例执行闭包及真实 HermiT。两组测试不需要本地数据、历史 outputs 或真实 API Key；需要安装项目依赖和 Java。其他历史测试可能依赖不随仓库发布的原数据与实验产物。

## 提交范围和复现边界

当前整理保证 **运行代码不依赖外部 Oak 项目**。原数据和历史实验不随 Git 发布，官方评测脚本仍按研究脚本中配置的数据目录读取；换机器需要配置这些路径。保留历史脚本，避免为了目录好看而破坏实验入口。

```powershell
git status --short
git diff
git diff --cached --stat
git commit -m "Describe the substantive change and validation"
git push origin main
```

提交前检查暂存文件，不提交真实凭据或大型模型响应。历史文件中的本机路径用于追溯，不代表其他机器可以直接运行。未来发布完整实验复现包时，应单独整理数据获取步骤、划分清单和结果档案。
