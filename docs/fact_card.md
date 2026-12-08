# 事实卡 Schema v1（感知层 ↔ 引擎 ↔ 标注 契约）

感知层（perceive.py）唯一职责：把一张材料图变成下列结构化事实卡。**只提取，不裁决，不猜测**。

```jsonc
// Card：每个 material 一张
{
  "material_id": "m…",            // 任务原样回传
  "page_index": 1,                // 来自任务 materials 的源页码
  "role": "package_photos",       // 来自任务 materials.role
  "source_type": "photo",         // 来自 material_context，可由感知复核
  "status": "ok",                 // ok | download_failed | unreadable_image
  "labels": [                     // 标签对象：有可辨认边界的一张标签/字段区块
    {
      "bbox": [x1,y1,x2,y2] | null,     // 标签整体边界，可辨认时给
      "carrier": "outer_package" | "tag" | "document" | null,
      "connected": true | false | null, // 附签连接关系（仅 tag 有意义；不确定=null）
      "voided": true | false,           // 是否清晰标注"作废"；模糊不给 true
      "fields": [
        { "name": "型号",             // 字段名（NFKC 后）
          "value": "EDU-753" | null,  // 不可读必须 null
          "line": "型号：EDU-753",    // 整行文本（标注目标 value 用）
          "bbox": [x1,y1,x2,y2] | null,
          "readable": true | false } ]
    }
  ],
  "text_lines": [ {"text":"…","bbox":[..]|null,"readable":bool,"noise":bool} ], // 全部可见行；装饰文字 noise=true
  "shapes": [ {"kind":"circle|triangle|square|star|dot|seal|qr|barcode|other",
                "bbox":[..], "filled":bool|null, "closed":bool|null,
                "color":null|"blue"|"yellow"|…, "count":int|null, "text_inside":null|"…"} ],
  "matrix": { "rows":["…"],"cols":["…"],
              "cells":[{"r":0,"c":0,"state":"present|absent|unreadable","bbox":[..]}] } | null,
  "view": { "is_standard_front_view": bool|null, "face_id": str|null,   // 来自 context，感知复核
            "faces_shown": ["front"] | null,
            "boundaries": {"top":bool|null,"bottom":bool|null,"left":bool|null,"right":bool|null} } | null
}
```

不变量：
- `value=null ⇔ readable=false`；不可读时 line 给可见部分（如 `型号：{MASK}`），禁止猜测
- bbox 全部 normalized_xyxy，0≤x1<x2≤1
- 状态枚举封闭：status 三值、carrier 四值、state 三值
- 干扰文字（运输记录/归档号）只进 text_lines 且 noise=true，不进 fields
- materials 数组顺序保留任务顺序；下载失败 → status=download_failed（引擎转 error，不是 ambiguous）
