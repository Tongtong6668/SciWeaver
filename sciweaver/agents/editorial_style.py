"""Retrieve human-entered editorial style descriptions, not factual evidence."""
from __future__ import annotations

STYLE_FIELDS = {"title_design":"标题", "opening":"开头", "narrative":"叙事", "concept":"概念解释",
                "term_usage":"术语", "paragraph":"段落", "rhythm":"节奏", "citation":"引文",
                "risk_comm":"风险沟通", "ending":"结尾"}


def recall_style(store, topic: str) -> str:
    lines = []
    default = str(store.get_preference("default_style_text", "") or "").strip()
    if default:
        lines.append("个人默认风格：" + default[:1200])
    examples = store.list_exemplars(topic=topic, min_rating=4, limit=3)
    if not examples:
        examples = store.list_exemplars(min_rating=4, limit=3)
    for example in examples:
        parts = [f"{label}：{example.style.get(key, '')[:350]}" for key,label in STYLE_FIELDS.items() if example.style.get(key)]
        if parts:
            lines.append(f"范文 {example.title} 的编辑特征：" + "；".join(parts))
    return "\n".join(lines)[:4500]


def install_pdf_styles(store):
    """显式导入。按原链接识别，保留人工修订和评分。"""
    profiles = [
        ("生活行为与风险", "人民日报健康客户端 · 2025-05-06", "UP6RddO6SCG702qiBAQGQQ",
         ["点明场景和疑问，不夸大后果", "从读者习以为常的厨房动作发问",
          "按真实行为组织，每处联系风险解释与替代做法，不固定条数", "说明动作如何改变接触",
          "用日常动词转述，必要术语随文解释", "短段聚焦一个动作，关键判断局部加粗",
          "在现场细节、研究发现和行动之间切换", "用时间、机构和研究设计引出发现，句后编号，文末集中来源",
          "交代研究情境，区分检测与个人剂量", "落到下一次可以改变的具体动作"],
         ["蓝", "浅灰", "居中短编号标题，节间留白大于段间", "行为后接通栏生活照片，约4比3或3比2，仅用于解释操作", "句尾编号，文末浅灰来源区", "图下小号浅灰居中"]),
        ("单一物质综合科普", "云南疾控 · 2026-04-28", "LJ0Bvpcec8VDIJgp_6P0Vg",
         ["物质名配具体问题，避免恐吓", "从可感知的性质或接触场景切入",
          "区分职业和日常，按途径、急慢性影响、分层防护展开，按证据取舍", "让物质性质、进入途径和靶器官形成解释链",
          "先中文释义，必要时补缩写", "并列场景分组，具体条件单列", "提问转场，穿插解释图与短清单",
          "权威结论就近标注原始来源，处置建议需另核", "区分急慢性、职业和一般人群，分别说清行动主体",
          "回到公众可做的选择，并指明何时需要专业帮助"],
         ["绿", "黄色编号，关键警示少量红色", "圆角问题标题与编号小节，浅色信息块分组", "途径配示意图，场景配横幅照片约3比2，交替使用", "关键条件用浅色细框，来源独立", "简短弱化，紧随图片"]),
    ]
    for title, source, slug, writing, visual in profiles:
        url = "https://mp.weixin.qq.com/s/" + slug
        if not any(ex.url == url for ex in store.list_exemplars(limit=10000)):
            store.add_exemplar(title=title, source=source, url=url, style=dict(zip(STYLE_FIELDS, writing)),
                               license_note="仅抽象方法，不作医学来源")
        if not any(case.url == url for case in store.list_layout_cases(limit=10000)):
            keys = ("primary_color","secondary_color","heading_levels","image_layout","quote_style","caption_style")
            store.add_layout_case(title=title, style_name=title, source=source+" PDF视觉估计", url=url,
                                  params=dict(zip(keys, visual), paragraph_gap="白底，节前后明显留白"),
                                  is_complete=False)


def writing_hint(ex):
    return "仅借鉴编辑方法：" + "；".join(label + "：" + ex.style[k][:350]
                                  for k,label in STYLE_FIELDS.items() if ex.style.get(k))


def layout_hint(case):
    return "沿用卫途主题，仅借鉴层级节奏：" + "；".join(
        str(case.params.get(k) or "") for k in ("heading_levels","paragraph_gap","image_layout","quote_style","caption_style")
    ) + "。人工偏好：" + case.liked_reason + "。避免：" + case.disliked_reason
