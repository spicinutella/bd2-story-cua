"""
config.py — BD2 主线剧情 CUA 全局配置与数据结构定义。

该模块负责：
1. 从项目根目录的 `.env` 文件与系统环境变量加载连接参数（不依赖 python-dotenv）；
2. 定义 `CUAConfig`（运行参数）与 `ActionDecision`（本地模型/专家模型统一动作格式）。
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

# 项目根目录（当前文件所在目录）
PROJECT_ROOT = Path(__file__).resolve().parent

def _safe_exists(path: Path) -> bool:
    """安全判断路径是否存在，避免在沙盒或受限权限目录下抛出 PermissionError。"""
    try:
        return path.exists()
    except OSError:
        return False


def resolve_default_mfabd2_root() -> Path:
    """
    自动探测 MFABD2 安装目录，用于复用其自带的 PaddleOCR 模型资源。
    优先顺序：环境变量 MFABD2_ROOT -> ~/Applications/MFABD2 -> /Applications/MFABD2。
    """
    env_root = os.environ.get("MFABD2_ROOT", "").strip()
    if env_root:
        return Path(env_root).expanduser()

    candidates = [
        Path.home() / "Applications" / "MFABD2",
        Path("/Applications/MFABD2"),
    ]
    for candidate in candidates:
        if _safe_exists(candidate):
            return candidate
    # 若本机未安装 MFABD2（或当前沙盒无权访问），则返回默认用户目录占位，后续 OCR 快路径会自动静默降级
    return candidates[0]


def _parse_bool_env(name: str, default: bool) -> bool:
    """将常见布尔环境变量（1/true/yes/on vs 0/false/no/off）解析为 bool。"""
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


# MFABD2 默认安装路径（跨机器自动探测，不再硬编码用户名目录）
DEFAULT_MFABD2_ROOT = resolve_default_mfabd2_root()


def load_dotenv_file(env_path: Optional[Path] = None) -> dict[str, str]:
    """
    轻量读取 `.env` 文件中的 KEY=VALUE 项，返回字典且不覆盖已有的系统环境变量。
    """
    target = env_path or (PROJECT_ROOT / ".env")
    loaded: dict[str, str] = {}
    if not target.exists():
        return loaded

    for raw_line in target.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        # 跳过空行与注释行
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        # 去除首尾成对引号（兼容 "xxx" 或 'xxx' 写法）
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        loaded[key] = value
        # 仅在系统环境变量未显式设置时注入默认值
        os.environ.setdefault(key, value)
    return loaded


@dataclass
class CUAConfig:
    """CUA 主循环与各模块的集中配置。"""

    # === 1. 本地 oMLX (Qwen4-35B-A3B VLM) 配置 ===
    omlx_base_url: str = "http://127.0.0.1:1109/v1"
    omlx_api_key: str = field(default="", repr=False)  # 本地 oMLX 已配置免 Key，留空即可
    omlx_model: str = "Qwen4-35B-A3B-Uncensored-MLX-AD-4bit"
    omlx_timeout_sec: float = 45.0
    omlx_temperature: float = 0.1
    omlx_max_tokens: int = 220  # 常规步仅生成动作所需字段
    omlx_enable_thinking: bool = False  # 常规对话/寻路关闭长思维链，保持 2~4 秒快节奏
    omlx_puzzle_enable_thinking: bool = True  # 仅在需要判断机关顺序、反馈或停滞时开启深度思考
    omlx_puzzle_max_tokens: int = 2048  # 深思步单独限额，耗尽时仍可无思考重试
    omlx_puzzle_timeout_sec: float = 120.0  # 解谜深度思考模式放宽单步超时时间
    omlx_send_thinking_kwarg: bool = True  # 是否向后端发送 chat_template_kwargs.enable_thinking（非 oMLX/vLLM 后端可设为 False）

    # === 2. 云端 DeepSeek Flash（联网搜索 + 专家升级）配置 ===
    deepseek_base_url: str = "https://api.deepseek.com"
    deepseek_api_key: str = field(default="", repr=False)
    deepseek_model: str = "deepseek-flash"
    deepseek_timeout_sec: float = 60.0
    enable_expert: bool = True  # 是否启用专家模型
    max_expert_calls: int = 0  # 单次运行专家求助总次数上限（0 表示不限制，仅靠冷却防高频刷屏）
    max_search_calls: int = 0  # 单次运行联网搜索总次数上限（0 表示不限制）
    min_expert_interval_sec: float = 10.0  # 两次专家调用最小冷却间隔（秒），防止异常死循环连刷

    # === 3. PlayCover MaaTools 配置 ===
    playcover_address: str = "127.0.0.1:1717"
    playcover_bundle_id: str = "com.neowizgames.game.browndust2ios"

    # === 4. 游戏策略配置 ===
    story_mode: str = "skip"  # "skip": 尽量点跳过；"read": 仅推进对话不强跳
    battle_mode: str = "auto"  # "auto": 小怪自动开打，战败/Boss暂停；"pause": 进布阵就暂停
    enable_fast_path: bool = True  # 是否启用本地 PaddleOCR 毫秒级快路径
    dry_run: bool = False  # True 时只截屏、决策与画准星，不真正点击游戏

    # === 5. 图像压缩、双图对比与循环节奏 ===
    image_max_width: int = 960  # 当前帧等比缩放，16:9 对应 960x540
    jpeg_quality: int = 78  # 当前帧 JPEG 压缩质量
    enable_dual_frame_compare: bool = True  # 保留旧总开关；关闭时任何模式都只发当前帧
    prev_image_max_width: int = 480  # 上一帧只作变化参考，点击仍以当前帧为准
    prev_jpeg_quality: int = 65  # 上一帧参考图 JPEG 质量
    step_interval_sec: float = 1.0  # 每次点击后等待画面响应的基础间隔（秒）
    skip_wait_sec: float = 1.0  # 跳过剧情/弹窗/转场时的等待上限（秒）
    keep_recent_screenshots: int = 50  # 滚动保留最近多少步的截图，超出自动删除旧图
    max_steps: int = 0  # 最大执行步数，0 表示不限制直到手动退出或暂停
    history_window: int = 8  # 常规场景只带近期动作，避免重复上下文

    # === 6. 护栏、解谜试错与停滞检测阈值 ===
    escalate_confidence_threshold: float = 0.65  # 常规场景低于该置信度自动升级请教 DeepSeek
    puzzle_escalate_confidence_threshold: float = 0.40  # 解谜场景放宽阈值，先让本地模型大胆穷举试错
    puzzle_history_window: int = 40  # 除最近动作外，另传完整的机关状态备忘
    max_local_puzzle_attempts: int = 36  # 本地 Qwen4 穷举解谜预算（覆盖 3^3=27 步及走位/提示余量），超限再叫 DeepSeek
    max_puzzle_total_steps: int = 60  # 查攻略后累计超过总步数仍未解开，安全暂停交由人工
    stuck_mse_threshold: float = 12.0  # 64x36 灰度帧均方误差低于此值视为画面几乎未动
    stuck_escalate_steps: int = 2  # 连续停滞几步先请教专家
    stuck_pause_steps: int = 4  # 连续停滞几步强制暂停交由人工
    max_same_click_repeats: int = 3  # 连续点同一坐标区域几次触发防死循环保护
    same_click_radius_norm: float = 25.0  # 归一化坐标 0~1000 内视为“同一位置”的半径

    # === 7. 路径与攻略库配置 ===
    mfabd2_root: Path = field(default_factory=resolve_default_mfabd2_root)
    runs_dir: Path = field(default_factory=lambda: PROJECT_ROOT / "runs")
    knowledge_builtin_path: Path = field(
        default_factory=lambda: PROJECT_ROOT / "knowledge" / "story_puzzles.json"
    )
    knowledge_learned_path: Path = field(
        default_factory=lambda: PROJECT_ROOT / "knowledge" / "learned_puzzles.json"
    )
    enable_knowledge_base: bool = True  # 是否启用本地全章节解谜攻略库毫秒级查表

    # 新配置放在末尾，旧代码按位置构造 CUAConfig 时仍能沿用原有字段顺序。
    dual_frame_mode: str = "adaptive"  # adaptive 按解谜/停滞选图，always 总是附上可用上一帧，off 关闭
    fast_skip_delay_sec: float = 0.40  # 点 SKIP 后留时间显示跳过确认框
    fast_confirm_delay_sec: float = 0.55  # 确认跳过后留时间完成转场
    dialogue_click_delay_sec: float = 0.45  # 普通对话翻页后的短等待
    save_fast_wait_screenshots: bool = False  # 等待仍写 trace，默认省略重复截图
    expert_image_max_width: int = 1280  # 云端解决疑难画面时保留原有截图细节
    expert_jpeg_quality: int = 82  # 专家截图的压缩质量独立于本地快速模式
    enable_field_chests: bool = True  # 普通地图顺路拾取可见宝箱
    enable_quick_explore: bool = True  # 任务栏快速探索与详情页自动进行

    enable_auto_puzzle: bool = True
    enable_web_search: bool = True
    enable_guide_learning: bool = True

    # 自定义专家的连接和凭据独立于主模型和内置 DeepSeek。空密钥表示不发送认证头。
    expert_provider: str = "deepseek"  # deepseek 或 openai（兼容 Chat Completions）
    expert_base_url: str = ""
    expert_model: str = ""
    expert_api_key: str = field(default="", repr=False)

    @classmethod
    def from_env(cls, env_path: Optional[Path] = None) -> "CUAConfig":
        """从 `.env` 与当前进程环境变量构建 `CUAConfig` 实例。"""
        load_dotenv_file(env_path)
        return cls(
            omlx_base_url=os.environ.get("OMLX_BASE_URL", "http://127.0.0.1:1109/v1").rstrip("/"),
            omlx_api_key=os.environ.get("OMLX_API_KEY", ""),
            omlx_model=os.environ.get("OMLX_MODEL", "Qwen4-35B-A3B-Uncensored-MLX-AD-4bit"),
            omlx_send_thinking_kwarg=_parse_bool_env("OMLX_SEND_THINKING_KWARG", True),
            omlx_enable_thinking=_parse_bool_env("OMLX_ENABLE_THINKING", False),
            omlx_puzzle_enable_thinking=_parse_bool_env("OMLX_PUZZLE_ENABLE_THINKING", True),
            deepseek_base_url=os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com").rstrip("/"),
            deepseek_api_key=os.environ.get("DEEPSEEK_API_KEY", ""),
            deepseek_model=os.environ.get("DEEPSEEK_MODEL", "deepseek-flash"),
            expert_provider=os.environ.get("EXPERT_PROVIDER", "deepseek").strip().lower(),
            expert_base_url=os.environ.get("EXPERT_BASE_URL", "").strip().rstrip("/"),
            expert_model=os.environ.get("EXPERT_MODEL", "").strip(),
            expert_api_key=os.environ.get("EXPERT_API_KEY", "").strip(),
            playcover_address=os.environ.get("PLAYCOVER_ADDRESS", "127.0.0.1:1717"),
            playcover_bundle_id=os.environ.get("PLAYCOVER_BUNDLE_ID", "com.neowizgames.game.browndust2ios"),
            mfabd2_root=resolve_default_mfabd2_root(),
        )


@dataclass
class ActionDecision:
    """
    主模型、专家模型与快路径统一使用的决策输出结构。

    坐标统一采用 [0, 1000] 归一化坐标系：
    - 左上角为 (0, 0)
    - 右下角为 (1000, 1000)
    这样无论发给模型的图缩放到什么尺寸，执行层都能精准映射到游戏窗口分辨率。
    """

    scene: str = "unknown"  # 当前画面分类，如 dialogue / quest_map / battle_prep / shop_or_gacha
    thought: str = ""  # 模型对当前画面的简短推理说明
    confidence: float = 0.0  # 决策置信度 [0.0, 1.0]
    action: str = "wait"  # click | long_press | swipe | wait | web_search | ask_expert | pause_for_human
    x: Optional[float] = None  # 主目标点归一化 X 坐标 (0~1000)
    y: Optional[float] = None  # 主目标点归一化 Y 坐标 (0~1000)
    x2: Optional[float] = None  # 滑动终点归一化 X 坐标（仅 swipe 使用）
    y2: Optional[float] = None  # 滑动终点归一化 Y 坐标（仅 swipe 使用）
    duration_ms: int = 0  # 长按或滑动持续时长（毫秒）
    wait_sec: float = 1.0  # wait 动作等待时长（秒）
    search_query: str = ""  # web_search 动作的搜索关键词
    question: str = ""  # ask_expert 动作向专家提出的问题
    pause_reason: str = ""  # pause_for_human 时给玩家看的暂停原因
    guide_note: str = ""  # DeepSeek 查攻略或专家回复后附带的精简要点（会存入短期记忆）
    puzzle_state: str = ""  # 解谜结构化备忘（记录已知正确前缀、已排除失败分支、当前亮灯进度与回放计划）
    source: str = "local"  # 兼容旧回放，所有专家模型均使用历史标记 "deepseek_expert"
    raw_text: str = ""  # 原始模型回复文本，便于排查日志
    fast_path_rule: str = ""  # 记录命中的本地规则，执行层据此选择等待时间

    def to_summary_dict(self) -> dict:
        """导出为简洁字典，用于写入 trace.jsonl 与构造历史上下文。"""
        result = {
            "source": self.source,
            "scene": self.scene,
            "action": self.action,
            "x": self.x,
            "y": self.y,
            "x2": self.x2,
            "y2": self.y2,
            "confidence": round(self.confidence, 3),
            "thought": self.thought,
            "pause_reason": self.pause_reason,
            "search_query": self.search_query,
            "guide_note": self.guide_note,
            "puzzle_state": self.puzzle_state,
        }
        if self.fast_path_rule:
            result["fast_path_rule"] = self.fast_path_rule
        # 仅在解析失败或置信度为 0 时记录前 300 字原始回复，便于快速排障
        if self.confidence == 0.0 and self.raw_text:
            result["raw_preview"] = self.raw_text[:300]
        return result
