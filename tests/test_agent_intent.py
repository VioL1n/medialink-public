import json
from unittest.mock import AsyncMock

import pytest
from medialink.agent_intent import AgentIntent
from medialink.core import Problem
from medialink.llm import NamingLLM


async def test_agent_turn_preserves_omitted_conditions_and_explicit_removal():
    context = {"title": "示例", "year": 2022, "season": 2, "stage": "resources",
               "filters": {"max_gb": 30, "quality": "4K", "strict": ["max_gb", "quality"]}}
    message = "换成第 3 到 5 集，只要 1080P，不限文件大小"
    result = {"action": "refine", "episodes": [3, 4, 5],
              "filters": {"quality": "1080P", "max_gb": None, "strict": ["quality"]}}
    llm = NamingLLM(None, None)
    llm._complete = AsyncMock(return_value="```json\n" + json.dumps(result) + "\n```")
    intent = await llm.agent_intent(message, context)
    assert intent.model_dump(exclude_unset=True) == result
    assert llm._complete.await_args.args[1] == {"text": message, "context": context}
    assert llm._complete.await_args.kwargs == {"agent": True}


def test_intent_supports_selection_and_size_limit_default():
    intent = AgentIntent(action="ingest", index=2, directory="  电影 ", filters={"max_gb": 5})
    assert intent.model_dump(exclude_unset=True) == {
        "action": "ingest", "index": 2, "directory": "电影", "filters": {"max_gb": 5, "strict": ["max_gb"]}}
    intent = AgentIntent(action="search", filters={"max_gb": 5, "strict": [], "source": "torbt"})
    assert intent.filters.strict == []
    assert AgentIntent(action="select", index=4).model_dump(exclude_unset=True) == {"action": "select", "index": 4}


@pytest.mark.parametrize("content", [
    "plain text", "{}", "[]", '{"action":"confirm"}', '{"action":"search","action":"ingest"}',
    '{"action":"ingest","link":"https://115.com/s/secret"}',
    '{"action":"ingest","directory":"../secret"}', '{"action":"ingest","directory":"/115/secret"}',
    '{"action":"search","title":"magnet:?xt=secret"}', '{"action":"search","title":" "}',
    '{"action":"select","index":0}', '{"action":"select","index":true}', '{"action":"select","index":"1"}',
    '{"action":"refine","episodes":[0]}', '{"action":"refine","season":-1}',
    '{"action":"refine","filters":{"kind":"torrent"}}', '{"action":"refine","filters":{"source":"secret"}}',
    '{"action":"refine","filters":{"quality":"unknown"}}', '{"action":"refine","filters":{"max_gb":NaN}}',
    '{"action":"refine","filters":{"strict":["password"]}}', '{"action":"refine","filters":{"strict":["kind"]}}',
    '{"action":"refine","filters":{"chinese":1}}', '{"action":"refine","filters":{"secret":true}}',
])
async def test_agent_rejects_untrusted_outputs_without_echo(content):
    llm = NamingLLM(None, None)
    llm._complete = AsyncMock(return_value=content)
    with pytest.raises(Problem) as error:
        await llm.agent_intent("找电影", {})
    assert error.value.code == 502 and "secret" not in error.value.message
