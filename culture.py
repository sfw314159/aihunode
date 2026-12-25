# -*- coding: utf-8 -*-
"""
v132 新增四大板块的数据与渲染（数据与界面分离）
① devflow  AI 产品开发流程
② classics 中华文化传统文化（七卷）
③ food     中华美食
④ sound    世界好声音 · 天籁之音

约定：卡片标题/摘要/小标题中英双语；正文以中文为主（经典原文必须中文）。
"""


try:  # V1.66：文化板块英文对照（与 BOARDS 逐组逐条对应）
    from culture_en import GROUPS_EN
except Exception:  # noqa: BLE001
    GROUPS_EN = {}


def _is_en():
    try:
        import i18n
        return bool(i18n.is_en())
    except Exception:  # noqa: BLE001
        return False


# ============================================================
# ① AI 产品开发流程
# ============================================================
_DEVFLOW = {
    "icon": "🧭",
    "title_zh": "AI 产品开发流程",
    "title_en": "AI Product Dev Flow",
    "stat_zh": "9 步 · v131 全程跑通",
    "stat_en": "9 steps · proven on v131",
    "lead_zh": "这一套不是理论，是守护神从 v96 做到 v131 一路踩出来的九步。"
               "每一步都写清“做什么、判据是什么、这次踩了什么坑”。",
    "lead_en": "Nine steps distilled from shipping the Guardian up to v131 — "
               "what to do, how to tell it worked, and the trap behind each step.",
    "groups": [
        ("1 需求取证 · Evidence first", [
            "先把“现象”和“真因”分开。用户说“卡片不见了”，先查源码里有没有这个卡片，再查布局白名单。",
            "判据：能指出具体一行代码/一个日志时间戳，而不是“可能是缓存”。",
            "坑：v131 断电守护卡“消失”，真因是 _relayout 白名单 order=[0..5,7..9] 漏了 6，卡片被 setVisible(False)。",
        ]),
        ("2 留退路 · Backup before touching", [
            "改任何主程序前先复制一份带时间戳的备份，例如 main.py.v130bak_20261203_143130。",
            "判据：备份文件字节数与修改前一致。",
            "坑：一次性补丁脚本按字符串定位替换，误命中了另一处同名 def，把整个类头删掉；靠备份五分钟复原。",
        ]),
        ("3 小步补丁 · Surgical patch", [
            "一次只改一个逻辑点，改完立即验证，不做“顺手一起改”。",
            "判据：单次 diff 不超过一两百行，能一句话说清改了什么。",
            "坑：大段重写会让“哪一步引入的 bug”无从定位。",
        ]),
        ("4 离屏自检 · Headless self-test", [
            "不开界面先跑断言：纯函数、解析器、多语种输出，全部打印出来对。",
            "判据：所有断言输出预期值；退出码异常但输出完整时可判读（Qt 退出偶发崩溃属正常）。",
            "坑：只看“程序没报错”不够，脚本必须打印实际值，肉眼比对。",
        ]),
        ("5 语法校验 · py_compile", [
            "python -m py_compile main.py，通过的代价是几十毫秒，能省掉一次白打包。",
            "判据：无 SyntaxError、无 TabError。",
        ]),
        ("6 打包 · PyInstaller", [
            "python -m PyInstaller PiNodeGuardian.spec --noconfirm --distpath dist_v132 --workpath build_v132",
            "判据：dist 目录生成 exe，体积与上一版接近（异常变小通常意味着漏文件）。",
            "坑：新增的 .py 模块必须被主程序 import 到，否则不会被收进包。",
        ]),
        ("7 增量部署 · Merge, never overwrite", [
            "只覆盖程序文件，settings.json 必须“合并缺失字段”而不是整体替换。",
            "判据：部署后 settings.json 里 lang、disclaimer_agreed 等用户偏好仍在。",
            "坑：v131 一次整体覆盖把 lang 从 en 重置成 zh，界面变中文，白排查半小时。",
        ]),
        ("8 重启验收 · Restart & verify", [
            "先停旧进程（按路径过滤 *安装包_v132*），再启新 exe；确认单实例互斥量正常。",
            "判据：进程 Path 指向新目录，窗口标题版本号正确。",
        ]),
        ("9 逐语种截图 · Screenshot per language", [
            "PrintWindow 截图是纵向翻转的，用 System.Drawing 的 RotateFlip(RotateNoneFlipY) 修正（Rotate180 会变镜像）。",
            "判据：每个语种截一张，卡片标题、状态字、按钮、日志说明四处都不许残留别种语言。",
            "坑：只测中文和英文，葡语/阿语里混着的英文键就漏了。",
        ]),
        ("红线 · Guardrails", [
            "口令与 AI 密钥不落盘，运行时输入；配置文件只存只读凭证。",
            "隧道与网络相关进程任何时候不主动停。",
            "老文件保留做记号，不删除、不改名。",
        ]),
    ],
}


