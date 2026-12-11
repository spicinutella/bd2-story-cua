"""
deepseek_expert.py — 云端 DeepSeek Flash 联网查攻略与不确定场景视觉专家客户端。

提供两项核心能力（均内置费用上限与调用冷却保护）：
1. `search_guide(query)`：调用 DeepSeek 独立搜索端点 `POST /v1/tools/search`
   （若该端点不可用则自动回退到 `deepseek-flash` + `deepseek_web_search` 服务端搜索工具），
   为本地 Qwen4 返回精简的 BD2 主线/解谜攻略；
2. `consult_expert(pil_img, ...)`：当本地 Qwen4 置信度偏低、主动求助或连续卡死时，
   将当前截图 + 近期轨迹发送给 `deepseek-flash`（原生 Vision + `deepseek_web_search`），
   由云端专家直接给出精准坐标动作或附带攻略说明的 `pause_for_human`。
"""

from __future__ import annotations

import time
from typing import Optional, Tuple

import requests
from PIL import Image

from config import ActionDecision, CUAConfig
from vlm_client import encode_image_to_data_url, parse_decision_json


def _build_expert_system_prompt(story_mode: str, battle_mode: str) -> str:
    """构造云端 DeepSeek Flash 视觉专家的 System Prompt。"""
    return f"""你是《棕色尘埃2 (Brown Dust 2)》主线剧情 CUA 的云端高级专家顾问。
本地轻量模型在当前画面遇到了不确定情况、解谜卡关或连续操作无效，现向你求助。

你同时拥有看图能力与服务端联网搜索工具（deepseek_web_search）：
- 如果画面涉及具体主线章节的机关解谜、隐藏物品位置或特定 Boss 机制，请先调用联网搜索查清中文攻略；
- 如果只是界面按钮定位或常规操作卡壳，直接看图给出精准坐标即可，不必浪费搜索。

### 坐标系与安全规则
- 坐标系为归一化 [0, 1000]（左上角 0,0；右下角 1000,1000）。
- VICTORY 是 battle_result。出现右下「离开」时，用当前按钮文字中心换算归一化坐标，标准布局约 (879,920)，距底边约 8%。DEFEAT 时暂停交给玩家。
- BD2 箱庭交互优先级与固定坐标（极其重要，不要猜错）：
  0. **先判断是否为强制教学蒙版**：如果全屏压暗、只高亮唯一一张卡片/按钮或出现**白色手指指针（👉/👆）**指向某处，这是**强制教学锁定**（此时 `<` 返回键无效），**必须直接点击高亮区域/白手指指向的目标中心**，绝不要点左上角 `<`！只有在**非压暗教学状态**下误入背包/伙伴菜单或路人 NPC 闲聊聚焦模式，才点击左上角 `<` 返回键（约 `50~108, 55~70`）退出。
  1. **高度优先自动寻路**：右上角主线任务栏**第二行白色任务名文字**按当前画面的文字中心定位，标准布局约 **`(835, 185)`**（**切勿点高了误触顶部 `y≈65` 的背包/伙伴图标！**）。只要没有匹配当前主线的黑底互动文字条，或刚点过互动却没推进，**优先点当前帧已看清的任务文字自动寻路**，避免原地反复跟无关物件互动！
  2. **明确主线互动**：当画面浮现与当前主线一致的「黑底椭圆条 + 黄色菱形 + 白色文字」互动选项（如 `◆ 德温士兵尸体`、`◆ 魔石?`）且尚未重复失败时，点击该文字条中心；或者只要右下角固定交互槽位 **`(683, 785)`** 亮起**白色感叹号 `(!)` / 手掌 `🖐️` / 对话 `...` / 放下 `⬇️`** 图标，必须点击 **`(683, 785)`** 激活交互（右侧 `855, 785` 是冲刺靴子绝不是交互或放下键）。
  3. 顺序解谜机关（`scene="puzzle"`）：注意观察**左上角小地图的黄色/橙色圆形范围圈**确定解谜方位，不要反复点右上角寻路；**点击雕像本体只会走过去、不会激活**——只要走到雕像旁且 `(683, 785)` 亮起感叹号 `(!)`，必须先点 `(683, 785)` 启动，再点下一只雕像走过去！**激活成功标志**：切勿把白猫本身的白色材质当成已点亮，真正点对后该雕像上方会**一直亮着发绿光的白色气泡 + 绿色圆圈 `⭕`（绿眼睛）**，头上没绿圈就说明未激活，绿圈全消失说明已重置！**前缀重置规律**：若第 1 只成功（头顶一直亮绿圈 `⭕`）、第 2 只失败重置，下一轮必须先重按已确认的第 1 只，再试未排除的第 3 只！搬运挡路木桶：点 `(683, 785)` 举起 → 点开阔空地移动 → 再点 `(683, 785)` 放下 → 点可见任务文字自动寻路。跳过/转场等待设为 `1.0` 秒。
- 地图小地图、货币和任务栏仍在时，角色短台词会自行消失，等待即可。只有看见剧情工具栏上的跳过双箭头才点。误入消耗品页只点左上返回。
- 普通地图遇到带箱盖、锁扣的未开宝箱，点箱体走近；角色贴箱且手掌亮起时交互一次。箱子已开、受阻或要求钥匙时继续主线；挂灯和场景木箱不作为拾取目标。
- 剧情偏好：{story_mode}（skip 表示尽量跳过剧情，read 表示正常推进）。
- 战斗偏好：{battle_mode}（auto 表示普通小怪可自动开打，pause 表示布阵即交给玩家）。
- **严禁消费红线**：任何抽卡、商店购买、消费钻石、分解装备界面，必须返回 `scene: "shop_or_gacha"` 与 `action: "pause_for_human"`。
- 需要玩家调整站位、打高难 Boss 或手动解谜时返回 `pause_for_human`，在 `pause_reason` 说明。只有机关线索或解法写入 `guide_note`；普通按钮的坐标只对当前画面有效。

### 严格输出单个 JSON 对象
{{
  "scene": "dialogue | quest_map | battle_prep | battle_running | battle_result | popup | puzzle | shop_or_gacha | unknown",
  "thought": "简述你对当前局面的判断",
  "confidence": 0.95,
  "action": "click | long_press | swipe | wait | pause_for_human",
  "x": 500,
  "y": 500,
  "x2": null,
  "y2": null,
  "duration_ms": 0,
  "wait_sec": 1.0,
  "pause_reason": "",
  "guide_note": "不超过 250 字的可执行攻略要点，供本地模型接下来几步继续参考（没有则留空）"
}}"""


