"""
vlm_client.py — 本地 oMLX (Qwen4-35B-A3B VLM) 视觉决策客户端与通用 JSON 解析器。

关键工程细节：
1. 强制设置 `session.trust_env = False`，彻底绕过系统代理直连本机 `127.0.0.1:1109`，
   避免代理返回 "Direct IP access is not allowed"；
2. 本地模型的当前帧默认等比缩放到 960px 宽 JPEG，既保留足够清晰的按钮文字，又大幅降低视觉 Token 延迟；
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

    # 兼容旧输出中的 null；结构化机关备忘要保留中文、分支和已有顺序。
    puzzle_state = data.get("puzzle_state") or ""
    if isinstance(puzzle_state, (dict, list)):
        puzzle_state = json.dumps(puzzle_state, ensure_ascii=False, separators=(",", ":"))
    decision = ActionDecision(
        scene=scene,
        thought=str(data.get("thought") or "").strip(),
        confidence=confidence,
        action=action,
        x=_to_float_or_none(data.get("x")),
        y=_to_float_or_none(data.get("y")),
        x2=_to_float_or_none(data.get("x2")),
        y2=_to_float_or_none(data.get("y2")),
        duration_ms=int(_to_float_or_none(data.get("duration_ms")) or 0),
        wait_sec=float(_to_float_or_none(data.get("wait_sec")) or 1.5),
        search_query=str(data.get("search_query") or "").strip(),
        question=str(data.get("question") or "").strip(),
        pause_reason=str(data.get("pause_reason") or "").strip(),
        guide_note=str(data.get("guide_note") or "").strip(),
        puzzle_state=str(puzzle_state).strip(),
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


# 静态前缀专供模型缓存。每轮的策略、截图、历史及解谜备忘均在 user 消息中传入。
LOCAL_SYSTEM_PROMPT = """你是《棕色尘埃2》主线助手。每次看当前图只选一个安全动作。点击地面可移动。坐标0–1000，(0,0)左上、(1000,1000)右下；双图先旧后新，只按新图目标中心报点。
充值、商店、抽卡、购买、消耗钻石/券：shop_or_gacha + pause_for_human。禁点分解、强化、账号设置。出现战斗失败/DEFEAT/挑战失败立刻pause_for_human。
排除消费风险后，教学暗幕中的唯一高亮、白手指或光框优先点所指目标；普通背包/伙伴/装备/图鉴/设置点左上返回；消耗品页只返回，勿用箱子。地图UI消失、脚下发光、右下孤立气泡且无正式对话框是路人聚焦，点左上返回。
地图保留货币栏、小地图或任务栏时，中央短台词会自行消失，等待即可；右上仍是背包。
dialogue：skip模式点右上对话工具栏内的跳过图标（笔记本右侧、自动播放左侧的双箭头，标准布局约825,65）；仅「跳过对话」弹窗点当前白色确认中心（战斗短弹窗约y602、剧情摘要长弹窗约y765，勿套用旧坐标）。无SKIP点对话空白或首个主线选项。read模式只翻页/选项，可等2.5秒，禁止跳过及确认跳过。
quest_map：顺路可见有箱盖、锁扣的未开地图宝箱，先点箱体走近；角色贴箱且手掌亮起时点手掌一次。开过、受阻或要钥匙就继续主线。灯光和普通木箱不算宝箱。加载/转场短等；自动移动等1.2秒。①有匹配主线的黑底黄菱形文字条就点文字。②角色紧挨主线目标且交互槽亮起，点槽(683,785)。③其余点任务栏第二行白字(约835,185)寻路。举桶见向下箭头先移开再放。禁点顶部y<135图标、小地图、靴子(855,785)、孤立黄菱形。
puzzle：任务提及顺序/屏障/机关/开关或多个相似装置挡路。小地图光圈指方向，勿点任务栏寻路。点装置只会走近。只要交互槽亮起且上步未按，先按一次(683,785)或点文字条激活。槽暗或刚激活才走向下一只。认持续绿圈白气泡或前后新增火焰/符文/开路，不凭材质发白。「不是这个/试一下另一个」、红叉或全部熄灭即归零：排除本次失败分支，依序重放已知正确前缀，再试新候选。例如白猫成功、接紫猫失败，重按白猫再试灰猫。本地多次尝试后才web_search。
battle_prep：auto模式小怪点AUTO/开始/BATTLE/TURN，高难Boss暂停；pause模式布阵即暂停。明确自动战斗中等2.5秒。VICTORY是battle_result。右下「离开」点文字中心，约(879,920)。REWARD加「点击画面即可返回」点右下空白(900,800)；中央物品会打开详情。已进详情点面板上的X。其他胜利布局按当前按钮定位。陌生画面或反复无效用ask_expert并如实报低置信。
仅输出紧凑JSON，省略所有空串、null及无关字段。必填scene、action、confidence、thought（15–25字，概述目标）。click/long_press给x,y；swipe加x2,y2；长按/滑动给duration_ms；wait给wait_sec；求助/搜索/暂停分别给question/search_query/pause_reason。机关状态变化时给完整puzzle_state（正确前缀、排除、亮灯、计划），标明走近或激活。场景还可用popup、battle_running、battle_result、unknown。
示例：{"scene":"quest_map","action":"click","x":835,"y":185,"confidence":0.92,"thought":"点主线文字自动寻路"}"""


def build_local_system_prompt(story_mode: str, battle_mode: str) -> str:
    """保留原函数供外部调用方生成包含选定策略的完整提示。"""
    return f"{LOCAL_SYSTEM_PROMPT}\n剧情模式={story_mode}，战斗模式={battle_mode}。"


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
        # 策略及历史置于用户消息里，模式切换也能复用同一系统前缀。
        user_parts = [f"剧情模式={self.config.story_mode}，战斗模式={self.config.battle_mode}。"]
        if history_text:
            user_parts.append(f"最近动作：\n{history_text}")
        if puzzle_state:
            user_parts.append(
                f"解谜备忘（继承并更新）：\n{puzzle_state}"
            )
        if guide_notes:
            user_parts.append(f"攻略：\n{guide_notes}")
        if extra_hint:
            user_parts.append(f"当前提示：\n{extra_hint}")
        base_text = "\n\n".join(user_parts)

        # 构造多模态消息内容：若开启双图对比且存在上一帧，先放轻量上一帧再放高清当前帧，
        # 既能让模型一眼看清“点完后画面哪变了”，又完全不破坏当前帧的 [0, 1000] 原生坐标系。
        user_content: list[dict] = [{"type": "text", "text": base_text}]
        if (
            self.config.enable_dual_frame_compare
            and self.config.dual_frame_mode != "off"
            and prev_img is not None
        ):
            prev_data_url = encode_image_to_data_url(
                prev_img,
                max_width=self.config.prev_image_max_width,
                quality=self.config.prev_jpeg_quality,
            )
            user_content.extend(
                [
                    {
                        "type": "text",
                        "text": "上一帧（仅供比较）",
                    },
                    {"type": "image_url", "image_url": {"url": prev_data_url}},
                    {
                        "type": "text",
                        "text": "当前帧（按此图报坐标）",
                    },
                    {"type": "image_url", "image_url": {"url": curr_data_url}},
                ]
            )
        else:
            user_content.extend(
                [
                    {
                        "type": "text",
                        "text": "当前帧",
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
                {"role": "system", "content": LOCAL_SYSTEM_PROMPT},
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
                            "你刚才的思考摘要如下（请不要再长篇思考，结合当前帧输出单个紧凑 JSON）：\n"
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
