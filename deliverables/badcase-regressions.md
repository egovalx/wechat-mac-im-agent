# 知回典型坏例回归

以下案例采用仓库里的虚构业务资料和测试数据。安装依赖后，在仓库根目录运行对应的 pytest 用例即可复现。

| 场景 | 输入或触发条件 | 预期行为 | 自动化用例 |
| --- | --- | --- | --- |
| 模型编造优惠价 | 两个人询价，模型生成「特价 99 元」 | 拦截无依据的金额，转入人工确认 | [报价核验](../src/tests/test_agent_knowledge.py) `test_missing_title_or_false_price_not_sent` |
| 模型承诺寄出前拍照 | 客户问能否寄快递，模型额外承诺拍照 | 按知识库回复到店自取或快递到付，提供收件信息登记入口 | [寄送话术核验](../src/tests/test_agent_knowledge.py) `test_invented_pickup_registration_offer_falls_back_to_kb_wording` |
| 跨联系人读取记忆 | 当前会话请求另一位联系人的记忆 | 拒绝跨会话读取，允许查询当前联系人的上下文 | [联系人隔离](../src/tests/test_agent_tools.py) `test_contact_memory_tool_is_scoped_to_current_chat` |
| 长文档拆散问答 | 问题靠近切块边界，答案位于下一段 | 问答尽量保留在同一块，按顺序拼接各块能还原正文 | [问答切块回归](../src/tests/test_knowledge_ingest.py) `test_long_import_keeps_faq_pairs_and_preserves_every_source_character` |
| 表头示例金额混入答案 | 长表续块的表头包含示例金额，正文行给出了实际规则 | 保留表头供理解列含义，答案和引用由原始数据行校验 | [表格切块回归](../src/tests/test_knowledge_ingest.py) `test_long_markdown_import_uses_table_context_and_answers_from_original_row` |