# ============================================================
# ② 中华文化传统文化（七卷 · 三档）
# ============================================================
_CLASSICS = {
    "icon": "📜",
    "title_zh": "中华文化 · 七卷",
    "title_en": "Chinese Classics · 7 Volumes",
    "stat_zh": "共读 / 专学 / 生活 三档",
    "stat_en": "Shared · Specialized · Living",
    "lead_zh": "三层分工：共读层对外可通约，专学层讲体系源流不承诺效果，生活层可上手。"
               "七卷每篇统一三件套：原文（带拼音断句）→ 白话直解 → 一句口诀。",
    "lead_en": "Three tiers: shared (universally legible), specialized (system & lineage, no claims), "
               "living (hands-on). Every text: original with pinyin & pauses → plain reading → one-line key.",
    "groups": [
        ("共读层 · 全球共享的五条", [
            "天人合一 / 道法自然 —— 最早的生态伦理，对应今天的气候议题。",
            "仁与礼 —— 把“人如何相处”讲成可操作的伦理，不是抽象道德。",
            "和而不同 / 中庸 —— 多元共存的方法论，比“包容”更有尺度感。",
            "知行合一 —— 反对空谈的实践哲学，任何文化都能接。",
            "禅 —— 心性修养，跨宗教、跨语言。",
        ]),
        ("卷一 周易", [
            "六十四卦卡片：卦象、卦辞、爻辞；乾坤两卦做精读。",
            "系辞传名句：“一阴一阳之谓道”“穷则变，变则通，通则久”。",
            "读法：先看象，再读辞，最后落到“这件事处在哪一爻”。",
            "口诀：象辞变占，四者不偏废。",
        ]),
        ("卷二 黄帝内经", [
            "重点篇目：上古天真论、四气调神大论。",
            "核心：法于阴阳，和于术数，食饮有节，起居有常，不妄作劳。",
            "配套：二十四节气与十二时辰（子午流注）对照表。",
            "口诀：顺四时，调作息，治未病。",
        ]),
        ("卷三 黄帝阴符经（三百余字，精读）", [
            "三篇：神仙抱一演道章 / 富国安人演法章 / 强兵战胜演术章。",
            "关键句：“观天之道，执天之行，尽矣”“天性，人也；人心，机也”“五贼在心，施行于天”。",
            "注本对照：李筌、张果、朱熹三家分歧处单列。",
            "口诀：观天执天，机在人心。",
        ]),
        ("卷四 四书五经", [
            "四书：《大学》（三纲领八条目）、《中庸》（中庸与诚）、《论语》、《孟子》。",
            "五经：诗、书、礼、易、春秋，各取要句与背景。",
            "读法：先《大学》立框架，再《论语》看落地，最后《孟子》看气魄。",
            "口诀：格致诚正，修齐治平。",
        ]),
        ("卷五 王阳明心学", [
            "三句话：心即理、知行合一、致良知。",
            "四句教：无善无恶心之体，有善有恶意之动，知善知恶是良知，为善去恶是格物。",
            "《传习录》选段：事上磨、破心中贼。",
            "口诀：事上磨，心上验。",
        ]),
        ("卷六 佛学三经", [
            "《心经》：二百六十字全文，带拼音与断句，逐句直解。",
            "《金刚经》：三十二分结构，重点“应无所住而生其心”。",
            "《六祖坛经》：行由品、般若品；核心“菩提自性，本来清净”。",
            "口诀：照见五蕴，无所住心。",
        ]),
        ("卷七 奇门旨归（专学 · 非入门）", [
            "盘面：九宫、八门（休生伤杜景死惊开）、九星（天蓬至天英）、八神。",
            "起局：阳遁阴遁、三元、超神接气、拆补法，附一步一步推演示例。",
            "断法：用神取法、门星神组合的基本判读。",
            "声明：只讲体系与源流，不做吉凶承诺；是否加“按时辰自动起局”待定。",
        ]),
        ("生活层 · 可上手单元", [
            "节气食养：一节气一汤一茶。",
            "书法：从永字八法起，一周一字。",
            "古琴/茶：听一段、泡一壶，先感受再讲理。",
        ]),
    ],
}


