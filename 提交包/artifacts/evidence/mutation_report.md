# 感知卡变异审计报告

- 单元：64　变异族：7　总裁决：448
- 结论翻转：**19**

## B001（13）
- `split_labels` pass→reject（all_requirements_satisfied→fields_not_same_label）case=完整单标签与关联证明 — 型号与材料编号出现在不同的标签上，未处于同一张标签。
- `split_labels` pass→reject（all_requirements_satisfied→fields_not_same_label）case=完整单标签与关联证明 — 型号与材料编号出现在不同的标签上，未处于同一张标签。
- `split_labels` pass→reject（all_requirements_satisfied→fields_not_same_label）case=90毫米附签 — 型号与材料编号出现在不同的标签上，未处于同一张标签。
- `tri_null` pass→ambiguous（all_requirements_satisfied→tag_connection_unconfirmed）case=90毫米附签 — 使用附签承载审核字段，但实拍图未能同时显示附签与该包装的连接关系。
- `combo` pass→ambiguous（all_requirements_satisfied→tag_connection_unconfirmed）case=90毫米附签 — 使用附签承载审核字段，但实拍图未能同时显示附签与该包装的连接关系。
- `split_labels` pass→reject（all_requirements_satisfied→fields_not_same_label）case=79毫米附签 — 型号与材料编号出现在不同的标签上，未处于同一张标签。
- `tri_null` pass→ambiguous（all_requirements_satisfied→tag_connection_unconfirmed）case=79毫米附签 — 使用附签承载审核字段，但实拍图未能同时显示附签与该包装的连接关系。
- `combo` pass→ambiguous（all_requirements_satisfied→tag_connection_unconfirmed）case=79毫米附签 — 使用附签承载审核字段，但实拍图未能同时显示附签与该包装的连接关系。
- `split_labels` pass→reject（all_requirements_satisfied→fields_not_same_label）case=79毫米附签 — 型号与材料编号出现在不同的标签上，未处于同一张标签。
- `tri_null` pass→ambiguous（all_requirements_satisfied→tag_connection_unconfirmed）case=79毫米附签 — 使用附签承载审核字段，但实拍图未能同时显示附签与该包装的连接关系。
- `combo` pass→ambiguous（all_requirements_satisfied→tag_connection_unconfirmed）case=79毫米附签 — 使用附签承载审核字段，但实拍图未能同时显示附签与该包装的连接关系。
- `split_labels` pass→reject（all_requirements_satisfied→fields_not_same_label）case=到期当天 — 型号与材料编号出现在不同的标签上，未处于同一张标签。
- `split_labels` pass→reject（all_requirements_satisfied→fields_not_same_label）case=到期当天 — 型号与材料编号出现在不同的标签上，未处于同一张标签。

## R021（2）
- `split_labels` pass→reject（same_label→split_labels）case=同标签 — 型号与材料编号分散在两张标签上，即使同框也不满足要求。
- `split_labels` ambiguous→reject（label_boundary_uncertain→split_labels）case=边界未知 — 型号与材料编号分散在两张标签上，即使同框也不满足要求。

## R026（4）
- `bbox_null` pass→ambiguous（tri_dot_ok→dot_position_uncertain）case=三角单点 — 无法确认点与边框的位置关系。
- `combo` pass→ambiguous（tri_dot_ok→dot_position_uncertain）case=三角单点 — 无法确认点与边框的位置关系。
- `bbox_null` reject→ambiguous（dot_outside_frame→dot_position_uncertain）case=外点 — 无法确认点与边框的位置关系。
- `combo` reject→ambiguous（dot_outside_frame→dot_position_uncertain）case=外点 — 无法确认点与边框的位置关系。
