"""Send example prompts to /chat and confirm they ran through the Docker MCP.

Start the server first (`uv run chat-agent`), then:

    uv run python examples/chat_examples.py            # all examples
    uv run python examples/chat_examples.py 1 2        # selected examples
    uv run python examples/chat_examples.py --list     # show the prompts

All examples run in one session, so their files share one folder,
/output/<session-id>/ (set SESSION_ID to reuse a session). Each example is
checked three ways:
  1. MCP tool calls: the /chat response lists the Blender MCP tools Claude called.
  2. File in the session folder: the response's `files` lists it, and
     `docker exec <container> ls -l <output_dir>/<file>` finds it.
  3. Scene in Docker: a direct MCP call to the container finds the new objects.
"""

import asyncio
import json
import os
import subprocess
import sys
import time
import urllib.request
import uuid

from chat_agent.mcp_client import BLENDER_CONTAINER, blender_session

CHAT_URL = os.getenv("CHAT_URL", "http://127.0.0.1:8000/chat")

# One session for all examples: their outputs go to /output/<SESSION_ID>/.
SESSION_ID = os.getenv("SESSION_ID") or str(uuid.uuid4())

# Key for the X-API-Key header: CHAT_API_KEY, else the first key in API_KEYS
# (.env is loaded by chat_agent.mcp_client). Not needed if auth is disabled.
CHAT_API_KEY = os.getenv("CHAT_API_KEY") or next(
    (k.strip() for k in os.getenv("API_KEYS", "").split(",") if k.strip()), ""
)

EXAMPLES = [
    {
        "prompt": "What objects are in the Blender scene? List each with its type.",
        "objects": [],
        "file": None,
    },
    {
        "prompt": "Add a red cube named ChatCube at (0, 3, 0), "
                  "then export the scene to /output/chat-test.usdc",
        "objects": ["ChatCube"],
        "file": "chat-test.usdc",
    },
    {
        "prompt": "Create a simple living room: a floor, a sofa named Sofa and a "
                  "coffee table named CoffeeTable in front of it. "
                  "Export the entire scene to /output/living-room.usdc",
        "objects": ["Sofa", "CoffeeTable"],
        "file": "living-room.usdc",
    },
    {
        "prompt": "Add a UV sphere named ChatSphere at (0, -3, 1) and render a "
                  "thumbnail of the scene to /output/chat-render.png",
        "objects": ["ChatSphere"],
        "file": "chat-render.png",
    },
]


def send_chat(prompt: str) -> dict:
    headers = {"Content-Type": "application/json"}
    if CHAT_API_KEY:
        headers["X-API-Key"] = CHAT_API_KEY
    request = urllib.request.Request(
        CHAT_URL,
        data=json.dumps({"message": prompt, "session_id": SESSION_ID}).encode(),
        headers=headers,
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=600) as response:
        return json.load(response)


def file_in_container(path: str) -> str | None:
    """Return `ls -l` output if the file exists inside the container.

    Only in docker-exec mode; in direct mode the agent's response is the check.
    """
    if not BLENDER_CONTAINER:
        return "(direct mode: not checked)"
    result = subprocess.run(
        ["docker", "exec", BLENDER_CONTAINER, "ls", "-l", path],
        capture_output=True, text=True,
    )
    return result.stdout.strip() if result.returncode == 0 else None


async def scene_objects() -> set[str]:
    """Ask the container's MCP server directly for the scene's object names."""
    code = "import bpy\nprint('\\n'.join(o.name for o in bpy.data.objects))"
    async with blender_session() as session:
        result = await session.call_tool(
            "execute_blender_code", arguments={"code": code}
        )
    text = "".join(getattr(c, "text", "") for c in result.content)
    stdout = json.loads(text).get("stdout", "")
    return {line.strip() for line in stdout.splitlines() if line.strip()}


def run_example(number: int, example: dict) -> bool:
    print(f"\n=== Example {number} ===")
    print(f"Prompt: {example['prompt']}")

    started = time.monotonic()
    reply = send_chat(example["prompt"])
    print(f"\nAnswer ({time.monotonic() - started:.0f}s):\n{reply['answer']}\n")

    checks = []

    tool_calls = reply.get("tool_calls", [])
    names = ", ".join(call["tool"] for call in tool_calls) or "none"
    checks.append((bool(tool_calls), f"MCP tool calls in Docker: {names}"))

    if example["file"]:
        path = f"{reply['output_dir']}/{example['file']}"
        checks.append((
            path in reply.get("files", []),
            f"File in response: {path}" + ("" if path in reply.get("files", []) else " not listed"),
        ))
        listing = file_in_container(path)
        checks.append((
            listing is not None,
            f"File in container: {listing or path + ' not found'}",
        ))

    if example["objects"]:
        found = asyncio.run(scene_objects())
        missing = [name for name in example["objects"] if name not in found]
        checks.append((
            not missing,
            "Objects in container scene: "
            + (", ".join(example["objects"]) if not missing
               else "missing " + ", ".join(missing)),
        ))

    for ok, message in checks:
        print(f"  [{'PASS' if ok else 'FAIL'}] {message}")
    return all(ok for ok, _ in checks)


def main() -> None:
    if "--list" in sys.argv:
        for number, example in enumerate(EXAMPLES, 1):
            print(f"{number}. {example['prompt']}")
        return

    selected = [int(arg) for arg in sys.argv[1:]] or range(1, len(EXAMPLES) + 1)
    print(f"Chat endpoint: {CHAT_URL}")
    print(f"Blender container: {BLENDER_CONTAINER or '(direct mode)'}")
    print(f"Session: {SESSION_ID} (outputs in /output/{SESSION_ID}/)")

    results = {n: run_example(n, EXAMPLES[n - 1]) for n in selected}

    print("\n=== Summary ===")
    for number, ok in results.items():
        print(f"  Example {number}: {'PASS' if ok else 'FAIL'}")
    sys.exit(0 if all(results.values()) else 1)


if __name__ == "__main__":
    main()
