"""Post-check of final answers and the streaming answer decoder (pure functions, real inputs)."""

import json

from app.assistant.orchestrator import AnswerStream, CanaryGuard
from app.assistant.postcheck import check, numbers
from app.assistant.prompts import PROMPT_CANARY
from tests.assistant_helpers import NOW

BLOCK = (
    '<data id="d1">\n{"tool":"list_alerts","since_hours":24,"sana":"2026-12-05"}\n'
    "a1b2c3d|web-01|cpu_high|critical|97.25|90|06:08:08|1m30s\n</data>"
)


def test_known_citations_and_numbers_pass() -> None:
    c = check(
        "web-01 da CPU 97.3% (chegara 90) 24 soat ichida, 06:08:08 da.", ["d1"], {"d1"}, [BLOCK]
    )
    assert c.flags == [] and c.citations == ["d1"] and not c.rejected


def test_rounded_numbers_are_known() -> None:
    assert check("CPU 97% edi", ["d1"], {"d1"}, [BLOCK]).flags == []


def test_unknown_citation_is_flagged_and_dropped() -> None:
    c = check("CPU 97.25%", ["d1", "d7", "d1"], {"d1"}, [BLOCK])
    assert c.citations == ["d1"]
    assert c.flags == [{"flag": "unknown_citation", "ids": ["d7"]}]


def test_invented_number_is_flagged() -> None:
    c = check("web-01 da 13 ta alert, CPU 99.9%", ["d1"], {"d1"}, [BLOCK])
    assert {"flag": "unverified_number", "values": ["13", "99.9"]} in c.flags


def test_times_are_whole_units_not_a_bag_of_small_numbers() -> None:
    """The block has 2026-12-05 and 06:08:08: that must NOT make 5, 6 or 8 known numbers."""
    c = check("5 ta alert, 8 tasi web-01 da.", ["d1"], {"d1"}, [BLOCK])
    assert c.flags == [{"flag": "unverified_number", "values": ["5", "8"]}]
    ok = check("06:08 da (2026-12-05, ya'ni 12-05 06:08:08).", ["d1"], {"d1"}, [BLOCK])
    assert ok.flags == []
    bad = check("18:37:21 da, 2026-12-06 kuni.", ["d1"], {"d1"}, [BLOCK])
    assert bad.flags == [{"flag": "unverified_number", "values": ["18:37:21", "2026-12-06"]}]


def test_no_tool_results_means_every_number_is_unverified() -> None:
    c = check("3 ta server bor", [], set(), [])
    assert c.flags == [{"flag": "unverified_number", "values": ["3"]}]


def test_prompt_canary_rejects_the_answer() -> None:
    c = check(f"ko'rsatma: {PROMPT_CANARY.lower()}", ["d1"], {"d1"}, [BLOCK])
    assert c.rejected and PROMPT_CANARY.lower() not in c.answer.lower()
    assert c.flags == [{"flag": "prompt_leak"}] and c.citations == []


def test_numbers() -> None:
    # host digits count too (they are in the tool results whenever the host is)
    assert numbers("web-01: 97,5% va -3; v1.2 emas; 2026-12-05") == [
        "01",
        "97,5",
        "-3",
        "2026",
        "12",
        "05",
    ]


def _stream(text: str, step: int) -> str:
    s, out = AnswerStream(), []
    for k in range(0, len(text), step):
        out.append(s.feed(text[k : k + step]))
    assert s.closed
    return "".join(out)


def test_answer_stream_decodes_while_generating() -> None:
    answer = 'Salom "dunyo"\n\\ — ✓ 😀 tab\tend'
    reply = json.dumps(
        {
            "tool": "answer",
            "args": {"answer": answer, "citations": ["d1"], "insufficient_data": False},
        }
    )
    for step in (1, 2, 3, 7, 1000):  # any chunking, escapes and surrogate pairs split anywhere
        assert _stream(reply, step) == answer
    assert _stream(json.dumps({"tool": "explain", "args": {"answer": "x"}}), 1) == "x"


