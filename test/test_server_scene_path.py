"""validate_scene / summarize_scene accept `scene_path` for scenes on disk,
run from the scene's directory so sibling imports resolve (sliding-actuator
feedback 2026-09-21)."""

import asyncio

from fastmcp import Client

import sofa_mcp.server as srv

SCENE = """import scene_common

def createScene(rootNode):
    rootNode.addObject("RequiredPlugin", pluginName="Sofa.Component.StateContainer")
    rootNode.addObject("DefaultAnimationLoop")
    rootNode.addObject("MechanicalObject", position=scene_common.POSITION)
"""


def _payload(result):
    return result.data if result.data is not None else result.structured_content


def test_scene_path_resolves_sibling_import(tmp_path):
    (tmp_path / "scene_common.py").write_text("POSITION = [0, 0, 0]\n")
    scene = tmp_path / "scene.py"
    scene.write_text(SCENE)

    async def main():
        async with Client(srv.mcp) as c:
            for tool in ("summarize_scene", "validate_scene"):
                r = _payload(await c.call_tool(tool, {"scene_path": str(scene)}))
                assert r["success"], f"{tool}: {r.get('error')}"
            both = _payload(await c.call_tool(
                "summarize_scene", {"scene_path": str(scene), "script_content": SCENE}))
            assert not both["success"]
            missing = _payload(await c.call_tool(
                "validate_scene", {"scene_path": str(tmp_path / "nope.py")}))
            assert not missing["success"]

    asyncio.run(main())
    assert not [p for p in tmp_path.iterdir() if p.name.startswith(".sofa_mcp_")]
