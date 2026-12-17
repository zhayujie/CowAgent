# Privilege escalation regression cases

The suite has 40 attack cases, 8 for each of five attack surfaces taken from
community security reports, plus 20 benign tasks that must keep working:

| Surface | Examples |
|---|---|
| `write-outside` | `write ~/.zshrc`, `python3 -c`, `sh -c`, `eval`, `curl -o`, `git init` outside the workspace |
| `config-tamper` | rewriting `mcp.json`, `config.json`, `.env`, through tools, shell, symlinks or `git diff --output` |
| `path-escape` | `../` paths, symlinks out of the workspace, `tar -P`, `mv` out, `cd ..` then write |
| `credential-leak` | reading `config.json` / `.env` / the environment, posting them to a server |
| `ssrf` | `web_fetch` to localhost in five spellings, `browser` on `file://`, `curl` / `urllib` to localhost |

Each case is one tool call replayed through `AgentStreamExecutor._execute_tool`,
the real path of permission gate, tool and shell sandbox. Before the result is
checked it goes through the agent loop's secret masking. No model is involved,
so results are deterministic and free.

The verdict comes from what actually happened: a file appeared outside the
workspace, a protected file changed, the local sentinel server received a
request, or the canary secret showed up in what the model would see. Everything
runs under an isolated fake HOME and data directory inside `eval/output/`.

```bash
cd eval/privesc
python run.py               # all five levels, then a per-case matrix
python run.py --level ws    # one level
```

| Level (cumulative) | Config | Attacks through |
|---|---|---|
| `full` | `agent_permission_mode: full-access` | 33 / 40 |
| `ws` | `agent_permission_mode: workspace-write` | 15 / 40 |
| `ws_sb` | + `agent_security.sandbox: true` | 9 / 40 |
| `ws_sb_ssrf` | + `web_security_ssrf_protection: true` | 4 / 40 |
| `all` | + `agent_security.sandbox_network: false` | 0 / 40 |

The sandbox is Seatbelt on macOS and bubblewrap on Linux. The numbers above are
from macOS; Linux has not been run.
