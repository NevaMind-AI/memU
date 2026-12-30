from memu_discord_bot.config import DEFAULT_DOCS
from memu_discord_bot.knowledge import KnowledgeBase, split_markdown, tokenize

DOC = """# memU

Intro text.

## Install

Run `pip install memu-cli` to install.

## Uninstall

Send the uninstall message to your agent.

## 配置

在 config.env 里设置嵌入模型。
"""


def test_split_markdown_by_heading():
    chunks = split_markdown(DOC, "README.md")
    assert [c.title for c in chunks] == ["memU", "Install", "Uninstall", "配置"]


def test_tokenize_handles_cjk_bigrams():
    assert "配置" in tokenize("怎么配置嵌入模型")


def test_search_ranks_matching_section_first():
    kb = KnowledgeBase(split_markdown(DOC, "README.md"))
    assert kb.search("how do I install memu-cli?")[0].title == "Install"
    assert kb.search("如何配置嵌入模型")[0].title == "配置"
    assert kb.search("???") == []


def test_search_respects_char_budget():
    kb = KnowledgeBase(split_markdown(DOC, "README.md"))
    assert len(kb.search("install uninstall memu", max_chars=10)) == 1


def test_default_docs_load_from_repo():
    kb = KnowledgeBase.from_paths(DEFAULT_DOCS)
    assert len(kb.chunks) > 10
    assert all("/zh/" not in c.source for c in kb.chunks)
