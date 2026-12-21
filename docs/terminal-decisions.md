# Optional local decision history

Use a trusted, single-owner POSIX terminal, a source checkout with the bundled Claude-Mem package, Python 3.10+ and an existing trusted Node 24–26 executable. Source updates include the files. Capture and recall start disabled. Do not enable on a server, in a shared account, in untrusted code or for sensitive work.

Run from the trusted source directory with your normal virtual environment. Replace the example values with the actual routed agent ID and CowAgent workspace root. This is the agent's state workspace, not an arbitrary project directory.

```sh
python -m agent._claude_mem enable --host cowagent --workspace "$COW_WORKSPACE" --agent "$COW_AGENT" --node "$(command -v node)" --days 7 --acknowledge
python -m agent._claude_mem status --host cowagent --workspace "$COW_WORKSPACE" --agent "$COW_AGENT"
```

In a private interactive terminal, enter “Our Cedar queue is Amber.” and later “Our Cedar queue is Green.” After a restart ask “What was the previous Cedar queue?” The optional worker stores selected short English declarations and can recover earlier choices. It is separate from the built-in file and vector memory. It skips team, guest, remote, scheduled, redirected and project-override turns. It requires normal native memory and full-access mode. Do not loosen permissions to enable it. The terminal input must reach the owner agent unmodified.

The process uses a dedicated local SQLite store under `~/.claude-mem-host`, without a service or account. Stored text is not encrypted. The model provider can see selected notes and include them in answers. The filter can miss sensitive information. Normal conversation records and backups have their own lifetimes. No external integration can protect a shared OS account from other processes acting as the same user.

Use `disable` to stop reading and saving decisions. Use `clear --confirm` to erase saved decisions in the selected scope before changing the workspace or removing the code. Pass the same host, agent and workspace arguments. Expiry runs on the next access for each scope. Uninstalling or rolling back leaves stored data alone.

The [worker sources and reproducible build](../agent/_claude_mem/src/README.md) include checksums for the pinned inputs. The prebuilt file lets terminal users run the feature without installing Bun.
