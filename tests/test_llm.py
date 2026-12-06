import pytest

from heisenhound.llm import LLMError, OpenAICompatLLM, ScriptedLLM, explanation, extract_diff

DIFF = "--- a/x.py\n+++ b/x.py\n@@ -1 +1 @@\n-a\n+b\n"


def test_extract_diff_fenced():
    text = f"Here you go:\n```diff\n{DIFF}```\nThis waits instead of sleeping."
    assert extract_diff(text) == DIFF
    assert explanation(text) == "Here you go:\n\nThis waits instead of sleeping."


def test_extract_diff_unfenced_and_missing():
    assert extract_diff("Sure.\n" + DIFF) == DIFF
    assert extract_diff("I cannot do that.") == ""
    assert extract_diff("```python\nprint(1)\n```") == ""


def test_extract_diff_skips_non_diff_fence():
    text = f"```python\nx = 1\n```\n```diff\n{DIFF}```"
    assert extract_diff(text) == DIFF


def test_scripted_llm_order_and_exhaustion():
    llm = ScriptedLLM(["one", "two"])
    assert llm.complete("s", "u1") == "one"
    assert llm.complete("s", "u2") == "two"
    assert llm.prompts == [("s", "u1"), ("s", "u2")] and llm.calls == 2 and llm.prompt_tokens > 0
    with pytest.raises(LLMError):
        llm.complete("s", "u3")


def test_openai_compat_parses_usage(monkeypatch):
    class Resp:
        status_code = 200
        text = ""

        def json(self):
            return {"choices": [{"message": {"content": "hi"}}],
                    "usage": {"prompt_tokens": 11, "completion_tokens": 3}}

    seen = {}

    def fake_post(url, json, headers, timeout):
        seen.update(url=url, model=json["model"], auth=headers["Authorization"])
        return Resp()

    monkeypatch.setattr("heisenhound.llm.httpx.post", fake_post)
    llm = OpenAICompatLLM("https://api.example.com/v1/", "k", "m")
    assert llm.complete("s", "u") == "hi"
    assert seen == {"url": "https://api.example.com/v1/chat/completions", "model": "m", "auth": "Bearer k"}
    assert (llm.prompt_tokens, llm.completion_tokens, llm.calls) == (11, 3, 1)


def test_llm_pick_from_shortlist_orders_by_llm_then_shortlist_then_rest():
    from heisenhound.agent import llm_pick_from_shortlist
    from heisenhound.config import CAUSE_LABELS
    llm = ScriptedLLM(["concurrency, timing, environment"])
    ranked = llm_pick_from_shortlist(llm, "TimeoutError", ["timing", "network", "concurrency"])
    assert ranked[:3] == ["concurrency", "timing", "environment"]
    assert ranked[3] == "network"                      # shortlist items the LLM skipped come next
    assert set(ranked) == set(CAUSE_LABELS) and len(ranked) == len(CAUSE_LABELS)
    assert "network" in llm.prompts[0][1] and "TimeoutError" in llm.prompts[0][1]
    # garbage answer: the SIE shortlist order is the fallback
    assert llm_pick_from_shortlist(ScriptedLLM(["??"]), "x", ["timing", "network", "concurrency"])[:3] == ["timing", "network", "concurrency"]


def test_llm_provider_sie_uses_sie_key_and_ignores_stale_openai_settings(tmp_path, monkeypatch):
    from heisenhound.config import SIE_LLM_BASE_URL, SIE_LLM_DEFAULT_MODEL, Settings
    for v in ("LLM_API_KEY", "LLM_BASE_URL", "LLM_MODEL", "CLAUDE_API_KEY", "GROQ_API_KEY",
              "SIE_LLM_BASE_URL", "SIE_LLM_MODEL"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("LLM_PROVIDER", "sie")
    monkeypatch.setenv("SIE_API_KEY", "sie-key")
    monkeypatch.setenv("LLM_BASE_URL", "https://api.openai.com/v1")  # typical stale .env values
    monkeypatch.setenv("LLM_MODEL", "gpt-4.1")
    monkeypatch.setenv("CLAUDE_API_KEY", "claude-key")
    s = Settings.from_env(dotenv=None)
    assert s.has_llm and s.claude_api_key == ""
    assert (s.llm_base_url, s.llm_api_key, s.llm_model) == (SIE_LLM_BASE_URL, "sie-key", SIE_LLM_DEFAULT_MODEL)
    monkeypatch.setenv("SIE_LLM_MODEL", "Qwen/Qwen3.5-4B")
    assert Settings.from_env(dotenv=None).llm_model == "Qwen/Qwen3.5-4B"


def test_llm_provider_sie_without_sie_key_is_not_configured(monkeypatch):
    from heisenhound.config import Settings
    for v in ("SIE_API_KEY", "CLAUDE_API_KEY", "GROQ_API_KEY", "LLM_API_KEY"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("LLM_PROVIDER", "sie")
    assert not Settings.from_env(dotenv=None).has_llm
