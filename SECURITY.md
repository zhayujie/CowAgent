# Security Policy

## Reporting a vulnerability

Please **do not** report security vulnerabilities through public issues, pull requests or discussions.

Report them privately through GitHub instead: open the [Security tab](https://github.com/zhayujie/CowAgent/security) and click **Report a vulnerability**, or go directly to [this form](https://github.com/zhayujie/CowAgent/security/advisories/new).

A useful report includes:

- the affected version or commit;
- the configuration involved (channel, permission mode, deployment form such as desktop, Docker or source);
- steps to reproduce, ideally a minimal proof of concept;
- the impact you expect an attacker to achieve.

We will acknowledge the report, keep you updated while we investigate, and thank you in the release notes of the version that ships the fix unless you prefer to stay anonymous. Please give us a reasonable amount of time to release a fix before disclosing the issue publicly.

## Supported versions

Security fixes land on `master` and ship in the next release. Only the latest release is supported; please upgrade before reporting an issue that may already be fixed.

## Scope

CowAgent runs an AI agent that can execute shell commands, write files and call external services on the host it runs on. The permission modes (`read-only`, `workspace-write`, `full-access`) are argument-level checks, not an OS sandbox: file tools are checked against the exact path they write, while shell commands are checked by reading the command line. For a hard boundary on shell commands, turn on the OS sandbox (`agent_security.sandbox`; on Windows also `agent_security.sandbox_mxc`).

Reports are in scope when they show a way around a protection CowAgent claims to provide, for example:

- in `read-only` mode, running a command outside its read-only allowlist, or making an allowlisted command write a file or start another program;
- in `workspace-write` mode, writing outside the writable area, or to a protected file, through a file tool or through a write the command-line check is meant to recognize (a redirect, or a file command such as `rm`, `mv` or `cp`);
- escaping the OS sandbox while it is on;
- reaching the web console or its APIs without the configured password;
- reading or writing files outside the paths a feature is meant to expose;
- leaking credentials, conversation data or memory across Agents, guests or channels.

Not a vulnerability on its own:

- in `workspace-write` mode without the sandbox, a program started from the shell writing elsewhere: an interpreter (`python -c`, `node -e`), a script file or standard input (`sh script.sh`, `curl ... | sh`), or a path or command name only known when the command runs (`$VAR`, `$(...)`). The command-line check is best effort by design, and the sandbox covers these;
- behavior that follows from a configuration the operator chose explicitly, such as `full-access` mode, or exposing the console without a password.

If you are unsure, report it privately anyway.
