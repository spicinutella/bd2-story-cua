"""
vlm_client.py — 本地 oMLX (Qwen4-35B-A3B VLM) 视觉决策客户端与通用 JSON 解析器。

关键工程细节：
1. 强制设置 `session.trust_env = False`，彻底绕过系统代理直连本机 `127.0.0.1:1109`，
   避免代理返回 "Direct IP access is not allowed"；
2. 图像发送前等比缩放到 1280x720 JPEG，既保留足够清晰的按钮文字，又大幅降低视觉 Token 延迟；
3. 统一解析器兼容 `<think>...</think>` 思考块与 Markdown 代码块，并对消费/抽卡场景做强制安全拦截。
"""

from __future__ import annotations

import base64
import io
import json
import re
from typing import Optional, Tuple
from urllib.parse import urlparse

import requests
from PIL import Image

from config import ActionDecision, CUAConfig

# 合法的动作类型集合
VALID_ACTIONS = {
    "click",
    "long_press",
    "swipe",
    "wait",
    "web_search",
    "ask_expert",
    "pause_for_human",
}

# 涉及潜在消费/抽卡/分解的高风险场景：护栏会强制转为人工接管
DANGEROUS_SCENES = {"shop_or_gacha"}


def encode_image_to_data_url(
    pil_img: Image.Image,
    max_width: int = 1280,
    quality: int = 82,
) -> str:
    """
    将 PIL 图像等比缩放并编码为 OpenAI Vision API 标准 Base64 JPEG Data URL。
    """
    img = pil_img.convert("RGB")
    if img.width > max_width:
        ratio = max_width / float(img.width)
        new_height = max(1, int(round(img.height * ratio)))
        img = img.resize((max_width, new_height), Image.Resampling.LANCZOS)

    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality, optimize=True)
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:image/jpeg;base64,{b64}"


def _extract_json_object(raw_text: str) -> Optional[dict]:
    """
    从模型原始输出中尽量提取最外层合法 JSON 对象。
    自动剥离 `<think>...</think>` 思考过程和 ```json ... ``` 代码块围栏。
    """
    if not raw_text:
        return None

    # 1. 移除可能出现的思维链标签（如 Qwen/DeepSeek 的 <think>...</think>）
    cleaned = re.sub(r"<think>.*?</think>", "", raw_text, flags=re.DOTALL).strip()

    # 2. 优先提取 ```json ... ``` 或 ``` ... ``` 代码块内容
    fence_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, flags=re.DOTALL)
    candidates = []
    if fence_match:
        candidates.append(fence_match.group(1))

    # 3. 回退：截取第一个 '{' 到最后一个 '}' 之间的子串
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end != -1 and end > start:
        candidates.append(cleaned[start : end + 1])

    for text in candidates:
        try:
            obj = json.loads(text)
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            continue
    return None


def _to_float_or_none(value) -> Optional[float]:
    """安全将值转为 float，无法转换或为空时返回 None。"""
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def parse_decision_json(raw_text: str, source: str = "local") -> ActionDecision:
    """
    将模型回复文本解析为强类型的 `ActionDecision`，并附加安全校验。
    """
    data = _extract_json_object(raw_text)
    if data is None:
        # 解析失败时不瞎点：若来自本地模型则尝试请教专家，若来自专家则交由人工
        fallback_action = "ask_expert" if source == "local" else "pause_for_human"
        return ActionDecision(
            scene="unknown",
            thought="模型输出无法解析为合法 JSON，已安全回退",
            confidence=0.0,
            action=fallback_action,
            question="上一轮视觉输出 JSON 解析失败，请结合当前截图决定下一步动作",
            pause_reason="模型返回格式异常，已安全暂停，请查看日志",
            source=source,
            raw_text=raw_text,
        )

    scene = str(data.get("scene", "unknown")).strip().lower()
    action = str(data.get("action", "wait")).strip().lower()
    if action not in VALID_ACTIONS:
        action = "wait"

    confidence = _to_float_or_none(data.get("confidence"))
    if confidence is None:
        confidence = 0.5
    confidence = max(0.0, min(1.0, confidence))

    decision = ActionDecision(
        scene=scene,
        thought=str(data.get("thought", "")).strip(),
        confidence=confidence,
        action=action,
        x=_to_float_or_none(data.get("x")),
        y=_to_float_or_none(data.get("y")),
        x2=_to_float_or_none(data.get("x2")),
        y2=_to_float_or_none(data.get("y2")),
        duration_ms=int(_to_float_or_none(data.get("duration_ms")) or 0),
        wait_sec=float(_to_float_or_none(data.get("wait_sec")) or 1.5),
        search_query=str(data.get("search_query", "")).strip(),
        question=str(data.get("question", "")).strip(),
        pause_reason=str(data.get("pause_reason", "")).strip(),
        guide_note=str(data.get("guide_note", "")).strip(),
        puzzle_state=str(data.get("puzzle_state", "")).strip(),
        source=source,
        raw_text=raw_text,
    )

    # 安全硬规则 1：只要模型识别为商店/抽卡/付费等危险界面，强制拦截改为人工接管
    if decision.scene in DANGEROUS_SCENES and decision.action not in (
        "pause_for_human",
        "wait",
    ):
        decision.action = "pause_for_human"
        decision.pause_reason = (
            decision.pause_reason
            or "安全护栏拦截：检测到抽卡/商店/潜在消费界面，严禁自动点击"
        )

    # 安全硬规则 2：如果动作需要坐标但模型没给坐标，降级为 wait 避免异常崩溃
    if decision.action in ("click", "long_press") and (
        decision.x is None or decision.y is None
    ):
        decision.action = "wait"
        decision.wait_sec = 1.5
        decision.thought += "（缺少点击坐标，已安全改为等待）"

    if decision.action == "swipe" and (
        decision.x is None
        or decision.y is None
        or decision.x2 is None
        or decision.y2 is None
    ):
        decision.action = "wait"
        decision.wait_sec = 1.5
        decision.thought += "（缺少滑动起止坐标，已安全改为等待）"

    return decision