# ============================================================
# ③ 中华美食
# ============================================================
_FOOD = {
    "icon": "🍲",
    "title_zh": "中华美食",
    "title_en": "Chinese Cuisine",
    "stat_zh": "八大菜系 · 家常料比",
    "stat_en": "8 cuisines · home recipes",
    "lead_zh": "按“菜系—代表菜—火候要点”排，家常部分给料比和分钟数，照做就行。",
    "lead_en": "Organized as cuisine → signature dish → heat control; home section gives ratios and minutes.",
    "groups": [
        ("八大菜系 · 一句话定位", [
            "鲁菜 —— 咸鲜为本，善用高汤，火候讲“扒、爆、塌”。",
            "川菜 —— 一菜一格，百菜百味，麻辣之外还有鱼香、怪味、糊辣。",
            "粤菜 —— 清而不淡，鲜而不俗，重原味与镬气。",
            "闽菜 —— 汤菜见长，善用红糟、虾油，讲究“一汤十变”。",
            "苏菜 —— 刀工精细，浓油赤酱与清淡并存。",
            "浙菜 —— 清爽鲜嫩，西湖醋鱼、东坡肉为代表。",
            "湘菜 —— 香辣、酸辣，腊味与蒸菜见功。",
            "徽菜 —— 重油重色重火功，善烧善炖。",
        ]),
        ("家常料比 · 直接照做", [
            "红烧：生抽 2 : 老抽 0.5 : 糖 1 : 料酒 1，加水没过食材，中小火 25–35 分钟收汁。",
            "糖醋：糖 2 : 醋 2 : 生抽 1 : 水 4，最后水淀粉勾薄芡。",
            "鱼香：泡椒 1 : 糖 1.5 : 醋 1.5 : 生抽 1 : 蒜姜葱适量。",
            "清蒸鱼：水沸后上锅，一斤鱼 8 分钟，关火焖 2 分钟，淋热油再浇蒸鱼豉油。",
            "白灼虾：水沸加姜葱料酒，虾变红卷曲即捞（约 90 秒），过冰水更弹。",
        ]),
        ("火候三条铁律", [
            "热锅凉油：锅烧到冒微烟再下油，不粘且香。",
            "分批下锅：一次下太多，温度骤降就出水，出不了锅气。",
            "盐分两次：炒制中给底味，起锅前补口，避免一次过咸。",
        ]),
        ("地方小吃 · 按地域", [
            "北方：煎饼果子、肉夹馍、驴打滚、胡辣汤。",
            "江南：小笼包、生煎、阳春面、青团。",
            "川渝：担担面、抄手、钵钵鸡、酸辣粉。",
            "岭南：肠粉、虾饺、云吞面、双皮奶。",
            "西北：牛肉面、羊肉泡馍、酿皮、烤包子。",
        ]),
        ("今天吃什么 · 随机推荐池", [
            "快手 15 分钟：番茄炒蛋 / 蒜蓉西兰花 / 葱油拌面 / 蛋炒饭。",
            "一锅出：土豆炖牛腩 / 黄焖鸡 / 豆角焖面 / 酸菜鱼。",
            "清淡：清蒸鲈鱼 / 白灼菜心 / 冬瓜丸子汤。",
            "想喝汤：番茄蛋汤 / 紫菜虾皮汤 / 山药排骨汤。",
        ]),
    ],
}


