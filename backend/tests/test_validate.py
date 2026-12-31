"""静态校验与 finish 门禁：HTTP API seam 上的行为测试。

通过 ``create_app(..., model_factory=...)`` 注入脚本化假模型，驱动真实的
Agent 工具调用；断言只观察工具结果、时间线事件与运行状态。
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage

from app.agent import ScriptedChatModel

VALID_HTML = """<!doctype html>
<html lang="zh-CN">
  <head>
    <meta charset="utf-8" />
    <title>测试</title>
  </head>
  <body>
    <main id="app">hello</main>
  </body>
</html>
"""


def login(client: TestClient, password: str) -> None:
    response = client.post("/api/auth/login", json={"password": password})
    assert response.status_code == 204


def create_game(client: TestClient) -> str:
    response = client.post("/api/games")
    assert response.status_code == 201
    return response.json()["id"]


def send_message(client: TestClient, game_id: str, content: str) -> str:
    response = client.post(f"/api/games/{game_id}/messages", json={"content": content})
    assert response.status_code == 200, response.text
    return response.json()["runId"]


def wait_until_idle(client: TestClient, game_id: str, timeout: float = 30) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        response = client.get(f"/api/games/{game_id}")
        assert response.status_code == 200
        if response.json()["running"] is False:
            return
        time.sleep(0.02)
    raise AssertionError(f"游戏 {game_id} 的 run 超时未结束")


def tool_call(name: str, args: dict[str, Any], call_id: str) -> AIMessage:
    return AIMessage(
        content="",
        tool_calls=[{"name": name, "args": args, "id": call_id, "type": "tool_call"}],
    )


def read_events(tmp_path: Path, game_id: str) -> list[dict[str, Any]]:
    path = tmp_path / "data" / "games" / game_id / "events.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def tool_results(events: list[dict[str, Any]], name: str) -> list[str]:
    return [
        event.get("result", event.get("error", ""))
        for event in events
        if event["type"] == "tool.finished" and event["name"] == name
    ]


def events_for_run(
    events: list[dict[str, Any]], run_id: str
) -> list[dict[str, Any]]:
    return [event for event in events if event["runId"] == run_id]


def factory_for(responses: list[AIMessage]):
    def factory() -> ScriptedChatModel:
        return ScriptedChatModel(responses=responses)

    return factory


def test_validate_reports_missing_empty_and_invalid_index_html(
    make_client, password: str, tmp_path: Path
) -> None:
    responses = [
        tool_call("validate", {}, "call_validate_missing"),
        tool_call(
            "write_file", {"path": "index.html", "content": "  \n\t"}, "call_write_empty"
        ),
        tool_call("validate", {}, "call_validate_empty"),
        tool_call(
            "write_file",
            {"path": "index.html", "content": "<p>只有一段内容</p>"},
            "call_write_no_structure",
        ),
        tool_call("validate", {}, "call_validate_no_structure"),
        tool_call(
            "write_file",
            {"path": "index.html", "content": VALID_HTML},
            "call_write_valid",
        ),
        tool_call("validate", {}, "call_validate_valid"),
        tool_call("finish", {"summary": "已生成可玩的游戏。"}, "call_finish"),
    ]

    with make_client(model_factory=factory_for(responses)) as client:
        login(client, password)
        game_id = create_game(client)
        send_message(client, game_id, "做一个游戏")
        wait_until_idle(client, game_id)

        events = read_events(tmp_path, game_id)
        validate_results = tool_results(events, "validate")
        assert "index.html" in validate_results[0]
        assert "缺少" in validate_results[0]
        assert "index.html" in validate_results[1]
        assert "为空" in validate_results[1]
        assert "index.html" in validate_results[2]
        assert "基本 HTML 结构" in validate_results[2]
        assert validate_results[3].startswith("校验通过")

        finish_results = tool_results(events, "finish")
        assert finish_results and not finish_results[0].startswith("错误：")
        assert events[-1]["type"] == "run.finished"
        assert events[-1]["summary"] == "已生成可玩的游戏。"


def test_pure_chat_round_without_file_changes_finishes_with_fixed_summary(
    make_client, password: str, tmp_path: Path
) -> None:
    responses = [
        AIMessage(content="你希望这个游戏是什么风格？我可以先按经典街机风来做。")
    ]

    with make_client(model_factory=factory_for(responses)) as client:
        login(client, password)
        game_id = create_game(client)
        send_message(client, game_id, "我想做一个游戏，但还想先聊聊")
        wait_until_idle(client, game_id)

        events = read_events(tmp_path, game_id)
        assert not any(event["type"] == "run.failed" for event in events)
        assert not any(
            event["type"] == "tool.finished" and event["name"] == "finish"
            for event in events
        )
        finished = events[-1]
        assert finished["type"] == "run.finished"
        assert finished["summary"] == "本轮未改动游戏文件。"
        assert set(finished) == {"seq", "type", "runId", "summary"}


def test_finish_in_empty_game_skips_validation_and_uses_model_summary(
    make_client, password: str, tmp_path: Path
) -> None:
    responses = [
        tool_call("finish", {"summary": "这轮只聊了需求，还没开始写文件。"}, "call_finish")
    ]

    with make_client(model_factory=factory_for(responses)) as client:
        login(client, password)
        game_id = create_game(client)
        send_message(client, game_id, "先聊聊想法")
        wait_until_idle(client, game_id)

        events = read_events(tmp_path, game_id)
        assert tool_results(events, "validate") == []
        finish_results = tool_results(events, "finish")
        assert len(finish_results) == 1
        assert not finish_results[0].startswith("错误：")
        assert events[-1]["type"] == "run.finished"
        assert events[-1]["summary"] == "这轮只聊了需求，还没开始写文件。"


def test_read_only_round_finishes_without_validation(
    make_client, password: str, tmp_path: Path
) -> None:
    scripts = [
        [
            tool_call(
                "write_file",
                {"path": "index.html", "content": VALID_HTML},
                "call_write_index",
            ),
            tool_call("finish", {"summary": "已创建游戏。"}, "call_finish_create"),
        ],
        [
            tool_call("list_files", {}, "call_list"),
            tool_call("read_file", {"path": "index.html"}, "call_read"),
            AIMessage(content="看完了当前游戏文件，这轮只确认现状。"),
        ],
    ]

    def factory() -> ScriptedChatModel:
        return ScriptedChatModel(responses=scripts.pop(0))

    with make_client(model_factory=factory) as client:
        login(client, password)
        game_id = create_game(client)
        send_message(client, game_id, "先做一个游戏")
        wait_until_idle(client, game_id)
        run_id = send_message(client, game_id, "看看现在有哪些文件")
        wait_until_idle(client, game_id)

        run_events = events_for_run(read_events(tmp_path, game_id), run_id)
        assert run_events[-1]["type"] == "run.finished"
        assert run_events[-1]["summary"] == "本轮未改动游戏文件。"
        assert not any(
            event["type"] == "tool.finished"
            and event["name"] in {"validate", "finish"}
            for event in run_events
        )
        read_results = tool_results(run_events, "read_file")
        assert len(read_results) == 1
        assert "<!doctype html>" in read_results[0]


def test_failed_write_does_not_count_as_file_change(
    make_client, password: str, tmp_path: Path
) -> None:
    responses = [
        tool_call(
            "write_file",
            {"path": "notes.txt", "content": "不支持的文件类型"},
            "call_write_unsupported",
        ),
        AIMessage(content="这个文件类型不能写，我先说明一下。"),
    ]

    with make_client(model_factory=factory_for(responses)) as client:
        login(client, password)
        game_id = create_game(client)
        send_message(client, game_id, "写个说明文件")
        wait_until_idle(client, game_id)

        events = read_events(tmp_path, game_id)
        write_results = tool_results(events, "write_file")
        assert write_results and write_results[0].startswith("错误：")
        assert events[-1]["type"] == "run.finished"
        assert events[-1]["summary"] == "本轮未改动游戏文件。"


def test_finish_does_not_end_run_until_validation_passes(
    make_client, password: str, tmp_path: Path
) -> None:
    responses = [
        # 本轮成功写入了非法文件：finish 必须失败，并且本轮不能结束。
        tool_call(
            "write_file",
            {"path": "index.html", "content": "<p>只有一段内容</p>"},
            "call_write_invalid",
        ),
        tool_call("finish", {"summary": "第一次收尾。"}, "call_finish_blocked"),
        tool_call(
            "write_file",
            {"path": "index.html", "content": VALID_HTML},
            "call_write_valid",
        ),
        tool_call("finish", {"summary": "修复后收尾。"}, "call_finish_ok"),
    ]

    with make_client(model_factory=factory_for(responses)) as client:
        login(client, password)
        game_id = create_game(client)
        send_message(client, game_id, "做一个游戏")
        wait_until_idle(client, game_id)

        events = read_events(tmp_path, game_id)
        finish_results = tool_results(events, "finish")
        assert len(finish_results) == 2
        assert finish_results[0].startswith("错误：")
        assert "index.html" in finish_results[0]
        assert "基本 HTML 结构" in finish_results[0]
        assert not finish_results[1].startswith("错误：")

        # finish 失败后模型仍能继续写文件并再次 finish，run 才真正结束。
        blocked_finish = next(
            event
            for event in events
            if event["type"] == "tool.finished" and event["name"] == "finish"
        )
        later_writes = [
            event
            for event in events
            if event["type"] == "tool.started"
            and event["name"] == "write_file"
            and event["seq"] > blocked_finish["seq"]
        ]
        assert len(later_writes) == 1
        assert later_writes[0]["args"]["path"] == "index.html"

        finished = [event for event in events if event["type"] == "run.finished"]
        assert len(finished) == 1
        assert events[-1]["type"] == "run.finished"
        assert events[-1]["summary"] == "修复后收尾。"


def test_file_change_in_same_step_as_finish_still_requires_validation(
    make_client, password: str, tmp_path: Path
) -> None:
    # 模型把 finish 和写文件放在同一批工具调用里：即使 finish 先执行并成功，
    # 本轮随后发生的成功写入也必须让本轮无法跳过静态校验。
    batch = AIMessage(
        content="",
        tool_calls=[
            {
                "name": "finish",
                "args": {"summary": "已结束。"},
                "id": "call_finish_batch",
                "type": "tool_call",
            },
            {
                "name": "write_file",
                "args": {"path": "index.html", "content": "<p>缺少结构</p>"},
                "id": "call_write_batch",
                "type": "tool_call",
            },
        ],
    )
    responses = [batch, AIMessage(content="这轮先到这里。")]

    with make_client(model_factory=factory_for(responses)) as client:
        login(client, password)
        game_id = create_game(client)
        send_message(client, game_id, "同时收尾和写文件")
        wait_until_idle(client, game_id)

        events = read_events(tmp_path, game_id)
        assert not any(event["type"] == "run.finished" for event in events)
        assert events[-1]["type"] == "run.failed"


def test_deleting_only_entry_file_still_fails_validation(
    make_client, password: str, tmp_path: Path
) -> None:
    scripts = [
        [
            tool_call(
                "write_file",
                {"path": "index.html", "content": VALID_HTML},
                "call_write_index",
            ),
            tool_call("finish", {"summary": "已创建游戏。"}, "call_finish_create"),
        ],
        [
            tool_call("delete_file", {"path": "index.html"}, "call_delete_index"),
            tool_call("finish", {"summary": "删除了入口文件。"}, "call_finish_delete"),
            AIMessage(content="这轮就先到这里。"),
        ],
    ]

    def factory() -> ScriptedChatModel:
        return ScriptedChatModel(responses=scripts.pop(0))

    with make_client(model_factory=factory) as client:
        login(client, password)
        game_id = create_game(client)
        send_message(client, game_id, "先做一个游戏")
        wait_until_idle(client, game_id)
        run_id = send_message(client, game_id, "把入口文件删掉")
        wait_until_idle(client, game_id)

        run_events = events_for_run(read_events(tmp_path, game_id), run_id)
        finish_results = tool_results(run_events, "finish")
        assert len(finish_results) == 1
        assert finish_results[0].startswith("错误：")
        assert "index.html" in finish_results[0]
        assert not any(event["type"] == "run.finished" for event in run_events)
        assert run_events[-1]["type"] == "run.failed"
        assert not (tmp_path / "data" / "games" / game_id / "index.html").exists()


def test_validate_flags_external_resources_only_at_reference_positions(
    make_client, password: str, tmp_path: Path
) -> None:
    external_html = """<!doctype html>