class DeepSeekExpertClient:
    """
    对接 DeepSeek API（deepseek-flash + 联网搜索）的专家客户端。
    注意：该 Session 保留 `trust_env = True`，以便在有代理环境下正常访问公网 API。
    """

    def __init__(self, config: CUAConfig) -> None:
        self.config = config
        self.session = requests.Session()
        # 访问公网 https://api.deepseek.com，遵循系统网络/代理环境
        self.session.trust_env = True

        # 费用与频次护栏计数器
        self.search_calls: int = 0
        self.expert_calls: int = 0
        self._last_expert_ts: float = 0.0

    @property
    def is_configured(self) -> bool:
        """检查是否开启了专家功能且配置了有效 API Key。"""
        return bool(
            self.config.enable_expert
            and self.config.deepseek_api_key
            and not self.config.deepseek_api_key.startswith("your_")
        )

    def _headers(self) -> dict[str, str]:
        return {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.config.deepseek_api_key}",
        }

    def check_health(self) -> Tuple[bool, str]:
        """
        检测 DeepSeek API 鉴权与目标模型（deepseek-flash）是否可用。
        注意：绝不在返回信息中泄露 API Key。
        """
        if not self.is_configured:
            return False, "未配置 DEEPSEEK_API_KEY 或已禁用专家模式"

        url = f"{self.config.deepseek_base_url}/models"
        try:
            resp = self.session.get(url, headers=self._headers(), timeout=15)
            if resp.status_code == 401:
                return False, "DeepSeek API Key 无效或无权限（HTTP 401）"
            resp.raise_for_status()
            models = [m.get("id", "") for m in resp.json().get("data", [])]
            if self.config.deepseek_model in models:
                return True, f"DeepSeek API 连通正常，已确认模型 {self.config.deepseek_model}"
            return (
                True,
                f"DeepSeek API 鉴权成功（可用模型示例: {models[:8]}；当前配置: {self.config.deepseek_model}）",
            )
        except Exception as exc:  # noqa: BLE001
            return False, f"DeepSeek API 连通检测失败：{exc}"

    @staticmethod
    def _build_targeted_bd2_query(query: str) -> str:
        """
        构造定向检索《棕色尘埃2》高信噪比中文攻略站（GameKee / 巴哈姆特）的搜索词，
        避免泛搜返回无关的角色配队或广告贴。
        """
        base = query.strip()
        # 若关键词未包含游戏名，自动补上“棕色尘埃2”
        if "棕色" not in base and "brown dust" not in base.lower() and "bd2" not in base.lower():
            base = f"棕色尘埃2 {base}"
        # 若用户/模型未手动写 site:，优先定向到 GameKee 与巴哈姆特
        if "site:" not in base.lower():
            targeted = f"site:gamekee.com OR site:forum.gamer.com.tw {base}"
            return targeted[:126]
        return base[:126]

    def search_guide(self, query: str, ori_question: str = "") -> Tuple[bool, str]:
        """
        使用 DeepSeek 联网搜索查询《棕色尘埃2》主线攻略。

        策略：
        1. 优先调用 `POST /v1/tools/search` 定向检索 GameKee / 巴哈姆特（高信噪比、~0.4s）；
        2. 若定向站无结果，自动回退一次通用中文搜索；
        3. 若独立搜索端点不可用，回退到 `deepseek-flash` + `deepseek_web_search` 总结攻略。
        """
        if not self.is_configured:
            return False, "未启用 DeepSeek，无法联网搜索"

        if self.config.max_search_calls > 0 and self.search_calls >= self.config.max_search_calls:
            return (
                False,
                f"已达到单次运行最大联网搜索上限 ({self.config.max_search_calls} 次)",
            )

        clean_query = query.strip()[:120]
        if not clean_query:
            return False, "搜索关键词为空"

        self.search_calls += 1

        # 路径 1：先定向搜 GameKee / 巴哈姆特，若无命中再回退泛搜
        search_url = f"{self.config.deepseek_base_url}/v1/tools/search"
        targeted_query = self._build_targeted_bd2_query(clean_query)
        candidate_queries = [targeted_query]
        if targeted_query != clean_query:
            candidate_queries.append(clean_query)

        for q_try in candidate_queries:
            try:
                resp = self.session.post(
                    search_url,
                    headers=self._headers(),
                    json={
                        "query": q_try,
                        "count": 5,
                        "ori_question": ori_question[:200] if ori_question else clean_query,
                        "need_content": False,
                    },
                    timeout=20,
                )
                if resp.status_code == 200:
                    data = resp.json()
                    items = (
                        data.get("results")
                        or data.get("data")
                        or data.get("items")
                        or []
                    )
                    if isinstance(items, list) and items:
                        lines = []
                        for idx, item in enumerate(items[:4], start=1):
                            title = str(item.get("title", "")).strip()
                            snippet = str(
                                item.get("summary") or item.get("snippet") or ""
                            ).strip()
                            if title or snippet:
                                lines.append(f"{idx}. {title}: {snippet[:220]}")
                        if lines:
                            return True, "\n".join(lines)[:900]
            except Exception:  # noqa: BLE001 - 失败时平滑尝试下一候选或回退
                continue

        # 路径 2：回退到 deepseek-flash + 服务端 deepseek_web_search 工具总结攻略
        chat_url = f"{self.config.deepseek_base_url}/chat/completions"
        try:
            resp = self.session.post(
                chat_url,
                headers=self._headers(),
                json={
                    "model": self.config.deepseek_model,
                    "temperature": 0.1,
                    "max_tokens": 500,
                    "tools": [{"type": "deepseek_web_search"}],
                    "messages": [
                        {
                            "role": "system",
                            "content": "你是《棕色尘埃2》主线攻略助手。请优先检索 GameKee Wiki 与巴哈姆特哈啦板的准确攻略，用 3~5 条极简中文要点回答通关/解谜顺序或密码，不要废话。",
                        },
                        {
                            "role": "user",
                            "content": f"搜索主题：{clean_query}\n具体问题：{ori_question or clean_query}",
                        },
                    ],
                },
                timeout=self.config.deepseek_timeout_sec,
            )
            resp.raise_for_status()
            content = (resp.json()["choices"][0]["message"].get("content") or "").strip()
            return True, content[:900]
        except Exception as exc:  # noqa: BLE001
            return False, f"DeepSeek 联网搜索失败：{exc}"

    def can_consult_expert(self, now: Optional[float] = None) -> Tuple[bool, str]:
        """检查是否满足专家调用次数上限与冷却时间要求。"""
        if not self.is_configured:
            return False, "未配置或已禁用 DeepSeek 专家"
        if self.config.max_expert_calls > 0 and self.expert_calls >= self.config.max_expert_calls:
            return (
                False,
                f"已达到单次运行最大云端专家求助次数上限 ({self.config.max_expert_calls} 次)",
            )
        current = time.monotonic() if now is None else now
        elapsed = current - self._last_expert_ts
        if self._last_expert_ts > 0 and elapsed < self.config.min_expert_interval_sec:
            remain = self.config.min_expert_interval_sec - elapsed
            return False, f"云端专家冷却中（剩余 {remain:.1f}s）"
        return True, "ok"

    def consult_expert(
        self,
        pil_img: Image.Image,
        history_text: str,
        local_decision: Optional[ActionDecision] = None,
        question: str = "",
        guide_notes: str = "",
        auto_search_query: str = "",
    ) -> ActionDecision:
        """
        将当前游戏截图和本地模型的困惑升级给 DeepSeek Flash（原生 Vision + 联网搜索）。

        参数：
            auto_search_query: 若非空（例如解谜试错超限时），会先快速调 `/v1/tools/search`
                               查到中文攻略后再一并喂给 DeepSeek Flash 看图定位，
                               避免服务端工具与严格 JSON 输出混在同一轮偶尔产生空回复。
        """
        allowed, reason = self.can_consult_expert()
        if not allowed:
            # 如果仅仅是处于短冷却期（例如还剩 0.6s），直接等待冷却结束即可，绝不要大动干戈暂停叫人工
            if "冷却中" in reason and self._last_expert_ts > 0:
                remain = max(
                    0.0,
                    self.config.min_expert_interval_sec
                    - (time.monotonic() - self._last_expert_ts),
                )
                if 0.0 < remain <= self.config.min_expert_interval_sec + 1.0:
                    time.sleep(remain)
                    allowed, reason = self.can_consult_expert()
            if not allowed:
                return ActionDecision(
                    scene=local_decision.scene if local_decision else "unknown",
                    thought=f"无法升级至 DeepSeek 专家：{reason}",
                    confidence=0.0,
                    action="pause_for_human",
                    pause_reason=f"本地模型不确定且{reason}，已暂停等待人工处理",
                    source="guardrail",
                )

        # 若明确传入了攻略搜索词（典型场景：本地模型解谜试错多次失败），先跑轻量搜索拿攻略
        fetched_guide = ""
        if auto_search_query:
            ok_s, summary = self.search_guide(auto_search_query, question)
            if ok_s and summary:
                fetched_guide = summary

        self.expert_calls += 1
        self._last_expert_ts = time.monotonic()

        data_url = encode_image_to_data_url(
            pil_img,
            max_width=self.config.expert_image_max_width,
            quality=self.config.expert_jpeg_quality,
        )

        # 汇总发给专家的上下文信息
        local_summary = "无"
        if local_decision is not None:
            local_summary = (
                f"scene={local_decision.scene}, action={local_decision.action}, "
                f"confidence={local_decision.confidence:.2f}, thought={local_decision.thought}"
            )

        merged_guide = "\n".join(
            part for part in (fetched_guide, guide_notes) if part
        ).strip()

        user_text = (
            f"【求助原因/问题】\n{question or '本地模型对当前画面拿不准或连续操作无进展'}\n\n"
            f"【本地 Qwen4 刚才的判断】\n{local_summary}\n\n"
            f"【最近操作记录】\n{history_text or '暂无'}\n\n"
            f"【已检索到的攻略参考】\n{merged_guide or '暂无'}\n\n"
            "请结合下方截图与攻略（若是机关解谜，请在 guide_note 里写清楚完整顺序与每个机关的大致位置/坐标），"
            "严格只输出单个合法 JSON 对象指导下一步动作："
        )

        messages = [
            {
                "role": "system",
                "content": _build_expert_system_prompt(
                    self.config.story_mode, self.config.battle_mode
                ),
            },
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": user_text},
                    {"type": "image_url", "image_url": {"url": data_url}},
                ],
            },
        ]

        url = f"{self.config.deepseek_base_url}/chat/completions"

        # 注意：DeepSeek API 规定 tools 与 response_format=json_object 不能同时传（否则返回 400 Bad Request）。
        # 因此：
        # - 已通过独立 Search API 拿到攻略时：不挂 tools，启用 response_format=json_object（最稳）；
        # - 未提前搜攻略时：先挂 deepseek_web_search（不传 response_format），若解析失败则自动无 tools + json_object 兜底。
        use_tools_first = not bool(fetched_guide)
        raw_text = ""
        try:
            payload = {
                "model": self.config.deepseek_model,
                "temperature": 0.1,
                "max_tokens": 4096,
                "messages": messages,
            }
            if use_tools_first:
                payload["tools"] = [{"type": "deepseek_web_search"}]
            else:
                payload["response_format"] = {"type": "json_object"}

            resp = self.session.post(
                url,
                headers=self._headers(),
                json=payload,
                timeout=self.config.deepseek_timeout_sec,
            )
            resp.raise_for_status()
            raw_text = (resp.json()["choices"][0]["message"].get("content") or "").strip()
            decision = parse_decision_json(raw_text, source="deepseek_expert")

            # 若挂载服务端搜索工具时偶尔返回非 JSON 或空文本，自动做一次不带 tools 的纯 JSON 兜底
            if use_tools_first and decision.confidence == 0.0 and decision.action == "pause_for_human":
                fallback_payload = {
                    "model": self.config.deepseek_model,
                    "temperature": 0.1,
                    "max_tokens": 4096,
                    "response_format": {"type": "json_object"},
                    "messages": messages,
                }
                resp2 = self.session.post(
                    url,
                    headers=self._headers(),
                    json=fallback_payload,
                    timeout=self.config.deepseek_timeout_sec,
                )
                resp2.raise_for_status()
                raw_text2 = (resp2.json()["choices"][0]["message"].get("content") or "").strip()
                decision = parse_decision_json(raw_text2, source="deepseek_expert")

            # 如果搜索到了攻略但专家忘记写进 guide_note，自动保留精简攻略供本地模型使用
            if fetched_guide and not decision.guide_note:
                decision.guide_note = fetched_guide[:500]
            return decision
        except Exception as exc:  # noqa: BLE001
            return ActionDecision(
                scene="unknown",
                thought=f"调用 DeepSeek Flash 专家接口失败：{exc}",
                confidence=0.0,
                action="pause_for_human",
                pause_reason=f"云端 DeepSeek 专家请求异常（{exc}），已安全暂停",
                guide_note=fetched_guide[:500] if fetched_guide else "",
                source="deepseek_expert",
                raw_text=raw_text,
            )
