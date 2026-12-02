"""Unit tests for scene_writer._collect_sofa_messages (no SOFA needed)."""

from sofa_mcp.architect.scene_writer import _collect_sofa_messages


def test_collects_warning_and_error_lines_only():
    text = "\n".join([
        "[INFO]    [SofaPython3] loaded",
        "[WARNING] [OglModel(visu)] something odd",
        "[ERROR]   [OglShader(s)] Could not read value for data field fileVertexShaders",
        "plain print from the scene",
    ])
    msgs = _collect_sofa_messages(text)
    assert [m["level"] for m in msgs] == ["WARNING", "ERROR"]
    assert all(m["count"] == 1 for m in msgs)


def test_same_message_from_other_instances_and_indices_collapses():
    text = "\n".join([
        "[WARNING] [FixedProjectiveConstraint(clamp)] Index 48 not valid, should be [0,0]. Constraint will be removed.",
        "[WARNING] [FixedProjectiveConstraint(clamp2)] Index 49 not valid, should be [0,0]. Constraint will be removed.",
    ])
    msgs = _collect_sofa_messages(text)
    assert len(msgs) == 1
    assert msgs[0]["count"] == 2
    assert "Index 48" in msgs[0]["line"]  # first occurrence kept verbatim


def test_ansi_colour_codes_are_stripped():
    msgs = _collect_sofa_messages("\x1b[33m[WARNING]\x1b[0m [Node(a)] x")
    assert msgs and msgs[0]["line"].startswith("[WARNING]")


def test_empty_input():
    assert _collect_sofa_messages("") == []


def test_basestate_lines_from_different_nodes_collapse():
    # Verbatim shape of SOFA's message (node path and pointer addresses vary).
    text = "\n".join([
        "[WARNING] [Node(liver)] Trying to add a BaseState ('unnamed' [OglModel] 0x25ec5b18) into the Node '/liver', whereas it already contains one ('dofs' [MechanicalObject] 0x25ebfbe0). Only one BaseState is permitted in a Node. The previous BaseState is replaced and the behavior is undefined.",
        "[WARNING] [Node(stomach)] Trying to add a BaseState ('unnamed' [OglModel] 0x25ed9088) into the Node '/stomach', whereas it already contains one ('dofs' [MechanicalObject] 0x25ed32e0). Only one BaseState is permitted in a Node. The previous BaseState is replaced and the behavior is undefined.",
    ])
    msgs = _collect_sofa_messages(text)
    assert len(msgs) == 1 and msgs[0]["count"] == 2


def _validate_with_stdout(monkeypatch, stdout):
    import subprocess
    from sofa_mcp.architect import scene_writer

    def fake_run(*args, **kwargs):
        return subprocess.CompletedProcess(args, 0, stdout=stdout, stderr="")

    monkeypatch.setattr(scene_writer.subprocess, "run", fake_run)
    return scene_writer.validate_scene("def createScene(root):\n    pass\n")


def test_validate_fails_on_sofa_error_line(monkeypatch):
    r = _validate_with_stdout(monkeypatch, "[ERROR]   [Foo(foo)] broken\nSUCCESS: Scene initialized and animated 1 step.\n")
    assert r["success"] is False
    assert r["sofa_messages"][0]["level"] == "ERROR"


def test_validate_warning_only_succeeds_but_says_so(monkeypatch):
    r = _validate_with_stdout(monkeypatch, "[WARNING] [Foo(foo)] odd\nSUCCESS: Scene initialized and animated 1 step.\n")
    assert r["success"] is True
    assert "sofa_messages" in r["message"]
    assert r["message"] != "Scene validated."


def test_validate_clean_run_says_validated(monkeypatch):
    r = _validate_with_stdout(monkeypatch, "SUCCESS: Scene initialized and animated 1 step.\n")
    assert r["success"] is True and r["message"] == "Scene validated."
