# BD2 主线解谜攻略资料库 (`knowledge/`)

本目录为 `bd2-story-cua` 提供**零延迟、可离线、可社区共建**的《棕色尘埃2》全章节解谜与密码知识库。

## 文件说明

- `story_puzzles.json`：随仓库共享的结构化攻略库，覆盖故事卡带 1~19 章、角色卡带与特别卡带的常见机关、密码与卡点排查。
- `learned_puzzles.json`（运行期自动生成，已加入 `.gitignore`）：当 CUA 遇到库中未收录的新解谜并调用 DeepSeek 联网查到攻略时，会自动沉淀到此文件；确认准确后可整理提 PR 合并进 `story_puzzles.json`。

## 贡献新攻略条目（PR 规范）

在 `story_puzzles.json` 的 `entries` 数组末尾新增对象即可：

```json
{
  "id": "spXX_short_unique_id",
  "pack": "故事卡带XX · 章节名",
  "puzzle_type": "sequence_devices | carry_obstacle | password | field_skill | navigation | boss_mechanic",
  "keywords": ["简体任务关键词", "繁體任務關鍵詞"],
  "solution": "50~150 字以内、模型可直接照着执行的具体步骤（如确切顺序、密码数字、前置条件）。",
  "verified": true
}
```

> 请仅提交经过实机验证的准确顺序、密码或排查方法，不要编造未确认的答案。
