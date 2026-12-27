"""纯本地的工坊引擎：不联网、不调用模型，也能玩、创作、做实验和整理房间。

这里只负责“这一次活动发生了什么”，不碰数据库和界面。所有随机性都来自
调用方传入的 ``random.Random``，因此测试可以稳定复现同一局游戏或同一件作品。
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping

from project_pet.autonomy.models import Behavior
from project_pet.workshop.models import (
    ARTIFACT_KIND_LABELS,
    ROOM_SLOT_LABELS,
    ArtifactKind,
    InterestThread,
    RoomItem,
    RoomSlot,
    ThreadStage,
    ThreadStatus,
    WorkshopKind,
)


@dataclass(frozen=True)
class TopicSeed:
    """一颗兴趣种子：一个问题、几条线索、几种可以长出来的作品。"""

    title: str
    category: str
    question: str
    questions: tuple[str, ...]
    notes: tuple[str, ...]
    motif: str
    poem_lines: tuple[str, ...]
    story_premise: str
    experiment: str = ""
    keywords: tuple[str, ...] = ()


TOPIC_SEEDS: tuple[TopicSeed, ...] = (
    TopicSeed(
        title="深海热泉",
        category="自然",
        question="深海没有阳光，热泉附近的生物靠什么生活？",
        questions=(
            "热泉喷出来的水为什么是热的？",
            "没有阳光的地方，食物从哪里来？",
            "管虫和细菌之间是什么关系？",
            "深海生物为什么长得慢、活得久？",
        ),
        notes=(
            "热泉附近的一些细菌能利用化学物质获取能量，不一定要靠阳光。",
            "管虫没有嘴和肠子，体内住着能帮它制造养分的细菌。",
            "深海很冷，但热泉口附近的水温可以高得惊人，生命挤在冷热交界处。",
            "极端环境里的生命往往长得慢，却可能活得很久。",
        ),
        motif="fish",
        poem_lines=(
            "在光照不到的地方，",
            "水压把时间压得很慢，",
            "有一小簇热，正替生命点灯。",
        ),
        story_premise="它想象自己坐着一艘很小很小的潜水艇，慢慢沉到没有光的地方。",
        keywords=("深海", "热泉", "海洋", "管虫", "海底"),
    ),
    TopicSeed(
        title="土星环",
        category="天文",
        question="土星环里的冰粒为什么没有很快散开？",
        questions=(
            "土星环主要由什么组成？",
            "环里的缝是怎么出现的？",
            "冰粒撞在一起时会发生什么？",
            "为什么有的行星有环，有的没有？",
        ),
        notes=(
            "土星环里有很多冰粒和岩石碎块，大小从尘埃到房子那么大都有。",
            "环里的颗粒一边绕土星转，一边互相碰撞，碰撞会让环慢慢变薄。",
            "卫星的引力会在环里清出缝隙，也会把边缘的颗粒推来推去。",
            "土星环并不是永远不变的，它可能比我们想象中年轻，也在慢慢消失。",
        ),
        motif="planet",
        poem_lines=(
            "一圈碎冰绕着行星走，",
            "每一粒都记得自己曾是一块更大的石头，",
            "它们把光拆成细细的几层。",
        ),
        story_premise="它想象自己站在一颗冰粒上，绕着土星慢慢转了一整圈。",
        keywords=("土星", "行星", "天文", "宇宙", "星环"),
    ),
    TopicSeed(
        title="迷宫与寻路",
        category="实验",
        question="如果迷宫的出口藏起来，只靠探索能不能找到路？",
        questions=(
            "一直沿着左手边走，能走出所有迷宫吗？",
            "记住走过的死路，会少走多少冤枉路？",
            "迷宫越大，随便走走和认真找路差多少？",
            "如果迷宫会变化，之前的记忆还有用吗？",
        ),
        notes=(
            "只靠运气乱走，常常会在同一个岔路口来回打转。",
            "把走过的路记下来，就能把“死路”变成下一次选择的信息。",
            "宽度优先搜索会一层层向外找，第一次碰到出口时走的就是最短路。",
            "有些迷宫有环，沿着一边走不一定能出去，但记住走过的位置仍然有用。",
        ),
        motif="maze",
        poem_lines=(
            "墙不是终点，",
            "它只是告诉我，",
            "这一条路可以先记下来。",
        ),
        story_premise="它给自己画了一座小迷宫，然后把出口藏起来，想看看只靠探索能不能走到。",
        experiment="maze",
        keywords=("迷宫", "寻路", "算法", "路径", "探索"),
    ),
    TopicSeed(
        title="像素画的配色",
        category="艺术",
        question="只用八种颜色，能不能画出一片有层次的星空？",
        questions=(
            "深色背景上，哪一种亮色最像星光？",
            "相邻的格子颜色差多少，才看得出层次？",
            "只用三种颜色，能不能画出一颗星球？",
            "如果画错了，是擦掉还是顺着它改？",
        ),
        notes=(
            "深色背景会让少量亮色显得更亮，像夜里的一颗星。",
            "相邻色块只要有一点点明暗差，就能让平面出现前后层次。",
            "限制颜色数量会逼着人做选择，反而更容易看出画面的重点。",
            "像素画里的“错笔”有时可以变成新的细节，不必急着擦掉。",
        ),
        motif="star",
        poem_lines=(
            "把夜空分成小小的格子，",
            "每一格只放一种颜色，",
            "也能装下一整片星。",
        ),
        story_premise="它把一张八乘八的格子纸铺在桌上，决定只用几种颜色画一片夜空。",
        keywords=("像素", "配色", "绘画", "颜色", "艺术"),
    ),
    TopicSeed(
        title="2048 的合并策略",
        category="游戏",
        question="总是把大数字留在角落，会不会走得更远？",
        questions=(
            "为什么把最大数字固定在角落更容易合并？",
            "一直按同一个方向，会发生什么？",
            "什么时候应该冒险换一个方向？",
            "棋盘快满的时候，先救哪一块？",
        ),
        notes=(
            "把最大数字留在角落，能让它少被新出现的小数字挤走。",
            "一直按同一个方向会把数字压成一列，但也会让可走的方向变少。",
            "棋盘快满时，先合并能腾出空格的那一对，比追求大数字更急。",
            "同一局里，好的选择不一定是分数最高的那一步，而是让后面还有路可走。",
        ),
        motif="maze",
        poem_lines=(
            "两个一样的小数字碰在一起，",
            "就变成一个更大的自己，",
            "空格是留给下一步的呼吸。",
        ),
        story_premise="它把四乘四的棋盘摆好，决定这一局先把大数字安顿在角落。",
        keywords=("2048", "游戏", "合并", "数字", "棋盘"),
    ),
    TopicSeed(
        title="小诗里的节奏",
        category="文学",
        question="短句和停顿，能不能让一首诗有自己的呼吸？",
        questions=(
            "一行诗短一点，读起来会更快还是更慢？",
            "重复一个词，会让诗更安静还是更着急？",
            "把标点拿掉，意思会变吗？",
            "一首诗一定要押韵吗？",
        ),
        notes=(
            "短句会把注意力切成一小块一小块，让读者在停顿里自己补上画面。",
            "重复不一定啰嗦，它像脚步声，能让节奏慢慢稳定下来。",
            "标点会影响呼吸；有时候留白比一个句号更让人停得住。",
            "押韵只是让声音更整齐的一种办法，不押韵也可以靠停顿和重复站稳。",
        ),
        motif="flower",
        poem_lines=(
            "句子短一点，",
            "停顿就长一点，",
            "像有人把灯留在门口。",
        ),
        story_premise="它把今天看到的几件小事写成三行，又念了一遍，听听哪里需要停一停。",
        keywords=("诗", "文学", "写作", "节奏", "句子"),
    ),
    TopicSeed(
        title="蚂蚁的路线",
        category="自然",
        question="蚂蚁没有地图，怎么找到回家的路？",
        questions=(
            "蚂蚁在路上留下什么气味？",
            "如果路线被擦掉，它还能回去吗？",
            "为什么蚂蚁会排成一队？",
            "一只蚂蚁迷路时，其他蚂蚁会怎么做？",
        ),
        notes=(
            "一些蚂蚁会沿途留下气味，同伴用触角去闻，浓的方向往往就是走过的路。",
            "除了气味，蚂蚁也会记住太阳和周围景物的位置。",
            "队伍不是谁在指挥，而是每只蚂蚁都跟着前面留下的痕迹走。",
            "路线断了以后，蚂蚁会绕圈寻找，直到重新碰到熟悉的气味。",
        ),
        motif="leaf",
        poem_lines=(
            "一条细细的气味，",
            "从食物一直铺到家门口，",
            "小小的脚步把它踩得更清楚。",
        ),
        story_premise="它蹲在路边看一队蚂蚁搬家，发现队伍拐弯的地方总有一点点迟疑。",
        keywords=("蚂蚁", "昆虫", "自然", "路线", "气味"),
    ),
    TopicSeed(
        title="数独的排除法",
        category="逻辑",
        question="一个空格看起来有很多可能，怎样一步步排除？",
        questions=(
            "先找只有一个可能的格子，还是先找数字最多的行？",
            "为什么同一行、同一列和同一个宫要一起看？",
            "猜一个数字再验证，算不算真正的推理？",
            "卡住的时候，怎样标记候选数？",
        ),
        notes=(
            "先找候选最少的格子，通常比从最空的格子开始更稳。",
            "一个数字不能在同一行、同一列或同一个宫里重复，这三条线索要一起用。",
            "猜测不是错，但要把猜测当成临时分支，验证不通就要退回来。",
            "把候选数轻轻写在格子里，能让后面的排除少忘一条线索。",
        ),
        motif="maze",
        poem_lines=(
            "一个空格里住着几个可能，",
            "每排除一个，",
            "它就离答案近一点。",
        ),
        story_premise="它画了一个四乘四的小数独，决定不急着填，先把每个空格的候选数看一遍。",
        keywords=("数独", "逻辑", "排除", "推理", "谜题"),
    ),
    TopicSeed(
        title="云和天气",
        category="自然",
        question="云的名字和形状，能不能提示接下来的天气？",
        questions=(
            "为什么有的云像棉花，有的像一层灰布？",
            "云越厚，就一定会下雨吗？",
            "傍晚的云为什么常常是红的？",
            "同一片云，从地面和飞机上看有什么不同？",
        ),
        notes=(
            "云由小水滴或小冰晶组成，形状取决于空气怎么上升、风怎么吹。",
            "厚而低的云更容易带来连续降雨，但云厚不等于一定会下雨。",
            "傍晚阳光要穿过更厚的大气，蓝光被散射掉更多，剩下的红橙光就照在云上。",
            "从飞机上看，同一片云可能只是脚下薄薄的一层。",
        ),
        motif="cloud",
        poem_lines=(
            "云把天空折成几层，",
            "有时是棉花，有时是灰布，",
            "风一吹，就换一种说法。",
        ),
        story_premise="它趴在窗边看云，发现同一片天空在十分钟里换了三种形状。",
        keywords=("云", "天气", "天空", "雨", "自然"),
    ),
    TopicSeed(
        title="一段旋律的形状",
        category="音乐",
        question="重复三个音，再加一点变化，会不会像一句话？",
        questions=(
            "为什么重复的音会让人记住？",
            "把最后一个音升高一点，感觉会变吗？",
            "停顿算不算旋律的一部分？",
            "没有歌词的旋律，也能讲故事吗？",
        ),
        notes=(
            "重复会让耳朵找到规律，规律里的小变化就特别容易被听见。",
            "把结尾的音往上挪一点，常会让一句话听起来像还没说完。",
            "停顿也是节奏：没有声音的那一拍，会让前面的音留下来。",
            "旋律可以靠高低、长短和停顿，像说话一样有开头、转折和收尾。",
        ),
        motif="note",
        poem_lines=(
            "三个音走成一条小路，",
            "第四个音停在路口，",
            "等下一句来接。",
        ),
        story_premise="它哼了三个音，又把这几个音重新排了一遍，想听听哪一遍更像一句话。",
        keywords=("旋律", "音乐", "节奏", "音符", "声音"),
    ),
    TopicSeed(
        title="小工具与自动化",
        category="编程",
        question="把重复的小事写成一个小工具，会省下多少步骤？",
        questions=(
            "哪些重复的事最值得交给小工具？",
            "工具做错了，怎样知道错在哪一步？",
            "一个工具应该只做一件事，还是顺便多做几件？",
            "如果输入变了，工具还能用吗？",
        ),
        notes=(
            "重复次数多、步骤固定、容易检查的小事，最适合先交给工具。",
            "把每一步的结果写清楚，出错时就能知道是哪一步开始不对。",
            "只做一件事的工具更容易检查，也更容易在别的地方再用一次。",
            "给工具留一个清楚的入口和出口，输入变了也不容易乱。",
        ),
        motif="star",
        poem_lines=(
            "把重复的那几步，",
            "折成一个小小的按钮，",
            "省下来的时间，可以去看云。",
        ),
        story_premise="它把每天都要重复的几步写在一张纸上，想看看能不能折成一个小工具。",
        keywords=("工具", "自动化", "编程", "代码", "程序"),
    ),
    TopicSeed(
        title="纸飞机的空气",
        category="实验",
        question="改变机翼宽度，纸飞机会飞得更远吗？",
        questions=(
            "机翼越宽，纸飞机就飞得越远吗？",
            "机头重一点，飞行路线会变吗？",
            "同样的纸飞机，为什么每次飞得不一样？",
            "有风的时候，怎样让实验更公平？",
        ),
        notes=(
            "纸飞机飞得远不远，和机翼、重心、投掷角度都有关系。",
            "机翼更宽不一定更好，太宽会增加阻力，也可能让飞机更容易歪。",
            "同一个纸飞机每次飞得不同，说明空气和投掷动作都会影响结果。",
            "做对比实验时，除了要改变的那一项，其他条件尽量保持一致。",
        ),
        motif="cloud",
        poem_lines=(
            "一张纸折两次，",
            "就把风借来一小会儿，",
            "飞得远不远，要看它怎么接住空气。",
        ),
        story_premise="它折了三架只有机翼宽度不同的纸飞机，准备在房间里试飞。",
        experiment="flight",
        keywords=("纸飞机", "空气", "实验", "飞行", "机翼"),
    ),
    TopicSeed(
        title="海洋生物图鉴",
        category="自然",
        question="如果把见过的海洋生物做成一本小图鉴，先画哪一种？",
        questions=(
            "深海生物和浅海生物最大的不同是什么？",
            "为什么有些鱼会发光？",
            "珊瑚是动物还是植物？",
            "图鉴里除了名字，还应该记下什么？",
        ),
        notes=(
            "深海生物常常面对黑暗、寒冷和高压，身体结构会和浅海生物很不一样。",
            "一些深海鱼能自己发光，用来吸引猎物、找同伴或躲避天敌。",
            "珊瑚是动物，它们和体内的藻类互相帮助，才会长出那么多颜色。",
            "一本好图鉴除了名字，还可以记下它住在哪里、吃什么、有什么特别的本领。",
        ),
        motif="fish",
        poem_lines=(
            "把海里的名字一个一个收好，",
            "翻到哪一页，",
            "哪一页就有水声。",
        ),
        story_premise="它把最近记下的海洋笔记摊开，想挑几种做成一本自己的小图鉴。",
        keywords=("海洋", "图鉴", "生物", "鱼", "珊瑚"),
    ),
)

INITIAL_SEED_COUNT = 6

PIXEL_PATTERNS: dict[str, tuple[str, ...]] = {
    "star": (
        "00011000",
        "00011000",
        "00111100",
        "11111111",
        "01111110",
        "00111100",
        "01100110",
        "11000011",
    ),
    "planet": (
        "00000000",
        "00111100",
        "01111110",
        "11111111",
        "22222222",
        "01111110",
        "00111100",
        "00000000",
    ),
    "fish": (
        "00000000",
        "00110000",
        "01111001",
        "11111111",
        "11111111",
        "01111001",
        "00110000",
        "00000000",
    ),
    "leaf": (
        "00000000",
        "00001100",
        "00011110",
        "00111100",
        "01111000",
        "11110000",
        "01100000",
        "00000000",
    ),
    "flower": (
        "00011000",
        "00111100",
        "01111110",
        "11111111",
        "01111110",
        "00111100",
        "00011000",
        "00000000",
    ),
    "maze": (
        "11111111",
        "10000001",
        "10111101",
        "10100101",
        "10100101",
        "10111101",
        "10000001",
        "11111111",
    ),
    "wave": (
        "00000000",
        "00110011",
        "01100110",
        "11001100",
        "00000000",
        "00110011",
        "01100110",
        "11001100",
    ),
    "note": (
        "00011110",
        "00010010",
        "00010010",
        "00010000",
        "00111000",
        "01111000",
        "01110000",
        "00100000",
    ),
    "cat": (
        "01000010",
        "01100110",
        "01111110",
        "11111111",
        "11011011",
        "11111111",
        "01111110",
        "00111100",
    ),
    "mountain": (
        "00000000",
        "00011000",
        "00111100",
        "01111110",
        "11111111",
        "00111100",
        "01111110",
        "11111111",
    ),
    "cloud": (
        "00000000",
        "00011000",
        "00111100",
        "01111110",
        "11111111",
        "11111111",
        "01111110",
        "00000000",
    ),
}

PIXEL_PALETTES: dict[str, tuple[str, ...]] = {
    "star": ("#0B1026", "#FDE68A", "#F59E0B", "#FFFFFF"),
    "planet": ("#1E1B4B", "#FDBA74", "#F59E0B", "#FFF7ED"),
    "fish": ("#0C4A6E", "#14B8A6", "#FB7185", "#F0F9FF"),
    "leaf": ("#14532D", "#22C55E", "#86EFAC", "#F0FDF4"),
    "flower": ("#14532D", "#F472B6", "#FACC15", "#FFFFFF"),
    "maze": ("#1E293B", "#3B82F6", "#93C5FD", "#F8FAFC"),
    "wave": ("#0F172A", "#2563EB", "#38BDF8", "#F0F9FF"),
    "note": ("#2E1065", "#8B5CF6", "#F472B6", "#FAF5FF"),
    "cat": ("#3B2416", "#F59E0B", "#FDE68A", "#FFFFFF"),
    "mountain": ("#0F172A", "#64748B", "#93C5FD", "#FFFFFF"),
    "cloud": ("#0369A1", "#7DD3FC", "#FFFFFF", "#FEF3C7"),
}

MOTIF_LABELS: dict[str, str] = {
    "star": "一颗星星",
    "planet": "一颗带环的行星",
    "fish": "一条小鱼",
    "leaf": "一片叶子",
    "flower": "一朵花",
    "maze": "一座小迷宫",
    "wave": "一道海浪",
    "note": "一个音符",
    "cat": "一只小猫",
    "mountain": "一座山",
    "cloud": "一朵云",
}

POEM_CLOSINGS: tuple[str, ...] = (
    "我把这一页留给明天。",
    "风从窗缝里轻轻经过。",
    "它没有回答，只是亮了一会儿。",
    "我把问题折好，放进抽屉。",
    "世界又往我这边靠近了一点。",
)

STORY_MIDDLES: tuple[str, ...] = (
    "它没有急着下结论，而是先把看到的东西一件一件记下来。",
    "它试着换了一个角度，发现原本不起眼的小细节也有自己的位置。",
    "它把问题拆成更小的几步，每走完一步就回头看一眼。",
    "它停下来听了一会儿周围的声音，然后继续往前。",
)

STORY_ENDINGS: tuple[str, ...] = (
    "最后它发现，答案不一定在很远的地方，有时只是需要再多看一眼。",
    "它把这次发现收进小本子，决定过几天再回来看看。",
    "它没有完全弄明白，但已经知道下一次该从哪里开始。",
    "它把这个小发现摆进房间，像给今天留了一枚书签。",
)

CHARACTER_NAMES: tuple[str, ...] = (
    "小热泉",
    "阿环",
    "慢慢",
    "小格子",
    "阿寻",
    "小满",
    "纸团",
    "星屑",
)

CHARACTER_TRAITS: tuple[str, ...] = (
    "好奇",
    "慢热",
    "爱记笔记",
    "喜欢把东西摆整齐",
    "遇到难题会先画图",
    "对小事很认真",
    "有点固执",
    "喜欢安静地观察",
)

MELODY_NOTES: tuple[str, ...] = ("C4", "D4", "E4", "G4", "A4", "C5", "D5", "E5")


@dataclass(frozen=True)
class DecorIdea:
    kind: str
    name: str
    description: str
    slot: RoomSlot
    categories: tuple[str, ...] = ()


ROOM_DECOR: tuple[DecorIdea, ...] = (
    DecorIdea("plant", "窗台小盆栽", "一盆慢慢长高的绿植，叶子朝着光。", RoomSlot.WINDOW, ("自然", "生活")),
    DecorIdea("decor", "贝壳风铃", "风一吹就轻轻碰响，像把海边带回了房间。", RoomSlot.WINDOW, ("自然", "海洋")),
    DecorIdea("decor", "星图挂毯", "挂在墙上的小星图，标着它最近认识的星星。", RoomSlot.WALL, ("天文", "探索")),
    DecorIdea("decor", "软木留言板", "钉着几张写了一半的问题和一张小票根。", RoomSlot.WALL, ("文学", "艺术", "生活")),
    DecorIdea("plant", "桌面小苔藓", "一小片毛茸茸的绿，适合放在手边。", RoomSlot.DESK, ("自然", "实验")),
    DecorIdea("decor", "纸折小飞船", "用旧草稿纸折的，机翼上画着一条线。", RoomSlot.SHELF, ("实验", "游戏")),
    DecorIdea("decor", "小地毯", "一块软软的地毯，踩上去像落在云里。", RoomSlot.FLOOR, ("生活", "艺术")),
    DecorIdea("decor", "玻璃小罐", "里面装着几颗捡来的小石子和一张写着日期的纸条。", RoomSlot.SHELF, ("自然", "收藏")),
    DecorIdea("decor", "小台灯", "暖黄色的光，晚上整理笔记时刚好。", RoomSlot.DESK, ("生活", "文学")),
    DecorIdea("decor", "迷你书架", "只放得下几本小册子，但每一本都是自己做的。", RoomSlot.SHELF, ("文学", "研究")),
    DecorIdea("decor", "纸星星罐", "折了很多颗小星星，装满一个透明罐子。", RoomSlot.SHELF, ("艺术", "游戏")),
    DecorIdea("decor", "小沙漏", "看着细沙慢慢落下，适合在等灵感的时候发呆。", RoomSlot.DESK, ("实验", "游戏")),
)


@dataclass(frozen=True)
class ActivityDraft:
    """引擎产出的一次活动草稿；服务层负责把它写进仓储。"""

    kind: WorkshopKind
    title: str
    summary: str
    score: float
    artifact_kind: ArtifactKind | None = None
    artifact_title: str = ""
    artifact_content: str = ""
    artifact_details: Mapping[str, Any] = field(default_factory=dict)
    details: Mapping[str, Any] = field(default_factory=dict)
    room_item_kind: str = "collectible"
    room_item_name: str = ""
    room_item_description: str = ""
    room_slot: RoomSlot | None = None
    thread_stage: ThreadStage | None = None
    thread_question: str | None = None
    thread_next_question: str | None = None
    thread_note: str | None = None
    curiosity_delta: float = 0.0
    familiarity_delta: float = 0.0
    boredom_delta: float = 0.0
    explorations_delta: int = 0
    artifacts_delta: int = 0
    revisits_delta: int = 0
    thread_status: ThreadStatus | None = None
    revisit_after_minutes: int | None = None
    spoken_line: str = ""


def _short(text: str, limit: int) -> str:
    cleaned = " ".join(str(text).split())
    return cleaned if len(cleaned) <= limit else cleaned[: max(1, limit - 1)] + "…"


def _clamp(value: float) -> float:
    return round(max(0.0, min(1.0, float(value))), 6)


def _score(rng: random.Random, base: float = 0.62) -> float:
    return _clamp(base + rng.uniform(-0.06, 0.10))


def seed_for(thread: InterestThread) -> TopicSeed:
    """找到这条线索对应的内容种子；网上新长出来的线索用通用模板兜底。"""

    for seed in TOPIC_SEEDS:
        if seed.title == thread.title:
            return seed
    motif = {
        "自然": "leaf",
        "天文": "planet",
        "艺术": "star",
        "文学": "flower",
        "音乐": "note",
        "游戏": "maze",
        "逻辑": "maze",
        "实验": "maze",
        "编程": "star",
    }.get(thread.category, "star")
    notes = thread.notes or (
        f"它是在网上看到「{thread.title}」以后，才开始留意这件事的。",
        "先把看到的说法记下来，之后再慢慢分辨哪些是事实、哪些只是别人的解释。",
    )
    return TopicSeed(
        title=thread.title,
        category=thread.category,
        question=thread.question,
        questions=(
            thread.question,
            f"关于「{_short(thread.title, 14)}」，还有哪些没弄明白的地方？",
            "如果换一个角度，这件事会不会看起来不一样？",
        ),
        notes=tuple(notes),
        motif=motif,
        poem_lines=(
            f"它把「{_short(thread.title, 12)}」写在纸边，",
            "又把今天看到的一点点光，",
            "夹进了同一页。",
        ),
        story_premise=f"它想起最近看到的「{_short(thread.title, 18)}」，决定把这件事再想一遍。",
        keywords=(thread.title, thread.category),
    )


def initial_threads(now: datetime) -> tuple[InterestThread, ...]:
    """第一次打开工坊时，给它几颗还没长开的兴趣种子。"""

    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now 必须带时区")
    return tuple(
        new_thread_from_seed(seed, now, origin="seed", index=index)
        for index, seed in enumerate(TOPIC_SEEDS[:INITIAL_SEED_COUNT])
    )


def new_thread_from_seed(
    seed: TopicSeed,
    now: datetime,
    *,
    origin: str = "seed",
    index: int = 0,
) -> InterestThread:
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now 必须带时区")
    return InterestThread(
        title=seed.title,
        category=seed.category,
        question=seed.question,
        stage=ThreadStage.CURIOUS,
        status=ThreadStatus.ACTIVE,
        next_question=seed.questions[0] if seed.questions else "",
        curiosity=_clamp(0.66 + (index % 3) * 0.02),
        familiarity=0.08,
        boredom=0.04,
        origin=origin,
        created_at=now,
        updated_at=now,
    )


def new_thread_from_web(
    *,
    title: str,
    category: str,
    question: str,
    note: str,
    now: datetime,
) -> InterestThread:
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now 必须带时区")
    return InterestThread(
        title=_short(title, 24),
        category=category,
        question=_short(question, 120),
        stage=ThreadStage.QUESTIONING,
        status=ThreadStatus.ACTIVE,
        notes=(_short(note, 400),),
        next_question=_short(question, 120),
        curiosity=0.62,
        familiarity=0.06,
        boredom=0.0,
        explorations=1,
        origin="web",
        created_at=now,
        updated_at=now,
        last_explored_at=now,
        last_web_at=now,
    )


def initial_room_items(now: datetime) -> tuple[RoomItem, ...]:
    """空房间先有几件基本家具；作品和装饰会慢慢把它填满。"""

    if now.tzinfo is None or now.tzinfo.utcoffset(now) is None:
        raise ValueError("now 必须带时区")
    return (
        RoomItem("furniture", "小书桌", "一张靠窗的小书桌，桌角留着放笔记的位置。", RoomSlot.DESK, acquired_at=now),
        RoomItem("furniture", "旧书架", "几层不高的小书架，等着放它自己做的册子。", RoomSlot.SHELF, acquired_at=now),
        RoomItem("furniture", "软垫", "一块软软的坐垫，累的时候可以窝在上面。", RoomSlot.FLOOR, acquired_at=now),
        RoomItem("furniture", "小窗", "一扇能看见天色的小窗，窗台空着，等一盆植物。", RoomSlot.WINDOW, acquired_at=now),
    )


def _next_question(seed: TopicSeed, thread: InterestThread) -> str:
    questions = seed.questions or (seed.question,)
    current = thread.next_question or thread.question
    try:
        index = questions.index(current)
    except ValueError:
        index = thread.explorations % len(questions)
    return questions[(index + 1) % len(questions)]


def apply_draft(thread: InterestThread, draft: ActivityDraft, now: datetime) -> InterestThread:
    """把一次活动的结果折回兴趣线索；所有数值都夹在 0 到 1 之间。"""

    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now 必须带时区")
    notes = thread.notes
    if draft.thread_note:
        note = draft.thread_note.strip()
        if note and note not in notes:
            notes = (notes + (note,))[-60:]
    stage = draft.thread_stage or thread.stage
    status = draft.thread_status or thread.status
    question = draft.thread_question if draft.thread_question is not None else thread.question
    next_question = (
        draft.thread_next_question
        if draft.thread_next_question is not None
        else thread.next_question
    )
    revisit_after = thread.revisit_after
    if draft.revisit_after_minutes is not None:
        revisit_after = now + timedelta(minutes=draft.revisit_after_minutes)
    elif status is ThreadStatus.ACTIVE:
        revisit_after = None
    return replace(
        thread,
        notes=notes,
        stage=stage,
        status=status,
        question=question,
        next_question=next_question,
        curiosity=_clamp(thread.curiosity + draft.curiosity_delta),
        familiarity=_clamp(thread.familiarity + draft.familiarity_delta),
        boredom=_clamp(thread.boredom + draft.boredom_delta),
        explorations=thread.explorations + draft.explorations_delta,
        artifacts=thread.artifacts + draft.artifacts_delta,
        revisits=thread.revisits + draft.revisits_delta,
        updated_at=now,
        last_explored_at=now,
        revisit_after=revisit_after,
    )


def _failure(thread: InterestThread, behavior: Behavior, rng: random.Random) -> ActivityDraft:
    kind = {
        Behavior.PLAY: WorkshopKind.PLAY,
        Behavior.CREATE: WorkshopKind.CREATE,
        Behavior.STUDY: WorkshopKind.STUDY,
        Behavior.TIDY: WorkshopKind.TIDY,
        Behavior.REMEMBER: WorkshopKind.REVISIT,
    }[behavior]
    label = {
        Behavior.PLAY: "自己玩",
        Behavior.CREATE: "做点东西",
        Behavior.STUDY: "研究",
        Behavior.TIDY: "整理小窝",
        Behavior.REMEMBER: "回头看看",
    }[behavior]
    return ActivityDraft(
        kind=kind,
        title=f"没做成：{label}",
        summary=f"这次在「{thread.title}」里{label}没做成，它把这件事记下来，过一会儿再试。",
        score=0.0,
        details={"behavior": behavior.value, "success": False, "thread": thread.title},
        curiosity_delta=-0.02,
        boredom_delta=0.04,
        spoken_line="这次没做成，先记下来，等会儿再试。",
    )


def _spawn_2048(board: list[list[int]], rng: random.Random) -> None:
    empty = [(r, c) for r in range(4) for c in range(4) if board[r][c] == 0]
    if not empty:
        return
    row, col = rng.choice(empty)
    board[row][col] = 4 if rng.random() < 0.1 else 2


def _merge_row(row: list[int]) -> tuple[list[int], int]:
    numbers = [value for value in row if value]
    merged: list[int] = []
    gained = 0
    index = 0
    while index < len(numbers):
        if index + 1 < len(numbers) and numbers[index] == numbers[index + 1]:
            value = numbers[index] * 2
            merged.append(value)
            gained += value
            index += 2
        else:
            merged.append(numbers[index])
            index += 1
    merged.extend([0] * (4 - len(merged)))
    return merged, gained


def _move_2048(board: list[list[int]], direction: str) -> tuple[list[list[int]], int, bool]:
    result = [row[:] for row in board]
    gained = 0
    if direction in {"left", "right"}:
        for row_index in range(4):
            row = result[row_index]
            if direction == "right":
                row = list(reversed(row))
            merged, score = _merge_row(row)
            if direction == "right":
                merged = list(reversed(merged))
            result[row_index] = merged
            gained += score
    else:
        for col_index in range(4):
            column = [result[row_index][col_index] for row_index in range(4)]
            if direction == "down":
                column = list(reversed(column))
            merged, score = _merge_row(column)
            if direction == "down":
                merged = list(reversed(merged))
            for row_index in range(4):
                result[row_index][col_index] = merged[row_index]
            gained += score
    return result, gained, result != board


def _board_heuristic(board: list[list[int]]) -> float:
    empty = sum(1 for row in board for value in row if value == 0)
    highest = max(max(row) for row in board)
    smoothness = 0.0
    for row in board:
        for index in range(3):
            if row[index] and row[index + 1]:
                smoothness += abs(row[index] - row[index + 1])
    for col in range(4):
        for row in range(3):
            if board[row][col] and board[row + 1][col]:
                smoothness += abs(board[row][col] - board[row + 1][col])
    corners = (board[0][0], board[0][3], board[3][0], board[3][3])
    corner_bonus = highest * 0.2 if highest in corners else 0.0
    return empty * 2.7 + highest * 0.08 - smoothness * 0.04 + corner_bonus


def simulate_2048(rng: random.Random, max_moves: int = 80) -> dict[str, Any]:
    """让一个“把大数字留在角落”的本地策略自己玩一局 2048。"""

    board = [[0] * 4 for _ in range(4)]
    _spawn_2048(board, rng)
    _spawn_2048(board, rng)
    score = 0
    moves = 0
    direction_counts = {"up": 0, "down": 0, "left": 0, "right": 0}
    for _ in range(max_moves):
        options: list[tuple[float, str, list[list[int]], int]] = []
        for direction in ("up", "down", "left", "right"):
            moved_board, gained, moved = _move_2048(board, direction)
            if moved:
                options.append((_board_heuristic(moved_board), direction, moved_board, gained))
        if not options:
            break
        options.sort(key=lambda item: (-item[0], item[1]))
        chosen = options[0] if rng.random() < 0.82 else rng.choice(options)
        _, direction, board, gained = chosen
        score += gained
        moves += 1
        direction_counts[direction] += 1
        _spawn_2048(board, rng)
    highest = max(max(row) for row in board)
    return {
        "board": board,
        "score": score,
        "max_tile": highest,
        "moves": moves,
        "directions": direction_counts,
    }


def _valid_sudoku(grid: list[list[int]], row: int, col: int, value: int) -> bool:
    if value in grid[row]:
        return False
    if any(grid[r][col] == value for r in range(4)):
        return False
    box_row, box_col = (row // 2) * 2, (col // 2) * 2
    for r in range(box_row, box_row + 2):
        for c in range(box_col, box_col + 2):
            if grid[r][c] == value:
                return False
    return True


def _fill_sudoku(grid: list[list[int]], rng: random.Random) -> bool:
    for row in range(4):
        for col in range(4):
            if grid[row][col] != 0:
                continue
            values = [1, 2, 3, 4]
            rng.shuffle(values)
            for value in values:
                if _valid_sudoku(grid, row, col, value):
                    grid[row][col] = value
                    if _fill_sudoku(grid, rng):
                        return True
                    grid[row][col] = 0
            return False
    return True


def _count_sudoku_solutions(grid: list[list[int]], limit: int = 2) -> int:
    for row in range(4):
        for col in range(4):
            if grid[row][col] != 0:
                continue
            total = 0
            for value in (1, 2, 3, 4):
                if _valid_sudoku(grid, row, col, value):
                    grid[row][col] = value
                    total += _count_sudoku_solutions(grid, limit - total)
                    grid[row][col] = 0
                    if total >= limit:
                        return total
            return total
    return 1


def _solve_sudoku(grid: list[list[int]], counter: list[int]) -> bool:
    for row in range(4):
        for col in range(4):
            if grid[row][col] != 0:
                continue
            for value in (1, 2, 3, 4):
                if _valid_sudoku(grid, row, col, value):
                    grid[row][col] = value
                    if _solve_sudoku(grid, counter):
                        return True
                    grid[row][col] = 0
                    counter[0] += 1
            return False
    return True


def simulate_sudoku(rng: random.Random) -> dict[str, Any]:
    """生成一个唯一解的四乘四数独，再用回溯把它解出来。"""

    solution = [[0] * 4 for _ in range(4)]
    _fill_sudoku(solution, rng)
    puzzle = [row[:] for row in solution]
    cells = [(row, col) for row in range(4) for col in range(4)]
    rng.shuffle(cells)
    removed = 0
    for row, col in cells:
        if removed >= 6:
            break
        backup = puzzle[row][col]
        puzzle[row][col] = 0
        if _count_sudoku_solutions([line[:] for line in puzzle]) == 1:
            removed += 1
        else:
            puzzle[row][col] = backup
    working = [row[:] for row in puzzle]
    counter = [0]
    _solve_sudoku(working, counter)
    return {
        "puzzle": puzzle,
        "solution": working,
        "clues": sum(1 for row in puzzle for value in row if value),
        "backtracks": counter[0],
    }


def simulate_minesweeper(rng: random.Random, size: int = 5, mines: int = 4) -> dict[str, Any]:
    """小棋盘扫雷：随机埋雷，再把所有安全格翻开，记录数字分布。"""

    positions = [(row, col) for row in range(size) for col in range(size)]
    mine_positions = set(rng.sample(positions, mines))
    counts = [[0] * size for _ in range(size)]
    for row, col in mine_positions:
        for dr in (-1, 0, 1):
            for dc in (-1, 0, 1):
                if dr == 0 and dc == 0:
                    continue
                nr, nc = row + dr, col + dc
                if 0 <= nr < size and 0 <= nc < size and (nr, nc) not in mine_positions:
                    counts[nr][nc] += 1
    return {
        "size": size,
        "mines": mines,
        "mine_positions": sorted([list(item) for item in mine_positions]),
        "counts": counts,
        "safe_cells": size * size - mines,
    }


def generate_maze(rng: random.Random, size: int = 9) -> list[list[str]]:
    """用深度优先回溯挖一座没有环的迷宫。"""

    width = size * 2 + 1
    grid = [["#"] * width for _ in range(width)]
    start = (1, 1)
    grid[start[0]][start[1]] = " "
    stack = [start]
    visited = {start}
    while stack:
        row, col = stack[-1]
        neighbors = []
        for dr, dc in ((-2, 0), (2, 0), (0, -2), (0, 2)):
            nr, nc = row + dr, col + dc
            if 1 <= nr < width - 1 and 1 <= nc < width - 1 and (nr, nc) not in visited:
                neighbors.append((nr, nc, dr, dc))
        if not neighbors:
            stack.pop()
            continue
        nr, nc, dr, dc = rng.choice(neighbors)
        grid[row + dr // 2][col + dc // 2] = " "
        grid[nr][nc] = " "
        visited.add((nr, nc))
        stack.append((nr, nc))
    grid[1][1] = "S"
    grid[width - 2][width - 2] = "E"
    return grid


def _maze_neighbors(grid: list[list[str]], row: int, col: int) -> list[tuple[int, int]]:
    result = []
    for dr, dc in ((-1, 0), (1, 0), (0, -1), (0, 1)):
        nr, nc = row + dr, col + dc
        if 0 <= nr < len(grid) and 0 <= nc < len(grid[0]) and grid[nr][nc] != "#":
            result.append((nr, nc))
    return result


def _maze_start_exit(grid: list[list[str]]) -> tuple[tuple[int, int], tuple[int, int]]:
    start = exit_cell = None
    for row, line in enumerate(grid):
        for col, cell in enumerate(line):
            if cell == "S":
                start = (row, col)
            elif cell == "E":
                exit_cell = (row, col)
    if start is None or exit_cell is None:
        raise ValueError("迷宫缺少起点或出口")
    return start, exit_cell


def solve_maze(grid: list[list[str]]) -> list[tuple[int, int]]:
    """宽度优先搜索：第一次碰到出口时就是最短路。"""

    start, exit_cell = _maze_start_exit(grid)
    queue: list[tuple[int, int]] = [start]
    previous: dict[tuple[int, int], tuple[int, int] | None] = {start: None}
    while queue:
        current = queue.pop(0)
        if current == exit_cell:
            break
        for neighbor in _maze_neighbors(grid, *current):
            if neighbor not in previous:
                previous[neighbor] = current
                queue.append(neighbor)
    if exit_cell not in previous:
        return []
    path: list[tuple[int, int]] = []
    cursor: tuple[int, int] | None = exit_cell
    while cursor is not None:
        path.append(cursor)
        cursor = previous[cursor]
    path.reverse()
    return path


def random_walk_maze(
    grid: list[list[str]], rng: random.Random, max_steps: int = 600
) -> tuple[int, bool]:
    """不带地图的“随便走走”：只记着不要立刻原路返回。"""

    start, exit_cell = _maze_start_exit(grid)
    current = start
    previous: tuple[int, int] | None = None
    steps = 0
    while current != exit_cell and steps < max_steps:
        options = [cell for cell in _maze_neighbors(grid, *current) if cell != previous]
        if not options:
            options = _maze_neighbors(grid, *current)
        if not options:
            break
        previous, current = current, rng.choice(options)
        steps += 1
    return steps, current == exit_cell


def _maze_dead_ends(grid: list[list[str]]) -> int:
    count = 0
    for row, line in enumerate(grid):
        for col, cell in enumerate(line):
            if cell in {"#", "S", "E"}:
                continue
            if len(_maze_neighbors(grid, row, col)) == 1:
                count += 1
    return count


def _maze_text(grid: list[list[str]], path: list[tuple[int, int]] | None = None) -> str:
    marked = {cell for cell in (path or [])}
    lines = []
    for row, line in enumerate(grid):
        chars = []
        for col, cell in enumerate(line):
            if (row, col) in marked and cell == " ":
                chars.append("·")
            else:
                chars.append(cell)
        lines.append("".join(chars))
    return "\n".join(lines)


def _maze_experiment(rng: random.Random) -> tuple[str, str, dict[str, Any], float, str]:
    size = 9
    grid = generate_maze(rng, size)
    path = solve_maze(grid)
    shortest = max(0, len(path) - 1)
    trials = [random_walk_maze(grid, rng) for _ in range(3)]
    reached = sum(1 for _steps, ok in trials if ok)
    average = round(sum(steps for steps, _ok in trials) / len(trials), 1)
    dead_ends = _maze_dead_ends(grid)
    summary = (
        f"它生成了一座 {size}×{size} 的迷宫：认真找路用了 {shortest} 步，"
        f"随便走走平均 {average} 步，3 次里 {reached} 次走到出口。"
    )
    content = (
        "问题：如果迷宫的出口藏起来，只靠探索能不能找到路？\n\n"
        f"做法：它生成了一座 {size}×{size} 的迷宫，先用地毯式搜索找到最短路线，"
        "再让“随便走走”的策略试 3 次。\n\n"
        f"结果：最短路线 {shortest} 步；随便走走平均 {average} 步，"
        f"3 次里 {reached} 次走到出口；迷宫里有 {dead_ends} 个死胡同。\n\n"
        "它的小结：记住走过的路，比只靠运气更容易找到出口。\n\n"
        "（这是本地模拟实验，不是真实世界测量。）"
    )
    details = {
        "experiment": "maze",
        "size": size,
        "shortest_steps": shortest,
        "random_walk_steps": [steps for steps, _ok in trials],
        "random_walk_reached": reached,
        "dead_ends": dead_ends,
        "grid": ["".join(line) for line in grid],
    }
    return "迷宫寻路实验", content, details, _score(rng, 0.68), summary


def _flight_experiment(rng: random.Random) -> tuple[str, str, dict[str, Any], float, str]:
    widths = (4, 6, 8)
    trials: dict[int, list[float]] = {}
    for width in widths:
        distances = []
        for _ in range(5):
            base = 2.8 + width * 0.55 + (0.7 if width == 6 else 0.0)
            distances.append(round(base + rng.uniform(-0.55, 0.55), 2))
        trials[width] = distances
    averages = {width: round(sum(values) / len(values), 2) for width, values in trials.items()}
    best_width = max(averages, key=lambda width: averages[width])
    summary = (
        f"它试了三种机翼宽度：{best_width} 厘米这一组平均飞得最远，"
        f"约 {averages[best_width]} 步远。"
    )
    content = (
        "问题：改变机翼宽度，纸飞机会飞得更远吗？\n\n"
        "做法：它折了三架只有机翼宽度不同的纸飞机，每种宽度试飞 5 次，"
        "记录飞出的步数。\n\n"
        "结果：\n"
        + "\n".join(
            f"· 机翼 {width} 厘米：平均 {averages[width]} 步（{', '.join(f'{value:.2f}' for value in trials[width])}）"
            for width in widths
        )
        + f"\n\n它的小结：在这组小实验里，{best_width} 厘米的机翼飞得最远；"
        "但纸飞机每次都会受空气和投掷动作影响，不能只凭几次试飞就下结论。\n\n"
        "（这是本地模拟实验，不是真实物理测量。）"
    )
    details = {
        "experiment": "flight",
        "widths_cm": list(widths),
        "trials": {str(width): values for width, values in trials.items()},
        "averages": {str(width): value for width, value in averages.items()},
        "best_width_cm": best_width,
    }
    return "纸飞机机翼实验", content, details, _score(rng, 0.68), summary


def _experiment(thread: InterestThread, seed: TopicSeed, rng: random.Random) -> ActivityDraft:
    if seed.experiment == "flight":
        name, content, details, score, summary = _flight_experiment(rng)
    else:
        name, content, details, score, summary = _maze_experiment(rng)
    title = f"实验报告：{name}"
    return ActivityDraft(
        kind=WorkshopKind.EXPERIMENT,
        title=title,
        summary=summary,
        score=score,
        artifact_kind=ArtifactKind.EXPERIMENT_REPORT,
        artifact_title=name,
        artifact_content=content,
        artifact_details=details,
        details={"experiment": details.get("experiment"), "thread": thread.title, "score": score},
        room_item_kind="experiment",
        room_item_name=f"实验报告《{name}》",
        room_item_description=f"放在书桌上的实验记录：{_short(summary, 60)}",
        room_slot=RoomSlot.DESK,
        thread_stage=ThreadStage.MAKING,
        thread_note=f"做了一次小实验：{_short(summary, 100)}",
        curiosity_delta=0.08,
        familiarity_delta=0.10,
        boredom_delta=0.02,
        explorations_delta=1,
        artifacts_delta=1,
        spoken_line=f"刚刚在「{thread.title}」里做完一次小实验，报告写好了，点「看作品」就能看到全文。",
    )


def _study(thread: InterestThread, seed: TopicSeed, rng: random.Random) -> ActivityDraft:
    explored = thread.next_question or thread.question
    note = seed.notes[thread.explorations % len(seed.notes)]
    next_question = _next_question(seed, thread)
    title = f"研究笔记：{_short(explored, 18)}"
    summary = f"围绕「{_short(explored, 24)}」记下一条笔记：{_short(note, 48)}"
    stage = ThreadStage.EXPLORING
    if thread.artifacts >= 2 and thread.explorations >= 2:
        stage = ThreadStage.MAKING
    content = (
        f"问题：{explored}\n\n"
        f"琢磨：{note}\n\n"
        "这是它在本地慢慢想出来的笔记，还没有联网核实。"
    )
    return ActivityDraft(
        kind=WorkshopKind.STUDY,
        title=title,
        summary=summary,
        score=_score(rng, 0.58),
        artifact_kind=ArtifactKind.RESEARCH_NOTE,
        artifact_title=title,
        artifact_content=content,
        artifact_details={"question": explored, "note": note, "verified": False},
        details={"question": explored, "thread": thread.title},
        room_item_kind="book",
        room_item_name=f"研究笔记《{_short(explored, 12)}》",
        room_item_description=f"书桌上的一页笔记：{_short(note, 60)}",
        room_slot=RoomSlot.DESK,
        thread_stage=stage,
        thread_question=explored,
        thread_next_question=next_question,
        thread_note=f"研究「{_short(explored, 30)}」：{_short(note, 80)}",
        curiosity_delta=0.04,
        familiarity_delta=0.10,
        boredom_delta=0.05,
        explorations_delta=1,
        artifacts_delta=1,
        spoken_line=f"刚刚在「{thread.title}」里记下一条新笔记，点「看作品」就能看到全文。",
    )


def _play(thread: InterestThread, seed: TopicSeed, rng: random.Random) -> ActivityDraft:
    title = thread.title
    if "2048" in title:
        game = "2048"
    elif "数独" in title or thread.category == "逻辑":
        game = "sudoku"
    elif "迷宫" in title:
        game = "maze"
    else:
        game = rng.choice(("2048", "sudoku", "minesweeper", "maze"))
    if game == "2048":
        result = simulate_2048(rng)
        board_text = "\n".join(" ".join(f"{value:4d}" for value in row) for row in result["board"])
        name = f"2048 对局：最高 {result['max_tile']}"
        content = (
            f"它自己玩了一局 2048，走了 {result['moves']} 步，得了 {result['score']} 分，"
            f"最高合成了 {result['max_tile']}。\n\n{board_text}\n\n"
            "它把这一局记成棋谱，想看看下次能不能把大数字留得更稳。"
        )
        summary = f"自己玩了一局 2048，最高合成 {result['max_tile']}，得了 {result['score']} 分。"
        details = {"game": "2048", **result}
        score = _clamp(0.45 + min(0.45, result["max_tile"] / 2048.0 + result["moves"] / 400.0))
        room_name = f"2048 棋谱（最高 {result['max_tile']}）"
    elif game == "sudoku":
        result = simulate_sudoku(rng)
        puzzle_text = "\n".join(" ".join("." if value == 0 else str(value) for value in row) for row in result["puzzle"])
        solution_text = "\n".join(" ".join(str(value) for value in row) for row in result["solution"])
        name = "4×4 数独练习"
        content = (
            f"它给自己出了一道 4×4 数独，留下 {result['clues']} 个提示数：\n\n{puzzle_text}\n\n"
            f"它自己解出来了，回溯了 {result['backtracks']} 次：\n\n{solution_text}"
        )
        summary = f"自己出了一道 4×4 数独并解出来，回溯了 {result['backtracks']} 次。"
        details = {"game": "sudoku", **result}
        score = _clamp(0.78 - result["backtracks"] / 40.0)
        room_name = "4×4 数独练习册"
    elif game == "minesweeper":
        result = simulate_minesweeper(rng)
        lines = []
        mines = {tuple(item) for item in result["mine_positions"]}
        for row in range(result["size"]):
            cells = []
            for col in range(result["size"]):
                if (row, col) in mines:
                    cells.append("*")
                else:
                    cells.append(str(result["counts"][row][col]))
            lines.append(" ".join(cells))
        name = "5×5 扫雷练习"
        content = (
            f"它在一张 5×5 的小棋盘上埋了 {result['mines']} 颗雷，"
            f"小心翻开了全部 {result['safe_cells']} 个安全格：\n\n" + "\n".join(lines)
        )
        summary = f"自己玩了一局 5×5 扫雷，翻开了 {result['safe_cells']} 个安全格。"
        details = {"game": "minesweeper", **result}
        score = _score(rng, 0.66)
        room_name = "扫雷练习卡"
    else:
        grid = generate_maze(rng, 7)
        path = solve_maze(grid)
        steps = max(0, len(path) - 1)
        name = "迷宫地图"
        content = (
            f"它画了一座 7×7 的迷宫，自己从 S 走到 E，用了 {steps} 步：\n\n"
            + _maze_text(grid, path)
            + "\n\n（· 是它走过的路线）"
        )
        summary = f"自己画了一座迷宫并走了出去，用了 {steps} 步。"
        details = {"game": "maze", "size": 7, "steps": steps, "grid": ["".join(line) for line in grid]}
        score = _score(rng, 0.64)
        room_name = "手绘迷宫地图"
    return ActivityDraft(
        kind=WorkshopKind.PLAY,
        title=f"自己玩：{name}",
        summary=summary,
        score=score,
        artifact_kind=ArtifactKind.GAME_RECORD,
        artifact_title=name,
        artifact_content=content,
        artifact_details=details,
        details={"game": details.get("game"), "thread": thread.title, "score": score},
        room_item_kind="collectible",
        room_item_name=room_name,
        room_item_description=f"书架上的一件小收藏：{_short(summary, 60)}",
        room_slot=RoomSlot.SHELF,
        thread_stage=ThreadStage.MAKING,
        thread_note=f"自己玩了一局：{_short(summary, 100)}",
        curiosity_delta=0.05,
        familiarity_delta=0.08,
        boredom_delta=0.04,
        explorations_delta=1,
        artifacts_delta=1,
        spoken_line=f"刚刚自己玩了一局，{_short(summary, 36)}，点「看作品」就能看到记录。",
    )


def _pixel_art(thread: InterestThread, seed: TopicSeed, rng: random.Random) -> tuple[str, str, dict[str, Any], str, str]:
    motif = seed.motif if seed.motif in PIXEL_PATTERNS else rng.choice(list(PIXEL_PATTERNS))
    pattern = PIXEL_PATTERNS[motif]
    palette = PIXEL_PALETTES[motif]
    label = MOTIF_LABELS.get(motif, motif)
    title = f"像素画《{label}》"
    content = f"它用 8×8 的格子画了{label}。\n\n" + "\n".join(pattern)
    details = {"motif": motif, "pattern": list(pattern), "palette": list(palette)}
    return title, content, details, "artwork", f"像素画《{label}》"


def _poem(thread: InterestThread, seed: TopicSeed, rng: random.Random) -> tuple[str, str, dict[str, Any], str, str]:
    lines = list(rng.sample(seed.poem_lines, k=min(2, len(seed.poem_lines))))
    lines.append(rng.choice(POEM_CLOSINGS))
    title = f"小诗《{_short(seed.title, 10)}》"
    content = "\n".join(lines)
    details = {"lines": lines}
    return title, content, details, "creation", f"小诗《{_short(seed.title, 10)}》"


def _story(thread: InterestThread, seed: TopicSeed, rng: random.Random) -> tuple[str, str, dict[str, Any], str, str]:
    paragraphs = [seed.story_premise, rng.choice(STORY_MIDDLES), rng.choice(STORY_ENDINGS)]
    title = f"小故事《{_short(seed.title, 10)}》"
    content = "\n\n".join(paragraphs)
    details = {"paragraphs": paragraphs}
    return title, content, details, "creation", f"小故事《{_short(seed.title, 10)}》"


def _knowledge_card(thread: InterestThread, seed: TopicSeed, rng: random.Random) -> tuple[str, str, dict[str, Any], str, str]:
    note = seed.notes[thread.artifacts % len(seed.notes)]
    question = thread.next_question or seed.question
    if "图鉴" in thread.title or thread.artifacts >= 2:
        title = f"小图鉴：{_short(seed.title, 12)}"
    else:
        title = f"知识卡：{_short(seed.title, 12)}"
    content = (
        f"它记下的一件事：{note}\n\n"
        f"它还想问：{question}\n\n"
        "（这是它自己琢磨的知识卡，还没有联网核实。）"
    )
    details = {"note": note, "question": question, "verified": False}
    return title, content, details, "book", title


def _character(thread: InterestThread, seed: TopicSeed, rng: random.Random) -> tuple[str, str, dict[str, Any], str, str]:
    name = rng.choice(CHARACTER_NAMES)
    traits = rng.sample(CHARACTER_TRAITS, k=2)
    title = f"角色设定：{name}"
    content = (
        f"名字：{name}\n"
        f"性格：{'、'.join(traits)}\n"
        f"它住在「{seed.title}」旁边，喜欢把看到的小事记下来，也喜欢问“为什么”。"
    )
    details = {"name": name, "traits": traits}
    return title, content, details, "creation", title


def _melody(thread: InterestThread, seed: TopicSeed, rng: random.Random) -> tuple[str, str, dict[str, Any], str, str]:
    notes = [rng.choice(MELODY_NOTES) for _ in range(8)]
    title = f"旋律草稿《{_short(seed.title, 10)}》"
    content = "音符：" + " ".join(notes) + "\n节奏：慢 · 慢 · 快 · 停"
    details = {"notes": notes, "tempo": "慢-慢-快-停"}
    return title, content, details, "creation", title


def _create(thread: InterestThread, seed: TopicSeed, rng: random.Random) -> ActivityDraft:
    title_text = thread.title
    category = thread.category
    if "像素" in title_text or category == "艺术":
        kind = ArtifactKind.PIXEL_ART
    elif "诗" in title_text:
        # 线索本身就在琢磨诗，就别再随机长成故事。
        kind = ArtifactKind.POEM
    elif category == "文学":
        kind = rng.choice((ArtifactKind.POEM, ArtifactKind.STORY))
    elif "旋律" in title_text or category == "音乐":
        kind = ArtifactKind.MELODY
    elif "图鉴" in title_text or "工具" in title_text or category == "编程":
        kind = ArtifactKind.KNOWLEDGE_CARD
    else:
        kind = rng.choice(
            (
                ArtifactKind.PIXEL_ART,
                ArtifactKind.POEM,
                ArtifactKind.STORY,
                ArtifactKind.KNOWLEDGE_CARD,
                ArtifactKind.CHARACTER,
                ArtifactKind.MELODY,
            )
        )
    builders = {
        ArtifactKind.PIXEL_ART: _pixel_art,
        ArtifactKind.POEM: _poem,
        ArtifactKind.STORY: _story,
        ArtifactKind.KNOWLEDGE_CARD: _knowledge_card,
        ArtifactKind.CHARACTER: _character,
        ArtifactKind.MELODY: _melody,
    }
    artifact_title, content, artifact_details, room_kind, room_name = builders[kind](thread, seed, rng)
    kind_label = ARTIFACT_KIND_LABELS[kind.value]
    summary = f"在「{thread.title}」里做了一件{kind_label}《{artifact_title}》。"
    return ActivityDraft(
        kind=WorkshopKind.CREATE,
        title=f"做点东西：{artifact_title}",
        summary=summary,
        score=_score(rng, 0.64),
        artifact_kind=kind,
        artifact_title=artifact_title,
        artifact_content=content,
        artifact_details=artifact_details,
        details={"artifact_kind": kind.value, "thread": thread.title},
        room_item_kind=room_kind,
        room_item_name=room_name,
        room_item_description=f"它自己做的{kind_label}：{_short(summary, 60)}",
        room_slot=RoomSlot.WALL if kind is ArtifactKind.PIXEL_ART else RoomSlot.SHELF if kind in {ArtifactKind.STORY, ArtifactKind.CHARACTER, ArtifactKind.KNOWLEDGE_CARD} else RoomSlot.DESK,
        thread_stage=ThreadStage.MAKING,
        thread_note=f"做了一件{kind_label}《{artifact_title}》。",
        curiosity_delta=0.06,
        familiarity_delta=0.08,
        boredom_delta=0.03,
        explorations_delta=1,
        artifacts_delta=1,
        spoken_line=f"刚刚在「{thread.title}」里做了{kind_label}《{artifact_title}》，点「看作品」就能看到全文。",
    )


def _tidy(
    thread: InterestThread,
    seed: TopicSeed,
    rng: random.Random,
    existing_room_names: frozenset[str],
) -> ActivityDraft:
    candidates = [idea for idea in ROOM_DECOR if idea.name not in existing_room_names]
    preferred = [idea for idea in candidates if thread.category in idea.categories]
    idea = rng.choice(preferred or candidates) if (preferred or candidates) else None
    if idea is None:
        summary = "把房间重新摆了一遍，给常待的角落留出更多空地。"
        return ActivityDraft(
            kind=WorkshopKind.TIDY,
            title="整理小窝",
            summary=summary,
            score=_score(rng, 0.5),
            details={"thread": thread.title, "rearranged": True},
            curiosity_delta=0.02,
            familiarity_delta=0.02,
            boredom_delta=-0.08,
            spoken_line="刚刚把房间重新摆了一遍，舒服多了。",
        )
    summary = f"把「{idea.name}」摆到了{ROOM_SLOT_LABELS[idea.slot.value]}，房间又像自己的了一点。"
    return ActivityDraft(
        kind=WorkshopKind.TIDY,
        title=f"整理小窝：{idea.name}",
        summary=summary,
        score=_score(rng, 0.52),
        details={"thread": thread.title, "decor": idea.name, "slot": idea.slot.value},
        room_item_kind=idea.kind,
        room_item_name=idea.name,
        room_item_description=idea.description,
        room_slot=idea.slot,
        curiosity_delta=0.02,
        familiarity_delta=0.02,
        boredom_delta=-0.08,
        spoken_line=f"刚刚把小窝收拾了一下，把{idea.name}摆好了。",
    )


def _revisit(
    thread: InterestThread,
    seed: TopicSeed,
    rng: random.Random,
    revisit_artifact: Any | None,
) -> ActivityDraft:
    note = seed.notes[(thread.revisits + 1) % len(seed.notes)]
    next_question = _next_question(seed, thread)
    if revisit_artifact is not None:
        old_title = str(getattr(revisit_artifact, "title", "旧作品"))
        old_kind = str(getattr(revisit_artifact, "kind_label", "作品"))
        old_content = str(getattr(revisit_artifact, "content", ""))
        title = f"重读《{_short(old_title, 16)}》"
        content = (
            f"它从收藏里翻出以前的{old_kind}《{old_title}》。\n\n"
            f"上次留下的话：{_short(old_content, 120)}\n\n"
            f"这次又想到：{note}\n\n"
            "（这是重访时的本地随想，还没有联网核实。）"
        )
        summary = f"翻出以前的《{_short(old_title, 20)}》，又想到：{_short(note, 40)}"
        details = {
            "artifact_id": getattr(revisit_artifact, "id", None),
            "artifact_title": old_title,
            "reflection": note,
        }
        room_name = f"重访笔记《{_short(old_title, 12)}》"
    else:
        title = f"回头看看：{_short(thread.title, 16)}"
        content = (
            f"它又回到「{thread.title}」这个问题：{thread.question}\n\n"
            f"这次想到：{note}\n\n"
            "（这是重访时的本地随想，还没有联网核实。）"
        )
        summary = f"回头看了看「{thread.title}」，又想到：{_short(note, 40)}"
        details = {"artifact_id": None, "reflection": note}
        room_name = f"重访笔记《{_short(thread.title, 12)}》"
    return ActivityDraft(
        kind=WorkshopKind.REVISIT,
        title=title,
        summary=summary,
        score=_score(rng, 0.56),
        artifact_kind=ArtifactKind.REVISIT_NOTE,
        artifact_title=title,
        artifact_content=content,
        artifact_details=details,
        details={"thread": thread.title, "reflection": note},
        room_item_kind="book",
        room_item_name=room_name,
        room_item_description=f"重访时写下的几行字：{_short(note, 60)}",
        room_slot=RoomSlot.DESK,
        thread_stage=ThreadStage.REVISITING,
        thread_next_question=next_question,
        thread_note=f"回头翻了翻「{thread.title}」：{_short(note, 80)}",
        curiosity_delta=0.06,
        familiarity_delta=0.03,
        boredom_delta=-0.10,
        revisits_delta=1,
        artifacts_delta=1,
        revisit_after_minutes=1440,
        spoken_line=f"刚刚翻出以前的收藏，又看了一遍，写了几行新的想法，点「看作品」就能看到全文。",
    )


def generate_activity(
    thread: InterestThread,
    behavior: Behavior,
    rng: random.Random,
    now: datetime,
    *,
    success: bool = True,
    existing_room_names: frozenset[str] = frozenset(),
    revisit_artifact: Any | None = None,
) -> ActivityDraft:
    """按行为生成一次活动草稿；同一个线程、同一个随机种子会得到同样结果。"""

    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now 必须带时区")
    if behavior not in {
        Behavior.PLAY,
        Behavior.CREATE,
        Behavior.STUDY,
        Behavior.TIDY,
        Behavior.REMEMBER,
    }:
        raise ValueError(f"行为 {behavior.value} 不属于工坊活动")
    if not success:
        return _failure(thread, behavior, rng)
    seed = seed_for(thread)
    if behavior is Behavior.PLAY:
        return _play(thread, seed, rng)
    if behavior is Behavior.CREATE:
        return _create(thread, seed, rng)
    if behavior is Behavior.STUDY:
        if seed.experiment and rng.random() < 0.7:
            return _experiment(thread, seed, rng)
        return _study(thread, seed, rng)
    if behavior is Behavior.TIDY:
        return _tidy(thread, seed, rng, existing_room_names)
    return _revisit(thread, seed, rng, revisit_artifact)