# ============================================================
# ④ 世界好声音 · 天籁之音
# ============================================================
_SOUND = {
    "icon": "🎵",
    "title_zh": "世界好声音 · 天籁之音",
    "title_en": "Voices of the World",
    "stat_zh": "4 类 · 曲目卡 + 试听入口",
    "stat_en": "4 categories · cards + listen links",
    "lead_zh": "只做“曲目卡 + 试听入口”，不把音频打进安装包（版权与体积）。"
               "按人声、器乐、自然声、世界音乐四类归档，每条写清来源地与推荐理由。",
    "lead_en": "Cards plus listening links only — no audio bundled (copyright and size). "
               "Four shelves: voice, instruments, nature, world music.",
    "groups": [
        ("人声天籁", [
            "格里高利圣咏（欧洲修道院）—— 单声部、无伴奏，听的是空间的回响。",
            "呼麦 / 长调（蒙古高原）—— 一人两声部，草原的辽阔感。",
            "江南评弹、昆曲水磨腔（中国）—— 一唱三叹，字音即音乐。",
            "福音合唱（美洲）—— 群体和声的力量感。",
        ]),
        ("器乐之音", [
            "古琴《流水》（中国）—— 泛音如滴水，最有“留白”的乐器。",
            "尺八 / 能乐（日本）—— 一个音里的呼吸与气口。",
            "西塔琴（印度）—— 微分音的滑动，拉格的即兴。",
            "大提琴无伴奏组曲（欧洲）—— 单件乐器的完整建筑。",
        ]),
        ("自然之声", [
            "雨落竹林 / 檐下滴水（东亚）—— 最适合配合读书、写字。",
            "高原风与经幡（青藏）—— 低频风噪，深度专注。",
            "海浪与礁石（海岛）—— 稳定节律，助眠。",
            "林间鸟鸣清晨（温带森林）—— 唤醒用，别放深夜。",
        ]),
        ("世界音乐 · 跨界", [
            "凯尔特民谣（爱尔兰/苏格兰）—— 风笛与竖琴，叙事性强。",
            "弗拉门戈（西班牙）—— 吉他、掌击、舞步三件套。",
            "非洲鼓乐（西非）—— 多声部节奏，最好跟着拍手。",
            "安第斯排箫（南美）—— 高原的空旷与苍凉。",
        ]),
        ("使用说明", [
            "点“试听”走系统默认浏览器/音乐应用，不在本程序内播放。",
            "曲目只写名称、来源、理由，不放歌词文本，避免版权问题。",
            "若某条找不到可试听版本，仅保留文字介绍。",
        ]),
    ],
}


# ============================================================
# ⑤ 公益事业（V1.66.6 新增，归入「扩展功能」）
# ============================================================
_CHARITY = {
    "icon": "\U0001F49A",
    "title_zh": "公益事业",
    "title_en": "Public Benefit",
    "stat_zh": "3 条线 · 免费开放",
    "stat_en": "3 tracks · free & open",
    "lead_zh": "公益不是口号，是三条能落地、能查账的线：乡村数字教育、开源免费、透明合规。"
               "每一项都不向受助者收费，也不占用他们的个人信息。",
    "lead_en": "Three executable, auditable tracks: digital education in rural areas, open-source "
               "free access, and transparent compliance. Nothing is charged to the people we help.",
    "groups": [
        ("一 · 乡村数字教育", [
            "给乡镇学校、合作社、个体农户装守护节点：一台旧电脑即可跑，教程按「小白操作」写，不要求懂命令。",
            "内容只放本地知识库：农技、节气、卫生常识、基础法律，全部离线可用。",
            "判据：对方能在没有技术人员在场的情况下自己重启并恢复运行。",
        ]),
        ("二 · 开源免费", [
            "客户端与文档开源，任何人可以免费下载、免费使用、免费再分发。",
            "不做付费墙，不做功能阉割版，不锁定用户数据。",
            "判据：断网、换机、换城市后仍可自行部署，不依赖任何中心账号。",
        ]),
        ("三 · 透明与合规", [
            "捐赠与支出逐笔记账，公开台账，可导出核对。",
            "红线：不代收代付、不出租出借账户、不采集身份证与人脸，不碰资金池。",
            "判据：任何一笔支出能在台账里指到具体时间、用途、经手人。",
        ]),
        ("原则", [
            "先让别人用得上，再谈规模；能少花一分就少花一分。",
            "不承诺效果，只交付方法和证据。",
        ]),
    ],
}