def build_local_system_prompt(story_mode: str, battle_mode: str) -> str:
    """
    构造面向《棕色尘埃2》主线推进的本地 Qwen4 System Prompt。
    """
    story_rule = (
        "处于剧情对话/过场动画时：优先点击右上角「SKIP / 跳过」按钮；如果弹出「跳过对话」确认框，**务必按图2中白色「确认」按钮的实际视觉中心报坐标**（战斗对话跳过框很矮，确认在 y≈602；普通剧情摘要框很高，确认在 y≈765，切勿照抄历史记录里的旧 Y 坐标！）；如果没有跳过按钮，则点击屏幕中下方或对话框空白处推进下一句，有对话选项时选择第一个推进主线的选项。"
        if story_mode == "skip"
        else "处于剧情对话时：不要点 SKIP 跳过，点击对话框空白处或选项缓慢推进，wait_sec 可设为 2.5。"
    )

    battle_rule = (
        "处于战斗布阵/选技能界面（battle_prep）时：优先点击右上角的「自动战斗/AUTO」图标或右下角的「开始战斗/BATTLE/TURN」按钮让普通小怪自动开打；若明显是打不过的强力 Boss 战或战败界面，使用 pause_for_human 交给玩家。"
        if battle_mode == "auto"
        else "一旦进入战斗布阵界面（battle_prep），立刻返回 pause_for_human 交由玩家手动布阵与战斗。"
    )

    return f"""你是《棕色尘埃2 (Brown Dust 2)》简体中文版（运行在 PlayCover iOS 端，已开启点击地面/触摸移动）的主线剧情自动推进助手。

你的任务：根据当前游戏截图、近期操作历史和攻略笔记，决定**下一步最安全、最有效的单个动作**，并严格只输出一个 JSON 对象（不要输出多余解释文字）。

### 坐标系与双图对比规则（极其重要）
- 使用归一化坐标 [0, 1000]：左上角为 (0, 0)，右下角为 (1000, 1000)。
- 当消息同时提供【图1：上一步画面】和【图2：当前最新画面】时：先对比图1与图2，直观判断上一步点击后发生了什么变化（角色是否移动、雕像是否亮起/熄灭、弹窗是否变化、还是原地完全没反应），**所有输出坐标必须严格基于图2（当前最新画面）**，切勿按图1报坐标！
- 每次 click / long_press 必须精确瞄准目标按钮、图标或任务文字的**视觉中心**。

### 核心决策优先级
1. **绝对安全红线（最高优先级）**：
   - 严禁点击任何充值、商店购买、消耗钻石/抽卡券、装备分解/强化、账号设置按钮。
   - 一旦画面位于抽卡、商店或消费确认弹窗，必须将 scene 设为 `"shop_or_gacha"` 且 action 设为 `"pause_for_human"`。
   - 画面出现「战斗失败 / DEFEAT / 挑战失败」时，必须返回 `"pause_for_human"`。
2. **加载/演出/自动战斗等待**：
   - 如果画面正在 Loading、黑屏转场、跳过动画过渡或自动寻路中，返回 `action: "wait"`（`wait_sec: 1.0`）；
   - 仅当画面明确显示「自动战斗中」时，才将 `wait_sec` 设为 `2.5`。
3. **剧情对话（dialogue）与误入路人 NPC 闲聊界面脱困**：
   - **先区分「路人 NPC 聚焦闲聊模式」**：如果画面中小地图、右上角主线任务栏、右下角技能轮盘全都隐藏，**左上角出现单独的半透明 `<` 返回箭头（约 `x=108, y=63`）**，角色与 NPC 脚下有发光圆圈、右下角只有一个孤立的 `💬` 气泡图标（没有正式的底部大对话框和 `SKIP` 按钮），这是误入了普通路人闲聊聚焦界面！**绝对不要点右下角气泡或 NPC 头顶「对话」**，必须**立刻点击左上角 `<` 返回按钮（约 `x=108, y=63`）**退出聚焦回到正常地图！
   - 真正的正式主线剧情对话（底部或中间有正式大对话框、角色大立绘、或右上角有 `SKIP` 图标）：{story_rule}
4. **箱庭地图推进主线（quest_map，高度优先使用右上角主线自动寻路！）**：
   - **最高原则（避免原地反复互动）**：右上角带黄色菱形与「主线」字样的任务栏（如 `◆ Ⅰ 主线 / 与某某对话`，固定位置约 **`x=810, y=165`**）是游戏自带的自动寻路核心入口。只要你**刚点过一次互动键但没进入剧情/任务没推进**，或者**当前不在明确的主线目标正前方**，**立刻优先点击右上角主线任务栏 `(810, 165)` 自动寻路**，严禁在原地反复点木桶或同一互动键！
   - **第一优先（正在自动寻路）**：底部显示「自动移动中」时，返回 `action: "wait"`（`wait_sec: 1.0`）。
   - **第二优先（右上角「主线」任务栏自动寻路 `x=810, y=165`）**：
     - 只要画面中没有出现**与当前主线文字匹配的「黑底椭圆互动文字条」**，且人物不是刚刚自动寻路停在唯一目标面前准备首次互动，**默认优先点击右上角「主线」任务栏 `(810, 165)`**！（注意左上角是小地图不要点错。）
     - 特别强调：若历史记录显示上一步刚点过右下角 `(683, 785)` 或场景里的互动条却仍停在地图、任务目标没变，**必须改点右上角主线任务栏 `(810, 165)`**，不要原地再点一次！
   - **第三优先（明确的首次主线互动）**：
     - 若画面中浮现出**黑底半透明椭圆条 + 黄色发光菱形 + 白色中文文字**的主线专属互动条（例如 `◆ 魔石?`、`◆ 调查`、`◆ 交谈`），且上一步未重复点无效，直接点击该黑底文字条正中心。
     - 仅当刚通过主线任务栏自动寻路停下、画面无黑底文字条、且右下角冲刺靴子（`x≈855, y≈785`，严禁误点靴子）左侧固定槽位 **`(683, 785)`** 亮起**感叹号 `(!)` / 手掌 `🖐️` / 对话 `...` / 进门图标**时，点击一次 `(683, 785)`；若变成 **⬇️ 向下箭头** 且头顶举着发光木桶，先点空地移开再点 `(683, 785)` 放下。
   - **严禁直接点击纯地图地面/墙面上不带文字框的孤立黄色菱形标记**——在 BD2 点击移动模式下点它只会让人物撞墙乱走。
5. **箱庭顺序解谜模式（scene 必须标为 `"puzzle"`，非常重要！）**：
   - **如何识别解谜**：右上角主线任务包含「依次启动 / 解除屏障 / 魔力装置 / 机关 / 雕像 / 开关 / 顺序」等字样，或画面中出现**多个并排的相似装置/雕像/水晶**（例如三只猫雕像、多个发光柱）且前方路口/桥梁被蓝色魔力屏障封住；同时**左上角小地图中常会用黄色/橙色圆形光圈标出解谜机关所在的方位与范围**（只看小地图辨别方向，不要点击小地图本身）。
   - **本地优先自主解谜策略（先自己尝试，不要无脑点右上角寻路！）**：
     - 进入 `puzzle` 场景后，右上角寻路只会把人带到屏障前，**不要再点右上角 `(810, 165)`**，也不要一开始就 `pause_for_human` 或急着叫专家；
     - **BD2 机关启动两步铁律（极其重要！）**：点击雕像/装置本体**只会让角色走过去，绝对不会自动激活机关**！激活每个机关必须是两步循环：
       1. **先查交互键**：每一步最先检查右下角固定槽位 **`(683, 785)`**（冲刺靴子左侧两个圆位）是否亮起了**白色图标（最常见是白底气泡里的黑色感叹号 `(!)`、手掌 `🖐️`、对话 `...`）**，或画面浮现了黑底文字互动条！**只要 `(683, 785)` 亮着感叹号 `(!)` 或任何交互图标（且上一步还没点过它），必须立刻先点击 `(683, 785)` 激活面前这只雕像/机关**，绝对不要原地反复点雕像本体！
       2. **再走去下一个**：只有当 `(683, 785)` 灰暗/没有亮起图标，或者你刚刚点完 `(683, 785)` 激活了当前机关，才点击下一只尚未启动的雕像/装置本体让角色走过去。
     - **如何判断机关是否真的「激活成功」（极重要，严禁误判雕像本身颜色！）**：
       - **切勿凭雕像/装置本身的浅色或亮白色材质判断已激活！**（例如白猫雕像天生就是白亮色的，未激活时看起来也很亮，绝不代表它已经被点亮！）
       - **真正激活成功的视觉标志**：
         - 最常见的是机关上方会**一直保持亮着**一个**发绿光的白色气泡 + 绿色圆圈 `⭕`（形似绿色眼睛）**（有绿圈＝已激活，没绿圈＝未激活）；
         - 若是其他类型的机关（如火盆、石柱、符文开关），则必须通过**对比图1与图2**确认机关产生了明确的**新增激活变化**（如燃起火焰、新亮起符文/光效、机关下沉或开启通道）；
         - 如果之前亮着的绿圈 `⭕` 气泡或光效突然**全部消失**（或弹出「不是这个 / 试一下另一个」），说明刚才点错、整组机关已重置归零！
     - **前缀重置与回溯穷举铁律（极其重要，像开密码锁一样思考！）**：
       - BD2 顺序机关的规则是：**一旦第 k 步点错（弹出「不是这个 / 试一下另一个」或机关熄灭），整个机关进度会重置归零！**
       - 举例：如果你已经试出 **第 1 只=白猫 成功**，接着试 **第 2 只=紫猫 失败并重置**，那么：
         1. 你已经学到了两条确定知识：`已知正确前缀=[白猫]`，`白猫后面≠紫猫`；
         2. 因为整组机关已经重置归零，下一步**必须先重新去激活「白猫」（重放已知正确前缀）**，**再紧接着去试还没试过的「灰猫」**（即执行 `白猫 → 灰猫`），绝对不要再试 `白猫 → 紫猫`，也不要把已经验证对的第 1 只白猫扔掉乱猜！
         3. 同理，如果前 k 只已确认，第 k+1 只点错重置后，必须**先按顺序重放前 k 只已知前缀，再去试下一个未排除的候选**。
     - **务必在 JSON 的 `puzzle_state` 字段中持续维护解谜状态备忘**（例如：`"已知正确前缀=[白猫] | 失败排除=[白猫->紫猫] | 当前场上已点亮=[] (刚重置) | 下一步计划=先重按白猫，再试灰猫"`），并在 `thought` 中写清当前是「靠近某只雕像」还是「按(683,785)激活某只雕像」。
     - 系统已为你预留了充足的本地穷举步数（默认 36 步）与深度思考时间，请耐心严谨地用前缀回溯法解开，不要过早放弃；只有连续尝试大量组合仍无法解开时再请求 `web_search`。
6. **战斗界面（battle_prep / battle_running / battle_result）**：
   - {battle_rule}
   - 战斗胜利结算画面（battle_result）：点击「确认 / 下一步 / 点击空白处继续」。
7. **什么时候请教云端专家**：
   - 非解谜场景下，如果画面陌生、拿不准该点哪里，或多次操作无效，输出 `action: "ask_expert"` 并如实标低 `confidence`，在 `question` 里说明疑惑，让云端 DeepSeek Flash 专家看图协助。

### 严格输出 JSON 格式
{{
  "scene": "dialogue | quest_map | battle_prep | battle_running | battle_result | popup | puzzle | shop_or_gacha | unknown",
  "thought": "不超过 50 字说明你看到了什么、为什么这么操作",
  "confidence": 0.90,
  "action": "click | long_press | swipe | wait | web_search | ask_expert | pause_for_human",
  "x": 930,
  "y": 60,
  "x2": null,
  "y2": null,
  "duration_ms": 0,
  "wait_sec": 1.0,
  "search_query": "",
  "question": "",
  "pause_reason": "",
  "puzzle_state": "仅在 puzzle 场景填写：已知正确前缀=[...] | 失败排除=[...] | 当前场上已点亮=[...] | 计划=..."
}}"""


