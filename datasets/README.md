# 本地研究版本 · 2026-12-16

仓库本地提交包含标准行情和固定随机基准；不是公开分发包。第三方数据再分发条件尚未逐项核实，未经确认请勿推送含数据的历史。原始库、个人配置及日常运行结果不放进 Git。

在仓库根目录执行（init、verify 只需 Python 标准库，回测另需研究环境）：

```bash
python -m vnpy_research.datasets init
python -m vnpy_research.datasets verify
python -m vnpy_research.breadth evaluate --output results/replay_01
```

- init 校验 [清单](manifest.json) 中所有文件，以临时目录解压和逐文件核对，安装到 `research_data/`。重复运行只校验现有版本，内容不一致时停止。verify 不会补写。输出实验目录必须是新路径。
- `releases/` 保存历史动态成分行情（含公司行为、终止交易规则）和 pit-weekly-v1 的每周排名、1,000 条路径的每日权益和统计。后续发布另起版本，不能原地重抽。参见[基准规则](../vnpy_research/README.md)。
- `benchmarks/` 是默认示例的历史对照。复跑时逐项比较 comparison.csv、random_summary.csv、baseline.json。交易模型或数据变化后，需重新验证比较口径。
- `manifests/` 保存正式行情、重建输入、原始快照清单及美股验收摘要。新美股原始库不是 v4 回测输入。
- 完整重建还要从私有归档恢复 research_data 和 results 下的补充文件，按[重建说明](../vnpy_research/PIT.md)执行；另保留首轮 random100_20261218 实验作为随机样本锚点。只运行回测不需要这些大文件。