# ============================================================
# ⑥ 食音书院（V1.66.6 新增，归入「扩展功能」）
# ============================================================
_SHIYIN = {
    "icon": "\U0001F372",
    "title_zh": "食音书院",
    "title_en": "Shiyin Academy",
    "stat_zh": "食 · 音 · 书 三课",
    "stat_en": "Food · Sound · Classics",
    "lead_zh": "以食入口、以音入心、以书入理。三课各成一条线，也允许只学一门。"
               "所有课只讲做法与原理，不承诺疗效，不卖玄学。",
    "lead_en": "Food opens the door, sound settles the mind, classics give the reasoning. "
               "Each track stands alone; nothing claims a cure.",
    "groups": [
        ("食 · 一日三餐", [
            "按节气配膳：春养肝、夏养心、秋养肺、冬养肾，落实到具体食材与火候。",
            "八大菜系各取一手家常做法，讲清「为什么这样下锅」，不追求摆盘花活。",
            "判据：照着做完能吃、能复现，第二天不回锅。",
        ]),
        ("音 · 以声养心", [
            "五声音阶与气息练习：宫商角徵羽对应五脏的说法只作文化讲解，不作医疗承诺。",
            "吟诵与朗读：古文按断句与平仄读，先把字读准，再谈韵味。",
            "判据：连续练两周，能自己听出气息长短的变化。",
        ]),
        ("书 · 以经典为骨", [
            "选读不贪多：一周一篇，原文带拼音与断句，配白话直解与一句口诀。",
            "共读与专学分线：共读层对外可讲，专学层只讲源流与体系。",
            "判据：能用自己的话把一篇讲给外行听懂。",
        ]),
        ("书院规则", [
            "线上讲义免费，线下小班只收场地与材料成本。",
            "不搞等级头衔，不收取「秘传」费用。",
        ]),
    ],
}

# ============================================================
# ⑦ 二手商品交易市场（V1.66.9.8 新增，归入「扩展功能」）
# ============================================================
_MARKET = {
    "icon": "\U0001F48E",
    "title_zh": "二手商品交易市场",
    "title_en": "Pre-owned Marketplace",
    "stat_zh": "全球最大",
    "stat_en": "World's largest",
    "lead_zh": "全球最大的二手商品交易市场。一件东西换过主人，"
               "身世要能追、价格要能查、真假要能鉴。",
    "lead_en": "The world's largest second-hand goods trading market. Every item has changed hands, "
               "so its history must be traceable, its price checkable and its authenticity verifiable.",
    "groups": [
        ("一 · 市场定位", [
            "一句话定位：全球最大的二手商品交易市场——首饰、腕表、包袋配饰、民族银饰、旧器杂项都上架。",
            "“二手”先说清楚：一件东西换过主人，身世（何时何价成交、谁鉴定过）必须能追。",
            "判据：任意一件标的，能指到上一次成交记录与鉴定编号，而不是“听卖家说”。",
        ]),
        ("二 · 收货与鉴定", [
            "成色三级：A 近新、B 有使用痕迹、C 有明显磨损，缺陷逐项拍照入档。",
            "鉴定不自己说了算：接第三方鉴定机构，报告编号可回查；同一件两家结论差一档以上必须公示。",
            "判据：鉴定报告对得上标的，编号能在机构侧核验。",
        ]),
        ("三 · 定价与成交", [
            "价格只由公开成交与鉴定结果决定，不托价、不刷“只剩一件”。",
            "钱走持牌通道，平台不设资金池、不做代收代付，不卖回购承诺式金融产品。",
            "判据：每笔成交可导出成交价、日期、鉴定号、通道流水号，四项对得上。",
        ]),
        ("四 · 合规红线", [
            "不收受保护材质：象牙、犀角、玳瑁、珊瑚等一律拒收，来源不明的野生动物制品直接退回。",
            "不虚假宣传，不把二手当新品卖；翻新、修复必须标注，瑕疵不隐瞒。",
            "判据：拒收清单与审核记录留档，遇红线先停后审，不边收边解释。",
        ]),
    ],
}

BOARDS = {
    "devflow": _DEVFLOW,
    "classics": _CLASSICS,
    "food": _FOOD,
    "sound": _SOUND,
    "charity": _CHARITY,
    "shiyin": _SHIYIN,
    "market": _MARKET,
}