<html lang="zh-CN">
  <head>
    <meta charset="utf-8" />
    <title>外部资源</title>
    <link rel="stylesheet" href="css/style.css" />
  </head>
  <body>
    <!-- 注释里的 https://example.com/html-comment 不是资源引用 -->
    <p>文字里的 https://example.com/text 不是资源引用。</p>
    <img src="//cdn.example.com/pixel.png" alt="" />
    <script src="https://cdn.example.com/lib.js"></script>
    <script type="module" src="js/app.js"></script>
  </body>
</html>
"""
    external_css = """@import "https://cdn.example.com/real-import.css";
/* @import "https://example.com/css-comment.css"; url(//example.com/x.png) */
body {
  background: url(//cdn.example.com/bg.png);
  content: "https://example.com/css-string";
}
"""
    external_js = """// import x from "https://cdn.example.com/js-comment.js";
import dep from "https://cdn.example.com/dep.js";
const label = "https://example.com/js-string";
const later = import("//cdn.example.com/lazy.js");
"""
    responses = [
        tool_call(
            "write_file",
            {"path": "index.html", "content": external_html},
            "call_write_index",
        ),
        tool_call(
            "write_file",
            {"path": "css/style.css", "content": external_css},
            "call_write_css",
        ),
        tool_call(
            "write_file", {"path": "js/app.js", "content": external_js}, "call_write_js"
        ),
        tool_call("validate", {}, "call_validate_external"),
        tool_call(
            "write_file", {"path": "index.html", "content": VALID_HTML}, "call_fix_index"
        ),
        tool_call(
            "write_file",
            {"path": "css/style.css", "content": "body { margin: 0; }\n"},
            "call_fix_css",
        ),
        tool_call(
            "write_file",
            {"path": "js/app.js", "content": "console.log('ok');\n"},
            "call_fix_js",
        ),
        tool_call("validate", {}, "call_validate_fixed"),
        tool_call("finish", {"summary": "已移除外部资源。"}, "call_finish"),
    ]

    with make_client(model_factory=factory_for(responses)) as client:
        login(client, password)
        game_id = create_game(client)
        send_message(client, game_id, "做一个游戏")
        wait_until_idle(client, game_id)

        events = read_events(tmp_path, game_id)
        validate_results = tool_results(events, "validate")
        first = validate_results[0]
        assert first.startswith("错误：")
        # HTML 属性、CSS @import/url()、JS 静态与动态 import 都被识别。
        for expected in (
            "https://cdn.example.com/lib.js",
            "//cdn.example.com/pixel.png",
            "https://example.com/css-comment.css",
        ):
            if expected == "https://example.com/css-comment.css":
                # CSS 注释里的 @import 只是注释，不能被当成外链。
                assert expected not in first
            else:
                assert expected in first
        assert "//cdn.example.com/bg.png" in first
        assert "https://cdn.example.com/real-import.css" in first
        assert "https://cdn.example.com/dep.js" in first
        assert "//cdn.example.com/lazy.js" in first
        # 注释与普通文本中的 URL 不是资源引用。
        for not_external in (
            "https://example.com/html-comment",
            "https://example.com/text",
            "https://example.com/css-string",
            "https://cdn.example.com/js-comment.js",
            "https://example.com/js-string",
            "//example.com/x.png",
        ):
            assert not_external not in first, not_external

        assert validate_results[1].startswith("校验通过")
        finish_results = tool_results(events, "finish")
        assert finish_results and not finish_results[0].startswith("错误：")
        assert events[-1]["type"] == "run.finished"


SYNTAX_HTML = """<!doctype html>
<html lang="zh-CN">
  <head>
    <meta charset="utf-8" />
    <title>语法</title>
  </head>
  <body>
    <main id="app"></main>
    <script type="module" src="js/module.js"></script>
    <script src="js/classic.js"></script>
    <script type="module">const topLevelInline = await Promise.resolve(2);</script>
    <script>const inlineClassic = ;</script>
  </body>
</html>
"""

MODULE_JS = 'import "./helper.js";\nconst topLevel = await Promise.resolve(1);\n'


def test_validate_checks_js_syntax_with_module_and_classic_rules(
    make_client, password: str, tmp_path: Path
) -> None:
    responses = [
        tool_call(
            "write_file", {"path": "index.html", "content": SYNTAX_HTML}, "call_write_index"
        ),
        tool_call(
            "write_file", {"path": "js/module.js", "content": MODULE_JS}, "call_write_module"
        ),
        tool_call(
            "write_file",
            {"path": "js/classic.js", "content": "const broken = ;\n"},
            "call_write_classic",
        ),
        tool_call(
            "write_file",
            {"path": "js/unreferenced.js", "content": 'import "./helper.js";\n'},
            "call_write_unreferenced",
        ),
        tool_call("validate", {}, "call_validate_syntax"),
        tool_call(
            "edit_file",
            {
                "path": "index.html",
                "old_string": "const inlineClassic = ;",
                "new_string": "const inlineClassic = 1;",
            },
            "call_fix_inline",
        ),
        tool_call(
            "write_file",
            {"path": "js/classic.js", "content": "console.log('ok');\n"},
            "call_fix_classic",
        ),
        tool_call(
            "write_file",
            {"path": "js/unreferenced.js", "content": "console.log('ok');\n"},
            "call_fix_unreferenced",
        ),
        tool_call("validate", {}, "call_validate_syntax_fixed"),
        tool_call("finish", {"summary": "语法已修复。"}, "call_finish"),
    ]

    with make_client(model_factory=factory_for(responses)) as client:
        login(client, password)
        game_id = create_game(client)
        send_message(client, game_id, "检查脚本语法")
        wait_until_idle(client, game_id)

        events = read_events(tmp_path, game_id)
        validate_results = tool_results(events, "validate")
        first = validate_results[0]
        assert first.startswith("错误：")
        # 经典脚本（外部引用与内联）的语法错误被报告。
        assert "js/classic.js" in first
        assert "js/unreferenced.js" in first
        assert "index.html" in first and "内联" in first
        assert first.count("JavaScript 语法错误") >= 3
        # module 脚本（外部引用与内联）按 .mjs 检查，不应被按 classic 误判。
        assert "js/module.js" not in first
        assert "topLevelInline" not in first

        assert validate_results[1].startswith("校验通过")
        finish_results = tool_results(events, "finish")
        assert finish_results and not finish_results[0].startswith("错误：")
        assert events[-1]["type"] == "run.finished"


def test_validate_reports_readable_error_when_node_is_unavailable(
    make_client, password: str, tmp_path: Path, monkeypatch
) -> None:
    inline_html = VALID_HTML.replace(
        '<main id="app">hello</main>',
        '<main id="app">hello</main>\n    <script>console.log(1);</script>',
    )
    responses = [
        tool_call(
            "write_file", {"path": "index.html", "content": inline_html}, "call_write"
        ),
        tool_call("validate", {}, "call_validate_no_node"),
        # 移除脚本后不再需要 Node，校验可以通过并结束本轮。
        tool_call(
            "edit_file",
            {
                "path": "index.html",
                "old_string": "<script>console.log(1);</script>",
                "new_string": "",
            },
            "call_remove_script",
        ),
        tool_call("finish", {"summary": "已移除脚本。"}, "call_finish"),
    ]

    monkeypatch.setenv("PATH", "")
    with make_client(model_factory=factory_for(responses)) as client:
        login(client, password)
        game_id = create_game(client)
        send_message(client, game_id, "在没有 Node 的环境检查")
        wait_until_idle(client, game_id)

        events = read_events(tmp_path, game_id)
        validate_results = tool_results(events, "validate")
        assert validate_results[0].startswith("错误：")
        assert "Node" in validate_results[0]
        finish_results = tool_results(events, "finish")
        assert finish_results and not finish_results[0].startswith("错误：")
        assert events[-1]["type"] == "run.finished"
