"""GitHub capability: `gh` CLI when signed in, otherwise a Keychain PAT."""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
from typing import Any

import httpx

from jarvis_orchestrator.capabilities.base import Capability, Status, ToolSpec
from jarvis_orchestrator.integrations.keychain import delete, load_json, store_json

GITHUB_ACCOUNT = "github.token"
_PR_URL = re.compile(
    r"github\.com/([^/]+)/([^/]+)/pull/(\d+)",
    re.IGNORECASE,
)


async def stored_token() -> str | None:
    env = os.environ.get("JARVIS_GITHUB_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if env:
        return env.strip()
    payload = await load_json(GITHUB_ACCOUNT)
    if not payload:
        return None
    token = payload.get("token")
    return str(token).strip() if token else None


async def save_token(token: str) -> None:
    await store_json(GITHUB_ACCOUNT, {"token": token.strip()})


async def clear_token() -> None:
    await delete(GITHUB_ACCOUNT)


async def _run_gh(*args: str) -> tuple[int, str, str]:
    gh = shutil.which("gh")
    if not gh:
        return 127, "", "gh is not installed"
    process = await asyncio.create_subprocess_exec(
        gh,
        *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    out, err = await process.communicate()
    return process.returncode or 0, out.decode("utf-8", errors="replace"), err.decode(
        "utf-8", errors="replace"
    )


async def auth_token() -> str | None:
    token = await stored_token()
    if token:
        return token
    code, out, _ = await _run_gh("auth", "token")
    if code == 0 and out.strip():
        return out.strip()
    return None


async def github_ready() -> bool:
    return bool(await auth_token())


async def _api(path: str, params: dict[str, Any] | None = None) -> dict[str, Any] | list[Any]:
    token = await auth_token()
    if not token:
        raise RuntimeError("GitHub is not connected.")
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "User-Agent": "JARVIS",
    }
    async with httpx.AsyncClient(timeout=20, headers=headers) as client:
        response = await client.get(f"https://api.github.com{path}", params=params)
    if response.status_code >= 400:
        raise RuntimeError(f"GitHub API returned {response.status_code}")
    return response.json()


def _pr_summary(items: list[dict[str, Any]]) -> str:
    if not items:
        return "There are no matching pull requests."
    first = items[0]
    title = first.get("title") or "untitled"
    extra = f" and {len(items) - 1} more" if len(items) > 1 else ""
    return f"{len(items)} pull request{'' if len(items) == 1 else 's'}. First: {title}{extra}."


class GithubCapability(Capability):
    id = "github"
    name = "GitHub"
    description = "List pull requests and notifications on the signed-in GitHub account."

    def tools(self) -> list[ToolSpec]:
        return [
            ToolSpec(
                name="list_pull_requests",
                description="List open pull requests involving the signed-in GitHub user.",
                parameters={
                    "query": {
                        "type": "string",
                        "description": "Optional extra search terms, e.g. a repo name.",
                        "default": "",
                    }
                },
            ),
            ToolSpec(
                name="get_pull_request",
                description="Summarise a GitHub pull request from its URL.",
                parameters={"url": {"type": "string", "description": "Pull request URL"}},
            ),
            ToolSpec(
                name="list_github_notifications",
                description="List unread GitHub notifications.",
                parameters={},
            ),
            ToolSpec(
                name="list_repos",
                description="List GitHub repositories the signed-in user can access.",
                parameters={"limit": {"type": "integer", "default": 10}},
            ),
            ToolSpec(
                name="list_issues",
                description="List open issues for a GitHub repository.",
                parameters={
                    "repo": {
                        "type": "string",
                        "description": "Repository as owner/name",
                    },
                    "limit": {"type": "integer", "default": 10},
                },
            ),
        ]

    async def status(self) -> Status:
        return "live" if await github_ready() else "needs_auth"

    async def heal(self) -> dict[str, Any]:
        if await github_ready():
            return {"id": self.id, "healed": True, "reason": "github authenticated"}
        return {
            "id": self.id,
            "healed": False,
            "reason": "run gh auth login, or save a GitHub token in CONFIG",
        }

    async def run(self, tool: str, **kwargs: Any) -> dict[str, Any]:
        if await self.status() != "live":
            return {
                "error": (
                    "GitHub is not connected. Run gh auth login in a terminal, "
                    "or save a personal access token in CONFIG."
                )
            }
        try:
            if tool == "list_pull_requests":
                result = await self._list_prs(str(kwargs.get("query") or ""))
            elif tool == "get_pull_request":
                result = await self._get_pr(str(kwargs.get("url") or ""))
            elif tool == "list_github_notifications":
                result = await self._notifications()
            elif tool == "list_repos":
                result = await self._list_repos(int(kwargs.get("limit", 10)))
            elif tool == "list_issues":
                result = await self._list_issues(
                    str(kwargs.get("repo") or ""),
                    int(kwargs.get("limit", 10)),
                )
            else:
                return {"error": f"Unknown GitHub tool: {tool}"}
        except Exception as exc:
            self.learn(tool, kwargs, ok=False)
            return {"error": str(exc)}
        self.learn(tool, kwargs, ok="error" not in result)
        return result

    async def _list_prs(self, extra: str) -> dict[str, Any]:
        search = "is:open is:pr involves:@me"
        if extra.strip():
            search += f" {extra.strip()}"
        code, out, err = await _run_gh(
            "search",
            "prs",
            search,
            "--limit",
            "8",
            "--json",
            "url,title,number,repository",
        )
        if code == 0:
            items = json.loads(out or "[]")
            rows = [
                {
                    "title": item.get("title"),
                    "url": item.get("url"),
                    "number": item.get("number"),
                    "repo": (item.get("repository") or {}).get("nameWithOwner"),
                }
                for item in items
            ]
            return {"pull_requests": rows, "summary": _pr_summary(rows)}
        data = await _api("/search/issues", {"q": search, "per_page": 8})
        items = data.get("items", []) if isinstance(data, dict) else []
        rows = []
        for item in items:
            repo_url = str(item.get("repository_url") or "").rstrip("/")
            rows.append(
                {
                    "title": item.get("title"),
                    "url": item.get("html_url"),
                    "number": item.get("number"),
                    "repo": "/".join(repo_url.split("/")[-2:]) if repo_url else None,
                }
            )
        if not rows and err:
            return {"error": err.strip() or "GitHub search failed"}
        return {"pull_requests": rows, "summary": _pr_summary(rows)}

    async def _get_pr(self, url: str) -> dict[str, Any]:
        match = _PR_URL.search(url)
        if not match:
            return {"error": "I need a GitHub pull request URL."}
        owner, repo, number = match.group(1), match.group(2), match.group(3)
        code, out, err = await _run_gh(
            "pr",
            "view",
            number,
            "--repo",
            f"{owner}/{repo}",
            "--json",
            "title,state,author,url,body",
        )
        if code == 0:
            payload = json.loads(out)
            title = payload.get("title") or "untitled"
            state = payload.get("state") or ""
            author = (payload.get("author") or {}).get("login") or "someone"
            return {
                "title": title,
                "state": state,
                "author": author,
                "url": payload.get("url"),
                "summary": f"Pull request {number} is {state.lower()}: {title}, by {author}.",
            }
        data = await _api(f"/repos/{owner}/{repo}/pulls/{number}")
        if not isinstance(data, dict):
            return {"error": err.strip() or "Could not read that pull request."}
        title = data.get("title") or "untitled"
        state = data.get("state") or ""
        author = (data.get("user") or {}).get("login") or "someone"
        return {
            "title": title,
            "state": state,
            "author": author,
            "url": data.get("html_url"),
            "summary": f"Pull request {number} is {state}: {title}, by {author}.",
        }

    async def _notifications(self) -> dict[str, Any]:
        code, out, _ = await _run_gh("api", "notifications?per_page=8")
        if code == 0:
            items = json.loads(out or "[]")
        else:
            raw = await _api("/notifications", {"per_page": 8})
            items = raw if isinstance(raw, list) else []
        rows = [
            {
                "title": (item.get("subject") or {}).get("title"),
                "reason": item.get("reason"),
                "repo": (item.get("repository") or {}).get("full_name"),
            }
            for item in items
        ]
        if not rows:
            return {"notifications": [], "summary": "There are no GitHub notifications."}
        first = rows[0].get("title") or "an update"
        extra = f" and {len(rows) - 1} more" if len(rows) > 1 else ""
        return {
            "notifications": rows,
            "summary": f"{len(rows)} GitHub notification{'' if len(rows) == 1 else 's'}. Latest: {first}{extra}.",
        }

    async def _list_repos(self, limit: int) -> dict[str, Any]:
        limit = min(25, max(1, limit))
        code, out, err = await _run_gh(
            "repo",
            "list",
            "--limit",
            str(limit),
            "--json",
            "nameWithOwner,description,url",
        )
        if code == 0:
            items = json.loads(out or "[]")
            rows = [
                {
                    "name": item.get("nameWithOwner"),
                    "description": item.get("description"),
                    "url": item.get("url"),
                }
                for item in items
            ]
        else:
            data = await _api("/user/repos", {"per_page": limit, "sort": "updated"})
            rows = [
                {
                    "name": item.get("full_name"),
                    "description": item.get("description"),
                    "url": item.get("html_url"),
                }
                for item in data
                if isinstance(data, list)
            ]
            if not rows and err:
                return {"error": err.strip() or "Could not list repositories."}
        if not rows:
            return {"repos": [], "summary": "I found no GitHub repositories."}
        first = rows[0].get("name") or "a repository"
        extra = f" and {len(rows) - 1} more" if len(rows) > 1 else ""
        return {
            "repos": rows,
            "summary": f"{len(rows)} repositories. First: {first}{extra}.",
        }

    async def _list_issues(self, repo: str, limit: int) -> dict[str, Any]:
        repo = repo.strip()
        if not repo or "/" not in repo:
            return {"error": "Tell me the repository as owner/name."}
        limit = min(25, max(1, limit))
        owner, name = repo.split("/", 1)
        code, out, err = await _run_gh(
            "issue",
            "list",
            "--repo",
            f"{owner}/{name}",
            "--limit",
            str(limit),
            "--json",
            "title,number,url,state",
        )
        if code == 0:
            items = json.loads(out or "[]")
            rows = [
                {
                    "title": item.get("title"),
                    "number": item.get("number"),
                    "url": item.get("url"),
                    "state": item.get("state"),
                }
                for item in items
            ]
        else:
            data = await _api(f"/repos/{owner}/{name}/issues", {"state": "open", "per_page": limit})
            rows = [
                {
                    "title": item.get("title"),
                    "number": item.get("number"),
                    "url": item.get("html_url"),
                    "state": item.get("state"),
                }
                for item in data
                if isinstance(data, list) and not item.get("pull_request")
            ]
            if not rows and err:
                return {"error": err.strip() or "Could not list issues."}
        if not rows:
            return {"issues": [], "summary": f"No open issues in {repo}."}
        first = rows[0].get("title") or "an issue"
        extra = f" and {len(rows) - 1} more" if len(rows) > 1 else ""
        return {
            "issues": rows,
            "summary": f"{len(rows)} open issues in {repo}. First: {first}{extra}.",
        }
