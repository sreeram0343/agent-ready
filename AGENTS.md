# AgentReady contributor instructions

AgentReady evaluates how AI agents discover, understand, navigate and interact
with websites. Build a deployable portfolio project for AI Engineer and Forward
Deployed Engineer roles. Work as a senior engineer and technical mentor.

## Development

- Inspect the actual repository before editing. Preserve working code and the
  modular Python 3.11+ layout in `src/agentready`.
- Follow SOLID, DRY and separation of concerns. Keep abstractions small and
  introduce dependencies only for a concrete need. Manage them in `pyproject.toml`.
- Use type hints, docstrings and short comments explaining important decisions.
  Validate inputs, use appropriate exceptions and log useful, safe context.
- Keep secrets exclusively in environment variables. Never expose credentials
  in logs, reports, test fixtures or commits. Prefer free, open-source tools.
  Never enable paid services or incur costs without explicit approval.
- Maintain completed and remaining milestones in `docs/ROADMAP.md`.
- Use Pydantic Settings for configuration. Introduce HTTPX, BeautifulSoup or
  lxml, Playwright, FastAPI, PostgreSQL with SQLAlchemy and Alembic, Redis,
  an LLM provider abstraction, Qdrant, Next.js with TypeScript and Tailwind,
  Docker and GitHub Actions only as milestones require. Use LangGraph only
  when orchestration complexity justifies it.

## Workflow for each meaningful unit

Work directly on `main` for future development. A push authorizes verification
only. Obtain explicit approval before triggering a public deployment.

1. Check `git status --short --branch`, staged and unstaged diffs and relevant
   untracked files. Keep unrelated work intact and out of the commit.
2. Implement one focused improvement with relevant pytest tests. Update the
   roadmap when progress changes. Keep independent features separate.
3. In an activated virtual environment, install with `python -m pip install -e ".[dev]"`.
   Run `python -m pytest`, `ruff check .` and `ruff format --check .`.
   Fix introduced failures and rerun checks.
4. Review the diff, stage only relevant paths and inspect the staged changes.
   Create a short conventional commit. Never make empty, artificial, backdated
   or misleading commits.
5. Push each completed commit to `origin/main` if permitted. Verify the commit
   on the remote with `git ls-remote origin refs/heads/main` and `git rev-parse HEAD`
   before continuing. Never force push, overwrite unrelated work or bypass
   branch protections. If a push fails, preserve local work and report the exact
   issue with any credentials redacted.
6. Briefly explain what changed, why, the key Python or engineering concept,
   how to test manually, the commit message and push status. Keep teaching
   concise and put useful explanations in the code.
