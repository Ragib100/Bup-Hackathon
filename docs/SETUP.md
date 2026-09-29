# Setup & Git guide (for beginners)

## A. One-time install (each PC)
Install these, then close and reopen the terminal.
| Tool | What it is | Install |
|---|---|---|
| Git | saves & shares code | Linux: `sudo pacman -S git` (Manjaro) / `sudo apt install git` · Windows: git-scm.com |
| Docker | runs all services in boxes | Linux: `sudo pacman -S docker docker-compose` then `sudo systemctl enable --now docker` and `sudo usermod -aG docker $USER` (log out/in) · Windows: Docker Desktop (enable WSL2) |
| uv | Python manager | `curl -LsSf https://astral.sh/uv/install.sh \| sh` |
| Node 20 + pnpm | frontend tools | nodejs.org (LTS), then `npm i -g pnpm` |
| k6 (Saif only) | load testing | Linux: `sudo pacman -S k6` · Windows: `winget install k6` |
| Claude Code | AI helper | `npm i -g @anthropic-ai/claude-code` |

Check: `git --version && docker --version && uv --version && pnpm --version` should print 4 versions.
Windows users: run everything inside the **WSL Ubuntu** terminal, not PowerShell.

## B. Get the project (once)
```bash
git clone https://github.com/rashed-48/Bup-Hackathon.git
cd Bup-Hackathon
git config pull.rebase true   # avoids 'divergent branches' errors
make env                      # creates .env with random secrets (never commit it)
```
All secrets are generated for you. Log in as `admin` with the `ADMIN_PASSWORD` from `.env`; add teammates with `make user-add U=<name> ROLE=operator`. Optional: paste an `ANTHROPIC_API_KEY` into `.env` for AI explanations (on its own line, no comment after it).
Then start the stack: `make infra-up` (simulator + database + monitoring) or `make up` (everything).
Rashed (repo owner): GitHub → repo → Settings → Collaborators → add Saif, Ragib, and Arafat.

## C. Every task: the 4-step loop (everyone works on `main`)
```bash
git pull                                 # 1. get teammates' latest work
claude                                   # 2. open Claude, then type:  I am <Name>. Do <TASK-ID>.
                                         #    Claude codes, tests, commits, and pushes.
git push                                 # 3. only if Claude says the push failed
```
4. Tell the group: "RG-01 pushed". Next task: type `/clear` in Claude (fresh memory = fewer tokens), then go back to step 1.

## D. Common fixes
| Problem | Fix |
|---|---|
| `permission denied ... docker.sock` | `sudo usermod -aG docker $USER`, then log out and in |
| `port is already allocated` | `make down`, or stop whatever is using that port |
| push `rejected` / pull says `divergent branches` | someone pushed first: `git pull --rebase` then `git push` (run once: `git config pull.rebase true` so plain `git pull` does this) |
| `git pull` / push says conflict | open Claude: `I have a merge conflict, help me fix it` |
| Want an older version back (rollback) | `make deploy VERSION=v0.1.0` (any earlier tag) |
| Sim not responding | `make sim-reset` or `make down && make up` |
| Claude says a task is blocked | the "Depends" task isn't merged yet. Pick your next unblocked task |
