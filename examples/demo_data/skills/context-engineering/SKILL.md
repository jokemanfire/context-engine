---
name: context-engineering
description: 设计面向大模型的上下文装配：来源、预算、去重与溯源。
---

# Context Engineering

## 原则
- 一切进入提示词的内容都是上下文块，必须带来源（provenance）。
- 先按相关性排序，再按 token 预算贪心装配；超预算的块要显式丢弃并记录原因。
- 近重复内容只保留得分最高的一份，并记录它替代了谁。

## 反模式
- 为记忆、技能、文档分别实现一套检索和拼接逻辑。
- 用固定拼接顺序代替相关性排序。
- 不估算 token，直接把整份文件塞进提示词。

## 验证
- 装配结果必须满足 used_tokens <= budget_tokens。
- 蒸馏后的上下文包必须保留所有 provenance 头和关键数字。