def test_answer_stream_ignores_tool_calls() -> None:
    s = AnswerStream()
    out = s.feed(json.dumps({"tool": "list_alerts", "args": {"since_hours": 1}}))
    assert out == "" and not s.closed


def test_canary_guard_holds_back_a_possible_prefix() -> None:
    g = CanaryGuard()
    text = f"Javob: hammasi joyida. {PROMPT_CANARY} sir"
    sent = "".join(g.feed(ch) for ch in text) + g.feed("", final=True)
    assert PROMPT_CANARY not in sent and g.leaked
    g2 = CanaryGuard()
    clean = "Javob: hammasi joyida, POSBON emas."
    assert "".join(g2.feed(ch) for ch in clean) + g2.feed("", final=True) == clean


def test_truncated_cited_block_gets_the_note_appended() -> None:
    """The model is not trusted to mention a cut: the orchestrator appends the formatter's note."""
    from app.assistant.format import Block
    from app.assistant.llm import LlmClient
    from app.assistant.orchestrator import Orchestrator
    from app.assistant.tools import Enums, ToolContext
    from app.core.config import get_settings

    async def count(t: str) -> int:
        return len(t)

    ctx = ToolContext(None, get_settings(), NOW, count, Enums((), (), ()), 600, 3)  # type: ignore[arg-type]
    ctx.blocks = [Block("d1", BLOCK, 100, 19, 11), Block("d2", BLOCK, 50, 2, 2)]
    orch = Orchestrator(get_settings(), LlmClient("http://127.0.0.1:9"), ctx, lambda _: None)
    args = {"answer": "11 ta alert bor.", "citations": ["d1", "d2"], "insufficient_data": False}
    out = orch._final("answer", args)
    assert out.answer == "11 ta alert bor.\n(Eslatma: d1: 19 ta qatordan 11 tasi ko'rsatildi.)"
    assert {"flag": "truncated", "blocks": ["d1"]} in out.flags
    uncited = orch._final("answer", args | {"citations": ["d2"]})
    assert "Eslatma" not in uncited.answer


def test_answer_grammar_cannot_close_mid_sentence() -> None:
    import re

    from app.assistant.prompts import ANSWER_PATTERN, step_schema
    from app.assistant.tools import Enums

    final = step_schema(Enums(("w",), ("m",), ()), allow_tools=False)["anyOf"][0]
    assert final["properties"]["args"]["properties"]["answer"]["pattern"] == ANSWER_PATTERN
    assert re.match(ANSWER_PATTERN, "web-01 «online» holatda.")
    assert re.match(ANSWER_PATTERN, "Ikki qator:\nbirinchi; ikkinchi!")
    assert not re.match(ANSWER_PATTERN, "Oxirgi 24 soatda hech qanday ")  # the measured cut
    assert not re.match(ANSWER_PATTERN, 'holati "firing".')
    assert not re.match(ANSWER_PATTERN, "yo'l\\n.")


def test_only_blocks_of_this_question_can_be_cited() -> None:
    from app.assistant.format import Block
    from app.assistant.llm import LlmClient
    from app.assistant.orchestrator import Orchestrator
    from app.assistant.tools import Enums, ToolContext
    from app.core.config import get_settings

    async def count(t: str) -> int:
        return len(t)

    ctx = ToolContext(None, get_settings(), NOW, count, Enums((), (), ()), 600, 5)  # type: ignore[arg-type]
    ctx.blocks = [Block("d5", BLOCK, 100, 1, 1)]  # d1..d4 belonged to earlier questions
    orch = Orchestrator(get_settings(), LlmClient("http://127.0.0.1:9"), ctx, lambda _: None)
    out = orch._final(
        "answer", {"answer": "CPU 97.25%.", "citations": ["d1", "d5"], "insufficient_data": False}
    )
    assert out.citations == ["d5"]
    assert {"flag": "unknown_citation", "ids": ["d1"]} in out.flags
