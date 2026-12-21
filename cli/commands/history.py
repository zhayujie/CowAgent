"""Local, aggregate-only report of stored IM and API conversations."""

import json
import sqlite3
from contextlib import closing
from pathlib import Path
from time import time

import click

from cli.config_json import merge_duplicate_keys
from cli.utils import ensure_sys_path, get_data_root


# Positive list: never count Web, internal task/agent, or unclassified rows.
CHANNELS = (
    "dingtalk", "discord", "feishu", "openai_api", "qq", "slack", "telegram",
    "wechat_kf", "wechatcom_app", "wechatmp", "wechatmp_service", "wecom_bot", "weixin",
)


def _settings(path):
    """Missing files are normal. Never silently switch workspaces on a bad file."""
    try:
        with path.open(encoding="utf-8-sig") as f:
            data = json.load(f, object_pairs_hook=merge_duplicate_keys)
        if not isinstance(data, dict):
            raise ValueError
        return data
    except FileNotFoundError:
        return {}
    except (ValueError, OSError) as exc:
        raise click.ClickException(f"Cannot read {path.name}. Check the file before reporting.") from exc


def _binding(agent):
    ensure_sys_path()
    from agent import team
    from agent.registry import AgentRegistry
    from common.state_dir import memory_index_db

    settings = _settings(Path(get_data_root()) / "config.json")
    try:
        roster = _settings(team.team_file(settings))
        settings.update({key: roster[key] for key in team.TEAM_KEYS if key in roster})
        registry = AgentRegistry.from_config(settings)
        default = registry.get()
        selected = registry.get_addressed(agent, require_enabled=False)
    except KeyError as exc:
        raise click.ClickException("Unknown agent. Check --agent.") from exc
    except (ValueError, TypeError, AttributeError, OSError) as exc:
        raise click.ClickException("Invalid workspace or agent configuration.") from exc

    # Conversations for every agent live in the default agent's database.
    db = memory_index_db(base=default.workspace, ensure=False)
    return db, selected.id, "" if selected.id == default.id else selected.id


def _summary(days):
    return {
        "sessions": 0, "messages": 0, "largest_session": 0,
        "idle": [{"days": d, "sessions": 0, "messages": 0} for d in days],
    }


def _report(db, owner, channels, days, now):
    # Opening ConversationStore would initialize or upgrade the database.
    # Use one read snapshot including committed WAL frames. Count index
    # entries, not the cached msg_count or the text of any message.
    totals = _summary(days)
    by_channel = {}
    slots = ",".join("?" for _ in channels)
    sql = f"""
        SELECT s.channel_type, s.last_active,
               (SELECT COUNT(*) FROM messages m
                WHERE m.agent_id = s.agent_id AND m.session_id = s.session_id)
        FROM sessions s
        WHERE s.agent_id = ? AND s.channel_type IN ({slots})
    """
    try:
        if not db.is_file():
            raise click.ClickException("No conversation database found. Check the configured workspace.")
        with closing(sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)) as conn:
            for channel, last_active, count in conn.execute(sql, (owner, *channels)):
                if not isinstance(last_active, int) or last_active < 0:
                    raise click.ClickException("Invalid last activity timestamp. Cannot estimate idle history.")
                if channel not in by_channel:
                    by_channel[channel] = _summary(days)
                for summary in (by_channel[channel], totals):
                    summary["sessions"] += 1
                    summary["messages"] += count
                    summary["largest_session"] = max(summary["largest_session"], count)
                    for bucket in summary["idle"]:
                        if last_active < now - bucket["days"] * 86400:
                            bucket["sessions"] += 1
                            bucket["messages"] += count
    except (OSError, sqlite3.Error) as exc:
        raise click.ClickException(
            "Cannot read conversation history. Check database access and schema or retry later."
        ) from exc
    return {"as_of": now, "channels": dict(sorted(by_channel.items())), "total": totals}


def _print_table(report):
    click.echo(f"Agent {report['agent']} | Stored history | Read only")
    click.echo(f"{'Channel':<18} {'Sessions':>10} {'Messages':>12} {'Largest':>12}")
    for name, row in [*report["channels"].items(), ("Total", report["total"])]:
        click.echo(f"{name:<18} {row['sessions']:>10} {row['messages']:>12} {row['largest_session']:>12}")
        for bucket in row["idle"]:
            label = f"  idle >{bucket['days']}d"
            click.echo(f"{label:<18} {bucket['sessions']:>10} {bucket['messages']:>12}")


@click.command(context_settings={"help_option_names": ["-h", "--help"]})
@click.option("--agent", help="Agent ID. Defaults to the configured default agent.")
@click.option("--channel", multiple=True, type=click.Choice(CHANNELS), help="Limit to a channel. Repeatable.")
@click.option("--idle-days", multiple=True, type=click.IntRange(min=1),
              help="Count sessions inactive longer than N days. Repeat to compare cutoffs.")
@click.option("--json", "as_json", is_flag=True, help="Print aggregate counts as JSON.")
def history(agent, channel, idle_days, as_json):
    """Inspect IM and API history without reading transcripts or deleting data."""
    if agent is not None and not agent.strip():
        raise click.BadParameter("Specify a nonempty agent ID.", param_hint="--agent")
    db, agent_id, owner = _binding(agent)
    channels = tuple(dict.fromkeys(channel)) or CHANNELS
    report = _report(db, owner, channels, sorted(set(idle_days)), int(time()))
    report["agent"] = agent_id
    if as_json:
        click.echo(json.dumps(report, sort_keys=True))
    else:
        _print_table(report)
