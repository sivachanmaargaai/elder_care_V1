"""Local, constrained narration of patient report summaries.

Only precomputed, source-grounded sentences are eligible for output. The model
chooses the wording and focus, never the numbers, lab flags or clinical status.
"""

import asyncio
import json
import logging
import os
from pathlib import Path
import secrets
import shutil
import socket
import subprocess

import httpx

from schemas.hybrid_summary import HybridSummaryContent, HybridSummaryResponse

logger = logging.getLogger("uvicorn.error")
MODEL = "qwen2.5-0.5b-instruct-q4_k_m"
WEIGHTS = Path(__file__).resolve().parents[1] / "local_models" / f"{MODEL}.gguf"
_runner_lock = asyncio.Lock()


def _runner() -> str | None:
    configured = os.getenv("LOCAL_LLAMA_SERVER")
    if configured:
        return configured
    docker = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / (
        "Docker/Docker/resources/model-runner/bin/com.docker.llama-server.exe"
    )
    return shutil.which("llama-server") or (str(docker) if docker.is_file() else None)


def _choices(summary: HybridSummaryContent) -> list[list[str]]:
    """Each row offers equivalent factual sentences, or a choice of discussion topic."""
    items = summary.need_focus + summary.normal
    choices = [[summary.headline, "Your lipid readings over time"]]
    for item in items:
        choices.append([
            item.point,
            f"{item.display_name} was {item.latest_value} on the latest report. "
            + (f"The lab marked this reading as {item.current_classification.lower()}. "
               if item.current_classification != "No lab flag" else "The report did not include a flag. ")
            + (f"Your previous reading was {item.previous_value}. The first was {item.first_value}."
               if item.previous_value else item.change_summary),
        ])
    for item in summary.combined_findings.persistent_findings:
        choices.append([item, item.replace("The lab flagged ", "The reports show flags for ")])
    questions = summary.questions_for_doctor
    if questions:
        choices.append(questions)
    return choices


async def _generate(runner: str, options: list[list[str]]) -> list[str]:
    # The one-shot process has a private key, no logs or prompt cache, and
    # accepts connections only on loopback. Never use the system HTTP proxy.
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    token = secrets.token_urlsafe(32)
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("LLAMA_")}
    env["LLAMA_API_KEY"] = token
    process = await asyncio.create_subprocess_exec(
        runner, "--model", str(WEIGHTS), "--host", "127.0.0.1", "--port", str(port),
        "--ctx-size", "4096", "--threads", "2", "--parallel", "1", "--gpu-layers", "0",
        "--no-webui", "--no-slots", "--no-cache-prompt", "--log-disable", "--no-warmup",
        env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    try:
        async with httpx.AsyncClient(
            base_url=f"http://127.0.0.1:{port}", headers={"Authorization": f"Bearer {token}"},
            trust_env=False, timeout=40,
        ) as client:
            for _ in range(100):
                if process.returncode is not None:
                    raise RuntimeError("Local model process exited.")
                try:
                    if (await client.get("/health", timeout=1)).is_success:
                        break
                except httpx.ConnectError:
                    pass
                await asyncio.sleep(0.1)
            else:
                raise TimeoutError("Local model startup timed out.")
            prompt = (
                "Choose the clearest version for each part of the lab summary. "
                "Vary sentence openings. Select the most useful question first. "
                "Return one index per row, starting at zero, in order.\n"
                + "\n".join(f"{i}: {json.dumps(row, ensure_ascii=False)}" for i, row in enumerate(options))
            )
            grammar = 'root ::= ' + ' " " '.join(
                "(" + " | ".join(f'"{i}"' for i in range(len(row))) + ")" for row in options
            )
            response = await client.post("/v1/chat/completions", json={
                "messages": [{"role": "user", "content": prompt}],
                "grammar": grammar, "max_tokens": 3 * len(options) + 8, "temperature": 0.2,
            })
            response.raise_for_status()
            indices = response.json()["choices"][0]["message"]["content"].split()
            if len(indices) != len(options) or any(
                index not in [str(i) for i in range(len(row))]
                for row, index in zip(options, indices)
            ):
                raise ValueError("Invalid local narration.")
            return [row[int(index)] for row, index in zip(options, indices)]
    finally:
        if process.returncode is None:
            process.kill()
        await process.wait()


async def narrate(response: HybridSummaryResponse) -> HybridSummaryResponse:
    """Keep the calculated summary available whenever the local model is unavailable."""
    runner = _runner()
    if not runner or not WEIGHTS.is_file() or response.summary is None:
        return response
    summary = response.summary.model_copy(deep=True)
    try:
        async with asyncio.timeout(55), _runner_lock:
            selections = iter(await _generate(runner, _choices(summary)))
    except (OSError, RuntimeError, ValueError, KeyError, IndexError, TypeError, httpx.HTTPError) as exc:
        logger.warning("LOCAL_SUMMARY_FALLBACK type=%s", type(exc).__name__)
        return response
    summary.headline = next(selections)
    for item in summary.need_focus + summary.normal:
        item.point = next(selections)
    findings = summary.combined_findings
    findings.persistent_findings = [next(selections) for _ in findings.persistent_findings]
    if summary.questions_for_doctor:
        question = next(selections)
        summary.questions_for_doctor.remove(question)
        summary.questions_for_doctor.insert(0, question)
    return response.model_copy(update={"summary": summary, "model_used": MODEL})
