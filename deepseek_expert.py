"""
专家模型客户端。兼容已有的 DeepSeek 配置和轨迹标记。
内置 DeepSeek 可选联网搜索。自定义 OpenAI 兼容视觉接口只收截图与上下文，
独立使用 EXPERT_* 连接参数，不共享主模型或 DeepSeek 的凭据。
"""

from __future__ import annotations

import time
from typing import Optional, Tuple
from urllib.parse import urlsplit

import requests
from PIL import Image

from config import ActionDecision, CUAConfig
from vlm_client import (
    MAP_SYSTEM_PROMPT, _extract_json_object, encode_image_to_data_url, map_feature_prompt,
    parse_decision_json,
)


def _build_expert_system_prompt(story_mode: str, battle_mode: str, *, field_chests=True, quick_explore=True,
                                web_search=True) -> str:
    """根据专家能力构造提示词。"""
    search_rules = """你同时拥有看图能力与服务端联网搜索工具（deepseek_web_search）：
- 如果画面涉及具体主线章节的机关解谜、隐藏物品位置或特定 Boss 机制，请先调用联网搜索查清中文攻略；
- 如果只是界面按钮定位或常规操作卡壳，直接看图给出精准坐标即可，不必浪费搜索。""" if web_search else "联网搜索已关闭，仅依靠当前截图和已提供的线索。"
    map_rules = map_feature_prompt(field_chests=field_chests, quick_explore=quick_explore)
    hand_condition = "只要" if field_chests else "确认目标是主线物件或机关，且"
    return f"""你是《棕色尘埃2 (Brown Dust 2)》主线剧情 CUA 的视觉决策顾问。
主模型在当前画面遇到了不确定情况、解谜卡关或连续操作无效，现向你求助。

{search_rules}

### 坐标系与安全规则
- 坐标系为归一化 [0, 1000]（左上角 0,0；右下角 1000,1000）。
- VICTORY 是 battle_result。出现右下「离开」时，用当前按钮文字中心换算归一化坐标，标准布局约 (879,920)，距底边约 8%。DEFEAT 时暂停交给玩家。
- BD2 箱庭交互优先级与固定坐标（极其重要，不要猜错）：
  0. **先判断是否为强制教学蒙版**：如果全屏压暗、只高亮唯一一张卡片/按钮或出现**白色手指指针（👉/👆）**指向某处，这是**强制教学锁定**（此时 `<` 返回键无效），**必须直接点击高亮区域/白手指指向的目标中心**，绝不要点左上角 `<`！只有在**非压暗教学状态**下误入背包/伙伴菜单或路人 NPC 闲聊聚焦模式，才点击左上角 `<` 返回键（约 `50~108, 55~70`）退出。
  1. **高度优先自动寻路**：右上角主线任务栏**第二行白色任务名文字**按当前画面的文字中心定位，标准布局约 **`(835, 185)`**（**切勿点高了误触顶部 `y≈65` 的背包/伙伴图标！**）。只要没有匹配当前主线的黑底互动文字条，或刚点过互动却没推进，**优先点当前帧已看清的任务文字自动寻路**，避免原地反复跟无关物件互动！
  2. **明确主线互动**：当画面浮现与当前主线一致的「黑底椭圆条 + 黄色菱形 + 白色文字」互动选项（如 `◆ 德温士兵尸体`、`◆ 魔石?`）且尚未重复失败时，点击该文字条中心；或者{hand_condition}右下角固定交互槽位 **`(683, 785)`** 亮起**白色感叹号 `(!)` / 手掌 `🖐️` / 对话 `...` / 放下 `⬇️`** 图标，必须点击 **`(683, 785)`** 激活交互（右侧 `855, 785` 是冲刺靴子绝不是交互或放下键）。
  3. 顺序解谜机关（`scene="puzzle"`）：注意观察**左上角小地图的黄色/橙色圆形范围圈**确定解谜方位，不要反复点右上角寻路；**点击雕像本体只会走过去、不会激活**——只要走到雕像旁且 `(683, 785)` 亮起感叹号 `(!)`，必须先点 `(683, 785)` 启动，再点下一只雕像走过去！**激活成功标志**：切勿把白猫本身的白色材质当成已点亮，真正点对后该雕像上方会**一直亮着发绿光的白色气泡 + 绿色圆圈 `⭕`（绿眼睛）**，头上没绿圈就说明未激活，绿圈全消失说明已重置！**前缀重置规律**：若第 1 只成功（头顶一直亮绿圈 `⭕`）、第 2 只失败重置，下一轮必须先重按已确认的第 1 只，再试未排除的第 3 只！搬运挡路木桶：点 `(683, 785)` 举起 → 点开阔空地移动 → 再点 `(683, 785)` 放下 → 点可见任务文字自动寻路。跳过/转场等待设为 `1.0` 秒。
- 地图小地图、货币和任务栏仍在时，角色短台词会自行消失，等待即可。只有看见剧情工具栏上的跳过双箭头才点。误入消耗品页只点左上返回。
- {map_rules}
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


_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


def _compatible_base_url(address: str) -> str:
    """与 macOS 的地址输入框一致，拒绝外网明文连接和嵌入式凭据。"""
    if any(c.isspace() or not c.isprintable() or c in "?#\\" for c in address):
        return ""
    try:
        parts = urlsplit(address)
        if (not parts.hostname or parts.username is not None or "%" in parts.netloc
                or parts.netloc.endswith(":") or parts.port == 0):
            return ""
        if parts.scheme != "https" and not (parts.scheme == "http" and parts.hostname in _LOCAL_HOSTS):
            return ""
    except ValueError:
        return ""
    path = parts.path.rstrip("/")
    for suffix in ("/chat/completions", "/models"):
        if path.endswith(suffix):
            path = path[:-len(suffix)].rstrip("/")
            break
    return parts._replace(path=path or "/v1").geturl()


def _require_success(response: requests.Response) -> None:
    # raise_for_status 不会拦截 3xx。禁止把截图或认证信息重发到重定向地址。
    if not 200 <= response.status_code < 300:
        raise requests.HTTPError(response=response)


def _failure(exc: Exception) -> str:
    # 异常、响应正文和请求地址都可能带用户配置的密钥，不直接输出。
    if isinstance(exc, requests.HTTPError) and exc.response is not None:
        status = exc.response.status_code
        if 300 <= status < 400:
            return "请填写重定向后的最终 API 地址"
        if status in (401, 403):
            return f"API Key 无效或无权限（HTTP {status}）"
        return f"HTTP {status}"
    if isinstance(exc, requests.Timeout):
        return "连接超时"
    if isinstance(exc, requests.RequestException):
        return "无法连接服务，请检查网络和地址"
    return "响应格式异常"


class DeepSeekExpertClient:
    """保留旧类名供现有调用使用。建立连接时固定专家地址和对应密钥。"""

    def __init__(self, config: CUAConfig) -> None:
        self.config = config
        self._deepseek = config.expert_provider == "deepseek"
        if self._deepseek:
            self._base = config.deepseek_base_url.rstrip("/")
            self._model = config.deepseek_model
            self._key = config.deepseek_api_key
        elif config.expert_provider == "openai":
            self._base = _compatible_base_url(config.expert_base_url)
            self._model = config.expert_model.strip()
            self._key = config.expert_api_key.strip()
        else:
            # 未知模式不能自动改投另一服务。
            self._base = self._model = self._key = ""
        self.session = requests.Session()
        try:
            self.session.trust_env = urlsplit(self._base).hostname not in _LOCAL_HOSTS
        except ValueError:
            self._base = ""
        # 防止 requests 自动从 .netrc 加载认证信息，覆盖用户指定的密钥。
        self.session.auth = lambda request: request

        self.search_calls: int = 0
        self.expert_calls: int = 0
        self._last_expert_ts: float = 0.0

    @property
    def is_configured(self) -> bool:
        return bool(
            self.config.enable_expert and self._base and self._model
            and self._model.isprintable() and (self._key or not self._deepseek)
            and not self._key.startswith("your_") and self._key.isprintable()
        )

    @property
    def _search_enabled(self) -> bool:
        return self._deepseek and self.config.enable_web_search

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self._key:
            headers["Authorization"] = f"Bearer {self._key}"
        return headers

    def _message(self, response: requests.Response) -> str:
        _require_success(response)
        message = response.json()["choices"][0]["message"]
        # 拒绝答复不能当成观察或动作，哪怕网关同时填入了 content。
        if message.get("refusal"):
            raise ValueError("模型拒绝回答")
        text = (message.get("content") or "").strip()
        # 某些代理把上游报错写进成功响应。不要让回显的认证信息进入轨迹或主模型上下文。
        if self._key and (f"Bearer {self._key}" in text or (len(self._key) >= 8 and self._key in text)):
            raise ValueError("服务返回了认证信息")
        return text

    def check_health(self) -> Tuple[bool, str]:
        """只读取模型目录，不上传图片，不做计费推理。"""
        if not self.is_configured:
            if self._deepseek:
                return False, "未配置 DEEPSEEK_API_KEY 或已禁用专家模式"
            return False, "专家模型未启用或配置无效，请检查服务类型、HTTPS 地址和模型 ID"

        try:
            resp = self.session.get(f"{self._base}/models", headers=self._headers(),
                                    timeout=15, allow_redirects=False)
            if not self._deepseek and resp.status_code in (404, 405):
                return True, "未提供 /models，沿用手填模型 ID。未验证鉴权和视觉能力"
            _require_success(resp)
            models = [m.get("id") for m in resp.json()["data"]]
            if self._model in models:
                return True, f"已找到专家模型 {self._model}，未测试图像输入"
            if self._deepseek:
                return True, f"DeepSeek API 鉴权成功，未在列表中找到 {self._model}"
            return False, "专家服务的模型列表中没有指定模型，请检查模型 ID"
        except Exception as exc:
            return False, f"专家服务检测失败：{_failure(exc)}"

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
        if not self._search_enabled:
            return False, "已关闭联网搜索"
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
        search_url = f"{self._base}/v1/tools/search"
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
                    timeout=20, allow_redirects=False,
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
        chat_url = f"{self._base}/chat/completions"
        try:
            resp = self.session.post(
                chat_url,
                headers=self._headers(),
                json={
                    "model": self._model,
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
                timeout=self.config.deepseek_timeout_sec, allow_redirects=False,
            )
            return True, self._message(resp)[:900]
        except Exception as exc:  # noqa: BLE001
            return False, f"DeepSeek 联网搜索失败：{_failure(exc)}"

    def can_consult_expert(self, now: Optional[float] = None) -> Tuple[bool, str]:
        """检查是否满足专家调用次数上限与冷却时间要求。"""
        if not self.is_configured:
            return False, "未配置或已禁用专家模型"
        if self.config.max_expert_calls > 0 and self.expert_calls >= self.config.max_expert_calls:
            return (
                False,
                f"已达到单次运行最大专家模型调用次数上限 ({self.config.max_expert_calls} 次)",
            )
        current = time.monotonic() if now is None else now
        elapsed = current - self._last_expert_ts
        if self._last_expert_ts > 0 and elapsed < self.config.min_expert_interval_sec:
            remain = self.config.min_expert_interval_sec - elapsed
            return False, f"专家模型冷却中（剩余 {remain:.1f}s）"
        return True, "ok"

    def inspect_map(self, image: Image.Image, prompt: str) -> Optional[dict]:
        """只复核单帧地图信息。冷却期间立即返回，不阻塞下一次本地识别。"""
        allowed, _ = self.can_consult_expert()
        if not allowed:
            return None
        try:
            image_url = encode_image_to_data_url(
                image, max_width=self.config.expert_image_max_width,
                quality=self.config.expert_jpeg_quality,
            )
            # 不带主线动作提示、历史、搜索工具或攻略查询。兼容接口只发必需字段。
            payload = {"model": self._model, "messages": [
                {"role": "system", "content": MAP_SYSTEM_PROMPT},
                {"role": "user", "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": image_url}},
                ]},
            ]}
            if self._deepseek:
                # 只需要单帧观察。默认推理会耗尽原先的 480 个 token，导致正文为空。
                # 保留主线专家原有的推理设置，兼容接口也不注入 DeepSeek 专用参数。
                payload.update(temperature=0, max_tokens=1024, thinking={"type": "disabled"},
                               response_format={"type": "json_object"})
            # 网络失败也占用一次调用和冷却时间，防止每帧重发。
            self.expert_calls += 1
            self._last_expert_ts = time.monotonic()
            response = self.session.post(
                f"{self._base}/chat/completions", headers=self._headers(), json=payload,
                timeout=self.config.deepseek_timeout_sec, allow_redirects=False,
            )
            text = self._message(response)
            # 即使截断的返回值恰好包含可解析的片段，也不能据此移动。
            if response.json()["choices"][0].get("finish_reason") == "length":
                return None
            data = _extract_json_object(text)
        except Exception:
            # 忽略服务错误及无效回复，不把原始错误或凭据写入运行记录。
            return None

        if not data or "action" in data or data.get("scene") not in ("field", "map", "packs", "loading"):
            return None
        confidence = data.get("confidence")
        if type(confidence) not in (float, int) or not 0 <= confidence <= 1:
            return None
        # 只传递可供本地复核的观察项，手掌和卡带图标必须由本地模板确认。
        observation = {"scene": data["scene"], "confidence": confidence}
        if data["scene"] == "map" and isinstance(data.get("area"), str):
            observation["area"] = data["area"]
        if data["scene"] == "field":
            for key in ("near_chest", "lit_gate", "dark_gate"):
                if isinstance(data.get(key), bool):
                    observation[key] = data[key]
            for key in ("minimap", "chest", "gate_ground", "walk"):
                xy = data.get(key)
                if (isinstance(xy, list) and len(xy) == 2
                        and all(type(v) in (float, int) and 0 <= v <= 1000 for v in xy)):
                    observation[key] = xy
        return observation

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
        将游戏截图和当前问题交给所选专家模型。

        参数：
            auto_search_query: 启用 DeepSeek 搜索且非空（例如解谜试错超限时），会先快速调 `/v1/tools/search`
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
                    thought=f"无法调用专家模型：{reason}",
                    confidence=0.0,
                    action="pause_for_human",
                    pause_reason=f"本地模型不确定且{reason}，已暂停等待人工处理",
                    source="guardrail",
                )

        # 若明确传入了攻略搜索词（典型场景：本地模型解谜试错多次失败），先跑轻量搜索拿攻略
        fetched_guide = ""
        if self._search_enabled and auto_search_query:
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
            f"【主模型刚才的判断】\n{local_summary}\n\n"
            f"【最近操作记录】\n{history_text or '暂无'}\n\n"
            f"【已检索到的攻略参考】\n{merged_guide or '暂无'}\n\n"
            "请结合下方截图与攻略（若是机关解谜，请在 guide_note 里写清楚完整顺序与每个机关的大致位置/坐标），"
            "严格只输出单个合法 JSON 对象指导下一步动作："
        )

        messages = [
            {
                "role": "system",
                "content": _build_expert_system_prompt(
                    self.config.story_mode, self.config.battle_mode,
                    field_chests=self.config.enable_field_chests, quick_explore=self.config.enable_quick_explore,
                    web_search=self._search_enabled,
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

        url = f"{self._base}/chat/completions"

        # 注意：DeepSeek API 规定 tools 与 response_format=json_object 不能同时传（否则返回 400 Bad Request）。
        # 因此：
        # - 已通过独立 Search API 拿到攻略时：不挂 tools，启用 response_format=json_object（最稳）；
        # - 未提前搜攻略时：先挂 deepseek_web_search（不传 response_format），若解析失败则自动无 tools + json_object 兜底。
        use_tools_first = self._search_enabled and not fetched_guide
        raw_text = ""
        try:
            # 兼容模式只传标准必需字段。部分视觉或推理端点不接受自定义温度、
            # max_tokens、response_format 或供应商专属搜索工具。
            payload = {"model": self._model, "messages": messages}
            if self._deepseek:
                payload.update(temperature=0.1, max_tokens=4096)
                if use_tools_first:
                    payload["tools"] = [{"type": "deepseek_web_search"}]
                else:
                    payload["response_format"] = {"type": "json_object"}

            resp = self.session.post(
                url,
                headers=self._headers(),
                json=payload,
                timeout=self.config.deepseek_timeout_sec, allow_redirects=False,
            )
            raw_text = self._message(resp)
            decision = parse_decision_json(raw_text, source="deepseek_expert")

            # 若挂载服务端搜索工具时偶尔返回非 JSON 或空文本，自动做一次不带 tools 的纯 JSON 兜底
            if use_tools_first and decision.confidence == 0.0 and decision.action == "pause_for_human":
                fallback_payload = {
                    "model": self._model,
                    "temperature": 0.1,
                    "max_tokens": 4096,
                    "response_format": {"type": "json_object"},
                    "messages": messages,
                }
                resp2 = self.session.post(
                    url,
                    headers=self._headers(),
                    json=fallback_payload,
                    timeout=self.config.deepseek_timeout_sec, allow_redirects=False,
                )
                decision = parse_decision_json(self._message(resp2), source="deepseek_expert")

            # 如果搜索到了攻略但专家忘记写进 guide_note，自动保留精简攻略供本地模型使用
            if fetched_guide and not decision.guide_note:
                decision.guide_note = fetched_guide[:500]
            return decision
        except Exception as exc:  # noqa: BLE001
            return ActionDecision(
                scene="unknown",
                thought=f"专家模型请求失败：{_failure(exc)}",
                confidence=0.0,
                action="pause_for_human",
                pause_reason=f"专家模型请求异常（{_failure(exc)}），已安全暂停",
                guide_note=fetched_guide[:500] if fetched_guide else "",
                source="deepseek_expert",
                raw_text=raw_text,
            )