ORDER = ["devflow", "classics", "food", "sound", "charity", "shiyin", "market"]


def _code():
    try:
        import i18n
        return str(i18n.CODE or "zh")
    except Exception:  # noqa: BLE001
        return "zh"


_TITLES = {
    "devflow": {
        "zh": "AI 产品开发流程",
        "en": "AI Product Dev Flow",
        "ru": "Процесс AI-разработки",
        "ko": "AI 제품 개발 프로세스",
        "fr": "Processus de dev. produit IA",
        "ar": "عملية تطوير منتج الذكاء الاصطناعي",
        "es": "Proceso de desarrollo de producto IA",
        "pt": "Processo de desenvolvimento de produto de IA",
    },
    "classics": {
        "zh": "中华文化 · 七卷",
        "en": "Chinese Classics · 7 Volumes",
        "ru": "Китайская классика · 7 томов",
        "ko": "중국 고전 · 7권",
        "fr": "Classiques chinois · 7 volumes",
        "ar": "الكلاسيكيات الصينية · 7 مجلدات",
        "es": "Clásicos chinos · 7 volúmenes",
        "pt": "Clássicos chineses · 7 volumes",
    },
    "food": {
        "zh": "中华美食",
        "en": "Chinese Cuisine",
        "ru": "Китайская кухня",
        "ko": "중국 요리",
        "fr": "Cuisine chinoise",
        "ar": "المطبخ الصيني",
        "es": "Cocina china",
        "pt": "Culinária chinesa",
    },
    "sound": {
        "zh": "世界好声音 · 天籁之音",
        "en": "Voices of the World",
        "ru": "Голоса мира",
        "ko": "세계의 목소리",
        "fr": "Voix du monde",
        "ar": "أصوات العالم",
        "es": "Voces del mundo",
        "pt": "Vozes do mundo",
    },
    "charity": {
        "zh": "公益事业",
        "en": "Public Benefit",
        "ru": "Общественная польза",
        "ko": "공익 사업",
        "fr": "Action sociale",
        "ar": "العمل العام",
        "es": "Labor social",
        "pt": "Ação social",
    },
    "shiyin": {
        "zh": "食音书院",
        "en": "Shiyin Academy",
        "ru": "Академия Шиинь",
        "ko": "스이인 아카데미",
        "fr": "Académie Shiyin",
        "ar": "أكاديمية شيين",
        "es": "Academia Shiyin",
        "pt": "Academia Shiyin",
    },
    "market": {
        "zh": "二手商品交易市场",
        "en": "Pre-owned Marketplace",
        "ru": "Рынок б/у товаров",
        "ko": "중고 상품 거래 시장",
        "fr": "Marché de l'occasion",
        "ar": "سوق السلع المستعملة",
        "es": "Mercado de segunda mano",
        "pt": "Mercado de segunda mão",
    },
}

_STATS = {
    "devflow": {
        "zh": "9 步流程", "en": "9 steps",
        "ru": "9 шагов", "ko": "9단계",
        "fr": "9 étapes", "ar": "9 خطوات",
        "es": "9 pasos", "pt": "9 etapas",
    },
    "classics": {
        "zh": "3 档 · 7 卷", "en": "3 tiers · 7 vols",
        "ru": "3 уровня · 7 т.", "ko": "3단계 · 7권",
        "fr": "3 niveaux · 7 vol.", "ar": "3 مستويات · 7",
        "es": "3 niveles · 7 vol.", "pt": "3 níveis · 7 vols",
    },
    "food": {
        "zh": "8 大菜系", "en": "8 cuisines",
        "ru": "8 кухонь", "ko": "8대 요리",
        "fr": "8 cuisines", "ar": "8 مطابخ",
        "es": "8 cocinas", "pt": "8 cozinhas",
    },
    "sound": {
        "zh": "4 类曲目", "en": "4 categories",
        "ru": "4 категории", "ko": "4분류",
        "fr": "4 catégories", "ar": "4 فئات",
        "es": "4 categorías", "pt": "4 categorias",
    },
    "charity": {
        "zh": "3 条线 · 免费开放", "en": "3 tracks · free",
        "ru": "3 линии", "ko": "3개 분야",
        "fr": "3 axes", "ar": "3 مسارات",
        "es": "3 líneas", "pt": "3 linhas",
    },
    "shiyin": {
        "zh": "食 · 音 · 书 三课", "en": "Food · Sound · Classics",
        "ru": "Еда · Звук · Классика", "ko": "食·音·書 3과",
        "fr": "Cuisine · Son · Classiques", "ar": "طعام · صوت · كلاسيكيات",
        "es": "Comida · Sonido · Clásicos", "pt": "Comida · Som · Clássicos",
    },
    "market": {
        "zh": "全球最大", "en": "World's largest",
        "ru": "Крупнейший в мире", "ko": "세계 최대",
        "fr": "Le plus grand", "ar": "الأكبر عالميًا",
        "es": "El mayor del mundo", "pt": "O maior do mundo",
    },
}


