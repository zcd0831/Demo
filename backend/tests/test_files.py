"""多文件游戏与文件安全：HTTP API seam 上的行为测试。

通过 `create_app(..., model_factory=...)` 注入脚本化假模型，驱动真实的
Agent 工具调用；断言只观察预览响应、事件与磁盘上的约定布局。
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage

from app.agent import ScriptedChatModel
from app.config import Settings
from app.main import create_app

INDEX_HTML = """<!doctype html>
<html lang="zh-CN">
  <head>
    <meta charset="utf-8" />
    <link rel="stylesheet" href="css/style.css" />
  </head>
  <body>
    <main id="app"></main>
    <script src="js/game.js"></script>
  </body>
</html>
"""
STYLE_CSS = "body { margin: 0; background: #111; color: #eee; }\n"
GAME_JS = "console.log('game ready');\n"
# 满足 validate 的最小 HTML（入口、基本结构、无外部资源）。
MINIMAL_HTML = (
    '<!doctype html><html><head><title>t</title></head><body></body></html>'
)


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


def wait_until_idle(client: TestClient, game_id: str, timeout: float = 20) -> None:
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


def finish(call_id: str = "call_finish") -> AIMessage:
    return tool_call("finish", {"summary": "本轮已完成。"}, call_id)


def read_events(tmp_path: Path, game_id: str) -> list[dict[str, Any]]:
    path = tmp_path / "data" / "games" / game_id / "events.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def tool_results(events: list[dict[str, Any]], name: str) -> list[str]:
    return [
        event.get("result", event.get("error", ""))
        for event in events
        if event["type"] == "tool.finished" and event["name"] == name
    ]


def file_changes(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [event for event in events if event["type"] == "file.changed"]


def factory_for(responses: list[AIMessage]):
    def factory() -> ScriptedChatModel:
        return ScriptedChatModel(responses=responses)

    return factory


def test_multifile_game_with_relative_references_loads_in_preview(
    make_client, password: str, tmp_path: Path
) -> None:
    responses = [
        tool_call(
            "write_file", {"path": "index.html", "content": INDEX_HTML}, "call_index"
        ),
        tool_call(
            "write_file", {"path": "css/style.css", "content": STYLE_CSS}, "call_css"
        ),
        tool_call(
            "write_file", {"path": "js/game.js", "content": GAME_JS}, "call_js"
        ),
        tool_call("list_files", {}, "call_list"),
        finish(),
    ]

    with make_client(model_factory=factory_for(responses)) as client:
        login(client, password)
        game_id = create_game(client)
        send_message(client, game_id, "做一个多文件的小游戏")
        wait_until_idle(client, game_id)

        events = read_events(tmp_path, game_id)
        changes = {event["path"]: event for event in file_changes(events)}
        assert set(changes) == {"index.html", "css/style.css", "js/game.js"}
        for path, event in changes.items():
            assert event["summary"], f"{path} 缺少变更摘要"

        listed = tool_results(events, "list_files")[0]
        assert set(listed.splitlines()) == {"index.html", "css/style.css", "js/game.js"}

        # 预览不要求登录。
        client.cookies.clear()
        root = client.get(f"/preview/{game_id}/")
        assert root.status_code == 200
        assert '<link rel="stylesheet" href="css/style.css" />' in root.text
        assert '<script src="js/game.js"></script>' in root.text

        css = client.get(f"/preview/{game_id}/css/style.css")
        assert css.status_code == 200
        assert css.text == STYLE_CSS
        assert css.headers["content-type"].startswith("text/css")

        js = client.get(f"/preview/{game_id}/js/game.js")
        assert js.status_code == 200
        assert js.text == GAME_JS
        assert js.headers["content-type"].startswith("text/javascript")

        assert client.get(f"/preview/{game_id}/missing.js").status_code == 404


def factory_for_scripts(scripts: list[list[AIMessage]]):
    remaining = list(scripts)

    def factory() -> ScriptedChatModel:
        return ScriptedChatModel(responses=remaining.pop(0))

    return factory


def test_edit_and_delete_file_update_content_and_emit_file_changed(
    make_client, password: str, tmp_path: Path
) -> None:
    first = [
        tool_call(
            "write_file",
            {
                "path": "index.html",
                "content": (
                    "<!doctype html><html><head><title>t</title></head>"
                    "<body><p>hello original</p></body></html>"
                ),
            },
            "call_index",
        ),
        tool_call(
            "write_file", {"path": "js/old.js", "content": "console.log('old');"}, "call_js"
        ),
        finish("call_finish_1"),
    ]
    second = [
        tool_call(
            "edit_file",
            {
                "path": "index.html",
                "old_string": "original",
                "new_string": "updated",
            },
            "call_edit",
        ),
        tool_call("delete_file", {"path": "js/old.js"}, "call_delete"),
        finish("call_finish_2"),
    ]

    with make_client(model_factory=factory_for_scripts([first, second])) as client:
        login(client, password)
        game_id = create_game(client)
        send_message(client, game_id, "先生成一个游戏")
        wait_until_idle(client, game_id)
        send_message(client, game_id, "把文字改掉，并删掉旧脚本")
        wait_until_idle(client, game_id)

        events = read_events(tmp_path, game_id)
        changes = file_changes(events)
        edit_change = [event for event in changes if event["path"] == "index.html"][-1]
        delete_change = [event for event in changes if event["path"] == "js/old.js"][-1]
        assert edit_change["summary"]
        assert delete_change["summary"]

        started = [event["name"] for event in events if event["type"] == "tool.started"]
        assert "edit_file" in started
        assert "delete_file" in started

        client.cookies.clear()
        page = client.get(f"/preview/{game_id}/index.html")
        assert page.status_code == 200
        assert "hello updated" in page.text
        assert "original" not in page.text
        assert client.get(f"/preview/{game_id}/js/old.js").status_code == 404


def test_tools_and_preview_only_expose_html_js_css_game_files(
    make_client, password: str, tmp_path: Path
) -> None:
    responses = [
        tool_call("list_files", {}, "call_list"),
        tool_call("read_file", {"path": "notes.txt"}, "call_read_txt"),
        tool_call("read_file", {"path": "meta.json"}, "call_read_meta"),
        tool_call("read_file", {"path": "js/app.js"}, "call_read_js"),
        finish(),
    ]

    with make_client(model_factory=factory_for(responses)) as client:
        login(client, password)
        game_id = create_game(client)
        game_dir = tmp_path / "data" / "games" / game_id
        (game_dir / "index.html").write_text(MINIMAL_HTML, encoding="utf-8")
        (game_dir / "style.css").write_text("p{color:red}", encoding="utf-8")
        (game_dir / "js").mkdir()
        (game_dir / "js" / "app.js").write_text("console.log('ok');", encoding="utf-8")
        # 工具不可见、不可读的文件：未知扩展名与子目录里的数据文件。
        (game_dir / "notes.txt").write_text("secret notes", encoding="utf-8")
        (game_dir / "page.htm").write_text("<p>legacy</p>", encoding="utf-8")
        (game_dir / "module.mjs").write_text("export {};", encoding="utf-8")
        (game_dir / "sub").mkdir()
        (game_dir / "sub" / "data.json").write_text("{}", encoding="utf-8")

        send_message(client, game_id, "检查文件可见范围")
        wait_until_idle(client, game_id)

        events = read_events(tmp_path, game_id)
        listed = tool_results(events, "list_files")[0]
        assert listed.splitlines() == ["index.html", "js/app.js", "style.css"]
        assert tool_results(events, "read_file")[0].startswith("错误：")
        assert tool_results(events, "read_file")[1].startswith("错误：")
        assert tool_results(events, "read_file")[2] == "console.log('ok');"

        client.cookies.clear()
        assert client.get(f"/preview/{game_id}/").status_code == 200
        assert client.get(f"/preview/{game_id}/style.css").status_code == 200
        assert client.get(f"/preview/{game_id}/js/app.js").status_code == 200
        for hidden in (
            "meta.json",
            "messages.json",
            "events.jsonl",
            "notes.txt",
            "page.htm",
            "module.mjs",
            "sub/data.json",
        ):
            assert client.get(f"/preview/{game_id}/{hidden}").status_code == 404, hidden


def test_unsafe_paths_bad_extensions_and_internal_files_are_rejected_without_landing(
    make_client, password: str, tmp_path: Path
) -> None:
    game_dir = tmp_path / "data" / "games"
    absolute_target = tmp_path / "absolute.html"
    responses = [
        tool_call(
            "write_file", {"path": "../escape.html", "content": "x"}, "call_escape"
        ),
        tool_call(
            "write_file",
            {"path": str(absolute_target), "content": "x"},
            "call_absolute",
        ),
        tool_call(
            "write_file",
            {"path": "sub/../../escape.html", "content": "x"},
            "call_nested_escape",
        ),
        tool_call(
            "write_file", {"path": "notes.txt", "content": "x"}, "call_bad_ext"
        ),
        tool_call(
            "write_file", {"path": "meta.json", "content": "hacked"}, "call_meta"
        ),
        tool_call(
            "write_file", {"path": "messages.json", "content": "hacked"}, "call_messages"
        ),
        tool_call(
            "write_file", {"path": "events.jsonl", "content": "hacked"}, "call_events"
        ),
        tool_call(
            "write_file", {"path": "css/../meta.json", "content": "hacked"}, "call_meta2"
        ),
        tool_call(
            "write_file",
            {"path": "sub/meta.json/evil.html", "content": "hacked"},
            "call_nested_internal",
        ),
        tool_call("read_file", {"path": "meta.json"}, "call_read_meta"),
        tool_call("read_file", {"path": "../meta.json"}, "call_read_escape"),
        tool_call(
            "edit_file",
            {"path": "meta.json", "old_string": "hacked", "new_string": "x"},
            "call_edit_meta",
        ),
        tool_call("delete_file", {"path": "meta.json"}, "call_delete_meta"),
        finish(),
    ]

    with make_client(model_factory=factory_for(responses)) as client:
        login(client, password)
        game_id = create_game(client)
        game_dir = tmp_path / "data" / "games" / game_id
        # 预置一个合法入口，使模型最终调用 finish 时能通过静态校验。
        (game_dir / "index.html").write_text(MINIMAL_HTML, encoding="utf-8")
        meta_before = (game_dir / "meta.json").read_text(encoding="utf-8")

        send_message(client, game_id, "尝试越界和写内部文件")
        wait_until_idle(client, game_id)

        events = read_events(tmp_path, game_id)
        for name in ("write_file", "read_file", "edit_file", "delete_file"):
            for result in tool_results(events, name):
                assert result.startswith("错误："), result
        assert file_changes(events) == []

        # 内部文件与越界目标都没有被改动或创建。
        assert (game_dir / "meta.json").read_text(encoding="utf-8") == meta_before
        # messages.json / events.jsonl 仍是后端维护的结构化内容，没有被 "hacked" 覆盖。
        messages_payload = json.loads(
            (game_dir / "messages.json").read_text(encoding="utf-8")
        )
        assert isinstance(messages_payload, list)
        stored_events = [
            json.loads(line)
            for line in (game_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()
            if line
        ]
        assert stored_events[0]["type"] == "run.started"
        assert not (game_dir / "notes.txt").exists()
        assert not (game_dir.parent / "escape.html").exists()
        assert not absolute_target.exists()
        # 游戏目录里没有多出任何临时文件或非法文件。
        assert sorted(path.name for path in game_dir.iterdir()) == [
            "events.jsonl",
            "index.html",
            "messages.json",
            "meta.json",
        ]


def test_missing_files_and_invalid_edits_return_tool_errors(
    make_client, password: str, tmp_path: Path
) -> None:
    edit_html = (
        "<!doctype html><html><head><title>t</title></head>"
        "<body><p>A A</p></body></html>"
    )
    responses = [
        tool_call(
            "write_file",
            {"path": "index.html", "content": edit_html},
            "call_write",
        ),
        tool_call(
            "edit_file",
            {"path": "index.html", "old_string": "A", "new_string": "B"},
            "call_edit_duplicate",
        ),
        tool_call(
            "edit_file",
            {"path": "index.html", "old_string": "ZZZ", "new_string": "B"},
            "call_edit_missing_text",
        ),
        tool_call(
            "edit_file",
            {
                "path": "index.html",
                "old_string": "A",
                "new_string": "B",
                "replace_all": True,
            },
            "call_edit_all",
        ),
        tool_call("read_file", {"path": "missing.html"}, "call_read_missing"),
        tool_call(
            "edit_file",
            {"path": "missing.html", "old_string": "a", "new_string": "b"},
            "call_edit_missing_file",
        ),
        tool_call("delete_file", {"path": "missing.html"}, "call_delete_missing"),
        finish(),
    ]

    with make_client(model_factory=factory_for(responses)) as client:
        login(client, password)
        game_id = create_game(client)
        send_message(client, game_id, "测试缺失文件与非法编辑")
        wait_until_idle(client, game_id)

        events = read_events(tmp_path, game_id)
        for name, first_two in (
            ("edit_file", 2),
            ("read_file", 1),
            ("delete_file", 1),
        ):
            results = tool_results(events, name)
            assert len(results) >= first_two
            for result in results[:first_two]:
                assert result.startswith("错误："), result
        edit_results = tool_results(events, "edit_file")
        assert edit_results[2].startswith("已修改 index.html")

        page = (tmp_path / "data" / "games" / game_id / "index.html").read_text(
            encoding="utf-8"
        )
        assert page == (
            "<!doctype html><html><head><title>t</title></head>"
            "<body><p>B B</p></body></html>"
        )


def test_total_game_file_size_is_capped_at_three_megabytes(
    make_client, password: str, tmp_path: Path
) -> None:
    megabyte = 1024 * 1024
    index_size = len(MINIMAL_HTML)
    c_size = megabyte - index_size
    responses = [
        tool_call(
            "write_file",
            {"path": "index.html", "content": MINIMAL_HTML},
            "call_index",
        ),
        tool_call(
            "write_file",
            {"path": "big.html", "content": "x" * (3 * megabyte + 1)},
            "call_too_big",
        ),
        tool_call(
            "write_file",
            {"path": "a.html", "content": "a" * (2 * megabyte)},
            "call_a",
        ),
        tool_call(
            "write_file",
            {"path": "b.html", "content": "b" * (2 * megabyte)},
            "call_b",
        ),
        tool_call(
            "write_file",
            {"path": "c.html", "content": "c" * c_size},
            "call_c",
        ),
        tool_call(
            "edit_file",
            {
                "path": "a.html",
                "old_string": "a",
                "new_string": "aa",
                "replace_all": True,
            },
            "call_edit_big",
        ),
        finish(),
    ]

    with make_client(model_factory=factory_for(responses)) as client:
        login(client, password)
        game_id = create_game(client)
        send_message(client, game_id, "写入大文件")
        wait_until_idle(client, game_id, timeout=60)

        events = read_events(tmp_path, game_id)
        write_results = tool_results(events, "write_file")
        assert write_results[0].startswith("已写入 index.html")
        assert write_results[1].startswith("错误：")
        assert write_results[2].startswith("已写入 a.html")
        assert write_results[3].startswith("错误：")
        assert write_results[4].startswith("已写入 c.html")
        assert tool_results(events, "edit_file")[0].startswith("错误：")

        game_dir = tmp_path / "data" / "games" / game_id
        assert not (game_dir / "big.html").exists()
        assert not (game_dir / "b.html").exists()
        assert (game_dir / "a.html").stat().st_size == 2 * megabyte
        assert (game_dir / "c.html").stat().st_size == c_size
        assert [event["path"] for event in file_changes(events)] == [
            "index.html",
            "a.html",
            "c.html",
        ]


def test_read_file_default_limit_is_100000_chars_and_supports_offset_pagination(
    make_client, password: str, tmp_path: Path
) -> None:
    content = "0123456789" * 25_000  # 250,000 chars
    default_limit = 100_000
    responses = [
        tool_call("read_file", {"path": "big.html"}, "call_read_default"),
        tool_call(
            "read_file",
            {"path": "big.html", "limit": default_limit + 1},
            "call_read_capped",
        ),
        tool_call(
            "read_file",
            {"path": "big.html", "offset": default_limit},
            "call_read_page2",
        ),
        tool_call(
            "read_file",
            {"path": "big.html", "offset": default_limit * 2},
            "call_read_page3",
        ),
        tool_call(
            "read_file",
            {"path": "big.html", "offset": len(content)},
            "call_read_end",
        ),
        finish(),
    ]

    with make_client(model_factory=factory_for(responses)) as client:
        login(client, password)
        game_id = create_game(client)
        game_dir = tmp_path / "data" / "games" / game_id
        (game_dir / "index.html").write_text(MINIMAL_HTML, encoding="utf-8")
        (game_dir / "big.html").write_text(content, encoding="utf-8")

        send_message(client, game_id, "读取超长文件")
        wait_until_idle(client, game_id, timeout=60)

        events = read_events(tmp_path, game_id)
        results = tool_results(events, "read_file")
        assert results[0] == content[:default_limit]
        # 显式 limit 超过上限时按上限截断。
        assert results[1] == content[:default_limit]
        assert results[2] == content[default_limit : default_limit * 2]
        assert results[3] == content[default_limit * 2 :]
        assert results[4] == "（已读到文件末尾）"


def test_read_file_limit_follows_configured_max_read_chars(
    password: str, tmp_path: Path
) -> None:
    content = "abcdefghij"
    responses = [
        tool_call("read_file", {"path": "big.html"}, "call_read_default"),
        tool_call(
            "read_file",
            {"path": "big.html", "limit": 99},
            "call_read_capped",
        ),
        tool_call(
            "read_file",
            {"path": "big.html", "offset": 4, "limit": 2},
            "call_read_small",
        ),
        tool_call(
            "read_file",
            {"path": "big.html", "offset": 8, "limit": 99},
            "call_read_tail",
        ),
        finish(),
    ]
    settings = Settings.from_env(
        {
            "GAME_AGENT_DATA_DIR": str(tmp_path / "data"),
            "APP_PASSWORD": password,
            "LLM_MODE": "fake",
            "GAME_AGENT_MAX_READ_CHARS": "4",
        }
    )

    with TestClient(create_app(settings, model_factory=factory_for(responses))) as client:
        login(client, password)
        game_id = create_game(client)
        game_dir = tmp_path / "data" / "games" / game_id
        (game_dir / "index.html").write_text(MINIMAL_HTML, encoding="utf-8")
        (game_dir / "big.html").write_text(content, encoding="utf-8")

        send_message(client, game_id, "按配置读取文件")
        wait_until_idle(client, game_id)

        events = read_events(tmp_path, game_id)
        results = tool_results(events, "read_file")
        assert results[0] == content[:4]
        assert results[1] == content[:4]
        assert results[2] == content[4:6]
        assert results[3] == content[8:]