def is_local_url(url: str) -> bool:
    """
    判断目标 API URL 是否指向本机回环地址（127.0.0.1 / localhost / ::1）。
    本机地址必须禁用系统代理（trust_env=False），远程云端地址则保留系统代理。
    """
    host = (urlparse(url).hostname or "").strip().lower()
    return host in ("127.0.0.1", "localhost", "::1", "0.0.0.0")


class LocalQwenClient:
    """
    对接 OpenAI 兼容视觉接口的主决策客户端（默认对接本机 oMLX Qwen4，亦兼容 Ollama/LM Studio/vLLM/云端 VLM）。
    当指向本机地址时自动绕过系统代理，指向公网地址时自动继承系统代理。
    """

    def __init__(self, config: CUAConfig) -> None:
        self.config = config
        self.session = requests.Session()
        # 关键设置：指向本机服务时忽略 HTTP_PROXY / HTTPS_PROXY，避免代理返回 Direct IP access is not allowed；
        # 若用户将主模型配置为公网 OpenAI 兼容端点，则自动保留系统代理。
        self.session.trust_env = not is_local_url(config.omlx_base_url)
        # 运行时动态开关：若后端拒绝 chat_template_kwargs 字段，会自动降级关闭，避免反复 400
        self._send_thinking_kwarg: bool = bool(config.omlx_send_thinking_kwarg)

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.config.omlx_api_key:
            headers["Authorization"] = f"Bearer {self.config.omlx_api_key}"
        return headers

    def check_health(self) -> Tuple[bool, str]:
        """
        检测本地 oMLX 是否在线并确认目标 VLM 模型已加载。
        """
        url = f"{self.config.omlx_base_url}/models"
        try:
            resp = self.session.get(url, headers=self._headers(), timeout=8)
            resp.raise_for_status()
            payload = resp.json()
            models = payload.get("data", [])
            ids = [m.get("id", "") for m in models]
            if self.config.omlx_model in ids:
                model_info = next(
                    (m for m in models if m.get("id") == self.config.omlx_model), {}
                )
                mtype = model_info.get("model_type", "unknown")
                return True, f"oMLX 在线，已匹配模型 {self.config.omlx_model} (type={mtype})"
            return (
                False,
                f"oMLX 在线但未找到配置模型 {self.config.omlx_model}，当前可用: {ids}",
            )
        except Exception as exc:  # noqa: BLE001
            return False, f"无法连接本地 oMLX ({url})：{exc}"

    def decide(
        self,
        pil_img: Image.Image,
        history_text: str,
        guide_notes: str = "",
        extra_hint: str = "",
        prev_img: Optional[Image.Image] = None,
        puzzle_state: str = "",
        enable_thinking_override: Optional[bool] = None,
        max_tokens_override: Optional[int] = None,
        timeout_override: Optional[float] = None,
    ) -> ActionDecision:
        """
        将当前游戏截图（可选附带上一帧做前后对比）与文本历史发给本地 Qwen4-35B-A3B，返回结构化动作决策。
        在解谜模式下可通过 override 参数动态开启深度思考与更大输出上限。
        """
        curr_data_url = encode_image_to_data_url(
            pil_img,
            max_width=self.config.image_max_width,
            quality=self.config.jpeg_quality,
        )
        system_prompt = build_local_system_prompt(
            story_mode=self.config.story_mode,
            battle_mode=self.config.battle_mode,
        )

        # 拼接文本上下文（常规保留 20 步，解谜保留 100 步纯文本轨迹，零图片内存膨胀）
        user_parts = [f"【最近操作记录】\n{history_text or '（刚开始运行，暂无历史）'}"]
        if puzzle_state:
            user_parts.append(
                f"【当前解谜状态备忘（上一步记录，请继承并更新）】\n{puzzle_state}"
            )
        if guide_notes:
            user_parts.append(f"【已查到的攻略笔记（请参考）】\n{guide_notes}")
        if extra_hint:
            user_parts.append(f"【系统提示】\n{extra_hint}")
        base_text = "\n\n".join(user_parts)

        # 构造多模态消息内容：若开启双图对比且存在上一帧，先放轻量上一帧再放高清当前帧，
        # 既能让模型一眼看清“点完后画面哪变了”，又完全不破坏当前帧的 [0, 1000] 原生坐标系。
        user_content: list[dict] = [{"type": "text", "text": base_text}]
        if self.config.enable_dual_frame_compare and prev_img is not None:
            prev_data_url = encode_image_to_data_url(
                prev_img,
                max_width=self.config.prev_image_max_width,
                quality=self.config.prev_jpeg_quality,
            )
            user_content.extend(
                [
                    {
                        "type": "text",
                        "text": "【图1：上一步操作前的画面（仅作前后变化对比参考，严禁按图1报坐标）】",
                    },
                    {"type": "image_url", "image_url": {"url": prev_data_url}},
                    {
                        "type": "text",
                        "text": "【图2：当前最新画面（请对比图1判断上一步是否生效，并严格按图2的 [0, 1000] 坐标系只输出一个 JSON 对象）】",
                    },
                    {"type": "image_url", "image_url": {"url": curr_data_url}},
                ]
            )
        else:
            user_content.extend(
                [
                    {
                        "type": "text",
                        "text": "请观察下方当前游戏截图，只输出一个严格符合规范的 JSON 对象：",
                    },
                    {"type": "image_url", "image_url": {"url": curr_data_url}},
                ]
            )

        enable_thinking = (
            self.config.omlx_enable_thinking
            if enable_thinking_override is None
            else enable_thinking_override
        )
        max_tokens = (
            self.config.omlx_max_tokens
            if max_tokens_override is None
            else max_tokens_override
        )
        timeout_sec = (
            self.config.omlx_timeout_sec
            if timeout_override is None
            else timeout_override
        )

        payload = {
            "model": self.config.omlx_model,
            "temperature": self.config.omlx_temperature,
            "max_tokens": max_tokens,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_content},
            ],
        }
        # 常规场景关闭长思维链提速，解谜模式动态开启思维链做前缀回溯推理（仅对支持该参数的后端发送）
        if self._send_thinking_kwarg:
            payload["chat_template_kwargs"] = {
                "enable_thinking": enable_thinking
            }

        url = f"{self.config.omlx_base_url}/chat/completions"
        resp = self.session.post(
            url,
            headers=self._headers(),
            json=payload,
            timeout=timeout_sec,
        )
        # 兼容不识别 chat_template_kwargs 的 OpenAI 兼容后端（如部分云端 API / LM Studio）：
        # 若返回 400/422，自动剔除该字段重试一次，并在本次运行中记住该后端无需此字段。
        if resp.status_code in (400, 422) and "chat_template_kwargs" in payload:
            self._send_thinking_kwarg = False
            payload.pop("chat_template_kwargs", None)
            resp = self.session.post(
                url,
                headers=self._headers(),
                json=payload,
                timeout=timeout_sec,
            )
        resp.raise_for_status()
        body = resp.json()
        # 安全取值：oMLX 开启深度思考且用满 max_tokens 时，message 可能只有 reasoning_content 而缺少 content 键
        msg = (body.get("choices") or [{}])[0].get("message") or {}
        raw_text = (msg.get("content") or "").strip()

        # 若思考模式耗尽 token 导致 content 为空，自动将刚才的思考尾部带入一次无思考极速补全，避免崩溃或丢失本步
        if not raw_text and enable_thinking:
            reasoning_tail = (msg.get("reasoning_content") or "").strip()[-800:]
            fallback_messages = list(payload["messages"])
            if reasoning_tail:
                fallback_messages.append(
                    {
                        "role": "user",
                        "content": (
                            "你刚才的思考摘要如下（请不要再长篇思考，直接基于该结论与图2输出单个合法 JSON）：\n"
                            f"{reasoning_tail}"
                        ),
                    }
                )
            fallback_payload = {
                "model": self.config.omlx_model,
                "temperature": self.config.omlx_temperature,
                "max_tokens": self.config.omlx_max_tokens,
                "messages": fallback_messages,
            }
            if self._send_thinking_kwarg:
                fallback_payload["chat_template_kwargs"] = {"enable_thinking": False}
            resp2 = self.session.post(
                url,
                headers=self._headers(),
                json=fallback_payload,
                timeout=self.config.omlx_timeout_sec,
            )
            resp2.raise_for_status()
            msg2 = (resp2.json().get("choices") or [{}])[0].get("message") or {}
            raw_text = (msg2.get("content") or "").strip()

        return parse_decision_json(raw_text, source="local")