def _pick(table, bid):
    c = _code()
    row = table.get(bid, {})
    return row.get(c) or row.get("en") or row.get("zh") or bid


_DETAIL = {
    "zh": "详情", "en": "Details", "ru": "Подробнее", "ko": "상세",
    "fr": "Détails", "ar": "التفاصيل", "es": "Detalles", "pt": "Detalhes",
}

_NOTE = {
    "zh": "",
    "en": "Bilingual: English reading above, original Chinese below.",
    "ru": "Оригинальные тексты остаются на китайском.",
    "ko": "원문은 중국어로 표시됩니다.",
    "fr": "Les textes originaux restent en chinois.",
    "ar": "تبقى النصوص الأصلية بالصينية.",
    "es": "Los textos originales permanecen en chino.",
    "pt": "Os textos originais permanecem em chinês.",
}


def detail_suffix():
    return _DETAIL.get(_code()) or _DETAIL["en"]


def note():
    c = _code()
    return _NOTE.get(c, _NOTE["en"]) if c != "zh" else ""


def title(bid):
    return _pick(_TITLES, bid)


def stat(bid):
    return _pick(_STATS, bid)


def summary(bid, n=3):
    """卡片正文里的前 n 条要点。"""
    d = BOARDS[bid]
    out = []
    en = _is_en()
    eg = GROUPS_EN.get(bid) if en else None
    if eg and len(eg) == len(d["groups"]):
        for (_h, lines), (_eh, elines) in zip(d["groups"], eg):
            for i, ln in enumerate(lines):
                out.append(elines[i] if i < len(elines) else ln)
                if len(out) >= n:
                    return out
        return out
    for _h, lines in d["groups"]:
        for ln in lines:
            out.append(ln)
            if len(out) >= n:
                return out
    return out


def _esc(s):
    try:
        import html as _h
        return _h.escape(str(s))
    except Exception:  # noqa: BLE001
        return str(s)


def html(bid):
    """详情页 HTML：按当前语言单语渲染，同一页面不出现中英混排。"""
    d = BOARDS[bid]
    zh = (_code() == "zh")
    _main = d["title_zh"] if zh else d.get("title_en") or title(bid)
    p = []
    p.append('<div style="font-family:Microsoft YaHei;color:#ded8f5;">')
    p.append('<div style="font-size:19px;font-weight:800;color:#b48cff;">%s</div>'
             % _esc(_main))
    p.append('<div style="height:1px;background:#3a2a63;margin:10px 0 12px 0;"></div>')
    p.append('<div style="font-size:13.5px;line-height:1.75;color:#cfc6ec;">%s</div>'
             % _esc(d["lead_zh"] if zh else d["lead_en"]))
    if zh:
        groups = d["groups"]
    else:
        eg = GROUPS_EN.get(bid) or []
        groups = [(h, ls) for (h, ls) in eg]
        if len(groups) != len(d["groups"]) or any(
                len(a[1]) != len(b[1]) for a, b in zip(d["groups"], groups)):
            groups = [(str(i + 1), ls) for i, (_h, ls) in enumerate(eg)]
    for head, lines in groups:
        p.append('<div style="margin-top:16px;font-size:15px;font-weight:700;color:#5ad1ff;">%s</div>'
                 % _esc(head))
        for ln in lines:
            p.append('<div style="font-size:13.5px;line-height:1.8;color:#ded8f5;'
                     'margin-top:5px;">· %s</div>' % _esc(ln))
    p.append('<div style="height:14px;"></div>')
    p.append('</div>')
    return "".join(p)
